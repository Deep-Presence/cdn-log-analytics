"""Service configuration via Pydantic Settings.

All environment variables are defined here. Import the `settings` singleton.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

_ENV_FILES: list[str] = [
    str(p)
    for p in [
        _PROJECT_ROOT / ".env",
        _PROJECT_ROOT / ".env.local",
        _PROJECT_ROOT / ".env.test.local",
    ]
    if p.exists()
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES or [".env"],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # -- Database (PostgreSQL + TimescaleDB) --
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5433/log_analytics"
    database_url_sync: str = "postgresql+psycopg2://postgres:postgres@localhost:5433/log_analytics"
    database_url_read: str = "postgresql+asyncpg://postgres:postgres@localhost:5434/log_analytics"

    # -- Redis --
    redis_url: str = "redis://localhost:6380/0"

    # -- MaxMind GeoIP --
    maxmind_db_path: str = str(_PROJECT_ROOT / "data" / "GeoLite2-City.mmdb")
    maxmind_asn_db_path: str = str(_PROJECT_ROOT / "data" / "GeoLite2-ASN.mmdb")

    # -- Monolith integration --
    monolith_auth_url: str = "http://localhost:8000/internal/v1/auth/validate"
    monolith_service_token: str = ""
    auth_cache_ttl_seconds: int = 300

    # -- Service --
    service_host: str = "0.0.0.0"
    service_port: int = 8001
    debug: bool = False

    # -- Logging --
    log_level: str = "INFO"
    log_format: Literal["console", "json"] = "console"

    # -- Ingestion --
    default_rate_limit_rpm: int = 1000
    max_payload_size_bytes: int = 10 * 1024 * 1024  # 10MB
    max_records_per_payload: int = 1000

    # -- Write Batcher --
    write_batcher_max_records: int = 500
    write_batcher_flush_interval_ms: int = 200

    # -- Enrichment — Fast Path --
    enrichment_queue_name: str = "enrichment_queue"
    enrichment_batch_size: int = 100

    # -- Enrichment — Slow Path --
    slow_path_worker_count: int = 4
    slow_path_batch_size: int = 50

    # -- DNS Verification Cache --
    dns_cache_ttl_seconds: int = 86400  # 24 hours

    # -- Classification --
    signature_reload_interval_seconds: int = 60
    signatures_dir: str = str(_PROJECT_ROOT / "core" / "classification" / "signatures")

    # -- CDN Integration Secrets --
    vercel_webhook_secret: str = ""
    cloudfront_access_key: str = ""

    # -- Storage / Retention --
    hot_retention_days: int = 30
    cold_retention_days: int = 90
    dlq_retention_days: int = 30

    @property
    def signatures_path(self) -> Path:
        return Path(self.signatures_dir)


settings = Settings()
