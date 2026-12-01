"""Provider-agnostic challenge classification.

Order of precedence: Cloudflare, then Google reCAPTCHA, then hCaptcha.
Every classification keeps its evidence so a wrong guess is debuggable.
"""

from __future__ import annotations

import re

from .models import ChallengeType, Detection, Provider

# ---------------------------------------------------------------- Cloudflare
SITEKEY_RE = re.compile(r"0x4[A-Za-z0-9_-]{8,}")
CTYPE_RE = re.compile(r"""cType\s*[:=]\s*["']([^"']+)["']""")
ACTION_RE = re.compile(r"""cAction\s*[:=]\s*["']([^"']+)["']""")
CDATA_RE = re.compile(r"""cData\s*[:=]\s*["']([^"']*)["']""")
RAY_RE = re.compile(r"""cRay\s*[:=]\s*["']([0-9a-zA-Z]+)["']""")

SITEKEY_ATTRS = (
    re.compile(r"""data-sitekey\s*=\s*["']([^"']+)["']""", re.I),
    re.compile(r"""["']sitekey["']\s*:\s*["']([^"']+)["']""", re.I),
    re.compile(r"""[?&]render=([0-9A-Za-z_-]+)"""),
)

TURNSTILE_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com/turnstile",
    "turnstile/v0/api.js",
    "cf-turnstile-response",
)
JS_CHALLENGE_MARKERS = (
    "/cdn-cgi/challenge-platform/",
    "cf_chl_opt",
    "__cf_chl_",
    "chl_page",
)
BLOCK_MARKERS = (
    "attention required!",
    "access denied",
    "you have been blocked",
    "error 1020",
    "error code 1020",
)
INTERSTITIAL_MARKERS = (
    "just a moment",
    "checking your browser",
    "verify you are human",
    "verifying you are human",
    "enable javascript and cookies to continue",
)

# ---------------------------------------------------------------- Google
RECAPTCHA_MARKERS = (
    "/recaptcha/api.js",
    "/recaptcha/enterprise.js",
    "g-recaptcha",
    "grecaptcha",
    "www.google.com/recaptcha",
    "recaptcha/api2/anchor",
)
RECAPTCHA_SITEKEY_RE = re.compile(r"""6L[a-zA-Z0-9_-]{30,}""")

# ---------------------------------------------------------------- hCaptcha
HCAPTCHA_MARKERS = (
    "h-captcha",
    "hcaptcha.com/1/api.js",
    "hcaptcha-response",
    "hcaptcha.render",
)
HCAPTCHA_SITEKEY_RE = re.compile(
    r"""[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"""
)


def _has(markers: tuple[str, ...], haystack: str) -> str | None:
    for m in markers:
        if m in haystack:
            return m
    return None


def find_sitekey(html: str) -> str | None:
    for rx in SITEKEY_ATTRS:
        m = rx.search(html)
        if m:
            key = m.group(1)
            if key.startswith("0x") or len(key) >= 20:
                return key
    m = SITEKEY_RE.search(html)
    return m.group(0) if m else None


def classify_ctype(ctype: str | None) -> ChallengeType | None:
    if not ctype:
        return None
    table = {
        "jsch_solve": ChallengeType.CF_JS_CHALLENGE,
        "block": ChallengeType.CF_BLOCK,
        "interactive": ChallengeType.CF_TURNSTILE_INTERACTIVE,
        "non-interactive": ChallengeType.CF_TURNSTILE_NON_INTERACTIVE,
        "managed": ChallengeType.CF_TURNSTILE_MANAGED,
    }
    return table.get(ctype.strip().lower())


def detect_cloudflare(
    html: str,
    status: int | None = None,
    headers: dict[str, str] | None = None,
) -> Detection:
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    body = html or ""
    lowered = body.lower()
    det = Detection(provider=Provider.CLOUDFLARE, status=status)
    det.server = headers.get("server")
    det.cf_mitigated = headers.get("cf-mitigated")
    det.is_cloudflare = (
        "cloudflare" in (det.server or "").lower()
        or bool(det.cf_mitigated)
        or "/cdn-cgi/" in lowered
        or "cf_chl_opt" in lowered
    )

    if det.cf_mitigated:
        det.evidence.append(f"header cf-mitigated={det.cf_mitigated}")
        det.confidence = 0.9

    m = CTYPE_RE.search(body)
    det.ctype = m.group(1).strip().lower() if m else None
    if det.ctype:
        det.evidence.append(f"_cf_chl_opt cType={det.ctype}")
        det.confidence = max(det.confidence, 0.92)

    m = RAY_RE.search(body)
    det.ray = m.group(1) if m else headers.get("cf-ray")
    m = ACTION_RE.search(body)
    det.action = m.group(1) if m else None
    m = CDATA_RE.search(body)
    det.cdata = m.group(1) if m else None
    key = find_sitekey(body)
    det.sitekey = key if key and key.startswith("0x") else None

    ctype_type = classify_ctype(det.ctype)
    if ctype_type is not None:
        det.type = ctype_type
        return det

    if _has(BLOCK_MARKERS, lowered):
        det.type = ChallengeType.CF_BLOCK
        det.evidence.append("block-page marker")
        det.confidence = max(det.confidence, 0.85)
        return det

    if _has(TURNSTILE_MARKERS, lowered) or det.sitekey:
        det.evidence.append("turnstile widget markers")
        det.type = ChallengeType.CF_TURNSTILE_MANAGED
        if re.search(r'data-size\s*=\s*["\']normal', lowered):
            det.type = ChallengeType.CF_TURNSTILE_INTERACTIVE
        det.confidence = max(det.confidence, 0.8)
        return det

    if _has(JS_CHALLENGE_MARKERS, lowered) and status in (403, 503):
        det.type = ChallengeType.CF_JS_CHALLENGE
        det.evidence.append("challenge-platform script markers")
        det.confidence = max(det.confidence, 0.75)
        return det

    if _has(INTERSTITIAL_MARKERS, lowered) and status in (403, 503):
        det.type = ChallengeType.CF_MANAGED_CHALLENGE
        det.evidence.append("interstitial marker")
        det.confidence = max(det.confidence, 0.7)
        return det

    if det.cf_mitigated:
        det.type = ChallengeType.CF_MANAGED_CHALLENGE
        det.evidence.append("cf-mitigated header without recognizable body")
        det.confidence = max(det.confidence, 0.85)
        return det

    if status in (401, 403, 429, 503):
        det.type = ChallengeType.UNKNOWN
        det.evidence.append("denial status with unclassifiable body")
        det.confidence = max(det.confidence, 0.6)
        return det

    det.type = ChallengeType.NONE
    det.confidence = 0.95 if status and status < 400 else 0.5
    return det


def detect_recaptcha(html: str, status: int | None = None) -> Detection:
    body = html or ""
    lowered = body.lower()
    marker = _has(RECAPTCHA_MARKERS, lowered)
    if not marker:
        return Detection(provider=Provider.NONE)

    det = Detection(provider=Provider.RECAPTCHA, status=status)
    det.evidence.append(f"marker {marker}")
    det.enterprise = "recaptcha/enterprise" in lowered or "grecaptcha.enterprise" in lowered

    m = re.search(r"""render=([0-9A-Za-z_-]{20,})""", body)
    render_key = m.group(1) if m else None
    det.sitekey = None
    m = re.search(r"""data-sitekey\s*=\s*["']([^"']+)["']""", body, re.I)
    if m:
        det.sitekey = m.group(1)
    elif render_key:
        det.sitekey = render_key
    else:
        key_match = RECAPTCHA_SITEKEY_RE.search(body)
        det.sitekey = key_match.group(0) if key_match else None

    m = re.search(r"""data-size\s*=\s*["']([^"']+)["']""", body, re.I)
    det.size = m.group(1).lower() if m else None
    m = re.search(r"""data-action\s*=\s*["']([^"']+)["']""", body, re.I)
    det.action = m.group(1) if m else None
    m = re.search(r"""data-callback\s*=\s*["']([^"']+)["']""", body, re.I)
    det.callback = m.group(1) if m else None

    explicit_v3 = render_key is not None
    v3_usage = "grecaptcha.execute" in lowered and "g-recaptcha" not in lowered
    widget = "g-recaptcha" in lowered or "recaptcha/api2/anchor" in lowered

    if explicit_v3 or v3_usage:
        det.type = (
            ChallengeType.RECAPTCHA_ENTERPRISE_V3 if det.enterprise else ChallengeType.RECAPTCHA_V3
        )
        det.evidence.append("v3 render/execute markers")
    elif det.size == "invisible":
        det.type = (
            ChallengeType.RECAPTCHA_ENTERPRISE_V2
            if det.enterprise
            else ChallengeType.RECAPTCHA_V2_INVISIBLE
        )
        det.evidence.append("data-size=invisible")
    elif widget:
        det.type = (
            ChallengeType.RECAPTCHA_ENTERPRISE_V2 if det.enterprise else ChallengeType.RECAPTCHA_V2
        )
        det.evidence.append("v2 widget marker")
    else:
        det.type = (
            ChallengeType.RECAPTCHA_ENTERPRISE_V3 if det.enterprise else ChallengeType.RECAPTCHA_V3
        )
        det.evidence.append("recaptcha script without widget -> v3 assumed")

    det.confidence = 0.85
    return det


def detect_hcaptcha(html: str, status: int | None = None) -> Detection:
    body = html or ""
    lowered = body.lower()
    marker = _has(HCAPTCHA_MARKERS, lowered)
    if not marker:
        return Detection(provider=Provider.NONE)

    det = Detection(provider=Provider.HCAPTCHA, status=status)
    det.evidence.append(f"marker {marker}")
    m = re.search(r"""data-sitekey\s*=\s*["']([^"']+)["']""", body, re.I)
    if m:
        det.sitekey = m.group(1)
    else:
        m = HCAPTCHA_SITEKEY_RE.search(body)
        det.sitekey = m.group(0) if m else None

    m = re.search(r"""data-size\s*=\s*["']([^"']+)["']""", body, re.I)
    det.size = m.group(1).lower() if m else None
    det.type = (
        ChallengeType.HCAPTCHA_INVISIBLE
        if det.size == "invisible"
        else ChallengeType.HCAPTCHA_CHECKBOX
    )
    det.confidence = 0.85
    return det


def detect_any(
    html: str,
    status: int | None = None,
    headers: dict[str, str] | None = None,
) -> Detection:
    det = detect_cloudflare(html, status, headers)
    if det.type is not ChallengeType.NONE or det.cf_mitigated:
        return det

    rec = detect_recaptcha(html, status)
    if rec.type is not ChallengeType.NONE:
        return rec

    hc = detect_hcaptcha(html, status)
    if hc.type is not ChallengeType.NONE:
        return hc

    det.provider = Provider.NONE
    return det


def detect_page(page, status: int | None = None, headers: dict[str, str] | None = None) -> Detection:
    """Detect from an already-loaded page without reloading it."""
    html = ""
    try:
        html = page.content()
    except Exception:
        pass

    det = detect_any(html, status, headers)

    if page.url and "/cdn-cgi/challenge-platform/" in page.url:
        det.evidence.append("url on challenge-platform")
        det.provider = Provider.CLOUDFLARE
        det.is_cloudflare = True
        if det.type in (ChallengeType.NONE, ChallengeType.UNKNOWN):
            det.type = ChallengeType.CF_JS_CHALLENGE
            det.confidence = max(det.confidence, 0.7)

    try:
        cf_iframe = page.locator('iframe[src*="challenges.cloudflare.com"]').count()
        if cf_iframe:
            det.provider = Provider.CLOUDFLARE
            det.is_cloudflare = True
            det.evidence.append("turnstile iframe in DOM")
            if not det.type.is_turnstile:
                det.type = ChallengeType.CF_TURNSTILE_INTERACTIVE
                det.confidence = max(det.confidence, 0.85)
            det.sitekey = det.sitekey or _iframe_param(page, 'iframe[src*="challenges.cloudflare.com"]', "sitekey")
    except Exception:
        pass

    try:
        anchor = page.locator('iframe[src*="/recaptcha/"]').count()
        if anchor:
            det.provider = Provider.RECAPTCHA
            det.evidence.append("recaptcha iframe in DOM")
            det.enterprise = det.enterprise or _iframe_has(page, 'iframe[src*="enterprise"]')
            if not det.type.is_recaptcha:
                det.type = (
                    ChallengeType.RECAPTCHA_ENTERPRISE_V2
                    if det.enterprise
                    else ChallengeType.RECAPTCHA_V2
                )
                det.confidence = max(det.confidence, 0.85)
            det.sitekey = det.sitekey or _iframe_param(page, 'iframe[src*="/recaptcha/"]', "k")
    except Exception:
        pass

    try:
        if page.locator('iframe[src*="hcaptcha.com"]').count():
            det.provider = Provider.HCAPTCHA
            det.evidence.append("hcaptcha iframe in DOM")
            if not det.type.is_hcaptcha:
                det.type = ChallengeType.HCAPTCHA_CHECKBOX
                det.confidence = max(det.confidence, 0.85)
    except Exception:
        pass

    return det


def _iframe_param(page, selector: str, name: str) -> str | None:
    try:
        src = page.locator(selector).first.get_attribute("src") or ""
    except Exception:
        return None
    m = re.search(rf"""[?&]{name}=([^&#]+)""", src)
    return m.group(1) if m else None


def _iframe_has(page, selector: str) -> bool:
    try:
        return page.locator(selector).count() > 0
    except Exception:
        return False
