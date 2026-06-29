// LLM chat reader: per-site selector adapters + debounced MutationObserver.
// Selectors are config-like so a site redesign is a one-line fix, not a rewrite.

(function () {
  const LA = window.LA;
  if (!LA || LA.isSensitivePage()) return;

  const ADAPTERS = {
    "chatgpt.com": {
      container: "main",
      turn: "[data-message-author-role]",
      role: (el) => el.getAttribute("data-message-author-role"),
      text: (el) => el.innerText,
    },
    "claude.ai": {
      container: "main",
      turn: '[data-testid^="message"], .font-claude-message, .font-user-message',
      role: (el) => (el.className.includes("user") ? "user" : "assistant"),
      text: (el) => el.innerText,
    },
    "gemini.google.com": {
      container: "main",
      turn: "user-query, model-response",
      role: (el) => (el.tagName.toLowerCase() === "user-query" ? "user" : "assistant"),
      text: (el) => el.innerText,
    },
    "www.perplexity.ai": {
      container: "main",
      turn: '[class*="prose"], [class*="query"]',
      role: (el) => (el.className.includes("query") ? "user" : "assistant"),
      text: (el) => el.innerText,
    },
  };

  const host = Object.keys(ADAPTERS).find((h) => location.hostname.includes(h));
  if (!host) return;
  const adapter = ADAPTERS[host];

  function extractTurns() {
    const nodes = document.querySelectorAll(adapter.turn);
    const turns = [];
    nodes.forEach((el) => {
      const text = (adapter.text(el) || "").trim();
      if (text) turns.push({ role: adapter.role(el) || "assistant", text });
    });
    return turns;
  }

  let timer = null;
  function scheduleCapture() {
    clearTimeout(timer);
    timer = setTimeout(capture, 2000); // settle after streaming stops
  }

  function capture() {
    if (LA.readingSeconds() < 5) return;
    const turns = extractTurns();
    if (turns.length === 0) return;
    const joined = turns.map((t) => t.role + ":" + t.text).join("\n");
    const client_id = LA.hash("chat|" + location.pathname + "|" + LA.hash(joined));
    LA.send({
      type: "llm_chat",
      url: location.href,
      title: document.title || "LLM chat",
      client_id,
      captured_at: new Date().toISOString(),
      payload: { host, turns },
    });
  }

  const container = document.querySelector(adapter.container) || document.body;
  new MutationObserver(scheduleCapture).observe(container, {
    childList: true,
    subtree: true,
  });
  LA.onLeave(capture);
})();
