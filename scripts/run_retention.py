"""Trigger retention lifecycle — archive expired hot records, delete old cold records.

Usage:
    python scripts/run_retention.py
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from core.config.settings import settings
from core.storage.retention import archive_expired_records, cleanup_dlq, delete_cold_records


async def main() -> None:
    today = date.today()

    # Archive hot records older than retention threshold
    hot_cutoff = today - timedelta(days=settings.hot_retention_days)
    archived = await archive_expired_records(hot_cutoff)
    print(f"Archived {archived} records older than {hot_cutoff}")

    # Delete cold records older than retention threshold
    cold_cutoff = today - timedelta(days=settings.hot_retention_days + settings.cold_retention_days)
    deleted = await delete_cold_records(cold_cutoff)
    print(f"Deleted {deleted} cold records older than {cold_cutoff}")

    # Clean up DLQ
    dlq_cutoff = today - timedelta(days=settings.dlq_retention_days)
    dlq_deleted = await cleanup_dlq(dlq_cutoff)
    print(f"Deleted {dlq_deleted} DLQ records older than {dlq_cutoff}")


if __name__ == "__main__":
    asyncio.run(main())
