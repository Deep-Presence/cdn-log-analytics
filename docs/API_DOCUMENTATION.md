# API Documentation -- Log Analytics Service

> **This document is automatically updated. Last updated: 2026-03-29.**

---

## Table of Contents

1. [Overview](#overview)
2. [Base URL](#base-url)
3. [Authentication](#authentication)
4. [CDN Ingestion Endpoints](#cdn-ingestion-endpoints)
5. [Dashboard Endpoints](#dashboard-endpoints)
6. [Internal Endpoints](#internal-endpoints)
7. [Health Endpoints](#health-endpoints)
8. [Error Responses](#error-responses)

---

## Overview

The Log Analytics Service exposes four categories of endpoints:

1. **CDN Ingestion** -- Receive log payloads from CDN edge integrations. These are called by CDN infrastructure (Cloudflare Workers, Logpush, Vercel Log Drains, CloudFront Firehose).
2. **Dashboard** -- Serve the AI Crawler Activity Dashboard frontend. Queries are routed to the read replica.
3. **Internal** -- Consumed by the monolith's correlation job and health monitoring. Authenticated with service tokens.
4. **Health** -- Liveness and readiness probes for orchestration.

---

## Base URL

| Environment | URL |
|-------------|-----|
| Local development | `http://localhost:8001` |
| Production | `https://<service-domain>` |

The service runs on port 8001 to avoid collision with the monolith (port 8000).

---

## Authentication

### CDN Ingestion Endpoints

Each CDN integration authenticates differently:

| CDN | Auth Method | Details |
|-----|------------|---------|
| Cloudflare Worker | `X-API-Key` header | API key stored as Cloudflare Secret, sent with each batch POST |
| Cloudflare Logpush | API key in URL query parameter | Logpush configuration includes key in the destination URL |
| Vercel | Header signature verification | Vercel signs the payload; service verifies using the shared secret |
| CloudFront (Firehose) | API key in HTTP header | Firehose HTTP endpoint configuration includes auth header |

API keys are validated against the monolith's internal auth endpoint. Validation results are cached locally with a TTL to avoid blocking the ingestion hot path if the monolith is unavailable.

### Dashboard Endpoints

- **Auth method:** Bearer token in `Authorization` header
- **Token type:** User access token (issued by the monolith)
- **Validation:** Token validated against the monolith's auth endpoint (cached)

### Internal Endpoints

- **Auth method:** Service token in `Authorization` header
- **Token type:** Service-to-service token (pre-shared between monolith and this service)

---

## CDN Ingestion Endpoints

All ingestion endpoints return `202 Accepted` immediately after parsing and validation. Enrichment and storage happen asynchronously. Records that fail validation are routed to the Dead Letter Queue (DLQ).

### POST /v1/logs/cloudflare_worker

Receives batched log records from a Cloudflare Worker.

| Property | Value |
|----------|-------|
| **Method** | `POST` |
| **Path** | `/v1/logs/cloudflare_worker` |
| **Auth** | `X-API-Key` header |
| **Content-Type** | `application/json` |
| **Payload format** | JSON array of log record objects |

**Request body:**

```json
[
  {
    "timestamp": "2026-03-29T12:00:00.000Z",
    "client_ip": "203.0.113.42",
    "method": "GET",
    "url": "https://example.com/blog/ai-strategy",
    "status_code": 200,
    "user_agent": "ClaudeBot/1.0",
    "cache_status": "HIT",
    "country_code": "US",
    "...": "..."
  }
]
```

**Response (202 Accepted):**

```json
{
  "status": "accepted",
  "accepted": 98,
  "rejected": 2,
  "request_id": "req_abc123"
}
```

**Response (401 Unauthorized):**

```json
{
  "error": "invalid_api_key",
  "message": "The provided API key is invalid or expired."
}
```

**Response (429 Too Many Requests):**

```json
{
  "error": "rate_limit_exceeded",
  "message": "Rate limit exceeded. Retry after the specified interval.",
  "retry_after_seconds": 60
}
```

---

### POST /v1/logs/cloudflare_logpush

Receives log payloads from Cloudflare Logpush (Enterprise).

| Property | Value |
|----------|-------|
| **Method** | `POST` |
| **Path** | `/v1/logs/cloudflare_logpush` |
| **Auth** | API key in URL query parameter (`?api_key=...`) |
| **Content-Type** | `application/x-ndjson` (typically gzip-compressed) |
| **Content-Encoding** | `gzip` (optional but typical) |
| **Payload format** | Newline-delimited JSON (NDJSON), one record per line |

**Request body (NDJSON, shown uncompressed):**

```
{"EdgeStartTimestamp":1711713600000000000,"ClientIP":"203.0.113.42","ClientRequestMethod":"GET","ClientRequestURI":"/blog/ai-strategy","EdgeResponseStatus":200,"ClientRequestUserAgent":"GPTBot/1.0","CacheCacheStatus":"hit","ClientCountry":"us",...}
{"EdgeStartTimestamp":1711713601000000000,"ClientIP":"198.51.100.7","ClientRequestMethod":"GET","ClientRequestURI":"/pricing","EdgeResponseStatus":200,"ClientRequestUserAgent":"Mozilla/5.0","CacheCacheStatus":"miss","ClientCountry":"gb",...}
```

**Response (202 Accepted):**

```json
{
  "status": "accepted",
  "accepted": 1000,
  "rejected": 3,
  "request_id": "req_def456"
}
```

---

### POST /v1/logs/vercel

Receives log payloads from Vercel Log Drains.

| Property | Value |
|----------|-------|
| **Method** | `POST` |
| **Path** | `/v1/logs/vercel` |
| **Auth** | Vercel header signature verification (`x-vercel-signature`) |
| **Content-Type** | `application/json` |
| **Payload format** | Vercel Log Drain JSON (array of log objects with nested `proxy`) |

**Request body:**

Vercel Log Drains send a nested structure. HTTP request data is inside a `proxy` object. Note: `proxy.userAgent` is an **array** of strings.

```json
[
  {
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
    "proxy": {
      "timestamp": 1711713600000,
      "method": "GET",
      "host": "example.com",
      "path": "/blog/ai-strategy?ref=twitter",
      "userAgent": ["Mozilla/5.0 (compatible; PerplexityBot/1.0)"],
      "region": "sfo1",
      "referer": null,
      "statusCode": 200,
      "clientIp": "203.0.113.42",
      "scheme": "https",
      "responseByteSize": 15234,
      "vercelCache": "HIT",
      "pathType": "static",
      "vercelId": "sfo1::abc123"
    }
  }
]
```

**Response (202 Accepted):**

```json
{
  "status": "accepted",
  "accepted": 50,
  "rejected": 0,
  "request_id": "req_ghi789"
}
```

---

### POST /v1/logs/cloudfront

Receives log payloads from AWS CloudFront via Kinesis Firehose HTTP delivery.

| Property | Value |
|----------|-------|
| **Method** | `POST` |
| **Path** | `/v1/logs/cloudfront` |
| **Auth** | API key in HTTP header (`X-API-Key`) |
| **Content-Type** | `application/json` |
| **Payload format** | Kinesis Firehose delivery JSON (contains base64-encoded records) |

**Request body:**

```json
{
  "requestId": "firehose-req-001",
  "timestamp": 1711713600000,
  "records": [
    {
      "data": "<base64-encoded CloudFront real-time log record>"
    }
  ]
}
```

**Response (202 Accepted):**

```json
{
  "requestId": "firehose-req-001",
  "timestamp": 1711713600000,
  "errorMessage": "",
  "records": [
    {
      "recordId": "rec_001",
      "result": "Ok"
    }
  ]
}
```

> Note: The Firehose response format follows the AWS Kinesis Firehose HTTP endpoint specification.

---

## Dashboard Endpoints

All dashboard endpoints query the read replica. They are consumed by the monolith's Next.js frontend.

### GET /v1/dashboard/crawlers

Returns a summary of AI crawler activity for the authenticated client.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/v1/dashboard/crawlers` |
| **Auth** | Bearer token (user access token) |

**Query parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `start_date` | `string (ISO date)` | Yes | Start of date range |
| `end_date` | `string (ISO date)` | Yes | End of date range |
| `host` | `string` | No | Filter by hostname |

**Response (200 OK):**

```json
{
  "crawlers": [
    {
      "bot_identifier": "claudebot",
      "ai_platform": "anthropic",
      "crawl_count": 12450,
      "unique_urls": 342,
      "cache_hit_rate": 0.78,
      "last_seen": "2026-03-29T11:45:00Z",
      "ip_verified_count": 12100,
      "ip_unverified_count": 350
    }
  ],
  "total_crawl_count": 45000,
  "date_range": {
    "start": "2026-03-22",
    "end": "2026-03-29"
  }
}
```

---

### GET /v1/dashboard/crawlers/{bot_id}

Returns detailed activity for a specific bot.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/v1/dashboard/crawlers/{bot_id}` |
| **Auth** | Bearer token (user access token) |

**Path parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `bot_id` | `string` | Bot identifier (e.g., `claudebot`, `gptbot`) |

**Query parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `start_date` | `string (ISO date)` | Yes | Start of date range |
| `end_date` | `string (ISO date)` | Yes | End of date range |
| `host` | `string` | No | Filter by hostname |

**Response (200 OK):**

```json
{
  "bot_identifier": "claudebot",
  "ai_platform": "anthropic",
  "summary": {
    "crawl_count": 12450,
    "unique_urls": 342,
    "unique_sessions": 28,
    "cache_hit_rate": 0.78,
    "avg_response_time_ms": 45,
    "error_rate": 0.02
  },
  "daily_activity": [
    {
      "date": "2026-03-28",
      "crawl_count": 1850,
      "unique_urls": 120,
      "cache_hit_count": 1450,
      "cache_miss_count": 400
    }
  ]
}
```

---

### GET /v1/dashboard/urls

Returns per-URL crawl frequency data.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/v1/dashboard/urls` |
| **Auth** | Bearer token (user access token) |

**Query parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `start_date` | `string (ISO date)` | Yes | Start of date range |
| `end_date` | `string (ISO date)` | Yes | End of date range |
| `host` | `string` | No | Filter by hostname |
| `bot_identifier` | `string` | No | Filter by specific bot |
| `sort_by` | `string` | No | Sort field: `crawl_count` (default), `last_seen` |
| `limit` | `integer` | No | Max results (default 100) |
| `offset` | `integer` | No | Pagination offset (default 0) |

**Response (200 OK):**

```json
{
  "urls": [
    {
      "host": "example.com",
      "path": "/blog/ai-strategy",
      "crawl_count": 450,
      "unique_bots": 4,
      "bots": ["claudebot", "gptbot", "perplexitybot", "googlebot"],
      "cache_hit_rate": 0.85,
      "last_seen": "2026-03-29T10:30:00Z"
    }
  ],
  "total_count": 1250,
  "limit": 100,
  "offset": 0
}
```

---

### GET /v1/dashboard/errors

Returns URLs that returned error status codes to AI crawlers.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/v1/dashboard/errors` |
| **Auth** | Bearer token (user access token) |

**Query parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `start_date` | `string (ISO date)` | Yes | Start of date range |
| `end_date` | `string (ISO date)` | Yes | End of date range |
| `host` | `string` | No | Filter by hostname |
| `status_code` | `integer` | No | Filter by specific HTTP status code |

**Response (200 OK):**

```json
{
  "errors": [
    {
      "host": "example.com",
      "path": "/old-page",
      "status_code": 404,
      "occurrence_count": 85,
      "bots_affected": ["claudebot", "gptbot"],
      "first_seen": "2026-03-25T08:00:00Z",
      "last_seen": "2026-03-29T09:15:00Z"
    }
  ],
  "total_count": 42
}
```

---

### GET /v1/dashboard/comparison

Returns cross-bot comparison data for URLs.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/v1/dashboard/comparison` |
| **Auth** | Bearer token (user access token) |

**Query parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `start_date` | `string (ISO date)` | Yes | Start of date range |
| `end_date` | `string (ISO date)` | Yes | End of date range |
| `host` | `string` | No | Filter by hostname |
| `paths` | `string` | No | Comma-separated list of paths to compare |

**Response (200 OK):**

```json
{
  "comparison": [
    {
      "host": "example.com",
      "path": "/blog/ai-strategy",
      "bots": {
        "claudebot": {
          "crawl_count": 120,
          "cache_hit_rate": 0.80,
          "last_seen": "2026-03-29T11:00:00Z"
        },
        "gptbot": {
          "crawl_count": 95,
          "cache_hit_rate": 0.75,
          "last_seen": "2026-03-29T10:30:00Z"
        },
        "perplexitybot": {
          "crawl_count": 200,
          "cache_hit_rate": 0.90,
          "last_seen": "2026-03-29T11:45:00Z"
        }
      }
    }
  ]
}
```

---

## Internal Endpoints

These endpoints are consumed by the monolith. They are authenticated with service-to-service tokens and query the read replica.

### POST /internal/v1/crawl-data

Fetches crawl records for the correlation job. The monolith calls this endpoint to retrieve AI crawler activity for specific URLs within a time window, which it then correlates with citation appearances.

| Property | Value |
|----------|-------|
| **Method** | `POST` |
| **Path** | `/internal/v1/crawl-data` |
| **Auth** | Service token in `Authorization` header |
| **Content-Type** | `application/json` |

**Request body:**

```json
{
  "client_id": "client_abc",
  "urls": [
    {"host": "example.com", "path": "/blog/ai-strategy"},
    {"host": "example.com", "path": "/pricing"}
  ],
  "start_date": "2026-03-22T00:00:00Z",
  "end_date": "2026-03-29T00:00:00Z",
  "visitor_types": ["ai_crawler_verified", "ai_crawler_unverified"]
}
```

**Response (200 OK):**

```json
{
  "crawl_data": [
    {
      "host": "example.com",
      "path": "/blog/ai-strategy",
      "records": [
        {
          "timestamp": "2026-03-28T14:30:00Z",
          "bot_identifier": "claudebot",
          "ai_platform": "anthropic",
          "visitor_type": "ai_crawler_verified",
          "ip_verified": true,
          "cache_status": "HIT",
          "status_code": 200,
          "session_id": "sha256_abc..."
        }
      ]
    }
  ]
}
```

---

### GET /internal/v1/client/{client_id}/status

Returns ingestion health status for a specific client.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/internal/v1/client/{client_id}/status` |
| **Auth** | Service token in `Authorization` header |

**Path parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `client_id` | `string` | The client identifier |

**Response (200 OK):**

```json
{
  "client_id": "client_abc",
  "ingestion_active": true,
  "last_record_received": "2026-03-29T11:59:45Z",
  "records_last_24h": 125000,
  "records_last_7d": 875000,
  "sources_active": ["cloudflare_worker"],
  "dlq_count_last_24h": 12,
  "health": "healthy"
}
```

---

## Health Endpoints

### GET /health

Basic liveness probe. Returns 200 if the process is running.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/health` |
| **Auth** | None |

**Response (200 OK):**

```json
{
  "status": "ok",
  "service": "log-analytics-service",
  "timestamp": "2026-03-29T12:00:00Z"
}
```

---

### GET /readiness

Full readiness probe. Returns 200 only when all dependencies are operational.

| Property | Value |
|----------|-------|
| **Method** | `GET` |
| **Path** | `/readiness` |
| **Auth** | None |

**Response (200 OK):**

```json
{
  "status": "ready",
  "checks": {
    "database_write": "ok",
    "database_read": "ok",
    "redis": "ok",
    "geoip_loaded": true,
    "asn_loaded": true,
    "signature_registry_loaded": true
  },
  "timestamp": "2026-03-29T12:00:00Z"
}
```

**Response (503 Service Unavailable):**

```json
{
  "status": "not_ready",
  "checks": {
    "database_write": "ok",
    "database_read": "error",
    "redis": "ok",
    "geoip_loaded": true,
    "asn_loaded": true,
    "signature_registry_loaded": true
  },
  "failed": ["database_read"],
  "timestamp": "2026-03-29T12:00:00Z"
}
```

---

## Error Responses

All endpoints follow a consistent error response format:

```json
{
  "error": "<error_code>",
  "message": "<human-readable description>",
  "request_id": "<correlation ID>"
}
```

### Standard Error Codes

| HTTP Status | Error Code | Description |
|-------------|-----------|-------------|
| 400 | `bad_request` | Malformed payload or missing required fields |
| 401 | `invalid_api_key` | API key is invalid, expired, or missing |
| 401 | `invalid_token` | Bearer/service token is invalid or expired |
| 403 | `forbidden` | Valid auth but insufficient permissions |
| 404 | `not_found` | Endpoint or resource not found |
| 422 | `validation_error` | Payload parsed but failed schema validation |
| 429 | `rate_limit_exceeded` | Client exceeded rate limit; includes `retry_after_seconds` |
| 500 | `internal_error` | Unexpected server error |
| 503 | `service_unavailable` | Service not ready (dependency failure) |
