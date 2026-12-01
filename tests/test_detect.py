import pytest

from umbra.detect import (
    classify_ctype,
    detect_any,
    detect_cloudflare,
    detect_hcaptcha,
    detect_recaptcha,
    find_sitekey,
)
from umbra.models import ChallengeType, Provider
from umbra.selftest import CASES, FIXTURE_DIR, run


def test_all_fixtures():
    ok, rows = run(verbose=False)
    assert ok, [r for r in rows if not r["ok"]]


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_fixture_individual(case):
    html = (FIXTURE_DIR / case.name).read_text(encoding="utf-8")
    det = detect_any(html, case.status, case.headers)
    assert det.provider.value == case.expected_provider
    assert det.type.value == case.expected_type
    if case.expected_sitekey:
        assert det.sitekey == case.expected_sitekey


def test_cf_mitigated_header_alone():
    det = detect_cloudflare("", 403, {"cf-mitigated": "challenge", "server": "cloudflare"})
    assert det.blocks_access


def test_plain_200_is_clean():
    det = detect_any("<html><body>ok</body></html>", 200, {"server": "nginx"})
    assert det.type is ChallengeType.NONE
    assert not det.challenged


@pytest.mark.parametrize(
    "ctype,expected",
    [
        ("managed", ChallengeType.CF_TURNSTILE_MANAGED),
        ("interactive", ChallengeType.CF_TURNSTILE_INTERACTIVE),
        ("non-interactive", ChallengeType.CF_TURNSTILE_NON_INTERACTIVE),
        ("jsch_solve", ChallengeType.CF_JS_CHALLENGE),
        ("block", ChallengeType.CF_BLOCK),
        ("unknown_future_type", None),
    ],
)
def test_ctype_mapping(ctype, expected):
    assert classify_ctype(ctype) is expected


def test_sitekey_found_in_script_json():
    html = '<script>turnstile.render("#x",{sitekey:"0x4AAAAAAAabcdefghijklmn"});</script>'
    assert find_sitekey(html) == "0x4AAAAAAAabcdefghijklmn"


def test_ray_captured():
    html = '<script>window._cf_chl_opt={cType:"managed",cRay:"8c1f2e3d4a5b6c7d"}</script>'
    det = detect_cloudflare(html, 503, {"server": "cloudflare"})
    assert det.ray == "8c1f2e3d4a5b6c7d"
    assert det.ctype == "managed"


def test_embedded_widget_on_200_is_not_an_access_gate():
    html = (
        '<html><head><title>Demo</title></head><body>'
        '<div class="cf-turnstile" data-sitekey="0x4AAAAAAABkMYinukE8nzYf"></div>'
        '<form><input name="cf-turnstile-response"></form></body></html>'
    )
    det = detect_cloudflare(html, 200, {"server": "cloudflare"})
    assert det.is_turnstile
    assert not det.blocks_access


def test_unclassifiable_403_is_unknown_and_blocks():
    det = detect_cloudflare("<html><body>nope</body></html>", 403, {"server": "cloudflare"})
    assert det.type is ChallengeType.UNKNOWN
    assert det.blocks_access


def test_recaptcha_v2_widget():
    html = '<div class="g-recaptcha" data-sitekey="6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"></div>'
    det = detect_recaptcha(html, 200)
    assert det.provider is Provider.RECAPTCHA
    assert det.type is ChallengeType.RECAPTCHA_V2
    assert det.sitekey.startswith("6L")


def test_recaptcha_invisible():
    html = (
        '<div class="g-recaptcha" data-sitekey="6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"'
        ' data-size="invisible"></div>'
    )
    det = detect_recaptcha(html, 200)
    assert det.type is ChallengeType.RECAPTCHA_V2_INVISIBLE


def test_recaptcha_v3_from_render_param():
    html = (
        '<script src="https://www.google.com/recaptcha/api.js?render='
        '6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"></script>'
    )
    det = detect_recaptcha(html, 200)
    assert det.type is ChallengeType.RECAPTCHA_V3
    assert det.sitekey == "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"


def test_recaptcha_enterprise():
    html = (
        '<script src="https://www.google.com/recaptcha/enterprise.js?render='
        '6Lc_enterpriseExampleKey_1234567890"></script>'
        '<script>grecaptcha.enterprise.ready(function(){})</script>'
    )
    det = detect_recaptcha(html, 200)
    assert det.type is ChallengeType.RECAPTCHA_ENTERPRISE_V3
    assert det.enterprise


def test_hcaptcha_widget():
    html = '<div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>'
    det = detect_hcaptcha(html, 200)
    assert det.provider is Provider.HCAPTCHA
    assert det.type is ChallengeType.HCAPTCHA_CHECKBOX


def test_provider_priority_cloudflare_first():
    html = (
        '<script>window._cf_chl_opt={cType:"managed"}</script>'
        '<script src="https://www.google.com/recaptcha/api.js"></script>'
    )
    det = detect_any(html, 503, {"server": "cloudflare", "cf-mitigated": "challenge"})
    assert det.provider is Provider.CLOUDFLARE
