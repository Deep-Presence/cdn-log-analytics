"""DNS verification cache — Redis-backed with 24h TTL.

AI crawlers use ~10-50 IPs per provider. After initial verification,
95%+ of slow path records resolve from cache in microseconds.
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger(__name__)


class DNSCache:
    """Redis-backed DNS verification cache."""

    def __init__(self, ttl_seconds: int = 86400) -> None:
        self._ttl = ttl_seconds

    async def get(self, ip: str) -> bool | None:
        """Look up cached DNS verification result for an IP.

        Returns True/False if cached, None if not in cache.
        """
        raise NotImplementedError

    async def set(self, ip: str, verified: bool) -> None:
        """Cache a DNS verification result for an IP."""
        raise NotImplementedError

    async def clear(self, ip: str) -> None:
        """Remove a cached DNS verification result."""
        raise NotImplementedError
