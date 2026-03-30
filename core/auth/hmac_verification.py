"""HMAC signature verification for webhook-based CDN integrations.

Vercel Log Drains sign payloads with HMAC-SHA1 using the drain's
webhook secret. This module provides a stateless verification utility.
"""

from __future__ import annotations

import hashlib
import hmac as _hmac

import structlog

logger = structlog.get_logger(__name__)


class HMACVerificationError(Exception):
    """Raised when HMAC verification cannot proceed due to configuration error."""


def verify_vercel_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str | None,
) -> bool:
    """Verify the HMAC-SHA1 signature from Vercel's x-vercel-signature header.

    Args:
        raw_body: The raw request body bytes (must be exact bytes, pre-decode).
        signature_header: The value of the x-vercel-signature header.
        secret: The webhook secret configured when creating the Log Drain.

    Returns:
        True if the signature is valid, False otherwise.
        Returns False for missing/empty/malformed signature headers.

    Raises:
        HMACVerificationError: If the secret is missing or empty
            (configuration error, not a request-level issue).
    """
    if not secret:
        raise HMACVerificationError(
            "Vercel webhook secret is not configured"
        )

    if not signature_header or not isinstance(signature_header, str):
        logger.warning("vercel_hmac_missing_signature")
        return False

    signature_header = signature_header.strip()
    if not signature_header:
        logger.warning("vercel_hmac_empty_signature")
        return False

    expected = _hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha1,
    ).hexdigest()

    is_valid = _hmac.compare_digest(expected, signature_header)

    if not is_valid:
        logger.warning("vercel_hmac_signature_mismatch")

    return is_valid
