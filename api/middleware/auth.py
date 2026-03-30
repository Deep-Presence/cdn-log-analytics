"""Authentication middleware — extracts and validates Bearer tokens.

Placeholder implementation: accepts any token and assigns a placeholder
client_id. Real validation against the monolith's auth endpoint is
implemented in core/auth/client_auth.py.
"""

from __future__ import annotations

import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response


class AuthMiddleware(BaseHTTPMiddleware):
    """Extract Bearer token and set request.state.client_id."""

    # Paths that skip authentication
    SKIP_PATHS = {"/health", "/readiness", "/docs", "/openapi.json", "/redoc"}

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in self.SKIP_PATHS:
            return await call_next(request)

        # Placeholder: set a default client_id.
        # Real auth validation is wired in Phase 1B.
        request.state.client_id = uuid.UUID("00000000-0000-0000-0000-000000000000")
        return await call_next(request)
