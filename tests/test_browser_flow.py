"""End-to-end browser test against the local mock challenge server.

Skipped by default because it needs a browser. Enable with:

    RUN_BROWSER_TESTS=1 pytest tests/test_browser_flow.py -q
"""

from __future__ import annotations

import os
import threading
from http.server import ThreadingHTTPServer

import pytest

from umbra.models import SolveOptions
from umbra.solver import CloudflareSolver
from examples.mock_challenge_server import Handler

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_BROWSER_TESTS") != "1",
    reason="needs a browser; set RUN_BROWSER_TESTS=1",
)


@pytest.fixture()
def mock_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_js_challenge_cleared_and_verified(mock_server, tmp_path):
    opts = SolveOptions(
        headless=True,
        engine="auto",
        timeout=25,
        profile_dir=str(tmp_path / "profile"),
    )
    result = CloudflareSolver(opts).solve(f"{mock_server}/")

    assert result.success, result.error
    assert "cf_clearance" in result.cookies
    assert result.status == 200


def test_cookie_jar_reuse(mock_server, tmp_path):
    opts = SolveOptions(
        headless=True,
        timeout=25,
        profile_dir=str(tmp_path / "profile2"),
    )
    solver = CloudflareSolver(opts)
    first = solver.solve(f"{mock_server}/")
    assert first.success, first.error

    reused = solver.solve_with_cookies(f"{mock_server}/", first.cookies, first.user_agent or "")
    assert reused.success
    assert reused.method == "reuse"
