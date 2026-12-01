"""Turnstile widget interaction and clearance waiting."""

from __future__ import annotations

import logging
import random
import time

log = logging.getLogger("turnstile")

IFRAME_SEL = 'iframe[src*="challenges.cloudflare.com"]'
TOKEN_INPUT = 'input[name="cf-turnstile-response"]'


def read_token(page) -> str | None:
    try:
        token = page.evaluate(
            """() => {
                const st = window.__umbra;
                if (st && st.lastToken) return st.lastToken;
                const input = document.querySelector('input[name="cf-turnstile-response"]');
                return input && input.value ? input.value : null;
            }"""
        )
        if token:
            return token
    except Exception:
        pass
    try:
        value = page.input_value(TOKEN_INPUT, timeout=500)
        return value or None
    except Exception:
        return None


def has_widget(page) -> bool:
    try:
        return page.locator(IFRAME_SEL).count() > 0
    except Exception:
        return False


def _human_click_at(page, x: float, y: float) -> None:
    steps = random.randint(8, 18)
    page.mouse.move(x, y, steps=steps)
    time.sleep(random.uniform(0.05, 0.18))
    page.mouse.down()
    time.sleep(random.uniform(0.05, 0.12))
    page.mouse.up()


def click_checkbox(page) -> bool:
    """Click the Turnstile checkbox. Returns True if a click was issued."""
    # 1. Standard DOM checkbox inside the widget iframe.
    try:
        frame = page.frame_locator(IFRAME_SEL)
        box = frame.locator('input[type="checkbox"]')
        if box.count() > 0:
            box.first.click(timeout=1500)
            return True
    except Exception:
        pass

    # 2. Label / stage wrapper inside the iframe.
    try:
        frame = page.frame_locator(IFRAME_SEL)
        for sel in ("#challenge-stage", ".cb-lb", "label", "body"):
            loc = frame.locator(sel)
            if loc.count() > 0:
                loc.first.click(position={"x": 30, "y": 30}, timeout=1200)
                return True
    except Exception:
        pass

    # 3. Coordinate click: widget's checkbox sits ~30px in from the frame edge.
    try:
        bb = page.locator(IFRAME_SEL).first.bounding_box()
        if bb:
            _human_click_at(page, bb["x"] + 30 + random.uniform(-2, 2), bb["y"] + bb["height"] / 2)
            return True
    except Exception:
        pass

    # 4. Managed challenges render the stage in the main document.
    try:
        stage = page.locator("#challenge-stage")
        if stage.count() > 0:
            stage.first.click(timeout=1200)
            return True
    except Exception:
        pass

    return False


def wait_for_clearance(
    page,
    timeout: float = 45.0,
    click_limit: int = 12,
    require_token: bool = False,
) -> tuple[str | None, bool]:
    """Wait until a Turnstile token or cf_clearance appears.

    Returns (token, cleared). ``cleared`` is True when the challenge visibly
    moved on (URL change or cf_clearance cookie), even if no token was read.
    """
    deadline = time.time() + timeout
    clicks = 0
    last_click = 0.0
    cleared = False

    while time.time() < deadline:
        token = read_token(page)
        if token:
            return token, True

        try:
            cookies = {c["name"]: c["value"] for c in page.context.cookies()}
            if "cf_clearance" in cookies:
                cleared = True
        except Exception:
            pass

        try:
            url = page.url
            title = page.title()
            on_challenge = (
                "/cdn-cgi/challenge-platform/" in url
                or "just a moment" in (title or "").lower()
                or "attention required" in (title or "").lower()
            )
            if not on_challenge and cleared:
                return None, True
        except Exception:
            pass

        now = time.time()
        if clicks < click_limit and now - last_click > 2.5 and has_widget(page):
            if click_checkbox(page):
                clicks += 1
                last_click = now
                log.debug("checkbox click %d", clicks)

        time.sleep(0.35)

    return read_token(page), cleared


def dismiss_overlays(page) -> None:
    """Remove consent / cookie banners that can intercept widget clicks."""
    script = """
    (() => {
      const killers = [
        '[id*="cookie"]', '[class*="cookie"]', '[id*="consent"]',
        '[class*="consent"]', '[aria-label*="cookie" i]'
      ];
      for (const sel of killers) {
        document.querySelectorAll(sel).forEach(el => {
          try { el.style.display = 'none'; } catch (e) {}
        });
      }
    })();
    """
    try:
        page.evaluate(script)
    except Exception:
        pass
