"""Offline fixture matrix. Deterministic: no network, no browser."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .detect import detect_any

FIXTURE_DIR = Path(__file__).with_name("fixtures")


@dataclass
class FixtureCase:
    name: str
    expected_provider: str
    expected_type: str
    expected_sitekey: str | None
    status: int
    headers: dict[str, str]


CASES: list[FixtureCase] = [
    FixtureCase("turnstile_managed.html", "cloudflare", "cloudflare.turnstile.managed",
                "0x4AAAAAAABkMYinukE8nzYf", 503,
                {"server": "cloudflare", "cf-mitigated": "challenge"}),
    FixtureCase("turnstile_interactive.html", "cloudflare", "cloudflare.turnstile.interactive",
                "0x4AAAAAAAJ3KzLmNoPqRsTu", 403, {"server": "cloudflare"}),
    FixtureCase("turnstile_noninteractive.html", "cloudflare", "cloudflare.turnstile.non_interactive",
                "0x4AAAAAAAZxYwVuTsRqPoNl", 403, {"server": "cloudflare"}),
    FixtureCase("js_challenge.html", "cloudflare", "cloudflare.js_challenge", None, 503,
                {"server": "cloudflare"}),
    FixtureCase("block_1020.html", "cloudflare", "cloudflare.block", None, 403,
                {"server": "cloudflare"}),
    FixtureCase("clean.html", "none", "none", None, 200, {"server": "cloudflare"}),
    FixtureCase("recaptcha_v2.html", "recaptcha", "recaptcha.v2",
                "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI", 200, {}),
    FixtureCase("recaptcha_invisible.html", "recaptcha", "recaptcha.v2_invisible",
                "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI", 200, {}),
    FixtureCase("recaptcha_v3.html", "recaptcha", "recaptcha.v3",
                "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI", 200, {}),
    FixtureCase("recaptcha_enterprise.html", "recaptcha", "recaptcha.enterprise.v3",
                "6Lc_enterpriseExampleKey_1234567890", 200, {}),
    FixtureCase("hcaptcha.html", "hcaptcha", "hcaptcha.checkbox",
                "10000000-ffff-ffff-ffff-000000000001", 200, {}),
]


def run(verbose: bool = True) -> tuple[bool, list[dict]]:
    rows: list[dict] = []
    ok_all = True
    for case in CASES:
        html = (FIXTURE_DIR / case.name).read_text(encoding="utf-8")
        det = detect_any(html, case.status, case.headers)
        ok = det.provider.value == case.expected_provider and det.type.value == case.expected_type
        if case.expected_sitekey:
            ok = ok and det.sitekey == case.expected_sitekey
        ok_all = ok_all and ok
        row = {
            "fixture": case.name,
            "expected": f"{case.expected_provider}/{case.expected_type}",
            "got": f"{det.provider.value}/{det.type.value}",
            "sitekey": det.sitekey,
            "confidence": round(det.confidence, 2),
            "evidence": det.evidence,
            "ok": ok,
        }
        rows.append(row)
        if verbose:
            mark = "PASS" if ok else "FAIL"
            print(f"[{mark}] {case.name:<30} -> {det.provider.value + '/' + det.type.value:<34} "
                  f"conf={det.confidence:.2f} sitekey={det.sitekey or '-'}")
            if not ok:
                print(f"       expected={row['expected']} evidence={det.evidence}")
    return ok_all, rows


def run_json() -> str:
    ok, rows = run(verbose=False)
    return json.dumps({"ok": ok, "cases": rows}, indent=2)
