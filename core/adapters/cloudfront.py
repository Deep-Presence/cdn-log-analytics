"""AWS CloudFront + Kinesis Firehose adapter — Firehose delivery JSON → unified schema.

CloudFront Real-Time Logs → Kinesis Data Stream → Kinesis Data Firehose → HTTP endpoint.
Auth: API key in HTTP header (X-Amz-Firehose-Access-Key).

Firehose envelope format:
  {"requestId": "...", "timestamp": ..., "records": [{"data": "<base64>"}]}
  Each records[].data base64-decodes to one or more tab-separated CloudFront log lines.

Field mapping (CloudFront field → UnifiedLogRecord field):
  timestamp (pos 0)            → timestamp       (epoch seconds with fractional)
  c-ip (pos 1)                 → client_ip
  sc-status (pos 2)            → status_code
  sc-bytes (pos 3)             → response_bytes  ("-" → None)
  cs-method (pos 4)            → method          (.upper())
  cs(Host) (pos 5)             → host
  cs-uri-stem (pos 6)          → path            (split on ? if present)
  cs-uri-query (pos 7)         → query_string    ("-" → None, strip leading ?)
  cs(User-Agent) (pos 8)       → user_agent      (URL-decoded via unquote)
  cs(Referer) (pos 9)          → referer         ("-" → None)
  x-edge-result-type (pos 10)  → cache_status    ("-" → None)
  x-edge-request-id (pos 11)   → cdn_headers.x_edge_request_id
  x-edge-location (pos 12)     → cdn_headers.x_edge_location
  cs-protocol (pos 13)         → (not mapped — no unified field)
  cs-protocol-version (pos 14) → http_version    ("-" → None)
  cs(Accept-Language) (pos 15) → accept_language  ("-" → None)
  time-to-first-byte (pos 16)  → response_time_ms (seconds × 1000 → int ms)
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

import structlog

from core.adapters.base import AdapterParseError
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord

logger = structlog.get_logger(__name__)

# Maximum raw payload bytes to store in AdapterParseError for DLQ
_MAX_RAW_PAYLOAD_BYTES = 10_000

# Maximum payload size to accept (10 MB). Rejects before JSON parsing to
# prevent CPU/memory pressure from oversized payloads (DoS mitigation).
_MAX_PAYLOAD_SIZE_BYTES = 10 * 1024 * 1024

# Default CloudFront Real-Time Log field names in the recommended order.
# Used for header-row detection and default positional mapping.
_DEFAULT_FIELD_NAMES: list[str] = [
    "timestamp",            # 0
    "c-ip",                 # 1
    "sc-status",            # 2
    "sc-bytes",             # 3
    "cs-method",            # 4
    "cs(Host)",             # 5
    "cs-uri-stem",          # 6
    "cs-uri-query",         # 7
    "cs(User-Agent)",       # 8
    "cs(Referer)",          # 9
    "x-edge-result-type",   # 10
    "x-edge-request-id",    # 11
    "x-edge-location",      # 12
    "cs-protocol",          # 13
    "cs-protocol-version",  # 14
    "cs(Accept-Language)",   # 15
    "time-to-first-byte",   # 16
]

# Default positional indices built from the recommended field order
_DEFAULT_FIELD_MAP: dict[str, int] = {
    name: i for i, name in enumerate(_DEFAULT_FIELD_NAMES)
}

# Minimum number of fields required in a TSV line
_MIN_FIELD_COUNT = len(_DEFAULT_FIELD_NAMES)

# Set of known CloudFront field names for header-row detection
_KNOWN_FIELD_NAMES: frozenset[str] = frozenset(_DEFAULT_FIELD_NAMES)


class CloudFrontAdapter:
    """Adapter for CloudFront + Kinesis Firehose delivery payloads."""

    source = IngestionSource.CLOUDFRONT_FIREHOSE

    def parse_payload(
        self, raw_body: bytes, headers: dict[str, str]
    ) -> list[UnifiedLogRecord]:
        """Parse CloudFront Firehose delivery JSON payload.

        Expected format: Firehose delivery JSON envelope containing
        base64-encoded CloudFront Real-Time Log records (TSV lines).

        Args:
            raw_body: Raw HTTP request body bytes.
            headers: HTTP request headers (lowercase keys).

        Returns:
            List of normalised UnifiedLogRecord instances.
            Records that fail individual parsing are logged and skipped.

        Raises:
            AdapterParseError: If the payload cannot be decoded or the
                Firehose envelope shape is invalid.
        """
        if len(raw_body) > _MAX_PAYLOAD_SIZE_BYTES:
            raise AdapterParseError(
                f"Payload too large: {len(raw_body)} bytes (max {_MAX_PAYLOAD_SIZE_BYTES})",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        # Log Firehose protocol headers for correlation/debugging
        self._log_firehose_headers(headers)

        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AdapterParseError(
                f"Invalid JSON: {exc}",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            ) from exc

        if not isinstance(payload, dict):
            raise AdapterParseError(
                f"Expected Firehose envelope object, got {type(payload).__name__}",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        if "records" not in payload:
            raise AdapterParseError(
                "Missing 'records' key in Firehose envelope",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        raw_records = payload["records"]
        if not isinstance(raw_records, list):
            raise AdapterParseError(
                f"'records' must be an array, got {type(raw_records).__name__}",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        if not raw_records:
            return []

        firehose_request_id = payload.get("requestId", "")
        logger.info(
            "cloudfront_firehose_envelope_parsed",
            firehose_request_id=firehose_request_id,
            record_count=len(raw_records),
        )

        records: list[UnifiedLogRecord] = []
        record_index = 0
        # Persist field_map across all Firehose records in the batch.
        # If a header row is detected in any record, that mapping applies
        # to all subsequent records (Codex review finding #1).
        batch_field_map: dict[str, int] | None = None

        for i, raw_record in enumerate(raw_records):
            if not isinstance(raw_record, dict):
                logger.warning(
                    "cf_firehose_record_not_dict",
                    index=i,
                    type=type(raw_record).__name__,
                )
                continue

            data_b64 = raw_record.get("data")
            if not data_b64:
                if data_b64 is None:
                    logger.warning("cf_firehose_record_missing_data", index=i)
                # Empty string: skip silently
                continue

            try:
                decoded_bytes = base64.b64decode(data_b64, validate=True)
            except Exception as exc:
                logger.warning(
                    "cf_firehose_base64_decode_error",
                    index=i,
                    error=str(exc),
                )
                continue

            try:
                decoded_text = decoded_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                logger.warning(
                    "cf_firehose_utf8_decode_error",
                    index=i,
                    error=str(exc),
                )
                continue

            if not decoded_text.strip():
                continue

            # Split into lines — handles \n, \r\n, \r via splitlines()
            lines = decoded_text.splitlines()

            # Detect header row in the first line; persist across batch
            field_map = batch_field_map if batch_field_map is not None else _DEFAULT_FIELD_MAP
            start_line = 0
            if lines:
                detected = self._detect_header_row(lines[0])
                if detected is not None:
                    field_map = detected
                    batch_field_map = detected
                    start_line = 1

            for line in lines[start_line:]:
                if not line.strip():
                    continue

                fields = line.split("\t")
                if len(fields) < _MIN_FIELD_COUNT:
                    logger.warning(
                        "cf_firehose_too_few_fields",
                        index=record_index,
                        field_count=len(fields),
                        expected=_MIN_FIELD_COUNT,
                    )
                    record_index += 1
                    continue

                try:
                    records.append(self._parse_record(fields, field_map, record_index))
                except Exception as exc:
                    logger.warning(
                        "cf_firehose_record_parse_error",
                        index=record_index,
                        error=str(exc),
                    )
                record_index += 1

        return records

    @staticmethod
    def _parse_record(
        fields: list[str],
        field_map: dict[str, int],
        index: int,
    ) -> UnifiedLogRecord:
        """Parse a single TSV record into a UnifiedLogRecord.

        Args:
            fields: Tab-split values from a CloudFront log line.
            field_map: Mapping of field name → position index.
            index: Record position for error reporting.

        Returns:
            UnifiedLogRecord with all CDN-edge fields mapped.

        Raises:
            ValueError: If a required field cannot be parsed.
        """
        _f = field_map  # shorthand

        timestamp = CloudFrontAdapter._parse_cf_timestamp(fields[_f["timestamp"]])
        client_ip = fields[_f["c-ip"]]
        method = fields[_f["cs-method"]].upper()
        status_code = CloudFrontAdapter._strict_int(fields[_f["sc-status"]])
        edge_request_id = CloudFrontAdapter._cf_to_none(fields[_f["x-edge-request-id"]]) or ""

        # Handle cs-uri-stem potentially containing query string
        raw_path = fields[_f["cs-uri-stem"]]
        raw_query = fields[_f["cs-uri-query"]]
        path, query_string = CloudFrontAdapter._split_uri_stem(raw_path, raw_query)

        return UnifiedLogRecord(
            source=IngestionSource.CLOUDFRONT_FIREHOSE,
            timestamp=timestamp,
            host=fields[_f["cs(Host)"]],
            method=method,
            path=path,
            query_string=query_string,
            client_ip=client_ip,
            user_agent=CloudFrontAdapter._decode_user_agent(fields[_f["cs(User-Agent)"]]),
            referer=CloudFrontAdapter._cf_to_none(fields[_f["cs(Referer)"]]),
            status_code=status_code,
            response_bytes=CloudFrontAdapter._parse_optional_int(fields[_f["sc-bytes"]]),
            response_time_ms=CloudFrontAdapter._parse_ttfb_to_ms(
                fields[_f["time-to-first-byte"]]
            ),
            cache_status=CloudFrontAdapter._cf_to_none(
                fields[_f["x-edge-result-type"]]
            ),
            http_version=CloudFrontAdapter._cf_to_none(
                fields[_f["cs-protocol-version"]]
            ),
            accept_language=CloudFrontAdapter._cf_to_none(
                fields[_f["cs(Accept-Language)"]]
            ),
            cdn_headers=CloudFrontAdapter._build_cdn_headers(
                edge_request_id=fields[_f["x-edge-request-id"]],
                edge_location=fields[_f["x-edge-location"]],
            ),
            idempotency_key=CloudFrontAdapter._compute_idempotency_key(
                timestamp=timestamp,
                client_ip=client_ip,
                method=method,
                path=path,
                status_code=status_code,
                edge_request_id=edge_request_id,
            ),
        )

    @staticmethod
    def _detect_header_row(line: str) -> dict[str, int] | None:
        """Detect whether a TSV line is a CloudFront field header row.

        If the line contains enough known CloudFront field names AND all
        required fields are present, return a name→position mapping.
        Otherwise return None (fallback to default positional mapping).

        Args:
            line: A tab-separated line from the decoded data.

        Returns:
            Field name→position dict if detected as header, None otherwise.
        """
        fields = line.split("\t")
        if len(fields) < _MIN_FIELD_COUNT:
            return None

        # Check if enough fields match known CloudFront field names
        field_set = set(fields)
        matches = len(field_set & _KNOWN_FIELD_NAMES)
        if matches < _MIN_FIELD_COUNT * 0.8:  # Less than 80% known names
            return None

        # Build candidate mapping
        candidate = {name: i for i, name in enumerate(fields) if name in _KNOWN_FIELD_NAMES}

        # Validate all required fields are present — if any are missing,
        # fall back to default to avoid opaque KeyError during parsing.
        required = {"timestamp", "c-ip", "sc-status", "cs-method", "cs(Host)",
                     "cs-uri-stem", "cs-uri-query", "cs(User-Agent)", "cs(Referer)",
                     "x-edge-result-type", "x-edge-request-id", "x-edge-location",
                     "cs-protocol-version", "cs(Accept-Language)", "time-to-first-byte"}
        if not required.issubset(candidate.keys()):
            missing = required - candidate.keys()
            logger.warning(
                "cf_firehose_header_row_incomplete",
                missing_fields=sorted(missing),
            )
            return None

        return candidate

    @staticmethod
    def _split_uri_stem(raw_path: str, raw_query: str) -> tuple[str, str | None]:
        """Split cs-uri-stem that may contain a query string.

        If cs-uri-stem contains '?', split into path and query, ignoring
        the separate cs-uri-query field (to prevent double-counting).
        Otherwise use cs-uri-query as the query string.

        Args:
            raw_path: The cs-uri-stem value.
            raw_query: The cs-uri-query value.

        Returns:
            Tuple of (path, query_string | None).
        """
        if "?" in raw_path:
            parts = raw_path.split("?", 1)
            path = parts[0]
            query = parts[1] if parts[1] else None
            return path, query
        return raw_path, CloudFrontAdapter._normalise_query_string(raw_query)

    @staticmethod
    def _parse_cf_timestamp(value: str) -> datetime:
        """Parse CloudFront epoch seconds with fractional part.

        Args:
            value: Timestamp string (e.g., "1711641121.847").

        Returns:
            Timezone-aware datetime in UTC.

        Raises:
            ValueError: If the value cannot be parsed.
        """
        ts = float(value)
        if ts < 0:
            raise ValueError(f"Negative timestamp: {ts}")
        return datetime.fromtimestamp(ts, tz=UTC)

    @staticmethod
    def _decode_user_agent(value: str) -> str:
        """URL-decode CloudFront's URL-encoded User-Agent.

        CloudFront percent-encodes UAs (spaces as %20, etc.).
        Uses unquote() (NOT unquote_plus) — CloudFront does not use
        form encoding where + means space.

        Args:
            value: URL-encoded (or "-" for missing) User-Agent.

        Returns:
            Decoded UA string, or "" if the value was "-".
        """
        if value == "-":
            return ""
        return unquote(value)

    @staticmethod
    def _cf_to_none(value: str) -> str | None:
        """Convert CloudFront "-" placeholder and empty strings to None.

        Args:
            value: Raw field value from CloudFront TSV.

        Returns:
            The value as-is if non-empty and not "-", otherwise None.
        """
        if value == "-" or not value:
            return None
        return value

    @staticmethod
    def _normalise_query_string(value: str) -> str | None:
        """Normalise CloudFront query string.

        Handles:
            "-" → None
            "" → None
            "?" → None
            "?foo=bar" → "foo=bar" (strip leading ?)
            "foo=bar" → "foo=bar"
        """
        if value == "-" or not value:
            return None
        s = value
        if s.startswith("?"):
            s = s[1:]
        return s if s else None

    @staticmethod
    def _parse_ttfb_to_ms(value: str) -> int:
        """Convert time-to-first-byte (seconds) to response_time_ms (int ms).

        Args:
            value: TTFB in seconds (e.g., "0.045") or "-" if missing.

        Returns:
            Integer milliseconds, or 0 if missing/invalid.
        """
        if value == "-":
            return 0
        try:
            return int(float(value) * 1000)
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _strict_int(value: str) -> int:
        """Parse a required integer field. Raises on failure.

        Unlike _safe_int which returns a default, this raises ValueError
        so the record is skipped entirely (e.g., invalid status_code).
        """
        if value == "-":
            raise ValueError(f"Required integer field is '-'")
        return int(value)

    @staticmethod
    def _parse_optional_int(value: str) -> int | None:
        """Parse an optional integer field. Returns None for "-" or invalid."""
        if value == "-":
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _build_cdn_headers(
        edge_request_id: str, edge_location: str
    ) -> dict[str, Any] | None:
        """Build the cdn_headers metadata dict from CloudFront-specific fields.

        Collects x-edge-request-id and x-edge-location as CDN metadata
        that doesn't map to a dedicated unified field.

        Returns:
            Dict with CDN metadata, or None if no relevant fields found.
        """
        headers: dict[str, Any] = {}

        if edge_request_id and edge_request_id != "-":
            headers["x_edge_request_id"] = edge_request_id

        if edge_location and edge_location != "-":
            headers["x_edge_location"] = edge_location

        return headers if headers else None

    @staticmethod
    def _compute_idempotency_key(
        timestamp: datetime,
        client_ip: str,
        method: str,
        path: str,
        status_code: int,
        edge_request_id: str,
    ) -> str:
        """Compute a deduplication key from record fields.

        Uses SHA-256 of multiple fields with null-byte delimiters to
        minimise collision risk. Includes edge_request_id (when present)
        as the CDN-specific unique identifier.

        Returns:
            32-character hex string.
        """
        raw = "\x00".join([
            timestamp.isoformat(),
            client_ip,
            method,
            path,
            str(status_code),
            edge_request_id,
        ])
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    @staticmethod
    def _log_firehose_headers(headers: dict[str, str]) -> None:
        """Log Firehose-specific protocol headers for correlation/debugging."""
        firehose_request_id = headers.get("x-amz-firehose-request-id")
        firehose_protocol = headers.get("x-amz-firehose-protocol-version")
        firehose_source_arn = headers.get("x-amz-firehose-source-arn")

        if firehose_request_id or firehose_protocol or firehose_source_arn:
            logger.info(
                "cloudfront_firehose_protocol_headers",
                firehose_request_id=firehose_request_id,
                firehose_protocol_version=firehose_protocol,
                firehose_source_arn=firehose_source_arn,
            )
