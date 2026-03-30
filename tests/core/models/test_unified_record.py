"""Tests for the UnifiedLogRecord model."""

from __future__ import annotations

from core.models.classification import IngestionSource, VisitorType
from core.models.unified_record import UnifiedLogRecord


def test_unified_record_defaults():
    """UnifiedLogRecord should have sensible defaults for all fields."""
    record = UnifiedLogRecord()
    assert record.source == IngestionSource.CLOUDFLARE_WORKER
    assert record.visitor_type == VisitorType.HUMAN_USER
    assert record.method == "GET"
    assert record.path == "/"
    assert record.status_code == 200
    assert record.ip_verified is None
    assert record.cache_status is None
    assert record.cdn_bot_score is None
    assert record.referer_is_ai is False


def test_unified_record_field_count():
    """UnifiedLogRecord should have exactly 37 fields."""
    fields = UnifiedLogRecord.model_fields
    assert len(fields) == 37, f"Expected 37 fields, got {len(fields)}: {list(fields.keys())}"


def test_unified_record_serialization():
    """UnifiedLogRecord should serialize to JSON-compatible dict."""
    record = UnifiedLogRecord(client_ip="203.0.113.42", host="example.com")
    data = record.model_dump(mode="json")
    assert data["client_ip"] == "203.0.113.42"
    assert data["host"] == "example.com"
    assert isinstance(data["id"], str)
    assert isinstance(data["timestamp"], str)
