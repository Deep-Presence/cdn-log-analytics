"""Tests for Cloudflare Logpush adapter.

Comprehensive test suite covering:
- Basic parsing (single record, batch, empty body)
- NDJSON-specific parsing (blank lines, trailing newlines, CRLF)
- All field mappings (PascalCase Logpush → unified schema)
- URI parsing (combined path + query from ClientRequestURI)
- Timestamp parsing (nanosecond epoch, millisecond epoch, RFC 3339)
- Response time computation from EdgeStart/EdgeEnd timestamps
- ClientRequestHeaders extraction (Sec-Fetch-*, Accept-Language)
- Empty-to-None conversion
- CDN headers construction (RayID, EdgeColoCode, BotScoreSrc, WAFAction)
- Generated fields (source, id, idempotency_key)
- Enrichment fields left as defaults (except asn_name from Logpush)
- Payload-level errors (all-lines-fail, oversized)
- Per-record errors (partial batch success)
- Realistic payloads from fixture files
- Cache status scenarios
- Protocol compliance
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from core.adapters.base import AdapterParseError, CDNAdapter
from core.adapters.cloudflare_logpush import CloudflareLogpushAdapter
from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures" / "cloudflare_logpush"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def adapter() -> CloudflareLogpushAdapter:
    return CloudflareLogpushAdapter()


def _make_record(**overrides: Any) -> dict[str, Any]:
    """Create a minimal valid Logpush record with optional overrides."""
    base: dict[str, Any] = {
        "EdgeStartTimestamp": 1711641121847000000,
        "EdgeEndTimestamp": 1711641121892000000,
        "ClientRequestHost": "example.com",
        "ClientRequestMethod": "GET",
        "ClientRequestURI": "/test",
        "ClientIP": "203.0.113.42",
        "ClientRequestUserAgent": "TestAgent/1.0",
        "ClientRequestReferer": None,
        "EdgeResponseStatus": 200,
        "EdgeResponseBytes": 1000,
        "RayID": "abc123def456-DFW",
        "ClientCountry": "US",
        "CacheCacheStatus": "HIT",
    }
    base.update(overrides)
    return base


def _ndjson_bytes(records: list[dict[str, Any]]) -> bytes:
    """Convert a list of record dicts to NDJSON bytes."""
    lines = [json.dumps(r) for r in records]
    return "\n".join(lines).encode()


def _load_ndjson_fixture(filename: str) -> bytes:
    """Load an NDJSON fixture file as raw bytes."""
    return (FIXTURES_DIR / filename).read_bytes()


# ---------------------------------------------------------------------------
# Basic parsing
# ---------------------------------------------------------------------------


class TestParsePayloadBasic:
    def test_source_is_cloudflare_logpush(self, adapter: CloudflareLogpushAdapter) -> None:
        assert adapter.source == IngestionSource.CLOUDFLARE_LOGPUSH

    def test_parses_single_record(self, adapter: CloudflareLogpushAdapter) -> None:
        result = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert len(result) == 1

    def test_parses_batch_of_multiple_records(self, adapter: CloudflareLogpushAdapter) -> None:
        records = [_make_record(ClientRequestURI=f"/page{i}") for i in range(5)]
        result = adapter.parse_payload(_ndjson_bytes(records), {})
        assert len(result) == 5

    def test_empty_body_returns_empty_list(self, adapter: CloudflareLogpushAdapter) -> None:
        """Empty body is valid for Logpush (ownership verification)."""
        result = adapter.parse_payload(b"", {})
        assert result == []

    def test_whitespace_only_body_returns_empty_list(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        result = adapter.parse_payload(b"  \n  \n  ", {})
        assert result == []

    def test_returns_unified_log_record_instances(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        result = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert all(isinstance(r, UnifiedLogRecord) for r in result)


# ---------------------------------------------------------------------------
# NDJSON-specific parsing
# ---------------------------------------------------------------------------


class TestNDJSONParsing:
    def test_blank_lines_skipped(self, adapter: CloudflareLogpushAdapter) -> None:
        body = json.dumps(_make_record()).encode() + b"\n\n" + json.dumps(_make_record()).encode()
        result = adapter.parse_payload(body, {})
        assert len(result) == 2

    def test_trailing_newline_handled(self, adapter: CloudflareLogpushAdapter) -> None:
        body = json.dumps(_make_record()).encode() + b"\n"
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_multiple_trailing_newlines(self, adapter: CloudflareLogpushAdapter) -> None:
        body = json.dumps(_make_record()).encode() + b"\n\n\n"
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_carriage_return_line_feeds(self, adapter: CloudflareLogpushAdapter) -> None:
        r1 = json.dumps(_make_record(ClientRequestURI="/a"))
        r2 = json.dumps(_make_record(ClientRequestURI="/b"))
        body = f"{r1}\r\n{r2}\r\n".encode()
        result = adapter.parse_payload(body, {})
        assert len(result) == 2

    def test_single_line_no_trailing_newline(self, adapter: CloudflareLogpushAdapter) -> None:
        body = json.dumps(_make_record()).encode()
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_invalid_json_line_skipped_valid_lines_parsed(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        valid = json.dumps(_make_record())
        body = f"{valid}\nNOT_JSON\n{valid}\n".encode()
        result = adapter.parse_payload(body, {})
        assert len(result) == 2


# ---------------------------------------------------------------------------
# Field mapping
# ---------------------------------------------------------------------------


class TestFieldMapping:
    def test_host_from_client_request_host(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHost="blog.example.com")]), {}
        )
        assert r.host == "blog.example.com"

    def test_method_from_client_request_method(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestMethod="POST")]), {}
        )
        assert r.method == "POST"

    def test_method_uppercased(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestMethod="get")]), {}
        )
        assert r.method == "GET"

    def test_path_from_client_request_uri(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/blog/post")]), {}
        )
        assert r.path == "/blog/post"

    def test_client_ip_from_client_ip(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientIP="10.0.0.1")]), {}
        )
        assert r.client_ip == "10.0.0.1"

    def test_user_agent_from_client_request_user_agent(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestUserAgent="GPTBot/1.0")]), {}
        )
        assert r.user_agent == "GPTBot/1.0"

    def test_status_code_from_edge_response_status(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseStatus=404)]), {}
        )
        assert r.status_code == 404

    def test_response_bytes_from_edge_response_bytes(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseBytes=5000)]), {}
        )
        assert r.response_bytes == 5000

    def test_response_bytes_null(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseBytes=None)]), {}
        )
        assert r.response_bytes is None

    def test_cache_status_from_cache_cache_status(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(CacheCacheStatus="MISS")]), {}
        )
        assert r.cache_status == "MISS"

    def test_country_code_from_client_country(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientCountry="DE")]), {}
        )
        assert r.country_code == "DE"

    def test_tls_version_from_client_ssl_protocol(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientSSLProtocol="TLSv1.3")]), {}
        )
        assert r.tls_version == "TLSv1.3"

    def test_http_version_from_client_request_protocol(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestProtocol="HTTP/2")]), {}
        )
        assert r.http_version == "HTTP/2"

    def test_cdn_bot_score_from_bot_score(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(BotScore=5)]), {}
        )
        assert r.cdn_bot_score == 5

    def test_cdn_bot_score_null_when_absent(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record()
        # BotScore not in base record
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.cdn_bot_score is None

    def test_asn_number_from_client_asn(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientASN=8075)]), {}
        )
        assert r.asn_number == 8075

    def test_asn_name_from_client_asn_description(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientASNDescription="MICROSOFT-CORP")]), {}
        )
        assert r.asn_name == "MICROSOFT-CORP"

    def test_content_type_from_edge_response_content_type(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseContentType="application/json")]), {}
        )
        assert r.content_type == "application/json"

    def test_referer_from_client_request_referer(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestReferer="https://google.com")]), {}
        )
        assert r.referer == "https://google.com"

    def test_response_time_ms_computed_from_edge_timestamps(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        start = 1711641121847000000  # ns
        end = 1711641121892000000  # 45ms later
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=start, EdgeEndTimestamp=end)]), {}
        )
        assert r.response_time_ms == 45

    def test_response_time_ms_zero_when_end_missing(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        record = _make_record()
        del record["EdgeEndTimestamp"]
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.response_time_ms == 0

    def test_response_time_ms_zero_when_start_equals_end(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        ts = 1711641121847000000
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=ts, EdgeEndTimestamp=ts)]), {}
        )
        assert r.response_time_ms == 0


# ---------------------------------------------------------------------------
# URI parsing
# ---------------------------------------------------------------------------


class TestURIParsing:
    def test_path_only_no_query(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/blog/post")]), {}
        )
        assert r.path == "/blog/post"
        assert r.query_string is None

    def test_path_with_query(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/blog/post?q=test")]), {}
        )
        assert r.path == "/blog/post"
        assert r.query_string == "q=test"

    def test_path_with_empty_query(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/page?")]), {}
        )
        assert r.path == "/page"
        assert r.query_string is None

    def test_path_with_multiple_query_params(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/search?q=ai&page=2")]), {}
        )
        assert r.path == "/search"
        assert r.query_string == "q=ai&page=2"

    def test_root_path(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/")]), {}
        )
        assert r.path == "/"
        assert r.query_string is None

    def test_missing_uri_defaults_to_root(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record()
        del record["ClientRequestURI"]
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.path == "/"
        assert r.query_string is None

    def test_encoded_characters_in_uri(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                ClientRequestURI="/path%20with%20spaces?q=hello%20world"
            )]), {}
        )
        assert r.path == "/path%20with%20spaces"
        assert r.query_string == "q=hello%20world"

    def test_query_with_question_mark_in_value(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                ClientRequestURI="/path?q=what?&a=1"
            )]), {}
        )
        assert r.path == "/path"
        assert r.query_string == "q=what?&a=1"


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------


class TestTimestampParsing:
    def test_nanosecond_epoch_parsed(self, adapter: CloudflareLogpushAdapter) -> None:
        ts_ns = 1711641121847000000  # 2024-03-28T18:32:01.847Z in ns
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=ts_ns)]), {}
        )
        assert r.timestamp.year == 2024
        assert r.timestamp.month == 3
        assert r.timestamp.day == 28

    def test_millisecond_epoch_parsed(self, adapter: CloudflareLogpushAdapter) -> None:
        ts_ms = 1711641121847  # same time in ms
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=ts_ms)]), {}
        )
        assert r.timestamp.year == 2024
        assert r.timestamp.month == 3

    def test_rfc3339_string_parsed(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                EdgeStartTimestamp="2024-03-28T18:32:01.847Z"
            )]), {}
        )
        assert r.timestamp.year == 2024
        assert r.timestamp.month == 3
        assert r.timestamp.day == 28

    def test_rfc3339_with_offset_parsed(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                EdgeStartTimestamp="2024-03-28T18:32:01.847+00:00"
            )]), {}
        )
        assert r.timestamp.tzinfo is not None

    def test_timestamp_has_utc_timezone(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.timestamp.tzinfo is not None
        assert r.timestamp.utcoffset().total_seconds() == 0

    def test_epoch_seconds_rejected(self, adapter: CloudflareLogpushAdapter) -> None:
        """Epoch seconds are rejected — single-record payload raises AdapterParseError."""
        record = _make_record(EdgeStartTimestamp=1711641121)  # seconds
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(_ndjson_bytes([record]), {})

    def test_epoch_seconds_skipped_in_batch(self, adapter: CloudflareLogpushAdapter) -> None:
        """In a multi-record batch, the bad record is skipped."""
        bad = _make_record(EdgeStartTimestamp=1711641121)
        good = _make_record(ClientRequestURI="/valid")
        body = _ndjson_bytes([bad]) + b"\n" + _ndjson_bytes([good])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1
        assert result[0].path == "/valid"

    def test_invalid_timestamp_skips_record(self, adapter: CloudflareLogpushAdapter) -> None:
        """Invalid timestamp in a batch — bad record skipped, valid ones parsed."""
        bad = _make_record(EdgeStartTimestamp="not-a-timestamp")
        good = _make_record(ClientRequestURI="/ok")
        body = _ndjson_bytes([bad]) + b"\n" + _ndjson_bytes([good])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_missing_timestamp_skips_record(self, adapter: CloudflareLogpushAdapter) -> None:
        """Missing timestamp in a batch — bad record skipped."""
        bad = _make_record()
        del bad["EdgeStartTimestamp"]
        good = _make_record(ClientRequestURI="/ok")
        body = _ndjson_bytes([bad]) + b"\n" + _ndjson_bytes([good])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1


# ---------------------------------------------------------------------------
# Response time computation
# ---------------------------------------------------------------------------


class TestResponseTimeComputation:
    def test_correct_computation_from_nanosecond_timestamps(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        start = 1711641121847000000
        end = 1711641121947000000  # 100ms later
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=start, EdgeEndTimestamp=end)]), {}
        )
        assert r.response_time_ms == 100

    def test_zero_when_end_timestamp_missing(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record()
        del record["EdgeEndTimestamp"]
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.response_time_ms == 0

    def test_zero_when_start_timestamp_none(self, adapter: CloudflareLogpushAdapter) -> None:
        """If EdgeStartTimestamp is used for parsing and present, EdgeEndTimestamp=None → 0."""
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeEndTimestamp=None)]), {}
        )
        assert r.response_time_ms == 0

    def test_zero_when_both_missing(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record()
        del record["EdgeEndTimestamp"]
        # EdgeStartTimestamp still present for timestamp parsing
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.response_time_ms == 0

    def test_zero_when_end_before_start(self, adapter: CloudflareLogpushAdapter) -> None:
        start = 1711641121892000000
        end = 1711641121847000000  # before start
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=start, EdgeEndTimestamp=end)]), {}
        )
        assert r.response_time_ms == 0

    def test_sub_millisecond_rounds_to_zero(self, adapter: CloudflareLogpushAdapter) -> None:
        start = 1711641121847000000
        end = 1711641121847500000  # 0.5ms later → rounds to 0
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=start, EdgeEndTimestamp=end)]), {}
        )
        assert r.response_time_ms == 0

    def test_large_response_time(self, adapter: CloudflareLogpushAdapter) -> None:
        start = 1711641121000000000
        end = 1711641126000000000  # 5 seconds = 5000ms
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeStartTimestamp=start, EdgeEndTimestamp=end)]), {}
        )
        assert r.response_time_ms == 5000


# ---------------------------------------------------------------------------
# ClientRequestHeaders extraction
# ---------------------------------------------------------------------------


class TestClientRequestHeaders:
    def test_sec_fetch_site_extracted(self, adapter: CloudflareLogpushAdapter) -> None:
        headers = {"sec-fetch-site": "cross-site"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.sec_fetch_site == "cross-site"

    def test_sec_fetch_dest_extracted(self, adapter: CloudflareLogpushAdapter) -> None:
        headers = {"sec-fetch-dest": "document"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.sec_fetch_dest == "document"

    def test_sec_fetch_mode_extracted(self, adapter: CloudflareLogpushAdapter) -> None:
        headers = {"sec-fetch-mode": "navigate"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.sec_fetch_mode == "navigate"

    def test_accept_language_extracted(self, adapter: CloudflareLogpushAdapter) -> None:
        headers = {"accept-language": "en-US,en;q=0.9"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.accept_language == "en-US,en;q=0.9"

    def test_case_insensitive_header_names(self, adapter: CloudflareLogpushAdapter) -> None:
        headers = {"Sec-Fetch-Site": "same-origin", "Accept-Language": "fr-FR"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.sec_fetch_site == "same-origin"
        assert r.accept_language == "fr-FR"

    def test_missing_headers_field_returns_none(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        record = _make_record()
        # ClientRequestHeaders not in base record
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.sec_fetch_site is None
        assert r.sec_fetch_dest is None
        assert r.sec_fetch_mode is None
        assert r.accept_language is None

    def test_empty_dict_headers(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders={})]), {}
        )
        assert r.sec_fetch_site is None
        assert r.accept_language is None

    def test_partial_headers_only_available_fields_set(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        headers = {"sec-fetch-site": "none"}
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestHeaders=headers)]), {}
        )
        assert r.sec_fetch_site == "none"
        assert r.sec_fetch_dest is None
        assert r.sec_fetch_mode is None
        assert r.accept_language is None


# ---------------------------------------------------------------------------
# Empty-to-None conversion
# ---------------------------------------------------------------------------


class TestEmptyToNoneConversion:
    def test_empty_referer_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestReferer="")]), {}
        )
        assert r.referer is None

    def test_empty_cache_status_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(CacheCacheStatus="")]), {}
        )
        assert r.cache_status is None

    def test_empty_country_code_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientCountry="")]), {}
        )
        assert r.country_code is None

    def test_empty_content_type_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseContentType="")]), {}
        )
        assert r.content_type is None

    def test_empty_tls_version_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientSSLProtocol="")]), {}
        )
        assert r.tls_version is None

    def test_empty_http_version_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestProtocol="")]), {}
        )
        assert r.http_version is None

    def test_empty_asn_name_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientASNDescription="")]), {}
        )
        assert r.asn_name is None

    def test_none_referer_stays_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestReferer=None)]), {}
        )
        assert r.referer is None

    def test_bool_referer_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestReferer=True)]), {}
        )
        assert r.referer is None

    def test_bool_cache_status_becomes_none(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(CacheCacheStatus=False)]), {}
        )
        assert r.cache_status is None


# ---------------------------------------------------------------------------
# CDN headers construction
# ---------------------------------------------------------------------------


class TestCdnHeaders:
    def test_ray_id_in_cdn_headers(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(RayID="ray123-DFW")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["ray_id"] == "ray123-DFW"

    def test_edge_colo_code_in_cdn_headers(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeColoCode="FRA")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["edge_colo_code"] == "FRA"

    def test_bot_score_src_in_cdn_headers(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(BotScoreSrc="Machine Learning")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["bot_score_src"] == "Machine Learning"

    def test_waf_action_in_cdn_headers(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(WAFAction="allow")]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["waf_action"] == "allow"

    def test_cdn_headers_none_when_no_metadata(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        record = _make_record()
        del record["RayID"]
        # No EdgeColoCode, BotScoreSrc, WAFAction in base record
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.cdn_headers is None

    def test_multiple_cdn_header_fields(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                RayID="ray999",
                EdgeColoCode="NRT",
                BotScoreSrc="Heuristics",
                WAFAction="block",
            )]), {}
        )
        assert r.cdn_headers is not None
        assert r.cdn_headers["ray_id"] == "ray999"
        assert r.cdn_headers["edge_colo_code"] == "NRT"
        assert r.cdn_headers["bot_score_src"] == "Heuristics"
        assert r.cdn_headers["waf_action"] == "block"


# ---------------------------------------------------------------------------
# Generated fields
# ---------------------------------------------------------------------------


class TestGeneratedFields:
    def test_source_always_cloudflare_logpush(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.source == IngestionSource.CLOUDFLARE_LOGPUSH

    def test_id_is_uuid(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert isinstance(r.id, uuid.UUID)

    def test_idempotency_key_is_32_char_hex(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert len(r.idempotency_key) == 32
        int(r.idempotency_key, 16)  # Valid hex

    def test_idempotency_key_deterministic(self, adapter: CloudflareLogpushAdapter) -> None:
        payload = _ndjson_bytes([_make_record()])
        [r1] = adapter.parse_payload(payload, {})
        [r2] = adapter.parse_payload(payload, {})
        assert r1.idempotency_key == r2.idempotency_key

    def test_idempotency_key_different_for_different_records(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r1] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/a")]), {}
        )
        [r2] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestURI="/b")]), {}
        )
        assert r1.idempotency_key != r2.idempotency_key

    def test_ingested_at_is_recent(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        now = datetime.now(UTC)
        assert (now - r.ingested_at).total_seconds() < 5


# ---------------------------------------------------------------------------
# Enrichment field defaults
# ---------------------------------------------------------------------------


class TestEnrichmentFieldDefaults:
    def test_session_id_is_empty_default(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.session_id == ""

    def test_visitor_type_is_human_default(self, adapter: CloudflareLogpushAdapter) -> None:
        from core.models.classification import VisitorType

        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.visitor_type == VisitorType.HUMAN_USER

    def test_ai_platform_is_none_default(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.ai_platform is None

    def test_bot_identifier_is_none_default(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.bot_identifier is None

    def test_ip_verified_is_none_default(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.ip_verified is None

    def test_referer_is_ai_is_false_default(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(_ndjson_bytes([_make_record()]), {})
        assert r.referer_is_ai is False

    def test_asn_name_populated_from_logpush(self, adapter: CloudflareLogpushAdapter) -> None:
        """Unlike Worker adapter, Logpush provides ASN name natively."""
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientASNDescription="MICROSOFT-CORP")]), {}
        )
        assert r.asn_name == "MICROSOFT-CORP"


# ---------------------------------------------------------------------------
# Payload errors
# ---------------------------------------------------------------------------


class TestPayloadErrors:
    def test_completely_malformed_body_raises(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        """When all lines fail to parse, raise AdapterParseError."""
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(b"NOT_JSON_AT_ALL\nALSO_NOT_JSON\n", {})

    def test_binary_garbage_raises(self, adapter: CloudflareLogpushAdapter) -> None:
        with pytest.raises(AdapterParseError):
            adapter.parse_payload(b"\x00\x01\x02\x03\xff\xfe", {})

    def test_empty_body_does_not_raise(self, adapter: CloudflareLogpushAdapter) -> None:
        """Empty body is valid for Logpush (ownership verification) — NOT AdapterParseError."""
        result = adapter.parse_payload(b"", {})
        assert result == []

    def test_adapter_parse_error_includes_raw_payload(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        try:
            adapter.parse_payload(b"BROKEN_PAYLOAD\n", {})
        except AdapterParseError as exc:
            assert exc.raw_payload is not None
            assert b"BROKEN" in exc.raw_payload

    def test_oversized_payload_rejected(self, adapter: CloudflareLogpushAdapter) -> None:
        huge = b"x" * (10 * 1024 * 1024 + 1)
        with pytest.raises(AdapterParseError, match="too large"):
            adapter.parse_payload(huge, {})


# ---------------------------------------------------------------------------
# Per-record errors
# ---------------------------------------------------------------------------


class TestPerRecordErrors:
    def test_non_dict_line_skipped(self, adapter: CloudflareLogpushAdapter) -> None:
        body = b'"just a string"\n' + _ndjson_bytes([_make_record()])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_json_array_line_skipped(self, adapter: CloudflareLogpushAdapter) -> None:
        body = b"[1, 2, 3]\n" + _ndjson_bytes([_make_record()])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1

    def test_missing_timestamp_skips_record(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record()
        del record["EdgeStartTimestamp"]
        valid = _make_record(ClientRequestURI="/valid")
        body = _ndjson_bytes([record]) + b"\n" + _ndjson_bytes([valid])
        result = adapter.parse_payload(body, {})
        assert len(result) == 1
        assert result[0].path == "/valid"

    def test_mixed_valid_invalid_returns_only_valid(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        valid1 = _make_record(ClientRequestURI="/a")
        invalid = _make_record(EdgeStartTimestamp="garbage")
        valid2 = _make_record(ClientRequestURI="/b")
        body = _ndjson_bytes([valid1]) + b"\n" + _ndjson_bytes([invalid]) + b"\n" + _ndjson_bytes([valid2])
        result = adapter.parse_payload(body, {})
        assert len(result) == 2
        assert {r.path for r in result} == {"/a", "/b"}

    def test_extra_unknown_fields_ignored(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record(ExtraField="value", AnotherExtra=42)
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.host == "example.com"

    def test_missing_optional_fields_use_defaults(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        record = {
            "EdgeStartTimestamp": 1711641121847000000,
            "ClientRequestURI": "/test",
            "ClientIP": "10.0.0.1",
        }
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.host == ""
        assert r.method == "GET"
        assert r.status_code == 200
        assert r.response_bytes is None
        assert r.referer is None


# ---------------------------------------------------------------------------
# Realistic payloads from fixture files
# ---------------------------------------------------------------------------


class TestRealisticPayloads:
    def test_fixture_single_gptbot(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("single_gptbot.ndjson")
        result = adapter.parse_payload(body, {})
        assert len(result) == 1
        r = result[0]
        assert r.source == IngestionSource.CLOUDFLARE_LOGPUSH
        assert r.host == "example.com"
        assert r.path == "/blog/ai-search-optimization"
        assert r.client_ip == "20.15.240.42"
        assert "GPTBot" in r.user_agent
        assert r.cache_status == "HIT"
        assert r.country_code == "US"
        assert r.asn_number == 8075
        assert r.asn_name == "MICROSOFT-CORP-MSN-AS-BLOCK"
        assert r.response_time_ms == 45

    def test_fixture_single_human_chrome(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("single_human_chrome.ndjson")
        result = adapter.parse_payload(body, {})
        assert len(result) == 1
        r = result[0]
        assert "Chrome" in r.user_agent
        assert r.cdn_bot_score == 92
        assert r.sec_fetch_site == "same-origin"
        assert r.sec_fetch_dest == "document"
        assert r.sec_fetch_mode == "navigate"
        assert r.accept_language == "en-US,en;q=0.9"
        assert r.path == "/products/enterprise"
        assert r.query_string == "ref=nav"

    def test_fixture_batch_mixed(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("batch_mixed.ndjson")
        result = adapter.parse_payload(body, {})
        assert len(result) == 4
        paths = {r.path for r in result}
        assert "/blog/ai-search-optimization" in paths
        assert "/products/enterprise" in paths
        assert "/about" in paths
        assert "/sitemap.xml" in paths

    def test_fixture_enterprise_fields(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("enterprise_fields.ndjson")
        result = adapter.parse_payload(body, {})
        assert len(result) == 1
        r = result[0]
        assert r.cdn_bot_score == 2
        assert r.cdn_headers is not None
        assert r.cdn_headers.get("bot_score_src") == "Machine Learning"
        assert r.cdn_headers.get("waf_action") == "allow"
        assert r.asn_number == 13335
        assert r.asn_name == "CLOUDFLARENET"
        assert r.path == "/api/v2/data"
        assert r.query_string == "format=json&limit=100"

    def test_fixture_edge_cases(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("edge_cases.ndjson")
        result = adapter.parse_payload(body, {})
        assert len(result) == 3
        # First record: IPv6, HEAD, XX country
        r0 = result[0]
        assert r0.client_ip == "2001:0db8:85a3:0000:0000:8a2e:0370:7334"
        assert r0.method == "HEAD"
        assert r0.country_code == "XX"
        assert r0.cache_status == "BYPASS"
        # Second record: RFC 3339 timestamp, POST, query string, extra fields ignored
        r1 = result[1]
        assert r1.method == "POST"
        assert r1.query_string == "token=abc123&redirect=true"
        assert r1.sec_fetch_site == "same-origin"
        assert r1.accept_language == "fr-FR,fr;q=0.9,en;q=0.8"
        # Third record: T1 country (Tor), no EdgeEndTimestamp
        r2 = result[2]
        assert r2.country_code == "T1"
        assert r2.response_time_ms == 0

    def test_fixture_empty_payload(self, adapter: CloudflareLogpushAdapter) -> None:
        body = _load_ndjson_fixture("empty_payload.ndjson")
        result = adapter.parse_payload(body, {})
        assert result == []

    def test_gptbot_logpush_inline(self, adapter: CloudflareLogpushAdapter) -> None:
        record = _make_record(
            ClientRequestUserAgent="Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)",
            ClientIP="20.15.240.42",
            ClientRequestURI="/blog/ai-search",
            CacheCacheStatus="HIT",
            ClientASN=8075,
            ClientASNDescription="MICROSOFT-CORP-MSN-AS-BLOCK",
        )
        [r] = adapter.parse_payload(_ndjson_bytes([record]), {})
        assert r.asn_number == 8075
        assert r.asn_name == "MICROSOFT-CORP-MSN-AS-BLOCK"
        assert r.cache_status == "HIT"


# ---------------------------------------------------------------------------
# Cache status
# ---------------------------------------------------------------------------


class TestCacheStatus:
    @pytest.mark.parametrize(
        "status",
        ["HIT", "MISS", "DYNAMIC", "BYPASS", "EXPIRED", "UNKNOWN"],
    )
    def test_cache_status_values(
        self, adapter: CloudflareLogpushAdapter, status: str
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(CacheCacheStatus=status)]), {}
        )
        assert r.cache_status == status


# ---------------------------------------------------------------------------
# Non-standard country codes
# ---------------------------------------------------------------------------


class TestNonStandardCountryCodes:
    def test_xx_unknown_country(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientCountry="XX")]), {}
        )
        assert r.country_code == "XX"

    def test_t1_tor_country(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientCountry="T1")]), {}
        )
        assert r.country_code == "T1"


# ---------------------------------------------------------------------------
# IPv6 support
# ---------------------------------------------------------------------------


class TestIPv6:
    def test_ipv6_client_ip(self, adapter: CloudflareLogpushAdapter) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(
                ClientIP="2001:0db8:85a3::8a2e:0370:7334"
            )]), {}
        )
        assert r.client_ip == "2001:0db8:85a3::8a2e:0370:7334"


# ---------------------------------------------------------------------------
# Safe None/bool coercion
# ---------------------------------------------------------------------------


class TestSafeCoercion:
    def test_none_client_ip_does_not_become_string_none(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientIP=None)]), {}
        )
        assert r.client_ip == ""
        assert r.client_ip != "None"

    def test_none_user_agent_does_not_become_string_none(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientRequestUserAgent=None)]), {}
        )
        assert r.user_agent == ""

    def test_bool_status_code_uses_default(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(EdgeResponseStatus=True)]), {}
        )
        assert r.status_code == 200

    def test_bool_cdn_bot_score_becomes_none(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(BotScore=True)]), {}
        )
        assert r.cdn_bot_score is None

    def test_bool_asn_becomes_none(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        [r] = adapter.parse_payload(
            _ndjson_bytes([_make_record(ClientASN=False)]), {}
        )
        assert r.asn_number is None


# ---------------------------------------------------------------------------
# Idempotency key delimiter safety
# ---------------------------------------------------------------------------


class TestIdempotencyKeyDelimiters:
    def test_different_field_boundaries_produce_different_keys(
        self, adapter: CloudflareLogpushAdapter
    ) -> None:
        """Fields 'a' + 'bc' should differ from 'ab' + 'c'."""
        r1 = _make_record(ClientIP="10.0.0.1", ClientRequestURI="/abc")
        r2 = _make_record(ClientIP="10.0.0.1/", ClientRequestURI="abc")
        [rec1] = adapter.parse_payload(_ndjson_bytes([r1]), {})
        [rec2] = adapter.parse_payload(_ndjson_bytes([r2]), {})
        assert rec1.idempotency_key != rec2.idempotency_key


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


class TestProtocolCompliance:
    def test_adapter_satisfies_cdn_adapter_protocol(self) -> None:
        adapter = CloudflareLogpushAdapter()
        assert isinstance(adapter, CDNAdapter)
