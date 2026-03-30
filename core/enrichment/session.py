"""Session ID computation — deterministic, in-memory.

Session ID = SHA-256(client_ip + user_agent + 30min_window)[:16]
The time window is the floor of the timestamp to the nearest 30-minute boundary.
Computation time: ~1 microsecond.
"""

from __future__ import annotations

from datetime import datetime


def compute_session_id(client_ip: str, user_agent: str, timestamp: datetime) -> str:
    """Compute a deterministic session ID.

    Args:
        client_ip: Client IP address.
        user_agent: Raw User-Agent string.
        timestamp: Request timestamp.

    Returns:
        16-character hex string (truncated SHA-256).
    """
    raise NotImplementedError
