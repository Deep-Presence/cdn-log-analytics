"""Storage writer — batch write to hot storage (write primary).

Uses SQLAlchemy Core multi-row INSERT or PostgreSQL COPY for throughput.
Never uses ORM — per-row overhead is unacceptable at 10M+ records/day.
"""

from __future__ import annotations

from core.models.unified_record import UnifiedLogRecord


async def write_batch(records: list[UnifiedLogRecord]) -> int:
    """Write a batch of enriched records to the write primary.

    Args:
        records: List of enriched UnifiedLogRecord instances.

    Returns:
        Number of records successfully written.
    """
    raise NotImplementedError
