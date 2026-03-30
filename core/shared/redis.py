"""Redis client singleton with connection pooling.

Usage:
    redis = await get_redis()
    await redis.set("key", "value")
"""

from __future__ import annotations

import redis.asyncio as aioredis
import structlog

from core.config.settings import settings

logger = structlog.get_logger(__name__)

_redis_client: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    """Return the Redis client singleton, creating it on first call."""
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=20,
        )
        logger.info("redis_connected", url=settings.redis_url)
    return _redis_client


async def redis_ping() -> bool:
    """Health check — returns True if Redis is reachable."""
    try:
        client = await get_redis()
        return await client.ping()
    except Exception:
        logger.warning("redis_ping_failed")
        return False


async def close_redis() -> None:
    """Close the Redis connection. Call during shutdown."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
        logger.info("redis_closed")
