"""Cloudflare Logpush adapter — NDJSON (gzip) payload → unified schema.

Logpush delivers batches of newline-delimited JSON, often gzip-compressed.
Gzip decompression is handled by the GZipRequestMiddleware before the
adapter receives the raw body.

Auth: API key in URL query parameter (Logpush convention).

Field mapping (Logpush field → UnifiedLogRecord field):
  EdgeStartTimestamp       → timestamp      (nanosecond epoch or RFC 3339)
  EdgeStart + EdgeEnd      → response_time_ms (computed delta in ms)
  ClientRequestHost        → host
  ClientRequestMethod      → method
  ClientRequestURI         → path + query_string (split on ?)
  ClientIP                 → client_ip
  ClientRequestUserAgent   → user_agent
  ClientRequestReferer     → referer        (empty → None)
  EdgeResponseStatus       → status_code
  EdgeResponseBytes        → response_bytes
  EdgeResponseContentType  → content_type   (empty → None)
  ClientCountry            → country_code   (empty → None)
  CacheCacheStatus         → cache_status   (empty → None)
  ClientSSLProtocol        → tls_version    (empty → None)
  ClientRequestProtocol    → http_version   (empty → None)
  BotScore                 → cdn_bot_score
  ClientASN                → asn_number
  ClientASNDescription     → asn_name       (empty → None)
  ClientRequestHeaders     → sec_fetch_*, accept_language (nested dict)
  RayID, EdgeColoCode,     → cdn_headers dict
    BotScoreSrc, WAFAction
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import structlog

from core.adapters.base import AdapterParseError
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord

logger = structlog.get_logger(__name__)

# Maximum raw payload bytes to store in AdapterParseError for DLQ
_MAX_RAW_PAYLOAD_BYTES = 10_000

# Maximum payload size to accept (10 MB). Rejects before parsing to
# prevent CPU/memory pressure from oversized payloads (DoS mitigation).
_MAX_PAYLOAD_SIZE_BYTES = 10 * 1024 * 1024

# Header names we extract from ClientRequestHeaders (lowercase)
_HEADER_MAP: dict[str, str] = {
    "sec-fetch-site": "sec_fetch_site",
    "sec-fetch-dest": "sec_fetch_dest",
    "sec-fetch-mode": "sec_fetch_mode",
    "accept-language": "accept_language",
}


class CloudflareLogpushAdapter:
    """Adapter for Cloudflare Logpush NDJSON payloads."""

    source = IngestionSource.CLOUDFLARE_LOGPUSH

    def parse_payload(
        self, raw_body: bytes, headers: dict[str, str]
    ) -> list[UnifiedLogRecord]:
        """Parse Cloudflare Logpush NDJSON payload.

        Expected format: Newline-delimited JSON (NDJSON), possibly
        gzip-compressed (decompressed by middleware before arrival).
        Each line is a JSON object with Logpush field names
        (ClientIP, EdgeStartTimestamp, etc.).

        Empty bodies are valid — Logpush sends them during ownership
        verification and periodic health checks.

        Args:
            raw_body: Raw HTTP request body bytes (after gzip decompression).
            headers: HTTP request headers (lowercase keys).

        Returns:
            List of normalised UnifiedLogRecord instances.
            Records that fail individual parsing are logged and skipped.

        Raises:
            AdapterParseError: If the payload exceeds the size limit or
                every non-blank line fails to parse (fundamentally broken
                payload).
        """
        if len(raw_body) > _MAX_PAYLOAD_SIZE_BYTES:
            raise AdapterParseError(
                f"Payload too large: {len(raw_body)} bytes (max {_MAX_PAYLOAD_SIZE_BYTES})",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        # Decode to string
        try:
            text = raw_body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AdapterParseError(
                "Payload is not valid UTF-8",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            ) from exc

        # Empty or whitespace-only body is valid (ownership verification)
        if not text.strip():
            return []

        lines = text.splitlines()
        records: list[UnifiedLogRecord] = []
        non_blank_count = 0
        parse_failures = 0

        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue

            non_blank_count += 1

            # Parse the JSON line
            try:
                raw = json.loads(stripped)
            except (json.JSONDecodeError, ValueError) as exc:
                logger.warning(
                    "cf_logpush_line_json_error",
                    line_index=i,
                    error=str(exc),
                )
                parse_failures += 1
                continue

            if not isinstance(raw, dict):
                logger.warning(
                    "cf_logpush_line_not_dict",
                    line_index=i,
                    type=type(raw).__name__,
                )
                parse_failures += 1
                continue

            try:
                records.append(self._parse_record(raw, i))
            except Exception as exc:
                logger.warning(
                    "cf_logpush_record_parse_error",
                    line_index=i,
                    error=str(exc),
                )
                parse_failures += 1
                continue

        # If we had non-blank lines but produced zero records, the payload
        # is fundamentally broken — raise so it goes to DLQ
        if non_blank_count > 0 and not records:
            raise AdapterParseError(
                f"All {non_blank_count} NDJSON lines failed to parse",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        return records

    @staticmethod
    def _parse_record(raw: dict[str, Any], index: int) -> UnifiedLogRecord:
        """Parse a single Logpush record dict into a UnifiedLogRecord.

        Args:
            raw: Single record dict from an NDJSON line.
            index: Line number in the payload (for error reporting).

        Returns:
            UnifiedLogRecord with all CDN-edge fields mapped.

        Raises:
            ValueError: If a required field is missing or has an
                unrecoverable type mismatch.
        """
        timestamp = CloudflareLogpushAdapter._parse_timestamp(
            raw.get("EdgeStartTimestamp")
        )
        client_ip = CloudflareLogpushAdapter._safe_str(raw.get("ClientIP"), "")
        method = CloudflareLogpushAdapter._safe_str(
            raw.get("ClientRequestMethod"), "GET"
        ).upper()

        path, query_string = CloudflareLogpushAdapter._parse_uri(
            raw.get("ClientRequestURI")
        )

        status_code = CloudflareLogpushAdapter._safe_int(
            raw.get("EdgeResponseStatus"), 200
        )
        ray_id = CloudflareLogpushAdapter._safe_str(raw.get("RayID"), "")

        response_time_ms = CloudflareLogpushAdapter._compute_response_time_ms(
            raw.get("EdgeStartTimestamp"),
            raw.get("EdgeEndTimestamp"),
        )

        # Extract Sec-Fetch-* and Accept-Language from nested headers
        req_headers = CloudflareLogpushAdapter._extract_request_headers(
            raw.get("ClientRequestHeaders")
        )

        return UnifiedLogRecord(
            source=IngestionSource.CLOUDFLARE_LOGPUSH,
            timestamp=timestamp,
            host=CloudflareLogpushAdapter._safe_str(
                raw.get("ClientRequestHost"), ""
            ),
            method=method,
            path=path,
            query_string=query_string,
            client_ip=client_ip,
            user_agent=CloudflareLogpushAdapter._safe_str(
                raw.get("ClientRequestUserAgent"), ""
            ),
            referer=CloudflareLogpushAdapter._empty_to_none(
                raw.get("ClientRequestReferer")
            ),
            status_code=status_code,
            response_bytes=CloudflareLogpushAdapter._parse_optional_int(
                raw.get("EdgeResponseBytes")
            ),
            response_time_ms=response_time_ms,
            content_type=CloudflareLogpushAdapter._empty_to_none(
                raw.get("EdgeResponseContentType")
            ),
            country_code=CloudflareLogpushAdapter._empty_to_none(
                raw.get("ClientCountry")
            ),
            cache_status=CloudflareLogpushAdapter._empty_to_none(
                raw.get("CacheCacheStatus")
            ),
            sec_fetch_site=CloudflareLogpushAdapter._empty_to_none(
                req_headers.get("sec_fetch_site")
            ),
            sec_fetch_dest=CloudflareLogpushAdapter._empty_to_none(
                req_headers.get("sec_fetch_dest")
            ),
            sec_fetch_mode=CloudflareLogpushAdapter._empty_to_none(
                req_headers.get("sec_fetch_mode")
            ),
            accept_language=CloudflareLogpushAdapter._empty_to_none(
                req_headers.get("accept_language")
            ),
            tls_version=CloudflareLogpushAdapter._empty_to_none(
                raw.get("ClientSSLProtocol")
            ),
            http_version=CloudflareLogpushAdapter._empty_to_none(
                raw.get("ClientRequestProtocol")
            ),
            cdn_bot_score=CloudflareLogpushAdapter._parse_optional_int(
                raw.get("BotScore")
            ),
            asn_number=CloudflareLogpushAdapter._parse_optional_int(
                raw.get("ClientASN")
            ),
            asn_name=CloudflareLogpushAdapter._empty_to_none(
                raw.get("ClientASNDescription")
            ),
            cdn_headers=CloudflareLogpushAdapter._build_cdn_headers(raw),
            idempotency_key=CloudflareLogpushAdapter._compute_idempotency_key(
                timestamp=timestamp,
                client_ip=client_ip,
                method=method,
                path=path,
                status_code=status_code,
                ray_id=ray_id,
            ),
        )

    # ------------------------------------------------------------------
    # Logpush-specific helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        """Parse a timestamp as nanosecond epoch, millisecond epoch, or RFC 3339.

        Logpush default timestamp format is nanosecond Unix epoch
        (e.g., 1711641121847000000). Also supports millisecond epoch
        and RFC 3339 / ISO 8601 strings.

        Args:
            value: Timestamp from the Logpush record.

        Returns:
            Timezone-aware datetime in UTC.

        Raises:
            ValueError: If the value cannot be parsed as a timestamp.
        """
        if value is None:
            raise ValueError("timestamp is required")

        if isinstance(value, str):
            ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            return ts

        if isinstance(value, (int, float)):
            # Guard against epoch seconds (< year 2001 in ms)
            if value < 1_000_000_000_000:
                raise ValueError(
                    f"Timestamp {value} looks like epoch seconds, not milliseconds or nanoseconds"
                )
            # Nanoseconds: values > 10^15 (e.g., 1711641121847000000)
            if value > 1_000_000_000_000_000:
                return datetime.fromtimestamp(value / 1_000_000_000, tz=UTC)
            # Milliseconds (e.g., 1711641121847)
            return datetime.fromtimestamp(value / 1000.0, tz=UTC)

        raise ValueError(
            f"Cannot parse timestamp: {value!r} (type={type(value).__name__})"
        )

    @staticmethod
    def _parse_uri(uri: Any) -> tuple[str, str | None]:
        """Split ClientRequestURI into (path, query_string | None).

        Logpush provides the full URI in a single field. This method
        splits on the first '?' to separate path from query string.

        Args:
            uri: The ClientRequestURI value.

        Returns:
            Tuple of (path, query_string). query_string is None if
            there is no query component or if it is empty.
        """
        if uri is None:
            return "/", None
        s = str(uri)
        if "?" in s:
            path, qs = s.split("?", 1)
            return path or "/", qs if qs else None
        return s or "/", None

    @staticmethod
    def _compute_response_time_ms(start: Any, end: Any) -> int:
        """Compute response time from EdgeStartTimestamp and EdgeEndTimestamp.

        Both are nanosecond Unix timestamps. Returns the delta in
        milliseconds. Returns 0 if either is missing, invalid, or if
        end is before start.

        Args:
            start: EdgeStartTimestamp value.
            end: EdgeEndTimestamp value.

        Returns:
            Response time in milliseconds (integer, >= 0).
        """
        if start is None or end is None:
            return 0
        if isinstance(start, bool) or isinstance(end, bool):
            return 0
        try:
            start_val = int(start) if isinstance(start, (int, float)) else 0
            end_val = int(end) if isinstance(end, (int, float)) else 0
            if start_val <= 0 or end_val <= 0:
                return 0
            delta_ns = end_val - start_val
            if delta_ns < 0:
                return 0
            return int(delta_ns // 1_000_000)
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _extract_request_headers(
        headers_field: Any,
    ) -> dict[str, str | None]:
        """Extract Sec-Fetch-* and Accept-Language from ClientRequestHeaders.

        ClientRequestHeaders is a dict with HTTP header names as keys.
        Header name matching is case-insensitive.

        Args:
            headers_field: The ClientRequestHeaders value from the
                Logpush record. Expected to be a dict or None.

        Returns:
            Dict with keys: sec_fetch_site, sec_fetch_dest,
            sec_fetch_mode, accept_language. Values are None if the
            header is not present.
        """
        result: dict[str, str | None] = {
            "sec_fetch_site": None,
            "sec_fetch_dest": None,
            "sec_fetch_mode": None,
            "accept_language": None,
        }
        if not isinstance(headers_field, dict):
            return result

        # Build case-insensitive lookup
        lower_map = {str(k).lower(): v for k, v in headers_field.items()}

        for header_name, field_name in _HEADER_MAP.items():
            val = lower_map.get(header_name)
            if val is not None:
                s = str(val)
                result[field_name] = s if s else None

        return result

    # ------------------------------------------------------------------
    # Shared helpers (same logic as Worker adapter)
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_str(value: Any, default: str = "") -> str:
        """Safely convert a value to string. Returns default for None/bool."""
        if value is None or isinstance(value, bool):
            return default
        return str(value)

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        """Safely convert a value to int. Returns default for None/bool/invalid."""
        if value is None or isinstance(value, bool):
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _empty_to_none(value: Any) -> str | None:
        """Convert empty strings, None, and bools to None. Keep non-empty strings."""
        if value is None or isinstance(value, bool):
            return None
        s = str(value)
        return s if s else None

    @staticmethod
    def _parse_optional_int(value: Any) -> int | None:
        """Parse an optional integer field. Returns None for None/null/bool."""
        if value is None or isinstance(value, bool):
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _build_cdn_headers(raw: dict[str, Any]) -> dict[str, Any] | None:
        """Build the cdn_headers metadata dict from Logpush-specific fields.

        Collects RayID, EdgeColoCode, BotScoreSrc, and WAFAction into
        a dict using Logpush-semantic key names.

        Returns:
            Dict with CDN metadata, or None if no relevant fields found.
        """
        headers: dict[str, Any] = {}

        ray_id = raw.get("RayID")
        if ray_id and str(ray_id):
            headers["ray_id"] = str(ray_id)

        colo = raw.get("EdgeColoCode")
        if colo and str(colo):
            headers["edge_colo_code"] = str(colo)

        bot_score_src = raw.get("BotScoreSrc")
        if bot_score_src and str(bot_score_src):
            headers["bot_score_src"] = str(bot_score_src)

        waf_action = raw.get("WAFAction")
        if waf_action and str(waf_action):
            headers["waf_action"] = str(waf_action)

        if not headers:
            return None
        return headers

    @staticmethod
    def _compute_idempotency_key(
        timestamp: datetime,
        client_ip: str,
        method: str,
        path: str,
        status_code: int,
        ray_id: str,
    ) -> str:
        """Compute a deduplication key from record fields.

        Uses SHA-256 of multiple fields with null-byte delimiters to
        minimise collision risk. Includes ray_id (globally unique per
        Logpush request) for strong uniqueness.

        Returns:
            32-character hex string.
        """
        raw = "\x00".join([
            timestamp.isoformat(),
            client_ip,
            method,
            path,
            str(status_code),
            ray_id,
        ])
        return hashlib.sha256(raw.encode()).hexdigest()[:32]
