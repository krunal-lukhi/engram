// Shared helpers for all content-script readers: privacy checks, the
// visibility-gated dwell timer, content hashing, and event dispatch.
// Loaded before each specific reader (see manifest content_scripts order).

(function () {
  if (window.__LA_COMMON__) return;
  window.__LA_COMMON__ = true;

  const LA = {};

  LA.config = { minReadingSeconds: 15, blocklist: [], paused: false };

  // Pull live config from the background/storage.
  chrome.storage.local.get("config").then((r) => {
    LA.config = { ...LA.config, ...(r.config || {}) };
  });

  LA.isSensitivePage = function () {
    const host = location.hostname;
    if (location.protocol !== "http:" && location.protocol !== "https:") return true;
    if (host === "localhost" || host === "127.0.0.1") return true;
    if ((LA.config.blocklist || []).some((b) => host.includes(b))) return true;
    // Heuristic: skip pages with visible password fields (login/banking).
    if (document.querySelector('input[type="password"]')) return true;
    return false;
  };

  // Visibility-gated dwell timer.
  let activeMs = 0;
  let lastTick = document.hidden ? null : performance.now();
  const start = () => { lastTick = performance.now(); };
  const stop = () => {
    if (lastTick != null) { activeMs += performance.now() - lastTick; lastTick = null; }
  };
  document.addEventListener("visibilitychange", () => (document.hidden ? stop() : start()));
  window.addEventListener("focus", start);
  window.addEventListener("blur", stop);

  LA.readingSeconds = function () {
    if (lastTick != null) { activeMs += performance.now() - lastTick; lastTick = performance.now(); }
    return Math.round(activeMs / 1000);
  };

  let maxScroll = 0;
  window.addEventListener("scroll", () => {
    const denom = document.body.scrollHeight - window.innerHeight;
    const d = denom > 0 ? window.scrollY / denom : 0;
    if (d > maxScroll) maxScroll = Math.min(1, d);
  });
  LA.scrollDepth = () => Number(maxScroll.toFixed(2));

  // djb2 hash -> hex; enough for client-side dedup keys.
  LA.hash = function (str) {
    let h = 5381;
    for (let i = 0; i < str.length; i++) h = ((h << 5) + h + str.charCodeAt(i)) >>> 0;
    return h.toString(16);
  };

  LA.send = function (event) {
    chrome.runtime.sendMessage({ kind: "capture", event }).catch(() => {});
  };

  // Fire `fn` once when the page is being left (covers SPA + unload).
  LA.onLeave = function (fn) {
    let fired = false;
    const run = () => { if (!fired) { fired = true; try { fn(); } catch (_) {} } };
    window.addEventListener("beforeunload", run);
    window.addEventListener("pagehide", run);
    document.addEventListener("visibilitychange", () => { if (document.hidden) run(); });
  };

  window.LA = LA;
})();
