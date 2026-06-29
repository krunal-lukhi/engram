# Learning Assistant — Chrome Extension

Captures what you read (articles, Google searches, LLM chats) and ships it to
your local backend via a **durable outbox** (survives the MV3 service worker
being killed, browser restarts, and a temporarily-offline backend).

## Load it (unpacked)
1. Start the backend (see `../backend/README.md`).
2. Open `chrome://extensions`, enable **Developer mode**.
3. Click **Load unpacked** and select this `extension/` folder.
4. Click the toolbar icon → confirm **Backend: online**.

## What works in Phase 0
- Manifest V3 + content scripts for article / search / LLM-chat pages.
- Visibility-gated **dwell timer** + scroll depth (ignores background tabs / quick bounces).
- **Durable outbox** (`chrome.storage.local`) flushed on a 1-minute alarm and on demand.
- Privacy: pause toggle, domain blocklist, password-field/incognito/localhost skips.
- Popup (status, counts, pause, flush) and options page.

## Phase 1 (next)
- Swap the lightweight article extractor for bundled **Readability.js**.
- Harden per-site LLM-chat selectors; richer search click correlation via `webNavigation`.
- Move to a TS + Vite (CRXJS) build (per PLAN.md §10).

## Layout
```
manifest.json
background.js        # durable outbox + flush + alarms
readers/
  common.js          # dwell timer, privacy checks, hashing, dispatch
  article.js         # article/blog capture
  search.js          # Google search capture
  llmchat.js         # per-site LLM chat adapters
popup.html / popup.js
options.html / options.js
```
