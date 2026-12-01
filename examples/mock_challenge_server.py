#!/usr/bin/env python3
"""Local Cloudflare-shaped challenge server for deterministic solver testing.

Serves a 'Just a moment' interstitial that sets a cf_clearance cookie and
redirects to the real page, mimicking a JS/managed challenge round trip.

    python examples/mock_challenge_server.py --port 8899
    umbra-solver cloudflare http://127.0.0.1:8899/ --method browser
"""

from __future__ import annotations

import argparse
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLEARANCE = "mock_" + uuid.uuid4().hex

CHALLENGE = """<!DOCTYPE html>
<html lang="en-US"><head><title>Just a moment...</title>
<script>
  window._cf_chl_opt = {{ cType: 'jsch_solve', cRay: '{ray}', cZone: '127.0.0.1' }};
  setTimeout(function () {{
    document.cookie = 'cf_clearance={clearance}; path=/; max-age=3600';
    location.replace('/');
  }}, 1200);
</script></head>
<body><div id="challenge-stage"><h1>Checking your browser before accessing the site.</h1>
<noscript>Enable JavaScript and cookies to continue</noscript></div></body></html>
"""

CONTENT = """<!DOCTYPE html>
<html lang="en-US"><head><title>Mock protected page</title></head>
<body><h1>Access granted</h1><p>cf_clearance accepted.</p></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "cloudflare"
    sys_version = ""

    def _send(self, status: int, body: str, headers: dict[str, str] | None = None) -> None:
        payload = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Server", "cloudflare")
        self.send_header("cf-ray", f"{int(time.time()):016x}-MOCK")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        cookie = self.headers.get("Cookie", "")
        if f"cf_clearance={CLEARANCE}" in cookie:
            self._send(200, CONTENT)
            return
        ray = f"{int(time.time()):016x}"
        self._send(
            403,
            CHALLENGE.format(ray=ray, clearance=CLEARANCE),
            {"cf-mitigated": "challenge", "Set-Cookie": f"__cf_bm=mock; Path=/; HttpOnly"},
        )

    def log_message(self, fmt: str, *args) -> None:
        print(f"[mock] {self.address_string()} {fmt % args}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    print(f"mock challenge server on http://{args.host}:{args.port} (clearance={CLEARANCE})")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
