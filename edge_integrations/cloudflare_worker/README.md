# Deep Presence Log Capture -- Cloudflare Worker

A Cloudflare Worker that captures metadata for every HTTP request at the CDN edge (including cache HITs) and forwards batched records to the Deep Presence log ingestion service.

**Estimated setup time: 10-15 minutes.**

---

## Prerequisites

- A **Cloudflare Pro plan or higher** (Workers are available on all paid plans).
- **Node.js** (v18+) and **npm** installed.
- **Wrangler CLI** installed and authenticated:
  ```bash
  npm install -g wrangler
  wrangler login
  ```
- A **Deep Presence account** with an active API key. You can find your API key in the Deep Presence dashboard under Settings > Integrations.

---

## Setup

### 1. Copy the template

Copy (or clone) the contents of `edge_integrations/cloudflare_worker/` into a local directory:

```bash
cp -r edge_integrations/cloudflare_worker/ ~/deep-presence-worker
cd ~/deep-presence-worker
```

### 2. Install dependencies

```bash
npm install
```

### 3. Configure wrangler.json

Open `wrangler.json` and set your ingest URL:

```json
"vars": {
  "DP_INGEST_URL": "https://logs.deeppresence.com/v1/logs/cloudflare_worker"
}
```

Add your route pattern by adding a `routes` section:

```json
"routes": [
  { "pattern": "yourdomain.com/*", "zone_name": "yourdomain.com" }
]
```

To capture traffic on multiple subdomains, add additional route entries.

### 4. Store your API key as a secret

Never put your API key in `wrangler.json`. Use Cloudflare Secrets:

```bash
wrangler secret put DP_API_KEY
```

You will be prompted to paste the key. It is encrypted at rest and only available to the Worker at runtime.

### 5. Deploy

```bash
npm run deploy
# or: wrangler deploy
```

Wrangler will build and publish the Worker. You should see output confirming the Worker is live on your route(s).

### 6. Verify

1. Visit your site in a browser and generate a few page loads.
2. Open the Deep Presence dashboard and navigate to the AI Crawler Activity view.
3. You should see log records appearing within 10-15 seconds (the Worker batches records and flushes at 100 records or every 10 seconds).

You can also tail the Worker's real-time logs for debugging:

```bash
wrangler tail
```

---

## How It Works

- The Worker intercepts every request to your Cloudflare zone.
- It passes the request through to origin/cache **first** -- the visitor's response is never delayed.
- After the response is returned, the Worker captures 25 fields of request/response metadata (method, path, user agent, cache status, response timing, TLS version, ASN, etc.).
- When the batch reaches 100 records or 10 seconds have elapsed, the Worker sends the batch as a JSON array to the Deep Presence ingestion endpoint using `ctx.waitUntil()`.
- If the POST fails, the Worker retries once after a 1-second delay. If the retry also fails, the batch is dropped.
- **Fail-open**: if anything goes wrong with log capture, the visitor still receives their response. The Worker never crashes or delays the client's site.
- **Recursion prevention**: requests to `/v1/logs/` paths are excluded from capture.

### Fields Captured (25)

| Category | Fields |
|----------|--------|
| **Request** | timestamp, host, method, path, query_params, client_ip, user_agent, referer, sec_fetch_site, sec_fetch_dest, sec_fetch_mode, accept_language |
| **Response** | status_code, response_bytes, response_time_ms, content_type, cf_ray, cache_status |
| **Cloudflare cf** | cf_country, tls_version, http_version, cdn_bot_score (Enterprise only), colo, asn |

---

## Development

### Run tests

```bash
npm test
```

Tests use `@cloudflare/vitest-pool-workers` which provides a miniflare-backed Workers runtime environment.

### Type checking

```bash
npm run typecheck
```

### Local development server

```bash
npm run dev
```

This starts a local Workers development server using Wrangler.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| No records in dashboard | Route pattern does not match your domain | Check `wrangler.json` routes; run `wrangler tail` to confirm the Worker is executing |
| 401 errors in Worker logs | Invalid or missing API key | Re-run `wrangler secret put DP_API_KEY` with the correct key |
| 502 / timeout errors in Worker logs | Ingestion endpoint unreachable | Verify `DP_INGEST_URL` is correct; check Deep Presence service status |
| Worker deployed but not intercepting requests | Zone mismatch | Ensure `zone_name` in routes matches your Cloudflare zone exactly |
| Duplicate records | Multiple Workers on the same route | Remove duplicate Worker routes in the Cloudflare dashboard |
| `cdn_bot_score` always null | Non-Enterprise plan | Bot Management is Enterprise-only; this is expected on Pro/Business |
| `tls_version` / `asn` null in dev | Local dev limitations | `request.cf` fields may be absent in `wrangler dev`; they work in production |

---

## Updating

To update the Worker after template changes:

```bash
cd ~/deep-presence-worker
# Apply any updates to src/index.ts
npm run deploy
```

---

## Uninstalling

```bash
wrangler delete
```

This removes the Worker and its route bindings. Your site will continue to function normally.
