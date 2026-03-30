# Phase 1A — Spec vs Implementation Deviations

> **Reference spec:** `.claude/sprints/phase1_log_ingestion_spec_v2.md` (v2, March 2026)
>
> **Scope:** All four CDN edge integrations delivered in Phase 1A.
>
> **Purpose:** This document records every place where the Phase 1A implementations
> deviate from the spec document — whether the deviation is an improvement,
> a spec bug surfaced by implementation, or a genuine mismatch that needs resolution
> before the Phase 1B server-side adapters are built.
>
> Each deviation is tagged with a verdict:
> - **IMPROVEMENT** — implementation is better than what the spec prescribed; update the spec to match.
> - **SPEC BUG** — the spec is factually wrong; the implementation is correct.
> - **MISMATCH** — implementation differs from spec in a way that needs a decision before Phase 1B.
> - **COSMETIC** — inconsistency in naming, numbering, or domain that should be cleaned up.

---

## Table of Contents

1. [Cloudflare Worker](#1-cloudflare-worker)
   - [1.1 Worker captures 7 extra fields beyond the spec's 17](#11-worker-captures-7-extra-fields-beyond-the-specs-17)
   - [1.2 query_params sent as raw string, spec says send an object](#12-query_params-sent-as-raw-string-spec-says-send-an-object)
   - [1.3 Field named query_params, unified schema says query_string](#13-field-named-query_params-unified-schema-says-query_string)
   - [1.4 cf_ray read from response header, spec says request header](#14-cf_ray-read-from-response-header-spec-says-request-header)
   - [1.5 response_bytes uses Content-Length only, spec says include body blob size](#15-response_bytes-uses-content-length-only-spec-says-include-body-blob-size)
   - [1.6 cf_country primary source is request.cf object, spec says cf-ipcountry header](#16-cf_country-primary-source-is-requestcf-object-spec-says-cf-ipcountry-header)
   - [1.7 Worker is 347 lines, spec says ~40 lines](#17-worker-is-347-lines-spec-says-40-lines)
   - [1.8 MAX_BATCH_SIZE safety cap not in spec](#18-max_batch_size-safety-cap-not-in-spec)
   - [1.9 Recursion prevention (EXCLUDED_PATH_PREFIXES) not in spec](#19-recursion-prevention-excluded_path_prefixes-not-in-spec)
   - [1.10 Flush concurrency guard not in spec](#110-flush-concurrency-guard-not-in-spec)
2. [Cloudflare Logpush Guide](#2-cloudflare-logpush-guide)
   - [2.1 Six additional fields beyond what the spec listed](#21-six-additional-fields-beyond-what-the-spec-listed)
   - [2.2 Endpoint domain differs from spec](#22-endpoint-domain-differs-from-spec)
3. [Vercel Log Drain Guide](#3-vercel-log-drain-guide)
   - [3.1 Guide says 37-field schema, spec says 36](#31-guide-says-37-field-schema-spec-says-36)
   - [3.2 Manual Log Drain setup instead of Vercel Marketplace listing](#32-manual-log-drain-setup-instead-of-vercel-marketplace-listing)
   - [3.3 statusCode -1 mapped to 502 not documented in spec](#33-statuscode--1-mapped-to-502-not-documented-in-spec)
   - [3.4 Detailed field mapping goes well beyond spec's prose description](#34-detailed-field-mapping-goes-well-beyond-specs-prose-description)
4. [CloudFront + Firehose Guide](#4-cloudfront--firehose-guide)
   - [4.1 17 positional fields defined, spec described ~12 in prose](#41-17-positional-fields-defined-spec-described-12-in-prose)
   - [4.2 User-Agent URL-encoding handling not mentioned in spec](#42-user-agent-url-encoding-handling-not-mentioned-in-spec)
   - [4.3 Header row detection and dynamic remapping not in spec](#43-header-row-detection-and-dynamic-remapping-not-in-spec)
5. [Cross-Cutting Deviations](#5-cross-cutting-deviations)
   - [5.1 Endpoint domain inconsistency across all docs](#51-endpoint-domain-inconsistency-across-all-docs)
   - [5.2 query_params vs query_string naming split](#52-query_params-vs-query_string-naming-split)
   - [5.3 Unified schema field count inconsistency (36 vs 37)](#53-unified-schema-field-count-inconsistency-36-vs-37)

---

## 1. Cloudflare Worker

**Implementation file:** `edge_integrations/cloudflare_worker/src/index.ts`

**Spec reference:** Sections 5.2.1 through 5.2.5

---

### 1.1 Worker captures 7 extra fields beyond the spec's 17

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.2.2 — Fields Captured |
| **Implementation location** | `src/index.ts` lines 38-63 (LogRecord interface) |

**What the spec says:**

The spec defines exactly 17 fields the Worker should extract: `timestamp`, `host`,
`method`, `path`, `query_params`, `client_ip`, `user_agent`, `referer`, `status_code`,
`response_bytes`, `cf_ray`, `cf_country`, `cache_status`, `sec_fetch_site`,
`sec_fetch_dest`, `sec_fetch_mode`, `accept_language`.

The spec's design intent was that the Worker captures the basics from request/response
headers, and the server-side enrichment pipeline fills in everything else (ASN from
MaxMind, TLS version, bot score, etc.).

**What the implementation does:**

The Worker captures 24 fields — the 17 from the spec plus 7 additional:

| Extra field | Source in Worker | Spec expected this from |
|-------------|-----------------|------------------------|
| `response_time_ms` | `performance.now()` delta around `fetch()` | Not specified for Worker; only Logpush had `EdgeEndTimestamp` |
| `content_type` | `response.headers.get("content-type")` | Not specified for Worker; only Logpush had `EdgeResponseContentType` |
| `tls_version` | `request.cf.tlsVersion` | Server-side enrichment or Logpush only |
| `http_version` | `request.cf.httpProtocol` | Server-side enrichment or Logpush only |
| `cdn_bot_score` | `request.cf.botManagement.score` | Spec section 8.2 lists this as `cf.botManagement*` for CF Worker, but section 5.2.2 omits it |
| `colo` | `request.cf.colo` | Not specified for Worker; only Logpush had `EdgeColoCode` |
| `asn` | `request.cf.asn` | Spec section 8.2 says "null (enrich)" for CF Worker ASN — expected server-side MaxMind lookup |

**Why the implementation is better:**

Getting these fields directly from Cloudflare's edge is strictly better than computing
them server-side. The `request.cf` object is free — it adds zero latency and zero CPU
in the Worker. The server-side enrichment pipeline can then skip GeoIP/ASN lookups for
Cloudflare Worker records, just like it already skips them for Logpush records. This is
the same optimisation the spec applies to Logpush (section 6.4.1: "Skipped if the CDN
already provides ASN") — the implementation just extends it to Workers too.

`response_time_ms` measured at the edge is also more accurate than anything the server
could compute after the fact.

**Action needed:**

Update spec section 5.2.2 to list all 24 fields. Update section 8.2 adapter mapping
table to show that CF Worker now provides `asn_number`, `tls_version`, `http_version`,
`cdn_bot_score`, `colo`, `content_type`, and `response_time_ms` natively (not "null
(enrich)"). Update section 6.4.1 GeoIP/ASN conditional skip logic to include CF Worker
as a source that provides ASN natively.

---

### 1.2 query_params sent as raw string, spec says send an object

| | |
|---|---|
| **Verdict** | MISMATCH |
| **Spec location** | Section 5.2.2 — `query_params` row |
| **Implementation location** | `src/index.ts` lines 134-135 |

**What the spec says:**

```
query_params | Request URL | Object.fromEntries(url.searchParams)
```

This produces a JSON object: `{"page": "2", "sort": "date"}`.

**What the implementation does:**

```typescript
const queryRaw = url.search;
const queryString = queryRaw.length > 1 ? queryRaw.slice(1) : "";
```

This produces a raw query string: `"page=2&sort=date"`.

**Why this matters:**

The Phase 1B server-side Cloudflare Worker adapter needs to know which format it will
receive. If the adapter is built against the spec, it will try to parse a JSON object.
If it receives a raw string, it will either error or silently put the whole string into
a single key.

There is also a subtle data difference: `Object.fromEntries(url.searchParams)`
deduplicates repeated query keys (`?tag=a&tag=b` becomes `{"tag": "b"}`). The raw
string preserves them (`"tag=a&tag=b"`). The unified schema (section 7) defines
`query_string` as type `string`, which aligns with the implementation's raw-string
approach rather than the spec's object approach.

**Action needed:**

Decide which format is correct. The unified schema says `query_string: string`, which
strongly suggests the raw string is the intended final form. If so, the implementation
is correct and the spec's section 5.2.2 extraction method should be updated from
`Object.fromEntries(url.searchParams)` to `url.search.slice(1)` (or equivalent).

---

### 1.3 Field named query_params, unified schema says query_string

| | |
|---|---|
| **Verdict** | COSMETIC |
| **Spec location** | Section 5.2.2 uses `query_params`; Section 7 unified schema uses `query_string` |
| **Implementation location** | `src/index.ts` line 43 (`query_params` in LogRecord) |

**What the spec says:**

Section 5.2.2 (Worker fields table) calls the field `query_params`.
Section 7 (unified schema) calls the same conceptual field `query_string`.

**What the implementation does:**

The Worker sends the field as `query_params`, matching section 5.2.2.

**Why this matters:**

The Vercel guide and CloudFront guide both map to `query_string` (matching section 7).
The CF Worker is the only integration using `query_params`. When the Phase 1B CF Worker
adapter receives a payload, it must know to map `query_params` in the incoming JSON to
`query_string` in the unified record. If the adapter author looks at the other adapters
(which all receive `query_string`) and assumes the same incoming field name, every CF
Worker record will have a null query string.

**Action needed:**

Either rename the field in the Worker's `LogRecord` interface from `query_params` to
`query_string` (to match the unified schema and the other integrations), or explicitly
document the rename in the CF Worker adapter spec. Renaming in the Worker is simpler and
eliminates a class of mapping bugs.

---

### 1.4 cf_ray read from response header, spec says request header

| | |
|---|---|
| **Verdict** | SPEC BUG |
| **Spec location** | Section 5.2.2 — `cf_ray` row |
| **Implementation location** | `src/index.ts` line 150 |

**What the spec says:**

```
cf_ray | CF header | request.headers.get('cf-ray') — unique request ID from Cloudflare
```

**What the implementation does:**

```typescript
cf_ray: response.headers.get("cf-ray") ?? "",
```

**Why the spec is wrong:**

`CF-Ray` is a **response header** that Cloudflare adds to the HTTP response. It is
never present on the inbound request. `request.headers.get('cf-ray')` would always
return `null`. The implementation correctly reads it from the response.

Anyone implementing the Worker strictly from the spec would get empty `cf_ray` values
for every record.

**Action needed:**

Fix spec section 5.2.2: change the extraction for `cf_ray` from
`request.headers.get('cf-ray')` to `response.headers.get('cf-ray')`.

---

### 1.5 response_bytes uses Content-Length only, spec says include body blob size

| | |
|---|---|
| **Verdict** | MISMATCH |
| **Spec location** | Section 5.2.2 — `response_bytes` row |
| **Implementation location** | `src/index.ts` lines 114-119 |

**What the spec says:**

```
response_bytes | Response | Computed from response headers + body blob size
```

The "body blob size" phrasing implies consuming the response body (e.g.,
`response.clone().arrayBuffer().byteLength`) to measure actual transfer size.

**What the implementation does:**

```typescript
function parseResponseBytes(response: Response): number | null {
  const cl = response.headers.get("content-length");
  if (cl === null) return null;
  const parsed = parseInt(cl, 10);
  return Number.isNaN(parsed) ? null : parsed;
}
```

Only reads the `Content-Length` header. Returns `null` when the header is absent.

**Why this matters:**

`Content-Length` is not always present. Chunked transfer encoding, streaming responses,
and HTTP/2 server push do not include it. For those responses, `response_bytes` will be
`null` even though the response had a measurable body. On a typical site, this could
affect 5-15% of responses (primarily dynamic/streaming endpoints).

However, the implementation's approach is a pragmatic trade-off: consuming the response
body in a Worker has memory implications (the entire body must be buffered) and could
affect the client's response delivery if the Worker holds onto the body stream. For
large responses (images, downloads), this could be significant.

**Action needed:**

Decide whether the null gap is acceptable. If it is, update the spec to say
"Content-Length header (null when absent)" instead of "response headers + body blob
size". If accurate byte counts are needed, the implementation would need to clone the
response and read the body — but this has performance implications that should be
evaluated.

---

### 1.6 cf_country primary source is request.cf object, spec says cf-ipcountry header

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.2.2 — `cf_country` row |
| **Implementation location** | `src/index.ts` line 151 |

**What the spec says:**

```
cf_country | CF header | request.headers.get('cf-ipcountry') — ISO country code resolved at edge
```

**What the implementation does:**

```typescript
cf_country: cf?.country ?? request.headers.get("cf-ipcountry") ?? "",
```

Uses `request.cf.country` as the primary source, with `cf-ipcountry` header as fallback.

**Why the implementation is better:**

`request.cf.country` is the structured, typed Cloudflare properties object — the
official Cloudflare-recommended access path. The `cf-ipcountry` header is the same
data exposed as a string header. Both return the same ISO country code today, but
`request.cf` is the more stable API surface. The fallback chain means if one path is
ever deprecated, the other still works.

**Action needed:**

Update spec section 5.2.2 to reflect the implementation's source:
`request.cf.country (fallback: cf-ipcountry header)`.

---

### 1.7 Worker is 347 lines, spec says ~40 lines

| | |
|---|---|
| **Verdict** | COSMETIC |
| **Spec location** | Section 1.2 — Design Philosophy |
| **Implementation location** | `src/index.ts` (347 lines) |

**What the spec says:**

> "The Cloudflare Worker is ~40 lines of TypeScript deployed to the client's
> Cloudflare zone."

**What the implementation delivers:**

347 lines including: TypeScript interfaces, batching logic with safety caps, retry
with backoff, recursion prevention, concurrency guards, helper functions, and
test exports.

**Context:**

The "~40 lines" figure was an aspirational estimate in the design philosophy section,
written before implementation. A production-quality Worker with batching (which the
spec itself mandates in section 5.2.3), retry, fail-open error handling, and type
safety cannot be 40 lines. The 347-line count is reasonable for what it does.

**Action needed:**

Update the spec's section 1.2 reference to something like "a compact TypeScript Worker
(~350 lines)" or remove the line count entirely since it adds no value to the design
philosophy.

---

### 1.8 MAX_BATCH_SIZE safety cap not in spec

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.2.3 — Delivery Mechanism & Batching |
| **Implementation location** | `src/index.ts` lines 70, 241-244 |

**What the spec says:**

The spec describes batching at 100 records or 10 seconds, and a single retry on
failure. It does not mention what happens if the batch grows unboundedly (e.g., if
flush is stuck or the ingestion endpoint is down for an extended period).

**What the implementation does:**

```typescript
const MAX_BATCH_SIZE = 500;

// In enqueueRecord:
if (recordBatch.length > MAX_BATCH_SIZE) {
  const dropped = recordBatch.length - MAX_BATCH_SIZE;
  recordBatch = recordBatch.slice(dropped);
}
```

If the batch exceeds 500 records (e.g., because flush is blocked), the oldest records
are dropped to prevent unbounded memory growth in the Worker isolate.

**Why this is an improvement:**

Workers have memory limits (128 MB on the free/paid plan). Without a cap, a stuck flush
combined with sustained traffic could cause the Worker to OOM and crash — violating the
fail-open guarantee. The safety cap prevents this. Dropping the oldest records (rather
than newest) is the right choice because the newest records are more likely to be
delivered on the next successful flush.

**Action needed:**

Add to spec section 5.2.3: "The Worker shall enforce a maximum batch size of 500
records. If the batch exceeds this limit (e.g., due to sustained flush failures), the
oldest records are dropped to prevent memory exhaustion in the Worker isolate."

---

### 1.9 Recursion prevention (EXCLUDED_PATH_PREFIXES) not in spec

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Not mentioned anywhere in the spec |
| **Implementation location** | `src/index.ts` lines 74-75, 266-273, 310-312 |

**What the spec says:**

Nothing. The spec does not consider the case where `DP_INGEST_URL` shares the same
domain as the Worker's route pattern.

**What the implementation does:**

```typescript
const EXCLUDED_PATH_PREFIXES = ["/v1/logs/"];

function isExcludedPath(pathname: string): boolean {
  for (const prefix of EXCLUDED_PATH_PREFIXES) {
    if (pathname.startsWith(prefix)) return true;
  }
  return false;
}
```

Requests to `/v1/logs/*` paths are excluded from capture.

**Why this is an improvement:**

If a client's Worker route is `example.com/*` and their `DP_INGEST_URL` is
`https://example.com/v1/logs/cloudflare_worker` (proxied through the same Cloudflare
zone), every flush POST would itself be captured by the Worker, generating a log
record that triggers another flush, creating an infinite recursion loop. This would
exhaust the Worker's subrequest limit within seconds and potentially generate runaway
costs.

The exclusion list prevents this. It is a necessary safety mechanism that the spec
should have specified.

**Action needed:**

Add to spec section 5.2.3: "The Worker shall exclude requests to the ingestion
endpoint's path prefix (`/v1/logs/`) from capture, to prevent recursion when the
ingestion URL shares the Worker's Cloudflare zone."

---

### 1.10 Flush concurrency guard not in spec

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.2.3 — no mention of concurrent flush handling |
| **Implementation location** | `src/index.ts` lines 83, 196, 200, 229 |

**What the spec says:**

The spec describes flush triggered by count or timer but does not address what happens
if a timer-triggered flush fires while a count-triggered flush is already in progress.

**What the implementation does:**

```typescript
let flushInProgress = false;

async function flushBatch(env: Env): Promise<void> {
  if (recordBatch.length === 0 || flushInProgress) return;
  flushInProgress = true;
  // ... flush logic ...
  flushInProgress = false;
}
```

A boolean guard prevents overlapping flushes. If a flush is already in progress (e.g.,
waiting for the retry delay), a second flush triggered by the timer or batch count is
skipped. Records continue accumulating in the module-level array and will be picked up
by the next flush.

**Why this is an improvement:**

Without this guard, two concurrent flushes could both snapshot the same batch (since
the array swap and the async POST are not atomic), resulting in duplicate deliveries.
Alternatively, a second flush could snapshot an empty array (if the first flush already
swapped it), wasting a POST request. The guard eliminates both scenarios.

Workers are single-threaded per isolate, so this is technically safe without a mutex,
but the guard makes the intent explicit and prevents bugs if the flush logic is
refactored later.

**Action needed:**

Add to spec section 5.2.3: "The Worker shall prevent concurrent flushes. If a flush
is in progress (including retry delay), additional flush triggers are deferred until
the current flush completes."

---

## 2. Cloudflare Logpush Guide

**Implementation file:** `edge_integrations/docs/cloudflare_logpush_guide.md`

**Spec reference:** Section 5.3

---

### 2.1 Six additional fields beyond what the spec listed

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.3.2 — Fields Captured |
| **Implementation location** | `cloudflare_logpush_guide.md` lines 32-57 (field table) |

**What the spec says:**

Section 5.3.2 lists core fields and then says: "Optional enrichment fields available
on Enterprise: BotScore, BotScoreSrc, ClientASN, ClientCountry, CacheCacheStatus,
EdgeColoCode, WAFAction."

The total spec-listed fields: `ClientIP`, `ClientRequestHost`, `ClientRequestMethod`,
`ClientRequestReferer`, `ClientRequestURI`, `ClientRequestUserAgent`,
`EdgeStartTimestamp`, `EdgeEndTimestamp`, `EdgeResponseBytes`, `EdgeResponseStatus`,
plus the optional Enterprise set.

**What the implementation adds:**

| Extra field | Maps to | Why it's useful |
|-------------|---------|-----------------|
| `ClientSSLProtocol` | `tls_version` | TLS version for security analysis and bot fingerprinting |
| `ClientRequestProtocol` | `http_version` | HTTP/1.1 vs HTTP/2 vs HTTP/3 — bots often use different versions than browsers |
| `EdgeResponseContentType` | `content_type` | Distinguishes HTML pages from assets; critical for filtering crawler analysis to content pages |
| `ClientASNDescription` | `asn_name` | Human-readable ASN name (e.g., "MICROSOFT-CORP-MSN-AS-BLOCK") — avoids server-side ASN name lookup |
| `BotScoreSrc` | `cdn_headers.bot_score_src` | Whether the bot score came from ML, heuristics, or JS detection — useful for understanding score confidence |
| `WAFAction` | `cdn_headers.waf_action` | Whether the request was allowed, blocked, or challenged — important for understanding if crawlers are being blocked by client WAF rules |

**Why this is an improvement:**

All six fields exist in the unified schema (section 7) and are available from Logpush
at no extra cost. Capturing them at the edge means the server-side adapter can populate
more unified schema fields directly, skipping enrichment steps. `ClientASNDescription`
in particular saves a server-side MaxMind ASN lookup entirely.

**Action needed:**

Update spec section 5.3.2 to include these six fields in the recommended Logpush field
set. Update the adapter mapping table in section 8.2 accordingly.

---

### 2.2 Endpoint domain differs from spec

| | |
|---|---|
| **Verdict** | COSMETIC |
| **Spec location** | Section 5.3.3 |
| **Implementation location** | `cloudflare_logpush_guide.md` line 79 |

**What the spec says:**

```
https://ingest.deeppresence.ai/v1/logs/cloudflare_logpush?header_X-API-Key=dp_live_xxx
```

**What the guide says:**

```
https://logs.deeppresence.com/v1/logs/cloudflare_logpush?header_X-API-Key=dp_live_YOUR_API_KEY
```

**Why this matters:**

The domain changed from `ingest.deeppresence.ai` to `logs.deeppresence.com` at some
point after the spec was written. Any client or internal doc referencing the spec's
domain would point to the wrong place.

**Action needed:**

Settle on the canonical domain and update both the spec and all guides to use it
consistently. See also section 5.1 (cross-cutting) below.

---

## 3. Vercel Log Drain Guide

**Implementation file:** `edge_integrations/docs/vercel_guide.md`

**Spec reference:** Section 5.4

---

### 3.1 Guide says 37-field schema, spec says 36

| | |
|---|---|
| **Verdict** | RESOLVED |
| **Spec location** | Section 7 — Unified Log Schema |
| **Implementation location** | `vercel_guide.md` line 14 |

**Resolution:**

The unified schema has 37 fields. The 37th field is `content_type` (Response Content-Type header), which was present in the implementation (`unified_record.py`) from v1 foundation scaffolding and referenced in the Section 8.2 adapter field mapping table, but was omitted from the Section 7 numbered table. The spec has been updated: Section 7 now says "37 fields per record" and includes `content_type` in the table. All references across CLAUDE.md, SYSTEM_DOCUMENTATION.md, SCHEMA_REFERENCE.md, and integration guides have been updated to 37.

---

### 3.2 Manual Log Drain setup instead of Vercel Marketplace listing

| | |
|---|---|
| **Verdict** | RESOLVED |
| **Spec location** | Sections 5.4.1, 5.4.3, and 5.4.4 |
| **Implementation location** | `vercel_guide.md` lines 53-81 (Client Setup Flow) |

**Resolution:**

Spec updated. Section 5.4.1 now describes manual Log Drain setup as the Phase 1A approach, with Marketplace listing noted as a follow-up after production stress testing. Section 5.4.3 documents the HMAC-SHA1 authentication mechanism and secret exchange during onboarding. Section 5.4.4 provides the detailed 9-step manual client setup flow (matching the implementation), with the Marketplace listing noted as a future UX improvement. OQ-4 is effectively answered: manual-first for Phase 1A.

---

### 3.3 statusCode -1 mapped to 502 not documented in spec

| | |
|---|---|
| **Verdict** | RESOLVED |
| **Spec location** | Section 5.4.2 |
| **Implementation location** | `vercel_guide.md` line 41 |

**Resolution:**

Spec Section 5.4.2 now includes the `statusCode` field in its detailed mapping table with the note: "Vercel may send `-1` for failed requests (function timeout, connection reset). The adapter shall map `-1` to `502` (Bad Gateway), which matches the status Vercel returns to the client in these cases."

---

### 3.4 Detailed field mapping goes well beyond spec's prose description

| | |
|---|---|
| **Verdict** | RESOLVED |
| **Spec location** | Section 5.4.2 |
| **Implementation location** | `vercel_guide.md` lines 27-47 (detailed field table) |

**Resolution:**

Spec Section 5.4.2 has been rewritten from a single paragraph of prose to a comprehensive field mapping table with 17+ rows. The table documents every Vercel-to-unified-schema mapping including: `proxy.userAgent` array format (with explicit warning about bracket corruption if treated as string), `proxy.vercelCache` status values, `proxy.path` query splitting, `statusCode -1` mapping, `clientIp` hidden IP handling, build log filtering, NDJSON fallback, and idempotency key strategy.

---

## 4. CloudFront + Firehose Guide

**Implementation file:** `edge_integrations/docs/cloudfront_firehose_guide.md`

**Spec reference:** Section 5.5

---

### 4.1 17 positional fields defined, spec described ~12 in prose

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.5.2 — prose description |
| **Implementation location** | `cloudfront_firehose_guide.md` lines 29-49 (positional field table) |

**What the spec says:**

Section 5.5.2 describes fields in prose:
> "CloudFront Real-Time Logs provide: timestamp, client IP, request method, request
> URI (host + path + query), user agent, referer, response status code, response bytes,
> cache result type (Hit, Miss, RefreshHit, etc.), edge location, TLS version, and HTTP
> protocol version."

That is approximately 12 items, with no mention of field ordering or format.

**What the guide defines:**

17 fields in a positional tab-separated format, with exact position numbers (0-16).
Additional fields beyond the spec's prose:

| Extra field | Position | Maps to | Why it's useful |
|-------------|----------|---------|-----------------|
| `cs-uri-query` | 7 | `query_string` | Separate from URI stem; avoids adapter needing to split the URI |
| `cs(Accept-Language)` | 15 | `accept_language` | Browser locale detection; helps distinguish human vs bot traffic |
| `time-to-first-byte` | 16 | `response_time_ms` | Edge TTFB in seconds; the only way to get response timing from CloudFront |
| `x-edge-request-id` | 11 | `cdn_headers` | Unique CloudFront request ID; equivalent to CF-Ray for deduplication and debugging |
| `cs-protocol` | 13 | (not mapped) | `http` or `https`; no dedicated unified field but useful for security analysis |

The guide also specifies that clients must configure their CloudFront Real-Time Logs
to select these fields **in exactly this order**, because the tab-separated format is
positional.

**Why this is an improvement:**

The spec's prose is insufficient to build either the client-side configuration or the
server-side adapter. The positional format is critical — CloudFront Real-Time Logs are
tab-separated with no field names (unless a header row is present). Without the exact
field positions, the adapter would misparse every record.

**Action needed:**

Update spec section 5.5.2 to include the positional field table from the guide. Note
the tab-separated format and the requirement for exact field ordering in the client's
CloudFront configuration.

---

### 4.2 User-Agent URL-encoding handling not mentioned in spec

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Section 5.5.2 (not mentioned) |
| **Implementation location** | `cloudfront_firehose_guide.md` lines 53-54 |

**What the spec says:**

Nothing. The spec lists "user agent" as a captured field without mentioning encoding.

**What the guide documents:**

> "**User-Agent is URL-encoded**: CloudFront percent-encodes User-Agent strings (spaces
> as `%20`, parentheses as `%28`/`%29`, etc.). The adapter decodes them automatically
> using `urllib.parse.unquote`."

**Why this is critical:**

This is not a nice-to-have detail — it is essential for the entire classification
pipeline to work. Bot signature matching relies on substring patterns in User-Agent
strings. If the adapter stores the encoded UA, patterns like `GPTBot` would still
match, but patterns like `ChatGPT-User` with spaces or `Mozilla/5.0 (compatible;`
with parentheses would fail to match because the stored string would contain `%20`,
`%28`, `%29` instead of the actual characters.

Without this documented, a Phase 1B adapter implementer would have no reason to know
that CloudFront encodes UAs differently from every other CDN, and the classifier would
silently misclassify a significant portion of CloudFront-sourced traffic.

**Action needed:**

Add to spec section 5.5.2: "CloudFront percent-encodes the User-Agent field
(`%20` for spaces, `%28`/`%29` for parentheses, etc.). The CloudFront adapter must
URL-decode the User-Agent string before storing it in the unified schema. Failure to
decode will cause bot signature matching to fail for any pattern containing encoded
characters."

---

### 4.3 Header row detection and dynamic remapping not in spec

| | |
|---|---|
| **Verdict** | IMPROVEMENT |
| **Spec location** | Not mentioned |
| **Implementation location** | `cloudfront_firehose_guide.md` lines 58, 29 |

**What the spec says:**

Nothing. The spec assumes a fixed field order.

**What the guide documents:**

> "**Header row detection**: If the first line of a Firehose delivery contains
> CloudFront field names (e.g., `timestamp\tc-ip\tsc-status\t...`), the adapter treats
> it as a header row, builds a dynamic field mapping, and skips it. This makes the
> adapter resilient to field reordering."

**Why this is an improvement:**

The guide tells clients to configure fields "in exactly this order" (position 0-16),
but in practice, clients may configure fields in a different order — either by mistake
or because they are adding the Deep Presence fields to an existing CloudFront
Real-Time Log configuration that already has a different field order.

Without header row detection, a field-order mismatch would cause the adapter to
silently assign wrong values to every field (e.g., the client IP field might contain
a timestamp, the status code might contain a User-Agent). These records would either
fail schema validation (best case) or pass validation with corrupted data (worst case).

The header row detection provides a safety net: if CloudFront includes field names in
the first line, the adapter uses them to build a dynamic mapping regardless of order.

**Action needed:**

Add to spec section 5.5 or the adapter architecture section (8): "The CloudFront
adapter shall detect header rows in Firehose deliveries and use them to build dynamic
field mappings. This ensures resilience to client-side field reordering. If no header
row is present, the adapter falls back to the expected positional mapping."

---

## 5. Cross-Cutting Deviations

These deviations span multiple implementations and need coordinated resolution.

---

### 5.1 Endpoint domain inconsistency across all docs

| | |
|---|---|
| **Verdict** | COSMETIC |

| Document | Domain used |
|----------|------------|
| Spec section 5.3.3 (Logpush) | `ingest.deeppresence.ai` |
| Logpush guide | `logs.deeppresence.com` |
| CloudFront guide | `logs.deeppresence.com` |
| Worker wrangler.json | `logs.yourdomain.com` (placeholder) |
| Worker README | `logs.deeppresence.com` |
| Vercel guide | `logs.deeppresence.com` |

The spec uses `ingest.deeppresence.ai`. All implementation guides use
`logs.deeppresence.com`. The Worker template uses a generic placeholder.

**Action needed:**

Decide on the canonical ingestion domain. Update the spec and all guides to use it
consistently. If both domains should work (e.g., during migration), document that
explicitly.

---

### 5.2 query_params vs query_string naming split

| | |
|---|---|
| **Verdict** | MISMATCH |

| Document | Field name used |
|----------|----------------|
| Spec section 5.2.2 (Worker fields) | `query_params` |
| Spec section 7 (unified schema) | `query_string` |
| CF Worker implementation (LogRecord) | `query_params` |
| Vercel guide field mapping | `query_string` |
| CloudFront guide field mapping | `query_string` |

The spec itself is internally inconsistent: section 5.2.2 uses `query_params` but
section 7 uses `query_string`. The CF Worker follows section 5.2.2. The Vercel and
CloudFront guides follow section 7.

This means the Phase 1B Cloudflare Worker adapter must map incoming `query_params` to
unified `query_string`, while the Vercel and CloudFront adapters receive the field
already named `query_string`. This is a source of mapping bugs.

**Action needed:**

Pick one name. `query_string` is used in 3 out of 4 places and matches the unified
schema. Rename the CF Worker's `LogRecord.query_params` to `query_string` and update
spec section 5.2.2 to match.

---

### 5.3 Unified schema field count inconsistency (36 vs 37)

| | |
|---|---|
| **Verdict** | RESOLVED |

**Resolution:**

The unified schema has **37 fields**. The 37th field is `content_type` (Response Content-Type header), present in `unified_record.py` since v1 scaffolding. It was referenced in the Section 8.2 adapter field mapping table (Logpush: `EdgeResponseContentType`, CloudFront: `sc-content-type`) but omitted from the Section 7 numbered schema table.

All references have been updated to 37:
- Spec Section 7 heading and table (added `content_type` row)
- CLAUDE.md (3 references)
- SYSTEM_DOCUMENTATION.md (2 references)
- CloudFront integration guide
- v1 sprint summary
- Test docstring in `test_unified_record.py`

---

## Summary: Resolution Priority

### Must resolve before Phase 1B adapter development

| # | Deviation | Why it blocks 1B |
|---|-----------|-----------------|
| 1.2 | `query_params` format (object vs string) | CF Worker adapter cannot be built without knowing the format |
| 5.2 | `query_params` vs `query_string` naming | CF Worker adapter field mapping depends on this |
| 4.2 | CloudFront UA URL-encoding | CF adapter will silently corrupt UAs without this knowledge |
| 1.1 | Extra Worker fields | CF Worker adapter must know to map these 7 additional fields |

### Should resolve before Phase 1B (but not blocking)

| # | Deviation | Impact if unresolved |
|---|-----------|---------------------|
| 1.5 | `response_bytes` Content-Length only | Some records will have null response_bytes |
| 3.2 | ~~Manual Vercel setup vs Marketplace~~ | **RESOLVED** — Spec updated: manual setup for Phase 1A, Marketplace as future follow-up |
| 3.3 | ~~statusCode -1 mapping~~ | **RESOLVED** — Spec Section 5.4.2 now documents -1 → 502 mapping |
| 5.3 | ~~36 vs 37 field count~~ | **RESOLVED** — Spec updated to 37 fields, `content_type` added to Section 7 table |

### Spec hygiene (fix at any time)

| # | Deviation | Nature |
|---|-----------|--------|
| 1.4 | cf_ray response vs request header | Spec bug |
| 1.6 | cf_country source | Spec improvement |
| 1.7 | Worker line count | Aspirational estimate |
| 1.8, 1.9, 1.10 | Safety features | Undocumented improvements |
| 2.1, 3.4, 4.1, 4.3 | Richer field sets / resilience | Guide is better than spec |
| 5.1 | Domain inconsistency | Cosmetic |
| 2.2 | Logpush domain | Same as 5.1 |
