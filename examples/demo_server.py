#!/usr/bin/env python3
"""Local reCAPTCHA / hCaptcha demo pages for end-to-end tests.

Google's public test sitekey always issues a token and never shows an image
grid, which makes this the reliable way to exercise the v2 / invisible / v3 code
paths without touching a third party.

    python examples/demo_server.py --port 8899
    umbra-solver recaptcha http://127.0.0.1:8899/invisible --sitekey 6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI

The v3 page needs a real v3 key to return a token; the test key is v2-only, so
use the public appspot demo for v3 instead. /submit echoes whatever token the
browser produced.
"""

from __future__ import annotations

import argparse
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

TEST_KEY = "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"

PAGES = {
    "/": """<!doctype html><meta charset="utf-8"><title>Umbra demo</title>
<h1>Umbra local captcha demos</h1>
<ul>
  <li><a href="/v2">reCAPTCHA v2 checkbox</a></li>
  <li><a href="/invisible">reCAPTCHA v2 invisible</a></li>
  <li><a href="/hcaptcha">hCaptcha</a></li>
</ul>""",
    "/v2": f"""<!doctype html><meta charset="utf-8"><title>v2 checkbox</title>
<form action="/submit" method="post">
  <div class="g-recaptcha" data-sitekey="{TEST_KEY}" data-callback="onToken"></div>
  <button type="submit">Submit</button>
</form>
<script src="https://www.google.com/recaptcha/api.js" async defer></script>""",
    "/invisible": f"""<!doctype html><meta charset="utf-8"><title>v2 invisible</title>
<form id="f" action="/submit" method="post">
  <div class="g-recaptcha"
       data-sitekey="{TEST_KEY}"
       data-size="invisible"
       data-callback="onToken"
       data-badge="inline"></div>
  <button type="submit">Submit</button>
</form>
<script src="https://www.google.com/recaptcha/api.js" async defer></script>
<script>
function onToken(t) {{
  var i = document.getElementById('tok');
  if (!i) {{ i = document.createElement('input'); i.id='tok'; i.name='token'; document.getElementById('f').appendChild(i); }}
  i.value = t;
}}
</script>""",
    "/hcaptcha": """<!doctype html><meta charset="utf-8"><title>hCaptcha</title>
<form action="/submit" method="post">
  <div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>
  <button type="submit">Submit</button>
</form>
<script src="https://js.hcaptcha.com/1/api.js" async defer></script>""",
    "/hcaptcha-invisible": """<!doctype html><meta charset="utf-8"><title>hCaptcha invisible</title>
<form id="f" action="/submit" method="post">
  <div class="h-captcha"
       data-sitekey="10000000-ffff-ffff-ffff-000000000001"
       data-size="invisible"
       data-callback="onToken"></div>
  <button type="submit">Submit</button>
</form>
<script src="https://js.hcaptcha.com/1/api.js" async defer></script>
<script>
function onToken(t) {
  var i = document.getElementById('tok');
  if (!i) { i = document.createElement('input'); i.id='tok'; i.name='h-captcha-response'; document.getElementById('f').appendChild(i); }
  i.value = t;
}
</script>""",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: D401 - quiet server
        print("[demo] " + fmt % args)

    def _send(self, body: str, status: int = 200,
              ctype: str = "text/html; charset=utf-8") -> None:
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        page = PAGES.get(path)
        if page is None:
            self._send("<h1>404</h1>", 404)
            return
        self._send(page)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace")
        form = parse_qs(body)
        token = (form.get("token") or form.get("g-recaptcha-response")
                 or form.get("h-captcha-response") or [""])[0]
        self._send(
            "<!doctype html><meta charset=utf-8><title>token</title>"
            f"<h1>received token</h1><p>length={len(token)}</p>"
            f"<textarea id=token rows=8 cols=80>{html.escape(token)}</textarea>"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8899)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"demo server on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
