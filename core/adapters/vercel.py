"""Vercel Log Drain adapter — Vercel webhook JSON/NDJSON → unified schema.

Vercel Log Drains send batched log records as a JSON array (or NDJSON)
via webhook. Auth: HMAC-SHA1 signature verification on x-vercel-signature
header (handled at the endpoint level, not in this adapter).

Vercel payloads contain a nested `proxy` object with HTTP request data.
Top-level fields are log metadata (projectId, deploymentId, source type).

Field mapping (Vercel field → UnifiedLogRecord field):
  proxy.timestamp      → timestamp      (epoch ms, fallback: top-level)
  proxy.host           → host           (fallback: top-level host)
  proxy.method         → method         (uppercased)
  proxy.path           → path + query_string (split on ?)
  proxy.clientIp       → client_ip      (may be absent if team hides IPs)
  proxy.userAgent[0]   → user_agent     (array! take first element)
  proxy.referer        → referer        (empty → None)
  proxy.statusCode     → status_code    (-1 → 502)
  proxy.responseByteSize → response_bytes
  proxy.vercelCache    → cache_status   (empty → None)
  requestId, proxy.region, projectId, deploymentId, source, id,
    proxy.vercelId, proxy.pathType, environment, executionRegion
                       → cdn_headers dict
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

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


class VercelAdapter:
    """Adapter for Vercel Log Drain webhook payloads (JSON array or NDJSON)."""

    source = IngestionSource.VERCEL_LOG_DRAIN

    def parse_payload(
        self, raw_body: bytes, headers: dict[str, str]
    ) -> list[UnifiedLogRecord]:
        """Parse Vercel Log Drain payload (JSON array or NDJSON fallback).

        Expected format: JSON array of objects, each containing a nested
        ``proxy`` object with HTTP request data. Records without a ``proxy``
        object (e.g., build logs) are skipped.

        Falls back to NDJSON line-by-line parsing if the payload is not
        a valid JSON array.

        Args:
            raw_body: Raw HTTP request body bytes.
            headers: HTTP request headers (lowercase keys).

        Returns:
            List of normalised UnifiedLogRecord instances.
            Records that fail individual parsing are logged and skipped.

        Raises:
            AdapterParseError: If the payload cannot be decoded at all.
        """
        if len(raw_body) > _MAX_PAYLOAD_SIZE_BYTES:
            raise AdapterParseError(
                f"Payload too large: {len(raw_body)} bytes (max {_MAX_PAYLOAD_SIZE_BYTES})",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        raw_items = self._decode_payload(raw_body)

        if not raw_items:
            return []

        records: list[UnifiedLogRecord] = []
        for i, raw in enumerate(raw_items):
            if not isinstance(raw, dict):
                logger.warning(
                    "vercel_record_not_dict",
                    index=i,
                    type=type(raw).__name__,
                )
                continue
            try:
                records.append(self._parse_record(raw, i))
            except Exception as exc:
                logger.warning(
                    "vercel_record_parse_error",
                    index=i,
                    error=str(exc),
                )
                continue

        if not records and raw_items:
            logger.warning(
                "vercel_all_records_skipped",
                total=len(raw_items),
                hint="All records lacked a proxy object — check drain source filter",
            )

        return records

    @staticmethod
    def _decode_payload(raw_body: bytes) -> list[Any]:
        """Decode a JSON array or fall back to NDJSON line-by-line.

        Returns:
            List of parsed objects.

        Raises:
            AdapterParseError: If both JSON and NDJSON parsing fail.
        """
        # Try JSON array first
        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Fall back to NDJSON
            return VercelAdapter._try_parse_ndjson(raw_body)

        if isinstance(payload, list):
            return payload

        # Single JSON object — could be a single NDJSON record that happens
        # to be valid JSON. Wrap it in a list for consistent processing.
        if isinstance(payload, dict):
            return [payload]

        raise AdapterParseError(
            f"Expected JSON array, got {type(payload).__name__}",
            raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
        )

    @staticmethod
    def _try_parse_ndjson(raw_body: bytes) -> list[Any]:
        """Attempt to parse NDJSON (newline-delimited JSON).

        Returns:
            List of parsed dicts from valid lines.

        Raises:
            AdapterParseError: If no valid lines can be parsed.
        """
        items: list[Any] = []
        lines = raw_body.split(b"\n")
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except (json.JSONDecodeError, UnicodeDecodeError):
                logger.warning(
                    "vercel_ndjson_line_parse_error",
                    line_preview=line[:200].decode("utf-8", errors="replace"),
                )
                continue

        if not items:
            raise AdapterParseError(
                "Invalid JSON: could not parse as JSON array or NDJSON",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        return items

    @staticmethod
    def _parse_record(raw: dict[str, Any], index: int) -> UnifiedLogRecord:
        """Parse a single Vercel log record dict into a UnifiedLogRecord.

        Args:
            raw: Single record dict from the Vercel payload.
            index: Position in the batch (for error reporting).

        Returns:
            UnifiedLogRecord with all CDN-edge fields mapped.

        Raises:
            ValueError: If a required field is missing or has an
                unrecoverable type mismatch.
        """
        proxy = raw.get("proxy")
        if not isinstance(proxy, dict):
            raise ValueError("Record has no proxy object (likely a build log)")

        # --- Timestamp: prefer proxy.timestamp, fall back to top-level ---
        ts_value = proxy.get("timestamp")
        if ts_value is None or isinstance(ts_value, bool):
            ts_value = raw.get("timestamp")
        try:
            timestamp = VercelAdapter._parse_timestamp(ts_value)
        except ValueError:
            # proxy timestamp failed (e.g., epoch seconds) — try top-level
            top_ts = raw.get("timestamp")
            if top_ts is not None and top_ts != ts_value:
                timestamp = VercelAdapter._parse_timestamp(top_ts)
            else:
                raise

        # --- Fields from proxy ---
        client_ip = VercelAdapter._safe_str(proxy.get("clientIp"), "")
        method = VercelAdapter._safe_str(proxy.get("method"), "GET").upper()
        raw_path = VercelAdapter._safe_str(proxy.get("path"), "/")
        path, query_string = VercelAdapter._split_path_query(raw_path)
        status_code = VercelAdapter._safe_int(proxy.get("statusCode"), 200)
        user_agent = VercelAdapter._extract_user_agent(proxy)

        # Vercel sends -1 for crashed lambdas / background revalidation
        if status_code == -1:
            status_code = 502

        # --- Fields from top-level ---
        vercel_log_id = VercelAdapter._safe_str(raw.get("id"), "")
        request_id = VercelAdapter._safe_str(raw.get("requestId"), "")

        # Host: prefer proxy, fall back to top-level
        host = VercelAdapter._safe_str(proxy.get("host"), "")
        if not host:
            host = VercelAdapter._safe_str(raw.get("host"), "")

        return UnifiedLogRecord(
            source=IngestionSource.VERCEL_LOG_DRAIN,
            timestamp=timestamp,
            host=host,
            method=method,
            path=path,
            query_string=query_string,
            client_ip=client_ip,
            user_agent=user_agent,
            referer=VercelAdapter._empty_to_none(proxy.get("referer")),
            status_code=status_code,
            response_bytes=VercelAdapter._parse_optional_int(
                proxy.get("responseByteSize")
            ),
            response_time_ms=0,  # Vercel does not provide response time
            cache_status=VercelAdapter._empty_to_none(
                proxy.get("vercelCache")
            ),
            cdn_headers=VercelAdapter._build_cdn_headers(raw, proxy),
            idempotency_key=VercelAdapter._compute_idempotency_key(
                vercel_log_id=vercel_log_id,
                request_id=request_id,
                timestamp=timestamp,
                client_ip=client_ip,
                method=method,
                path=path,
                status_code=status_code,
            ),
        )

    @staticmethod
    def _extract_user_agent(proxy: dict[str, Any]) -> str:
        """Extract user agent from proxy.userAgent (which is an array).

        Vercel normalises all header values as arrays. This method takes
        the first element of the array. Falls back gracefully for missing,
        empty, None, or non-array values.

        Returns:
            User agent string, or "" if not available.
        """
        ua = proxy.get("userAgent")
        if ua is None:
            return ""
        if isinstance(ua, str):
            return ua
        if isinstance(ua, list):
            if not ua:
                return ""
            first = ua[0]
            if isinstance(first, str):
                return first
            return str(first) if first is not None else ""
        return ""

    @staticmethod
    def _split_path_query(raw_path: str) -> tuple[str, str | None]:
        """Split a Vercel proxy.path into (path, query_string).

        Vercel embeds the query string in proxy.path (e.g., "/page?q=test").
        Uses urllib.parse.urlsplit for robust parsing.

        Returns:
            Tuple of (path, query_string). query_string is None if absent
            or empty.
        """
        if not raw_path:
            return "/", None

        parts = urlsplit(raw_path)
        path = parts.path or "/"
        query = parts.query or None
        return path, query

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        """Parse a timestamp value as either ISO 8601 string or epoch ms.

        Args:
            value: Timestamp from Vercel. Can be:
                - Epoch milliseconds (int or float, e.g., 1711713600000)
                - ISO 8601 string (e.g., "2024-03-29T12:00:00.000Z")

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
                    f"Timestamp {value} looks like epoch seconds, not milliseconds"
                )
            return datetime.fromtimestamp(value / 1000.0, tz=UTC)

        raise ValueError(
            f"Cannot parse timestamp: {value!r} (type={type(value).__name__})"
        )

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
    def _build_cdn_headers(
        raw: dict[str, Any], proxy: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Build the cdn_headers metadata dict from Vercel-specific fields.

        Collects request_id, region, project_id, deployment_id, log_type,
        vercel_log_id, vercel_id, and path_type.

        Returns:
            Dict with CDN metadata, or None if no relevant fields found.
        """
        headers: dict[str, Any] = {}

        # Top-level metadata
        request_id = raw.get("requestId")
        if request_id and str(request_id):
            headers["request_id"] = str(request_id)

        project_id = raw.get("projectId")
        if project_id and str(project_id):
            headers["project_id"] = str(project_id)

        deployment_id = raw.get("deploymentId")
        if deployment_id and str(deployment_id):
            headers["deployment_id"] = str(deployment_id)

        log_type = raw.get("source")  # "edge", "lambda", "static", etc.
        if log_type and str(log_type):
            headers["log_type"] = str(log_type)

        vercel_log_id = raw.get("id")
        if vercel_log_id and str(vercel_log_id):
            headers["vercel_log_id"] = str(vercel_log_id)

        environment = raw.get("environment")
        if environment and str(environment):
            headers["environment"] = str(environment)

        execution_region = raw.get("executionRegion")
        if execution_region and str(execution_region):
            headers["execution_region"] = str(execution_region)

        # Proxy metadata
        region = proxy.get("region")
        if region and str(region):
            headers["region"] = str(region)

        vercel_id = proxy.get("vercelId")
        if vercel_id and str(vercel_id):
            headers["vercel_id"] = str(vercel_id)

        path_type = proxy.get("pathType")
        if path_type and str(path_type):
            headers["path_type"] = str(path_type)

        if not headers:
            return None
        return headers

    @staticmethod
    def _compute_idempotency_key(
        vercel_log_id: str,
        request_id: str,
        timestamp: datetime,
        client_ip: str,
        method: str,
        path: str,
        status_code: int,
    ) -> str:
        """Compute a deduplication key from Vercel's unique identifiers.

        Primary strategy: uses Vercel log ``id`` + ``requestId`` (both
        guaranteed unique per log event). Falls back to the spec-defined
        composite key (timestamp+client_ip+method+path+status_code) when
        Vercel IDs are missing, to avoid constant-key collisions.

        Returns:
            32-character hex string.
        """
        if vercel_log_id or request_id:
            raw = "\x00".join([vercel_log_id, request_id])
        else:
            # Fallback: spec-defined composite key (Section 6.6)
            raw = "\x00".join([
                timestamp.isoformat(),
                client_ip,
                method,
                path,
                str(status_code),
            ])
        return hashlib.sha256(raw.encode()).hexdigest()[:32]
