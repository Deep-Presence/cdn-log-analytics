"""Rollup aggregation schema — pre-computed daily metrics.

Each rollup row represents one unique combination of
URL + AI platform + bot identifier + visitor type + date.
Rollup tables live indefinitely (~600x compression vs raw records).
"""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, Field


class RollupRecord(BaseModel):
    """A single rollup aggregation row."""

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    client_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    date: dt.date = Field(default_factory=dt.date.today)
    host: str = ""
    path: str = "/"
    ai_platform: str | None = None
    bot_identifier: str | None = None
    visitor_type: str = "human_user"
    crawl_count: int = 0
    cache_hit_count: int = 0
    cache_miss_count: int = 0
    unique_session_count: int = 0
    avg_response_time_ms: float = 0.0
    error_count: int = 0
    first_seen: dt.datetime | None = None
    last_seen: dt.datetime | None = None
