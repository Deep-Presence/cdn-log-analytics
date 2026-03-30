"""Visitor classification enums and result types.

VisitorType defines the 9 categories every request is classified into.
IngestionSource tracks which CDN integration the log record came from.
ClassificationResult is the output of the classifier cascade.
"""

from __future__ import annotations

import enum

from pydantic import BaseModel


class VisitorType(enum.StrEnum):
    """Classified visitor category. Every request maps to exactly one."""

    AI_CRAWLER_TRAINING = "ai_crawler_training"
    AI_CRAWLER_RAG = "ai_crawler_rag"
    AI_CRAWLER_AGENTIC = "ai_crawler_agentic"
    SEARCH_ENGINE_CRAWLER = "search_engine_crawler"
    SOCIAL_CRAWLER = "social_crawler"
    SEO_TOOL_CRAWLER = "seo_tool_crawler"
    MONITORING_BOT = "monitoring_bot"
    HUMAN_USER = "human_user"
    UNKNOWN_BOT = "unknown_bot"


class IngestionSource(enum.StrEnum):
    """Which CDN integration the log record was ingested from."""

    CLOUDFLARE_WORKER = "cloudflare_worker"
    CLOUDFLARE_LOGPUSH = "cloudflare_logpush"
    VERCEL_LOG_DRAIN = "vercel_log_drain"
    CLOUDFRONT_FIREHOSE = "cloudfront_firehose"


class ClassificationResult(BaseModel):
    """Output of the classification cascade for a single record."""

    visitor_type: VisitorType = VisitorType.HUMAN_USER
    ai_platform: str | None = None
    bot_identifier: str | None = None
    ip_verified: bool | None = None
    signature_version: str | None = None
