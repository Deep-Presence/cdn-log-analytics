# CLAUDE.md — Log Analytics Service

> **Read `_memory/` FIRST on every session start before touching any code.**
> **Read this file SECOND. Then plan. Then act.**

---

## Identity

You are working on `log-analytics-service/`, a standalone microservice within the **Deep Presence** ecosystem. Deep Presence is a platform that helps B2B companies get cited in AI search results (Perplexity, ChatGPT, Claude, Gemini). This microservice handles one thing: ingesting HTTP request logs from client CDN edge infrastructure, enriching them, classifying every request by visitor type, and storing the results to power AI crawler intelligence and revenue attribution.

You are Aryan's coding partner. Aryan is CTO & Co-founder. He reviews every decision you make.

### What Deep Presence Does (Context)

The main product (the **monolith**, in a separate repo: `content-strategy-engine/`) runs eight pipelines: Site Audit, Knowledge Base, Audience Persona, Voice Style Guide, Gap Analysis, Content Engine, Topic Discovery, and Onboarding — plus a Daily Tracker for citation monitoring and a CPS (Citation Probability Score) model for ranking content topics.

This microservice exists because the Revenue Attribution project (Phase 1) needs a high-throughput, continuously-running log ingestion pipeline that has fundamentally different scaling, failure, and resource characteristics than the monolith's bursty agent-driven workflows.

### What This Service Owns

Three things. Nothing else.

1. **Ingestion** — Receiving log payloads from CDN edge integrations (Cloudflare Workers, Cloudflare Logpush, Vercel Log Drains, AWS CloudFront + Kinesis Firehose), normalising them via the adapter layer, validating against the unified schema, rate limiting, acknowledging receipt.
2. **Enrichment & Classification** — Conditional GeoIP/ASN resolution (skipped when CDN provides natively), session ID computation, visitor classification cascade, and asynchronous bot identity verification (rDNS + IP range checks via decoupled slow path).
3. **Storage & Read API** — Batch-writing enriched records to hot storage (30-day retention), computing nightly rollup aggregations (indefinite retention), managing cold archive lifecycle, serving read queries for the AI Crawler Activity Dashboard and for the correlation job (which runs in the monolith).

### What This Service Does NOT Own

- Citations, prompts, content strategy, AEO/GEO domain logic — that is the monolith.
- The Daily Tracker — stays in the monolith.
- The crawl-to-citation correlation engine — runs as a scheduled job in the monolith, consuming this service's read API.
- Identity resolution (Clearbit/ZoomInfo), CRM integration, revenue attribution — future phases, separate scope.
- The dashboard frontend — lives in the monolith's Next.js app, queries this service's read API.
- Client management, authentication, billing — the monolith is the source of truth. This service validates API keys by calling the monolith's internal auth endpoint (cached locally with TTL).
- Origin-side middleware (Express/FastAPI/Django code snippets) — deferred to a future phase as a fallback. Existing origin-side code is archived in `_archive/origin_middleware/`.

---

## Why CDN-Edge, Not Origin

This is the single most important architectural decision in this service. Origin-side middleware (Express middleware, FastAPI middleware) only sees requests that the CDN forwards to the origin server — it is completely blind to cache HITs. AI crawlers frequently re-visit popular pages; after the first visit warms the cache, every subsequent recrawl is a cache HIT that the origin never sees. On a well-cached site, origin-side capture misses 80-90% of actual AI crawler activity and completely fails to measure recrawl frequency — the single most important signal for the Citation Probability Score.

By capturing at the CDN edge, this service sees 100% of requests: cache HITs, cache MISSes, WAF-blocked requests, everything. This is how Profound (the market leader in AI crawler analytics) and other competitors have built their ingestion infrastructure.

**Never propose moving ingestion back to origin-side. If you find yourself thinking about application-layer middleware as a primary data source, stop — you are going in the wrong direction.**

---

## Session Boot Sequence

On EVERY new session, before doing anything:

1. **Read `_memory/progress.json`** — what's done, in-progress, pending
2. **Read `_memory/failures.json`** — never repeat a past mistake
3. **Read `_memory/decisions.json`** — respect existing choices
4. **Read `_memory/context.json`** — current sprint goals and constraints
5. **Read this CLAUDE.md**
6. **Determine sprint version** — check `.claude/sprints/` for highest `vN`, create `v(N+1)/`
7. **Read `.claude/sprints/pending/backlog.md`** — deferred work
8. **Acknowledge**: "I've loaded memory. Session sprint: v{N+1}. Last completed task: [Y]. [N] failures logged. [M] pending backlog items. Ready."

If any `_memory/` file doesn't exist, create it with the empty template (see Memory System below).

---

## System Architecture

### CDN-Edge-First Data Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                    CLIENT CDN INFRASTRUCTURE                     │
│                                                                  │
│  ┌─────────────────┐  ┌──────────────┐  ┌────────────────────┐  │
│  │ Cloudflare Edge │  │ Vercel Edge  │  │ AWS CloudFront     │  │
│  │                 │  │              │  │                    │  │
│  │ Every request   │  │ Every request│  │ Every request      │  │
│  │ (HIT + MISS)    │  │ (HIT + MISS) │  │ (HIT + MISS)       │  │
│  │                 │  │              │  │                    │  │
│  │ ┌─────────────┐ │  │ Log Drain   │  │ Real-Time Logs     │  │
│  │ │ Worker      │ │  │ webhook     │  │ → Kinesis Firehose │  │
│  │ │ (batched    │ │  │             │  │   → HTTP delivery  │  │
│  │ │  async POST)│ │  │             │  │                    │  │
│  │ └──────┬──────┘ │  └──────┬──────┘  └─────────┬──────────┘  │
│  │ Logpush│(Ent.)  │         │                    │             │
│  └────┬───┴────────┘         │                    │             │
└───────┼──────────────────────┼────────────────────┼─────────────┘
        │                      │                    │
        ▼                      ▼                    ▼
┌───────────────────────────────────────────────────────────────────┐
│              LOG ANALYTICS SERVICE (this repo)                     │
│                                                                    │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │ INGESTION ENDPOINTS (one per CDN)                            │  │
│  │ POST /v1/logs/cloudflare_worker   ← JSON array              │  │
│  │ POST /v1/logs/cloudflare_logpush  ← NDJSON (gzip)           │  │
│  │ POST /v1/logs/vercel              ← Vercel Log Drain JSON   │  │
│  │ POST /v1/logs/cloudfront          ← Firehose delivery JSON  │  │
│  │         ↓ Auth + Rate Limit + Parse                         │  │
│  └─────────┬────────────────────────────────────────────────────┘  │
│            ↓                                                       │
│  ┌─────────────────────┐                                          │
│  │ ADAPTER LAYER        │  Each CDN adapter normalises native     │
│  │ CF Worker Adapter    │  format → 37-field unified schema       │
│  │ CF Logpush Adapter   │  (stateless, pure functions)            │
│  │ Vercel Adapter       │  Sets source field per CDN              │
│  │ CloudFront Adapter   │                                         │
│  └─────────┬────────────┘                                         │
│            ↓                                                       │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │ ENRICHMENT — FAST PATH (in-memory, sub-ms, 50k+ rec/s)     │   │
│  │ GeoIP (conditional) → ASN (conditional) → Session ID       │   │
│  │ → Classify (UA match → heuristics → bot score → human)     │   │
│  │ → Referer AI detection                                      │   │
│  │ Records written to storage with ip_verified = null          │   │
│  └─────────┬───────────────────────────────────────────────────┘   │
│            ↓                                                       │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │ WRITE BATCHER (500 records OR 200ms flush)                  │   │
│  │ Multi-row INSERT / COPY → Write Primary DB                  │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                    │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │ ENRICHMENT — SLOW PATH (async, decoupled)                   │   │
│  │ Picks up ai_crawler_* records where ip_verified = null      │   │
│  │ DNS verification cache (Redis, 24h TTL) → rDNS + IP range  │   │
│  │ Updates ip_verified in-place                                │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                    │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │ STORAGE                                                     │   │
│  │ Write Primary: hot storage (30 days, daily partitions)      │   │
│  │ Read Replica: dashboard queries + correlation job reads     │   │
│  │ Nightly Rollup: aggregated metrics (indefinite retention)   │   │
│  │ Cold Archive: S3/GCS (90 days after hot, then deleted)      │   │
│  └─────────┬───────────────────────────────────────────────────┘   │
│            ↓                                                       │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │ READ APIs                                                   │   │
│  │ Dashboard: GET /v1/dashboard/* (user token auth)            │   │
│  │ Internal:  POST /internal/v1/crawl-data (service token)    │   │
│  └─────────────────────────────────────────────────────────────┘   │
└────────────────────────────────────────────────────────────────────┘
        ↓                    ↓                    ↓
  ┌──────────┐        ┌────────────┐       ┌──────────────┐
  │Dashboard │        │Correlation │       │API Key       │
  │(frontend)│        │Job         │       │Validation    │
  │          │        │(monolith)  │       │(monolith)    │
  └──────────┘        └────────────┘       └──────────────┘
```

### Communication Paths

| Path | Direction | Protocol | Purpose |
|------|-----------|----------|---------|
| Cloudflare Worker → This Service | Inbound | HTTPS POST (public) | Batched edge log payloads (JSON array) |
| Cloudflare Logpush → This Service | Inbound | HTTPS POST (public) | Edge log push (NDJSON, gzip) |
| Vercel Log Drain → This Service | Inbound | HTTPS POST (public) | Edge log drain webhook |
| CloudFront Firehose → This Service | Inbound | HTTPS POST (public) | Firehose delivery payload |
| This Service → Monolith | Outbound (periodic) | Internal HTTPS | API key validation (cached with TTL) |
| Monolith → This Service | Outbound (scheduled) | Internal HTTPS | Correlation job reads crawl data |
| Frontend → This Service | Outbound (user request) | Internal HTTPS | Dashboard queries (via read replica) |

### Hard Architectural Constraints

- **CDN-edge capture only in Phase 1.** No origin-side middleware. All log data comes from CDN integrations that see 100% of requests including cache HITs.
- **No shared database.** This service has its own database instance (write primary + read replica). The monolith has its own. Cross-service data access is via APIs only.
- **No monolith dependency on the ingestion hot path.** Ingestion and enrichment work even if the monolith is completely down. The only monolith dependency (API key validation) is cached locally.
- **No domain logic.** This service knows about HTTP requests, IP addresses, user agents, and bot signatures. It does not know about citations, content quality, topics, or AEO strategy.
- **One service, not three.** Ingestion, adapters, enrichment, classification, and storage are internal modules. Do not decompose further.
- **Two-stage enrichment.** Fast path (in-memory, sub-ms) writes to storage immediately. Slow path (DNS verification) runs asynchronously and updates records after the fact. Never block the fast path on network I/O.

### Tech Stack

- Python 3.12, asyncio, Pydantic v2, FastAPI + Uvicorn
- structlog for structured logging with correlation IDs
- SQLAlchemy 2.0 with PostgreSQL (TimescaleDB extension for time-series, pending OQ-3 decision)
- PostgreSQL streaming replication (write primary + read replica)
- Redis for rate limiting, DNS verification cache, internal enrichment queue, and cached auth lookups
- MaxMind GeoLite2 (or GeoIP2) for IP geolocation (in-memory database, ~1-5μs lookups)
- MaxMind ASN database for IP-to-ASN resolution (in-memory database)
- dnspython for forward-confirmed reverse DNS verification (slow path only)
- httpx for async internal HTTP calls (to monolith)

---

## Directory Structure

```
log-analytics-service/
├── CLAUDE.md
├── _memory/                               ← Session memory (read first!)
│   ├── progress.json, failures.json, decisions.json, context.json
├── _archive/                              ← Archived Phase 1A origin-side code
│   └── origin_middleware/                 ← Express/FastAPI/Django snippets (future fallback)
├── core/                                  ← ALL business logic
│   ├── config/
│   │   └── settings.py                    ← Pydantic Settings (service config)
│   ├── models/                            ← Pydantic models (data contracts)
│   │   ├── unified_record.py              ← Full unified schema (37 fields)
│   │   ├── classification.py              ← Visitor type enums and results
│   │   ├── rollup.py                      ← Rollup aggregation schema
│   │   └── api_contracts.py               ← Request/response models for APIs
│   ├── adapters/                           ← CDN-specific normalisation (one per CDN)
│   │   ├── base.py                        ← Adapter interface/protocol
│   │   ├── cloudflare_worker.py           ← CF Worker JSON → unified schema
│   │   ├── cloudflare_logpush.py          ← CF Logpush NDJSON → unified schema
│   │   ├── vercel.py                      ← Vercel Log Drain → unified schema
│   │   └── cloudfront.py                  ← CloudFront Firehose → unified schema
│   ├── ingestion/                         ← Ingestion pipeline
│   │   ├── validator.py                   ← Schema validation + DLQ routing
│   │   ├── rate_limiter.py                ← Per-client sliding window (Redis)
│   │   └── deduplicator.py                ← Idempotency key check
│   ├── enrichment/                        ← Two-stage enrichment pipeline
│   │   ├── fast_path.py                   ← Orchestrator: GeoIP → ASN → Session → Classify → Referer
│   │   ├── slow_path.py                   ← Async bot verification worker pool
│   │   ├── geoip.py                       ← GeoIP resolution (MaxMind, conditional)
│   │   ├── asn.py                         ← IP-to-ASN resolution (MaxMind, conditional)
│   │   ├── session.py                     ← Session ID computation (SHA-256)
│   │   ├── classifier.py                  ← Visitor classification cascade
│   │   ├── verifier.py                    ← rDNS + IP range verification
│   │   ├── dns_cache.py                   ← DNS verification cache (Redis, 24h TTL)
│   │   └── referer.py                     ← AI platform referer detection
│   ├── classification/                    ← Bot signature registry
│   │   ├── registry.py                    ← Versioned, hot-reloadable bot signatures
│   │   └── signatures/                    ← Signature definition files (YAML/JSON)
│   │       ├── ai_crawlers.yaml           ← GPTBot, ClaudeBot, PerplexityBot, etc.
│   │       ├── search_crawlers.yaml       ← Googlebot, Bingbot, etc.
│   │       ├── social_crawlers.yaml       ← facebookexternalhit, Twitterbot, etc.
│   │       └── known_bots.yaml            ← SEO tools, monitors, etc.
│   ├── storage/                           ← Database operations
│   │   ├── write_batcher.py               ← Batch accumulator (500 records / 200ms flush)
│   │   ├── writer.py                      ← Multi-row INSERT / COPY to write primary
│   │   ├── reader.py                      ← Read queries via read replica
│   │   ├── retention.py                   ← Hot → cold archive migration + deletion
│   │   ├── rollup.py                      ← Nightly rollup aggregation job
│   │   └── dlq.py                         ← Dead letter queue operations
│   ├── auth/                              ← API key validation
│   │   └── client_auth.py                 ← Validate against monolith (cached)
│   ├── queue/                             ← Internal enrichment queue
│   │   └── enrichment_queue.py            ← Redis Streams or in-process queue
│   └── shared/                            ← Shared utilities
│       ├── redis.py                       ← Redis client singleton
│       └── logging.py                     ← structlog config with correlation IDs
├── edge_integrations/                     ← CDN-side code shipped to clients
│   ├── cloudflare_worker/                 ← Cloudflare Worker template
│   │   ├── src/index.ts                   ← Worker: capture → batch → async POST
│   │   ├── wrangler.json                  ← Template config (client fills in domain + API URL)
│   │   └── README.md                      ← Step-by-step setup guide
│   └── docs/                              ← Integration guides per CDN
│       ├── cloudflare_worker_guide.md
│       ├── cloudflare_logpush_guide.md
│       ├── vercel_guide.md
│       └── cloudfront_firehose_guide.md
├── scripts/                               ← CLI entry points
│   ├── run_server.py                      ← Start the service
│   ├── run_rollup.py                      ← Trigger nightly rollup aggregation
│   ├── run_retention.py                   ← Trigger retention lifecycle (archive + delete)
│   ├── update_geoip.py                    ← Download latest MaxMind databases
│   └── seed_signatures.py                 ← Load initial bot signature registry
├── alembic/                               ← Database migrations (this service's DB only)
│   ├── alembic.ini
│   └── versions/
├── tests/                                 ← Test suite
│   ├── core/
│   │   ├── adapters/                      ← Per-CDN adapter tests with sample payloads
│   │   ├── ingestion/
│   │   ├── enrichment/
│   │   ├── classification/
│   │   └── storage/
│   ├── api/
│   ├── edge_integrations/
│   └── integration/                       ← End-to-end: CDN payload → ingest → enrich → store → read
├── docs/                                  ← System docs
│   ├── SYSTEM_DOCUMENTATION.md            ← Living doc (keep current)
│   ├── API_DOCUMENTATION.md               ← Endpoint reference
│   ├── SCHEMA_REFERENCE.md                ← Unified log schema (37 fields)
│   └── BOT_SIGNATURES.md                  ← How to add new bot signatures
└── docker/
    ├── Dockerfile                         ← Service container
    └── docker-compose.dev.yaml            ← Local dev (service + PostgreSQL primary + replica + Redis)
```

---

## Code Standards — Non-Negotiable

### Python
- **Python 3.12+**, type hints on ALL function signatures
- **Pydantic v2 strict models**, validators where needed
- **async/await** for all I/O-bound ops
- **Naming:** files `snake_case.py`, classes `PascalCase`, functions/vars `snake_case`, constants `UPPER_SNAKE_CASE`

### Architecture
- **Pydantic models as contracts** — serialize with `model_dump(mode="json")`
- **All new Pydantic fields MUST have defaults** (backward compat)
- **core/ cannot import from api/** — shared code goes in `core/shared/`
- **asyncio.to_thread()** for sync operations (GeoIP lookups, DNS resolution) in async context
- **No ORM for hot-path writes** — use raw SQL or SQLAlchemy Core (not ORM) for batch inserts. ORM per-row overhead is unacceptable at 10M+ records/day.
- **Acknowledge before enriching** — the ingestion endpoint returns 202 before any enrichment starts. Never block the HTTP response on enrichment.
- **Fast path never does network I/O** — GeoIP, ASN, session, classification, and referer detection are all in-memory operations. DNS verification is slow path only.
- **Write batcher, not individual INSERTs** — accumulate records, flush at 500 records or 200ms. Use multi-row INSERT or COPY.
- **Read replica for all reads** — dashboard queries and correlation job reads go to the replica, never the write primary.
- **Adapters are stateless pure functions** — a CDN adapter maps fields and sets the source tag. It does not enrich, classify, or store. It does not maintain state.
- **Bot signature registry is config, not code** — adding a new bot signature must never require a code change or redeployment. YAML/JSON files loaded at startup, hot-reloaded on a 60-second polling interval.

### Cloudflare Worker (TypeScript)
- **Batch, don't fire-per-request** — accumulate records in module-level array, flush at 100 records or 10 seconds
- **ctx.waitUntil() for all log-forwarding** — the original response is returned immediately, log POST happens after
- **Fail-open** — if the Worker's log-forwarding throws, the original request must still be served. Never degrade the client's site.
- **API key as Cloudflare Secret** — never plain-text environment variable

### Git
- Feature branches: `feat/...`, `fix/...`, `refactor/...`
- Descriptive commits: `feat: add Cloudflare Worker adapter with NDJSON parsing`
- Never commit directly to `main`

---

## Decision Protocol — MANDATORY

**Get Aryan's approval before:**
1. Changing any Pydantic model shape (especially the unified schema — it affects all adapters)
2. Adding/removing an enrichment stage or changing the fast path / slow path boundary
3. Changing any ingestion endpoint's request/response contract
4. Adding a new dependency
5. Changing the inter-service API contract (read API, auth validation)
6. Choosing between 2+ architectural approaches
7. Changing the bot signature registry format
8. Adding a new CDN adapter (even though the adapter pattern makes it easy)
9. Changing the write batcher's flush thresholds or the retention lifecycle timings

**Format:**
```
DECISION NEEDED:
- What: [What you want to do]
- Why: [Why this is right]
- Alternatives: [What else you considered]
- Impact: [Files changed, what could break]
- Reversible: [Yes/No]
```

Wait for approval. Log to `_memory/decisions.json` after.

---

## Planning Protocol

Before writing any code:
1. State your goal
2. List files you'll touch
3. Identify risks (especially: does this change any CDN adapter's field mapping? does this change the unified schema? does this change the inter-service contract with the monolith? does this affect write batcher throughput?)
4. Check `_memory/failures.json` and `_memory/decisions.json`
5. Present plan — wait for approval
6. Code only after approval

---

## Testing Protocol

- **TDD mandatory** — write test FIRST, then implementation
- Every new function gets a unit test, every bug fix gets a regression test
- Tests mirror `core/` structure in `tests/`

```bash
pytest tests/ -v
pytest tests/ -k "test_name" -v
pytest tests/ --cov=core --cov-report=term-missing
```

### Key Test Patterns
- **Adapter tests**: Each CDN adapter has its own test file with real sample payloads captured from that CDN. Test that every field maps correctly to the unified schema. Test malformed payloads. Test that the source field is set correctly.
- **Ingestion tests**: Mock the enrichment queue. Validate that each CDN endpoint returns 202, correctly counts accepted/rejected records, and routes invalid records to DLQ. Test rate limiting with Redis.
- **Fast path enrichment tests**: Mock MaxMind databases. Test each stage in isolation (GeoIP skip logic, ASN skip logic, session determinism, classification cascade with known UAs). Test the full fast path with known inputs → expected outputs. Verify no network I/O occurs.
- **Slow path tests**: Mock DNS resolution. Test cache hit path (no DNS query). Test cache miss path (actual rDNS + forward confirmation). Test cache TTL expiry.
- **Classification tests**: Test against a known set of user agent strings with expected classifications. Include edge cases: spoofed UAs, agentic browsers (Chrome-like UA from AI provider ASN), empty UAs, and CDN bot scores.
- **Write batcher tests**: Test flush on record count threshold, flush on time threshold, batch splitting on partial failure, DLQ routing for persistently failing records.
- **Integration tests**: End-to-end: craft a Cloudflare Worker payload → POST to CF Worker endpoint → verify adapter normalisation → verify fast path enrichment → verify write batcher flush → verify storage → verify read API returns correct data via replica.
- **Never mock the database in integration tests** — use a real test PostgreSQL instance (docker-compose.dev.yaml provides one).

---

## API Quick Reference

**Server:** `python scripts/run_server.py` → `http://localhost:8001` (port 8001 to avoid collision with monolith on 8000)

### CDN Ingestion Endpoints (CDN edge → this service)

| Method | Path | Auth | Payload Format | Description |
|--------|------|------|----------------|-------------|
| `POST` | `/v1/logs/cloudflare_worker` | X-API-Key header | JSON array | Batched records from CF Worker |
| `POST` | `/v1/logs/cloudflare_logpush` | API key in URL query | NDJSON (gzip) | Logpush HTTP push |
| `POST` | `/v1/logs/vercel` | Verify header signature | Vercel Log Drain JSON | Vercel webhook |
| `POST` | `/v1/logs/cloudfront` | API key in HTTP header | Firehose delivery JSON | CloudFront via Firehose |
| `GET` | `/health` | None | — | Service health check |
| `GET` | `/readiness` | None | — | Readiness (DB + Redis + GeoIP loaded) |

### Dashboard Endpoints (frontend → this service, via read replica)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/v1/dashboard/crawlers` | Bearer (user token) | AI crawler activity summary |
| `GET` | `/v1/dashboard/crawlers/{bot_id}` | Bearer (user token) | Per-bot detail view |
| `GET` | `/v1/dashboard/urls` | Bearer (user token) | Per-URL crawl frequency |
| `GET` | `/v1/dashboard/errors` | Bearer (user token) | URLs returning errors to AI crawlers |
| `GET` | `/v1/dashboard/comparison` | Bearer (user token) | Cross-bot comparison per URL |

### Internal Endpoints (monolith → this service, via read replica)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/internal/v1/crawl-data` | Service token | Correlation job: fetch crawl records for URLs + time window |
| `GET` | `/internal/v1/client/{client_id}/status` | Service token | Ingestion health per client |

---

## Unified Log Schema (37 Fields)

The full schema is in `docs/SCHEMA_REFERENCE.md`. The key things to know:

- **Most fields come from the CDN edge** — client_ip, user_agent, method, path, status_code, cache_status, country_code (Cloudflare), etc. These are authoritative from the CDN.
- **Some fields are enriched server-side** — asn_name (unless Logpush provides), session_id, visitor_type, ai_platform, bot_identifier, referer_is_ai, referer_ai_platform. These are computed by the fast path.
- **ip_verified is populated by the slow path** — it starts as null and is updated asynchronously after rDNS verification completes.
- **cache_status is NOT nullable** for CDN-edge sources. Every CDN integration provides this field. It is only nullable for future origin-side fallback sources.
- **source field** distinguishes the CDN: cloudflare_worker, cloudflare_logpush, vercel_log_drain, cloudfront_firehose.

Each CDN adapter maps its native field names to the unified schema. The cross-CDN field mapping is documented in `docs/SCHEMA_REFERENCE.md`.

---

## Throughput Engineering

This service must sustain 1M+ records/hour per client (278 records/second) as an average-case load. The architecture addresses four throughput bottlenecks:

1. **Worker batching** — The Cloudflare Worker batches records (100 records or 10s flush), reducing outbound POSTs from 278/s to ~4-10/s per client.
2. **Fast path / slow path split** — DNS verification (50-200ms per query) is decoupled from the main pipeline. The fast path runs all in-memory operations at 50,000+ records/second. Records hit storage within milliseconds.
3. **Write batcher** — Records are accumulated and flushed as multi-row INSERT/COPY (500 records or 200ms). PostgreSQL COPY sustains 50,000-100,000 rows/second.
4. **Read replica** — All read traffic (dashboard, correlation) goes to a streaming replica. Write primary handles only ingestion writes.

**DNS verification cache** — Redis hash keyed by IP, 24h TTL. AI crawlers use ~10-50 IPs per provider. After initial verification, 95%+ of slow path records resolve from cache in microseconds.

---

## Data Retention

| Tier | Retention | Purpose |
|------|-----------|---------|
| Hot Storage | 30 days | Raw records, fully queryable. Powers dashboard and correlation job. |
| Rollup Tables | Indefinite | Nightly aggregation: per URL × bot × day. ~600x compression. Powers all historical analysis. |
| Cold Archive | 90 days (then deleted) | Compressed raw records in S3/GCS. IPs pseudonymised. For model backtesting only. |
| DLQ | 30 days | Failed records with error messages. For debugging. |

**Nightly rollup** runs at end of each UTC day. Rollup rows contain: client_id, date, host, path, ai_platform, bot_identifier, visitor_type, crawl_count, cache_hit_count, cache_miss_count, unique_session_count, avg_response_time_ms, error_count, first_seen, last_seen.

**Retention lifecycle:** Day 0 ingest → Day 1 rollup → Day 30 archive (IPs pseudonymised) → Day 120 permanent delete. Rollup rows live forever.

---

## Bot Signature Registry

The registry lives in `core/classification/signatures/`. Each YAML file defines bot entries with: UA substring patterns, expected visitor_type, ai_platform name, expected rDNS hostname suffixes, and known IP CIDR ranges.

**Adding a new bot is a config change, not a code change.** Add the entry to the appropriate YAML file. The registry reloader picks it up within 60 seconds.

**The classifier cascade runs in this order (fast path):**
1. Known Bot UA Match (signature registry lookup, pre-compiled regex)
2. Header Heuristics for Agentic Bots (browser UA + missing Sec-Fetch-* + AI provider ASN)
3. CDN Bot Score (if available from Cloudflare, supplementary signal)
4. Human Classification (default if nothing matched)

**Slow path (async, post-storage):**
5. Identity Verification — rDNS + IP range check, with DNS cache. Updates ip_verified field.

---

## Error Handling

When something breaks:
1. Log to `_memory/failures.json` with: `what_broke`, `root_cause`, `fix_applied`, `lesson`, `files_affected`
2. Check if failure matches a known pattern
3. Fix forward — don't revert unless clearly wrong

### Service-Specific Error Philosophy
- **Ingestion errors**: Never silently drop records. Invalid records go to DLQ. CDN retry handles transient delivery failures. Server-side errors return appropriate HTTP codes.
- **Adapter errors**: If a CDN payload has an unexpected format, route the raw payload to DLQ with the parse error. Never crash the endpoint.
- **Fast path enrichment errors**: If GeoIP/ASN database fails to load, write records with null enrichment fields and flag for re-enrichment. Never block the pipeline.
- **Slow path errors**: If DNS resolution times out or fails, set ip_verified = false and log the failure. Do not retry indefinitely — move on.
- **Write batcher errors**: Split failing batches to isolate bad records. Route persistently failing records to DLQ.
- **Worker errors**: The Cloudflare Worker must fail-open. If log-forwarding throws, the client's original request is still served. A Worker crash must never crash the client's site.

---

## Memory System

### File Templates

**`progress.json`:** `{ "current_sprint": "", "last_updated": "", "completed": [], "in_progress": [], "pending": [], "blocked": [] }`

**`failures.json`:** `[]`

**`decisions.json`:** `[]`

**`context.json`:** `{ "sprint": "", "sprint_goal": "", "constraints": [], "active_branches": [], "key_files_in_flux": [] }`

### Rules
- Update after every completed task / error / decision
- Never delete entries — append only
- ISO timestamps on everything

---

## Sprint Management

Each session = one sprint (`v1`, `v2`, ...) in `.claude/sprints/v{N}/`.

### During Session
- Update `_memory/progress.json` on task completion
- Update `.claude/sprints/pending/backlog.md` — remove resolved, add new deferrals

### At Session End
Write `summary.md` in current sprint folder, then sync backlog.

### Pending Backlog (`.claude/sprints/pending/backlog.md`)
Single source of truth for deferred work. Items get `PB-{N}` IDs. Priority tiers: Critical / High / Medium / Low. Resolved items move to `## Resolved` section (never deleted).

---

## Living Documentation

`docs/SYSTEM_DOCUMENTATION.md` must stay current. Update at end of every session and before every commit that changes functionality.

---

## Session Close Checklist

```
- [ ] _memory/progress.json updated
- [ ] _memory/failures.json updated (if errors occurred)
- [ ] _memory/decisions.json updated (if decisions made)
- [ ] docs/SYSTEM_DOCUMENTATION.md updated
- [ ] All tests pass for modified modules
- [ ] .claude/sprints/v{N}/summary.md written
- [ ] .claude/sprints/pending/backlog.md synced
```

---

## Anti-Patterns — NEVER Do

1. Never propose origin-side middleware as a primary ingestion method — CDN-edge capture is the architecture, period
2. Never add a Pydantic field without a default
3. Never use ORM for bulk log inserts — use SQLAlchemy Core, multi-row INSERT, or COPY
4. Never skip the planning step
5. Never commit without running tests
6. Do not run the full test suite at the end of every session, unless explicitly stated
7. Never delete `_memory/` entries
8. Never proceed on a decision without Aryan's approval
9. Never change the inter-service API contract (read API, auth) without coordinating with the monolith repo
10. Never end a session without the Session Close Checklist
11. Never put network I/O in the fast path — DNS verification is slow path only
12. Never let the ingestion endpoint block on enrichment — acknowledge first (202), enrich async
13. Never share a database with the monolith — API-only cross-service data access
14. Never require a code deployment to add a new bot signature — it must be config-only
15. Never do individual INSERTs — always use the write batcher
16. Never query the write primary for reads — dashboard and correlation queries go to the read replica