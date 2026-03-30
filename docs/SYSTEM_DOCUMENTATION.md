# System Documentation -- Log Analytics Service

> **This document is automatically updated. Last updated: 2026-03-29.**

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Service Boundaries](#service-boundaries)
4. [Tech Stack](#tech-stack)
5. [Build Sequence](#build-sequence)
6. [Adapter Layer](#adapter-layer)
7. [Enrichment Pipeline](#enrichment-pipeline)
8. [Storage Layer](#storage-layer)
9. [API Reference](#api-reference)
10. [Deployment](#deployment)

---

## Overview

The Log Analytics Service is a standalone microservice within the Deep Presence ecosystem. It ingests HTTP request logs from client CDN edge infrastructure, enriches them, classifies every request by visitor type (AI crawler, search crawler, social crawler, known bot, human), and stores the results to power AI crawler intelligence and revenue attribution.

Deep Presence helps B2B companies get cited in AI search results (Perplexity, ChatGPT, Claude, Gemini). This service exists because the Revenue Attribution project (Phase 1) needs a high-throughput, continuously-running log ingestion pipeline with fundamentally different scaling, failure, and resource characteristics than the monolith's bursty agent-driven workflows.

### Key Design Principle

All log data is captured at the CDN edge, not at the application origin. Origin-side middleware only sees requests forwarded past the CDN cache -- it is completely blind to cache HITs. AI crawlers frequently re-visit popular pages, and after the first visit warms the cache, every subsequent recrawl is a cache HIT that the origin never sees. On a well-cached site, origin-side capture misses 80-90% of actual AI crawler activity. CDN-edge capture sees 100% of requests.

---

## Architecture

### CDN-Edge-First Data Flow

```
+------------------------------------------------------------------+
|                    CLIENT CDN INFRASTRUCTURE                      |
|                                                                   |
|  +------------------+  +--------------+  +---------------------+  |
|  | Cloudflare Edge  |  | Vercel Edge  |  | AWS CloudFront      |  |
|  |                  |  |              |  |                     |  |
|  | Every request    |  | Every request|  | Every request       |  |
|  | (HIT + MISS)     |  | (HIT + MISS) |  | (HIT + MISS)        |  |
|  |                  |  |              |  |                     |  |
|  | +-------------+  |  | Log Drain   |  | Real-Time Logs      |  |
|  | | Worker      |  |  | webhook     |  | -> Kinesis Firehose |  |
|  | | (batched    |  |  |             |  |    -> HTTP delivery |  |
|  | |  async POST)|  |  |             |  |                     |  |
|  | +------+------+  |  +------+------+  +---------+-----------+  |
|  | Logpush|(Ent.)   |         |                    |              |
|  +----+---+---------+         |                    |              |
+-------+----------------------+--------------------+--------------+
        |                      |                    |
        v                      v                    v
+--------------------------------------------------------------------+
|              LOG ANALYTICS SERVICE (this repo)                      |
|                                                                     |
|  +---------------------------------------------------------------+  |
|  | INGESTION ENDPOINTS (one per CDN)                             |  |
|  | POST /v1/logs/cloudflare_worker   <- JSON array               |  |
|  | POST /v1/logs/cloudflare_logpush  <- NDJSON (gzip)            |  |
|  | POST /v1/logs/vercel              <- Vercel Log Drain JSON    |  |
|  | POST /v1/logs/cloudfront          <- Firehose delivery JSON   |  |
|  |         | Auth + Rate Limit + Parse                           |  |
|  +---------|-----------------------------------------------------+  |
|            v                                                        |
|  +------------------------+                                         |
|  | ADAPTER LAYER          |  Each CDN adapter normalises native     |
|  | CF Worker Adapter      |  format -> 37-field unified schema      |
|  | CF Logpush Adapter     |  (stateless, pure functions)            |
|  | Vercel Adapter         |  Sets source field per CDN              |
|  | CloudFront Adapter     |                                         |
|  +----------+-------------+                                         |
|             v                                                       |
|  +---------------------------------------------------------------+  |
|  | ENRICHMENT -- FAST PATH (in-memory, sub-ms, 50k+ rec/s)      |  |
|  | GeoIP (conditional) -> ASN (conditional) -> Session ID        |  |
|  | -> Classify (UA match -> heuristics -> bot score -> human)    |  |
|  | -> Referer AI detection                                       |  |
|  | Records written to storage with ip_verified = null            |  |
|  +----------+----------------------------------------------------+  |
|             v                                                       |
|  +---------------------------------------------------------------+  |
|  | WRITE BATCHER (500 records OR 200ms flush)                    |  |
|  | Multi-row INSERT / COPY -> Write Primary DB                   |  |
|  +---------------------------------------------------------------+  |
|                                                                     |
|  +---------------------------------------------------------------+  |
|  | ENRICHMENT -- SLOW PATH (async, decoupled)                    |  |
|  | Picks up ai_crawler_* records where ip_verified = null        |  |
|  | DNS verification cache (Redis, 24h TTL) -> rDNS + IP range   |  |
|  | Updates ip_verified in-place                                  |  |
|  +---------------------------------------------------------------+  |
|                                                                     |
|  +---------------------------------------------------------------+  |
|  | STORAGE                                                       |  |
|  | Write Primary: hot storage (30 days, daily partitions)        |  |
|  | Read Replica: dashboard queries + correlation job reads       |  |
|  | Nightly Rollup: aggregated metrics (indefinite retention)     |  |
|  | Cold Archive: S3/GCS (90 days after hot, then deleted)        |  |
|  +---------------------------------------------------------------+  |
|                                                                     |
|  +---------------------------------------------------------------+  |
|  | READ APIs                                                     |  |
|  | Dashboard: GET /v1/dashboard/* (user token auth)              |  |
|  | Internal:  POST /internal/v1/crawl-data (service token)       |  |
|  +---------------------------------------------------------------+  |
+--------------------------------------------------------------------+
        |                    |                    |
  +----------+        +------------+       +--------------+
  |Dashboard |        |Correlation |       |API Key       |
  |(frontend)|        |Job         |       |Validation    |
  |          |        |(monolith)  |       |(monolith)    |
  +----------+        +------------+       +--------------+
```

### Communication Paths

| Path | Direction | Protocol | Purpose |
|------|-----------|----------|---------|
| Cloudflare Worker -> This Service | Inbound | HTTPS POST (public) | Batched edge log payloads (JSON array) |
| Cloudflare Logpush -> This Service | Inbound | HTTPS POST (public) | Edge log push (NDJSON, gzip) |
| Vercel Log Drain -> This Service | Inbound | HTTPS POST (public) | Edge log drain webhook |
| CloudFront Firehose -> This Service | Inbound | HTTPS POST (public) | Firehose delivery payload |
| This Service -> Monolith | Outbound (periodic) | Internal HTTPS | API key validation (cached with TTL) |
| Monolith -> This Service | Outbound (scheduled) | Internal HTTPS | Correlation job reads crawl data |
| Frontend -> This Service | Outbound (user request) | Internal HTTPS | Dashboard queries (via read replica) |

---

## Service Boundaries

### What This Service Owns

1. **Ingestion** -- Receiving log payloads from CDN edge integrations (Cloudflare Workers, Cloudflare Logpush, Vercel Log Drains, AWS CloudFront + Kinesis Firehose), normalising them via the adapter layer, validating against the unified schema, rate limiting, acknowledging receipt.
2. **Enrichment & Classification** -- Conditional GeoIP/ASN resolution (skipped when CDN provides natively), session ID computation, visitor classification cascade, and asynchronous bot identity verification (rDNS + IP range checks via decoupled slow path).
3. **Storage & Read API** -- Batch-writing enriched records to hot storage (30-day retention), computing nightly rollup aggregations (indefinite retention), managing cold archive lifecycle, serving read queries for the AI Crawler Activity Dashboard and for the correlation job (which runs in the monolith).

### What This Service Does NOT Own

- Citations, prompts, content strategy, AEO/GEO domain logic (monolith)
- The Daily Tracker (monolith)
- The crawl-to-citation correlation engine (monolith scheduled job, consumes this service's read API)
- Identity resolution (Clearbit/ZoomInfo), CRM integration, revenue attribution (future phases)
- The dashboard frontend (monolith's Next.js app, queries this service's read API)
- Client management, authentication, billing (monolith is source of truth; this service validates API keys by calling the monolith's internal auth endpoint, cached locally with TTL)
- Origin-side middleware (deferred to future phase as fallback)

---

## Tech Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| Language | Python 3.12+ | Service implementation |
| Async runtime | asyncio | All I/O-bound operations |
| Data validation | Pydantic v2 (strict mode) | Models, schemas, contracts |
| Web framework | FastAPI + Uvicorn | HTTP endpoints |
| Structured logging | structlog | Logging with correlation IDs |
| Database | PostgreSQL + TimescaleDB | Time-series hot storage |
| DB toolkit | SQLAlchemy 2.0 (Core, not ORM) | Batch inserts, schema management |
| Replication | PostgreSQL streaming replication | Write primary + read replica |
| Cache / Queue | Redis | Rate limiting, DNS cache, enrichment queue, auth cache |
| GeoIP | MaxMind GeoLite2 / GeoIP2 | IP geolocation (in-memory, ~1-5us lookups) |
| ASN | MaxMind ASN database | IP-to-ASN resolution (in-memory) |
| DNS | dnspython | Forward-confirmed rDNS verification (slow path) |
| HTTP client | httpx | Async calls to monolith |
| Migrations | Alembic | Database schema migrations |
| Edge worker | Cloudflare Workers (TypeScript) | CDN-side log capture |

---

## Build Sequence

<!-- Updated as implementation progresses -->

### Phase 1: Foundation Scaffolding

1. Project structure, configuration, dependency management
2. Pydantic models (unified schema, classification enums, API contracts)
3. Bot signature registry (YAML-based, hot-reloadable)
4. Documentation scaffold

### Phase 2: Adapter Layer

1. Base adapter protocol
2. Cloudflare Worker adapter
3. Cloudflare Logpush adapter
4. Vercel adapter
5. CloudFront adapter

### Phase 3: Enrichment Pipeline

1. Fast path orchestrator
2. GeoIP resolution (conditional)
3. ASN resolution (conditional)
4. Session ID computation
5. Visitor classification cascade
6. Referer AI detection

### Phase 4: Storage Layer

1. Database schema + migrations (TimescaleDB hypertables)
2. Write batcher (500 records / 200ms flush)
3. Batch writer (multi-row INSERT / COPY)
4. Read queries (via replica)
5. DLQ operations

### Phase 5: Ingestion Endpoints

1. CDN ingestion routes (4 endpoints)
2. Auth middleware (API key validation, cached)
3. Rate limiting (per-client sliding window)
4. Deduplication

### Phase 6: Slow Path Enrichment

1. DNS verification worker pool
2. DNS cache (Redis, 24h TTL)
3. Enrichment queue (Redis Streams)

### Phase 7: Read API + Rollup

1. Dashboard endpoints
2. Internal correlation endpoint
3. Nightly rollup aggregation job
4. Retention lifecycle (archive + delete)

### Phase 8: Edge Integrations

1. Cloudflare Worker template
2. Integration guides per CDN

### Phase 9: Deployment

1. Dockerfile
2. docker-compose.dev.yaml (service + PostgreSQL primary + replica + Redis)
3. Health + readiness endpoints

---

## Adapter Layer

Each CDN delivers logs in a different native format. The adapter layer normalises these into the 37-field unified schema.

### Design Principles

- **Stateless pure functions** -- an adapter maps fields and sets the `source` tag. It does not enrich, classify, or store. It does not maintain state.
- **One adapter per CDN** -- each adapter handles the specific payload format, field names, and quirks of its CDN.
- **Source field** -- each adapter sets the `source` field to identify the CDN origin: `cloudflare_worker`, `cloudflare_logpush`, `vercel_log_drain`, `cloudfront_firehose`.

### Adapters

| Adapter | Input Format | Source Tag | Notes |
|---------|-------------|------------|-------|
| Cloudflare Worker | JSON array | `cloudflare_worker` | Batched records from Worker script |
| Cloudflare Logpush | NDJSON (gzip) | `cloudflare_logpush` | Enterprise feature, richer fields |
| Vercel | Vercel Log Drain JSON | `vercel_log_drain` | Webhook-based delivery |
| CloudFront | Firehose delivery JSON | `cloudfront_firehose` | Via Kinesis Firehose HTTP endpoint |

### Field Mapping

Each CDN provides different fields natively. See [SCHEMA_REFERENCE.md](SCHEMA_REFERENCE.md) for the full cross-CDN field mapping table.

---

## Enrichment Pipeline

### Fast Path (In-Memory, Sub-ms, 50k+ records/second)

The fast path runs entirely in-memory with no network I/O. It executes the following stages in sequence on each normalised record:

1. **GeoIP Resolution (conditional)** -- Skipped when the CDN already provides `country_code`, `region`, `city`. Uses MaxMind GeoLite2 in-memory database (~1-5us per lookup).
2. **ASN Resolution (conditional)** -- Skipped when the CDN already provides `asn_number` and `asn_name`. Uses MaxMind ASN in-memory database.
3. **Session ID Computation** -- Deterministic SHA-256 hash of `client_ip + user_agent + date`. Groups requests from the same visitor on the same day.
4. **Visitor Classification Cascade** -- Runs the classifier in priority order:
   - Known Bot UA Match (signature registry lookup, pre-compiled regex)
   - Header Heuristics for Agentic Bots (browser UA + missing Sec-Fetch-* + AI provider ASN)
   - CDN Bot Score (if available from Cloudflare, supplementary signal)
   - Human Classification (default if nothing matched)
5. **Referer AI Detection** -- Checks if the HTTP referer indicates traffic from an AI platform (e.g., perplexity.ai, chat.openai.com).

After fast path enrichment, records are written to storage with `ip_verified = null`.

### Slow Path (Async, Decoupled)

The slow path runs asynchronously after records are already persisted. It performs bot identity verification for records classified as AI crawlers:

1. **Record Selection** -- Picks up records where `visitor_type` starts with `ai_crawler_` and `ip_verified = null`.
2. **DNS Cache Lookup** -- Checks Redis hash keyed by IP (24h TTL). AI crawlers use ~10-50 IPs per provider; after initial verification, 95%+ resolve from cache.
3. **rDNS + Forward Confirmation** -- For cache misses: reverse DNS lookup, then forward DNS to confirm the PTR record resolves back to the original IP.
4. **IP Range Check** -- Cross-references with known IP CIDR ranges from the bot signature registry.
5. **Update** -- Sets `ip_verified = true` (confirmed) or `ip_verified = false` (failed verification) in-place.

### Hard Rule

The fast path never performs network I/O. DNS verification is slow path only.

---

## Storage Layer

### Architecture

- **Write Primary** -- Receives all ingestion writes via the write batcher. PostgreSQL with TimescaleDB extension for time-series hypertables. Daily partitions.
- **Read Replica** -- PostgreSQL streaming replica. All dashboard queries and correlation job reads go here. Never query the write primary for reads.
- **Write Batcher** -- Accumulates records and flushes at 500 records or 200ms (whichever comes first). Uses multi-row INSERT or COPY for throughput.
- **Dead Letter Queue (DLQ)** -- Failed records with error context. 30-day retention.

### Data Retention

| Tier | Retention | Purpose |
|------|-----------|---------|
| Hot Storage | 30 days | Raw records, fully queryable. Powers dashboard and correlation job. |
| Rollup Tables | Indefinite | Nightly aggregation: per URL x bot x day. ~600x compression. Powers historical analysis. |
| Cold Archive | 90 days (then deleted) | Compressed raw records in S3/GCS. IPs pseudonymised. For model backtesting. |
| DLQ | 30 days | Failed records with error messages. For debugging. |

### Retention Lifecycle

- Day 0: Ingest
- Day 1: Nightly rollup
- Day 30: Archive to cold storage (IPs pseudonymised)
- Day 120: Permanent delete from cold storage
- Rollup rows: Indefinite retention

### Nightly Rollup

Runs at end of each UTC day. Rollup rows contain: `client_id`, `date`, `host`, `path`, `ai_platform`, `bot_identifier`, `visitor_type`, `crawl_count`, `cache_hit_count`, `cache_miss_count`, `unique_session_count`, `avg_response_time_ms`, `error_count`, `first_seen`, `last_seen`.

---

## API Reference

See [API_DOCUMENTATION.md](API_DOCUMENTATION.md) for the full endpoint reference.

### Summary

- **CDN Ingestion** (4 endpoints) -- one per CDN integration, receives edge log payloads
- **Dashboard** (5 endpoints) -- powers the AI Crawler Activity Dashboard frontend
- **Internal** (2 endpoints) -- consumed by the monolith's correlation job and health checks
- **Health** (2 endpoints) -- service health and readiness probes

---

## Deployment

### Local Development

```bash
# Start dependencies (PostgreSQL primary + replica + Redis)
docker compose -f docker/docker-compose.dev.yaml up -d

# Install Python dependencies
pip install -r requirements.txt

# Run database migrations
alembic upgrade head

# Download MaxMind databases
python scripts/update_geoip.py

# Seed bot signature registry
python scripts/seed_signatures.py

# Start the service
python scripts/run_server.py
# Service runs on http://localhost:8001
```

### Production

<!-- To be documented as deployment infrastructure is defined -->

- Container image built from `docker/Dockerfile`
- PostgreSQL write primary + streaming read replica
- Redis instance for rate limiting, DNS cache, enrichment queue, auth cache
- MaxMind GeoIP databases mounted or downloaded at startup
- Environment-based configuration via Pydantic Settings

### Health Checks

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Basic liveness probe. Returns 200 if the process is running. |
| `GET /readiness` | Full readiness probe. Returns 200 only when database, Redis, and GeoIP databases are loaded and operational. |
