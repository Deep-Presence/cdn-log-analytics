"""Start the Log Analytics Service.

Usage:
    python scripts/run_server.py
"""

from __future__ import annotations

import uvicorn

from core.config.settings import settings

if __name__ == "__main__":
    uvicorn.run(
        "api.app:create_app",
        factory=True,
        host=settings.service_host,
        port=settings.service_port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )
