"""Browser engine selection and hardened persistent context."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from .models import SolveOptions

log = logging.getLogger("browser")

STEALTH_JS = (Path(__file__).with_name("stealth.js")).read_text(encoding="utf-8")
DEFAULT_PROFILE = Path.home() / ".cache" / "umbra" / "profile"

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-background-networking",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-breakpad",
    "--disable-client-side-phishing-detection",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-dev-shm-usage",
    "--disable-domain-reliability",
    "--disable-features=AudioServiceOutOfProcess,IsolateOrigins,site-per-process",
    "--disable-hang-monitor",
    "--disable-ipc-flooding-protection",
    "--disable-popup-blocking",
    "--disable-prompt-on-repost",
    "--disable-renderer-backgrounding",
    "--disable-sync",
    "--force-color-profile=srgb",
    "--metrics-recording-only",
    "--no-default-browser-check",
    "--no-first-run",
    "--safebrowsing-disable-auto-update",
    "--enable-automation=false",
    "--password-store=basic",
    "--use-mock-keychain",
    "--lang=en-US",
]


def _load_sync_playwright(engine: str):
    """Return (sync_playwright, engine_name) for the best available driver."""
    if engine in ("auto", "patchright"):
        try:
            from patchright.sync_api import sync_playwright as sp  # type: ignore

            return sp, "patchright"
        except Exception as exc:  # pragma: no cover - depends on install
            if engine == "patchright":
                raise RuntimeError(f"patchright requested but not usable: {exc}") from exc
            log.debug("patchright unavailable: %s", exc)

    from playwright.sync_api import sync_playwright as sp

    return sp, "playwright"


class BrowserSession:
    """Persistent Chromium session with a stable fingerprint.

    Persistent profile matters: Cloudflare's clearance is bound to the
    browser's TLS/JS fingerprint and cookie jar. A fresh profile every run
    means a fresh trust score every run.
    """

    def __init__(self, options: SolveOptions | None = None):
        self.options = options or SolveOptions()
        self._pw = None
        self.context: Any = None
        self.engine: str | None = None
        self._profile = Path(self.options.profile_dir or DEFAULT_PROFILE)

    def __enter__(self) -> "BrowserSession":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        if self.context is not None:
            return
        sp, engine = _load_sync_playwright(self.options.engine)
        self._pw = sp().start()
        self._profile.mkdir(parents=True, exist_ok=True)

        kwargs: dict[str, Any] = {
            "user_data_dir": str(self._profile),
            "headless": self.options.headless,
            "args": LAUNCH_ARGS,
            "locale": os.environ.get("CF_LOCALE", "en-US"),
            "timezone_id": os.environ.get("CF_TIMEZONE", "America/New_York"),
            "viewport": {"width": 1366, "height": 768},
            "color_scheme": "light",
            "device_scale_factor": 1,
            "is_mobile": False,
            "has_touch": False,
            "ignore_https_errors": self.options.ignore_https_errors,
            "java_script_enabled": True,
            "chromium_sandbox": False,
        }
        if self.options.proxy:
            # Keep localhost direct: a forwarder proxy otherwise answers 405 for
            # the local demo/test server and the widget never appears.
            proxy = dict(self.options.proxy)
            proxy.setdefault("bypass", "127.0.0.1,localhost,::1")
            kwargs["proxy"] = proxy
        if self.options.user_agent:
            kwargs["user_agent"] = self.options.user_agent

        executable = self.options.chromium_path or os.environ.get("UMBRA_CHROMIUM_PATH")
        if executable:
            kwargs["executable_path"] = executable

        browser_type = self._pw.chromium
        errors: list[str] = []

        attempts = [dict(kwargs)]
        if engine == "patchright":
            # Patchright is happiest on real Chrome; fall back to bundled Chromium.
            attempts.insert(0, {**kwargs, "channel": "chrome"})

        for attempt in attempts:
            try:
                self.context = browser_type.launch_persistent_context(**attempt)
                break
            except Exception as exc:
                errors.append(str(exc).splitlines()[0] if str(exc) else repr(exc))

        if self.context is None:
            self._pw.stop()
            self._pw = None
            raise RuntimeError("browser launch failed: " + " | ".join(errors))

        self.engine = engine
        self.context.add_init_script(STEALTH_JS)
        self.context.set_default_timeout(int(self.options.timeout * 1000))
        log.debug("engine=%s profile=%s", engine, self._profile)

    def new_page(self, url: str | None = None):
        if self.context is None:
            raise RuntimeError("session not started")
        page = self.context.pages[0] if self.context.pages else self.context.new_page()
        page.set_default_timeout(int(self.options.timeout * 1000))
        if url:
            page.goto(url, wait_until="domcontentloaded", timeout=int(self.options.timeout * 1000))
        return page

    def cookies(self) -> list[dict[str, Any]]:
        return self.context.cookies() if self.context else []

    def close(self) -> None:
        try:
            if self.context is not None:
                self.context.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self.context = None
        self._pw = None
