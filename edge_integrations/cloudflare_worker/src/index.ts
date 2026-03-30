/**
 * Deep Presence Log Capture — Cloudflare Worker
 *
 * Captures metadata for EVERY request (cache HIT + MISS) at the CDN edge
 * and batches records for asynchronous forwarding to the log ingestion service.
 *
 * Design principles:
 *   - Fail-open: a Worker error must never degrade the client's site.
 *   - Batch, don't fire-per-request: accumulate in a module-level array,
 *     flush at BATCH_SIZE records or FLUSH_INTERVAL_MS elapsed.
 *   - ctx.waitUntil() for all log forwarding — the original response is
 *     returned to the visitor immediately.
 *   - API key stored as a Cloudflare Secret (env.DP_API_KEY), never plain text.
 */

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface Env {
  /** Ingest endpoint URL — set as a Worker variable (non-secret). */
  DP_INGEST_URL: string;
  /** API key — stored via `wrangler secret put DP_API_KEY`. */
  DP_API_KEY: string;
}

/** Cloudflare's `request.cf` object — subset of fields we use. */
interface CfProperties {
  country?: string;
  colo?: string;
  httpProtocol?: string;
  tlsVersion?: string;
  asn?: number;
  botManagement?: { score?: number };
}

/** A single log record captured at the edge (25 fields). */
interface LogRecord {
  timestamp: number;
  host: string;
  method: string;
  path: string;
  query_string: string;
  client_ip: string;
  user_agent: string;
  referer: string | null;
  status_code: number;
  response_bytes: number | null;
  response_time_ms: number;
  content_type: string | null;
  cf_ray: string;
  cf_country: string;
  cache_status: string;
  tls_version: string | null;
  http_version: string | null;
  cdn_bot_score: number | null;
  sec_fetch_site: string | null;
  sec_fetch_dest: string | null;
  sec_fetch_mode: string | null;
  accept_language: string | null;
  colo: string | null;
  asn: number | null;
}

// ---------------------------------------------------------------------------
// Batching configuration
// ---------------------------------------------------------------------------

const BATCH_SIZE = 100;
const MAX_BATCH_SIZE = 500; // Safety cap: drop oldest records if batch grows too large
const FLUSH_INTERVAL_MS = 10_000; // 10 seconds
const RETRY_DELAY_MS = 1_000; // 1 second before single retry

// Paths to exclude from capture (prevents ingest recursion)
const EXCLUDED_PATH_PREFIXES = ["/v1/logs/"];

// ---------------------------------------------------------------------------
// Module-level batch state (shared across requests within a Worker isolate)
// ---------------------------------------------------------------------------

let recordBatch: LogRecord[] = [];
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let flushInProgress = false;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Safely extract a string header, returning null when absent or empty.
 */
function headerOrNull(request: Request, name: string): string | null {
  const value = request.headers.get(name);
  return value || null;
}

/**
 * Safely extract the bot management score (Enterprise only).
 * Returns null on non-Enterprise plans or when unavailable.
 */
function getBotScore(cf: CfProperties | undefined): number | null {
  try {
    const score = cf?.botManagement?.score;
    return typeof score === "number" ? score : null;
  } catch {
    return null;
  }
}

/**
 * Parse response_bytes from Content-Length header.
 * Returns null when the header is missing or not a valid number.
 */
function parseResponseBytes(response: Response): number | null {
  const cl = response.headers.get("content-length");
  if (cl === null) return null;
  const parsed = parseInt(cl, 10);
  return Number.isNaN(parsed) ? null : parsed;
}

/**
 * Build a LogRecord from the inbound request, the origin/cache response,
 * and the measured fetch duration.
 */
function buildRecord(
  request: Request,
  response: Response,
  fetchDurationMs: number,
  requestTimestamp: number,
): LogRecord {
  const url = new URL(request.url);
  const cf = (request as unknown as { cf?: CfProperties }).cf;

  const queryRaw = url.search;
  const queryString = queryRaw.length > 1 ? queryRaw.slice(1) : "";

  return {
    timestamp: requestTimestamp,
    host: url.hostname,
    method: request.method,
    path: url.pathname,
    query_string: queryString,
    client_ip: request.headers.get("cf-connecting-ip") ?? "",
    user_agent: request.headers.get("user-agent") ?? "",
    referer: headerOrNull(request, "referer"),
    status_code: response.status,
    response_bytes: parseResponseBytes(response),
    response_time_ms: Math.round(fetchDurationMs),
    content_type: response.headers.get("content-type") || null,
    cf_ray: response.headers.get("cf-ray") ?? "",
    cf_country: cf?.country ?? request.headers.get("cf-ipcountry") ?? "",
    cache_status: response.headers.get("cf-cache-status") ?? "UNKNOWN",
    tls_version: cf?.tlsVersion ?? null,
    http_version: cf?.httpProtocol ?? null,
    cdn_bot_score: getBotScore(cf),
    sec_fetch_site: headerOrNull(request, "sec-fetch-site"),
    sec_fetch_dest: headerOrNull(request, "sec-fetch-dest"),
    sec_fetch_mode: headerOrNull(request, "sec-fetch-mode"),
    accept_language: headerOrNull(request, "accept-language"),
    colo: cf?.colo ?? null,
    asn: typeof cf?.asn === "number" ? cf.asn : null,
  };
}

/**
 * Send a batch of records to the ingestion service.
 * Returns true on success, false on failure.
 */
async function sendBatch(
  records: LogRecord[],
  env: Env,
): Promise<boolean> {
  try {
    const response = await fetch(env.DP_INGEST_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-API-Key": env.DP_API_KEY,
      },
      body: JSON.stringify(records),
    });
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * Flush the current batch. Retries once on failure then drops.
 *
 * This function is safe to call concurrently — it swaps the module-level
 * batch atomically (JS is single-threaded per isolate) and operates on
 * the captured snapshot.
 */
async function flushBatch(env: Env): Promise<void> {
  if (recordBatch.length === 0 || flushInProgress) {
    return;
  }

  flushInProgress = true;

  // Capture the current batch and reset the module-level array.
  const batch = recordBatch;
  recordBatch = [];

  // Cancel any pending timer — we are flushing now.
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }

  try {
    const success = await sendBatch(batch, env);

    if (!success) {
      // Single retry after a short delay.
      await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
      const retrySuccess = await sendBatch(batch, env);

      if (!retrySuccess) {
        console.error(
          `[deep-presence] Dropped batch of ${batch.length} records after retry failure`,
        );
      }
    }
  } catch (err) {
    console.error("[deep-presence] Unexpected error during flush:", err);
  } finally {
    flushInProgress = false;
  }
}

/**
 * Enqueue a record into the module-level batch.
 * Triggers a flush via ctx.waitUntil when threshold is reached.
 */
function enqueueRecord(record: LogRecord, env: Env, ctx: ExecutionContext): void {
  recordBatch.push(record);

  // Safety cap: if batch has grown too large (e.g. flush is stuck), drop oldest.
  if (recordBatch.length > MAX_BATCH_SIZE) {
    const dropped = recordBatch.length - MAX_BATCH_SIZE;
    recordBatch = recordBatch.slice(dropped);
    console.error(`[deep-presence] Dropped ${dropped} oldest records (batch cap exceeded)`);
  }

  // Flush immediately if we have reached the batch size threshold.
  if (recordBatch.length >= BATCH_SIZE) {
    ctx.waitUntil(flushBatch(env));
    return;
  }

  // Otherwise ensure a timer-based flush is scheduled.
  if (flushTimer === null) {
    flushTimer = setTimeout(() => {
      flushTimer = null;
      ctx.waitUntil(flushBatch(env));
    }, FLUSH_INTERVAL_MS);
  }
}

/**
 * Check if a request path should be excluded from capture.
 * Prevents ingest recursion when DP_INGEST_URL shares the Worker's domain.
 */
function isExcludedPath(pathname: string): boolean {
  for (const prefix of EXCLUDED_PATH_PREFIXES) {
    if (pathname.startsWith(prefix)) {
      return true;
    }
  }
  return false;
}

// ---------------------------------------------------------------------------
// Worker entry point
// ---------------------------------------------------------------------------

export default {
  async fetch(
    request: Request,
    env: Env,
    ctx: ExecutionContext,
  ): Promise<Response> {
    // -------------------------------------------------------------------
    // 1. Capture the request timestamp before anything else.
    // -------------------------------------------------------------------
    const requestTimestamp = Date.now();

    // -------------------------------------------------------------------
    // 2. Pass the request through to origin / cache FIRST.
    //    If anything goes wrong with log capture, the visitor still gets
    //    their response (fail-open).
    // -------------------------------------------------------------------
    const fetchStart = performance.now();
    let response: Response;
    try {
      response = await fetch(request);
    } catch (err) {
      // Origin fetch itself failed — nothing we can do. Re-throw so
      // Cloudflare returns its standard 502/523 page.
      throw err;
    }
    const fetchDurationMs = performance.now() - fetchStart;

    // -------------------------------------------------------------------
    // 3. Skip capture for excluded paths (ingest recursion prevention).
    // -------------------------------------------------------------------
    const url = new URL(request.url);
    if (isExcludedPath(url.pathname)) {
      return response;
    }

    // -------------------------------------------------------------------
    // 4. Capture log record and enqueue (non-blocking).
    //    Wrapped in try/catch so a bug in our capture logic can NEVER
    //    prevent the response from being returned.
    // -------------------------------------------------------------------
    try {
      const record = buildRecord(request, response, fetchDurationMs, requestTimestamp);
      enqueueRecord(record, env, ctx);
    } catch (err) {
      // Silently swallow — fail-open. Log for Worker tail debugging.
      console.error("[deep-presence] Failed to capture record:", err);
    }

    return response;
  },
};

// Export internals for testing
export {
  buildRecord,
  sendBatch,
  flushBatch,
  enqueueRecord,
  isExcludedPath,
  parseResponseBytes,
  getBotScore,
  headerOrNull,
  BATCH_SIZE,
  MAX_BATCH_SIZE,
  FLUSH_INTERVAL_MS,
  RETRY_DELAY_MS,
  EXCLUDED_PATH_PREFIXES,
};
export type { LogRecord, Env, CfProperties };
