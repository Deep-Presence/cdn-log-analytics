"""Nightly rollup aggregation — compute daily metrics from raw records.

The rollup job is idempotent: re-running for the same date replaces
existing rollup rows (UPSERT). ~600x compression vs raw records.
"""

from __future__ import annotations

import uuid
from datetime import date


async def compute_daily_rollup(target_date: date, client_id: uuid.UUID | None = None) -> int:
    """Compute rollup aggregations for a given date.

    Groups by: client_id, host, path, ai_platform, bot_identifier, visitor_type.
    Computes: crawl_count, cache_hit_count, cache_miss_count,
              unique_session_count, avg_response_time_ms, error_count,
              first_seen, last_seen.

    Args:
        target_date: The date to compute rollups for.
        client_id: Optional — compute for a specific client only.

    Returns:
        Number of rollup rows created/updated.
    """
    raise NotImplementedError
