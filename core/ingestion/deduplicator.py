"""Idempotency key check for deduplication.

Composite key: hash of timestamp + client_ip + path.
Duplicates within a 1-hour window are silently discarded.
"""

from __future__ import annotations


async def check_duplicate(idempotency_key: str) -> bool:
    """Check if a record with this idempotency key already exists.

    Args:
        idempotency_key: SHA-256(timestamp + client_ip + path)[:32].

    Returns:
        True if the record is a duplicate (should be discarded).
    """
    raise NotImplementedError


def compute_idempotency_key(timestamp: str, client_ip: str, path: str) -> str:
    """Compute the idempotency key for a record.

    Returns:
        32-character hex string (truncated SHA-256).
    """
    raise NotImplementedError
