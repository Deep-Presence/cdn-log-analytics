"""Visitor classification cascade — pure function, no I/O.

Cascade order (first match wins):
1. Known Bot UA Match (signature registry lookup, pre-compiled regex)
2. Header Heuristics for Agentic Bots (browser UA + missing Sec-Fetch-* + AI provider ASN)
3. CDN Bot Score (if available, supplementary signal)
4. Human Classification (default)

ip_verified is set to None — populated by the slow path.
"""

from __future__ import annotations

from core.classification.registry import SignatureRegistry
from core.models.classification import ClassificationResult
from core.models.unified_record import UnifiedLogRecord


def classify(record: UnifiedLogRecord, registry: SignatureRegistry) -> ClassificationResult:
    """Run the classification cascade on a single record.

    Args:
        record: A unified log record with CDN edge fields populated.
        registry: The loaded bot signature registry.

    Returns:
        ClassificationResult with visitor_type, ai_platform, bot_identifier.
    """
    raise NotImplementedError
