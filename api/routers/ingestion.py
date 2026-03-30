"""CDN ingestion endpoints — one per CDN integration.

Each endpoint receives log payloads in the CDN's native format,
routes through the appropriate adapter, validates, and returns 202.
Enrichment happens asynchronously after acknowledgement.
"""

from __future__ import annotations

import uuid

import structlog
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from core.adapters.base import AdapterParseError
from core.adapters.vercel import VercelAdapter
from core.auth.hmac_verification import verify_vercel_signature
from core.config.settings import settings
from core.models.api_contracts import ErrorResponse, IngestResponse

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/v1/logs", tags=["ingestion"])


@router.post(
    "/cloudflare_worker",
    status_code=202,
    response_model=IngestResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def ingest_cloudflare_worker(
    request: Request,
    x_api_key: str = Header(..., alias="X-API-Key"),
) -> IngestResponse:
    """Receive batched records from a Cloudflare Worker.

    Payload format: JSON array of log record objects.
    Auth: X-API-Key header.
    """
    batch_id = uuid.uuid4()
    body = await request.body()

    logger.info(
        "cloudflare_worker_batch_received",
        batch_id=str(batch_id),
        body_size=len(body),
    )

    # TODO: Auth → Rate Limit → Parse (CloudflareWorkerAdapter) → Validate → Enqueue
    return IngestResponse(accepted=0, rejected=0, batch_id=batch_id)


@router.post(
    "/cloudflare_logpush",
    status_code=202,
    response_model=IngestResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def ingest_cloudflare_logpush(
    request: Request,
    header_x_api_key: str = Query(default="", alias="header_X-API-Key"),
) -> IngestResponse:
    """Receive Cloudflare Logpush NDJSON push (possibly gzip-compressed).

    Payload format: Newline-delimited JSON (NDJSON).
    Auth: API key in URL query parameter (Logpush convention).
    """
    batch_id = uuid.uuid4()
    body = await request.body()

    if not header_x_api_key:
        raise HTTPException(status_code=401, detail="invalid_api_key")

    logger.info(
        "cloudflare_logpush_batch_received",
        batch_id=str(batch_id),
        body_size=len(body),
    )

    # TODO: Auth → Rate Limit → Parse (CloudflareLogpushAdapter) → Validate → Enqueue
    return IngestResponse(accepted=0, rejected=0, batch_id=batch_id)


@router.post(
    "/vercel",
    status_code=202,
    response_model=IngestResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def ingest_vercel(
    request: Request,
    x_vercel_signature: str = Header(default="", alias="x-vercel-signature"),
) -> IngestResponse:
    """Receive Vercel Log Drain webhook payload.

    Payload format: Vercel Log Drain JSON array (or NDJSON) with nested
    ``proxy`` objects containing HTTP request metadata.
    Auth: HMAC-SHA1 signature verification via x-vercel-signature header.
    """
    batch_id = uuid.uuid4()
    body = await request.body()

    # --- Verification handshake (drain creation) ---
    # Vercel sends a verification request with empty body when a drain is
    # first created. Must respond with HTTP 200 (not 202) to confirm alive.
    # Guard: only for empty bodies — all non-empty bodies go through HMAC.
    if not body:
        logger.info("vercel_verification_handshake", batch_id=str(batch_id))
        return JSONResponse(
            status_code=200,
            content={"accepted": 0, "rejected": 0, "batch_id": str(batch_id)},
        )

    # --- HMAC signature verification ---
    if settings.vercel_webhook_secret:
        if not verify_vercel_signature(
            body, x_vercel_signature, settings.vercel_webhook_secret
        ):
            raise HTTPException(status_code=401, detail="invalid_signature")

    logger.info(
        "vercel_log_drain_received",
        batch_id=str(batch_id),
        body_size=len(body),
    )

    # --- Parse via adapter ---
    try:
        adapter = VercelAdapter()
        records = adapter.parse_payload(body, dict(request.headers))
    except AdapterParseError as exc:
        logger.warning(
            "vercel_parse_error",
            batch_id=str(batch_id),
            error=str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc))

    # Compute rejected count from input vs parsed output.
    # The adapter logs and skips individual record failures.
    try:
        import json as _json
        raw_payload = _json.loads(body)
        total_input = len(raw_payload) if isinstance(raw_payload, list) else 1
    except Exception:
        total_input = len(records)  # fallback: can't determine input count
    rejected = max(0, total_input - len(records))

    # TODO: Rate Limit → Validate → Enqueue for enrichment
    return IngestResponse(
        accepted=len(records), rejected=rejected, batch_id=batch_id
    )


@router.post(
    "/cloudfront",
    status_code=202,
    response_model=IngestResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def ingest_cloudfront(
    request: Request,
    x_api_key: str = Header(..., alias="X-API-Key"),
) -> IngestResponse:
    """Receive CloudFront + Kinesis Firehose delivery payload.

    Payload format: Firehose delivery JSON (contains base64-encoded records).
    Auth: API key in HTTP header.
    """
    batch_id = uuid.uuid4()
    body = await request.body()

    logger.info(
        "cloudfront_firehose_received",
        batch_id=str(batch_id),
        body_size=len(body),
    )

    # TODO: Auth → Rate Limit → Parse (CloudFrontAdapter) → Validate → Enqueue
    return IngestResponse(accepted=0, rejected=0, batch_id=batch_id)
