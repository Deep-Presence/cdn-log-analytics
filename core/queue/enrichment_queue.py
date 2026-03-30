"""Internal enrichment queue — Redis Streams.

Decouples the ingestion endpoint (which returns 202 immediately)
from the enrichment pipeline (which processes records asynchronously).
"""

from __future__ import annotations

from core.models.unified_record import UnifiedLogRecord


async def enqueue_for_enrichment(records: list[UnifiedLogRecord]) -> int:
    """Enqueue a batch of records for async enrichment.

    Args:
        records: Adapter-normalised records to be enriched.

    Returns:
        Number of records successfully enqueued.
    """
    raise NotImplementedError


async def dequeue_batch(batch_size: int = 100) -> list[UnifiedLogRecord]:
    """Dequeue a batch of records for enrichment processing.

    Args:
        batch_size: Maximum number of records to dequeue.

    Returns:
        List of UnifiedLogRecord instances to be enriched.
    """
    raise NotImplementedError
