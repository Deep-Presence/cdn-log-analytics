"""Unified log record — the full 37-field schema stored in the database.

Every CDN adapter normalises its native format into this schema.
Enrichment fields are populated by the fast path (in-memory) and slow path (async DNS).
This model is the central data contract for the entire service.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from core.models.classification import IngestionSource, VisitorType


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UnifiedLogRecord(BaseModel):
    """Complete unified log record (37 fields). Stored in hot/cold storage."""

    # --- Generated fields ---
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    client_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    idempotency_key: str = ""
    ingested_at: datetime = Field(default_factory=_utcnow)
    source: IngestionSource = IngestionSource.CLOUDFLARE_WORKER

    # --- CDN edge fields (normalised by adapter) ---
    site_id: str | None = None
    timestamp: datetime = Field(default_factory=_utcnow)
    client_ip: str = ""
    user_agent: str = ""
    method: str = "GET"
    host: str = ""
    path: str = "/"
    query_string: str | None = None
    status_code: int = 200
    response_bytes: int | None = None
    response_time_ms: int = 0
    referer: str | None = None
    sec_fetch_site: str | None = None
    sec_fetch_dest: str | None = None
    sec_fetch_mode: str | None = None
    accept_language: str | None = None
    tls_version: str | None = None
    http_version: str | None = None
    cdn_headers: dict[str, Any] | None = None

    # --- Enrichment fields (fast path, server-side) ---
    country_code: str | None = None
    asn_number: int | None = None
    asn_name: str | None = None
    session_id: str = ""
    referer_is_ai: bool = False
    referer_ai_platform: str | None = None

    # --- Classification fields (fast path) ---
    visitor_type: VisitorType = VisitorType.HUMAN_USER
    ai_platform: str | None = None
    bot_identifier: str | None = None
    ip_verified: bool | None = None  # Populated by slow path

    # --- CDN response fields ---
    content_type: str | None = None  # Response Content-Type header

    # --- CDN-native fields (populated by adapter when CDN provides them) ---
    cache_status: str | None = None  # Always populated for CDN-edge sources
    cdn_bot_score: int | None = None  # Cloudflare Enterprise only
