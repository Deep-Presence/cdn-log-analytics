"""Tests for Cloudflare Worker adapter.

Comprehensive test suite covering:
- Basic parsing (single record, batch, empty array)
- All 25 field mappings
- Timestamp parsing (ISO, epoch ms, edge cases)
- Query string normalisation
- Empty-to-None conversion
- CDN headers construction
- Generated fields (source, id, idempotency_key)
- Enrichment fields left as defaults
- Payload-level errors (malformed JSON, non-array)
- Per-record errors (partial batch success)
- Realistic payloads from fixture files
- Cache status scenarios
- Protocol compliance
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from core.adapters.base import AdapterParseError
from core.adapters.cloudflare_worker import CloudflareWorkerAdapter
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def adapter() -> CloudflareWorkerAdapter:
    return CloudflareWorkerAdapter()


def _make_record(**overrides: Any) -> dict[str, Any]:
    """Create a minimal valid Worker record with optional overrides."""
    base: dict[str, Any] = {
        "timestamp": 1711641121847,
        "host": "example.com",
        "method": "GET",
        "path": "/test",
        "query_string": "",
        "client_ip": "203.0.113.42",
        "user_agent": "TestAgent/1.0",
        "referer": None,
        "status_code": 200,
        "response_bytes": 1000,
        "cf_ray": "abc123",
        "cf_country": "US",
        "cache_status": "HIT",
        "sec_fetch_site": None,
        "sec_fetch_dest": None,
        "sec_fetch_mode": None,
        "accept_language": None,
    }
    base.update(overrides)
    return base


def _payload_bytes(records: list[dict[str, Any]]) -> bytes:
    """Convert a list of record dicts to JSON bytes."""
    return json.dumps(records).encode()


# ---------------------------------------------------------------------------
# Basic parsing
# ---------------------------------------------------------------------------


class TestParsePayloadBasic:
    def test_source_is_cloudflare_worker(self, adapter: CloudflareWorkerAdapter) -> None:
        assert adapter.source == IngestionSource.CLOUDFLARE_WORKER

    def test_parses_single_record(self, adapter: CloudflareWorkerAdapter) -> None:
        result = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert len(result) == 1

    def test_parses_batch_of_multiple_records(self, adapter: CloudflareWorkerAdapter) -> None:
        records = [_make_record(path=f"/page{i}") for i in range(5)]
        result = adapter.parse_payload(_payload_bytes(records), {})
        assert len(result) == 5

    def test_empty_array_returns_empty_list(self, adapter: CloudflareWorkerAdapter) -> None:
        result = adapter.parse_payload(b"[]", {})
        assert result == []

    def test_returns_unified_log_record_instances(self, adapter: CloudflareWorkerAdapter) -> None:
        result = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert all(isinstance(r, UnifiedLogRecord) for r in result)


# ---------------------------------------------------------------------------
# Field mapping: CDN edge fields
# ---------------------------------------------------------------------------


class TestFieldMapping:
    def test_host_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(host="blog.example.com")]), {})
        assert r.host == "blog.example.com"

    def test_method_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(method="POST")]), {})
        assert r.method == "POST"

    def test_method_uppercased(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(method="get")]), {})
        assert r.method == "GET"

    def test_path_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(path="/api/v1/health")]), {})
        assert r.path == "/api/v1/health"

    def test_client_ip_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(client_ip="10.0.0.1")]), {})
        assert r.client_ip == "10.0.0.1"

    def test_user_agent_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        ua = "Mozilla/5.0 (compatible; GPTBot/1.0)"
        [r] = adapter.parse_payload(_payload_bytes([_make_record(user_agent=ua)]), {})
        assert r.user_agent == ua

    def test_status_code_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(status_code=404)]), {})
        assert r.status_code == 404

    def test_response_bytes_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(response_bytes=5000)]), {})
        assert r.response_bytes == 5000

    def test_response_bytes_null(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(response_bytes=None)]), {})
        assert r.response_bytes is None

    def test_cache_status_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cache_status="MISS")]), {})
        assert r.cache_status == "MISS"

    def test_country_code_from_cf_country(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cf_country="DE")]), {})
        assert r.country_code == "DE"

    def test_response_time_ms_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(response_time_ms=42)]), {})
        assert r.response_time_ms == 42

    def test_response_time_ms_default_zero(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.response_time_ms == 0

    def test_tls_version_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(tls_version="TLSv1.3")]), {})
        assert r.tls_version == "TLSv1.3"

    def test_http_version_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(http_version="h2")]), {})
        assert r.http_version == "h2"

    def test_cdn_bot_score_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cdn_bot_score=5)]), {})
        assert r.cdn_bot_score == 5

    def test_cdn_bot_score_null(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cdn_bot_score=None)]), {})
        assert r.cdn_bot_score is None

    def test_asn_number_from_asn(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(asn=13335)]), {})
        assert r.asn_number == 13335

    def test_asn_null_when_missing(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.asn_number is None

    def test_content_type_mapped(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(content_type="application/json")]), {}
        )
        assert r.content_type == "application/json"


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------


class TestTimestampParsing:
    def test_epoch_ms_parsed(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(timestamp=1711641121847)]), {})
        assert r.timestamp.year == 2024

    def test_epoch_ms_float_parsed(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(timestamp=1711641121847.5)]), {})
        assert r.timestamp.year == 2024

    def test_iso_string_with_z_suffix(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(timestamp="2024-03-28T18:32:01.847Z")]), {}
        )
        assert r.timestamp.year == 2024
        assert r.timestamp.month == 3
        assert r.timestamp.day == 28
        assert r.timestamp.tzinfo is not None

    def test_iso_string_with_offset(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(timestamp="2024-03-28T18:32:01+00:00")]), {}
        )
        assert r.timestamp.tzinfo is not None

    def test_timestamp_has_utc_timezone(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(timestamp=1711641121847)]), {})
        assert r.timestamp.tzinfo is not None

    def test_epoch_seconds_rejected(self, adapter: CloudflareWorkerAdapter) -> None:
        """Epoch seconds (not ms) should cause the record to be skipped."""
        result = adapter.parse_payload(
            _payload_bytes([_make_record(timestamp=1711641121)]), {}
        )
        assert len(result) == 0

    def test_invalid_timestamp_skips_record(self, adapter: CloudflareWorkerAdapter) -> None:
        result = adapter.parse_payload(
            _payload_bytes([_make_record(timestamp=True)]), {}
        )
        assert len(result) == 0

    def test_missing_timestamp_skips_record(self, adapter: CloudflareWorkerAdapter) -> None:
        record = _make_record()
        del record["timestamp"]
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Query string normalisation
# ---------------------------------------------------------------------------


class TestQueryStringNormalisation:
    def test_strips_leading_question_mark(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string="?foo=bar")]), {}
        )
        assert r.query_string == "foo=bar"

    def test_without_question_mark(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string="foo=bar")]), {}
        )
        assert r.query_string == "foo=bar"

    def test_empty_string_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string="")]), {}
        )
        assert r.query_string is None

    def test_empty_dict_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        """Handles old fixture format where query_string was {}."""
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string={})]), {}
        )
        assert r.query_string is None

    def test_none_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string=None)]), {}
        )
        assert r.query_string is None

    def test_question_mark_only_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(query_string="?")]), {}
        )
        assert r.query_string is None


# ---------------------------------------------------------------------------
# Empty string → None conversions
# ---------------------------------------------------------------------------


class TestEmptyToNoneConversion:
    def test_referer_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(referer="")]), {}
        )
        assert r.referer is None

    def test_referer_nonempty_preserved(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(referer="https://google.com/")]), {}
        )
        assert r.referer == "https://google.com/"

    def test_sec_fetch_site_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(sec_fetch_site="")]), {}
        )
        assert r.sec_fetch_site is None

    def test_sec_fetch_site_nonempty_preserved(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(sec_fetch_site="cross-site")]), {}
        )
        assert r.sec_fetch_site == "cross-site"

    def test_sec_fetch_dest_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(sec_fetch_dest="")]), {}
        )
        assert r.sec_fetch_dest is None

    def test_sec_fetch_mode_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(sec_fetch_mode="")]), {}
        )
        assert r.sec_fetch_mode is None

    def test_accept_language_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(accept_language="")]), {}
        )
        assert r.accept_language is None

    def test_accept_language_nonempty_preserved(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(accept_language="en-GB,en;q=0.9")]), {}
        )
        assert r.accept_language == "en-GB,en;q=0.9"

    def test_cf_country_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(cf_country="")]), {}
        )
        assert r.country_code is None

    def test_cache_status_empty_becomes_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(cache_status="")]), {}
        )
        assert r.cache_status is None


# ---------------------------------------------------------------------------
# CDN headers construction
# ---------------------------------------------------------------------------


class TestCdnHeaders:
    def test_cf_ray_in_cdn_headers(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(cf_ray="abc123-DFW")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["cf_ray"] == "abc123-DFW"

    def test_colo_in_cdn_headers(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(colo="DFW")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["colo"] == "DFW"

    def test_cdn_headers_none_when_no_metadata(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(cf_ray="", colo=None)]), {}
        )
        assert r.cdn_headers is None


# ---------------------------------------------------------------------------
# Generated fields
# ---------------------------------------------------------------------------


class TestGeneratedFields:
    def test_source_always_cloudflare_worker(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.source == IngestionSource.CLOUDFLARE_WORKER

    def test_id_is_uuid(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert isinstance(r.id, uuid.UUID)

    def test_idempotency_key_is_32_char_hex(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert len(r.idempotency_key) == 32
        assert all(c in "0123456789abcdef" for c in r.idempotency_key)

    def test_idempotency_key_deterministic(self, adapter: CloudflareWorkerAdapter) -> None:
        record = _make_record()
        [r1] = adapter.parse_payload(_payload_bytes([record]), {})
        [r2] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r1.idempotency_key == r2.idempotency_key

    def test_idempotency_key_different_for_different_records(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        r1_data = _make_record(path="/page1")
        r2_data = _make_record(path="/page2")
        [r1] = adapter.parse_payload(_payload_bytes([r1_data]), {})
        [r2] = adapter.parse_payload(_payload_bytes([r2_data]), {})
        assert r1.idempotency_key != r2.idempotency_key

    def test_ingested_at_is_recent(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        delta = (datetime.now(UTC) - r.ingested_at).total_seconds()
        assert delta < 5


# ---------------------------------------------------------------------------
# Enrichment fields left as defaults
# ---------------------------------------------------------------------------


class TestEnrichmentFieldsNotSet:
    def test_session_id_empty(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.session_id == ""

    def test_visitor_type_default(self, adapter: CloudflareWorkerAdapter) -> None:
        from core.models.classification import VisitorType

        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.visitor_type == VisitorType.HUMAN_USER

    def test_ai_platform_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.ai_platform is None

    def test_bot_identifier_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.bot_identifier is None

    def test_referer_is_ai_false(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.referer_is_ai is False

    def test_ip_verified_none(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record()]), {})
        assert r.ip_verified is None


# ---------------------------------------------------------------------------
# Payload-level errors
# ---------------------------------------------------------------------------


class TestPayloadErrors:
    def test_malformed_json_raises(self, adapter: CloudflareWorkerAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Invalid JSON"):
            adapter.parse_payload(b"not json at all", {})

    def test_non_array_json_raises(self, adapter: CloudflareWorkerAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected JSON array"):
            adapter.parse_payload(b'{"key": "value"}', {})

    def test_json_string_raises(self, adapter: CloudflareWorkerAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected JSON array"):
            adapter.parse_payload(b'"just a string"', {})

    def test_json_number_raises(self, adapter: CloudflareWorkerAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected JSON array"):
            adapter.parse_payload(b"42", {})

    def test_empty_bytes_raises(self, adapter: CloudflareWorkerAdapter) -> None:
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(b"", {})

    def test_adapter_parse_error_includes_raw_payload(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        try:
            adapter.parse_payload(b"bad json data", {})
        except AdapterParseError as e:
            assert e.raw_payload == b"bad json data"


# ---------------------------------------------------------------------------
# Per-record errors (partial batch success)
# ---------------------------------------------------------------------------


class TestPerRecordErrors:
    def test_non_dict_record_skipped(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(), "not a dict", _make_record(path="/p2")]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 2

    def test_missing_timestamp_skips_record(self, adapter: CloudflareWorkerAdapter) -> None:
        bad = _make_record()
        del bad["timestamp"]
        payload = json.dumps([_make_record(), bad]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1

    def test_invalid_timestamp_type_skips(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(timestamp=True)]).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 0

    def test_mixed_valid_invalid_returns_only_valid(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        good1 = _make_record(path="/good1")
        bad = _make_record(timestamp="not-a-date")
        good2 = _make_record(path="/good2")
        result = adapter.parse_payload(json.dumps([good1, bad, good2]).encode(), {})
        assert len(result) == 2
        assert result[0].path == "/good1"
        assert result[1].path == "/good2"

    def test_extra_unknown_fields_ignored(self, adapter: CloudflareWorkerAdapter) -> None:
        record = _make_record(extra_field="surprise", another=42)
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 1

    def test_missing_optional_fields_use_defaults(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """Old 17-field format without enhanced fields should still parse."""
        record = _make_record()
        # These enhanced fields are missing in old format
        assert "response_time_ms" not in record
        assert "tls_version" not in record
        result = adapter.parse_payload(_payload_bytes([record]), {})
        assert len(result) == 1
        assert result[0].response_time_ms == 0
        assert result[0].tls_version is None
        assert result[0].http_version is None
        assert result[0].cdn_bot_score is None
        assert result[0].asn_number is None


# ---------------------------------------------------------------------------
# Realistic payloads from fixture files
# ---------------------------------------------------------------------------


class TestRealisticPayloads:
    def test_gptbot_payload(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(
            client_ip="20.15.240.42",
            user_agent="Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)",
            cache_status="HIT",
            cf_country="US",
        )]).encode()
        [r] = adapter.parse_payload(payload, {})
        assert "GPTBot" in r.user_agent
        assert r.cache_status == "HIT"
        assert r.country_code == "US"

    def test_human_chrome_payload(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0.0.0",
            referer="https://google.com/",
            sec_fetch_site="cross-site",
            sec_fetch_dest="document",
            sec_fetch_mode="navigate",
            accept_language="en-GB,en;q=0.9",
        )]).encode()
        [r] = adapter.parse_payload(payload, {})
        assert "Chrome" in r.user_agent
        assert r.referer == "https://google.com/"
        assert r.sec_fetch_site == "cross-site"
        assert r.accept_language == "en-GB,en;q=0.9"

    def test_mixed_batch(self, adapter: CloudflareWorkerAdapter) -> None:
        records = [
            _make_record(user_agent="GPTBot/1.0", path="/page1"),
            _make_record(user_agent="Chrome/122", path="/page2"),
            _make_record(user_agent="ClaudeBot/1.0", path="/page3"),
        ]
        result = adapter.parse_payload(json.dumps(records).encode(), {})
        assert len(result) == 3
        paths = [r.path for r in result]
        assert paths == ["/page1", "/page2", "/page3"]

    def test_enhanced_fields_payload(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(
            response_time_ms=42,
            tls_version="TLSv1.3",
            http_version="h2",
            cdn_bot_score=2,
            asn=13335,
            colo="FRA",
            content_type="application/json",
        )]).encode()
        [r] = adapter.parse_payload(payload, {})
        assert r.response_time_ms == 42
        assert r.tls_version == "TLSv1.3"
        assert r.http_version == "h2"
        assert r.cdn_bot_score == 2
        assert r.asn_number == 13335
        assert r.cdn_headers is not None
        assert r.cdn_headers["colo"] == "FRA"
        assert r.content_type == "application/json"

    def test_iso_timestamp_payload(self, adapter: CloudflareWorkerAdapter) -> None:
        payload = json.dumps([_make_record(
            timestamp="2024-03-28T18:32:01.847Z"
        )]).encode()
        [r] = adapter.parse_payload(payload, {})
        assert r.timestamp.year == 2024

    def test_mixed_old_new_format_in_same_batch(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """Old 17-field and new 25-field records in the same batch."""
        old_format = _make_record()
        new_format = _make_record(
            path="/new",
            response_time_ms=50,
            tls_version="TLSv1.3",
            http_version="h2",
            cdn_bot_score=None,
            asn=13335,
            colo="DFW",
            content_type="text/html",
        )
        result = adapter.parse_payload(json.dumps([old_format, new_format]).encode(), {})
        assert len(result) == 2
        assert result[0].response_time_ms == 0  # old format default
        assert result[1].response_time_ms == 50


# ---------------------------------------------------------------------------
# Cache status scenarios
# ---------------------------------------------------------------------------


class TestCacheStatus:
    @pytest.mark.parametrize("status", ["HIT", "MISS", "DYNAMIC", "BYPASS", "EXPIRED", "UNKNOWN"])
    def test_cache_status_preserved(self, adapter: CloudflareWorkerAdapter, status: str) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cache_status=status)]), {})
        assert r.cache_status == status


# ---------------------------------------------------------------------------
# Non-ISO country codes (Codex finding)
# ---------------------------------------------------------------------------


class TestNonStandardCountryCodes:
    def test_xx_unknown_country(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cf_country="XX")]), {})
        assert r.country_code == "XX"

    def test_t1_tor_country(self, adapter: CloudflareWorkerAdapter) -> None:
        [r] = adapter.parse_payload(_payload_bytes([_make_record(cf_country="T1")]), {})
        assert r.country_code == "T1"


# ---------------------------------------------------------------------------
# IPv6 support
# ---------------------------------------------------------------------------


class TestIPv6:
    def test_ipv6_client_ip(self, adapter: CloudflareWorkerAdapter) -> None:
        ipv6 = "2001:0db8:85a3:0000:0000:8a2e:0370:7334"
        [r] = adapter.parse_payload(_payload_bytes([_make_record(client_ip=ipv6)]), {})
        assert r.client_ip == ipv6


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


class TestProtocolCompliance:
    def test_adapter_satisfies_cdn_adapter_protocol(self) -> None:
        from core.adapters.base import CDNAdapter

        assert isinstance(CloudflareWorkerAdapter(), CDNAdapter)


# ---------------------------------------------------------------------------
# Codex review: payload size guard
# ---------------------------------------------------------------------------


class TestPayloadSizeGuard:
    def test_oversized_payload_rejected(self, adapter: CloudflareWorkerAdapter) -> None:
        """Payloads exceeding 10MB are rejected before JSON parsing."""
        huge = b"[" + b'{"timestamp":1},' * 1_000_000 + b"]"
        with pytest.raises(AdapterParseError, match="Payload too large"):
            adapter.parse_payload(huge, {})


# ---------------------------------------------------------------------------
# Codex review: safe None/bool coercion
# ---------------------------------------------------------------------------


class TestSafeCoercion:
    def test_none_client_ip_does_not_become_string_none(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """None in client_ip should become empty string, not 'None'."""
        record = _make_record()
        record["client_ip"] = None
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.client_ip == ""
        assert r.client_ip != "None"

    def test_none_user_agent_does_not_become_string_none(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        record = _make_record()
        record["user_agent"] = None
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.user_agent == ""

    def test_bool_status_code_uses_default(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """Boolean True in status_code should use default 200, not 1."""
        record = _make_record()
        record["status_code"] = True
        [r] = adapter.parse_payload(_payload_bytes([record]), {})
        assert r.status_code == 200

    def test_bool_cdn_bot_score_becomes_none(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """Boolean in cdn_bot_score should become None, not 1."""
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(cdn_bot_score=True)]), {}
        )
        assert r.cdn_bot_score is None

    def test_bool_asn_becomes_none(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _payload_bytes([_make_record(asn=False)]), {}
        )
        assert r.asn_number is None


# ---------------------------------------------------------------------------
# Codex review: idempotency key delimiter safety
# ---------------------------------------------------------------------------


class TestIdempotencyKeyDelimiters:
    def test_different_field_boundaries_produce_different_keys(
        self, adapter: CloudflareWorkerAdapter
    ) -> None:
        """Fields 'a' + 'bc' should differ from 'ab' + 'c'."""
        r1 = _make_record(client_ip="10.0.0.1", path="/abc")
        r2 = _make_record(client_ip="10.0.0.1/", path="abc")
        [rec1] = adapter.parse_payload(_payload_bytes([r1]), {})
        [rec2] = adapter.parse_payload(_payload_bytes([r2]), {})
        assert rec1.idempotency_key != rec2.idempotency_key
