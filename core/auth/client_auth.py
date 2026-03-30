"""API key validation — validates against the monolith's auth endpoint.

Results are cached locally with TTL to avoid blocking ingestion on
monolith availability. The ingestion hot path works even if the
monolith is completely down (cached results).
"""

from __future__ import annotations

import uuid


async def validate_api_key(api_key: str) -> tuple[bool, uuid.UUID | None]:
    """Validate an API key against the monolith's auth endpoint.

    Uses local cache with TTL to avoid blocking on every request.

    Args:
        api_key: The API key string (e.g., "dp_live_xxx" or "dp_test_xxx").

    Returns:
        Tuple of (is_valid, client_id).
        client_id is None if the key is invalid.
    """
    raise NotImplementedError
