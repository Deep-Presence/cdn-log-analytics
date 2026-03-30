"""Tests for classification enums and models."""

from __future__ import annotations

from core.models.classification import ClassificationResult, IngestionSource, VisitorType


def test_visitor_type_values():
    """VisitorType should have exactly 9 categories."""
    assert len(VisitorType) == 9


def test_ingestion_source_values():
    """IngestionSource should have exactly 4 CDN sources."""
    assert len(IngestionSource) == 4
    assert IngestionSource.CLOUDFLARE_WORKER.value == "cloudflare_worker"
    assert IngestionSource.CLOUDFLARE_LOGPUSH.value == "cloudflare_logpush"
    assert IngestionSource.VERCEL_LOG_DRAIN.value == "vercel_log_drain"
    assert IngestionSource.CLOUDFRONT_FIREHOSE.value == "cloudfront_firehose"


def test_classification_result_defaults():
    """ClassificationResult should default to human_user."""
    result = ClassificationResult()
    assert result.visitor_type == VisitorType.HUMAN_USER
    assert result.ai_platform is None
    assert result.bot_identifier is None
    assert result.ip_verified is None
