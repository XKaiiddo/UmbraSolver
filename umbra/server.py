"""Uvicorn runner for the Umbra API."""

from __future__ import annotations

import os

import uvicorn


def run(host: str | None = None, port: int | None = None, reload: bool = False) -> None:
    # Railway / Render / Fly inject PORT and expect a 0.0.0.0 bind.
    env_port = os.environ.get("UMBRA_PORT") or os.environ.get("PORT")
    default_host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    uvicorn.run(
        "umbra.api:app",
        host=host or os.environ.get("UMBRA_HOST") or default_host,
        port=port or int(env_port or "8787"),
        reload=reload,
        log_level=os.environ.get("UMBRA_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    run()
