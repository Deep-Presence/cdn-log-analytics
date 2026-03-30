# Schema Reference -- Unified Log Schema

> **This document is automatically updated. Last updated: 2026-03-29.**

---

## Table of Contents

1. [Overview](#overview)
2. [Unified Log Schema (37 Fields)](#unified-log-schema-37-fields)
3. [Field Categories](#field-categories)
4. [CDN Field Mapping](#cdn-field-mapping)
5. [Visitor Type Enum](#visitor-type-enum)
6. [Source Enum](#source-enum)

---

## Overview

Every HTTP request log record, regardless of which CDN delivers it, is normalised into the **unified log schema**. This schema has 37 fields. Some fields come directly from the CDN (authoritative), some are enriched server-side by the fast path, and one (`ip_verified`) is populated asynchronously by the slow path.

The adapter layer is responsible for mapping CDN-native field names to the unified schema. The enrichment pipeline fills in fields that the CDN does not provide natively.

---

## Unified Log Schema (37 Fields)

| # | Field | Type | Nullable | Default | Source | Description |
|---|-------|------|----------|---------|--------|-------------|
| 1 | `id` | `UUID` | No | auto-generated | Service | Unique record identifier (UUIDv7 or UUIDv4) |
| 2 | `client_id` | `string` | No | -- | Auth | Client account identifier (from API key lookup) |
| 3 | `timestamp` | `datetime (UTC)` | No | -- | CDN | Request timestamp from the CDN edge |
| 4 | `ingested_at` | `datetime (UTC)` | No | auto-generated | Service | Timestamp when the service received the record |
| 5 | `source` | `string (enum)` | No | -- | Adapter | CDN source identifier: `cloudflare_worker`, `cloudflare_logpush`, `vercel_log_drain`, `cloudfront_firehose` |
| 6 | `client_ip` | `string (IPv4/IPv6)` | No | -- | CDN | Client IP address from the CDN edge |
| 7 | `method` | `string` | No | -- | CDN | HTTP method (GET, POST, HEAD, etc.) |
| 8 | `host` | `string` | No | -- | CDN | Request hostname (e.g., `example.com`) |
| 9 | `path` | `string` | No | -- | CDN | Request path (e.g., `/blog/ai-strategy`) |
| 10 | `query_string` | `string` | Yes | `null` | CDN | URL query string (without leading `?`) |
| 11 | `status_code` | `integer` | No | -- | CDN | HTTP response status code |
| 12 | `response_bytes` | `integer` | Yes | `null` | CDN | Response body size in bytes |
| 13 | `response_time_ms` | `float` | Yes | `null` | CDN | Edge-to-origin response time in milliseconds |
| 14 | `content_type` | `string` | Yes | `null` | CDN | Response Content-Type header |
| 15 | `user_agent` | `string` | Yes | `null` | CDN | Raw User-Agent header value |
| 16 | `referer` | `string` | Yes | `null` | CDN | Raw Referer header value |
| 17 | `http_version` | `string` | Yes | `null` | CDN | Request protocol (HTTP/1.1, HTTP/2, HTTP/3) |
| 18 | `tls_version` | `string` | Yes | `null` | CDN | TLS version (TLSv1.2, TLSv1.3) |
| 19 | `cache_status` | `string` | No* | -- | CDN | CDN cache status (HIT, MISS, DYNAMIC, BYPASS, etc.). *Not nullable for CDN-edge sources; nullable only for future origin-side fallback sources. |
| 20 | `country_code` | `string (ISO 3166-1 alpha-2)` | Yes | `null` | CDN / GeoIP | Two-letter country code. Provided natively by Cloudflare; enriched via GeoIP for other CDNs. |
| 21 | `asn_number` | `integer` | Yes | `null` | CDN / ASN | Autonomous System Number. Provided by Cloudflare Logpush; enriched via MaxMind ASN for others. |
| 22 | `asn_name` | `string` | Yes | `null` | CDN / ASN | ASN organization name. Provided by Cloudflare Logpush; enriched via MaxMind ASN for others. |
| 23 | `session_id` | `string` | No | -- | Enrichment (fast path) | Deterministic session identifier: SHA-256 of `client_ip + user_agent + date`. Groups requests from the same visitor on the same day. |
| 24 | `visitor_type` | `string (enum)` | No | -- | Enrichment (fast path) | Classification result. See [Visitor Type Enum](#visitor-type-enum). |
| 25 | `ai_platform` | `string` | Yes | `null` | Enrichment (fast path) | AI platform name (e.g., `openai`, `anthropic`, `perplexity`, `google`). Set only when `visitor_type` is an AI crawler type. |
| 26 | `bot_identifier` | `string` | Yes | `null` | Enrichment (fast path) | Specific bot name (e.g., `gptbot`, `claudebot`, `perplexitybot`). Set when the visitor is a known bot. |
| 27 | `cdn_bot_score` | `float` | Yes | `null` | CDN | CDN-provided bot score (Cloudflare Bot Management). 0 = definitely bot, 100 = definitely human. |
| 28 | `ip_verified` | `boolean` | Yes | `null` | Enrichment (slow path) | Bot identity verification result. `null` = not yet verified, `true` = rDNS + IP range confirmed, `false` = verification failed. |
| 29 | `referer_is_ai` | `boolean` | No | `false` | Enrichment (fast path) | Whether the referer URL indicates traffic from an AI platform. |
| 30 | `referer_ai_platform` | `string` | Yes | `null` | Enrichment (fast path) | AI platform name extracted from the referer (e.g., `perplexity`, `openai`, `you.com`). |
| 31 | `sec_fetch_site` | `string` | Yes | `null` | CDN | Sec-Fetch-Site header value |
| 32 | `sec_fetch_dest` | `string` | Yes | `null` | CDN | Sec-Fetch-Dest header value |
| 33 | `sec_fetch_mode` | `string` | Yes | `null` | CDN | Sec-Fetch-Mode header value |
| 34 | `accept_language` | `string` | Yes | `null` | CDN | Accept-Language header value |
| 35 | `cdn_headers` | `JSON object` | Yes | `null` | CDN | CDN-specific metadata that does not map to a unified field (e.g., Cloudflare RayID, Vercel requestId). Preserved for debugging. |
| 36 | `idempotency_key` | `string(32)` | No | -- | Service | SHA-256 hash for deduplication |
| 37 | `site_id` | `string` | Yes | `null` | Config | Site identifier for multi-domain clients |

---

## Field Categories

### CDN-Authoritative Fields (provided by CDN edge)

These fields are extracted directly from the CDN payload by the adapter. The CDN is the authoritative source.

`timestamp`, `client_ip`, `method`, `host`, `path`, `query_string`, `status_code`, `response_bytes`, `response_time_ms`, `user_agent`, `referer`, `content_type`, `http_version`, `tls_version`, `cache_status`, `cdn_bot_score`, `sec_fetch_site`, `sec_fetch_dest`, `sec_fetch_mode`, `accept_language`, `cdn_headers`

### Conditionally Enriched Fields

These fields may come from the CDN (if the CDN provides them natively) or from server-side enrichment (if not). The adapter sets them when available; the fast path fills them in when null.

`country_code` -- Cloudflare provides natively; enriched via GeoIP for Vercel and CloudFront.

`asn_number`, `asn_name` -- Cloudflare Logpush provides natively; enriched via MaxMind ASN for others.

### Service-Generated Fields (always set by this service)

`id`, `ingested_at`, `source`, `client_id`, `idempotency_key`, `session_id`, `visitor_type`, `ai_platform`, `bot_identifier`, `referer_is_ai`, `referer_ai_platform`

### Config Fields

`site_id` -- Set from client configuration for multi-domain clients.

### Slow Path Fields (set asynchronously after storage)

`ip_verified` -- Starts as `null`. Updated to `true` or `false` after rDNS + IP range verification completes.

---

## CDN Field Mapping

This table shows which CDN provides which unified field natively. Fields marked with a dash (--) are not provided by that CDN and must be enriched server-side.

| Unified Field | Cloudflare Worker | Cloudflare Logpush | Vercel Log Drain | CloudFront Firehose |
|---------------|-------------------|---------------------|-------------------|----------------------|
| `timestamp` | `timestamp` (epoch ms) | `EdgeStartTimestamp` | `timestamp` | `timestamp` |
| `client_ip` | `client_ip` | `ClientIP` | `proxy.clientIp` | `c-ip` |
| `method` | `method` | `ClientRequestMethod` | `proxy.method` | `cs-method` |
| `host` | `host` | `ClientRequestHost` | `proxy.host` | `cs(Host)` |
| `path` | `path` | `ClientRequestURI` | `proxy.path` (split on `?`) | `cs-uri-stem` |
| `query_string` | `query_params` (adapter normalizes) | `ClientRequestURI` (parsed) | `proxy.path` (parsed) | `cs-uri-query` |
| `status_code` | `status_code` | `EdgeResponseStatus` | `proxy.statusCode` | `sc-status` |
| `response_bytes` | `response_bytes` | `EdgeResponseBytes` | `proxy.responseByteSize` | `sc-bytes` |
| `response_time_ms` | `response_time_ms` | `OriginResponseTime` | -- | `time-taken` (seconds, converted) |
| `user_agent` | `user_agent` | `ClientRequestUserAgent` | `proxy.userAgent[0]` (array) | `cs(User-Agent)` |
| `referer` | `referer` | `ClientRequestReferer` | `proxy.referer` | `cs(Referer)` |
| `content_type` | `content_type` | `EdgeResponseContentType` | -- | `sc-content-type` |
| `http_version` | `http_version` (from request.cf) | `ClientRequestProtocol` | -- | `cs-protocol-version` |
| `tls_version` | `tls_version` (from request.cf) | `ClientSSLProtocol` | -- | `ssl-protocol` |
| `cache_status` | `cache_status` | `CacheCacheStatus` | `proxy.vercelCache` | `x-edge-result-type` |
| `country_code` | `cf_country` (from request.cf) | `ClientCountry` | -- | -- |
| `asn_number` | `asn` (from request.cf) | `ClientASN` | -- | -- |
| `asn_name` | -- | `ClientASNDescription` | -- | -- |
| `cdn_bot_score` | `cdn_bot_score` (Enterprise only) | `BotScore` | -- | -- |
| `sec_fetch_site` | `sec_fetch_site` | custom (header extraction) | -- | -- |
| `sec_fetch_dest` | `sec_fetch_dest` | custom (header extraction) | -- | -- |
| `sec_fetch_mode` | `sec_fetch_mode` | custom (header extraction) | -- | -- |
| `accept_language` | `accept_language` | custom (header extraction) | -- | -- |
| `cdn_headers` | `cf_ray`, `colo` (adapter constructs dict) | `RayID`, `EdgeColoCode`, etc. | `requestId`, `proxy.region`, `projectId`, `proxy.vercelId`, etc. | `x-edge-request-id`, etc. |

### Legend

- **Named field** -- CDN provides this field natively under the specified name. The adapter maps it directly.
- **custom** -- Field is available but requires extraction from nested objects, header parsing, or Worker-side collection.
- **--** -- CDN does not provide this field. The enrichment pipeline fills it in server-side.
- **(Ent.)** -- Available only on enterprise-tier plans.
- **(parsed)** -- Field contains the value but requires parsing (e.g., extracting query string from a full URI).

---

## Visitor Type Enum

The `visitor_type` field is set by the classification cascade in the fast path.

| Value | Description |
|-------|-------------|
| `ai_crawler_training` | AI crawlers collecting content for model training |
| `ai_crawler_rag` | AI crawlers performing real-time retrieval for answering queries |
| `ai_crawler_agentic` | Full-browser AI agents that render JavaScript |
| `search_engine_crawler` | Traditional search engine crawlers |
| `social_crawler` | Social platform crawlers fetching link previews |
| `seo_tool_crawler` | SEO and competitive intelligence tool crawlers |
| `monitoring_bot` | Uptime monitors, synthetic checks |
| `human_user` | Real human visitor |
| `unknown_bot` | Automated traffic that doesn't match any known signature |

> Note: The `ip_verified` field (null/true/false) tracks verification status separately from visitor type. A record classified as `ai_crawler_training` starts with `ip_verified = null`, then gets updated to `true` (rDNS + IP range confirmed) or `false` (verification failed) by the slow path.

---

## Source Enum

The `source` field identifies which CDN integration delivered the record.

| Value | Description |
|-------|-------------|
| `cloudflare_worker` | Delivered by a Cloudflare Worker (batched async POST) |
| `cloudflare_logpush` | Delivered by Cloudflare Logpush (Enterprise, NDJSON push) |
| `vercel_log_drain` | Delivered by Vercel Log Drain (webhook) |
| `cloudfront_firehose` | Delivered by AWS CloudFront via Kinesis Firehose (HTTP delivery) |
