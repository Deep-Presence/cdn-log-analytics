# Cloudflare Worker Integration Guide

Detailed integration guide for capturing HTTP request logs at the Cloudflare edge using a Cloudflare Worker.

---

## How It Works

Cloudflare Workers run JavaScript/TypeScript at the CDN edge, intercepting every request to a configured route before it reaches the origin server or is served from cache. The Deep Presence Worker template:

1. **Intercepts** every request to the client's Cloudflare zone (cache HITs and MISSes alike).
2. **Passes through** to origin/cache first -- the visitor's response is never delayed or modified.
3. **Captures** request and response metadata (25 fields) after the response is returned.
4. **Batches** records in a module-level array (100 records or 10-second flush interval).
5. **Forwards** the batch as a JSON POST to the Deep Presence ingestion endpoint using `ctx.waitUntil()` so the response is not blocked.
6. **Fails open** -- any error in the capture or forwarding logic is caught and swallowed. The client's site is never affected.
7. **Prevents recursion** -- requests to `/v1/logs/` paths are excluded from capture to avoid the Worker capturing its own ingestion POST.

### Why Workers and not Logpush?

Cloudflare Workers are available on **all paid plans** (Pro, Business, Enterprise). Logpush requires an **Enterprise plan**. For clients on Pro or Business, the Worker integration is the recommended path. Enterprise clients may choose either Workers or Logpush (see the Logpush guide).

---

## Fields Captured (25 Fields)

The Worker captures metadata from three sources: request headers, response headers, and the Cloudflare `request.cf` object.

### Request Fields

| Field | Source | Description |
|-------|--------|-------------|
| `timestamp` | `Date.now()` | Epoch milliseconds at request arrival |
| `host` | `url.hostname` | Request hostname |
| `method` | `request.method` | HTTP method (GET, POST, etc.) |
| `path` | `url.pathname` | URL path component |
| `query_params` | `url.search` | Query string without leading `?` |
| `client_ip` | `cf-connecting-ip` header | Visitor's real IP address (authoritative from Cloudflare) |
| `user_agent` | `user-agent` header | Full User-Agent string |
| `referer` | `referer` header | HTTP Referer (null if absent) |
| `sec_fetch_site` | `sec-fetch-site` header | Sec-Fetch-Site value (null if absent) |
| `sec_fetch_dest` | `sec-fetch-dest` header | Sec-Fetch-Dest value (null if absent) |
| `sec_fetch_mode` | `sec-fetch-mode` header | Sec-Fetch-Mode value (null if absent) |
| `accept_language` | `accept-language` header | Accept-Language value (null if absent) |

### Response Fields

| Field | Source | Description |
|-------|--------|-------------|
| `status_code` | `response.status` | HTTP response status code |
| `response_bytes` | `content-length` header | Response body size (null if header absent) |
| `response_time_ms` | `performance.now()` delta | Origin/cache fetch duration in ms |
| `content_type` | `content-type` header | Response Content-Type (null if absent) |
| `cf_ray` | `cf-ray` response header | Cloudflare Ray ID (unique request identifier) |
| `cache_status` | `cf-cache-status` header | HIT, MISS, DYNAMIC, BYPASS, etc. ("UNKNOWN" if absent) |

### Cloudflare `request.cf` Fields

These fields are extracted from Cloudflare's `request.cf` object, which provides rich CDN-native metadata. All are accessed with optional chaining for graceful degradation.

| Field | Source | Description |
|-------|--------|-------------|
| `cf_country` | `cf.country` | ISO 3166-1 alpha-2 country code (falls back to `cf-ipcountry` header) |
| `tls_version` | `cf.tlsVersion` | TLS version (e.g., "TLSv1.3") |
| `http_version` | `cf.httpProtocol` | HTTP protocol (e.g., "HTTP/2", "h3") |
| `cdn_bot_score` | `cf.botManagement.score` | Bot score 0-99 (**Enterprise only**, null on Pro/Business) |
| `colo` | `cf.colo` | Cloudflare edge PoP code (e.g., "DFW", "LHR") |
| `asn` | `cf.asn` | Client's Autonomous System Number |

### Field Mapping to Unified Schema

The server-side adapter maps Worker field names to the unified log schema:

| Worker Field | Unified Schema Field | Notes |
|---|---|---|
| `cf_country` | `country_code` | Skips server-side GeoIP enrichment when present |
| `asn` | `asn_number` | Skips server-side ASN enrichment when present |
| `cf_ray`, `colo` | `cdn_headers` | Stored in metadata dict |
| `content_type` | `content_type` | Direct mapping |
| All other fields | Same name | Direct mapping |

---

## Batching Strategy

The Worker uses a two-threshold batching strategy to balance latency and efficiency:

- **Count threshold**: 100 records. When the in-memory batch reaches 100 records, it is flushed immediately.
- **Time threshold**: 10 seconds. A timer is set when the first record enters an empty batch. If the count threshold is not reached within 10 seconds, the batch is flushed regardless of size.

### Retry policy

- On flush failure, the Worker waits 1 second and retries once.
- If the retry also fails, the batch is dropped. A console error is logged (visible via `wrangler tail`).
- The ingestion service handles occasional data loss gracefully -- CDN-level retries and rollup aggregation ensure analytical accuracy is maintained.

### Concurrency

Within a single Worker isolate, JavaScript is single-threaded, so there are no race conditions on the module-level batch array. Multiple isolates (across Cloudflare edge locations) each maintain their own independent batch.

---

## Availability

| Cloudflare Plan | Worker Available | Bot Score | Notes |
|----------------|-----------------|-----------|-------|
| Free | No | No | Workers require a paid plan |
| Pro | Yes | No | 10 million requests/month included |
| Business | Yes | No | 50 million requests/month included |
| Enterprise | Yes | Yes | Unlimited; Logpush is also available |

Workers pricing beyond the included limits: $0.50 per million requests (as of 2024). For most sites, the included quota is sufficient.

The `cdn_bot_score` field is only available on Enterprise plans with Bot Management enabled. On Pro/Business plans, this field is `null`.

---

## Client Setup Flow

1. **Prerequisites check**: Confirm the client has a Cloudflare paid plan and `wrangler` CLI installed.
2. **Template delivery**: Provide the client with the `edge_integrations/cloudflare_worker/` directory.
3. **Install dependencies**: `cd cloudflare_worker && npm install`.
4. **Configuration**: Client edits `wrangler.json` to set their domain route and ingest URL.
5. **Secret storage**: Client runs `wrangler secret put DP_API_KEY` to store their API key.
6. **Deployment**: Client runs `npm run deploy` (or `wrangler deploy`).
7. **Verification**: Client visits their site, then checks the Deep Presence dashboard for incoming records.
8. **Ongoing**: No maintenance required. The Worker runs autonomously at the edge.

See `edge_integrations/cloudflare_worker/README.md` for the step-by-step instructions delivered to clients.

---

## Development & Testing

The Worker includes a full test suite using `@cloudflare/vitest-pool-workers` (miniflare-backed, real V8 Workers runtime).

```bash
cd edge_integrations/cloudflare_worker
npm install
npm test          # Run tests
npm run dev       # Local development server
npm run typecheck # TypeScript type checking
```

---

## Troubleshooting

### Worker is deployed but no records appear

- Confirm the route pattern matches the client's domain. Run `wrangler tail` to verify the Worker is executing.
- Check that `DP_INGEST_URL` is correctly set and reachable from the Cloudflare edge.
- Verify the API key is valid by checking for 401 responses in the Worker logs.

### High error rate in Worker logs

- Network errors to the ingestion endpoint: check if the ingest service is healthy (`GET /health`).
- Timeout errors: the ingestion endpoint should respond within 5 seconds. If it does not, investigate server-side latency.

### Duplicate records

- Ensure only one Worker is bound to the route. Multiple Workers on the same route will each capture and forward independently.
- Check for duplicate route entries in `wrangler.json` or the Cloudflare dashboard.

### Missing fields

- `client_ip` empty: the `cf-connecting-ip` header is only present when Cloudflare is proxying the request. Ensure the DNS record is proxied (orange cloud).
- `cf_country` empty: same as above -- requires Cloudflare proxy.
- `cache_status` is "UNKNOWN": the `cf-cache-status` header was not present on the response. This can happen for non-cacheable responses (e.g., POST requests, responses with `Cache-Control: no-store`).
- `cdn_bot_score` is null: Bot Management is an Enterprise-only feature. This is expected on Pro/Business plans.
- `tls_version`/`http_version`/`colo`/`asn` is null: `request.cf` may be unavailable in some testing/preview contexts. In production, these fields are always present.

### Worker exceeds CPU time limit

- The Worker performs minimal computation (no enrichment, no classification). If CPU limits are hit, the site is likely extremely high traffic. Consider switching to the Logpush integration (Enterprise) or increasing the batch size to reduce flush frequency.

### Ingest recursion

- If the Worker logs show it is capturing POST requests to the ingestion endpoint, the `DP_INGEST_URL` domain matches the Worker's route domain. The Worker includes built-in recursion prevention (skips `/v1/logs/` paths), but consider using a separate domain for the ingestion endpoint.
