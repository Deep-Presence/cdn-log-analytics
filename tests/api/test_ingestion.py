"""Tests for CDN ingestion endpoints."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any
from unittest.mock import patch

import pytest


@pytest.mark.asyncio
async def test_cloudflare_worker_returns_202(client, sample_cloudflare_worker_payload):
    """POST /v1/logs/cloudflare_worker should return 202."""
    response = await client.post(
        "/v1/logs/cloudflare_worker",
        content=json.dumps(sample_cloudflare_worker_payload),
        headers={"X-API-Key": "dp_test_testkey123", "Content-Type": "application/json"},
    )
    assert response.status_code == 202
    data = response.json()
    assert "batch_id" in data
    assert "accepted" in data
    assert "rejected" in data


@pytest.mark.asyncio
async def test_cloudflare_worker_missing_api_key(client):
    """POST /v1/logs/cloudflare_worker without X-API-Key should return 422."""
    response = await client.post(
        "/v1/logs/cloudflare_worker",
        content="[]",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_cloudflare_logpush_missing_api_key(client):
    """POST /v1/logs/cloudflare_logpush without query param key should return 401."""
    response = await client.post(
        "/v1/logs/cloudflare_logpush",
        content=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_vercel_returns_202(client):
    """POST /v1/logs/vercel should return 202 with empty array."""
    response = await client.post(
        "/v1/logs/vercel",
        content=b"[]",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 202


# ---------------------------------------------------------------------------
# Vercel endpoint: full integration tests
# ---------------------------------------------------------------------------


def _make_vercel_record(**overrides: Any) -> dict[str, Any]:
    """Create a minimal valid Vercel record for endpoint tests."""
    base: dict[str, Any] = {
        "id": "log_test_123",
        "source": "edge",
        "host": "example.com",
        "timestamp": 1711713600000,
        "projectId": "prj_abc123",
        "deploymentId": "dpl_xyz789",
        "level": "info",
        "message": "",
        "requestId": "req-test-001",
        "executionRegion": "iad1",
        "environment": "production",
        "proxy": {
            "timestamp": 1711713600000,
            "method": "GET",
            "host": "example.com",
            "path": "/test",
            "userAgent": ["TestAgent/1.0"],
            "region": "iad1",
            "referer": None,
            "statusCode": 200,
            "clientIp": "203.0.113.42",
            "scheme": "https",
            "responseByteSize": 1000,
            "vercelCache": "HIT",
            "pathType": "static",
            "vercelId": "iad1::abc123",
        },
    }
    base.update(overrides)
    return base


def _vercel_signature(body: bytes, secret: str) -> str:
    """Compute HMAC-SHA1 signature for a Vercel payload."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha1).hexdigest()


@pytest.mark.asyncio
async def test_vercel_parses_valid_payload(client):
    """POST /v1/logs/vercel with valid payload returns 202 with accepted count."""
    payload = json.dumps([_make_vercel_record()]).encode()
    response = await client.post(
        "/v1/logs/vercel",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 202
    data = response.json()
    assert data["accepted"] == 1
    assert data["rejected"] == 0
    assert "batch_id" in data


@pytest.mark.asyncio
async def test_vercel_malformed_json_returns_400(client):
    """POST /v1/logs/vercel with malformed JSON returns 400."""
    response = await client.post(
        "/v1/logs/vercel",
        content=b"this is not json at all!!!",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_vercel_hmac_valid_signature(client):
    """POST with valid HMAC signature should return 202."""
    secret = "test_webhook_secret"
    payload = json.dumps([_make_vercel_record()]).encode()
    sig = _vercel_signature(payload, secret)

    with patch("api.routers.ingestion.settings") as mock_settings:
        mock_settings.vercel_webhook_secret = secret
        response = await client.post(
            "/v1/logs/vercel",
            content=payload,
            headers={
                "Content-Type": "application/json",
                "x-vercel-signature": sig,
            },
        )
    assert response.status_code == 202
    assert response.json()["accepted"] == 1


@pytest.mark.asyncio
async def test_vercel_hmac_invalid_signature_returns_401(client):
    """POST with invalid HMAC signature should return 401."""
    secret = "test_webhook_secret"
    payload = json.dumps([_make_vercel_record()]).encode()

    with patch("api.routers.ingestion.settings") as mock_settings:
        mock_settings.vercel_webhook_secret = secret
        response = await client.post(
            "/v1/logs/vercel",
            content=payload,
            headers={
                "Content-Type": "application/json",
                "x-vercel-signature": "invalid_signature_here",
            },
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_vercel_skips_hmac_when_no_secret(client):
    """When vercel_webhook_secret is empty, signature check is skipped."""
    payload = json.dumps([_make_vercel_record()]).encode()
    # Default settings have empty vercel_webhook_secret
    response = await client.post(
        "/v1/logs/vercel",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 202
    assert response.json()["accepted"] == 1


@pytest.mark.asyncio
async def test_vercel_empty_body_handshake(client):
    """Empty body (drain verification) returns 200 (not 202) with accepted=0."""
    response = await client.post(
        "/v1/logs/vercel",
        content=b"",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 200  # Vercel requires 200 for handshake
    assert response.json()["accepted"] == 0


@pytest.mark.asyncio
async def test_vercel_missing_signature_when_secret_configured(client):
    """POST without x-vercel-signature when secret is configured returns 401."""
    secret = "test_webhook_secret"
    payload = json.dumps([_make_vercel_record()]).encode()

    with patch("api.routers.ingestion.settings") as mock_settings:
        mock_settings.vercel_webhook_secret = secret
        response = await client.post(
            "/v1/logs/vercel",
            content=payload,
            headers={"Content-Type": "application/json"},
            # No x-vercel-signature header
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_vercel_rejected_count_for_partial_failures(client):
    """POST with mix of valid and invalid records returns correct rejected count."""
    valid = _make_vercel_record()
    invalid = {"id": "bad", "source": "build", "timestamp": 123}  # no proxy
    payload = json.dumps([valid, invalid, valid]).encode()

    response = await client.post(
        "/v1/logs/vercel",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 202
    data = response.json()
    assert data["accepted"] == 2
    assert data["rejected"] == 1


@pytest.mark.asyncio
async def test_cloudfront_returns_202(client):
    """POST /v1/logs/cloudfront should return 202."""
    response = await client.post(
        "/v1/logs/cloudfront",
        content=b"{}",
        headers={"X-API-Key": "dp_test_testkey123", "Content-Type": "application/json"},
    )
    assert response.status_code == 202
