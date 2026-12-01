"""Auto-dispatch: detect the provider on a URL and route to the right solver."""

from __future__ import annotations

import requests

from . import detect as detection
from .models import ChallengeType, Detection, Provider, SolveOptions, SolveResult
from .solver import DEFAULT_UA, CloudflareSolver, _requests_proxy


def detect_url(url: str, options: SolveOptions | None = None) -> Detection:
    options = options or SolveOptions()
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "User-Agent": options.user_agent or DEFAULT_UA,
    }
    try:
        resp = requests.get(
            url,
            headers=headers,
            timeout=25,
            allow_redirects=True,
            proxies=_requests_proxy(options.proxy, url),
        )
        return detection.detect_any(resp.text, resp.status_code, dict(resp.headers))
    except requests.RequestException as exc:
        det = Detection(provider=Provider.UNKNOWN, type=ChallengeType.UNKNOWN)
        det.evidence.append(f"preflight error: {exc}")
        return det


def solve_target(
    url: str,
    options: SolveOptions | None = None,
    solver: str = "auto",
    kind: ChallengeType | None = None,
    sitekey: str | None = None,
    action: str | None = None,
) -> SolveResult:
    options = options or SolveOptions()
    solver = (solver or "auto").lower()

    if solver in ("cloudflare", "cf", "turnstile"):
        return CloudflareSolver(options).solve(url)
    if solver in ("recaptcha", "google", "g-recaptcha"):
        from .google import RecaptchaSolver

        return RecaptchaSolver(options).solve(url, sitekey=sitekey, action=action, kind=kind)
    if solver == "hcaptcha":
        from .hcaptcha import HcaptchaSolver

        return HcaptchaSolver(options).solve(url)

    det = detect_url(url, options)
    if det.is_recaptcha or det.provider is Provider.RECAPTCHA:
        from .google import RecaptchaSolver

        return RecaptchaSolver(options).solve(url, sitekey=sitekey, action=action, kind=kind)
    if det.is_hcaptcha or det.provider is Provider.HCAPTCHA:
        from .hcaptcha import HcaptchaSolver

        return HcaptchaSolver(options).solve(url)
    return CloudflareSolver(options).solve(url)
