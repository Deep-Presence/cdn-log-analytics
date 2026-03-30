"""Trigger nightly rollup aggregation.

Usage:
    python scripts/run_rollup.py
    python scripts/run_rollup.py --date 2026-03-28
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, timedelta

from core.storage.rollup import compute_daily_rollup


async def main(target_date: date) -> None:
    count = await compute_daily_rollup(target_date)
    print(f"Rollup complete: {count} rows created for {target_date}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run nightly rollup aggregation")
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=date.today() - timedelta(days=1),
        help="Date to compute rollups for (default: yesterday)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.date))
