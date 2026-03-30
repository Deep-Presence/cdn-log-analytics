# Pending Backlog

## Critical

## High
- **PB-1** Phase 1A: Implement Cloudflare Worker adapter (parse JSON array → unified schema)
- **PB-2** Phase 1A: Implement Cloudflare Logpush adapter (parse NDJSON → unified schema)
- **PB-3** Phase 1A: Implement Vercel Log Drain adapter
- **PB-4** Phase 1A: Implement CloudFront Firehose adapter
- **PB-5** Phase 1B: Implement bot signature registry loader + hot-reload
- **PB-6** Phase 1B: Implement visitor classification cascade
- **PB-7** Phase 1B: Implement enrichment fast path (GeoIP → ASN → Session → Classify → Referer)
- **PB-8** Phase 1B: Implement write batcher + storage writer (multi-row INSERT/COPY)

## Medium
- **PB-9** Phase 1B: Implement slow path DNS verification worker
- **PB-10** Phase 1B: Implement DNS verification cache (Redis, 24h TTL)
- **PB-11** Phase 1B: Implement rate limiter (Redis sliding window)
- **PB-12** Phase 1B: Implement idempotency deduplication
- **PB-13** Phase 1B: Implement API key validation (monolith auth, cached)
- **PB-14** Phase 1B: Implement nightly rollup aggregation job
- **PB-15** Phase 1B: Implement data retention lifecycle

## Low
- **PB-16** Phase 1B: Implement storage reader (dashboard queries via read replica)
- **PB-17** Phase 1B: Implement DLQ write operations
- **PB-18** Phase 1B: Implement enrichment queue (Redis Streams)
- **PB-19** Phase 1A: Finalize Cloudflare Worker TypeScript + testing
- **PB-20** Integration tests: end-to-end CDN payload → storage → read

## Resolved
