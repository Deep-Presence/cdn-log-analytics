"""Middleware to decompress gzip-encoded request bodies.

Cloudflare Logpush sends gzip-compressed NDJSON payloads with
Content-Encoding: gzip. FastAPI does not natively decompress
request bodies, so this middleware handles it.
"""

from __future__ import annotations

import gzip

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class GZipRequestMiddleware:
    """Decompress gzip-encoded request bodies before they reach route handlers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        content_encoding = headers.get(b"content-encoding", b"").decode("latin-1").lower()

        if content_encoding != "gzip":
            await self.app(scope, receive, send)
            return

        body_chunks: list[bytes] = []
        body_complete = False

        async def receive_decompressed() -> Message:
            nonlocal body_chunks, body_complete

            if body_complete:
                return {"type": "http.disconnect"}

            while True:
                message = await receive()
                if message["type"] == "http.request":
                    body_chunks.append(message.get("body", b""))
                    if not message.get("more_body", False):
                        body_complete = True
                        compressed = b"".join(body_chunks)
                        try:
                            decompressed = gzip.decompress(compressed)
                        except (gzip.BadGzipFile, OSError):
                            decompressed = compressed
                        return {
                            "type": "http.request",
                            "body": decompressed,
                            "more_body": False,
                        }
                elif message["type"] == "http.disconnect":
                    return message

        # Remove content-encoding header so FastAPI doesn't see it
        filtered_headers = [
            (k, v)
            for k, v in scope.get("headers", [])
            if k.lower() != b"content-encoding"
        ]
        # Update content-length since decompressed body size differs
        scope_copy = dict(scope)
        scope_copy["headers"] = filtered_headers

        await self.app(scope_copy, receive_decompressed, send)
