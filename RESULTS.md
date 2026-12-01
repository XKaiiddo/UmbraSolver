# Umbra Solver — live verification results

Run date: **2026-12-01** · Linux x86_64 · Python 3.12 · Chromium 159
(headful under Xvfb) · direct egress IP, no proxy · Umbra `2.0.0`.

A solve counts only when a token is produced. For Cloudflare the cookie set is
additionally replayed against the target from a clean HTTP client
(`verified: true` = the target returned `< 400` with no challenge left).

## Cloudflare

| Target | Detected type | Method | Result | Output | Verified | Time |
|---|---|---|---|---|---|---|
| `https://nowsecure.nl` | `cloudflare.turnstile.managed` | browser | **SOLVED** | `cf_clearance` (299 B) + `__cf_bm` | yes, HTTP 200 | 9.9 s |
| `https://nopecha.com/demo/turnstile` | `cloudflare.turnstile.managed` | browser | **SOLVED** (first attempt) | `cf_clearance` (299 B) | yes, HTTP 200 | 4.6 s |
| `https://www.supremenewyork.com` | `none` (clean 200) | none | **SOLVED** (no challenge) | — | yes, HTTP 200 | 1.6 s |

Notes:

* `nopecha.com/demo/turnstile` solved on the first hit. Three immediate retries
  minutes later failed, and a fresh preflight then returned
  `preflight error: Response ended prematurely` — the host stopped answering this
  IP, so the later failures are network/reputation, not the solver.
* Type-level coverage that cannot be forced on a live site is proven offline:
  * JS challenge → local mock server (`examples/mock_challenge_server.py`),
    browser clears it and the replayed request returns 200.
  * Turnstile non-interactive / interactive / block-1020 / managed-challenge →
    detection fixtures (`umbra-solver selftest`, 11/11 PASS).
* A DataDome-protected site was used as a control and correctly failed instead of
  reporting a fake success.

## Google reCAPTCHA

| Type | Target | Path used | Result | Token | Verified | Time |
|---|---|---|---|---|---|---|
| v2 checkbox | `https://www.google.com/recaptcha/api2/demo` | click → image grid → audio → Vosk | **SOLVED** | 2489 chars | `null`¹ | 11.1 s |
| v2 invisible | `https://recaptcha-demo.appspot.com/recaptcha-v2-invisible.php` | invisible `execute()` | **SOLVED** | 2532 chars | `null`¹ | 8.8 s |
| v3 | `https://recaptcha-demo.appspot.com/recaptcha-v3-request-scores.php` | `grecaptcha.execute(key,{action})` | **SOLVED** | 2446 chars | `null`¹ | 7.4 s |
| Enterprise v3 | local demo + Google test key | `grecaptcha.enterprise.execute` | **SOLVED** | 1870 chars | `null`¹ | 6.6 s |
| v2 checkbox (local) | `http://127.0.0.1:8899/v2` + test key | anchor click | **SOLVED** | 1870 chars | `null`¹ | 7.0 s |
| v2 invisible (local) | `http://127.0.0.1:8899/invisible` + test key | invisible `execute()` | **SOLVED** | 1956 chars | `null`¹ | 6.3 s |

The v2 checkbox run escalated to the image grid, switched to the audio
challenge, transcribed it locally with Vosk (`"where someone lives"`), submitted
the answer, and received a token. No third-party solving service was contacted.

¹ reCAPTCHA tokens can only be validated by the site's backend with its secret
key. Umbra reports `verified: null` and says so explicitly rather than
pretending. This is the honest maximum from the client side.

### Enterprise v2

Enterprise v2 uses the same widget/audio flow as v2 (`grecaptcha.enterprise`
namespace). Its code path is implemented and unit-tested, but a live token needs
an Enterprise-enabled sitekey, which is not publicly available; it was not
independently verified against a third-party site.

## hCaptcha (bonus provider)

| Type | Target | Result | Output | Time |
|---|---|---|---|---|
| checkbox | `http://127.0.0.1:8899/hcaptcha` + test key | **SOLVED** | `h-captcha-response` | 19.3 s |
| invisible | `http://127.0.0.1:8899/hcaptcha-invisible` + test key | **SOLVED** | `h-captcha-response` | 19.4 s |
| checkbox | `https://accounts.hcaptcha.com/demo` (real key) | **FAILED (honest)** | image grid has no audio path | 103.1 s |

hCaptcha's real-key demo serves an image grid. There is no audio alternative.
Without a local vision model Umbra reports exactly that instead of faking a
token. The browser-trust pass does succeed on test keys and passively-scored
sites.

## API end-to-end

Run against a real target through the HTTP API (`xvfb` server, POST,
case-insensitive path `/v1/CloudFlare/Turnstile`, `save: true`):

| Check | Result |
|---|---|
| `POST /v1/CloudFlare/Turnstile` → `ok` | true |
| token type / verified | `cf_clearance` / true (HTTP 200) |
| timing | detect 1153 ms, solve 8656 ms, total 11.5 s |
| jar written | `b308fcd0a592` |
| `GET /v1/jars` | lists the jar |
| `POST /v1/jars/{id}/check` | re-verifies with saved cookies, HTTP 200 |

The jar was removed after the test; no credentials are shipped.

### API-key option + HTTP re-run (2026-12-01, 10:00 UTC)

Server started with `UMBRA_API_KEY=sk-test-umbra`; full POST solve of
`https://nowsecure.nl` with `save: true`:

| Check | Result |
|---|---|
| `GET /v1` and `/v1/health` without key | 200 (stay open) |
| `POST /v1/cloudflare/solve` without / wrong key | 401 `invalid or missing X-API-Key` |
| `POST /v1/cloudflare/solve` with key | 200, `ok: true` |
| token type / verified | `cf_clearance` / true (HTTP 200) |
| timing | detect 1483 ms, solve 12221 ms, total 15.8 s |
| jar written | `c3bcff96471b` |
| `POST /v1/jars {jar_id}` | returns the jar, `cf_clearance` present |
| `POST /v1/jars/{id}/check` | `method: reuse`, HTTP 200 in 1.4 s |
| async `POST /v1/jobs` → `GET /v1/jobs/{id}` | `done`, verified HTTP 200 |
| `DELETE /v1/jars/{id}` → `GET` | removed, 404 afterwards |

Same run, local demo (`127.0.0.1:8899`, test keys) through HTTP:

| Solver | Target | Result |
|---|---|---|
| reCAPTCHA v2 | `/v2` | SOLVED, 1828-char token, 8.0 s |
| reCAPTCHA v2 invisible | `/invisible` | SOLVED, 1849-char token, 7.3 s |
| hCaptcha checkbox | `/hcaptcha` | SOLVED, 36-char token, 12.0 s |
| hCaptcha invisible | `/hcaptcha-invisible` | SOLVED, 36-char token, 17.1 s |

Remote re-runs in the same session: reCAPTCHA v3 solved (2425-char token,
9.0 s). The real-key hCaptcha demo and the remote reCAPTCHA v2 audio run failed
honestly (image grid / `audio payload returned an error page`, IP rate-limited);
no token was fabricated.

## Reproduce

```bash
# Cloudflare
xvfb-run -a .venv/bin/python umbra-solver cloudflare https://nowsecure.nl --json-out out.json

# reCAPTCHA v2 (audio needs ffmpeg + vosk + model)
xvfb-run -a .venv/bin/python umbra-solver recaptcha https://www.google.com/recaptcha/api2/demo --timeout 120

# reCAPTCHA v3
xvfb-run -a .venv/bin/python umbra-solver recaptcha \
  https://recaptcha-demo.appspot.com/recaptcha-v3-request-scores.php

# Local demo pages (test keys, no third party)
.venv/bin/python examples/demo_server.py --port 8899 &
xvfb-run -a .venv/bin/python umbra-solver recaptcha http://127.0.0.1:8899/invisible \
  --sitekey 6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI
```

Live results depend on your egress IP, browser fingerprint and target load;
reCAPTCHA/hCaptcha may challenge or rate-limit repeated runs.

## Second run — rate-limit hardening (2026-12-01, forwarder egress)

Same day, repeated runs from the same egress made Google and hCaptcha decide the
IP was automated. What the solver reports now:

| Target | Type | Result | Time | Response `error` |
|---|---|---|---|---|
| `https://2captcha.com/demo/recaptcha-v3-enterprise` | `recaptcha.enterprise.v3` | **SOLVED** | 22.1 s | `null` |
| `https://2captcha.com/demo/cloudflare-turnstile` | `cloudflare.turnstile.managed` | **SOLVED**, verified 200 | 18.3 s | `null` |
| `https://www.google.com/recaptcha/api2/demo` | `recaptcha.v2` | refused by IP | 17–20 s | `google_rate_limited: ... Try again later ...` |
| `https://2captcha.com/demo/recaptcha-v2` | `recaptcha.v2` | refused by IP | 20.3 s | `google_rate_limited: ...` |
| `https://accounts.hcaptcha.com/demo` | `hcaptcha.checkbox` | image grid, no vision model | 25–35 s | `image challenge shown; no local vision model configured` |
| `https://2captcha.com/demo/hcaptcha` | `hcaptcha.checkbox` | widget did not render | 21 s | `hCaptcha widget did not render (...)` |

Before the fix the same v2 run took **101 s** and ended with
`Frame.fill: Timeout 60000ms exceeded` on a disabled `#audio-response` input,
and a 120 s request could hold the API's only concurrency slot.

What changed:

* Explicit ≤8 s timeouts on the audio input/verify clicks (no Playwright 30 s/60 s
  defaults), so a disabled input fails immediately.
* `google_rate_limited` / `hcaptcha_rate_limited` fast-fail: the widget's
  "Try again later" / "Please try again." banner is detected instead of waiting
  out the timeout.
* `ffmpeg` decode gets a 60 s cap.
* Proxy bypass for `127.0.0.1`/`localhost` so the local demo server still works
  when `--proxy` is set.
* Mixed pages: `https://2captcha.com/demo/hcaptcha` also embeds a reCAPTCHA
  badge, so generic detection returned `recaptcha.v3` and the hCaptcha solver
  gave up with "no hCaptcha widget found". It now re-checks the page HTML for
  hCaptcha markers and reports `hcaptcha.checkbox`.

`https://flow.google.com/` was also checked: it redirects to `/about` and loads
**no** reCAPTCHA at all (`window.grecaptcha` undefined, no enterprise.js, no
widget iframes). There is nothing to solve there; the Enterprise v3 path is
verified against the public 2captcha demo instead (sitekey
`6Lel38UnAAAAAMRwKj9qLH2Ws4Tf2uTDQCyfgR6b`).

