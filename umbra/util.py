"""Small shared helpers: proxy parsing, bool coercion, option building."""

from __future__ import annotations

import os
from typing import Any

from .models import ChallengeType, SolveOptions

KIND_MAP = {
    "v2": ChallengeType.RECAPTCHA_V2,
    "v2_invisible": ChallengeType.RECAPTCHA_V2_INVISIBLE,
    "invisible": ChallengeType.RECAPTCHA_V2_INVISIBLE,
    "v3": ChallengeType.RECAPTCHA_V3,
    "enterprise": ChallengeType.RECAPTCHA_ENTERPRISE_V3,
    "enterprise_v2": ChallengeType.RECAPTCHA_ENTERPRISE_V2,
    "enterprise_v3": ChallengeType.RECAPTCHA_ENTERPRISE_V3,
}


def kind_from(value: str | None) -> ChallengeType | None:
    if not value:
        return None
    return KIND_MAP.get(str(value).strip().lower())


def parse_proxy(raw: Any) -> dict[str, str] | None:
    if not raw:
        return None
    if isinstance(raw, dict):
        server = raw.get("server")
        if not server:
            return None
        proxy = {"server": str(server)}
        if raw.get("username"):
            proxy["username"] = str(raw["username"])
        if raw.get("password"):
            proxy["password"] = str(raw["password"])
        return proxy

    text = str(raw).strip()
    user = pwd = None
    host = text
    if "@" in text:
        cred, host = text.rsplit("@", 1)
        if ":" in cred:
            user, pwd = cred.split(":", 1)
        else:
            user = cred
    if "://" not in host:
        host = "http://" + host
    proxy = {"server": host}
    if user:
        proxy["username"] = user
    if pwd:
        proxy["password"] = pwd
    return proxy


def as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def options_from(data: dict[str, Any]) -> SolveOptions:
    """Build SolveOptions from an API payload or CLI namespace."""
    def get(key, default=None):
        return data.get(key, default)

    return SolveOptions(
        headless=as_bool(get("headless"), as_bool(os.environ.get("UMBRA_HEADLESS"), False)),
        timeout=as_float(get("timeout"), as_float(os.environ.get("UMBRA_TIMEOUT"), 60.0)),
        proxy=parse_proxy(get("proxy") or os.environ.get("UMBRA_PROXY")),
        profile_dir=get("profile") or os.environ.get("UMBRA_PROFILE"),
        engine=get("engine") or os.environ.get("UMBRA_ENGINE", "auto"),
        interactive_clicks=as_int(get("clicks"), 12),
        verify=as_bool(get("verify"), True),
        keep_open=as_bool(get("keep_open"), False),
        user_agent=get("user_agent"),
        chromium_path=get("chromium_path") or os.environ.get("UMBRA_CHROMIUM_PATH"),
        ignore_https_errors=as_bool(get("ignore_https_errors"), False),
        sitekey=get("sitekey"),
        action=get("action"),
        audio_enabled=as_bool(get("audio"), True),
        audio_attempts=as_int(get("audio_attempts"), 3),
        v_os_model=get("vosk_model") or os.environ.get("UMBRA_VOSK_MODEL"),
    )
