"""Development entrypoint: ``python -m radguard.run``.

Serves the API on 127.0.0.1:8000 and, when ``frontend/dist`` exists, the built
cockpit on the same origin (production-like).  The Vite dev server is separate.
"""
from __future__ import annotations

import os

import uvicorn

from .api import create_app

app = create_app()


def main() -> None:
    uvicorn.run(
        "radguard.run:app",
        host=os.environ.get("RADGUARD_HOST", "127.0.0.1"),
        port=int(os.environ.get("RADGUARD_PORT", "8000")),
        reload=os.environ.get("RADGUARD_RELOAD", "0") == "1",
        log_level=os.environ.get("RADGUARD_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
