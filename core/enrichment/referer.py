"""Referer AI platform detection — hash set lookup, ~1 microsecond.

Checks if the referer domain matches a known AI platform
(chatgpt.com, perplexity.ai, claude.ai, gemini.google.com, etc.).
Sets referer_is_ai and referer_ai_platform fields.
"""

from __future__ import annotations

# Known AI platform referer domains → normalised platform name
AI_REFERER_DOMAINS: dict[str, str] = {
    "chatgpt.com": "openai",
    "chat.openai.com": "openai",
    "perplexity.ai": "perplexity",
    "claude.ai": "anthropic",
    "gemini.google.com": "google",
    "copilot.microsoft.com": "microsoft",
    "you.com": "you",
    "phind.com": "phind",
}


def detect_ai_referer(referer: str | None) -> tuple[bool, str | None]:
    """Detect if a referer URL is from an AI platform.

    Args:
        referer: Raw HTTP Referer header value, or None.

    Returns:
        Tuple of (referer_is_ai, referer_ai_platform).
        referer_ai_platform is None if referer is not from an AI platform.
    """
    raise NotImplementedError
