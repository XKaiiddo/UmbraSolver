"""Core types for the Umbra solver framework."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Provider(str, Enum):
    NONE = "none"
    CLOUDFLARE = "cloudflare"
    RECAPTCHA = "recaptcha"
    HCAPTCHA = "hcaptcha"
    UNKNOWN = "unknown"


class ChallengeType(str, Enum):
    NONE = "none"
    UNKNOWN = "unknown"

    # Cloudflare
    CF_TURNSTILE_MANAGED = "cloudflare.turnstile.managed"
    CF_TURNSTILE_NON_INTERACTIVE = "cloudflare.turnstile.non_interactive"
    CF_TURNSTILE_INTERACTIVE = "cloudflare.turnstile.interactive"
    CF_JS_CHALLENGE = "cloudflare.js_challenge"
    CF_MANAGED_CHALLENGE = "cloudflare.managed_challenge"
    CF_BLOCK = "cloudflare.block"

    # Google reCAPTCHA
    RECAPTCHA_V2 = "recaptcha.v2"
    RECAPTCHA_V2_INVISIBLE = "recaptcha.v2_invisible"
    RECAPTCHA_V3 = "recaptcha.v3"
    RECAPTCHA_ENTERPRISE_V2 = "recaptcha.enterprise.v2"
    RECAPTCHA_ENTERPRISE_V3 = "recaptcha.enterprise.v3"

    # hCaptcha
    HCAPTCHA_CHECKBOX = "hcaptcha.checkbox"
    HCAPTCHA_INVISIBLE = "hcaptcha.invisible"

    @property
    def needs_browser(self) -> bool:
        return self not in (ChallengeType.NONE, ChallengeType.CF_BLOCK)

    @property
    def is_turnstile(self) -> bool:
        return self in {
            ChallengeType.CF_TURNSTILE_MANAGED,
            ChallengeType.CF_TURNSTILE_NON_INTERACTIVE,
            ChallengeType.CF_TURNSTILE_INTERACTIVE,
        }

    @property
    def is_recaptcha(self) -> bool:
        return self in {
            ChallengeType.RECAPTCHA_V2,
            ChallengeType.RECAPTCHA_V2_INVISIBLE,
            ChallengeType.RECAPTCHA_V3,
            ChallengeType.RECAPTCHA_ENTERPRISE_V2,
            ChallengeType.RECAPTCHA_ENTERPRISE_V3,
        }

    @property
    def is_hcaptcha(self) -> bool:
        return self in (ChallengeType.HCAPTCHA_CHECKBOX, ChallengeType.HCAPTCHA_INVISIBLE)


@dataclass
class Detection:
    provider: Provider = Provider.NONE
    type: ChallengeType = ChallengeType.NONE
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    status: int | None = None
    server: str | None = None
    is_cloudflare: bool = False
    ctype: str | None = None
    sitekey: str | None = None
    action: str | None = None
    cdata: str | None = None
    ray: str | None = None
    cf_mitigated: str | None = None
    size: str | None = None
    enterprise: bool = False
    callback: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def challenged(self) -> bool:
        return self.type is not ChallengeType.NONE

    @property
    def blocked(self) -> bool:
        return self.type is ChallengeType.CF_BLOCK

    @property
    def blocks_access(self) -> bool:
        """True only when the site is actually denying the document."""
        if self.type is ChallengeType.CF_BLOCK:
            return True
        if (self.cf_mitigated or "").lower() == "challenge":
            return True
        if self.status is None:
            return True
        if self.status in (401, 403, 429, 503):
            return True
        return False

    @property
    def is_turnstile(self) -> bool:
        return self.type.is_turnstile

    @property
    def is_recaptcha(self) -> bool:
        return self.type.is_recaptcha

    @property
    def is_hcaptcha(self) -> bool:
        return self.type.is_hcaptcha

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider.value,
            "type": self.type.value,
            "confidence": round(self.confidence, 3),
            "evidence": list(self.evidence),
            "status": self.status,
            "server": self.server,
            "is_cloudflare": self.is_cloudflare,
            "ctype": self.ctype,
            "sitekey": self.sitekey,
            "action": self.action,
            "cdata": self.cdata,
            "ray": self.ray,
            "cf_mitigated": self.cf_mitigated,
            "size": self.size,
            "enterprise": self.enterprise,
            "callback": self.callback,
            "extra": dict(self.extra),
        }


@dataclass
class SolveOptions:
    headless: bool = False
    timeout: float = 60.0
    proxy: dict[str, str] | None = None
    profile_dir: str | None = None
    engine: str = "auto"             # auto | patchright | playwright
    interactive_clicks: int = 12
    verify: bool = True
    keep_open: bool = False
    user_agent: str | None = None
    chromium_path: str | None = None
    ignore_https_errors: bool = False
    # reCAPTCHA
    sitekey: str | None = None
    action: str | None = None
    audio_attempts: int = 3
    audio_enabled: bool = True
    v_os_model: str | None = None


@dataclass
class SolveResult:
    url: str
    provider: Provider = Provider.NONE
    solver: str | None = None
    success: bool = False
    challenge: Detection | None = None
    method: str | None = None
    cookies: dict[str, str] = field(default_factory=dict)
    token: str | None = None
    token_type: str | None = None
    user_agent: str | None = None
    elapsed: float = 0.0
    detect_ms: float | None = None
    solve_ms: float | None = None
    attempts: int = 0
    status: int | None = None
    verified: bool | None = None
    verify_status: int | None = None
    transcript: str | None = None
    error: str | None = None
    jar_id: str | None = None
    solved_at: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def clearance(self) -> str | None:
        return self.cookies.get("cf_clearance")

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "provider": self.provider.value,
            "solver": self.solver,
            "success": self.success,
            "method": self.method,
            "challenge": self.challenge.to_dict() if self.challenge else None,
            "cookies": dict(self.cookies),
            "token": self.token,
            "token_type": self.token_type,
            "user_agent": self.user_agent,
            "elapsed": round(self.elapsed, 3),
            "detect_ms": None if self.detect_ms is None else round(self.detect_ms, 1),
            "solve_ms": None if self.solve_ms is None else round(self.solve_ms, 1),
            "attempts": self.attempts,
            "status": self.status,
            "verified": self.verified,
            "verify_status": self.verify_status,
            "transcript": self.transcript,
            "error": self.error,
            "jar_id": self.jar_id,
            "solved_at": self.solved_at,
            "extra": dict(self.extra),
        }


class SolverError(RuntimeError):
    """Raised when a solve path cannot proceed."""
