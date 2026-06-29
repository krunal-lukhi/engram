const DEFAULTS = { backendUrl: "http://localhost:8000", paused: false };

async function getConfig() {
  const r = await chrome.storage.local.get("config");
  return { ...DEFAULTS, ...(r.config || {}) };
}

async function refresh() {
  const cfg = await getConfig();
  const { stats, outbox } = await chrome.storage.local.get(["stats", "outbox"]);
  document.getElementById("captured").textContent = (stats && stats.captured) || 0;
  document.getElementById("sent").textContent = (stats && stats.sent) || 0;
  document.getElementById("queued").textContent = (outbox && outbox.length) || 0;
  document.getElementById("pause").checked = !!cfg.paused;

  const badge = document.getElementById("backend");
  try {
    const resp = await fetch(`${cfg.backendUrl}/health`, { cache: "no-store" });
    const ok = resp.ok && (await resp.json()).status === "ok";
    badge.textContent = ok ? "online" : "degraded";
    badge.className = "pill " + (ok ? "ok" : "down");
  } catch {
    badge.textContent = "offline";
    badge.className = "pill down";
  }
}

document.getElementById("pause").addEventListener("change", async (e) => {
  const cfg = await getConfig();
  cfg.paused = e.target.checked;
  await chrome.storage.local.set({ config: cfg });
});

document.getElementById("flush").addEventListener("click", () => {
  chrome.runtime.sendMessage({ kind: "flush" }).then(refresh);
});

document.getElementById("opts").addEventListener("click", () => {
  chrome.runtime.openOptionsPage();
});

refresh();
