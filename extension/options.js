const DEFAULTS = {
  backendUrl: "http://localhost:8000",
  minReadingSeconds: 15,
  blocklist: ["mail.google.com", "outlook.", "bankofamerica.", "chase.com"],
  sources: { article: true, search: true, llm_chat: true },
};

async function load() {
  const r = await chrome.storage.local.get("config");
  const cfg = { ...DEFAULTS, ...(r.config || {}) };
  document.getElementById("backendUrl").value = cfg.backendUrl;
  document.getElementById("minReadingSeconds").value = cfg.minReadingSeconds;
  document.getElementById("src-article").checked = !!cfg.sources.article;
  document.getElementById("src-search").checked = !!cfg.sources.search;
  document.getElementById("src-llm_chat").checked = !!cfg.sources.llm_chat;
  document.getElementById("blocklist").value = (cfg.blocklist || []).join("\n");
}

document.getElementById("save").addEventListener("click", async () => {
  const r = await chrome.storage.local.get("config");
  const cfg = { ...DEFAULTS, ...(r.config || {}) };
  cfg.backendUrl = document.getElementById("backendUrl").value.trim() || DEFAULTS.backendUrl;
  cfg.minReadingSeconds = Number(document.getElementById("minReadingSeconds").value) || 0;
  cfg.sources = {
    article: document.getElementById("src-article").checked,
    search: document.getElementById("src-search").checked,
    llm_chat: document.getElementById("src-llm_chat").checked,
  };
  cfg.blocklist = document
    .getElementById("blocklist")
    .value.split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  await chrome.storage.local.set({ config: cfg });
  const saved = document.getElementById("saved");
  saved.textContent = "Saved ✓";
  setTimeout(() => (saved.textContent = ""), 1500);
});

load();
