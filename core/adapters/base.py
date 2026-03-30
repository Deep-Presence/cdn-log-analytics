"""CDN adapter protocol — defines the interface all CDN adapters implement.

Adapters are stateless pure functions. They accept a raw CDN payload and
return a list of unified log records. No enrichment, classification, or
storage logic.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from core.models.classification import IngestionSource
from core.models.unified_record import UnifiedLogRecord


@runtime_checkable
class CDNAdapter(Protocol):
    """Protocol for CDN-specific log adapters."""

    source: IngestionSource

    def parse_payload(self, raw_body: bytes, headers: dict[str, str]) -> list[UnifiedLogRecord]:
        """Parse a raw CDN payload into a list of unified log records.

        Args:
            raw_body: Raw HTTP request body bytes.
            headers: HTTP request headers (lowercase keys).

        Returns:
            List of normalised UnifiedLogRecord instances.

        Raises:
            AdapterParseError: If the payload cannot be parsed.
        """
        ...


class AdapterParseError(Exception):
    """Raised when a CDN adapter cannot parse the payload."""

    def __init__(self, message: str, raw_payload: bytes | None = None) -> None:
        super().__init__(message)
        self.raw_payload = raw_payload
