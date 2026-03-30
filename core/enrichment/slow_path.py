"""Slow-path enrichment — async bot identity verification.

Picks up ai_crawler_* records where ip_verified is null, performs
forward-confirmed reverse DNS verification, and updates ip_verified.
Runs as a separate worker pool, decoupled from the fast path.
"""

from __future__ import annotations

import uuid

import structlog

logger = structlog.get_logger(__name__)


async def run_slow_path_worker() -> None:
    """Async worker loop that processes unverified AI crawler records.

    Picks up records from storage where visitor_type starts with 'ai_crawler_'
    and ip_verified is null. For each record:
    1. Check DNS verification cache (Redis, 24h TTL)
    2. If cache miss: perform rDNS + forward confirmation
    3. Update ip_verified in storage
    """
    raise NotImplementedError


async def verify_record(
    record_id: uuid.UUID,
    client_ip: str,
    expected_rdns_suffixes: list[str],
    expected_ip_ranges: list[str],
) -> bool | None:
    """Verify a single record via rDNS + forward confirmation + IP range check.

    Returns True if verified, False if failed verification, None if inconclusive.
    """
    raise NotImplementedError
