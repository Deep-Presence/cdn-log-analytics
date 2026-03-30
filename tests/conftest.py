"""Root test configuration and shared fixtures."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_cloudflare_worker_payload() -> list[dict[str, Any]]:
    """A valid Cloudflare Worker batched JSON array payload (25-field format)."""
    return [
        {
            "timestamp": 1711641121847,
            "host": "example.com",
            "method": "GET",
            "path": "/blog/ai-search-optimization",
            "query_string": "",
            "client_ip": "203.0.113.42",
            "user_agent": "Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)",
            "referer": None,
            "status_code": 200,
            "response_bytes": 15234,
            "response_time_ms": 45,
            "content_type": "text/html; charset=utf-8",
            "cf_ray": "abc123def456-DFW",
            "cf_country": "US",
            "cache_status": "HIT",
            "tls_version": "TLSv1.3",
            "http_version": "h2",
            "cdn_bot_score": None,
            "sec_fetch_site": None,
            "sec_fetch_dest": None,
            "sec_fetch_mode": None,
            "accept_language": None,
            "colo": "DFW",
            "asn": 14061,
        }
    ]


@pytest.fixture
def sample_unified_record() -> dict[str, Any]:
    """A unified log record after adapter normalisation."""
    return {
        "id": str(uuid.uuid4()),
        "client_id": str(uuid.uuid4()),
        "source": "cloudflare_worker",
        "timestamp": "2026-03-28T14:32:01.847Z",
        "ingested_at": datetime.now(UTC).isoformat(),
        "client_ip": "203.0.113.42",
        "user_agent": "Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)",
        "method": "GET",
        "host": "example.com",
        "path": "/blog/ai-search-optimization",
        "status_code": 200,
        "response_bytes": 15234,
        "cache_status": "HIT",
        "country_code": "US",
        "visitor_type": "ai_crawler_training",
        "ai_platform": "openai",
        "bot_identifier": "GPTBot",
    }


@pytest.fixture
def app():
    """Create a test FastAPI application."""
    from api.app import create_app

    return create_app()


@pytest.fixture
async def client(app) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP test client for FastAPI."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def load_fixture(relative_path: str) -> Any:
    """Load a JSON fixture file from tests/fixtures/."""
    return json.loads((FIXTURES_DIR / relative_path).read_text())
