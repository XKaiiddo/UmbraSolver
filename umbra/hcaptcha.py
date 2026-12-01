"""hCaptcha solver: browser-trust checkbox pass, local only.

hCaptcha image challenges have no audio path. A trusted browser + clean IP
passes the checkbox silently; if the image grid appears, this returns a clear
failure rather than pretending. Extensible: plug a local vision model into
``image_solver`` when one is available.
"""

from __future__ import annotations

import time
from dataclasses import replace

from . import detect as detection
from .browser import BrowserSession
from .models import ChallengeType, Detection, Provider, SolveOptions, SolveResult
from .solver import DEFAULT_UA, now_iso

IFRAME_SEL = 'iframe[src*="hcaptcha.com"]'

# A blocked IP gets "Please try again." inside the widget; no amount of waiting
# will produce a token, so report it in seconds instead of the full timeout.
RATE_LIMIT_HINTS = (
    "please try again",
    "rate limit",
    "something went wrong",
    "network error",
)
TOKEN_JS = """
() => {
  const el = document.querySelector(
    'textarea[name="h-captcha-response"], textarea[name="g-recaptcha-response"], #h-captcha-response'
  );
  if (el && el.value) return el.value;
  if (window.hcaptcha && window.hcaptcha.getResponse) {
    const v = window.hcaptcha.getResponse();
    return v || null;
  }
  return null;
}
"""


class HcaptchaSolver:
    def __init__(self, options: SolveOptions | None = None, image_solver=None):
        self.options = options or SolveOptions()
        self.image_solver = image_solver

    def detect(self, url: str) -> Detection:
        import requests

        from .solver import _requests_proxy

        headers = {"User-Agent": self.options.user_agent or DEFAULT_UA}
        try:
            resp = requests.get(url, headers=headers, timeout=25,
                                proxies=_requests_proxy(self.options.proxy, url))
            return detection.detect_hcaptcha(resp.text, resp.status_code)
        except Exception as exc:
            det = Detection(provider=Provider.HCAPTCHA)
            det.type = ChallengeType.UNKNOWN
            det.evidence.append(f"preflight error: {exc}")
            return det

    def solve(self, url: str) -> SolveResult:
        started = time.time()
        result = SolveResult(url=url, provider=Provider.HCAPTCHA, solver="hcaptcha",
                             user_agent=self.options.user_agent or DEFAULT_UA)
        session_options = (
            replace(self.options, engine="playwright")
            if self.options.engine in ("auto", "patchright")
            else self.options
        )
        session = BrowserSession(session_options)
        try:
            session.start()
            page = session.new_page()
            resp = page.goto(url, wait_until="domcontentloaded",
                             timeout=int(self.options.timeout * 1000))
            status = resp.status if resp is not None else None
            headers = {k.lower(): v for k, v in resp.headers.items()} if resp is not None else {}
            live = detection.detect_page(page, status, headers)
            if not live.is_hcaptcha:
                # Pages can embed reCAPTCHA badges too; ask the HTML directly
                # whether an hCaptcha widget exists before giving up.
                try:
                    hcap = detection.detect_hcaptcha(page.content(), status)
                except Exception:
                    hcap = None
                if hcap is not None and hcap.is_hcaptcha:
                    live = hcap
            result.challenge = live
            result.status = live.status
            try:
                result.user_agent = page.evaluate("() => navigator.userAgent")
            except Exception:
                pass

            if not live.is_hcaptcha:
                result.error = "no hCaptcha widget found"
                return result

            token = self._read(page)
            if not token:
                ready = self._wait_ready(page)
                if not ready:
                    result.error = (
                        "hCaptcha widget did not render (iframe stayed hidden); "
                        "the page may be blocked for this IP or the widget was lazy-loaded"
                    )
                    result.solve_ms = (time.time() - started) * 1000
                    result.elapsed = time.time() - started
                    return result
                if live.type is ChallengeType.HCAPTCHA_INVISIBLE:
                    try:
                        page.evaluate("() => window.hcaptcha && window.hcaptcha.execute()")
                    except Exception:
                        pass
                else:
                    self._click(page)
                token = self._wait(page, 8)
                if not token:
                    blocked = self._blocked_error(page)
                    if blocked:
                        result.error = blocked
                        result.solve_ms = (time.time() - started) * 1000
                        result.elapsed = time.time() - started
                        return result
                    # Retry once: the first click may beat the async widget.
                    self._click(page)
                    token = self._wait(page, min(float(self.options.timeout), 12.0))

            if not token:
                blocked = self._blocked_error(page)
                if blocked:
                    result.error = blocked
                    result.solve_ms = (time.time() - started) * 1000
                    result.elapsed = time.time() - started
                    return result

            if not token and self._has_challenge(page):
                if self.image_solver is None:
                    result.error = (
                        "image challenge shown; no local vision model configured "
                        "(browser-trust pass only)"
                    )
                else:
                    result.error = "image challenge: local model did not return a solution"
            elif not token:
                result.error = (
                    "hCaptcha token not produced: the widget stayed closed or asked for "
                    "an image challenge (no local vision model configured)"
                )

            result.token = token
            result.token_type = "hcaptcha"
            result.method = "browser"
            result.success = bool(token)
            result.verified = None
            if token:
                result.solved_at = now_iso()
            result.solve_ms = (time.time() - started) * 1000
            result.elapsed = time.time() - started
            return result
        except Exception as exc:
            result.error = f"hcaptcha solve error: {exc}"
            result.elapsed = time.time() - started
            return result
        finally:
            if not self.options.keep_open:
                session.close()

    def _wait_ready(self, page, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                frames = page.locator(IFRAME_SEL)
                if frames.count() > 0 and frames.first.is_visible():
                    time.sleep(0.6)
                    return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    def _read(self, page) -> str | None:
        try:
            return page.evaluate(TOKEN_JS) or None
        except Exception:
            return None

    def _wait(self, page, timeout: float) -> str | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            token = self._read(page)
            if token:
                return token
            time.sleep(0.4)
        return None

    def _click(self, page) -> None:
        try:
            frames = page.locator(IFRAME_SEL)
            for i in range(frames.count()):
                try:
                    frame = frames.nth(i).content_frame()
                except Exception:
                    continue
                if frame is None:
                    continue
                for sel in ("#checkbox", ".checkbox", "div[role=checkbox]"):
                    try:
                        loc = frame.locator(sel)
                        if loc.count() > 0 and loc.first.is_visible():
                            loc.first.click(timeout=3000)
                            return
                    except Exception:
                        continue
        except Exception:
            pass
        try:
            page.locator(IFRAME_SEL).first.click(position={"x": 26, "y": 26}, timeout=3000)
        except Exception:
            pass

    def _widget_text(self, page) -> str:
        """Text of the visible hCaptcha frames (checkbox + challenge)."""
        chunks: list[str] = []
        try:
            frames = page.locator(IFRAME_SEL)
            for i in range(frames.count()):
                try:
                    if not frames.nth(i).is_visible():
                        continue
                    frame = frames.nth(i).content_frame()
                    if frame is None:
                        continue
                    chunks.append(frame.locator("body").inner_text(timeout=1500))
                except Exception:
                    continue
        except Exception:
            pass
        return " ".join(chunks).lower()

    def _blocked_error(self, page) -> str | None:
        text = self._widget_text(page)
        if any(hint in text for hint in RATE_LIMIT_HINTS):
            return (
                "hcaptcha_rate_limited: hCaptcha refused this IP "
                "('Please try again.'). No token can be issued from this "
                "egress; use a residential IP or a different proxy."
            )
        if self._has_challenge(page):
            return (
                "image challenge shown; no local vision model configured "
                "(browser-trust pass only)"
            )
        return None

    def _has_challenge(self, page) -> bool:
        """hCaptcha keeps a hidden challenge iframe around; only a visible one counts."""
        try:
            frames = page.locator(IFRAME_SEL)
            visible = 0
            for i in range(frames.count()):
                try:
                    if frames.nth(i).is_visible():
                        visible += 1
                except Exception:
                    continue
            return visible > 1
        except Exception:
            return False
