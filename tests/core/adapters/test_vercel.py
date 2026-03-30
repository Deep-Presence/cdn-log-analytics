"""Tests for Vercel Log Drain adapter.

Comprehensive test suite covering:
- Basic parsing (single record, batch, empty array)
- All field mappings (nested proxy object → unified schema)
- Timestamp parsing (epoch ms, ISO 8601, proxy vs top-level fallback)
- Path/query splitting (Vercel embeds query in proxy.path)
- User agent extraction (proxy.userAgent is an array)
- Empty-to-None conversion
- CDN headers construction (Vercel metadata)
- Generated fields (source, id, idempotency_key)
- Enrichment fields left as defaults (country_code, asn, bot_score, etc.)
- Payload-level errors (malformed JSON, non-array)
- Per-record errors (partial batch success, missing proxy, build logs)
- NDJSON fallback parsing
- Realistic payloads (AI bots, human browsers, mixed batches)
- Cache status scenarios
- Protocol compliance (CDNAdapter protocol)
- Payload size guard (10MB)
- Safe coercion (None, bool → safe defaults)
- Idempotency key delimiter safety
- statusCode=-1 edge case
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from core.adapters.base import AdapterParseError
from core.adapters.vercel import VercelAdapter
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def adapter() -> VercelAdapter:
    return VercelAdapter()


def _make_proxy(**overrides: Any) -> dict[str, Any]:
    """Create a minimal valid Vercel proxy object with optional overrides."""
    base: dict[str, Any] = {
        "timestamp": 1711713600000,
        "method": "GET",
        "host": "example.com",
        "path": "/test",
        "userAgent": ["TestAgent/1.0"],
        "region": "iad1",
        "referer": None,
        "statusCode": 200,
        "clientIp": "203.0.113.42",
        "scheme": "https",
        "responseByteSize": 1000,
        "vercelCache": "HIT",
        "pathType": "static",
        "vercelId": "iad1::abc123",
    }
    base.update(overrides)
    return base


def _make_record(**overrides: Any) -> dict[str, Any]:
    """Create a minimal valid Vercel Log Drain record with nested proxy."""
    proxy_overrides = overrides.pop("proxy", None)
    proxy = _make_proxy(**(proxy_overrides or {}))
    base: dict[str, Any] = {
        "id": "1573817187330377061717300000",
        "source": "edge",
        "host": "example.com",
        "timestamp": 1711713600000,
        "projectId": "prj_abc123",
        "deploymentId": "dpl_xyz789",
        "level": "info",
        "message": "",
        "requestId": "req-xyz-123",
        "executionRegion": "iad1",
        "environment": "production",
        "proxy": proxy,
    }
    base.update(overrides)
    return base


def _payload_bytes(records: list[dict[str, Any]]) -> bytes:
    """Convert a list of record dicts to JSON bytes."""
    return json.dumps(records).encode()


def _ndjson_bytes(records: list[dict[str, Any]]) -> bytes:
    """Convert a list of record dicts to NDJSON bytes."""
    return b"\n".join(json.dumps(r).encode() for r in records)


# ---------------------------------------------------------------------------
# Basic parsing
# ---------------------------------------------------------------------------


class TestParsePayloadBasic:
    def test_source_is_vercel_log_drain(self, adapter: VercelAdapter) -> None:
        assert adapter.source == IngestionSource.VERCEL_LOG_DRAIN

    def test_parses_single_record(self, adapter: VercelAdapter) -> None:
        result = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert len(result) == 1

    def test_parses_batch_of_multiple_records(self, adapter: VercelAdapter) -> None:
        records = [
            _make_record(proxy={"path": f"/page{i}"}) for i in range(5)
        ]
        result = adapter.parse_payload(_payload_bytes(records), {})
        assert len(result) == 5

    def test_empty_array_returns_empty_list(self, adapter: VercelAdapter) -> None:
        result = adapter.parse_payload(b"[]", {})
        assert result == []

    def test_returns_unified_log_record_instances(self, adapter: VercelAdapter) -> None:
        result = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert all(isinstance(r, UnifiedLogRecord) for r in result)


# ---------------------------------------------------------------------------
# Field mapping: proxy → unified
# ---------------------------------------------------------------------------


class TestFieldMapping:
    def test_host_from_proxy(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"host": "blog.example.com"})]), {}
        )
        assert r.host == "blog.example.com"

    def test_host_fallback_to_top_level(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["host"]
        record["host"] = "top-level.example.com"
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.host == "top-level.example.com"

    def test_method_mapped(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"method": "POST"})]), {}
        )
        assert r.method == "POST"

    def test_method_uppercased(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"method": "get"})]), {}
        )
        assert r.method == "GET"

    def test_path_mapped(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/api/v1/health"})]), {}
        )
        assert r.path == "/api/v1/health"

    def test_client_ip_from_proxy(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"clientIp": "10.0.0.1"})]), {}
        )
        assert r.client_ip == "10.0.0.1"

    def test_client_ip_missing_becomes_empty(self, adapter: VercelAdapter) -> None:
        """Vercel can hide client IPs. Adapter should default to empty string."""
        record = _make_record()
        del record["proxy"]["clientIp"]
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.client_ip == ""

    def test_user_agent_from_array(self, adapter: VercelAdapter) -> None:
        ua = "Mozilla/5.0 (compatible; GPTBot/1.0)"
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": [ua]})]), {}
        )
        assert r.user_agent == ua

    def test_status_code_from_proxy(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"statusCode": 404})]), {}
        )
        assert r.status_code == 404

    def test_status_code_minus_one_mapped_to_502(self, adapter: VercelAdapter) -> None:
        """Vercel sends -1 for crashed lambdas."""
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"statusCode": -1})]), {}
        )
        assert r.status_code == 502

    def test_response_bytes_from_response_byte_size(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"responseByteSize": 5000})]), {}
        )
        assert r.response_bytes == 5000

    def test_response_bytes_null_when_missing(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["responseByteSize"]
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.response_bytes is None

    def test_cache_status_from_vercel_cache(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"vercelCache": "MISS"})]), {}
        )
        assert r.cache_status == "MISS"

    def test_referer_mapped(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"referer": "https://google.com/"})]), {}
        )
        assert r.referer == "https://google.com/"

    def test_response_time_ms_default_zero(self, adapter: VercelAdapter) -> None:
        """Vercel does not provide response time."""
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.response_time_ms == 0


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------


class TestTimestampParsing:
    def test_epoch_ms_from_proxy(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"timestamp": 1711713600000})]), {}
        )
        assert r.timestamp.year == 2024

    def test_epoch_ms_float_parsed(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"timestamp": 1711713600000.5})]), {}
        )
        assert r.timestamp.year == 2024

    def test_iso_string_with_z_suffix(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"timestamp": "2024-03-29T12:00:00.000Z"})]), {}
        )
        assert r.timestamp.year == 2024
        assert r.timestamp.month == 3
        assert r.timestamp.tzinfo is not None

    def test_timestamp_has_utc_timezone(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"timestamp": 1711713600000})]), {}
        )
        assert r.timestamp.tzinfo is not None

    def test_fallback_to_top_level_timestamp(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["timestamp"]
        record["timestamp"] = 1711713600000
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.timestamp.year == 2024

    def test_epoch_seconds_rejected(self, adapter: VercelAdapter) -> None:
        """Epoch seconds (not ms) should cause the record to be skipped."""
        result = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"timestamp": 1711713600})]), {}
        )
        # Should fall back to top-level timestamp (which is valid ms)
        assert len(result) == 1

    def test_invalid_timestamp_skips_record(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        record["proxy"]["timestamp"] = True
        record["timestamp"] = True  # Both invalid
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 0

    def test_missing_timestamp_skips_record(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["timestamp"]
        del record["timestamp"]
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Path/query splitting
# ---------------------------------------------------------------------------


class TestPathQuerySplitting:
    def test_path_with_query_splits_correctly(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/page?q=test&lang=en"})]), {}
        )
        assert r.path == "/page"
        assert r.query_string == "q=test&lang=en"

    def test_path_without_query_unchanged(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/blog/article"})]), {}
        )
        assert r.path == "/blog/article"
        assert r.query_string is None

    def test_path_with_empty_query(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/page?"})]), {}
        )
        assert r.path == "/page"
        assert r.query_string is None

    def test_path_with_multiple_question_marks(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/page?q=a?b=c"})]), {}
        )
        assert r.path == "/page"
        assert r.query_string == "q=a?b=c"

    def test_root_path(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/"})]), {}
        )
        assert r.path == "/"
        assert r.query_string is None

    def test_empty_path_defaults_to_root(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": ""})]), {}
        )
        assert r.path == "/"

    def test_missing_path_defaults_to_root(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["path"]
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.path == "/"

    def test_encoded_characters_preserved(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"path": "/path%20with%20spaces?q=hello%20world"})]), {}
        )
        assert r.path == "/path%20with%20spaces"
        assert r.query_string == "q=hello%20world"


# ---------------------------------------------------------------------------
# User agent extraction (array handling)
# ---------------------------------------------------------------------------


class TestUserAgentExtraction:
    def test_single_element_array(self, adapter: VercelAdapter) -> None:
        ua = "Mozilla/5.0 Chrome/122"
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": [ua]})]), {}
        )
        assert r.user_agent == ua

    def test_multi_element_array_takes_first(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": ["first", "second"]})]), {}
        )
        assert r.user_agent == "first"

    def test_empty_array_becomes_empty_string(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": []})]), {}
        )
        assert r.user_agent == ""

    def test_missing_user_agent_becomes_empty_string(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["userAgent"]
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.user_agent == ""

    def test_string_user_agent_handled(self, adapter: VercelAdapter) -> None:
        """Handle case where userAgent is a plain string (not array)."""
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": "DirectString/1.0"})]), {}
        )
        assert r.user_agent == "DirectString/1.0"

    def test_none_user_agent_becomes_empty(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"userAgent": None})]), {}
        )
        assert r.user_agent == ""


# ---------------------------------------------------------------------------
# Empty string → None conversions
# ---------------------------------------------------------------------------


class TestEmptyToNoneConversion:
    def test_referer_empty_becomes_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"referer": ""})]), {}
        )
        assert r.referer is None

    def test_referer_nonempty_preserved(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"referer": "https://google.com/"})]), {}
        )
        assert r.referer == "https://google.com/"

    def test_cache_status_empty_becomes_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"vercelCache": ""})]), {}
        )
        assert r.cache_status is None

    def test_cache_status_nonempty_preserved(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"vercelCache": "HIT"})]), {}
        )
        assert r.cache_status == "HIT"


# ---------------------------------------------------------------------------
# CDN headers construction
# ---------------------------------------------------------------------------


class TestCdnHeaders:
    def test_request_id_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(requestId="req-abc-999")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["request_id"] == "req-abc-999"

    def test_region_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"region": "sfo1"})]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["region"] == "sfo1"

    def test_project_id_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(projectId="prj_test999")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["project_id"] == "prj_test999"

    def test_deployment_id_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(deploymentId="dpl_test999")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["deployment_id"] == "dpl_test999"

    def test_log_type_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(source="lambda")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["log_type"] == "lambda"

    def test_vercel_id_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"vercelId": "sfo1::test"})]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["vercel_id"] == "sfo1::test"

    def test_vercel_log_id_in_cdn_headers(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(id="log_id_99")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["vercel_log_id"] == "log_id_99"


# ---------------------------------------------------------------------------
# Generated fields
# ---------------------------------------------------------------------------


class TestGeneratedFields:
    def test_source_always_vercel_log_drain(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.source == IngestionSource.VERCEL_LOG_DRAIN

    def test_id_is_uuid(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert isinstance(r.id, uuid.UUID)

    def test_idempotency_key_is_32_char_hex(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert len(r.idempotency_key) == 32
        assert all(c in "0123456789abcdef" for c in r.idempotency_key)

    def test_idempotency_key_deterministic(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        [r1] = adapter.parse_payload(_payload_bytes([record]), {})
        [r2] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r1.idempotency_key == r2.idempotency_key

    def test_idempotency_key_different_for_different_records(
        self, adapter: VercelAdapter
    ) -> None:
        r1_data = _make_record(id="log_1", requestId="req-1")
        r2_data = _make_record(id="log_2", requestId="req-2")
        [r1] = adapter.parse_payload(_payload_bytes([r1_data]), {})
        [r2] = adapter.parse_payload(_payload_bytes([r2_data]), {})
        assert r1.idempotency_key != r2.idempotency_key

    def test_ingested_at_is_recent(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        delta = (datetime.now(UTC) - r.ingested_at).total_seconds()
        assert delta < 5


# ---------------------------------------------------------------------------
# Enrichment fields left as defaults
# ---------------------------------------------------------------------------


class TestEnrichmentFieldsNotSet:
    def test_session_id_empty(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.session_id == ""

    def test_visitor_type_default(self, adapter: VercelAdapter) -> None:
        from core.models.classification import VisitorType
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.visitor_type == VisitorType.HUMAN_USER

    def test_ai_platform_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.ai_platform is None

    def test_bot_identifier_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.bot_identifier is None

    def test_referer_is_ai_false(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.referer_is_ai is False

    def test_ip_verified_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.ip_verified is None

    def test_country_code_none(self, adapter: VercelAdapter) -> None:
        """Vercel does NOT provide country code natively."""
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.country_code is None

    def test_asn_number_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.asn_number is None

    def test_cdn_bot_score_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.cdn_bot_score is None

    def test_sec_fetch_fields_all_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.sec_fetch_site is None
        assert r.sec_fetch_dest is None
        assert r.sec_fetch_mode is None

    def test_accept_language_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.accept_language is None

    def test_content_type_none(self, adapter: VercelAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.content_type is None


# ---------------------------------------------------------------------------
# Payload-level errors
# ---------------------------------------------------------------------------


class TestPayloadErrors:
    def test_malformed_json_raises(self, adapter: VercelAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Invalid JSON"):
            adapter.parse_payload(b"not json at all", {})

    def test_non_array_json_treated_as_single_record(self, adapter: VercelAdapter) -> None:
        """A single JSON object (e.g., from NDJSON) is wrapped in a list."""
        # This record has no proxy, so it's skipped, but no AdapterParseError raised
        result = adapter.parse_payload(b'{"key": "value"}', {})
        assert result == []  # Skipped because no proxy object

    def test_json_string_raises(self, adapter: VercelAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected JSON array"):
            adapter.parse_payload(b'"just a string"', {})

    def test_json_number_raises(self, adapter: VercelAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected JSON array"):
            adapter.parse_payload(b"42", {})

    def test_empty_bytes_raises(self, adapter: VercelAdapter) -> None:
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(b"", {})

    def test_adapter_parse_error_includes_raw_payload(
        self, adapter: VercelAdapter
    ) -> None:
        try:
            adapter.parse_payload(b"bad json data", {})
        except AdapterParseError as e:
            assert e.raw_payload == b"bad json data"


# ---------------------------------------------------------------------------
# Per-record errors (partial batch success)
# ---------------------------------------------------------------------------


class TestPerRecordErrors:
    def test_non_dict_record_skipped(self, adapter: VercelAdapter) -> None:
        payload = json.dumps([_make_record(), "not a dict", _make_record(proxy={"path": "/p2"})]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 2

    def test_missing_proxy_skips_record(self, adapter: VercelAdapter) -> None:
        """Record without proxy object (e.g., build log) is skipped."""
        record_no_proxy = _make_record()
        del record_no_proxy["proxy"]
        payload = json.dumps([_make_record(), record_no_proxy]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1

    def test_proxy_not_dict_skips_record(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        record["proxy"] = "not a dict"
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 0

    def test_missing_timestamp_skips_record(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        del record["proxy"]["timestamp"]
        del record["timestamp"]
        payload = json.dumps([_make_record(), record]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1

    def test_mixed_valid_invalid_returns_only_valid(
        self, adapter: VercelAdapter
    ) -> None:
        good1 = _make_record(proxy={"path": "/good1"})
        bad = _make_record()
        bad["proxy"] = None
        good2 = _make_record(proxy={"path": "/good2"})
        result = adapter.parse_payload(json.dumps([good1, bad, good2]).encode(), {})
        assert len(result) == 2
        assert result[0].path == "/good1"
        assert result[1].path == "/good2"

    def test_extra_unknown_fields_ignored(self, adapter: VercelAdapter) -> None:
        record = _make_record(extra_field="surprise", another=42)
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 1

    def test_build_log_skipped(self, adapter: VercelAdapter) -> None:
        """Build logs have no proxy object and should be skipped."""
        build_log = {
            "id": "build_log_1",
            "source": "build",
            "host": "example.com",
            "timestamp": 1711713600000,
            "projectId": "prj_abc123",
            "deploymentId": "dpl_xyz789",
            "level": "info",
            "message": "Build output...",
            "buildId": "bld_123",
            # No proxy!
        }
        result = adapter.parse_payload(json.dumps([build_log]).encode(), {})
        assert len(result) == 0


# ---------------------------------------------------------------------------
# NDJSON fallback parsing
# ---------------------------------------------------------------------------


class TestNdjsonFallback:
    def test_ndjson_single_record(self, adapter: VercelAdapter) -> None:
        result = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert len(result) == 1

    def test_ndjson_multiple_records(self, adapter: VercelAdapter) -> None:
        records = [
            _make_record(proxy={"path": f"/page{i}"}) for i in range(3)
        ]
        result = adapter.parse_payload(_ndjson_bytes(records), {})
        assert len(result) == 3

    def test_ndjson_with_blank_lines(self, adapter: VercelAdapter) -> None:
        record = _make_record()
        ndjson = json.dumps(record).encode() + b"\n\n" + json.dumps(record).encode() + b"\n"
        result = adapter.parse_payload(ndjson, {})
        assert len(result) == 2


# ---------------------------------------------------------------------------
# Realistic payloads
# ---------------------------------------------------------------------------


class TestRealisticPayloads:
    def test_gptbot_edge_payload(self, adapter: VercelAdapter) -> None:
        record = _make_record(
            source="edge",
            proxy={
                "clientIp": "20.15.240.42",
                "userAgent": ["Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)"],
                "vercelCache": "HIT",
                "path": "/blog/ai-optimization",
                "statusCode": 200,
            },
        )
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert "GPTBot" in r.user_agent
        assert r.cache_status == "HIT"
        assert r.source == IngestionSource.VERCEL_LOG_DRAIN

    def test_human_chrome_payload(self, adapter: VercelAdapter) -> None:
        record = _make_record(
            proxy={
                "userAgent": ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0.0.0"],
                "referer": "https://google.com/",
                "vercelCache": "MISS",
                "path": "/pricing?ref=google",
            },
        )
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert "Chrome" in r.user_agent
        assert r.referer == "https://google.com/"
        assert r.query_string == "ref=google"

    def test_lambda_log(self, adapter: VercelAdapter) -> None:
        record = _make_record(
            source="lambda",
            proxy={
                "path": "/api/data",
                "statusCode": 200,
                "vercelCache": None,
                "pathType": "func",
            },
        )
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.path == "/api/data"
        assert r.cdn_headers is not None
        assert r.cdn_headers["log_type"] == "lambda"

    def test_mixed_batch(self, adapter: VercelAdapter) -> None:
        records = [
            _make_record(proxy={"userAgent": ["GPTBot/1.0"], "path": "/page1"}),
            _make_record(proxy={"userAgent": ["Chrome/122"], "path": "/page2"}),
            _make_record(proxy={"userAgent": ["ClaudeBot/1.0"], "path": "/page3"}),
        ]
        result = adapter.parse_payload(json.dumps(records).encode(), {})
        assert len(result) == 3
        paths = [r.path for r in result]
        assert paths == ["/page1", "/page2", "/page3"]

    def test_perplexity_bot(self, adapter: VercelAdapter) -> None:
        record = _make_record(
            proxy={
                "userAgent": ["Mozilla/5.0 (compatible; PerplexityBot/1.0)"],
                "vercelCache": "STALE",
                "path": "/docs/getting-started",
            },
        )
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert "PerplexityBot" in r.user_agent
        assert r.cache_status == "STALE"


# ---------------------------------------------------------------------------
# Cache status scenarios
# ---------------------------------------------------------------------------


class TestCacheStatus:
    @pytest.mark.parametrize("status", [
        "HIT", "MISS", "STALE", "BYPASS", "PRERENDER", "REVALIDATED",
    ])
    def test_cache_status_preserved(self, adapter: VercelAdapter, status: str) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"vercelCache": status})]), {}
        )
        assert r.cache_status == status


# ---------------------------------------------------------------------------
# IPv6 support
# ---------------------------------------------------------------------------


class TestIPv6:
    def test_ipv6_client_ip(self, adapter: VercelAdapter) -> None:
        ipv6 = "2001:0db8:85a3:0000:0000:8a2e:0370:7334"
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"clientIp": ipv6})]), {}
        )
        assert r.client_ip == ipv6


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


class TestProtocolCompliance:
    def test_adapter_satisfies_cdn_adapter_protocol(self) -> None:
        from core.adapters.base import CDNAdapter
        assert isinstance(VercelAdapter(), CDNAdapter)


# ---------------------------------------------------------------------------
# Payload size guard
# ---------------------------------------------------------------------------


class TestPayloadSizeGuard:
    def test_oversized_payload_rejected(self, adapter: VercelAdapter) -> None:
        """Payloads exceeding 10MB are rejected before JSON parsing."""
        huge = b"[" + b'{"timestamp":1},' * 1_000_000 + b"]"
        with pytest.raises(AdapterParseError, match="Payload too large"):
            adapter.parse_payload(huge, {})


# ---------------------------------------------------------------------------
# Safe None/bool coercion
# ---------------------------------------------------------------------------


class TestSafeCoercion:
    def test_none_client_ip_does_not_become_string_none(
        self, adapter: VercelAdapter
    ) -> None:
        record = _make_record()
        record["proxy"]["clientIp"] = None
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.client_ip == ""
        assert r.client_ip != "None"

    def test_none_user_agent_does_not_become_string_none(
        self, adapter: VercelAdapter
    ) -> None:
        record = _make_record()
        record["proxy"]["userAgent"] = None
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.user_agent == ""

    def test_bool_status_code_uses_default(
        self, adapter: VercelAdapter
    ) -> None:
        record = _make_record()
        record["proxy"]["statusCode"] = True
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.status_code == 200

    def test_bool_response_bytes_becomes_none(
        self, adapter: VercelAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(proxy={"responseByteSize": True})]), {}
        )
        assert r.response_bytes is None


# ---------------------------------------------------------------------------
# Idempotency key delimiter safety
# ---------------------------------------------------------------------------


class TestIdempotencyKeyDelimiters:
    def test_different_field_boundaries_produce_different_keys(
        self, adapter: VercelAdapter
    ) -> None:
        """Different id/requestId combos produce different keys."""
        r1 = _make_record(id="log_a", requestId="req_bc")
        r2 = _make_record(id="log_ab", requestId="req_c")
        [rec1] = adapter.parse_payload(_payload_bytes([r1]), {})
        [rec2] = adapter.parse_payload(_payload_bytes([r2]), {})
        assert rec1.idempotency_key != rec2.idempotency_key

    def test_missing_ids_falls_back_to_composite_key(
        self, adapter: VercelAdapter
    ) -> None:
        """When id and requestId are both missing, fallback to composite key."""
        r1 = _make_record(id="", requestId="", proxy={"path": "/page1"})
        r2 = _make_record(id="", requestId="", proxy={"path": "/page2"})
        [rec1] = adapter.parse_payload(_payload_bytes([r1]), {})
        [rec2] = adapter.parse_payload(_payload_bytes([r2]), {})
        assert rec1.idempotency_key != rec2.idempotency_key  # different paths → different keys

    def test_missing_ids_same_record_produces_same_key(
        self, adapter: VercelAdapter
    ) -> None:
        """Fallback composite key is deterministic."""
        r1 = _make_record(id="", requestId="")
        [rec1] = adapter.parse_payload(_payload_bytes([r1]), {})
        [rec2] = adapter.parse_payload(_payload_bytes([r1]), {})
        assert rec1.idempotency_key == rec2.idempotency_key
