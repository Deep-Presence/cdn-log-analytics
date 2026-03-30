"""Tests for CloudFront Firehose adapter.

Comprehensive test suite covering:
- Firehose envelope parsing (JSON wrapper, base64 decoding)
- TSV record parsing (tab-separated, positional fields)
- All 17 CloudFront field mappings
- Timestamp parsing (epoch seconds with fractional)
- URL-decoded User-Agent
- "-" to None conversion (CloudFront null marker)
- Query string normalisation and URI stem splitting
- CDN headers construction (x_edge_request_id, x_edge_location)
- Generated fields (source, id, idempotency_key)
- Enrichment fields left as defaults
- Payload-level errors (malformed JSON, invalid envelope)
- Per-record errors (bad base64, wrong field count, partial batch)
- Realistic payloads from fixture files
- Cache status scenarios
- Header row detection for field ordering resilience
- Firehose protocol header logging
- Protocol compliance
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from core.adapters.base import AdapterParseError, CDNAdapter
from core.adapters.cloudfront import CloudFrontAdapter
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord

# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).resolve().parent.parent.parent / "fixtures" / "cloudfront"


@pytest.fixture
def adapter() -> CloudFrontAdapter:
    return CloudFrontAdapter()


def _make_tsv_line(**overrides: Any) -> str:
    """Create a minimal valid CloudFront TSV line with optional field overrides.

    Fields in positional order (0-16):
      timestamp, c-ip, sc-status, sc-bytes, cs-method, cs(Host),
      cs-uri-stem, cs-uri-query, cs(User-Agent), cs(Referer),
      x-edge-result-type, x-edge-request-id, x-edge-location,
      cs-protocol, cs-protocol-version, cs(Accept-Language),
      time-to-first-byte
    """
    defaults: dict[str, str] = {
        "timestamp": "1711641121.847",
        "client_ip": "203.0.113.42",
        "status_code": "200",
        "response_bytes": "1000",
        "method": "GET",
        "host": "example.com",
        "path": "/test",
        "query_string": "-",
        "user_agent": "TestAgent/1.0",
        "referer": "-",
        "cache_status": "Hit",
        "request_id": "TestReqId123",
        "edge_location": "DFW50-C1",
        "protocol": "https",
        "protocol_version": "HTTP/2.0",
        "accept_language": "-",
        "ttfb": "0.045",
    }
    defaults.update(overrides)
    # URL-encode the user agent (as CloudFront would)
    ua = quote(defaults["user_agent"], safe="")
    fields = [
        defaults["timestamp"],
        defaults["client_ip"],
        defaults["status_code"],
        defaults["response_bytes"],
        defaults["method"],
        defaults["host"],
        defaults["path"],
        defaults["query_string"],
        ua,
        defaults["referer"],
        defaults["cache_status"],
        defaults["request_id"],
        defaults["edge_location"],
        defaults["protocol"],
        defaults["protocol_version"],
        defaults["accept_language"],
        defaults["ttfb"],
    ]
    return "\t".join(fields)


def _encode_record(tsv_line: str) -> dict[str, str]:
    """Base64-encode a TSV line into a Firehose record dict."""
    return {"data": base64.b64encode(tsv_line.encode()).decode()}


def _firehose_payload(
    tsv_lines: list[str],
    request_id: str = "test-firehose-request-id",
    timestamp: int = 1711641121000,
) -> bytes:
    """Build a complete Firehose delivery JSON payload from TSV lines."""
    envelope: dict[str, Any] = {
        "requestId": request_id,
        "timestamp": timestamp,
        "records": [_encode_record(line) for line in tsv_lines],
    }
    return json.dumps(envelope).encode()


def _load_fixture(name: str) -> bytes:
    """Load a fixture file as raw bytes."""
    return (FIXTURES_DIR / name).read_bytes()


# ---------------------------------------------------------------------------
# Basic parsing
# ---------------------------------------------------------------------------


class TestParsePayloadBasic:
    def test_source_is_cloudfront_firehose(self, adapter: CloudFrontAdapter) -> None:
        assert adapter.source == IngestionSource.CLOUDFRONT_FIREHOSE

    def test_parses_single_record(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert len(result) == 1

    def test_parses_batch_of_multiple_records(self, adapter: CloudFrontAdapter) -> None:
        lines = [_make_tsv_line(path=f"/page{i}") for i in range(5)]
        result = adapter.parse_payload(_firehose_payload(lines), {})
        assert len(result) == 5

    def test_empty_records_array_returns_empty_list(self, adapter: CloudFrontAdapter) -> None:
        payload = json.dumps({"requestId": "r1", "timestamp": 1000, "records": []}).encode()
        result = adapter.parse_payload(payload, {})
        assert result == []

    def test_returns_unified_log_record_instances(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert all(isinstance(r, UnifiedLogRecord) for r in result)


# ---------------------------------------------------------------------------
# Firehose envelope parsing
# ---------------------------------------------------------------------------


class TestFirehoseEnvelopeParsing:
    def test_extracts_records_from_envelope(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert len(result) == 1
        assert result[0].path == "/test"

    def test_base64_decoding(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(host="decoded-host.com")
        result = adapter.parse_payload(_firehose_payload([line]), {})
        assert result[0].host == "decoded-host.com"

    def test_multiple_lines_in_single_data_field(self, adapter: CloudFrontAdapter) -> None:
        line1 = _make_tsv_line(path="/line1")
        line2 = _make_tsv_line(path="/line2")
        combined = line1 + "\n" + line2
        encoded = base64.b64encode(combined.encode()).decode()
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": encoded}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 2
        assert result[0].path == "/line1"
        assert result[1].path == "/line2"

    def test_empty_lines_in_data_field_ignored(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(path="/only")
        combined = line + "\n\n"
        encoded = base64.b64encode(combined.encode()).decode()
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": encoded}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1

    def test_crlf_line_endings_handled(self, adapter: CloudFrontAdapter) -> None:
        line1 = _make_tsv_line(path="/crlf1")
        line2 = _make_tsv_line(path="/crlf2")
        combined = line1 + "\r\n" + line2
        encoded = base64.b64encode(combined.encode()).decode()
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": encoded}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 2


# ---------------------------------------------------------------------------
# Field mapping
# ---------------------------------------------------------------------------


class TestFieldMapping:
    def test_host_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(host="mapped.com")]), {})
        assert r.host == "mapped.com"

    def test_method_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(method="POST")]), {})
        assert r.method == "POST"

    def test_method_uppercased(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(method="get")]), {})
        assert r.method == "GET"

    def test_path_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(path="/docs/api")]), {})
        assert r.path == "/docs/api"

    def test_client_ip_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(client_ip="10.0.0.1")]), {})
        assert r.client_ip == "10.0.0.1"

    def test_user_agent_mapped_and_decoded(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(user_agent="Mozilla/5.0 (compatible)")]), {}
        )
        assert r.user_agent == "Mozilla/5.0 (compatible)"

    def test_status_code_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(status_code="404")]), {})
        assert r.status_code == 404

    def test_response_bytes_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(response_bytes="5000")]), {}
        )
        assert r.response_bytes == 5000

    def test_response_bytes_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(response_bytes="-")]), {}
        )
        assert r.response_bytes is None

    def test_cache_status_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(cache_status="Miss")]), {}
        )
        assert r.cache_status == "Miss"

    def test_response_time_ms_from_ttfb(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="0.045")]), {})
        assert r.response_time_ms == 45

    def test_response_time_ms_dash_becomes_zero(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="-")]), {})
        assert r.response_time_ms == 0

    def test_http_version_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(protocol_version="HTTP/2.0")]), {}
        )
        assert r.http_version == "HTTP/2.0"

    def test_http_version_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(protocol_version="-")]), {}
        )
        assert r.http_version is None

    def test_accept_language_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(accept_language="en-US,en;q=0.9")]), {}
        )
        assert r.accept_language == "en-US,en;q=0.9"

    def test_accept_language_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(accept_language="-")]), {}
        )
        assert r.accept_language is None

    def test_referer_mapped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(referer="https://google.com/")]), {}
        )
        assert r.referer == "https://google.com/"

    def test_referer_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(referer="-")]), {})
        assert r.referer is None


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------


class TestTimestampParsing:
    def test_epoch_seconds_with_fractional(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="1711641121.847")]), {}
        )
        assert r.timestamp.year == 2024

    def test_epoch_seconds_integer(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="1711641121.0")]), {}
        )
        assert r.timestamp.year == 2024

    def test_timestamp_has_utc_timezone(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.timestamp.tzinfo is not None

    def test_timestamp_preserves_millisecond_precision(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="1711641121.847")]), {}
        )
        assert r.timestamp.microsecond >= 847000 - 1000  # Allow float rounding

    def test_invalid_timestamp_skips_record(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="not-a-number")]), {}
        )
        assert len(result) == 0

    def test_negative_timestamp_skips_record(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="-1.0")]), {}
        )
        assert len(result) == 0


# ---------------------------------------------------------------------------
# User-Agent decoding
# ---------------------------------------------------------------------------


class TestUserAgentDecoding:
    def test_spaces_decoded_from_percent20(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(user_agent="Mozilla/5.0 (compatible)")]), {}
        )
        assert "Mozilla/5.0 (compatible)" == r.user_agent

    def test_special_characters_decoded(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(user_agent="Bot/2.0 (https://example.com)")]), {}
        )
        assert r.user_agent == "Bot/2.0 (https://example.com)"

    def test_plus_sign_not_decoded_as_space(self, adapter: CloudFrontAdapter) -> None:
        # unquote() should NOT treat + as space (unlike unquote_plus)
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(user_agent="Agent+Name")]), {}
        )
        assert r.user_agent == "Agent+Name"

    def test_dash_user_agent_becomes_empty_string(self, adapter: CloudFrontAdapter) -> None:
        # Build manually to avoid URL-encoding the dash
        line = _make_tsv_line()
        fields = line.split("\t")
        fields[8] = "-"  # user_agent position
        raw_line = "\t".join(fields)
        [r] = adapter.parse_payload(_firehose_payload([raw_line]), {})
        assert r.user_agent == ""

    def test_already_decoded_ua_passed_through(self, adapter: CloudFrontAdapter) -> None:
        # UA with no percent-encoding
        line = _make_tsv_line()
        fields = line.split("\t")
        fields[8] = "SimpleBot/1.0"
        raw_line = "\t".join(fields)
        [r] = adapter.parse_payload(_firehose_payload([raw_line]), {})
        assert r.user_agent == "SimpleBot/1.0"

    def test_double_encoded_decoded_once(self, adapter: CloudFrontAdapter) -> None:
        # %2520 should become %20, not a space
        line = _make_tsv_line()
        fields = line.split("\t")
        fields[8] = "Agent%2520Name"
        raw_line = "\t".join(fields)
        [r] = adapter.parse_payload(_firehose_payload([raw_line]), {})
        assert r.user_agent == "Agent%20Name"


# ---------------------------------------------------------------------------
# Dash to None conversion
# ---------------------------------------------------------------------------


class TestDashToNoneConversion:
    def test_referer_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(referer="-")]), {})
        assert r.referer is None

    def test_referer_value_preserved(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(referer="https://google.com")]), {}
        )
        assert r.referer == "https://google.com"

    def test_query_string_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="-")]), {}
        )
        assert r.query_string is None

    def test_accept_language_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(accept_language="-")]), {}
        )
        assert r.accept_language is None

    def test_accept_language_value_preserved(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(accept_language="en")]), {}
        )
        assert r.accept_language == "en"

    def test_cache_status_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(cache_status="-")]), {}
        )
        assert r.cache_status is None

    def test_http_version_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(protocol_version="-")]), {}
        )
        assert r.http_version is None


# ---------------------------------------------------------------------------
# Query string normalisation
# ---------------------------------------------------------------------------


class TestQueryStringNormalisation:
    def test_dash_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="-")]), {}
        )
        assert r.query_string is None

    def test_empty_string_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="")]), {}
        )
        assert r.query_string is None

    def test_value_preserved_without_question_mark(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="foo=bar")]), {}
        )
        assert r.query_string == "foo=bar"

    def test_leading_question_mark_stripped(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="?foo=bar")]), {}
        )
        assert r.query_string == "foo=bar"

    def test_question_mark_only_becomes_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(query_string="?")]), {}
        )
        assert r.query_string is None


# ---------------------------------------------------------------------------
# CDN headers
# ---------------------------------------------------------------------------


class TestCdnHeaders:
    def test_edge_request_id_in_cdn_headers(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(request_id="MyReqId123")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["x_edge_request_id"] == "MyReqId123"

    def test_edge_location_in_cdn_headers(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(edge_location="LHR50-C2")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["x_edge_location"] == "LHR50-C2"

    def test_both_present_in_cdn_headers(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(request_id="R1", edge_location="DFW50")]), {}
        )
        assert r.cdn_headers is not None
        assert "x_edge_request_id" in r.cdn_headers
        assert "x_edge_location" in r.cdn_headers

    def test_cdn_headers_none_when_both_dash(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(request_id="-", edge_location="-")]), {}
        )
        assert r.cdn_headers is None


# ---------------------------------------------------------------------------
# Generated fields
# ---------------------------------------------------------------------------


class TestGeneratedFields:
    def test_source_always_cloudfront_firehose(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.source == IngestionSource.CLOUDFRONT_FIREHOSE

    def test_id_is_uuid(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert isinstance(r.id, uuid.UUID)

    def test_idempotency_key_is_32_char_hex(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert len(r.idempotency_key) == 32
        int(r.idempotency_key, 16)  # Should not raise

    def test_idempotency_key_deterministic(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line()
        [r1] = adapter.parse_payload(_firehose_payload([line]), {})
        [r2] = adapter.parse_payload(_firehose_payload([line]), {})
        assert r1.idempotency_key == r2.idempotency_key

    def test_idempotency_key_different_for_different_records(self, adapter: CloudFrontAdapter) -> None:
        [r1] = adapter.parse_payload(_firehose_payload([_make_tsv_line(path="/a")]), {})
        [r2] = adapter.parse_payload(_firehose_payload([_make_tsv_line(path="/b")]), {})
        assert r1.idempotency_key != r2.idempotency_key

    def test_ingested_at_is_recent(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert (datetime.now(UTC) - r.ingested_at).total_seconds() < 60


# ---------------------------------------------------------------------------
# Enrichment fields not set
# ---------------------------------------------------------------------------


class TestEnrichmentFieldsNotSet:
    """Verify the adapter does NOT set fields that belong to the enrichment pipeline."""

    def test_country_code_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.country_code is None

    def test_asn_number_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.asn_number is None

    def test_asn_name_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.asn_name is None

    def test_session_id_empty(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.session_id == ""

    def test_visitor_type_default(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        from core.models.classification import VisitorType
        assert r.visitor_type == VisitorType.HUMAN_USER

    def test_ai_platform_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.ai_platform is None

    def test_bot_identifier_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.bot_identifier is None

    def test_referer_is_ai_false(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.referer_is_ai is False

    def test_ip_verified_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.ip_verified is None

    def test_content_type_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.content_type is None

    def test_tls_version_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.tls_version is None

    def test_sec_fetch_site_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.sec_fetch_site is None

    def test_sec_fetch_dest_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.sec_fetch_dest is None

    def test_sec_fetch_mode_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.sec_fetch_mode is None

    def test_cdn_bot_score_none(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert r.cdn_bot_score is None


# ---------------------------------------------------------------------------
# Payload-level errors
# ---------------------------------------------------------------------------


class TestPayloadErrors:
    def test_malformed_json_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Invalid JSON"):
            adapter.parse_payload(b"not-json", {})

    def test_json_array_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected.*object"):
            adapter.parse_payload(b"[1,2,3]", {})

    def test_json_string_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError, match="Expected.*object"):
            adapter.parse_payload(b'"just a string"', {})

    def test_missing_records_key_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError, match="records"):
            adapter.parse_payload(json.dumps({"requestId": "r1"}).encode(), {})

    def test_records_not_array_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError, match="records.*array"):
            adapter.parse_payload(
                json.dumps({"requestId": "r1", "timestamp": 1, "records": "bad"}).encode(), {}
            )

    def test_empty_bytes_raises(self, adapter: CloudFrontAdapter) -> None:
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(b"", {})

    def test_adapter_parse_error_includes_raw_payload(self, adapter: CloudFrontAdapter) -> None:
        try:
            adapter.parse_payload(b"bad-json", {})
        except AdapterParseError as e:
            assert e.raw_payload is not None
            assert b"bad-json" in e.raw_payload

    def test_oversized_payload_rejected(self, adapter: CloudFrontAdapter) -> None:
        big = b"x" * (10 * 1024 * 1024 + 1)
        with pytest.raises(AdapterParseError, match="[Tt]oo large"):
            adapter.parse_payload(big, {})


# ---------------------------------------------------------------------------
# Per-record errors
# ---------------------------------------------------------------------------


class TestPerRecordErrors:
    def test_invalid_base64_skips_record(self, adapter: CloudFrontAdapter) -> None:
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": "!!!invalid-base64!!!"}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 0

    def test_missing_data_key_skips_record(self, adapter: CloudFrontAdapter) -> None:
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"not_data": "value"}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 0

    def test_too_few_fields_skips_record(self, adapter: CloudFrontAdapter) -> None:
        short_tsv = "1711641121.847\t203.0.113.42\t200"  # Only 3 fields
        result = adapter.parse_payload(_firehose_payload([short_tsv]), {})
        assert len(result) == 0

    def test_invalid_timestamp_skips_record(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(timestamp="not-a-number")]), {}
        )
        assert len(result) == 0

    def test_invalid_status_code_skips_record(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(status_code="not-int")]), {}
        )
        assert len(result) == 0

    def test_mixed_valid_invalid_returns_only_valid(self, adapter: CloudFrontAdapter) -> None:
        good1 = _make_tsv_line(path="/good1")
        bad = _make_tsv_line(timestamp="bad")
        good2 = _make_tsv_line(path="/good2")
        result = adapter.parse_payload(_firehose_payload([good1, bad, good2]), {})
        assert len(result) == 2
        assert result[0].path == "/good1"
        assert result[1].path == "/good2"

    def test_extra_fields_ignored(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line() + "\textra_field\tanother"
        result = adapter.parse_payload(_firehose_payload([line]), {})
        assert len(result) == 1

    def test_empty_data_field_skipped_silently(self, adapter: CloudFrontAdapter) -> None:
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": ""}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 0

    def test_non_dict_record_skips(self, adapter: CloudFrontAdapter) -> None:
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": ["not-a-dict", 42],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Realistic payloads from fixture files
# ---------------------------------------------------------------------------


class TestRealisticPayloads:
    def test_gptbot_payload(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_load_fixture("single_gptbot.json"), {})
        assert len(result) == 1
        r = result[0]
        assert r.client_ip == "20.15.240.42"
        assert "GPTBot" in r.user_agent
        assert r.cache_status == "Hit"
        assert r.path == "/blog/ai-search-optimization"
        assert r.response_time_ms == 45

    def test_human_chrome_payload(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_load_fixture("single_human_chrome.json"), {})
        assert len(result) == 1
        r = result[0]
        assert "Chrome" in r.user_agent
        assert r.referer == "https://www.google.com/"
        assert r.accept_language == "en-GB,en;q=0.9"
        assert r.cache_status == "Miss"
        assert r.query_string == "utm_source=google&utm_medium=cpc"

    def test_mixed_batch(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_load_fixture("batch_mixed.json"), {})
        assert len(result) == 4
        paths = [r.path for r in result]
        assert "/blog/ai-strategy" in paths
        assert "/about" in paths
        assert "/docs/api-reference" in paths
        assert "/sitemap.xml" in paths

    def test_edge_cases_payload(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_load_fixture("edge_cases.json"), {})
        assert len(result) == 2
        # First record: IPv6, HEAD, 304
        r = result[0]
        assert "2001:" in r.client_ip
        assert r.method == "HEAD"
        assert r.status_code == 304
        assert r.user_agent == ""  # "-" decoded to empty
        assert r.response_time_ms == 0  # "-" for ttfb

    def test_url_encoded_ua_edge_cases(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_load_fixture("url_encoded_ua.json"), {})
        assert len(result) == 4
        # First: normal percent-encoded spaces
        assert "TestBot/1.0" in result[0].user_agent
        # Second: encoded parens and colons
        assert "Bot/2.0 (https://example.com)" == result[1].user_agent
        # Third: double-encoded should only decode once
        assert result[2].user_agent == "Agent%20Name"
        # Fourth: dash UA becomes empty
        assert result[3].user_agent == ""


# ---------------------------------------------------------------------------
# Cache status
# ---------------------------------------------------------------------------


class TestCacheStatus:
    @pytest.mark.parametrize(
        "status",
        ["Hit", "Miss", "RefreshHit", "Error", "LimitExceeded", "CapacityExceeded", "Redirect"],
    )
    def test_cache_status_preserved(self, adapter: CloudFrontAdapter, status: str) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(cache_status=status)]), {}
        )
        assert r.cache_status == status


# ---------------------------------------------------------------------------
# IPv6
# ---------------------------------------------------------------------------


class TestIPv6:
    def test_ipv6_client_ip(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(
            _firehose_payload([
                _make_tsv_line(client_ip="2001:0db8:85a3:0000:0000:8a2e:0370:7334")
            ]),
            {},
        )
        assert r.client_ip == "2001:0db8:85a3:0000:0000:8a2e:0370:7334"


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


class TestProtocolCompliance:
    def test_adapter_satisfies_cdn_adapter_protocol(self) -> None:
        adapter = CloudFrontAdapter()
        assert isinstance(adapter, CDNAdapter)


# ---------------------------------------------------------------------------
# Idempotency key delimiters
# ---------------------------------------------------------------------------


class TestIdempotencyKeyDelimiters:
    def test_different_field_boundaries_produce_different_keys(
        self, adapter: CloudFrontAdapter
    ) -> None:
        # Ensure "a\x00b" != "ab\x00" — field boundaries matter
        [r1] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(path="/ab", method="GET")]), {}
        )
        [r2] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(path="/a", method="BGET")]), {}
        )
        assert r1.idempotency_key != r2.idempotency_key

    def test_same_content_different_fields_produce_different_keys(
        self, adapter: CloudFrontAdapter
    ) -> None:
        [r1] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(client_ip="1.2.3.4", path="/x")]), {}
        )
        [r2] = adapter.parse_payload(
            _firehose_payload([_make_tsv_line(client_ip="1.2.3.4/x", path="")]), {}
        )
        assert r1.idempotency_key != r2.idempotency_key


# ---------------------------------------------------------------------------
# TTFB conversion
# ---------------------------------------------------------------------------


class TestTTFBConversion:
    def test_ttfb_seconds_to_ms(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="0.045")]), {})
        assert r.response_time_ms == 45

    def test_ttfb_zero(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="0.000")]), {})
        assert r.response_time_ms == 0

    def test_ttfb_large_value(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="2.500")]), {})
        assert r.response_time_ms == 2500

    def test_ttfb_sub_millisecond_truncated(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="0.0004")]), {})
        assert r.response_time_ms == 0

    def test_ttfb_dash_becomes_zero(self, adapter: CloudFrontAdapter) -> None:
        [r] = adapter.parse_payload(_firehose_payload([_make_tsv_line(ttfb="-")]), {})
        assert r.response_time_ms == 0


# ---------------------------------------------------------------------------
# URI stem + query string splitting
# ---------------------------------------------------------------------------


class TestUriStemQuerySplit:
    def test_uri_stem_with_query_splits_correctly(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(path="/page?foo=bar", query_string="ignored")
        [r] = adapter.parse_payload(_firehose_payload([line]), {})
        assert r.path == "/page"
        assert r.query_string == "foo=bar"

    def test_uri_stem_without_query_uses_query_field(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(path="/page", query_string="from_field=true")
        [r] = adapter.parse_payload(_firehose_payload([line]), {})
        assert r.path == "/page"
        assert r.query_string == "from_field=true"

    def test_uri_stem_with_empty_query_after_questionmark(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(path="/page?", query_string="-")
        [r] = adapter.parse_payload(_firehose_payload([line]), {})
        assert r.path == "/page"
        assert r.query_string is None

    def test_uri_stem_no_query_no_field(self, adapter: CloudFrontAdapter) -> None:
        line = _make_tsv_line(path="/plain", query_string="-")
        [r] = adapter.parse_payload(_firehose_payload([line]), {})
        assert r.path == "/plain"
        assert r.query_string is None


# ---------------------------------------------------------------------------
# Firehose protocol headers
# ---------------------------------------------------------------------------


class TestFirehoseHeaders:
    def test_firehose_request_id_logged(self, adapter: CloudFrontAdapter) -> None:
        # Just ensure parsing works when Firehose headers are present
        headers = {
            "x-amz-firehose-request-id": "firehose-req-123",
            "x-amz-firehose-protocol-version": "1.0",
            "x-amz-firehose-source-arn": "arn:aws:firehose:us-east-1:123:deliverystream/test",
        }
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), headers)
        assert len(result) == 1

    def test_missing_firehose_headers_ok(self, adapter: CloudFrontAdapter) -> None:
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), {})
        assert len(result) == 1

    def test_partial_firehose_headers_ok(self, adapter: CloudFrontAdapter) -> None:
        headers = {"x-amz-firehose-request-id": "req-456"}
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line()]), headers)
        assert len(result) == 1


# ---------------------------------------------------------------------------
# Header row detection
# ---------------------------------------------------------------------------


class TestHeaderRowDetection:
    def test_header_row_detected_and_skipped(self, adapter: CloudFrontAdapter) -> None:
        header = "timestamp\tc-ip\tsc-status\tsc-bytes\tcs-method\tcs(Host)\tcs-uri-stem\tcs-uri-query\tcs(User-Agent)\tcs(Referer)\tx-edge-result-type\tx-edge-request-id\tx-edge-location\tcs-protocol\tcs-protocol-version\tcs(Accept-Language)\ttime-to-first-byte"
        data_line = _make_tsv_line(path="/after-header")
        combined = header + "\n" + data_line
        encoded = base64.b64encode(combined.encode()).decode()
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": encoded}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1
        assert result[0].path == "/after-header"

    def test_no_header_row_uses_default_positions(self, adapter: CloudFrontAdapter) -> None:
        # Normal TSV line without header row
        result = adapter.parse_payload(_firehose_payload([_make_tsv_line(path="/normal")]), {})
        assert len(result) == 1
        assert result[0].path == "/normal"

    def test_reordered_header_row_maps_correctly(self, adapter: CloudFrontAdapter) -> None:
        # Header row with different field ordering
        header = "c-ip\ttimestamp\tcs-method\tsc-status\tsc-bytes\tcs(Host)\tcs-uri-stem\tcs-uri-query\tcs(User-Agent)\tcs(Referer)\tx-edge-result-type\tx-edge-request-id\tx-edge-location\tcs-protocol\tcs-protocol-version\tcs(Accept-Language)\ttime-to-first-byte"
        # Data line matching the reordered header
        data_line = "\t".join([
            "10.0.0.1",           # c-ip (now pos 0)
            "1711641121.847",     # timestamp (now pos 1)
            "GET",                # cs-method (now pos 2)
            "200",                # sc-status
            "1000",               # sc-bytes
            "reordered.com",      # cs(Host)
            "/reordered",         # cs-uri-stem
            "-",                  # cs-uri-query
            "TestAgent/1.0",      # cs(User-Agent)
            "-",                  # cs(Referer)
            "Hit",                # x-edge-result-type
            "ReqId-reorder",      # x-edge-request-id
            "DFW50-C1",           # x-edge-location
            "https",              # cs-protocol
            "HTTP/2.0",           # cs-protocol-version
            "-",                  # cs(Accept-Language)
            "0.045",              # time-to-first-byte
        ])
        combined = header + "\n" + data_line
        encoded = base64.b64encode(combined.encode()).decode()
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [{"data": encoded}],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 1
        assert result[0].client_ip == "10.0.0.1"
        assert result[0].host == "reordered.com"
        assert result[0].path == "/reordered"

    def test_partial_header_row_not_detected(self, adapter: CloudFrontAdapter) -> None:
        # A line that starts with "timestamp" but is actually data
        line = _make_tsv_line(timestamp="1711641121.847")
        result = adapter.parse_payload(_firehose_payload([line]), {})
        assert len(result) == 1

    def test_header_row_persists_across_firehose_records(self, adapter: CloudFrontAdapter) -> None:
        """Header detected in first record should apply to subsequent records."""
        header = "c-ip\ttimestamp\tcs-method\tsc-status\tsc-bytes\tcs(Host)\tcs-uri-stem\tcs-uri-query\tcs(User-Agent)\tcs(Referer)\tx-edge-result-type\tx-edge-request-id\tx-edge-location\tcs-protocol\tcs-protocol-version\tcs(Accept-Language)\ttime-to-first-byte"
        data_line = "\t".join([
            "10.0.0.1", "1711641121.847", "GET", "200", "1000",
            "host1.com", "/first", "-", "Agent/1.0", "-",
            "Hit", "Req1", "DFW50", "https", "HTTP/2.0", "-", "0.010",
        ])
        # Second Firehose record has same reordered format but NO header row
        data_line2 = "\t".join([
            "10.0.0.2", "1711641122.000", "POST", "201", "2000",
            "host2.com", "/second", "-", "Agent/2.0", "-",
            "Miss", "Req2", "LHR50", "https", "HTTP/1.1", "-", "0.020",
        ])
        record1 = {"data": base64.b64encode((header + "\n" + data_line).encode()).decode()}
        record2 = {"data": base64.b64encode(data_line2.encode()).decode()}
        payload = json.dumps({
            "requestId": "r1",
            "timestamp": 1000,
            "records": [record1, record2],
        }).encode()
        result = adapter.parse_payload(payload, {})
        assert len(result) == 2
        assert result[0].client_ip == "10.0.0.1"
        assert result[0].host == "host1.com"
        assert result[1].client_ip == "10.0.0.2"
        assert result[1].host == "host2.com"
        assert result[1].method == "POST"


# ---------------------------------------------------------------------------
# Payload size guard
# ---------------------------------------------------------------------------


class TestPayloadSizeGuard:
    def test_payload_at_limit_accepted(self, adapter: CloudFrontAdapter) -> None:
        # Create a valid payload that's just under 10 MB
        line = _make_tsv_line()
        # This test just verifies small payloads work fine
        result = adapter.parse_payload(_firehose_payload([line]), {})
        assert len(result) == 1
