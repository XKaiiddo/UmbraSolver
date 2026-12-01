// Umbra stealth + token hook, injected before any page script runs.
(() => {
  const marker = "__umbra_installed__";
  if (window[marker]) return;
  Object.defineProperty(window, marker, { value: true });

  // --- webdriver flag -------------------------------------------------------
  try {
    Object.defineProperty(Navigator.prototype, "webdriver", {
      get: () => undefined,
      configurable: true,
    });
  } catch (_) {}

  // --- chrome runtime object -------------------------------------------------
  try {
    if (!window.chrome) {
      Object.defineProperty(window, "chrome", {
        value: { runtime: {}, loadTimes: () => {}, csi: () => {}, app: { isInstalled: false } },
        configurable: true,
      });
    }
  } catch (_) {}

  // --- permission query consistency -----------------------------------------
  try {
    const origQuery = window.navigator.permissions && window.navigator.permissions.query;
    if (origQuery) {
      window.navigator.permissions.query = (params) => {
        if (params && params.name === "notifications") {
          return Promise.resolve({ state: Notification.permission, onchange: null });
        }
        return origQuery.call(window.navigator.permissions, params);
      };
    }
  } catch (_) {}

  // --- WebGL vendor/renderer ------------------------------------------------
  try {
    const patch = (proto) => {
      if (!proto) return;
      const orig = proto.getParameter;
      proto.getParameter = function (p) {
        if (p === 37445) return "Intel Inc.";
        if (p === 37446) return "Intel Iris OpenGL Engine";
        return orig.call(this, p);
      };
    };
    patch(window.WebGLRenderingContext && window.WebGLRenderingContext.prototype);
    patch(window.WebGL2RenderingContext && window.WebGL2RenderingContext.prototype);
  } catch (_) {}

  // --- token collector -------------------------------------------------------
  const store = (window.__umbra = window.__umbra || { tokens: {}, lastToken: null, renders: 0 });

  const record = (token) => {
    if (typeof token === "string" && token.length > 16) {
      store.lastToken = token;
      const input = document.querySelector('input[name="cf-turnstile-response"]');
      if (input) store.tokens[input.name] = token;
    }
  };

  // Wrap turnstile.render when the API shows up.
  const hookTurnstile = () => {
    if (!window.turnstile || !window.turnstile.render || window.turnstile.__wrapped) return false;
    const origRender = window.turnstile.render;
    window.turnstile.render = function (el, opts) {
      store.renders += 1;
      const patched = Object.assign({}, opts || {});
      const cb = patched.callback;
      patched.callback = function (token) {
        record(token);
        try { if (cb) cb(token); } catch (_) {}
      };
      return origRender.call(this, el, patched);
    };
    window.turnstile.__wrapped = true;
    return true;
  };

  if (!hookTurnstile()) {
    let tries = 0;
    const t = setInterval(() => {
      tries += 1;
      if (hookTurnstile() || tries > 200) clearInterval(t);
    }, 50);
  }

  // Read the hidden input as the widget fills it.
  try {
    const obs = new MutationObserver(() => {
      const input = document.querySelector('input[name="cf-turnstile-response"]');
      if (input && input.value) record(input.value);
    });
    obs.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["value"] });
  } catch (_) {}
})();
