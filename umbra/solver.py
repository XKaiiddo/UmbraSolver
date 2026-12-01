"""Cloudflare solve orchestration: preflight -> browser -> verify.

No third-party solving services. Everything runs locally: a hardened browser
does the work, and the cookie/token is verified before it is reported.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import requests

from . import detect as detection
from .browser import BrowserSession
from .models import ChallengeType, Detection, Provider, SolveOptions, SolveResult
from .turnstile import dismiss_overlays, wait_for_clearance

log = logging.getLogger("umbra.cloudflare")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

REQUEST_HEADERS = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

CHALLENGE_COOKIES = ("cf_clearance", "cf_chl_rc_i", "cf_chl_rc_ni", "__cf_bm")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def _requests_proxy(proxy: dict[str, str] | None,
                    url: str | None = None) -> dict[str, str] | None:
    if not proxy:
        return None
    if url:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
        if host in LOCAL_HOSTS or host.endswith(".localhost"):
            return None  # never send local demo/test traffic through a proxy
    server = proxy.get("server")
    if not server:
        return None
    if not server.startswith(("http://", "https://")):
        server = "http://" + server
    user = proxy.get("username")
    pwd = proxy.get("password")
    if user and pwd:
        scheme, rest = server.split("://", 1)
        return {"http": f"{scheme}://{user}:{pwd}@{rest}", "https": f"{scheme}://{user}:{pwd}@{rest}"}
    return {"http": server, "https": server}


class CloudflareSolver:
    def __init__(self, options: SolveOptions | None = None):
        self.options = options or SolveOptions()

    # ------------------------------------------------------------- preflight
    def preflight(self, url: str, user_agent: str | None = None) -> Detection:
        headers = {
            **REQUEST_HEADERS,
            "User-Agent": user_agent or self.options.user_agent or DEFAULT_UA,
        }
        try:
            resp = requests.get(
                url,
                headers=headers,
                proxies=_requests_proxy(self.options.proxy, url),
                timeout=25,
                allow_redirects=True,
                verify=not self.options.ignore_https_errors,
            )
            return detection.detect_cloudflare(resp.text, resp.status_code, dict(resp.headers))
        except requests.RequestException as exc:
            det = Detection(provider=Provider.CLOUDFLARE)
            det.evidence.append(f"preflight error: {exc}")
            det.type = ChallengeType.UNKNOWN
            return det

    def detect(self, url: str) -> Detection:
        return self.preflight(url)

    # ------------------------------------------------------------- verify
    def verify(self, url: str, cookies: dict[str, str], user_agent: str | None = None) -> tuple[bool, int | None, Detection]:
        session = requests.Session()
        session.cookies.update(cookies)
        headers = {
            **REQUEST_HEADERS,
            "User-Agent": user_agent or self.options.user_agent or DEFAULT_UA,
        }
        try:
            resp = session.get(
                url,
                headers=headers,
                proxies=_requests_proxy(self.options.proxy, url),
                timeout=25,
                allow_redirects=True,
                verify=not self.options.ignore_https_errors,
            )
        except requests.RequestException as exc:
            det = Detection(provider=Provider.CLOUDFLARE)
            det.evidence.append(f"verify error: {exc}")
            return False, None, det
        det = detection.detect_cloudflare(resp.text, resp.status_code, dict(resp.headers))
        return resp.status_code < 400 and not det.blocks_access, resp.status_code, det

    # ------------------------------------------------------------- solve
    def solve(self, url: str) -> SolveResult:
        started = time.time()
        result = SolveResult(url=url, provider=Provider.CLOUDFLARE, solver="cloudflare",
                             user_agent=self.options.user_agent or DEFAULT_UA)

        det = self.preflight(url, result.user_agent)
        result.challenge = det
        result.status = det.status
        result.detect_ms = (time.time() - started) * 1000

        if not det.blocks_access and not det.is_turnstile:
            result.success = True
            result.method = "none"
            result.verified = True
            result.elapsed = time.time() - started
            result.solve_ms = 0.0
            result.solved_at = now_iso()
            return result

        if det.blocked:
            result.error = "blocked (1020/1015): IP-level denial. Rotate the IP."
            result.elapsed = time.time() - started
            return result

        ok = self._solve_browser(url, result, det)
        result.elapsed = time.time() - started
        if ok:
            result.solved_at = now_iso()
        return result

    def _solve_browser(self, url: str, result: SolveResult, det: Detection) -> bool:
        result.method = "browser"
        solve_started = time.time()
        session = BrowserSession(self.options)
        try:
            session.start()
            page = session.new_page()
            resp = page.goto(url, wait_until="domcontentloaded",
                             timeout=int(self.options.timeout * 1000))
            status = resp.status if resp is not None else None
            headers = {k.lower(): v for k, v in resp.headers.items()} if resp is not None else {}
            live = detection.detect_page(page, status, headers)
            result.challenge = live
            result.status = live.status

            if live.blocked:
                result.error = "blocked by Cloudflare (1020) in browser path"
                return False

            try:
                result.user_agent = page.evaluate("() => navigator.userAgent")
            except Exception:
                pass

            if live.is_turnstile:
                dismiss_overlays(page)
                token, cleared = wait_for_clearance(
                    page,
                    timeout=self.options.timeout,
                    click_limit=self.options.interactive_clicks,
                )
                result.token = token
                if token:
                    result.token_type = "turnstile"
                if not token and not cleared:
                    result.error = "turnstile widget present but produced no token"
                    return False
            elif live.challenged:
                self._wait_for_navigation(page, self.options.timeout)

            cookies = {
                c["name"]: c["value"]
                for c in session.cookies()
                if "cloudflare" in (c.get("domain") or "") or c["name"] in CHALLENGE_COOKIES
            }
            result.cookies = cookies

            if "cf_clearance" not in cookies:
                if result.token:
                    result.success = True
                    result.token_type = "turnstile"
                    result.verified = False
                    result.solve_ms = (time.time() - solve_started) * 1000
                    return True
                if not live.blocks_access and live.type is ChallengeType.NONE:
                    result.success = True
                    result.verified = True
                    result.solve_ms = (time.time() - solve_started) * 1000
                    return True
                result.error = "no cf_clearance after browser solve"
                return False

            result.token = result.token or cookies["cf_clearance"]
            result.token_type = "cf_clearance"
            result.verified = False
            result.solve_ms = (time.time() - solve_started) * 1000

            if not self.options.verify:
                result.success = True
                return True

            ok, verify_status, _ = self.verify(url, cookies, result.user_agent)
            result.verify_status = verify_status
            result.verified = ok
            if ok:
                result.success = True
                result.status = verify_status
                return True
            result.error = f"cf_clearance issued but verification failed (status {verify_status})"
            return False
        except Exception as exc:
            result.error = f"browser solve error: {exc}"
            return False
        finally:
            if not self.options.keep_open:
                session.close()

    def _wait_for_navigation(self, page, timeout: float) -> None:
        deadline = time.time() + timeout
        start_url = page.url
        while time.time() < deadline:
            try:
                if page.url != start_url and "/cdn-cgi/challenge-platform/" not in page.url:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                    return
                title = (page.title() or "").lower()
                if "just a moment" not in title and "attention required" not in title:
                    return
            except Exception:
                pass
            time.sleep(0.5)

    # ------------------------------------------------------------- reuse
    def solve_with_cookies(self, url: str, cookies: dict[str, str], user_agent: str) -> SolveResult:
        started = time.time()
        result = SolveResult(url=url, provider=Provider.CLOUDFLARE, solver="cloudflare",
                             user_agent=user_agent, cookies=dict(cookies), method="reuse")
        ok, status, det = self.verify(url, cookies, user_agent)
        result.success = ok
        result.verified = ok
        result.verify_status = status
        result.status = status
        result.challenge = det
        result.elapsed = time.time() - started
        result.solved_at = now_iso() if ok else None
        if not ok:
            result.error = f"reused cookie rejected (status {status}, {det.type.value})"
        return result


def solve(url: str, options: SolveOptions | None = None) -> SolveResult:
    return CloudflareSolver(options).solve(url)
