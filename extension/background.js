// Background service worker: the DURABLE OUTBOX.
//
// MV3 service workers are ephemeral (Chrome kills them after ~30s idle), so we
// never hold the send queue in memory. Events captured by content scripts are
// appended to chrome.storage.local and flushed to the local backend on an alarm
// and on demand. Failed sends stay in the outbox and retry with backoff.
// See PLAN.md §4 "Durable outbox".

const DEFAULTS = {
  backendUrl: "http://localhost:8000",
  paused: false,
  minReadingSeconds: 15,
  blocklist: ["mail.google.com", "outlook.", "bankofamerica.", "chase.com"],
  sources: { article: true, search: true, llm_chat: true },
};

const OUTBOX_KEY = "outbox";
const STATS_KEY = "stats";
const FLUSH_ALARM = "flush-outbox";

async function getConfig() {
  const stored = await chrome.storage.local.get("config");
  return { ...DEFAULTS, ...(stored.config || {}) };
}

async function getOutbox() {
  const r = await chrome.storage.local.get(OUTBOX_KEY);
  return r[OUTBOX_KEY] || [];
}

async function setOutbox(items) {
  await chrome.storage.local.set({ [OUTBOX_KEY]: items });
}

async function bumpStat(field, by = 1) {
  const r = await chrome.storage.local.get(STATS_KEY);
  const stats = r[STATS_KEY] || { captured: 0, sent: 0 };
  stats[field] = (stats[field] || 0) + by;
  await chrome.storage.local.set({ [STATS_KEY]: stats });
}

async function enqueue(event) {
  const cfg = await getConfig();
  if (cfg.paused) return;
  if (!cfg.sources[event.type]) return;

  const outbox = await getOutbox();
  // In-extension dedup: skip if this client_id is already queued.
  if (outbox.some((e) => e.client_id === event.client_id)) return;

  outbox.push(event);
  await setOutbox(outbox);
  await bumpStat("captured");
  flush(); // best-effort immediate flush
}

let flushing = false;
async function flush() {
  if (flushing) return;
  flushing = true;
  try {
    const cfg = await getConfig();
    let outbox = await getOutbox();
    if (outbox.length === 0) return;

    const batch = outbox.slice(0, 25);
    const resp = await fetch(`${cfg.backendUrl}/ingest`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ events: batch }),
    });
    if (!resp.ok) throw new Error(`ingest HTTP ${resp.status}`);
    const data = await resp.json();

    // Remove exactly what the backend accepted OR flagged as duplicate.
    const done = new Set([...(data.accepted || []), ...(data.duplicates || [])]);
    outbox = (await getOutbox()).filter((e) => !done.has(e.client_id));
    await setOutbox(outbox);
    await bumpStat("sent", (data.accepted || []).length);
  } catch (err) {
    // Backend down/offline: keep the outbox and retry on the next alarm.
    console.debug("[LA] flush deferred:", err.message);
  } finally {
    flushing = false;
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.kind === "capture" && msg.event) {
    enqueue(msg.event).then(() => sendResponse({ ok: true }));
    return true; // async response
  }
  if (msg && msg.kind === "flush") {
    flush().then(() => sendResponse({ ok: true }));
    return true;
  }
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create(FLUSH_ALARM, { periodInMinutes: 1 });
});
chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create(FLUSH_ALARM, { periodInMinutes: 1 });
});
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === FLUSH_ALARM) flush();
});
