"""Google reCAPTCHA solver (v2, v2 invisible, v3, Enterprise v2/v3).

Own solving only:

* v2 checkbox: click the anchor in a trusted browser. If Google escalates to
  the image grid, fall back to the audio challenge and transcribe it locally
  with Vosk. No remote solving API is contacted.
* v3: execute ``grecaptcha.execute(sitekey, {action})`` in the page and read
  the returned token.
* Enterprise: same paths through ``grecaptcha.enterprise``.

Audio transcription needs ``vosk`` and ``ffmpeg`` installed locally plus a
model on disk. Without them the solver reports the exact missing piece instead
of pretending to solve the grid.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import requests

from . import detect as detection
from .browser import BrowserSession
from .models import ChallengeType, Detection, Provider, SolveOptions, SolveResult, SolverError
from .solver import DEFAULT_UA, _requests_proxy, now_iso

log = logging.getLogger("umbra.recaptcha")

ANCHOR_SEL = 'iframe[src*="/recaptcha/api2/anchor"], iframe[src*="/recaptcha/enterprise/anchor"]'
BFRAME_HINT = ("/recaptcha/api2/bframe", "/recaptcha/enterprise/bframe")
TOKEN_JS = """
() => {
  const el = document.querySelector(
    'textarea[name="g-recaptcha-response"], #g-recaptcha-response'
  );
  return el ? el.value : null;
}
"""

DEFAULT_VOSK_DIR = Path.home() / ".cache" / "umbra" / "vosk-model-small-en-us-0.15"

# Google serves this instead of a challenge when it distrusts the IP/browser.
# Retrying cannot help: the audio button is gone and every attempt spends the
# full widget timeout. Detect it early and fail with an actionable message.
RATE_LIMIT_HINTS = (
    "try again later",
    "automated queries",
    "can't process your request",
    "cannot process your request",
    "network may be sending",
    "recaptcha failed to load",
)


class RecaptchaSolver:
    def __init__(self, options: SolveOptions | None = None):
        self.options = options or SolveOptions()

    # ------------------------------------------------------------- detect
    def _session_options(self) -> SolveOptions:
        # Patchright's CDP patches prevent Google's recaptcha loader from
        # defining window.grecaptcha, so the Google paths use plain Playwright.
        if self.options.engine in ("auto", "patchright"):
            return replace(self.options, engine="playwright")
        return self.options

    def detect(self, url: str) -> Detection:
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": self.options.user_agent or DEFAULT_UA,
        }
        try:
            resp = requests.get(
                url, headers=headers, timeout=25,
                proxies=_requests_proxy(self.options.proxy, url),
            )
            return detection.detect_recaptcha(resp.text, resp.status_code)
        except requests.RequestException as exc:
            det = Detection(provider=Provider.RECAPTCHA)
            det.evidence.append(f"preflight error: {exc}")
            det.type = ChallengeType.UNKNOWN
            return det

    # ------------------------------------------------------------- solve
    def solve(
        self,
        url: str,
        sitekey: str | None = None,
        action: str | None = None,
        kind: ChallengeType | None = None,
    ) -> SolveResult:
        started = time.time()
        result = SolveResult(
            url=url,
            provider=Provider.RECAPTCHA,
            solver="recaptcha",
            user_agent=self.options.user_agent or DEFAULT_UA,
        )
        det = self.detect(url)
        result.challenge = det
        result.status = det.status
        result.detect_ms = (time.time() - started) * 1000

        session = BrowserSession(self._session_options())
        try:
            session.start()
            page = session.new_page()
            resp = page.goto(url, wait_until="domcontentloaded",
                             timeout=int(self.options.timeout * 1000))
            status = resp.status if resp is not None else None
            headers = {k.lower(): v for k, v in resp.headers.items()} if resp is not None else {}
            live = detection.detect_page(page, status, headers)
            if live.is_recaptcha:
                det = live
            elif det.type is ChallengeType.NONE and not live.is_recaptcha:
                result.error = "no reCAPTCHA found on the page"
                return result

            result.challenge = det
            key = sitekey or self.options.sitekey or det.sitekey
            act = action or self.options.action or det.action or "verify"
            target = kind or det.type

            try:
                result.user_agent = page.evaluate("() => navigator.userAgent")
            except Exception:
                pass

            if target in (ChallengeType.RECAPTCHA_V3, ChallengeType.RECAPTCHA_ENTERPRISE_V3):
                enterprise = target.name.startswith("RECAPTCHA_ENTERPRISE")
                token = self._solve_v3(page, key, act, enterprise=enterprise)
                result.method = (
                    "grecaptcha.enterprise.execute" if enterprise
                    else "grecaptcha.execute"
                )
            else:
                token, transcript = self._solve_v2(page, key, invisible=target is ChallengeType.RECAPTCHA_V2_INVISIBLE)
                result.method = "browser"
                result.transcript = transcript

            result.token = token
            result.token_type = "recaptcha"
            result.verified = None
            result.success = bool(token)
            result.solve_ms = (time.time() - started) * 1000
            result.elapsed = time.time() - started
            if not token:
                result.error = result.error or "reCAPTCHA token not produced"
            else:
                result.solved_at = now_iso()
                result.extra["note"] = "validate the token server-side with your secret key"
            return result
        except SolverError as exc:
            result.error = str(exc)
            result.elapsed = time.time() - started
            return result
        except Exception as exc:
            result.error = f"recaptcha solve error: {exc}"
            result.elapsed = time.time() - started
            return result
        finally:
            if not self.options.keep_open:
                session.close()

    # ------------------------------------------------------------- v3
    def _solve_v3(self, page, sitekey: str | None, action: str, enterprise: bool) -> str | None:
        if not sitekey:
            raise SolverError("reCAPTCHA v3 needs a sitekey (none found on the page)")
        ns = "grecaptcha.enterprise" if enterprise else "grecaptcha"
        script = (
            "https://www.google.com/recaptcha/enterprise.js"
            if enterprise
            else "https://www.google.com/recaptcha/api.js"
        )

        loaded = page.evaluate(
            "() => { const g = window.grecaptcha; "
            f"return !!(g && g.{'enterprise.' if enterprise else ''}execute); }}"
        )
        if not loaded:
            page.add_script_tag(url=f"{script}?render={sitekey}")
            for _ in range(60):
                if page.evaluate(
                    "() => { const g = window.grecaptcha; "
                    f"return !!(g && g.{'enterprise.' if enterprise else ''}execute); }}"
                ):
                    break
                time.sleep(0.25)

        token = page.evaluate(
            """async (args) => {
                const root = window.grecaptcha;
                const g = root ? (args.enterprise ? root.enterprise : root) : null;
                if (!g) return null;
                await new Promise((r) => g.ready(r));
                return await g.execute(args.sitekey, { action: args.action });
            }""",
            {"sitekey": sitekey, "action": action, "enterprise": enterprise},
        )
        return token or None

    # ------------------------------------------------------------- v2
    def _solve_v2(self, page, sitekey: str | None, invisible: bool) -> tuple[str | None, str | None]:
        token = self._read_token(page)
        if token:
            return token, None

        self._wait_widget_ready(page)
        if invisible:
            self._trigger_invisible(page, sitekey)
        else:
            self._click_anchor(page)

        token, challenged = self._wait_token_or_challenge(page, 30)
        if token:
            return token, None
        if challenged:
            # Fail in ~2s instead of retrying the audio path until the timeout.
            self._raise_if_rate_limited(page)
        if not challenged and not invisible:
            # The first click may have landed before the widget was interactive.
            self._click_anchor(page)
            token, challenged = self._wait_token_or_challenge(page, 20)
            if token:
                return token, None
        if not challenged:
            return None, None

        transcript = self._audio_loop(page)
        token = self._read_token(page) or self._wait_token(page, 10)
        if not token:
            self._raise_if_rate_limited(page)
        return token, transcript

    def _wait_widget_ready(self, page, timeout: float = 15.0) -> None:
        """Give the async api.js time to build the anchor iframe."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if page.locator(ANCHOR_SEL).count() > 0:
                    # Wait a moment for the iframe document to render.
                    time.sleep(0.8)
                    try:
                        page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception:
                        pass
                    return
            except Exception:
                pass
            time.sleep(0.25)

    def _wait_token_or_challenge(self, page, timeout: float) -> tuple[str | None, bool]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            token = self._read_token(page)
            if token:
                return token, False
            if self._has_bframe(page):
                return None, True
            time.sleep(0.35)
        return None, self._has_bframe(page)

    def _read_token(self, page) -> str | None:
        try:
            value = page.evaluate(TOKEN_JS)
            return value or None
        except Exception:
            return None

    def _wait_token(self, page, timeout: float) -> str | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            token = self._read_token(page)
            if token:
                return token
            time.sleep(0.4)
        return None

    def _click_anchor(self, page, rounds: int = 4) -> None:
        deadline = time.time() + 20
        for _ in range(rounds):
            if time.time() > deadline:
                return
            try:
                page.wait_for_selector(ANCHOR_SEL, timeout=7000, state="attached")
            except Exception:
                pass

            clicked = False
            frame = page.frame_locator(ANCHOR_SEL)
            for sel in ("#recaptcha-anchor", ".recaptcha-checkbox-border", "span.recaptcha-checkbox"):
                try:
                    loc = frame.locator(sel)
                    if loc.count() > 0:
                        loc.first.click(timeout=3000)
                        clicked = True
                        break
                except Exception:
                    continue
            if not clicked:
                try:
                    page.locator(ANCHOR_SEL).first.click(position={"x": 28, "y": 28}, timeout=3000)
                    clicked = True
                except Exception:
                    pass

            if not clicked:
                time.sleep(0.5)
                continue
            time.sleep(1.2)
            if self._read_token(page) or self._has_bframe(page):
                return

    def _trigger_invisible(self, page, sitekey: str | None) -> None:
        try:
            page.evaluate(
                """async (sitekey) => {
                    const g = window.grecaptcha;
                    if (!g) return false;
                    try { await new Promise((r) => g.ready(r)); } catch (e) {}
                    // 1. execute the already-rendered invisible widget
                    try { await g.execute(); return true; } catch (e) {}
                    // 2. execute by sitekey (widget not rendered yet)
                    if (sitekey) {
                        try { await g.execute(sitekey); return true; } catch (e) {}
                    }
                    // 3. last resort: click the badge
                    const badge = document.querySelector('.grecaptcha-badge');
                    if (badge) { badge.click(); return true; }
                    return false;
                }""",
                sitekey,
            )
        except Exception:
            pass

    def _bframe(self, page):
        for frame in page.frames:
            if any(hint in (frame.url or "") for hint in BFRAME_HINT):
                return frame
        return None

    def _has_bframe(self, page) -> bool:
        return self._bframe(page) is not None

    # ------------------------------------------------------------- audio
    def _challenge_text(self, page) -> str:
        frame = self._bframe(page)
        return self._frame_text(frame) if frame is not None else ""

    def _frame_text(self, frame) -> str:
        if frame is None:
            return ""
        try:
            return (frame.locator("body").inner_text(timeout=1500) or "").lower()
        except Exception:
            return ""

    def _raise_if_rate_limited(self, page) -> None:
        self._raise_if_text_limited(self._challenge_text(page))

    def _raise_if_text_limited(self, text: str) -> None:
        if any(hint in text for hint in RATE_LIMIT_HINTS):
            raise SolverError(
                "google_rate_limited: Google refused this IP with 'Try again later "
                "/ automated queries'. The audio and image challenges are "
                "unavailable here, so no token can be issued. Use a residential "
                "IP (home machine / Termux) or a different egress."
            )

    def _audio_loop(self, page) -> str | None:
        if not self.options.audio_enabled:
            raise SolverError("image challenge shown and audio solving is disabled")
        transcript: str | None = None
        for attempt in range(1, max(1, self.options.audio_attempts) + 1):
            self._raise_if_rate_limited(page)
            frame = self._bframe(page)
            if frame is None:
                break
            src = self._fetch_audio(frame)
            if not src:
                break
            audio = self._download_audio(src, page)
            transcript = self._transcribe(audio)
            if not transcript:
                raise SolverError(
                    "audio transcription failed: install vosk + ffmpeg and a Vosk model "
                    "(UMBRA_VOSK_MODEL=/path/to/model)"
                )
            log.debug("attempt %d transcript: %s", attempt, transcript)
            try:
                answer = frame.locator("#audio-response")
                if not answer.is_enabled():
                    self._raise_if_text_limited(self._frame_text(frame))
                    raise SolverError(
                        "audio input is disabled: the challenge refused this "
                        "IP/browser, so no answer can be submitted"
                    )
                # Never use Playwright's 30s/60s defaults here: a disabled or
                # detached input would stall the whole solve.
                answer.fill(transcript, timeout=8000)
                frame.click("#recaptcha-verify-button", timeout=8000)
            except SolverError:
                raise
            except Exception as exc:
                raise SolverError(f"could not submit audio answer: {exc}") from exc

            if self._wait_token(page, 6):
                return transcript
            # Google answers a wrong/blocked attempt with an error banner, not a
            # new audio clip. Stop instead of burning another full timeout.
            self._raise_if_rate_limited(page)
            time.sleep(1.0)
        return transcript

    def _fetch_audio(self, frame) -> str | None:
        try:
            frame.click("#recaptcha-audio-button", timeout=5000)
        except Exception:
            pass
        for _ in range(40):
            try:
                src = frame.evaluate(
                    """() => {
                        const el = document.getElementById('audio-source');
                        return el ? (el.src || el.href || '') : '';
                    }"""
                )
                if src:
                    return src
            except Exception:
                pass
            # A blocked IP gets an error banner instead of an audio clip.
            self._raise_if_text_limited(self._frame_text(frame))
            time.sleep(0.25)
        return None

    def _download_audio(self, src: str, page) -> bytes:
        headers = {
            "User-Agent": self.options.user_agent or DEFAULT_UA,
            "Referer": "https://www.google.com/recaptcha/",
        }
        try:
            resp = requests.get(src, headers=headers, timeout=30,
                                proxies=_requests_proxy(self.options.proxy))
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise SolverError(f"audio download failed: {exc}") from exc
        content = resp.content
        if not content or b"<html" in content[:200].lower():
            raise SolverError("audio payload returned an error page (IP likely rate-limited)")
        return content

    def _transcribe(self, audio: bytes) -> str | None:
        if shutil.which("ffmpeg") is None:
            raise SolverError("ffmpeg not found; install it to decode reCAPTCHA audio")
        try:
            import vosk  # type: ignore
            import wave
        except Exception as exc:
            raise SolverError(f"vosk not installed: {exc}") from exc

        model_path = Path(
            self.options.v_os_model
            or os.environ.get("UMBRA_VOSK_MODEL", "")
            or DEFAULT_VOSK_DIR
        )
        if not model_path.exists():
            raise SolverError(
                f"Vosk model not found at {model_path}. Download "
                "vosk-model-small-en-us-0.15 and set UMBRA_VOSK_MODEL."
            )

        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "audio.mp3"
            wav = Path(tmp) / "audio.wav"
            mp3.write_bytes(audio)
            proc = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3),
                 "-ar", "16000", "-ac", "1", str(wav)],
                capture_output=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise SolverError(f"ffmpeg decode failed: {proc.stderr.decode()[:200]}")
            model = vosk.Model(str(model_path))
            rec = vosk.KaldiRecognizer(model, 16000)
            with wave.open(str(wav), "rb") as wf:
                while True:
                    data = wf.readframes(4000)
                    if not data:
                        break
                    rec.AcceptWaveform(data)
            import json as _json
            text = _json.loads(rec.FinalResult()).get("text", "")
            return text.strip() or None
