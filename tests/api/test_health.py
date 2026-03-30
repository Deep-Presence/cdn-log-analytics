"""Tests for health and readiness endpoints."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_health_returns_ok(client):
    """GET /health should always return 200 with status ok."""
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"


@pytest.mark.asyncio
async def test_readiness_returns_status(client):
    """GET /readiness should return component health status."""
    response = await client.get("/readiness")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "database" in data
    assert "redis" in data
    assert "geoip_loaded" in data
    assert "signatures_loaded" in data
    assert "write_batcher" in data
