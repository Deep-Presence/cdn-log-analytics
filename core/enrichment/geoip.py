"""GeoIP resolution using MaxMind GeoLite2/GeoIP2 in-memory database.

Conditional: skipped when the CDN already provides country_code
(Cloudflare provides cf-ipcountry natively).
Lookup time: ~1-5 microseconds.
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger(__name__)


class GeoIPResolver:
    """Resolve IP addresses to country codes using MaxMind database."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._reader = None

    def load(self) -> None:
        """Load the MaxMind database into memory."""
        raise NotImplementedError

    def resolve(self, ip: str) -> str | None:
        """Resolve an IP address to an ISO 3166-1 alpha-2 country code.

        Returns None if the IP cannot be resolved.
        """
        raise NotImplementedError

    def close(self) -> None:
        """Close the MaxMind database reader."""
        raise NotImplementedError
