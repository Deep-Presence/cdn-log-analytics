"""Fast-path enrichment — all in-memory, sub-millisecond, no network I/O.

Stages: GeoIP (conditional) → ASN (conditional) → Session ID
→ Classify (UA match → heuristics → bot score → human)
→ Referer AI detection.

Records are written to storage with ip_verified = None (slow path fills it).
Target throughput: 50,000+ records/second on a single worker.
"""

from __future__ import annotations

from core.models.unified_record import UnifiedLogRecord


async def enrich_fast(records: list[UnifiedLogRecord]) -> list[UnifiedLogRecord]:
    """Run the fast-path enrichment pipeline on a batch of records.

    Each record passes through:
    1. GeoIP resolution (skipped if CDN already provided country_code)
    2. ASN resolution (skipped if CDN already provided asn_number)
    3. Session ID computation (SHA-256(IP + UA + 30min window)[:16])
    4. Visitor classification cascade
    5. Referer AI platform detection

    All operations are in-memory. No network I/O.

    Args:
        records: List of adapter-normalised UnifiedLogRecord instances.

    Returns:
        List of enriched UnifiedLogRecord instances.
    """
    raise NotImplementedError
