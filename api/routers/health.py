"""Health and readiness endpoints.

GET /health — always returns 200 if the process is running.
GET /readiness — checks Redis, DB, GeoIP, signatures, and write batcher state.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from core.models.api_contracts import HealthResponse, ReadinessResponse
from core.shared.redis import redis_ping

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/readiness", response_model=ReadinessResponse)
async def readiness_check(request: Request) -> ReadinessResponse:
    redis_ok = await redis_ping()
    db_ok = getattr(request.app.state, "db_healthy", False)
    geoip_ok = getattr(request.app.state, "geoip_loaded", False)
    signatures_ok = getattr(request.app.state, "signatures_loaded", False)
    batcher_ok = getattr(request.app.state, "write_batcher_ready", False)

    all_ok = redis_ok and db_ok and geoip_ok and signatures_ok and batcher_ok
    status = "ok" if all_ok else "degraded"

    return ReadinessResponse(
        status=status,
        redis=redis_ok,
        database=db_ok,
        geoip_loaded=geoip_ok,
        signatures_loaded=signatures_ok,
        write_batcher=batcher_ok,
    )
