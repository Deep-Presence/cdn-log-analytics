"""Bot signature registry — versioned, hot-reloadable.

Loads bot signatures from YAML files in core/classification/signatures/.
Reloads on a 60-second polling interval without service restart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class BotSignature:
    """A single bot signature entry from the registry."""

    id: str = ""
    name: str = ""
    visitor_type: str = "unknown_bot"
    ai_platform: str | None = None
    ua_patterns: list[str] = field(default_factory=list)
    rdns_suffixes: list[str] = field(default_factory=list)
    ip_ranges: list[str] = field(default_factory=list)


class SignatureRegistry:
    """Manages the bot signature registry with hot-reloading."""

    def __init__(self, signatures_dir: Path) -> None:
        self._signatures_dir = signatures_dir
        self._signatures: list[BotSignature] = []
        self._version: str = ""

    def load(self) -> None:
        """Load all signature YAML files from the signatures directory."""
        raise NotImplementedError

    def reload(self) -> None:
        """Hot-reload signatures if any YAML file has changed."""
        raise NotImplementedError

    def match(self, user_agent: str) -> BotSignature | None:
        """Match a user agent string against the signature registry.

        Returns the first matching BotSignature, or None if no match.
        """
        raise NotImplementedError

    @property
    def signatures(self) -> list[BotSignature]:
        """All loaded signatures."""
        return self._signatures

    @property
    def version(self) -> str:
        """Current registry version."""
        return self._version
