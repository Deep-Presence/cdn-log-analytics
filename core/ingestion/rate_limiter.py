"""Per-client rate limiting using Redis sliding window.

Returns 429 + Retry-After if the client exceeds their rate limit.
"""

from __future__ import annotations

import uuid


async def check_rate_limit(client_id: uuid.UUID) -> tuple[bool, int | None]:
    """Check if a client has exceeded their rate limit.

    Args:
        client_id: Client tenant ID.

    Returns:
        Tuple of (is_allowed, retry_after_seconds).
        retry_after_seconds is None if the request is allowed.
    """
    raise NotImplementedError
