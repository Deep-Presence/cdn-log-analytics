"""Cloudflare Worker adapter — JSON array payload → unified schema.

The Cloudflare Worker sends batched log records as a JSON array.
Auth: X-API-Key header.

Field mapping (Worker field → UnifiedLogRecord field):
  timestamp      → timestamp      (epoch ms or ISO 8601)
  host           → host
  method         → method
  path           → path
  query_string   → query_string   (strip leading ?)
  client_ip      → client_ip
  user_agent     → user_agent
  referer        → referer        (empty → None)
  status_code    → status_code
  response_bytes → response_bytes
  response_time_ms → response_time_ms
  cf_country     → country_code   (empty → None)
  cache_status   → cache_status   (empty → None)
  sec_fetch_*    → sec_fetch_*    (empty → None)
  accept_language → accept_language (empty → None)
  tls_version    → tls_version    (empty → None)
  http_version   → http_version   (empty → None)
  cdn_bot_score  → cdn_bot_score
  asn            → asn_number
  cf_ray, colo, content_type → cdn_headers dict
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

# Maximum payload size to accept (10 MB). Rejects before JSON parsing to
# prevent CPU/memory pressure from oversized payloads (DoS mitigation).
_MAX_PAYLOAD_SIZE_BYTES = 10 * 1024 * 1024


class CloudflareWorkerAdapter:
    """Adapter for Cloudflare Worker batched JSON array payloads."""

    source = IngestionSource.CLOUDFLARE_WORKER

    def parse_payload(
        self, raw_body: bytes, headers: dict[str, str]
    ) -> list[UnifiedLogRecord]:
        """Parse Cloudflare Worker batched JSON array payload.

        Expected format: JSON array of objects, each containing fields
        captured by the Worker (see spec Section 5.2.2).

        Args:
            raw_body: Raw HTTP request body bytes.
            headers: HTTP request headers (lowercase keys).

        Returns:
            List of normalised UnifiedLogRecord instances.
            Records that fail individual parsing are logged and skipped.

        Raises:
            AdapterParseError: If the payload cannot be decoded as JSON
                or is not a JSON array.
        """
        if len(raw_body) > _MAX_PAYLOAD_SIZE_BYTES:
            raise AdapterParseError(
                f"Payload too large: {len(raw_body)} bytes (max {_MAX_PAYLOAD_SIZE_BYTES})",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AdapterParseError(
                f"Invalid JSON: {exc}",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            ) from exc

        if not isinstance(payload, list):
            raise AdapterParseError(
                f"Expected JSON array, got {type(payload).__name__}",
                raw_payload=raw_body[:_MAX_RAW_PAYLOAD_BYTES],
            )

        if not payload:
            return []

        records: list[UnifiedLogRecord] = []
        for i, raw in enumerate(payload):
            if not isinstance(raw, dict):
                logger.warning(
                    "cf_worker_record_not_dict",
                    index=i,
                    type=type(raw).__name__,
                )
                continue
            try:
                records.append(self._parse_record(raw, i))
            except Exception as exc:
                logger.warning(
                    "cf_worker_record_parse_error",
                    index=i,
                    error=str(exc),
                )
                continue

        return records

    @staticmethod
    def _parse_record(raw: dict[str, Any], index: int) -> UnifiedLogRecord:
        """Parse a single Worker record dict into a UnifiedLogRecord.

        Args:
            raw: Single record dict from the Worker JSON array.
            index: Position in the batch (for error reporting).

        Returns:
            UnifiedLogRecord with all CDN-edge fields mapped.

        Raises:
            ValueError: If a required field is missing or has an
                unrecoverable type mismatch.
        """
        timestamp = CloudflareWorkerAdapter._parse_timestamp(raw.get("timestamp"))
        client_ip = CloudflareWorkerAdapter._safe_str(raw.get("client_ip"), "")
        method = CloudflareWorkerAdapter._safe_str(raw.get("method"), "GET").upper()
        path = CloudflareWorkerAdapter._safe_str(raw.get("path"), "/")
        status_code = CloudflareWorkerAdapter._safe_int(raw.get("status_code"), 200)
        cf_ray = CloudflareWorkerAdapter._safe_str(raw.get("cf_ray"), "")

        return UnifiedLogRecord(
            source=IngestionSource.CLOUDFLARE_WORKER,
            timestamp=timestamp,
            host=CloudflareWorkerAdapter._safe_str(raw.get("host"), ""),
            method=method,
            path=path,
            query_string=CloudflareWorkerAdapter._normalise_query_string(
                raw.get("query_string")
            ),
            client_ip=client_ip,
            user_agent=CloudflareWorkerAdapter._safe_str(raw.get("user_agent"), ""),
            referer=CloudflareWorkerAdapter._empty_to_none(raw.get("referer")),
            status_code=status_code,
            response_bytes=CloudflareWorkerAdapter._parse_optional_int(
                raw.get("response_bytes")
            ),
            response_time_ms=CloudflareWorkerAdapter._safe_int(
                raw.get("response_time_ms"), 0
            ),
            content_type=CloudflareWorkerAdapter._empty_to_none(
                raw.get("content_type")
            ),
            country_code=CloudflareWorkerAdapter._empty_to_none(
                raw.get("cf_country")
            ),
            cache_status=CloudflareWorkerAdapter._empty_to_none(
                raw.get("cache_status")
            ),
            sec_fetch_site=CloudflareWorkerAdapter._empty_to_none(
                raw.get("sec_fetch_site")
            ),
            sec_fetch_dest=CloudflareWorkerAdapter._empty_to_none(
                raw.get("sec_fetch_dest")
            ),
            sec_fetch_mode=CloudflareWorkerAdapter._empty_to_none(
                raw.get("sec_fetch_mode")
            ),
            accept_language=CloudflareWorkerAdapter._empty_to_none(
                raw.get("accept_language")
            ),
            tls_version=CloudflareWorkerAdapter._empty_to_none(
                raw.get("tls_version")
            ),
            http_version=CloudflareWorkerAdapter._empty_to_none(
                raw.get("http_version")
            ),
            cdn_bot_score=CloudflareWorkerAdapter._parse_optional_int(
                raw.get("cdn_bot_score")
            ),
            asn_number=CloudflareWorkerAdapter._parse_optional_int(
                raw.get("asn")
            ),
            cdn_headers=CloudflareWorkerAdapter._build_cdn_headers(raw),
            idempotency_key=CloudflareWorkerAdapter._compute_idempotency_key(
                timestamp=timestamp,
                client_ip=client_ip,
                method=method,
                path=path,
                status_code=status_code,
                cf_ray=cf_ray,
            ),
        )

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        """Parse a timestamp value as either ISO 8601 string or epoch ms.

        Args:
            value: Timestamp from the Worker. Can be:
                - ISO 8601 string (e.g., "2024-03-28T18:32:01.847Z")
                - Epoch milliseconds (int or float, e.g., 1711641121847)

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
    def _normalise_query_string(value: Any) -> str | None:
        """Normalise query_string to a query string without leading '?'.

        Handles:
            - String with leading '?' (e.g., "?foo=bar") → "foo=bar"
            - String without '?' (e.g., "foo=bar") → "foo=bar"
            - Empty string "" → None
            - Empty dict {} → None
            - None → None
            - "?" alone → None
        """
        if value is None:
            return None
        if isinstance(value, dict):
            return None if not value else None
        s = str(value)
        if s.startswith("?"):
            s = s[1:]
        return s if s else None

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
        """Build the cdn_headers metadata dict from Worker-specific fields.

        Collects cf_ray, colo, and any CDN-specific metadata that doesn't
        map to a dedicated unified field.

        Returns:
            Dict with CDN metadata, or None if no relevant fields found.
        """
        headers: dict[str, Any] = {}

        cf_ray = raw.get("cf_ray")
        if cf_ray and str(cf_ray):
            headers["cf_ray"] = str(cf_ray)

        colo = raw.get("colo")
        if colo and str(colo):
            headers["colo"] = str(colo)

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
        cf_ray: str,
    ) -> str:
        """Compute a deduplication key from record fields.

        Uses SHA-256 of multiple fields to minimise collision risk at high QPS
        (same IP + path within same ms). Includes method, status_code, and
        cf_ray (when present) per Codex review recommendation.

        Returns:
            32-character hex string.
        """
        raw = "\x00".join([
            timestamp.isoformat(),
            client_ip,
            method,
            path,
            str(status_code),
            cf_ray,
        ])
        return hashlib.sha256(raw.encode()).hexdigest()[:32]
