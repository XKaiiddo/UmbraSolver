"""Uvicorn runner for the Umbra API."""

from __future__ import annotations

import os

import uvicorn


def run(host: str | None = None, port: int | None = None, reload: bool = False) -> None:
    uvicorn.run(
        "umbra.api:app",
        host=host or os.environ.get("UMBRA_HOST", "127.0.0.1"),
        port=port or int(os.environ.get("UMBRA_PORT", "8787")),
        reload=reload,
        log_level=os.environ.get("UMBRA_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    run()
