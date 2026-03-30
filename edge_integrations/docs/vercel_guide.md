# Vercel Log Drain Integration Guide

Detailed integration guide for capturing HTTP request logs using Vercel Log Drains.

---

## How It Works

Vercel Log Drains stream structured log data from the Vercel edge to a configured HTTPS webhook endpoint. The Deep Presence Vercel adapter receives these logs and normalises them into the unified schema.

1. The client configures a **Log Drain** in the Vercel dashboard, pointing to the Deep Presence ingestion endpoint.
2. Vercel pushes log events as JSON payloads via HTTPS POST to `POST /v1/logs/vercel`.
3. Each delivery is authenticated via a **verification header** (HMAC signature) that the ingestion service validates.
4. The Vercel adapter normalises Vercel's log format into the unified 37-field schema.

### Key characteristics

- **Edge-level capture**: Vercel Log Drains include all edge-level request data, including cache HITs served from the Vercel CDN without reaching the serverless function.
- **Zero code deployment**: configured entirely through the Vercel dashboard.
- **Webhook-based**: Vercel pushes to the endpoint; there is no polling.
- **HMAC verification**: each delivery includes a signature header that the ingestion service validates to prevent spoofed payloads.

---

## Fields Captured

Vercel Log Drains send a nested payload. HTTP request data is inside a `proxy` object. Top-level fields contain log metadata.

**Note:** `proxy.userAgent` is an **array** of strings, not a single string. The adapter extracts the first element.

| Vercel Field | Unified Schema Field | Description |
|-------------|---------------------|-------------|
| `proxy.timestamp` (or top-level `timestamp`) | `timestamp` | Request timestamp (epoch ms) |
| `proxy.host` (or top-level `host`) | `host` | Request hostname |
| `proxy.method` | `method` | HTTP method |
| `proxy.path` (split on `?`) | `path` | URL path (query stripped) |
| parsed from `proxy.path` | `query_string` | Query string (extracted after `?`) |
| `proxy.clientIp` | `client_ip` | Visitor's IP address (may be hidden by team settings) |
| `proxy.userAgent[0]` | `user_agent` | User-Agent string (first element of array) |
| `proxy.referer` | `referer` | HTTP Referer |
| `proxy.statusCode` | `status_code` | HTTP response status code (-1 mapped to 502) |
| `proxy.responseByteSize` | `response_bytes` | Response body size |
| `proxy.region` | `cdn_headers.region` | Vercel edge region |
| `proxy.vercelCache` | `cache_status` | HIT, MISS, STALE, BYPASS, PRERENDER, REVALIDATED |
| `requestId`, `projectId`, `deploymentId`, `source`, `id`, `proxy.vercelId`, `proxy.pathType` | `cdn_headers` | Vercel-specific metadata dict |

Note: Vercel Log Drains do not natively provide Sec-Fetch-* headers, country codes, ASN, bot scores, or TLS/HTTP version. The ingestion service enriches these fields server-side (GeoIP lookup from `client_ip`).

---

## Client Setup Flow

### Step 1: Navigate to Log Drains

1. Log in to the Vercel dashboard.
2. Go to **Project Settings > Log Drains** (or **Team Settings > Log Drains** for team-wide configuration).

### Step 2: Create a Log Drain

1. Click **Add Log Drain**.
2. Select **HTTPS** as the drain type.
3. Enter the Deep Presence Vercel endpoint URL:
   ```
   https://logs.deeppresence.com/v1/logs/vercel
   ```
4. Select the log sources to capture:
   - **Edge** (required) -- captures all CDN-level requests.
   - **Lambda** (optional) -- captures serverless function logs.
   - **Static** (optional) -- captures static asset requests.
5. Save the Log Drain.
6. Copy the **verification secret** displayed after creation. Provide this secret to Deep Presence during onboarding (it is used to validate HMAC signatures on incoming payloads).

### Step 3: Verify

1. Visit the client's site to generate traffic.
2. Check the Deep Presence dashboard for incoming records within 1-2 minutes.
3. In the Vercel dashboard, check the Log Drain status for delivery confirmations.

### Step 4: Done

The Log Drain runs continuously. No further maintenance is required.

---

## Troubleshooting

### No records appearing in dashboard

- Verify the Log Drain is in **Active** state in the Vercel dashboard.
- Confirm the endpoint URL is correct and reachable.
- Check that the HMAC verification secret was correctly provided to Deep Presence during onboarding.
- Test connectivity: Vercel shows delivery status and error counts in the Log Drain detail view.

### 401 or 403 errors on delivery

- The HMAC verification secret may be incorrect or expired. Regenerate the Log Drain and provide the new secret to Deep Presence.

### Missing cache status data

- Ensure the **Edge** log source is selected in the Log Drain configuration. Lambda-only drains do not include CDN cache status.

### Delayed data

- Vercel Log Drains deliver in near-real-time but may batch deliveries. A delay of up to 30 seconds is normal.
- If delays exceed 5 minutes, check the Vercel status page for service incidents.

### High volume sites

- Vercel Log Drains handle high-throughput sites natively. No client-side batching is required.
- If the ingestion endpoint returns 429 (rate limited), contact Deep Presence to adjust rate limits for the client.
