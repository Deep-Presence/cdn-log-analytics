"""ASN resolution using MaxMind ASN in-memory database.

Conditional: skipped when the CDN already provides ASN
(Cloudflare Logpush provides ClientASN).
Lookup time: ~1-5 microseconds.
Required for bot verification — AI crawlers originate from known cloud ASNs.
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger(__name__)


class ASNResolver:
    """Resolve IP addresses to ASN number and organisation name."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._reader = None

    def load(self) -> None:
        """Load the MaxMind ASN database into memory."""
        raise NotImplementedError

    def resolve(self, ip: str) -> tuple[int | None, str | None]:
        """Resolve an IP address to (asn_number, asn_name).

        Returns (None, None) if the IP cannot be resolved.
        """
        raise NotImplementedError

    def close(self) -> None:
        """Close the MaxMind ASN database reader."""
        raise NotImplementedError
