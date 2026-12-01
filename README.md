# Umbra Solver

A self-contained captcha solving framework and HTTP API. It solves challenges with a
real browser running on your own machine — there are **no third-party solving
services** (no CapSolver, no 2Captcha, no remote token factories).

| Provider | Types covered |
|---|---|
| **Cloudflare** | Turnstile (managed / non-interactive / interactive), JS challenge, managed challenge, block pages |
| **Google reCAPTCHA** | v2 checkbox, v2 invisible, v3, Enterprise v2, Enterprise v3 |
| **hCaptcha** | checkbox, invisible (browser-trust pass; image grid is reported honestly) |

Every solve returns a single JSON document with the token, cookies, challenge
metadata, timings and errors. The same JSON is used by the CLI, the Python API and
the HTTP API.

---

## 1. Install

### Linux (Debian/Ubuntu)

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip ffmpeg xvfb
cd UmbraSolver
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
python -m playwright install --with-deps chromium
cp .env.example .env          # optional, edit as needed
umbra-solver doctor
```

Headful Chromium needs a display. On a server, prefix commands with
`xvfb-run -a`:

```bash
xvfb-run -a umbra-solver solve https://nowsecure.nl
```

### Windows (PowerShell)

```powershell
cd UmbraSolver
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[test]"
python -m playwright install chromium
copy .env.example .env
umbra-solver doctor
```

Windows has a desktop session, so headful works directly:

```powershell
umbra-solver solve https://nowsecure.nl
umbra-solver serve --port 8787
```

If PowerShell blocks the activate script:
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.

### Android / Termux

Termux ships its own Chromium; Playwright cannot download a browser for
`aarch64`, so point Umbra at the system binary.

```bash
pkg update && pkg upgrade
pkg install -y python nodejs-lts chromium x11-repo
pkg install -y xvfb ffmpeg
termux-setup-storage

cd ~/UmbraSolver
python -m venv .venv
. .venv/bin/activate
pip install -e .
# No `playwright install` here. Use the Termux Chromium:
export UMBRA_CHROMIUM_PATH="$PREFIX/bin/chromium"
export UMBRA_HEADLESS=1

umbra-solver doctor
umbra-solver solve https://nowsecure.nl --headless
```

Notes for Termux:

* Headless (`--headless` or `UMBRA_HEADLESS=1`) is strongly recommended; it uses
  far less memory.
* On devices with little RAM use `UMBRA_MAX_CONCURRENCY=1`.
* If Chromium refuses to start, run `termux-chroot` or start it once manually to
  let Termux finalise its linker setup.
* reCAPTCHA audio needs `ffmpeg` (installed above) plus a Vosk model; see §6.

The code is pure Python with no compiled Umbra extensions, so the same wheel-less
`pip install -e .` works on all three platforms.

### Railway / Docker

The repo ships `Dockerfile`, `docker-entrypoint.sh` and `railway.json`. The image
installs Chromium, Xvfb, ffmpeg and the Vosk model, then serves uvicorn on
Railway's `$PORT`.

1. Railway → **New Project → Deploy from GitHub repo** → `XKaiiddo/UmbraSolver`.
2. Variables: `UMBRA_API_KEY=<long-random-string>`, `UMBRA_MAX_CONCURRENCY=1`,
   `UMBRA_HEADLESS=1` (the image already defaults to 1; see the memory table).
3. Add a **volume mounted at `/data`** (jars and the persistent browser profile).
4. Generate a domain; health check is `/v1/health`.

**Resource reality (measured on a real Turnstile solve):**

| Mode | Peak RSS (Python + Chromium) |
|---|---|
| Headless (`UMBRA_HEADLESS=1`) | **~720 MB** |
| Headful under Xvfb (`UMBRA_HEADLESS=0`) | **~1.4 GB** |

| Plan | RAM per service | Verdict |
|---|---|---|
| Railway Free | 0.5 GB | ❌ OOM-killed even headless |
| Free Trial ($5 / 30 days) | 1 GB | ⚠️ Headless only; a short demo |
| Hobby ($5/mo) | 1 GB | ✅ Headless, always-on (~$10/mo with usage) |
| Hobby, 2 GB | 2 GB | ✅ Headful, better Cloudflare pass rate |

Datacenter IPs (Railway included) are also challenged harder by Cloudflare, so a
home machine or Termux stays more reliable. Keep the deployed API behind
`UMBRA_API_KEY` and leave `UMBRA_MAX_CONCURRENCY=1` on 1 GB plans — two
Chromium instances do not fit.

**Self-healing:** a browser call can wedge without raising (Playwright or
Chromium stops answering). Because the worker thread cannot be cancelled, that
one job would hold the concurrency slot and every later request would queue
forever while `/v1/health` still said `up`. The API now runs a watchdog: if a
solve exceeds `2 × timeout + 60` seconds (`UMBRA_HARD_TIMEOUT` overrides), it
logs `umbra watchdog: solve exceeded ...` and exits with code 70 so the
platform's restart policy brings up a clean process. Without a restart policy
(Railway sets `ON_FAILURE` in `railway.json`) the container stays down, so keep
that setting.

```bash
# Build and run the same image locally
docker build -t umbra-solver .
docker run --rm -p 8787:8787 -e UMBRA_API_KEY=dev \
  -v umbra-data:/data umbra-solver
```

---

## 2. Quick start

```bash
# Auto-detect the provider and solve
umbra-solver solve https://target.example

# Force a provider
umbra-solver cloudflare https://nowsecure.nl
umbra-solver recaptcha https://www.google.com/recaptcha/api2/demo
umbra-solver hcaptcha  https://accounts.hcaptcha.com/demo

# Classify only (fast, no browser)
umbra-solver detect https://nowsecure.nl --json

# Save the resulting cookies/token (the "save method")
umbra-solver cloudflare https://nowsecure.nl --save

# Start the HTTP API
umbra-solver serve --host 0.0.0.0 --port 8787
```

Python:

```python
from umbra import solve_target, SolveOptions

result = solve_target("https://nowsecure.nl", SolveOptions(headless=True))
print(result.success, result.token_type, result.token)
print(result.to_dict())          # full solver data
```

---

## 3. HTTP API

Start the server:

```bash
umbra-solver serve --port 8787
# or: uvicorn umbra.api:app --host 0.0.0.0 --port 8787
```

Base path: `/v1`. Every solve endpoint accepts **GET** (query string) and
**POST** (JSON body). Path matching is case-insensitive, so
`/v1/CloudFlare/Turnstile` is the same as `/v1/cloudflare/turnstile`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1` | Service info and endpoint map |
| GET | `/v1/health` | Health, uptime, engine, job/jar counts |
| GET | `/v1/solvers` | Providers, types and outputs |
| GET/POST | `/v1/solve` | Auto-detect and solve |
| GET/POST | `/v1/cloudflare/detect` | Classify a Cloudflare target |
| GET/POST | `/v1/cloudflare/solve` | Solve any Cloudflare challenge |
| GET/POST | `/v1/cloudflare/turnstile` | Turnstile-specific alias |
| GET/POST | `/v1/recaptcha/solve` | Solve reCAPTCHA (auto type) |
| GET/POST | `/v1/recaptcha/v2` | reCAPTCHA v2 (checkbox/invisible) |
| GET/POST | `/v1/recaptcha/v3` | reCAPTCHA v3 |
| GET/POST | `/v1/recaptcha/enterprise` | reCAPTCHA Enterprise |
| GET/POST | `/v1/hcaptcha/solve` | Solve hCaptcha |
| POST | `/v1/jobs` | Queue an async solve, returns `202` + `job_id` |
| GET | `/v1/jobs/{id}` | Poll a job |
| GET | `/v1/jars` | List saved jars |
| POST | `/v1/jars` | Fetch a jar by `jar_id` |
| GET | `/v1/jars/{id}` | Fetch one jar |
| DELETE | `/v1/jars/{id}` | Delete a jar |
| POST | `/v1/jars/{id}/check` | Re-validate a saved Cloudflare jar |

### Request fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `url` | string | required | Target URL (`http`/`https`) |
| `type` | string | auto | `v2`, `v2_invisible`, `v3`, `enterprise`, `enterprise_v2`, `enterprise_v3` |
| `sitekey` | string | detected | Override the detected sitekey |
| `action` | string | `verify` | reCAPTCHA v3 action name |
| `timeout` | number | 60 | Per-solve timeout in seconds |
| `headless` | bool | false | Run Chromium headless |
| `engine` | string | auto | `auto`, `patchright`, `playwright` |
| `proxy` | string/object | none | `user:pass@host:port` or `{"server", "username", "password"}` |
| `user_agent` | string | built-in | Pin the User-Agent |
| `chromium_path` | string | auto | Path to a Chromium binary (Termux) |
| `ignore_https_errors` | bool | false | Accept invalid certificates |
| `clicks` | int | 12 | Max interactive clicks |
| `verify` | bool | true | Verify Cloudflare clearance by re-requesting |
| `audio` | bool | true | Allow local reCAPTCHA audio solving |
| `audio_attempts` | int | 3 | Audio challenge retries |
| `vosk_model` | string | env | Path to a Vosk model |
| `save` | bool | false | Persist a jar on success |

### Response shape

```json
{
  "ok": true,
  "request_id": "9f2c1d7a4b3e",
  "timestamp": "2026-12-01T08:35:52+00:00",
  "provider": "cloudflare",
  "solver": "cloudflare",
  "target": { "url": "https://nowsecure.nl" },
  "challenge": {
    "provider": "cloudflare",
    "type": "cloudflare.turnstile.managed",
    "confidence": 0.8,
    "evidence": ["turnstile widget markers"],
    "status": 200,
    "server": "cloudflare",
    "is_cloudflare": true,
    "ctype": null,
    "sitekey": "0x4AAAAAAABkMYinukE8nzYf",
    "action": null,
    "cdata": null,
    "size": null,
    "enterprise": false,
    "ray": null,
    "callback": null
  },
  "result": {
    "success": true,
    "method": "browser",
    "token": "…",
    "token_type": "cf_clearance",
    "cookies": { "cf_clearance": "…", "__cf_bm": "…" },
    "user_agent": "Mozilla/5.0 …",
    "verified": true,
    "verify_status": 200,
    "transcript": null,
    "jar_id": null,
    "error": null,
    "extra": {}
  },
  "timing": { "detect_ms": 417.8, "solve_ms": 30425.9, "elapsed_ms": 30843.7 },
  "request": { "url": "https://nowsecure.nl", "solver": "cloudflare", "save": false },
  "error": null
}
```

Failed solves keep the same shape with `ok: false`, `success: false` and a
human-readable `error`; `challenge` still carries the evidence.

### Examples

```bash
# GET
curl "http://127.0.0.1:8787/v1/cloudflare/turnstile?url=https://nowsecure.nl"

# POST, case-insensitive path
curl -X POST http://127.0.0.1:8787/v1/CloudFlare/Turnstile \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://nowsecure.nl","save":true}'

# reCAPTCHA v3
curl -X POST http://127.0.0.1:8787/v1/recaptcha/v3 \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://recaptcha-demo.appspot.com/recaptcha-v3-request-scores.php"}'

# Async job
curl -X POST http://127.0.0.1:8787/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://nowsecure.nl"}'
curl http://127.0.0.1:8787/v1/jobs/<job_id>

# Saved jar
curl http://127.0.0.1:8787/v1/jars
curl -X POST http://127.0.0.1:8787/v1/jars/<jar_id>/check
```

Endpoint map: `http://127.0.0.1:8787/v1`.

---

## 4. The save method (cookie / token persistence)

A solve produces short-lived credentials. Umbra can persist them so later
requests skip the browser.

**What gets saved** — one JSON file per jar in `data/jars/<id>.json`
(configurable with `UMBRA_JAR_DIR`):

```json
{
  "id": "f3a91c2d7b04",
  "provider": "cloudflare",
  "solver": "cloudflare",
  "url": "https://nowsecure.nl",
  "host": "nowsecure.nl",
  "created_at": "2026-12-01T08:35:52+00:00",
  "created_epoch": 1796114152,
  "expires_hint_s": 1800,
  "challenge": { "type": "cloudflare.turnstile.managed", "…": "…" },
  "cookies": { "cf_clearance": "…", "__cf_bm": "…" },
  "token": "…",
  "token_type": "cf_clearance",
  "user_agent": "Mozilla/5.0 …",
  "verified": true,
  "verify_status": 200
}
```

Ways to save:

```bash
umbra-solver cloudflare https://nowsecure.nl --save
umbra-solver cloudflare https://nowsecure.nl --cookies-out jar.json   # plain handoff file
```

```json
POST /v1/cloudflare/solve   {"url": "...", "save": true}
```

**Reusing a jar**

```bash
umbra-solver jar list
umbra-solver jar show <id>
umbra-solver jar check <id>      # re-requests the site with saved cookies
umbra-solver jar delete <id>
```

```json
POST /v1/jars/<id>/check
```

What you must respect:

* `cf_clearance` is bound to the **egress IP and the exact User-Agent**. Reuse
  from another IP or with another UA fails verification; Umbra reports
  `verified: false` and the verification status instead of pretending.
* The target site's own cookies must travel together with `cf_clearance`.
* Cloudflare clears `cf_clearance` after roughly 30 minutes of inactivity; the
  jar's `expires_hint_s` is a hint, not a guarantee. A scheduled re-solve is the
  reliable pattern.
* reCAPTCHA / hCaptcha tokens are verified server-side with a **secret key** that
  only your backend has. Umbra therefore returns `verified: null` for them and
  says so explicitly; it cannot and does not fabricate a verification.
* Jars contain live credentials. Treat `data/jars/` as secret material; it is
  git-ignored by default.

---

## 5. How solving works (no third-party services)

1. **Detect** — fetch the page and classify it from headers, body markers and
   (later) the DOM. Cloudflare wins ties because a CF challenge wraps everything
   else. Evidence strings are kept for every decision.
2. **Browser** — a persistent Chromium profile with:
   * an init script that removes the obvious automation signals,
   * a token hook capturing `turnstile.render` / `grecaptcha` callbacks,
   * human-paced interaction and overlay dismissal.
3. **Solve**
   * *Cloudflare Turnstile*: wait for auto-pass, click the widget if needed, read
     the token, wait for `cf_clearance`.
   * *Cloudflare JS challenge*: let the challenge script run, wait for the
     interstitital to become the real page.
   * *reCAPTCHA v2*: click the anchor. If Google escalates, switch to the audio
     challenge, download it, decode with `ffmpeg`, transcribe with Vosk.
   * *reCAPTCHA v3 / Enterprise*: call `grecaptcha.execute(sitekey, {action})`
     and read the token.
   * *hCaptcha*: click the checkbox and wait for the passive pass. Image grids
     have no audio path; without a local vision model the solver says so
     plainly.
4. **Verify** — for Cloudflare, replay the request with the collected cookies
   from a clean HTTP client. Success is only reported when the target returns
   `< 400` with no challenge left.

No step sends the challenge to a third-party solver. The only network peers are
the target site, Cloudflare and Google (the same peers a normal browser talks
to), plus Google's reCAPTCHA audio endpoint for the audio path.

---

## 6. reCAPTCHA audio (optional)

The audio fallback needs three local pieces:

```bash
pip install vosk                      # or: pip install -e ".[audio]"
sudo apt install ffmpeg               # already in the Termux instructions

# 41 MB English model
mkdir -p ~/.cache/umbra
curl -L -o /tmp/model.zip \
  https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
python -c "import zipfile; zipfile.ZipFile('/tmp/model.zip').extractall('$HOME/.cache/umbra')"
```

Umbra looks for `~/.cache/umbra/vosk-model-small-en-us-0.15` or the path in
`UMBRA_VOSK_MODEL`. `umbra-solver doctor` shows whether ffmpeg, Vosk and the
model are present. If any is missing the solver returns a precise error instead
of faking an image-grid solution.

---

## 7. CLI reference

```
umbra-solver detect URL [--json] [--proxy ...]
umbra-solver solve URL [options]                 # auto-detect
umbra-solver cloudflare URL [options]
umbra-solver recaptcha URL [options] [--type v2|v2_invisible|v3|enterprise|enterprise_v2|enterprise_v3]
umbra-solver hcaptcha URL [options]
umbra-solver batch urls.txt --concurrency 2 --solver auto --out run.jsonl
umbra-solver jar list|show|check|delete [id]
umbra-solver serve [--host 0.0.0.0] [--port 8787] [--reload]
umbra-solver selftest [--live URL ...]
umbra-solver doctor
```

Solve options: `--headless`, `--timeout`, `--proxy`, `--profile`,
`--user-agent`, `--engine`, `--clicks`, `--no-verify`, `--no-audio`,
`--audio-attempts`, `--sitekey`, `--action`, `--type`, `--chromium-path`,
`--ignore-https-errors`, `--keep-open`, `--save`, `--cookies-out`, `--json`,
`--json-out FILE`.

`--json-out` is useful under `xvfb-run`, which merges stderr into stdout and
would otherwise mix debug lines with the JSON.

---

## 8. Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `UMBRA_HOST` / `UMBRA_PORT` | `127.0.0.1` / `8787` | API bind address |
| `UMBRA_MAX_CONCURRENCY` | `2` | Concurrent browser solves |
| `UMBRA_HEADLESS` | `0` | Headless browser |
| `UMBRA_ENGINE` | `auto` | `auto`, `patchright`, `playwright` |
| `UMBRA_TIMEOUT` | `60` | Default timeout |
| `UMBRA_PROXY` | none | Default proxy |
| `UMBRA_PROFILE` | `~/.cache/umbra/profile` | Persistent browser profile |
| `UMBRA_CHROMIUM_PATH` | auto | Chromium binary (Termux) |
| `UMBRA_JAR_DIR` | `data/jars` | Jar storage |
| `UMBRA_API_KEY` | none | Require `X-API-Key` (info/health stay open) |
| `UMBRA_HARD_TIMEOUT` | `2 × timeout + 60` | Watchdog: exit the process if a solve wedges (0 disables) |
| `UMBRA_VOSK_MODEL` | `~/.cache/umbra/vosk-model-small-en-us-0.15` | Audio model |
| `UMBRA_LOG_LEVEL` | `info` | API log level |

`auto` prefers Patchright (better Cloudflare pass rate) and falls back to
Playwright. Google paths force plain Playwright because Patchright's CDP patches
stop Google's loader from defining `window.grecaptcha`.

### What a blocked egress looks like

reCAPTCHA and hCaptcha judge the IP, not just the browser. When they decide an
egress is automated they stop offering a challenge at all, which no local code
can solve. Umbra reports that instead of hanging:

| `result.error` | Meaning | Time to report |
|---|---|---|
| `google_rate_limited: ... Try again later ...` | Google refused the IP; audio/image challenge unavailable | ~20 s |
| `hcaptcha_rate_limited: ... Please try again.` | hCaptcha refused the IP | ~25 s |
| `image challenge shown; no local vision model configured` | hCaptcha showed an image grid (no audio path exists) | ~25 s |
| `audio input is disabled: the challenge refused this IP/browser` | Google returned a broken challenge frame | ~20 s |

The only fixes are a residential IP (home machine / phone tethering / Termux),
a fresh browser profile, or waiting out the block. Cloudflare Turnstile does not
behave this way and keeps solving from datacenter IPs.

`https://flow.google.com/` itself carries no reCAPTCHA (it redirects to
`/about`); the Enterprise v3 path is verified against a public Enterprise demo
page — see `RESULTS.md`.

---

## 9. Tests

```bash
.venv/bin/python -m pytest -q                       # offline suite
RUN_BROWSER_TESTS=1 .venv/bin/python -m pytest tests/test_browser_flow.py -q
umbra-solver selftest                               # detection fixtures
umbra-solver selftest --live https://nowsecure.nl   # detection + real solve
```

The offline suite covers classification fixtures for every provider/type, the
API surface (GET, POST, case-insensitive paths, jobs, jars) and the browser
flow against a local mock challenge server (no internet needed).

---

## 10. Website

`site/` is a dependency-free static site — plain HTML, CSS and a single JS file.
There is no build step; it deploys as-is.

```bash
cd site
vercel --prod          # static deploy, framework preset "Other"
```

It documents the API, the supported challenge matrix (including auto-detect),
verified live results and the project's honest limits. `site/vercel.json` adds
clean URLs and basic security headers.

---

## 11. Project layout

```
UmbraSolver/
├── umbra/               package (sources below)
│   ├── models.py       Provider, ChallengeType, Detection, SolveResult, options
│   ├── detect.py       Classification for Cloudflare + reCAPTCHA + hCaptcha
│   ├── browser.py      Persistent Chromium session (Patchright/Playwright)
│   ├── turnstile.py    Turnstile widget handling and clearance wait
│   ├── solver.py       Cloudflare orchestration + verification
│   ├── google.py       reCAPTCHA v2 / invisible / v3 / Enterprise + audio
│   ├── hcaptcha.py     hCaptcha checkbox/invisible
│   ├── dispatcher.py   Auto-detect routing
│   ├── jars.py         Cookie/token persistence ("save method")
│   ├── api.py          Starlette API (GET + POST, jobs, jars)
│   ├── server.py       Uvicorn runner
│   ├── cli.py          Command line interface
│   ├── report.py       Terminal output
│   ├── selftest.py     Fixture matrix
│   ├── stealth.js      Init-script patches + token hook
│   └── fixtures/       HTML fixtures per challenge type
├── tests/              Offline + browser tests
├── examples/           Local mock challenge + reCAPTCHA demo server
├── site/               Static marketing/docs site (Vercel-ready, no build step)
├── data/jars/          Saved jars (secret)
├── Dockerfile          Railway / any Docker host (Chromium + Xvfb + Vosk)
├── docker-entrypoint.sh
├── railway.json
└── pyproject.toml
```

---

## 12. Naming, legality and publishing

* **Product name.** Use **Umbra**, not "Cloudflare Solver". "Cloudflare",
  "reCAPTCHA" and "hCaptcha" are trademarks of their owners; a descriptive path
  like `/v1/cloudflare/turnstile` is fine, but a product name built on someone
  else's mark invites trademark complaints. The README already frames Umbra as
  an independent tool.
* **Legality.** Only solve challenges on systems you own or are authorised to
  test. Bypassing a captcha on a third-party site can violate its terms of
  service and, depending on jurisdiction, computer-misuse law. Keep this
  project for your own infrastructure, QA and security testing.
* **Hugging Face.** Uploading the code is allowed in principle, but Hub content
  policy and trademark complaints can get a repo restricted or removed. Safer
  choices: keep the Umbra name, avoid "Cloudflare/reCAPTCHA bypass" in the
  title, describe the tool neutrally, and do not ship saved credentials or
  scraped data. If you want maximum safety, publish the code on your own Git
  host or as a private Space.
