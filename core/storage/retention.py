"""Data retention lifecycle — hot → cold archive → permanent delete.

Day 0: Ingest to hot storage.
Day 30: Archive to cold (S3/GCS), IPs pseudonymised. Drop from hot.
Day 120: Permanently delete from cold. Rollup rows remain indefinitely.
"""

from __future__ import annotations

from datetime import date


async def archive_expired_records(cutoff_date: date) -> int:
    """Move records older than cutoff from hot storage to cold archive.

    Returns count of archived records.
    """
    raise NotImplementedError


async def delete_cold_records(cutoff_date: date) -> int:
    """Permanently delete cold archive records older than cutoff.

    Returns count of deleted records.
    """
    raise NotImplementedError


async def cleanup_dlq(cutoff_date: date) -> int:
    """Delete DLQ records older than cutoff.

    Returns count of deleted records.
    """
    raise NotImplementedError
