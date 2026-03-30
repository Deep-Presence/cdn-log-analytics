"""Schema validation for adapter-produced records.

Invalid records are routed to the dead letter queue, never silently dropped.
"""

from __future__ import annotations

import uuid

from core.models.unified_record import UnifiedLogRecord


async def validate_records(
    records: list[UnifiedLogRecord],
    client_id: uuid.UUID,
) -> tuple[list[UnifiedLogRecord], list[dict]]:
    """Validate a list of adapter-produced unified records.

    Args:
        records: List of UnifiedLogRecord from the CDN adapter.
        client_id: Client tenant ID (from auth).

    Returns:
        Tuple of (valid_records, rejected_records).
        rejected_records contains dicts with raw data + validation error.
    """
    raise NotImplementedError
