"""SQLAlchemy Core table definitions for the log database.

No ORM models here — only Table objects for use with SQLAlchemy Core
insert/select statements. This is intentional per CLAUDE.md: ORM per-row
overhead is unacceptable at 10M+ records/day.
"""

from __future__ import annotations

import sqlalchemy as sa

metadata = sa.MetaData()

log_records = sa.Table(
    "log_records",
    metadata,
    # --- Generated fields ---
    sa.Column("id", sa.UUID, primary_key=True),
    sa.Column("client_id", sa.UUID, nullable=False, index=True),
    sa.Column("idempotency_key", sa.String(32), nullable=False),
    sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("source", sa.String(50), nullable=False, server_default="cloudflare_worker"),

    # --- CDN edge fields (normalised by adapter) ---
    sa.Column("site_id", sa.String(255), nullable=True),
    sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
    sa.Column("client_ip", sa.String(45), nullable=False),  # IPv6 max length
    sa.Column("user_agent", sa.Text, nullable=False, server_default=""),
    sa.Column("method", sa.String(10), nullable=False, server_default="GET"),
    sa.Column("host", sa.String(255), nullable=False, server_default=""),
    sa.Column("path", sa.Text, nullable=False, server_default="/"),
    sa.Column("query_string", sa.Text, nullable=True),
    sa.Column("status_code", sa.SmallInteger, nullable=False, server_default="200"),
    sa.Column("response_bytes", sa.Integer, nullable=True),
    sa.Column("response_time_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("referer", sa.Text, nullable=True),
    sa.Column("sec_fetch_site", sa.String(50), nullable=True),
    sa.Column("sec_fetch_dest", sa.String(50), nullable=True),
    sa.Column("sec_fetch_mode", sa.String(50), nullable=True),
    sa.Column("accept_language", sa.String(512), nullable=True),
    sa.Column("tls_version", sa.String(10), nullable=True),
    sa.Column("http_version", sa.String(5), nullable=True),
    sa.Column("cdn_headers", sa.JSON, nullable=True),

    # --- Enrichment fields ---
    sa.Column("country_code", sa.String(2), nullable=True),
    sa.Column("asn_number", sa.Integer, nullable=True),
    sa.Column("asn_name", sa.String(255), nullable=True),
    sa.Column("session_id", sa.String(16), nullable=False, server_default=""),
    sa.Column("referer_is_ai", sa.Boolean, nullable=False, server_default=sa.text("false")),
    sa.Column("referer_ai_platform", sa.String(50), nullable=True),

    # --- Classification fields ---
    sa.Column("visitor_type", sa.String(30), nullable=False, server_default="human_user"),
    sa.Column("ai_platform", sa.String(50), nullable=True),
    sa.Column("bot_identifier", sa.String(100), nullable=True),
    sa.Column("ip_verified", sa.Boolean, nullable=True),

    # --- CDN response fields ---
    sa.Column("content_type", sa.String(255), nullable=True),

    # --- CDN-native fields ---
    sa.Column("cache_status", sa.String(20), nullable=True),
    sa.Column("cdn_bot_score", sa.SmallInteger, nullable=True),
)

# Indexes for common query patterns
sa.Index("ix_log_records_timestamp", log_records.c.timestamp)
sa.Index("ix_log_records_visitor_type", log_records.c.visitor_type)
sa.Index("ix_log_records_ai_platform", log_records.c.ai_platform)
sa.Index("ix_log_records_idempotency", log_records.c.idempotency_key)
sa.Index("ix_log_records_source", log_records.c.source)
sa.Index(
    "ix_log_records_client_timestamp",
    log_records.c.client_id,
    log_records.c.timestamp,
)


# --- Rollup aggregation table ---
rollup_records = sa.Table(
    "rollup_records",
    metadata,
    sa.Column("id", sa.UUID, primary_key=True),
    sa.Column("client_id", sa.UUID, nullable=False),
    sa.Column("date", sa.Date, nullable=False),
    sa.Column("host", sa.String(255), nullable=False),
    sa.Column("path", sa.Text, nullable=False),
    sa.Column("ai_platform", sa.String(50), nullable=True),
    sa.Column("bot_identifier", sa.String(100), nullable=True),
    sa.Column("visitor_type", sa.String(30), nullable=False),
    sa.Column("crawl_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("cache_hit_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("cache_miss_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("unique_session_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("avg_response_time_ms", sa.Float, nullable=False, server_default="0"),
    sa.Column("error_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("first_seen", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_seen", sa.DateTime(timezone=True), nullable=True),
)

sa.Index("ix_rollup_client_date", rollup_records.c.client_id, rollup_records.c.date)
sa.Index(
    "ix_rollup_upsert",
    rollup_records.c.client_id,
    rollup_records.c.date,
    rollup_records.c.host,
    rollup_records.c.path,
    rollup_records.c.ai_platform,
    rollup_records.c.bot_identifier,
    rollup_records.c.visitor_type,
    unique=True,
)


# --- Dead letter queue ---
dlq_records = sa.Table(
    "dlq_records",
    metadata,
    sa.Column("id", sa.UUID, primary_key=True),
    sa.Column("client_id", sa.UUID, nullable=True),
    sa.Column("source", sa.String(50), nullable=True),
    sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("raw_payload", sa.JSON, nullable=False),
    sa.Column("validation_error", sa.Text, nullable=False),
    sa.Column("batch_id", sa.UUID, nullable=True),
)

sa.Index("ix_dlq_records_received_at", dlq_records.c.received_at)
