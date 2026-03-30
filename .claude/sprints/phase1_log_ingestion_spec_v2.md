

**DEEP PRESENCE**

**Phase 1 — Log Ingestion Pipeline**

Technical Specification Document — v2

**CDN-Edge-First Architecture**

**Version:** 2.0

**Date:** March 2026

**Classification:** Internal — Engineering

**Status:** Draft

**Architecture:** CDN-Edge-First (Cloudflare Workers, Logpush, Vercel Log Drains, AWS CloudFront)

# Executive Summary

This document specifies the architecture, data schemas, API contracts, classification logic, and non-functional requirements for Phase 1 of the Deep Presence Revenue Attribution project: Server-Side Log Ingestion & AI Crawler Intelligence.

The architecture is CDN-edge-first. All log capture happens at the CDN edge layer (Cloudflare, Vercel, AWS CloudFront), not at the origin server. This is a deliberate design choice: AI crawlers frequently hit cached pages, and requests served from CDN edge cache never reach the origin server. Origin-side middleware would miss the majority of recrawl activity — the single most important signal for citation probability. By capturing at the edge, Deep Presence sees 100% of requests including cache HITs, cache MISSes, and WAF-blocked requests.

**Key architectural decisions:**

* **CDN-edge capture is the only Phase 1 ingestion method.** Four integrations: Cloudflare Workers (Pro/Business/Enterprise), Cloudflare Logpush (Enterprise), Vercel Log Drains, and AWS CloudFront \+ Kinesis Data Firehose.

* **No origin-side code in Phase 1\.** Server-side middleware (Express, FastAPI, Django) is deferred to a future phase as a fallback for clients without supported CDN infrastructure.

* **Adapter-per-CDN, unified schema.** Each CDN has its own adapter that normalises its native log format into a single 37-field unified schema. Downstream consumers never know which CDN the data came from.

* **Separate microservice.** The log ingestion pipeline is a standalone microservice with its own database, independent of the existing Deep Presence monolith.

* **Cache status is a first-class field.** Every record from CDN-edge ingestion includes whether the request was a cache HIT, MISS, or DYNAMIC — critical for measuring recrawl frequency accurately.

# Table of Contents

1\. Introduction & Objectives

2\. Why CDN-Edge, Not Origin

3\. System Architecture & Service Boundaries

4\. Build Sequence

5\. Phase 1A — CDN Edge Integrations

6\. Phase 1B — Deep Presence Ingestion Service

7\. Unified Log Schema

8\. Adapter Architecture

9\. API Contracts

10\. Visitor Classification Specification

11\. Bot Signature Registry

12\. Data Retention & Storage Strategy

13\. Non-Functional Requirements

14\. Observability & Monitoring

15\. Security Considerations

16\. Future Phases — Origin-Side Middleware & JS Tag

17\. Acceptance Criteria

18\. Open Questions & Decisions Required

# 1\. Introduction & Objectives

## 1.1 Purpose

This document provides the detailed technical specification for Phase 1 of the Deep Presence Revenue Attribution project: Server-Side Log Ingestion & AI Crawler Intelligence. It describes the architecture, data schemas, API contracts, classification logic, and non-functional requirements at a level of detail sufficient for engineering to implement without further design clarification. The architecture captures logs at the CDN edge layer, ensuring 100% visibility into all HTTP requests — including cache HITs that origin-side solutions are structurally blind to.

## 1.2 Design Philosophy

* **Edge-first, not origin-first:** AI crawlers hit the CDN edge. That is where we capture them. Every request — cache HIT, cache MISS, blocked by WAF — is visible at the edge and invisible nowhere.

* **Adapter-per-CDN, unified schema:** Each CDN (Cloudflare, Vercel, CloudFront) has its own native log format. Each gets a dedicated adapter that normalises into a single unified schema. Downstream consumers (enrichment, classification, dashboard, correlation) never know which CDN the data came from.

* **Minimal client-side footprint:** The Cloudflare Worker is a compact TypeScript module (\~350 lines including type definitions, batching logic, retry, and safety guards) deployed to the client’s Cloudflare zone. Vercel and CloudFront integrations require zero client-side code — just a dashboard configuration. No npm packages, no pip installs, no application code changes.

* **Server-side intelligence:** All classification, verification, and enrichment happens on Deep Presence infrastructure. The edge integration captures and forwards raw metadata. Nothing else.

* **Resilience without data loss:** CDN-native log delivery mechanisms (Logpush, Log Drains, Firehose) have their own built-in retry, batching, and durability guarantees. We inherit these rather than reimplementing them.

## 1.3 Relationship to PRD

This spec implements sections 4.1 (Log Ingestion Pipeline), 4.2 (Visitor Classification), and 4.4 (Data Retention & Storage) of the Revenue Attribution Product Requirements Document v1.0, dated March 2026\. Section 4.3 (AI Crawler Activity Dashboard) is a frontend deliverable that consumes data produced by this pipeline; its specification is not covered here.

# 2\. Why CDN-Edge, Not Origin

## 2.1 The Cache Blindness Problem

Origin-side middleware (Express middleware, FastAPI middleware, Django middleware) only executes when a request reaches the origin server. Any request served from the CDN’s edge cache is handled entirely at the CDN layer — the origin never sees it, and origin-side middleware never fires.

For AI crawler intelligence, this is a critical failure. RAG/real-time retrieval crawlers (ChatGPT-User, PerplexityBot, OAI-SearchBot) are the highest-value signal for citation probability. These crawlers frequently re-visit popular pages. After the first visit (cache MISS), every subsequent visit within the cache TTL is a cache HIT. Origin-side middleware would capture the first crawl and miss all recrawls. On a well-cached site, this means capturing as little as 10–20% of actual AI crawler activity and completely missing recrawl frequency — the single most important signal for the Citation Probability Score.

## 2.2 What the CDN Edge Sees That the Origin Cannot

| Signal | CDN Edge | Origin Server |
| :---- | :---- | :---- |
| Cache HIT requests | Visible — every request passes through the edge | Invisible — cache HITs never reach origin |
| Cache MISS requests | Visible | Visible |
| Cache status (HIT/MISS/DYNAMIC) | Native field in edge logs | Not available |
| CDN bot score (e.g., Cloudflare 1–99) | Native field (Cloudflare, Akamai) | Not available |
| Edge location / PoP identifier | Native field | Not available |
| WAF/firewall action taken | Native field | Not available (request may be blocked before reaching origin) |
| True client IP (before any proxy) | Authoritative — CDN is the first hop | Derived from X-Forwarded-For (can be spoofed) |
| Country code / ASN | Resolved by CDN at edge (authoritative) | Must resolve server-side (adds latency, requires GeoIP DB) |
| Recrawl frequency (cache HIT count per URL) | Fully measurable | Severely undercounted |

## 2.3 Industry Validation

Profound — the market leader in AI crawler analytics — has evolved their primary ingestion strategy to CDN-native integrations. Their current integration ecosystem includes Cloudflare Workers, Cloudflare Logpush, Vercel Marketplace (Log Drains), AWS CloudFront (Data Firehose), Fastly, Netlify, Akamai Datastream2, and GCP Cloud CDN. Their WordPress plugin (origin-side) exists as a fallback for sites without CDN-level access. Promptmonitor, Writesonic, and Scrunch AI also use CDN integration (primarily Cloudflare) for their crawler tracking features.

# 3\. System Architecture & Service Boundaries

## 3.1 Architectural Decision

The log ingestion pipeline shall be implemented as a separate microservice (the Log Service), distinct from the existing Deep Presence monolith application. The existing monolith handles agent-driven workflows: Research, Gap Analysis, Content Generation, Topic Discovery, Daily Tracker, and Site Audit. These are bursty, relatively low-throughput operations. The log ingestion pipeline is fundamentally different: a continuous, high-volume data firehose operating at 10M+ records per day per client, sustained 24/7. Combining these workload profiles in a single service would create resource contention (CPU-bound enrichment competing with LangGraph agents), failure coupling (a slow log query degrading content generation), scaling mismatch (the monolith scales by user sessions, the log service by total site traffic), and deployment coupling (rapid iteration on bot signatures slowing monolith releases).

## 3.2 Service Boundary

The Log Service owns three things: ingestion (receiving logs from CDN edge integrations), enrichment and classification (visitor typing, bot verification, any enrichment not already provided by the CDN), and storage with read API (writing enriched records, managing retention, serving queries for the dashboard and the correlation job).

It does not own: citations, content strategy, AEO domain logic, the Daily Tracker, the dashboard frontend, client management, or billing. These remain in the monolith. The crawl-to-citation correlation engine (Phase 2\) runs as a scheduled job in the monolith, consuming the Log Service’s read API.

## 3.3 Hard Constraints

* **No shared database.** The Log Service has its own database. Cross-service data access is via APIs only.

* **No monolith dependency on the ingestion hot path.** Ingestion and enrichment work even if the monolith is down.

* **No domain logic in the Log Service.** It knows about HTTP requests, IPs, user agents, and bot signatures. Not citations or content.

* **Internal HTTP for inter-service communication.** Not gRPC. Pragmatic choice for current scale.

## 3.4 High-Level Data Flow

The data flow is: HTTP request hits the client’s CDN edge → CDN edge processes the request (cache HIT or MISS) → CDN forwards log metadata to Deep Presence ingestion endpoint (via Worker async POST, Logpush HTTP push, Vercel Log Drain webhook, or CloudFront Firehose delivery) → Ingestion endpoint receives, validates, and acknowledges → Adapter normalises CDN-native format into unified schema → Enrichment pipeline fills any gaps not covered by the CDN’s native data (e.g., bot signature classification, rDNS verification) → Enriched record written to storage → Dashboard and correlation job query the read API.

# 4\. Build Sequence

| Stage | Scope | Deliverables | Dependency |
| :---- | :---- | :---- | :---- |
| Phase 1A | CDN Edge Integrations | Cloudflare Worker script, Cloudflare Logpush config guide, Vercel Log Drain integration, AWS CloudFront \+ Firehose integration, integration docs per CDN | None — can be developed independently |
| Phase 1B | Deep Presence Ingestion Service | Ingestion API endpoints (one per CDN adapter), adapter layer (CDN-native → unified schema), enrichment pipeline, visitor classification engine, bot signature registry, storage layer, dead letter queue, read API for dashboard and correlation | Phase 1A defines the inbound payload formats |

Phase 1A and 1B can be developed in parallel. The ingestion endpoint can accept payloads from a test Cloudflare Worker while the adapter and enrichment pipeline are being built. A stub endpoint that accepts and stores raw payloads is sufficient for Phase 1A testing.

# 5\. Phase 1A — CDN Edge Integrations

## 5.1 Overview

Phase 1A delivers four CDN integration paths. Each integration captures HTTP request metadata at the CDN edge layer — before and after the CDN’s cache decision — and forwards it to the Deep Presence ingestion endpoint. The client does not install any code into their application. The integration lives entirely at the CDN/edge layer.

## 5.2 Cloudflare Workers Integration (Pro/Business/Enterprise)

### 5.2.1 How It Works

A Cloudflare Worker is a small TypeScript function deployed to the client’s Cloudflare zone. It runs on every request that matches a configured route pattern (e.g., example.com/\*). The Worker intercepts the request, passes it through to the origin (or cache) normally, then asynchronously extracts request/response metadata and POSTs it to the Deep Presence ingestion endpoint using Cloudflare’s ctx.waitUntil() mechanism. This ensures the log forwarding happens after the response is returned to the visitor and adds zero latency to the client’s site.

### 5.2.2 Fields Captured

The Worker captures 24 fields from three sources: request headers, response headers, and Cloudflare's `request.cf` object. The `request.cf` object is a zero-cost, zero-latency metadata object that Cloudflare attaches to every request in the Workers runtime — extracting fields from it adds no overhead to the Worker.

| Field | Source | Extraction |
| :---- | :---- | :---- |
| timestamp | Worker runtime | Date.now() at invocation time (epoch milliseconds) |
| host | Request URL | new URL(request.url).hostname |
| method | Request | request.method |
| path | Request URL | new URL(request.url).pathname |
| query\_string | Request URL | url.search.slice(1) — query string without leading ? |
| client\_ip | CF header | request.headers.get('cf-connecting-ip') — authoritative, not spoofable |
| user\_agent | Request header | request.headers.get('user-agent') |
| referer | Request header | request.headers.get('referer') — null if absent |
| status\_code | Response | response.status (includes both cache-served and origin-served responses) |
| response\_bytes | Response header | Content-Length header parsed as integer — null if header absent |
| response\_time\_ms | Worker runtime | performance.now() delta around fetch() — measures edge-to-origin (or cache) roundtrip |
| content\_type | Response header | response.headers.get('content-type') — null if absent |
| cf\_ray | Response header | response.headers.get('cf-ray') — unique request ID from Cloudflare |
| cf\_country | request.cf object | request.cf.country — ISO country code resolved at edge (falls back to cf-ipcountry header) |
| cache\_status | Response header | response.headers.get('cf-cache-status') — HIT, MISS, DYNAMIC, BYPASS, etc. |
| tls\_version | request.cf object | request.cf.tlsVersion — TLS version (e.g., TLSv1.3) |
| http\_version | request.cf object | request.cf.httpProtocol — HTTP protocol version (e.g., HTTP/2, h3) |
| cdn\_bot\_score | request.cf object | request.cf.botManagement.score — bot score 0-99 (Enterprise with Bot Management only, null on Pro/Business) |
| sec\_fetch\_site | Request header | request.headers.get('sec-fetch-site') — null if absent |
| sec\_fetch\_dest | Request header | request.headers.get('sec-fetch-dest') — null if absent |
| sec\_fetch\_mode | Request header | request.headers.get('sec-fetch-mode') — null if absent |
| accept\_language | Request header | request.headers.get('accept-language') — null if absent |
| colo | request.cf object | request.cf.colo — Cloudflare edge PoP code (e.g., DFW, LHR, FRA) |
| asn | request.cf object | request.cf.asn — client's Autonomous System Number (skips server-side MaxMind ASN lookup) |

Note: The 7 fields sourced from `request.cf` (cf\_country, tls\_version, http\_version, cdn\_bot\_score, colo, asn, and the improved cf\_country source) allow the server-side enrichment pipeline to skip GeoIP and ASN lookups for Cloudflare Worker records, the same optimisation already applied to Logpush records. The `cdn_bot_score` field is only available on Enterprise plans with Bot Management enabled; on Pro/Business plans it is null and the field gracefully degrades.

### 5.2.3 Delivery Mechanism & Batching

The Worker uses ctx.waitUntil() to fire an async POST to the Deep Presence ingestion endpoint after the response has been returned to the client. This is Cloudflare’s recommended pattern for non-blocking background work. The Worker authenticates with Deep Presence using an API key stored as a Cloudflare Secret (wrangler secret put DP\_API\_KEY).

Critical: the Worker must batch records, not send one POST per request. At 278 requests/second (1M records/hour), sending one POST per request would generate 278 outbound subrequests/second per client — overwhelming the ingestion endpoint with HTTP overhead and exhausting the Worker’s subrequest limits.

The batching strategy is as follows: the Worker maintains a module-level array that accumulates log records across invocations within the same isolate. Each invocation appends its record to this array. A flush (POST to the ingestion endpoint) is triggered when either the array reaches 100 records or 10 seconds have elapsed since the last flush, whichever comes first. The flush sends a single POST containing the entire batch as a JSON array.

Cloudflare Workers do not guarantee a single isolate handles all traffic — under high load, multiple isolates may spin up, each with their own buffer array. This means batching is best-effort: average batch sizes will typically be 30–80 records rather than exactly 100\. Even imperfect batching reduces subrequest volume by 30–80x. At 278 records/second, this drops outbound POSTs from 278/second to approximately 4–10/second per client.

If the flush POST fails (network error, timeout, non-2xx response), the Worker shall retry once after a 1-second delay. If the retry also fails, the batch is dropped — the Worker cannot maintain persistent state across isolate recycling, so there is no disk spillover. This is an acceptable tradeoff: CDN-edge delivery is best-effort by design, and the volume of data means occasional dropped batches (during Deep Presence downtime) represent a statistically insignificant gap in coverage.

The Worker shall enforce a maximum batch size of 500 records. If the batch exceeds this limit (e.g., due to sustained flush failures while traffic continues arriving), the oldest records are dropped to prevent memory exhaustion in the Worker isolate. Workers have a 128 MB memory limit; without a cap, a stuck flush combined with sustained traffic could cause the Worker to OOM and crash — violating the fail-open guarantee.

The Worker shall prevent concurrent flushes. If a flush is in progress (including during the retry delay), additional flush triggers from the timer or batch-count threshold are deferred until the current flush completes. Without this guard, two concurrent flushes could both snapshot the same batch (since the array swap and the async POST are not atomic), resulting in duplicate deliveries.

The Worker shall exclude requests to the ingestion endpoint's path prefix (/v1/logs/) from capture, to prevent recursion when the ingestion URL shares the Worker's Cloudflare zone. If a client's Worker route is example.com/\* and their DP\_INGEST\_URL is https://example.com/v1/logs/cloudflare\_worker, every flush POST would itself be captured by the Worker, creating an infinite recursion loop that exhausts the Worker's subrequest limit within seconds.

### 5.2.4 Availability

Cloudflare Workers are available on all paid Cloudflare plans: Pro ($20/month), Business, and Enterprise. The vast majority of B2B companies using Cloudflare are on Pro or above. Workers pricing is usage-based: the first 10 million requests/month are included in the Workers Paid plan ($5/month), with $0.50 per additional million. For a site with 10M pageviews/month, the Worker adds approximately $5/month to the client’s Cloudflare bill.

### 5.2.5 Client Setup Flow

The client’s setup experience shall be: (1) Create a new Cloudflare Worker using wrangler CLI from a Deep Presence-provided template. (2) Configure the wrangler.json with their domain route pattern and the Deep Presence API URL. (3) Store their Deep Presence API key as a Cloudflare secret. (4) Deploy with wrangler deploy. Total estimated setup time: 10–15 minutes for a developer familiar with Cloudflare Workers, or by following the step-by-step integration guide.

## 5.3 Cloudflare Logpush Integration (Enterprise Only)

### 5.3.1 How It Works

Cloudflare Logpush is an Enterprise-only feature that pushes HTTP request logs to an external HTTP endpoint. The client configures a Logpush job in the Cloudflare dashboard (Analytics & Logs → Logpush), selects HTTP destination, enters the Deep Presence ingestion URL (with API key as a query parameter in the URL), filters by their domain, and selects the fields to send. Zero code deployment required — the entire setup is done through the Cloudflare dashboard.

### 5.3.2 Fields Captured

Logpush provides the richest field set of any integration. The following fields shall be requested: ClientIP, ClientRequestHost, ClientRequestMethod, ClientRequestReferer, ClientRequestURI, ClientRequestUserAgent (request fields); EdgeStartTimestamp, EdgeEndTimestamp (performance fields); EdgeResponseBytes, EdgeResponseStatus, EdgeResponseContentType (response fields); ClientSSLProtocol, ClientRequestProtocol (connection fields); ClientRequestHeaders (for Sec-Fetch-\* and Accept-Language extraction). Optional enrichment fields available on Enterprise: BotScore, BotScoreSrc, ClientASN, ClientASNDescription, ClientCountry, CacheCacheStatus, EdgeColoCode, WAFAction, RayID.

### 5.3.3 Delivery Mechanism

Cloudflare pushes logs to the Deep Presence ingestion endpoint via HTTPS POST. Logs are delivered in batches (Cloudflare controls the batch size and frequency). The payload is newline-delimited JSON (NDJSON). Cloudflare handles retry on delivery failure. The ingestion endpoint URL includes the API key as a query parameter: https://ingest.deeppresence.ai/v1/logs/cloudflare\_logpush?header\_X-API-Key=dp\_live\_xxx.

### 5.3.4 Client Setup Flow

The client’s setup experience shall be: (1) Navigate to Cloudflare Dashboard → Analytics & Logs → Logpush. (2) Create a new Logpush job, select HTTP destination. (3) Enter the Deep Presence ingestion URL with API key. (4) Filter by domain and select the required fields. (5) Save. Total estimated setup time: 5 minutes. No code, no CLI, no deployment.

## 5.4 Vercel Log Drains Integration

### 5.4.1 How It Works

Vercel Log Drains forward application logs (including HTTP access logs) to an external HTTPS endpoint. In Phase 1A, clients configure a Log Drain manually via the Vercel dashboard, pointing it at the Deep Presence ingestion endpoint. This requires no code deployment — the entire setup is done through the Vercel dashboard and the Deep Presence onboarding flow.

A Vercel Marketplace listing (where clients install Deep Presence as a connectable integration directly from the Vercel Marketplace, similar to Profound's listing) is planned as a follow-up after the manual integration has been stress-tested in production with initial clients. The Marketplace listing streamlines onboarding (one-click install, OAuth-based account linking) but is functionally equivalent — the underlying Log Drain mechanism and payload format are identical.

### 5.4.2 Payload Structure & Fields Captured

Vercel Log Drains send a JSON array (or NDJSON) where each entry contains a nested `proxy` object with the HTTP request data. Top-level fields are log metadata (projectId, deploymentId, source type, environment). The `proxy` object is present on log entries from sources that handle HTTP requests (edge, lambda, static, external, firewall) but absent on build logs.

The following table maps Vercel payload fields to the unified schema:

| Vercel Field | Unified Schema Field | Notes |
| :---- | :---- | :---- |
| `proxy.timestamp` (fallback: top-level `timestamp`) | `timestamp` | Epoch milliseconds. Proxy timestamp preferred; top-level used as fallback. |
| `proxy.host` (fallback: top-level `host`) | `host` | Request hostname. |
| `proxy.method` | `method` | HTTP method (uppercased by adapter). |
| `proxy.path` (split on `?`) | `path` | URL path component. Query string is stripped and mapped separately. |
| parsed from `proxy.path` | `query_string` | Query portion after `?` in proxy.path. Parsed using `urllib.parse.urlsplit`. |
| `proxy.clientIp` | `client_ip` | May be absent if the Vercel team has IP Address Visibility disabled in privacy settings. Adapter defaults to empty string. |
| `proxy.userAgent[0]` | `user_agent` | **Critical: this is an array of strings**, not a single string. Vercel normalises all HTTP header values as arrays. The adapter extracts the first element. If treated as a string, it would store `["Mozilla/5.0 ..."]` (with brackets), breaking all bot signature matching. |
| `proxy.referer` | `referer` | HTTP Referer header. Empty string mapped to null. |
| `proxy.statusCode` | `status_code` | HTTP response status code. **Vercel may send `-1` for failed requests** (function timeout, connection reset). The adapter shall map `-1` to `502` (Bad Gateway), which matches the status Vercel returns to the client in these cases. |
| `proxy.responseByteSize` | `response_bytes` | Response body size in bytes. Optional — may be absent. |
| `proxy.vercelCache` | `cache_status` | CDN cache status. Values: `HIT`, `MISS`, `STALE`, `BYPASS`, `PRERENDER`, `REVALIDATED`. May be absent on lambda-only log entries. |
| `proxy.region` | `cdn_headers.region` | Vercel edge region where the request was processed. |
| `requestId`, `projectId`, `deploymentId`, top-level `source`, `id`, `proxy.vercelId`, `proxy.pathType`, `environment`, `executionRegion` | `cdn_headers` | Vercel-specific metadata collected into a dict. |
| — | `response_time_ms` | Not provided by Vercel. Defaults to 0. |
| — | `country_code`, `asn_number`, `asn_name` | Not provided. Enriched server-side via GeoIP/ASN lookup. |
| — | `cdn_bot_score` | Not provided. Vercel does not offer a CDN-level bot score. |
| — | `sec_fetch_site`, `sec_fetch_dest`, `sec_fetch_mode`, `accept_language` | Not provided. These request headers are not included in Vercel Log Drain payloads. |
| — | `content_type`, `tls_version`, `http_version` | Not provided. |

Key implementation notes:
* **Build logs have no `proxy` object.** Vercel Log Drains can include build-step output (source type `build`), which has no HTTP request data and no `proxy` object. The adapter skips these records gracefully and logs a warning. Clients should configure their Log Drain to include Edge and/or Lambda sources to capture HTTP request data.
* **JSON and NDJSON formats.** Vercel Log Drains can be configured to send JSON (array) or NDJSON (newline-delimited) format. The adapter attempts JSON array parsing first and falls back to NDJSON line-by-line parsing. Both formats produce identical records.
* **Idempotency key.** The adapter uses Vercel's top-level `id` field (guaranteed unique per log event) combined with `requestId` as the primary idempotency key. This is more robust than the spec-standard composite key (timestamp+client\_ip+path) because Vercel's `id` is globally unique and works even when client IPs are hidden. If both `id` and `requestId` are absent, the adapter falls back to the spec-standard composite key.

### 5.4.3 Authentication — HMAC Signature Verification

Vercel signs every Log Drain delivery with HMAC-SHA1 via the `x-vercel-signature` HTTP header. The ingestion endpoint verifies this signature using the drain’s webhook secret to prevent spoofed payloads.

**Verification mechanism:**
* Algorithm: HMAC-SHA1.
* Input: raw request body bytes (before any JSON parsing).
* Key: the drain’s webhook secret (generated by Vercel when the Log Drain is created, or provided by the client).
* Output: hex-encoded digest string in the `x-vercel-signature` header.
* The ingestion endpoint shall use constant-time comparison (`hmac.compare_digest` in Python) to prevent timing attacks.

**Drain creation handshake:** When a Log Drain is first created, Vercel sends a verification request with an empty body to the configured endpoint. The endpoint must respond with HTTP `200 OK` (not `202 Accepted`) to confirm it is alive and accepting deliveries. This is a one-time verification — all subsequent deliveries are standard POST requests with HMAC-signed payloads returning `202 Accepted`.

**Secret exchange during onboarding:** The HMAC secret is exchanged during client onboarding as follows: (1) The client creates a Log Drain in the Vercel dashboard. (2) Vercel displays a webhook verification secret after the drain is created. (3) The client provides this secret to Deep Presence via the onboarding flow (securely stored as `vercel_webhook_secret` in the service configuration). (4) The ingestion endpoint uses this secret to verify all subsequent deliveries from that drain.

### 5.4.4 Client Setup Flow (Phase 1A — Manual Log Drain)

The Phase 1A client setup uses Vercel’s built-in Log Drain configuration. No Marketplace listing is required.

The client’s setup experience shall be:

1. **Log in to the Vercel dashboard.** Navigate to Project Settings → Log Drains (for per-project drains) or Team Settings → Log Drains (for team-wide drains).
2. **Create a new Log Drain.** Click “Add Log Drain”, select **HTTPS** as the drain type.
3. **Enter the Deep Presence ingestion endpoint URL:** `https://logs.deeppresence.com/v1/logs/vercel`
4. **Select log sources to capture:**
   * **Edge** (required) — captures all CDN-level requests, including cache HITs.
   * **Lambda** (optional) — captures serverless function invocations.
   * **Static** (optional) — captures static asset requests.
   * Do **not** select Build — build logs have no HTTP request data and will be skipped by the adapter.
5. **Select the delivery format:** JSON is recommended. NDJSON is also supported.
6. **Save the Log Drain.** Vercel will send a verification request to the endpoint (empty body, expects HTTP 200).
7. **Copy the webhook verification secret** displayed by Vercel after the drain is created.
8. **Provide the secret to Deep Presence** during the client onboarding flow. Deep Presence stores it securely and uses it to verify all subsequent HMAC-signed deliveries.
9. **Verify data flow.** Visit the client’s site to generate traffic. Check the Deep Presence dashboard for incoming records within 1–2 minutes. Check the Vercel Log Drain status page for delivery confirmations.

Total estimated setup time: 5–10 minutes. Zero code deployment required.

**Future: Vercel Marketplace listing.** After the manual integration has been validated in production with initial clients, Deep Presence will pursue a Vercel Marketplace listing. This will streamline onboarding to a one-click install with OAuth-based account linking and automatic secret exchange — the same pattern Profound uses. The underlying Log Drain mechanism and payload format are identical; only the onboarding UX changes.

## 5.5 AWS CloudFront \+ Kinesis Data Firehose Integration

### 5.5.1 How It Works

AWS CloudFront supports Real-Time Logs, which stream access log records to Amazon Kinesis Data Firehose. Firehose can deliver logs to an HTTP endpoint (Deep Presence’s ingestion API). The client configures a Firehose delivery stream pointing to Deep Presence, then enables CloudFront Real-Time Logs with that Firehose stream as the destination. This captures every request at the CloudFront edge, including cache HITs.

### 5.5.2 Fields Captured

CloudFront Real-Time Logs are delivered as **tab-separated values (TSV)** — not JSON. Each base64-decoded Firehose record is a single line of tab-separated fields with no field names (unless a header row is present). The field order is determined by the client's CloudFront Real-Time Log configuration.

Deep Presence requires 17 fields configured in the following positional order. Clients must select these fields in exactly this order when creating their CloudFront Real-Time Log configuration:

| Position | CloudFront Field | Unified Schema Field | Type | Description |
| :---- | :---- | :---- | :---- | :---- |
| 0 | `timestamp` | `timestamp` | float | Unix epoch seconds with fractional part (e.g., `1711641121.847`). NOT milliseconds. |
| 1 | `c-ip` | `client_ip` | string | Client IP address (IPv4 or IPv6). Authoritative from CloudFront edge. |
| 2 | `sc-status` | `status_code` | int | HTTP response status code. Records with unparseable status codes are skipped (not defaulted). |
| 3 | `sc-bytes` | `response_bytes` | int | Response size in bytes. `"-"` if unavailable → null. |
| 4 | `cs-method` | `method` | string | HTTP method (GET, POST, HEAD, etc.). Uppercased by adapter. |
| 5 | `cs(Host)` | `host` | string | Request Host header. |
| 6 | `cs-uri-stem` | `path` | string | URL path. If the value contains `?`, the adapter splits it into path and query\_string (ignoring `cs-uri-query`) to prevent double-counting. |
| 7 | `cs-uri-query` | `query_string` | string | Query string without leading `?`. `"-"` → null. Used only when `cs-uri-stem` does not contain `?`. |
| 8 | `cs(User-Agent)` | `user_agent` | string | **URL-encoded by CloudFront** (spaces as `%20`, parentheses as `%28`/`%29`, semicolons as `%3B`, etc.). The adapter **must** URL-decode using `urllib.parse.unquote` (NOT `unquote_plus`). Failure to decode will cause bot signature matching to fail for any pattern containing encoded characters. `"-"` → empty string. |
| 9 | `cs(Referer)` | `referer` | string | HTTP Referer header. `"-"` → null. |
| 10 | `x-edge-result-type` | `cache_status` | string | Cache result type: `Hit`, `Miss`, `RefreshHit`, `Error`, `LimitExceeded`, `CapacityExceeded`, `Redirect`. `"-"` → null. |
| 11 | `x-edge-request-id` | `cdn_headers` | string | Unique CloudFront request identifier. Stored in `cdn_headers.x_edge_request_id`. Equivalent to `CF-Ray` for Cloudflare — used in idempotency key computation and debugging. |
| 12 | `x-edge-location` | `cdn_headers` | string | CloudFront edge PoP code (e.g., `DFW50-C1`). Stored in `cdn_headers.x_edge_location`. |
| 13 | `cs-protocol` | (not mapped) | string | `http` or `https`. No dedicated unified schema field — transport protocol is implicit. |
| 14 | `cs-protocol-version` | `http_version` | string | HTTP protocol version (e.g., `HTTP/2.0`, `HTTP/1.1`). `"-"` → null. |
| 15 | `cs(Accept-Language)` | `accept_language` | string | Accept-Language header. Useful for distinguishing human vs bot traffic (bots rarely send Accept-Language). `"-"` → null. |
| 16 | `time-to-first-byte` | `response_time_ms` | float | Edge TTFB in seconds (e.g., `0.045`). Converted to integer milliseconds by the adapter (0.045 → 45). `"-"` → 0. |

**CloudFront-specific encoding notes:**

* **`"-"` is the null marker.** CloudFront uses the literal string `"-"` for absent or empty values, not JSON null or empty string. The adapter converts these to `None` (or `""` for User-Agent, `0` for TTFB).
* **User-Agent is URL-encoded.** This is unique to CloudFront among the four CDN integrations. Cloudflare, Vercel, and origin-side sources provide raw User-Agent strings. CloudFront percent-encodes them. The adapter must decode before storing.
* **Timestamps are epoch seconds (not milliseconds).** Cloudflare Worker uses epoch milliseconds (e.g., `1711641121847`). CloudFront uses epoch seconds with fractional part (e.g., `1711641121.847`). The adapter handles this distinction.

**Fields NOT available from CloudFront Real-Time Logs:** country\_code (enriched via GeoIP), asn\_number/asn\_name (enriched via MaxMind ASN), Sec-Fetch-\* headers (not logged by CloudFront), cdn\_bot\_score (CloudFront does not provide a bot score), content\_type (not in the selected field set).

### 5.5.3 Client Setup Flow

The client’s setup experience shall be: (1) Create a Kinesis Data Firehose delivery stream in AWS Console, configure HTTP endpoint destination pointing to Deep Presence ingestion URL. (2) Configure the Firehose delivery stream with the Deep Presence API key in the HTTP headers. (3) Enable CloudFront Real-Time Logs on their distribution, selecting the Firehose stream as destination. (4) Select the fields to log. Total estimated setup time: 15–20 minutes. Requires AWS Console access but no application code changes.

## 5.6 Integration Priority

| Integration | Priority | Market Coverage | Notes |
| :---- | :---- | :---- | :---- |
| Cloudflare Workers | P0 | \~80% of B2B sites use Cloudflare | Highest coverage, available on Pro+ plans. Build first. |
| Cloudflare Logpush | P0 | Enterprise Cloudflare clients | Zero-code setup, richest field set. Shares ingestion endpoint with Workers. |
| Vercel Log Drains | P1 | Next.js / Vercel-hosted sites | Marketplace listing required. High-value for modern SaaS/B2B. |
| AWS CloudFront \+ Firehose | P1 | AWS-hosted enterprise sites | More complex setup, but covers large enterprise segment. |

# 6\. Phase 1B — Deep Presence Ingestion Service

## 6.1 Overview

The ingestion service is the server-side backend that receives log payloads from CDN edge integrations, normalises them via the adapter layer, enriches them with any data not provided by the CDN, classifies each request into a visitor type, and writes the fully enriched records to storage. It is a FastAPI application deployed on Deep Presence infrastructure with its own dedicated database.

## 6.2 Ingestion Endpoints

Each CDN integration has its own dedicated ingestion endpoint. This is necessary because each CDN sends logs in a different format (JSON array from Workers, NDJSON from Logpush, structured JSON from Vercel, base64-encoded from Firehose). Each endpoint knows how to parse its CDN’s native format and routes the parsed records through the appropriate adapter.

| Endpoint | Method | Payload Format | Auth |
| :---- | :---- | :---- | :---- |
| POST /v1/logs/cloudflare\_worker | POST | JSON array | X-API-Key header |
| POST /v1/logs/cloudflare\_logpush | POST | NDJSON (gzip) | API key in URL query param |
| POST /v1/logs/vercel | POST | JSON (Vercel Log Drain format) | Verify header signature |
| POST /v1/logs/cloudfront | POST | JSON (Firehose delivery format) | API key in HTTP header |

## 6.3 Request Processing Pipeline

Each incoming request follows the same processing stages after CDN-specific parsing:

1. **1\. Authenticate:** Validate the API key. Reject with 401 if invalid. Extract client\_id.

2. **2\. Rate Limit:** Per-client sliding window in Redis. Reject with 429 \+ Retry-After if exceeded.

3. **3\. Parse:** CDN-specific parsing (JSON array, NDJSON, Firehose format). Reject with 400 if malformed.

4. **4\. Adapt:** Pass parsed records through the CDN-specific adapter to produce unified schema records. See Section 8\.

5. **5\. Validate:** Validate each adapted record against the unified schema. Invalid records go to the dead letter queue.

6. **6\. Acknowledge:** Return 202 Accepted with count of accepted/rejected records. Client (or CDN) is unblocked.

7. **7\. Enrich (async):** Post-acknowledgement, enqueue for async enrichment. See Section 6.4.

## 6.4 Enrichment Pipeline

The enrichment pipeline is split into two stages to ensure throughput is never bottlenecked by network-bound operations. The fast path runs all in-memory operations and writes the record to storage immediately. The slow path handles DNS verification asynchronously and updates records after the fact.

### 6.4.1 Fast Path (Synchronous, Sub-Millisecond)

Every record passes through the fast path before being written to storage. All operations in the fast path are in-memory with no network I/O:

* **GeoIP Resolution (conditional):** Only needed if the CDN did not provide country\_code. Cloudflare Workers provide country\_code natively via request.cf.country; Cloudflare Logpush provides ClientCountry; CloudFront provides edge-location-based geo. If the field is already populated by the adapter, this stage is skipped. Uses MaxMind GeoLite2 in-memory database. Lookup time: \~1–5 microseconds. Database updated weekly via automated process.

* **IP-to-ASN Resolution (conditional):** Resolve ASN number and organisation name from the client IP. Uses MaxMind ASN in-memory database. Lookup time: \~1–5 microseconds. Required for bot verification — legitimate AI crawlers originate from known cloud provider ASNs (Microsoft/Azure for OpenAI, AWS/GCP for Anthropic and Google). Skipped if the CDN already provides ASN (Cloudflare Workers via request.cf.asn, or Cloudflare Logpush with ClientASN field).

* **Session ID Computation:** A session identifier computed by hashing client\_ip \+ user\_agent \+ 30-minute time window. The time window is the floor of the timestamp to the nearest 30-minute boundary. Hash algorithm: SHA-256, truncated to 16 characters. Produces a deterministic session ID for both bots and humans. Computation time: \~1 microsecond.

* **Visitor Classification:** Each record is classified into exactly one visitor type using the cascade defined in Section 10: UA signature match → header heuristics for agentic bots → CDN bot score (available natively from Cloudflare) → human default. The classification result sets visitor\_type, ai\_platform, and bot\_identifier. The ip\_verified field is set to null at this stage — it is populated by the slow path. Computation time: \~5–10 microseconds (pre-compiled regex or Aho-Corasick matching).

* **Referer AI Platform Detection:** Check if the referer domain matches a known AI platform (chatgpt.com, perplexity.ai, claude.ai, gemini.google.com, copilot.microsoft.com, you.com, phind.com). Set referer\_is\_ai and referer\_ai\_platform fields. Computation time: \~1 microsecond (hash set lookup).

After the fast path completes, the record is written to storage with ip\_verified \= null for AI crawler records. The fast path can sustain 50,000+ records/second on a single worker because every operation is an in-memory lookup with no network I/O.

### 6.4.2 Slow Path — Bot Identity Verification (Asynchronous)

The slow path is a separate worker pool that runs independently of the fast path. It picks up records from storage where visitor\_type starts with ai\_crawler\_\* and ip\_verified is null, and performs forward-confirmed reverse DNS verification:

* **Step 1:** Reverse DNS — resolve client\_ip to a hostname (PTR query). Latency: 10–200ms depending on resolver and authoritative nameserver.

* **Step 2:** Forward DNS — resolve the returned hostname back to an IP (A/AAAA query). Latency: 10–200ms.

* **Step 3:** Confirm the forward-resolved IP matches the original client\_ip. Additionally, check the IP against published IP ranges from OpenAI, Anthropic, Google, and Perplexity.

* **Step 4:** Update the record in storage with ip\_verified \= true or false.

The slow path is decoupled from the main ingestion flow. Records appear in the dashboard and are queryable within seconds of ingestion (with a “verification pending” status). The verification result appears within minutes.

### 6.4.3 DNS Verification Cache

The same AI crawler IP (e.g., GPTBot from 20.15.x.x) will hit hundreds or thousands of different pages. The DNS verification result is the same for every request from that IP — it does not change per URL. The slow path shall maintain a DNS verification cache (Redis hash or in-memory LRU) keyed by IP address with a 24-hour TTL. Before performing DNS queries, the slow path checks the cache. If a result exists, it applies the cached result immediately without any DNS I/O.

AI crawlers typically use a small pool of IPs (10–50 IPs per provider). After the first few minutes of operation, the cache will contain verification results for all active crawler IPs. This reduces DNS query volume by 95%+ and means the slow path worker pool processes most records in microseconds (cache hit) rather than hundreds of milliseconds (actual DNS query).

## 6.5 Dead Letter Queue

Records failing schema validation or adapter normalisation are written to a dead letter queue (DLQ) rather than silently dropped. The DLQ is a separate storage table that retains failed records with the original raw payload plus the validation error message. DLQ records are retained for 30 days and surfaced in the internal monitoring dashboard. This enables debugging of CDN integration issues and identifying systematic data quality problems.

## 6.6 Idempotency

The ingestion pipeline shall guarantee at-least-once delivery. Duplicate records (caused by CDN retry on delivery failure or Cloudflare Worker retry) shall be detected using a composite idempotency key: hash of timestamp \+ client\_ip \+ path. If a record with an identical idempotency key already exists in the storage layer (within a 1-hour window), the duplicate is silently discarded.

## 6.7 Write Batching Strategy

Individual INSERT statements are insufficient for the target throughput. At 2,780 records/second (10 clients at 1M records/hour each), individual INSERTs would require 2,780 transactions/second, each with WAL write overhead, fsync pressure, and index update cost. Under sustained load, write latency climbs and the pipeline backs up.

The storage layer shall use an explicit write batcher. Enriched records from the fast path are accumulated in an in-memory buffer. The buffer flushes when either of two conditions is met:

* **Record count threshold:** The buffer contains 500 records.

* **Time interval threshold:** 200 milliseconds have elapsed since the last flush.

Each flush issues a single multi-row INSERT (or PostgreSQL COPY command for maximum throughput). A multi-row INSERT with 500 rows is 50–100x faster than 500 individual INSERTs because transaction overhead, WAL write, and index updates are amortised across the entire batch. PostgreSQL COPY can sustain 50,000–100,000 rows/second; multi-row INSERT can sustain 20,000–50,000 rows/second. At 2,780 records/second, the write batcher uses approximately 3–6% of COPY capacity — comfortable headroom for growth to 50+ clients.

If a batch write fails (database connection error, constraint violation), the batcher retries the entire batch once. If the retry fails, the batcher splits the batch in half and retries each half independently. This isolates the offending record(s) without losing the rest of the batch. Records that still fail after splitting are routed to the dead letter queue.

## 6.8 Database Topology — Read Replica

While the write batcher is ingesting 2,780+ records/second, the dashboard simultaneously runs aggregation queries over potentially 50M records (30-day windows with GROUP BY, COUNT, time-bucketing). Running read queries against the same database instance that is handling sustained writes creates I/O contention: writes need WAL flushes and index updates, reads need sequential scans and sort buffers, and both compete for the same buffer pool.

The database topology shall use a write primary and at least one streaming read replica:

* **Write primary:** Handles all ingestion writes (COPY/INSERT from the write batcher) and all slow-path bot verification updates. Optimised for write throughput.

* **Read replica:** PostgreSQL streaming replication with 1–5 seconds of lag. Handles all read traffic: dashboard queries, the correlation job’s read API calls, and ad-hoc analytics. The dashboard’s sub-3-second SLA is unaffected by write volume because reads and writes are on physically separate instances.

The replication lag (1–5 seconds) is fully acceptable — the dashboard does not require real-time-to-the-second data, and the correlation job runs on a 15-minute schedule. This topology also enables independent scaling: if read query volume grows, add more read replicas. If write volume grows, scale the primary or shard by client\_id.

# 7\. Unified Log Schema

The unified log schema defines the final shape of every record after ingestion, adapter normalisation, and enrichment. This is the schema stored in the database and consumed by the dashboard and the Phase 2 correlation engine. Total: 37 fields per record.

| Field | Type | Null? | Source | Description |
| :---- | :---- | :---- | :---- | :---- |
| id | UUID | No | Generated | Unique record identifier, generated server-side. |
| client\_id | UUID | No | Auth | Client tenant ID, resolved from API key at ingestion. |
| site\_id | string | Yes | Config | Site identifier for multi-domain clients. Falls back to host. |
| source | enum | No | Adapter | Ingestion method: cloudflare\_worker, cloudflare\_logpush, vercel\_log\_drain, cloudfront\_firehose. |
| timestamp | datetime | No | CDN edge | Original request timestamp (ISO 8601 UTC). |
| ingested\_at | datetime | No | Generated | Timestamp when the record was received by the ingestion endpoint. |
| client\_ip | string | No | CDN edge | Client IP address (IPv4 or IPv6). Authoritative from CDN. |
| user\_agent | string | No | CDN edge | Raw User-Agent string. |
| method | string | No | CDN edge | HTTP method (GET, POST, HEAD, etc.). |
| host | string | No | CDN edge | Request hostname. |
| path | string | No | CDN edge | URL path component. |
| query\_string | string | Yes | CDN edge | Query string (redacted where applicable). |
| status\_code | integer | No | CDN edge | HTTP response status code (edge response, not origin). |
| response\_bytes | integer | Yes | CDN edge | Response size in bytes (edge to client). |
| response\_time\_ms | integer | Yes | CDN edge | Request processing time in ms. Computed from edge timestamps where available. |
| content\_type | string | Yes | CDN edge | Response Content-Type header (e.g., text/html, application/json). Provided by Cloudflare (Worker and Logpush) and CloudFront. Not provided by Vercel. |
| referer | string | Yes | CDN edge | HTTP Referer header. |
| referer\_is\_ai | boolean | No | Enrichment | True if referer domain matches a known AI platform. |
| referer\_ai\_platform | string | Yes | Enrichment | Normalised AI platform name from referer (openai, perplexity, etc.). |
| sec\_fetch\_site | string | Yes | CDN edge | Sec-Fetch-Site header. |
| sec\_fetch\_dest | string | Yes | CDN edge | Sec-Fetch-Dest header. |
| sec\_fetch\_mode | string | Yes | CDN edge | Sec-Fetch-Mode header. |
| accept\_language | string | Yes | CDN edge | Accept-Language header. |
| tls\_version | string | Yes | CDN edge | TLS version. |
| http\_version | string | Yes | CDN edge | HTTP protocol version. |
| cdn\_headers | jsonb | Yes | CDN edge | CDN-specific headers map (CF-Ray, edge PoP, etc.). |
| country\_code | string(2) | Yes | CDN / Enrich | ISO 3166-1 alpha-2. Provided natively by Cloudflare; enriched server-side for others. |
| asn\_number | integer | Yes | CDN / Enrich | Autonomous System Number. Provided by Logpush; enriched for others. |
| asn\_name | string | Yes | Enrichment | ASN organisation name. |
| session\_id | string(16) | No | Enrichment | SHA-256(IP+UA+30min window)\[:16\]. |
| visitor\_type | enum | No | Classification | Classified visitor category (see Section 10). |
| ai\_platform | string | Yes | Classification | AI platform name (openai, anthropic, google, perplexity, etc.). |
| bot\_identifier | string | Yes | Classification | Specific bot name (GPTBot, ClaudeBot, etc.). |
| ip\_verified | boolean | Yes | Verification | True if forward-confirmed rDNS \+ IP range verification passed. |
| cache\_status | string | No\* | CDN edge | CDN cache status: HIT, MISS, DYNAMIC, BYPASS, EXPIRED, etc. \*Nullable only for future origin-side fallback sources. |
| cdn\_bot\_score | integer | Yes | CDN edge | CDN-computed bot score (e.g., Cloudflare 1–99). Available on Cloudflare Enterprise with Bot Management. |
| idempotency\_key | string(32) | No | Generated | SHA-256(timestamp+client\_ip+path)\[:32\] for deduplication. |

# 8\. Adapter Architecture

## 8.1 Design Pattern

Each CDN integration has a dedicated adapter module that transforms the CDN’s native log format into the unified schema. Adapters implement a common interface: accept a raw payload in the CDN’s format, return a list of unified schema records. The adapter is responsible for field mapping, type coercion, timestamp normalisation, and setting the source field (cloudflare\_worker, cloudflare\_logpush, vercel\_log\_drain, cloudfront\_firehose).

Adapters are stateless, pure functions. They do not perform enrichment, classification, or storage. They only map fields. This ensures adapters are fast, testable, and independently deployable.

**Header-row detection (CloudFront-specific):** CloudFront Real-Time Logs are tab-separated with configurable field ordering. If a client configures fields in a different order than the recommended positional mapping, the adapter could silently misassign values to every field. To mitigate this, the CloudFront adapter shall detect header rows in Firehose deliveries: if the first line of a decoded `data` field contains enough known CloudFront field names (e.g., `timestamp\tc-ip\tsc-status\t...`), the adapter treats it as a header row, builds a dynamic name→position mapping, and skips the line. This detected mapping persists across all `records[]` entries in the same Firehose delivery batch. If no header row is present, the adapter falls back to the expected positional mapping defined in Section 5.5.2. This provides resilience to client-side field reordering without requiring per-client configuration.

## 8.2 Adapter Field Mapping

Each adapter maps the CDN’s native field names to the unified schema field names. Fields that the CDN does not provide are set to null and filled later by the enrichment pipeline. Fields that the CDN provides natively (e.g., country\_code from Cloudflare’s cf-ipcountry) bypass the corresponding enrichment stage.

| Unified Field | CF Worker | CF Logpush | Vercel | CloudFront |
| :---- | :---- | :---- | :---- | :---- |
| client\_ip | cf-connecting-ip | ClientIP | proxy.clientIp | c-ip |
| user\_agent | user-agent header | ClientRequestUserAgent | proxy.userAgent\[0\] (array) | cs(User-Agent) |
| method | request.method | ClientRequestMethod | proxy.method | cs-method |
| host | url.hostname | ClientRequestHost | proxy.host | cs(Host) |
| path | url.pathname | ClientRequestURI (parsed) | proxy.path (split on ?) | cs-uri-stem |
| query\_string | url.search.slice(1) | ClientRequestURI (parsed) | proxy.path (parsed) | cs-uri-query |
| status\_code | response.status | EdgeResponseStatus | proxy.statusCode | sc-status |
| response\_bytes | response headers | EdgeResponseBytes | proxy.responseByteSize | sc-bytes |
| response\_time\_ms | performance.now() delta | EdgeEnd \- EdgeStart (computed) | \-\- | time-to-first-byte (seconds → ms) |
| referer | referer header | ClientRequestReferer | proxy.referer | cs(Referer) |
| content\_type | content-type header | EdgeResponseContentType | \-\- | \-\- (not in selected fields) |
| cache\_status | cf-cache-status header | CacheCacheStatus | proxy.vercelCache | x-edge-result-type |
| country\_code | request.cf.country (fallback: cf-ipcountry header) | ClientCountry | \-\- (enrich) | edge geo |
| asn\_number | request.cf.asn | ClientASN | \-\- (enrich) | null (enrich) |
| asn\_name | \-\- (enrich) | ClientASNDescription | \-\- (enrich) | null (enrich) |
| cdn\_bot\_score | cf.botManagement\* | BotScore | \-\- | null |
| tls\_version | request.cf.tlsVersion | ClientSSLProtocol | \-\- | ssl-protocol |
| http\_version | request.cf.httpProtocol | ClientRequestProtocol | \-\- | cs-protocol-version |
| sec\_fetch\_\* | request headers | ClientRequestHeaders (extracted) | \-\- | \-\- |
| accept\_language | request header | ClientRequestHeaders (extracted) | \-\- | cs(Accept-Language) |
| cdn\_headers | cf\_ray, colo | RayID, EdgeColoCode, BotScoreSrc, WAFAction | requestId | x-edge-request-id, x-edge-location |

\* cf.botManagement.score is only available on Cloudflare Enterprise zones with Bot Management enabled. On Pro/Business zones, this field is null.

## 8.3 Adding a New CDN Adapter

Adding support for a new CDN (e.g., Fastly, Netlify, Akamai) requires: (1) a new ingestion endpoint in the API router, (2) a new adapter module that maps the CDN’s native format to the unified schema, (3) an integration guide document for clients. No changes to the enrichment pipeline, classifier, storage layer, or dashboard are required. The adapter pattern ensures new CDN integrations are additive and isolated.

# 9\. API Contracts

## 9.1 Ingestion Endpoints

Each CDN-specific endpoint is defined in Section 6.2. All endpoints return the same response contract:

| Status | Meaning | Body |
| :---- | :---- | :---- |
| 202 | Accepted. Payload validated, records queued for enrichment. | { "accepted": N, "rejected": M, "batch\_id": "uuid" } |
| 400 | Bad request. Payload could not be parsed. | { "error": "description" } |
| 401 | Unauthorised. API key is invalid or missing. | { "error": "invalid\_api\_key" } |
| 429 | Rate limited. | { "error": "rate\_limited", "retry\_after": seconds } |

## 9.2 Internal Read API

The Log Service exposes an internal read API (not publicly accessible, authenticated via service-to-service token) for the correlation job and dashboard queries. The correlation job (which runs as a scheduled job in the monolith) calls POST /internal/v1/crawl-data with a list of URLs and a time window (default: 7 days), and receives crawl records grouped by URL and AI platform. Fields returned include: URL, ai\_platform, bot\_identifier, visitor\_type, last\_crawl\_timestamp, crawl\_count within window, and crawler\_type distribution. The read API should respond within 5 seconds for queries of up to 1,000 URLs.

## 9.3 API Key Management

API keys are provisioned per client through the Deep Presence platform admin interface. Each key is a 64-character random string prefixed with dp\_live\_ (production) or dp\_test\_ (staging). Keys can be rotated without downtime — the system supports two active keys per client during rotation windows. Revoked keys are rejected with 401 immediately.

# 10\. Visitor Classification Specification

## 10.1 Classification Taxonomy

Every request shall be classified into exactly one of the following visitor types:

| Visitor Type | Description | Example Identifiers |
| :---- | :---- | :---- |
| ai\_crawler\_training | AI crawlers that collect content for model training and index building. Background crawling, typically respecting robots.txt. | GPTBot, ClaudeBot, Google-Extended, CCBot |
| ai\_crawler\_rag | AI crawlers performing real-time retrieval for answering user queries. Crawl in response to user prompts, feed content directly into AI responses. | ChatGPT-User, OAI-SearchBot, PerplexityBot, Gemini-Deep-Research |
| ai\_crawler\_agentic | Full-browser AI agents that render JavaScript, interact with pages, browse autonomously. Often indistinguishable from Chrome via User-Agent. | ChatGPT Atlas, Perplexity Comet |
| search\_engine\_crawler | Traditional search engine crawlers indexing for organic search results. | Googlebot, Bingbot, YandexBot, Baiduspider |
| social\_crawler | Social platform crawlers fetching link previews and metadata. | facebookexternalhit, Twitterbot, LinkedInBot |
| seo\_tool\_crawler | SEO and competitive intelligence tools crawling for analysis. | AhrefsBot, SemrushBot, DotBot, MJ12bot |
| monitoring\_bot | Uptime monitors, synthetic checks, health probes. | UptimeRobot, Pingdom, Site24x7 |
| human\_user | Real human visitor using a standard browser. | Chrome, Firefox, Safari, Edge UAs |
| unknown\_bot | Automated traffic that does not match any known signature. | No match in signature registry |

## 10.2 Classification Logic (Cascade)

The classifier evaluates each request through a cascade of checks. First match wins:

* **Step 1 — Known Bot UA Match:** Match the user\_agent against the bot signature registry (Section 11). If a match is found, assign the corresponding visitor\_type, ai\_platform, and bot\_identifier. Proceed to Step 5 for verification if the type is an AI crawler.

* **Step 2 — Header Heuristics for Agentic Bots:** If the UA looks like a standard browser but the request lacks typical browser signals (no Sec-Fetch-\* headers, no Accept-Language, unusual Accept header, single-resource access with no CSS/JS/image follow-up), flag as suspected agentic bot. Correlate with ASN: if the source IP belongs to a known AI provider ASN, classify as ai\_crawler\_agentic.

* **Step 3 — CDN Bot Score (if available):** If a CDN-provided bot score is present (from Cloudflare integrations), use it as a supplementary signal. Scores below 30 (on Cloudflare’s 1–99 scale where lower \= more bot-like) combined with a known AI provider ASN strongly indicate an agentic crawler.

* **Step 4 — Human Classification:** If no bot signature matched, header heuristics passed normal browser checks, and the ASN is not a known AI provider, classify as human\_user.

* **Step 5 — Identity Verification (AI crawlers only):** For records classified as any ai\_crawler\_\* type, perform forward-confirmed reverse DNS and IP range verification. Set ip\_verified accordingly. Records that fail verification retain their classification but are flagged as unverified — likely spoofed.

# 11\. Bot Signature Registry

The bot signature registry is a versioned, hot-reloadable configuration file that maps User-Agent patterns, known IP ranges, and expected DNS hostnames to visitor classifications. The registry shall be updateable without service redeployment — changes take effect within 60 seconds of the update being committed.

## 11.1 Registry Structure

Each entry defines a single bot identity with: a unique bot identifier string (e.g., gptbot), one or more User-Agent substring patterns, the visitor\_type classification, the ai\_platform name (for AI crawlers), expected reverse DNS hostname suffixes for verification, and known IP CIDR ranges. The registry is stored as versioned YAML or JSON files, loaded into memory at service startup and refreshed on a 60-second polling interval from the configuration store.

## 11.2 Update Process

Adding a new bot signature is a configuration-only operation. The engineering team updates the registry file, commits it to the configuration store (database row, S3 object, or Git repository with webhook), and the classifier picks up the new version within 60 seconds. No code change, no redeployment, no downtime. The registry version is included in every classified record’s metadata for audit trail purposes.

# 12\. Data Retention & Storage Strategy

## 12.1 Retention Philosophy

Raw log records older than a few weeks have near-zero individual query value — nobody looks up a single GPTBot request from 3 months ago. However, the aggregated insights derived from those records (crawl frequency trends, recrawl intervals, cache HIT ratios, bot distribution per URL) are invaluable indefinitely. The retention strategy reflects this: aggregate aggressively, archive cheaply, and delete raw records on a schedule.

## 12.2 Storage Tiers

| Tier | Retention | Query Capability | Contents |
| :---- | :---- | :---- | :---- |
| Hot Storage | 30 days | Full SQL queries, sub-3s response | Complete enriched records (all 37 fields). Powers the dashboard, real-time queries, and the correlation job’s 7-day lookback window. |
| Rollup Tables | Indefinite | Full SQL queries, sub-1s response | Pre-computed daily aggregations per URL per bot. Tiny compared to raw data (\~600x compression). Powers all historical trend analysis, CPS model features, and dashboard historical charts. Never deleted. |
| Cold Archive | 90 days | Batch restore only (hours) | Compressed raw records moved from hot storage after 30 days. Stored in object storage (S3 Glacier / GCS Coldline). IPs pseudonymised at archive time. Used for CPS model backtesting and forensic investigation. Permanently deleted after 90 days in cold (120 days total). |
| Dead Letter Queue | 30 days | Internal monitoring queries | Failed validation records with error messages. For debugging CDN integration issues. |

## 12.3 Nightly Rollup Aggregation

A nightly aggregation job runs at the end of each UTC day and computes pre-aggregated metrics from that day’s raw records. Each rollup row represents one unique combination of URL \+ AI platform \+ bot identifier \+ visitor type \+ date. The rollup table contains the following fields per row:

* client\_id, date, host, path, ai\_platform, bot\_identifier, visitor\_type

* crawl\_count (total requests), cache\_hit\_count, cache\_miss\_count

* unique\_session\_count, avg\_response\_time\_ms, error\_count (4xx \+ 5xx responses)

* first\_seen\_timestamp, last\_seen\_timestamp

The compression ratio is dramatic. A client with 1M records/day produces 30M raw records/month. The rollup table for the same period is approximately 50,000 rows (1,000 unique URL \+ bot combinations × 30 days per month \+ human traffic aggregates). This is a \~600x compression ratio. Rollup tables can be stored indefinitely with negligible storage cost.

The rollup job is idempotent — re-running it for the same date replaces the existing rollup rows (UPSERT). This handles late-arriving records and allows recomputation if the rollup logic is updated.

## 12.4 Retention Lifecycle

Day 0: Record ingested, enriched, written to hot storage. Immediately queryable by the dashboard and correlation job.

Day 1: Nightly rollup aggregation computes daily metrics from the previous day’s raw records and writes to the rollup table.

Day 30: Raw record is compressed, IP addresses are pseudonymised (hashed with rotating salt), and the record is moved to cold archive (object storage). The record is dropped from hot storage. The rollup row remains.

Day 120 (90 days in cold): Raw record is permanently deleted from cold archive. The rollup row remains indefinitely.

## 12.5 Per-Client Data Isolation

All storage tiers shall enforce per-client data isolation using row-level security (RLS) policies in PostgreSQL with client\_id as the partition key. Every query against the storage layer must include a client\_id filter, enforced at the database level such that no application-layer bug can result in cross-client data leakage. This applies to hot storage, rollup tables, and the DLQ.

## 12.6 Partitioning Strategy

The hot storage table shall be partitioned by timestamp (daily partitions) and sub-partitioned by client\_id. This enables efficient time-range queries (the primary dashboard access pattern), efficient per-client queries, and efficient partition-level drops for retention management — dropping a 31-day-old partition is an O(1) metadata operation, not a row-by-row DELETE. The rollup table is partitioned by date (monthly partitions) for efficient historical range queries.

# 13\. Non-Functional Requirements

## 13.1 Performance

| Requirement | Target | Measurement |
| :---- | :---- | :---- |
| CDN Worker latency impact | 0ms added | ctx.waitUntil() ensures all log-forwarding happens after response. Fail-open: if the Worker errors, the original request is still served. |
| End-to-end ingestion latency (log event to queryable record) | ≤ 5 minutes | P99 measured from record timestamp to availability in hot storage. |
| Ingestion endpoint response time | ≤ 200ms P99 | Time to return 202 Accepted. Excludes async enrichment. |
| Throughput per client | ≥ 10M records/day | Sustained over 24 hours without backpressure or data loss. |
| Total platform throughput | ≥ 1B records/day | 100+ clients at 10M records/day each. |
| Dashboard query response | ≤ 3 seconds | For 30-day date ranges on hot storage. Historical queries against rollup tables for longer ranges. |

## 13.2 Reliability

* **At-least-once delivery:** CDN-native delivery mechanisms (Logpush, Log Drains, Firehose) have built-in retry. Server-side idempotency deduplication handles any resulting duplicates.

* **Enrichment resilience:** If GeoIP, ASN, or DNS resolution is temporarily unavailable, records are written with null values for affected fields and flagged for re-enrichment. Records are never blocked or dropped due to enrichment failures.

* **Correlation resilience:** The ingestion pipeline operates independently of the Daily Tracker. If the Daily Tracker is down, crawl logs continue to ingest and will be correlated retroactively when citation data becomes available.

* **Worker fail-open:** If the Cloudflare Worker’s log-forwarding logic throws an error, the original request must still be served to the client’s visitor normally. The Worker must never degrade the client’s site.

## 13.3 Scalability

* **Horizontal scaling:** The ingestion endpoint, enrichment workers, and classification engine shall each be independently horizontally scalable.

* **Design target:** 100+ concurrent clients, each with up to 100M monthly pageviews, without architectural redesign.

# 14\. Observability & Monitoring

## 14.1 CDN-Edge Integration Health

The Deep Presence dashboard shall surface per-client integration health, showing: last log received timestamp, records received in the last hour/day, error rate, and which CDN integration the client is using. If a client’s log flow stops (no data for \> 1 hour from a previously active client), an alert shall fire.

## 14.2 Server-Side Metrics

The ingestion service shall expose the following metrics for internal monitoring and alerting: records ingested per second (total and per client), validation failure rate, enrichment pipeline queue depth, enrichment latency (P50, P95, P99), DLQ write rate, deduplication hit rate, GeoIP/ASN resolution failure rate, and storage write latency.

## 14.3 Alerting Thresholds

* Ingestion endpoint error rate \> 1% sustained for 5 minutes

* Enrichment queue depth \> 100,000 records for more than 10 minutes

* DLQ write rate \> 50 records/minute (indicates systematic integration issue)

* No data received from a previously active client for \> 1 hour

* GeoIP database older than 14 days

# 15\. Security Considerations

## 15.1 Data in Transit

All communication between CDN edge integrations and the ingestion endpoint shall use TLS 1.2 or higher. Plaintext HTTP connections shall be rejected.

## 15.2 Data at Rest

All stored log data shall be encrypted at rest using AES-256. This applies to hot storage, cold storage, aggregated metrics, and the dead letter queue.

## 15.3 IP Address Handling

Raw IP addresses are required during the active processing window for GeoIP resolution, ASN resolution, bot verification (rDNS), and identity resolution (Phase 4). After processing, IP addresses shall be pseudonymised (hashed with a rotating salt) within 30 days of ingestion.

## 15.4 CDN Integration API Key Security

For the Cloudflare Worker integration, the Deep Presence API key must be stored as a Cloudflare Secret (wrangler secret put), never as a plain-text environment variable. For Cloudflare Logpush, the API key is included in the destination URL query string, which is stored encrypted in Cloudflare’s configuration. For Vercel, the integration uses Vercel’s OAuth-based connectable account flow, and Deep Presence never sees the client’s Vercel credentials. For AWS CloudFront \+ Firehose, the API key is configured in the Firehose HTTP endpoint headers.

## 15.5 GDPR & CCPA Compliance

The system shall be designed to support GDPR and CCPA compliance. A Data Processing Agreement (DPA) template shall be available for client onboarding. The IP pseudonymisation schedule (30 days) and data retention limits (90 days hot, 12 months cold) align with data minimisation principles. Clients shall have the ability to request deletion of their data via a self-service API or support request.

# 16\. Future Phases — Origin-Side Middleware & JS Tag

The following capabilities are explicitly out of scope for Phase 1 but are planned for future phases:

* **Origin-side middleware (Express, FastAPI, Django, Next.js):** A fallback ingestion path for clients who do not use a supported CDN. These are server-side code snippets installed into the client’s application codebase as middleware. They capture cache MISSes only (requests that reach the origin server). They feed into the same adapter/enrichment/storage pipeline, tagged with source=code\_snippet. Useful for clients on shared hosting, proprietary CDNs, or platforms without log forwarding capabilities.

* **Client-side JavaScript tag (Phase 3):** A lightweight JS tag for capturing human engagement data (scroll depth, dwell time, CTA clicks) and AI referral detection via document.referrer. This is GTM-compatible and targets marketing teams. It feeds into the same storage layer but captures fundamentally different signals (human behaviour, not crawler activity).

* **WordPress plugin:** An origin-side PHP plugin for WordPress sites, following the Profound Agent Analytics pattern. Only needed for WordPress sites not behind a supported CDN (rare but possible with some managed WordPress hosts using proprietary CDN layers like Sucuri).

* **Additional CDN adapters:** Fastly HTTPS endpoint, Netlify Log Drains, Akamai Datastream2, GCP Cloud CDN. Each follows the adapter pattern defined in Section 8 and requires no changes to the core pipeline.

# 17\. Acceptance Criteria

## 17.1 Phase 1A — CDN Edge Integrations

* **AC-1A-01:** The Cloudflare Worker, when deployed on a test Cloudflare zone, captures both cache HIT and cache MISS requests and forwards them to the ingestion endpoint.

* **AC-1A-02:** The Cloudflare Worker adds 0ms measurable latency to the client’s request-response cycle (verified by comparing TTFB with and without the Worker).

* **AC-1A-03:** If the Deep Presence ingestion endpoint is unreachable, the Cloudflare Worker serves the original response normally (fail-open). The Worker’s error does not cascade to the client’s site.

* **AC-1A-04:** The Cloudflare Logpush integration correctly delivers NDJSON payloads to the ingestion endpoint with all required fields.

* **AC-1A-05:** The Vercel Log Drain integration correctly receives and parses Vercel’s log drain webhook payloads.

* **AC-1A-06:** The CloudFront \+ Firehose integration correctly receives and parses Firehose delivery payloads.

* **AC-1A-07:** Each integration’s captured fields include cache status, confirming edge-level capture (not origin-only).

## 17.2 Phase 1B — Ingestion Service

* **AC-1B-01:** Each CDN adapter correctly normalises its native format into the unified 37-field schema, verified by unit tests with sample payloads from each CDN.

* **AC-1B-02:** The ingestion endpoint returns 202 Accepted within 200ms P99.

* **AC-1B-03:** Records failing schema validation are written to the dead letter queue, not silently dropped.

* **AC-1B-04:** Enrichment correctly skips stages when the CDN already provides the data (e.g., GeoIP skipped when Cloudflare provides cf-ipcountry).

* **AC-1B-05:** Visitor classification correctly categorises GPTBot as ai\_crawler\_training, ChatGPT-User as ai\_crawler\_rag, and a standard Chrome UA as human\_user.

* **AC-1B-06:** Forward-confirmed rDNS verification correctly validates known OpenAI and Anthropic IP addresses.

* **AC-1B-07:** Duplicate records (same idempotency key) are silently deduplicated.

* **AC-1B-08:** Bot signature registry can be updated and the classifier picks up new signatures within 60 seconds.

* **AC-1B-09:** Per-client data isolation enforced at the database level.

* **AC-1B-10:** Adding a new CDN adapter requires only: a new router endpoint, a new adapter module, and an integration doc. Zero changes to enrichment, classification, or storage.

# 18\. Open Questions & Decisions Required

| \# | Question | Impact | Status |
| :---- | :---- | :---- | :---- |
| OQ-1 | Should the Cloudflare Worker batch records (accumulate in a global array, flush every N records or M seconds) or send one record per request? Batching reduces subrequest volume but adds complexity to the Worker and a small data delay. Profound sends one record per request in their Worker. | Phase 1A Worker design | Decision needed |
| OQ-2 | What is the internal message queue technology for the enrichment pipeline? Options: Redis Streams (lightweight, already in stack), Kafka (higher throughput), SQS (managed, AWS-native). | Phase 1B architecture | Decision needed |
| OQ-3 | Should the hot storage layer be PostgreSQL with TimescaleDB extension or ClickHouse? | Phase 1B storage | Decision needed |
| OQ-4 | Should Deep Presence publish to the Vercel Marketplace immediately, or start with a manual Log Drain configuration (provide the webhook URL in docs) and pursue Marketplace listing as a follow-up? | Phase 1A Vercel integration | Decision needed |
| OQ-5 | What is the pricing model for log ingestion? Flat fee, per-record, or tiered by monthly volume? This affects rate limit configuration. | Product / Business | Decision needed |
| OQ-6 | GeoIP provider selection: MaxMind GeoLite2 (free, weekly updates) vs. MaxMind GeoIP2 (paid, daily updates, higher accuracy) vs. IP2Location? Note: for Cloudflare integrations, CDN provides country code natively, so GeoIP is only needed for non-Cloudflare sources. | Phase 1B enrichment | Decision needed |
| OQ-7 | Should the Cloudflare Worker script be published as an open-source template repo on GitHub (for client trust and transparency) or kept as a private copy-paste snippet in docs? | Phase 1A distribution | Decision needed |

