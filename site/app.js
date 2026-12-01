/* Umbra site — small, dependency-free interactions. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- header elevation ---------- */
  const header = $("[data-elevate]");
  if (header) {
    const sync = () => header.setAttribute("data-elevated", String(window.scrollY > 8));
    sync();
    window.addEventListener("scroll", sync, { passive: true });
  }

  /* ---------- year ---------- */
  const year = $("#year");
  if (year) year.textContent = String(new Date().getFullYear());

  /* ---------- console demo ---------- */
  const SAMPLES = {
    cf: {
      title: "POST /v1/CloudFlare/Turnstile",
      provider: "cloudflare · turnstile.managed",
      note: "Managed Turnstile → cf_clearance replayed against the target before success.",
      body: {
        ok: true,
        provider: "cloudflare",
        challenge: {
          type: "cloudflare.turnstile.managed",
          sitekey: "0x4AAAAAAAa8kQ2v1nRz",
          confidence: 0.82,
          status: 200,
        },
        result: {
          token_type: "cf_clearance",
          verified: true,
          verify_status: 200,
          cookie_length: 299,
        },
        timing: { elapsed_ms: 9072.4 },
      },
    },
    v3: {
      title: "POST /v1/ReCaptcha?type=v3",
      provider: "recaptcha · v3",
      note: "Invisible v3 scores — token is issued, but only the site's backend can validate it.",
      body: {
        ok: true,
        provider: "recaptcha",
        challenge: {
          type: "recaptcha.v3",
          sitekey: "6Lc_aX8qAAAAAJd2Vn4kQ9mT",
          confidence: 0.94,
          status: 200,
        },
        result: {
          token_type: "g-recaptcha-response",
          token: "03AGdBq26mQ4…Qh9K",
          token_length: 2318,
          verified: null,
        },
        timing: { elapsed_ms: 20411.0 },
      },
    },
    ent: {
      title: "POST /v1/ReCaptcha?type=enterprise",
      provider: "recaptcha · enterprise.v3",
      note: "Enterprise v3 runs enterprise.js and returns the same token field — verified on 2captcha's demo.",
      body: {
        ok: true,
        provider: "recaptcha",
        challenge: {
          type: "recaptcha.enterprise.v3",
          sitekey: "6Lel38UnAAAAAMRwKj9qLH2Ws4Tf2uTDQCyfgR6b",
          confidence: 0.91,
          status: 200,
        },
        result: {
          token_type: "g-recaptcha-response",
          token: "03AFcWeA4t7…9xLm",
          token_length: 2468,
          verified: null,
        },
        timing: { elapsed_ms: 22140.0 },
      },
    },
    hc: {
      title: "POST /v1/HCaptcha",
      provider: "hcaptcha · checkbox",
      note: "hCaptcha solves the checkbox pass locally; image grids route to the local model hook.",
      body: {
        ok: true,
        provider: "hcaptcha",
        challenge: {
          type: "hcaptcha.checkbox",
          sitekey: "10000000-ffff-ffff-ffff-000000000001",
          confidence: 0.88,
          status: 200,
        },
        result: {
          token_type: "h-captcha-response",
          token: "P1_eyJ0eXAi…7Qm4",
          token_length: 7412,
          verified: null,
        },
        timing: { elapsed_ms: 18420.0 },
      },
    },
  };

  const out = $("#console-out code");
  const consoleTitle = $(".console-title");
  const consoleProvider = $("#console-provider");
  const consoleTime = $("#console-time");
  const detectNote = $("#detect-note");
  const chips = $$(".chip[data-sample]");

  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;" };
  const escapeHTML = (s) => s.replace(/[&<>]/g, (c) => ESC[c]);

  function highlight(json) {
    return json.replace(
      /("(?:\\u[\da-fA-F]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(?:true|false)\b|\bnull\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g,
      (match) => {
        let cls = "tok-num";
        if (match.startsWith('"')) {
          cls = match.trimEnd().endsWith(":") ? "tok-key" : "tok-str";
        } else if (match === "true" || match === "false") {
          cls = "tok-bool";
        } else if (match === "null") {
          cls = "tok-null";
        }
        return `<span class="${cls}">${escapeHTML(match)}</span>`;
      }
    );
  }

  let timer = null;
  let runId = 0;

  function stop() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    runId += 1;
  }

  function renderStatic(text) {
    if (!out) return;
    out.innerHTML = `<span class="tok-wrap">${highlight(text)}</span>`;
  }

  function type(text, speed = 9) {
    if (!out) return;
    const id = ++runId;
    let i = 0;
    out.textContent = "";
    const frame = document.createElement("span");
    const caret = document.createElement("span");
    caret.className = "caret";
    caret.setAttribute("aria-hidden", "true");

    function step() {
      if (id !== runId) return;
      if (reduceMotion) {
        renderStatic(text);
        return;
      }
      i = Math.min(text.length, i + Math.max(3, Math.round(text.length / 150)));
      out.textContent = text.slice(0, i);
      out.appendChild(caret);
      if (i < text.length) {
        timer = setTimeout(step, speed);
      } else {
        caret.remove();
        renderStatic(text);
        timer = null;
      }
    }
    step();
  }

  function show(key) {
    const sample = SAMPLES[key];
    if (!sample) return;
    stop();
    chips.forEach((c) => {
      const on = c.dataset.sample === key;
      c.classList.toggle("is-active", on);
      c.setAttribute("aria-pressed", String(on));
    });
    if (consoleTitle) consoleTitle.textContent = sample.title;
    if (consoleProvider) consoleProvider.textContent = sample.provider;
    if (consoleTime) consoleTime.textContent = `${(sample.body.timing.elapsed_ms / 1000).toFixed(1)} s`;
    if (detectNote) detectNote.textContent = sample.note;

    const json = JSON.stringify(sample.body, null, 2);
    if (reduceMotion) renderStatic(json);
    else type(json);
  }

  chips.forEach((chip) => {
    chip.setAttribute("aria-pressed", String(chip.classList.contains("is-active")));
    chip.addEventListener("click", () => show(chip.dataset.sample));
  });

  if (out) show("cf");

  /* ---------- tabs ---------- */
  const tabs = $$('[role="tab"]');
  function activate(tab) {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      const panel = document.getElementById(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !on;
    });
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => activate(tab));
    tab.addEventListener("keydown", (event) => {
      const dir = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      if (!dir) return;
      event.preventDefault();
      const next = tabs[(index + dir + tabs.length) % tabs.length];
      next.focus();
      activate(next);
    });
  });

  /* ---------- copy ---------- */
  $$("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const panel = button.closest(".tab-panel");
      const code = panel ? panel.querySelector("code") : null;
      if (!code) return;
      const text = code.textContent;
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        const area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        try {
          document.execCommand("copy");
        } catch {
          /* ignore */
        }
        area.remove();
      }
      button.textContent = "Copied";
      button.dataset.copied = "true";
      setTimeout(() => {
        button.textContent = "Copy";
        delete button.dataset.copied;
      }, 1600);
    });
  });
})();
