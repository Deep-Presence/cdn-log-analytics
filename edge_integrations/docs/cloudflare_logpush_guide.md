# Cloudflare Logpush Integration Guide

Detailed integration guide for capturing HTTP request logs using Cloudflare Logpush (Enterprise plan).

---

## How It Works

Cloudflare Logpush is a managed service that pushes structured HTTP request logs from the Cloudflare edge to a configured destination. Unlike the Worker integration, Logpush requires **zero client-side code** -- it is configured entirely through the Cloudflare dashboard or API.

1. The client enables Logpush on their Cloudflare zone and configures an HTTP destination pointing to the Deep Presence ingestion endpoint.
2. Cloudflare pushes batches of logs in **NDJSON format** (newline-delimited JSON), optionally gzip-compressed.
3. The Deep Presence ingestion service receives the push at `POST /v1/logs/cloudflare_logpush`, decompresses if needed, parses the NDJSON, and routes each record through the adapter layer.
4. Each log line is normalised to the unified schema by the Cloudflare Logpush adapter.

### Why Logpush over Workers?

Logpush is preferred for Enterprise clients because:
- **Zero code deployment** -- no Worker to maintain or update.
- **Managed delivery** -- Cloudflare handles batching, retry, and delivery guarantees.
- **Richer field set** -- Logpush exposes fields not available via the Worker (e.g., `EdgeResponseBytes`, `OriginResponseTime`, `BotScore`).
- **No CPU/memory limits** -- unlike Workers, Logpush has no per-request compute constraints.

The trade-off is that Logpush is only available on Enterprise plans.

---

## Fields Captured

The Logpush job is configured to push the following fields from the `http_requests` dataset:

| Logpush Field | Unified Schema Field | Description |
|---------------|---------------------|-------------|
| `EdgeStartTimestamp` | `timestamp` | Edge request start time (nanosecond precision) |
| `ClientRequestHost` | `host` | Request hostname |
| `ClientRequestMethod` | `method` | HTTP method |
| `ClientRequestURI` | `path` + `query_params` | Full URI (path + query string) |
| `ClientIP` | `client_ip` | Visitor's IP address |
| `ClientRequestUserAgent` | `user_agent` | User-Agent string |
| `ClientRequestReferer` | `referer` | HTTP Referer |
| `EdgeResponseStatus` | `status_code` | HTTP response status code |
| `EdgeResponseBytes` | `response_bytes` | Response size in bytes |
| `EdgeEndTimestamp` | `response_time_ms` | Edge request end time (used to compute response time) |
| `RayID` | `cdn_headers.ray_id` | Cloudflare Ray ID |
| `ClientCountry` | `country_code` | Two-letter country code |
| `CacheCacheStatus` | `cache_status` | HIT, MISS, DYNAMIC, BYPASS, etc. |
| `ClientRequestHeaders` | Various | Sec-Fetch-*, Accept-Language (if configured) |
| `BotScore` | `cdn_bot_score` | Cloudflare Bot Management score (0-99) |
| `EdgeColoCode` | `cdn_headers.edge_colo_code` | Edge data centre code |
| `ClientASN` | `asn_number` | Autonomous System Number (skips server-side ASN lookup) |
| `ClientASNDescription` | `asn_name` | ASN description (skips server-side ASN lookup) |
| `ClientSSLProtocol` | `tls_version` | TLS version (TLSv1.2, TLSv1.3) |
| `ClientRequestProtocol` | `http_version` | HTTP protocol version (HTTP/1.1, HTTP/2) |
| `EdgeResponseContentType` | `content_type` | Response Content-Type header |
| `BotScoreSrc` | `cdn_headers.bot_score_src` | Source of bot score (Machine Learning, Heuristics, etc.) |
| `WAFAction` | `cdn_headers.waf_action` | WAF action taken (allow, block, challenge) |

Note: the exact fields pushed are configured in the Logpush job. The adapter handles missing fields gracefully.

---

## Client Setup Flow

This integration requires no code changes on the client side. All configuration is done through the Cloudflare dashboard.

### Step 1: Open Logpush settings

1. Log in to the Cloudflare dashboard.
2. Navigate to the target zone.
3. Go to **Analytics & Logs > Logpush**.

### Step 2: Create a Logpush job

1. Click **Create a Logpush job**.
2. Select the **HTTP Requests** dataset.
3. Choose **HTTP destination** as the delivery method.
4. Enter the Deep Presence Logpush endpoint URL:
   ```
   https://ingest.deeppresence.ai/v1/logs/cloudflare_logpush?header_X-API-Key=dp_live_YOUR_API_KEY
   ```
   (The API key is passed as a query parameter for Logpush because Logpush does not support custom headers on the push request. Cloudflare's `header_` prefix convention converts the query parameter into an HTTP header on delivery.)
5. Configure the fields to push (see the Fields Captured table above).
6. Enable **gzip compression** for bandwidth efficiency.
7. Save and activate the job.

### Step 3: Verify

1. Wait 1-2 minutes for the first batch to be delivered.
2. Check the Deep Presence dashboard for incoming records.
3. In the Cloudflare dashboard, check the Logpush job status for delivery confirmations.

### Step 4: Done

No further action is needed. Cloudflare will continuously push logs to the Deep Presence endpoint. The Logpush job runs indefinitely until disabled.

---

## Troubleshooting

### No records appearing in dashboard

- Verify the Logpush job is in **Active** state in the Cloudflare dashboard.
- Check that the endpoint URL and API key are correct.
- Test the endpoint directly: `curl -X POST "https://ingest.deeppresence.ai/v1/logs/cloudflare_logpush?header_X-API-Key=dp_live_YOUR_KEY" -H "Content-Type: application/x-ndjson" -d ''`.
- Check the Deep Presence service health endpoint: `GET /health`.

### Logpush job shows delivery errors

- **HTTP 401**: invalid API key. Regenerate and update the Logpush job URL.
- **HTTP 413**: payload too large. This should not happen with default Logpush batch sizes. Contact Deep Presence support.
- **HTTP 5xx**: ingestion service error. Check service status and retry. Cloudflare will retry failed deliveries automatically.

### Missing fields in records

- Logpush field configuration determines which fields are included. Re-check the Logpush job field selection.
- Some fields (e.g., `BotScore`) require Cloudflare Bot Management to be enabled on the zone.
- `ClientRequestHeaders` requires explicit configuration to include specific headers.

### Ownership verification during setup

When creating a Logpush job, Cloudflare may send a test push (empty or minimal payload) to verify the endpoint is reachable and responds correctly. The Deep Presence ingestion endpoint accepts empty payloads gracefully (returns 202 Accepted), so no special action is needed. If the verification fails, double-check the endpoint URL and API key.

### Delayed data

- Logpush delivers in batches, typically every 30-60 seconds. A small delay is expected.
- If delays exceed 5 minutes, check the Cloudflare Logpush status page for service incidents.
