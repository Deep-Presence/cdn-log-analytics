"""Dead letter queue operations.

Records failing schema validation or adapter normalisation are written here
rather than silently dropped. DLQ records are retained for 30 days.
"""

from __future__ import annotations

import uuid
from typing import Any


async def write_to_dlq(
    raw_payload: dict[str, Any],
    validation_error: str,
    client_id: uuid.UUID | None = None,
    source: str | None = None,
    batch_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Write a failed record to the dead letter queue.

    Returns the DLQ record ID.
    """
    raise NotImplementedError


async def query_dlq(client_id: uuid.UUID | None = None, limit: int = 100) -> list[dict]:
    """Query DLQ records for debugging."""
    raise NotImplementedError
