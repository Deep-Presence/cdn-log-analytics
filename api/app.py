"""FastAPI application factory.

Usage:
    from api.app import create_app
    app = create_app()
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routers import dashboard, health, ingestion, internal
from core.config.settings import settings
from core.shared.logging import configure_logging
from core.shared.redis import close_redis, get_redis, redis_ping

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown lifecycle for the service."""
    # --- Startup ---
    configure_logging(log_level=settings.log_level, log_format=settings.log_format)
    logger.info(
        "service_starting",
        host=settings.service_host,
        port=settings.service_port,
        debug=settings.debug,
    )

    # Redis
    await get_redis()
    app.state.redis_healthy = await redis_ping()

    # Database connectivity (placeholder — real check added with Alembic)
    app.state.db_healthy = False

    # GeoIP database (placeholder — loaded when enrichment module is built)
    app.state.geoip_loaded = False

    # Bot signature registry (placeholder — loaded when classification module is built)
    app.state.signatures_loaded = False

    # Write batcher (placeholder — started when storage module is built)
    app.state.write_batcher_ready = False

    logger.info(
        "service_ready",
        redis=app.state.redis_healthy,
        database=app.state.db_healthy,
        geoip=app.state.geoip_loaded,
        signatures=app.state.signatures_loaded,
        write_batcher=app.state.write_batcher_ready,
    )

    yield

    # --- Shutdown ---
    # TODO: Stop write batcher (flush remaining records)
    # TODO: Stop slow path workers
    await close_redis()
    logger.info("service_stopped")


def create_app() -> FastAPI:
    """Build and return the FastAPI application."""
    app = FastAPI(
        title="Log Analytics Service",
        description="Deep Presence — CDN-edge-first log ingestion, enrichment, classification, and storage",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Middleware (order matters: outermost first)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Gzip request body decompression — Logpush sends Content-Encoding: gzip
    from api.middleware.gzip_request import GZipRequestMiddleware

    app.add_middleware(GZipRequestMiddleware)

    # Routers
    app.include_router(health.router)
    app.include_router(ingestion.router)
    app.include_router(dashboard.router)
    app.include_router(internal.router)

    return app
