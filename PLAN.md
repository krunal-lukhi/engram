# Learning Assistant — Plan & Spec

A personal system that watches what you read in Chrome (articles, blogs, Google searches, LLM chats), turns it into durable knowledge, quizzes you with spaced repetition (dashboard **and** WhatsApp), tracks what you've mastered vs. your weak areas, and goes deeper on topics once you've shown you've learned them.

---

## 1. Goals & Non-Goals

### Goals
- **Capture** everything you read in Chrome: articles/blogs, Google searches (query + clicked results), and LLM conversations (ChatGPT, Claude, Gemini, Perplexity, etc.).
- **Understand** each page: distill it into concise *knowledge items* (atomic facts/concepts) tagged by topic.
- **Remember**: store knowledge locally and never forget it.
- **Quiz periodically** using spaced repetition, delivered via a **local dashboard** and **WhatsApp** (for when you're traveling).
- **Model your knowledge**: track mastered topics, weak areas, and overall progress.
- **Go deeper**: when mastery of a topic is high, generate harder questions / suggest advanced material.
- **Be durable**: never lose captured data or in-flight work — every multi-step flow is crash-safe and resumable.
- **Stay mostly autonomous**: a few lightweight, optional human-in-the-loop gates (e.g. approving a deep dive), not constant prompting.

### Non-Goals (v1)
- No multi-device sync / cloud account (data is local-only by your choice).
- No mobile app (WhatsApp covers the on-the-go case).
- No tracking outside Chrome (no Safari/Firefox in v1).
- No team/sharing features.

---

## 2. Key Decisions (from our discussion)

| Decision | Choice |
|---|---|
| LLM provider | **Pluggable** — abstraction layer; **start with local Ollama**, swap freely (OpenAI / Anthropic) |
| Embeddings / vectors | **`sqlite-vec`** (embedded, single-file) + Ollama `nomic-embed-text`; no dedicated vector DB |
| Data privacy | **Local-only** — SQLite + local backend on your machine |
| Quiz delivery | **Dashboard** first; **WhatsApp deferred to Phase 5** (optional module) |
| Capture scope | **Everything** — articles, searches, LLM chats |
| First step | **This spec**, then build |

### Privacy nuance (important)
- All *learning data* (pages, summaries, knowledge items, scores) stays in a local **SQLite** DB on your machine.
- **WhatsApp requires a relay** (Meta WhatsApp Cloud API or Twilio). When a quiz is sent, the *question text and your answer* transit that provider. No raw browsing history leaves your machine.
- WhatsApp is an **optional module**. The system is fully functional with just the dashboard if you never enable it.

---

## 3. High-Level Architecture

```
┌──────────────────────┐      ┌──────────────────────────────────────────────┐
│   Chrome Extension    │      │             Local Backend (FastAPI)             │
│  (Manifest V3)        │      │                                                │
│                       │ HTTP │  ┌──────────┐    LangGraph durable flows        │
│ • content scripts     │─────▶│  │ Ingest   │──▶ ┌──────────────────────────┐  │
│   (article/search/    │      │  │ API      │    │ Ingest graph             │  │
│    LLM-chat readers)  │      │  └──────────┘    │ Quiz/Review graph        │  │
│ • background worker   │◀─────│  ┌──────────┐    │ Deep-dive agent (§6.5)   │  │
│ • popup + options     │ poll │  │ Quiz/HITL│    └────────────┬─────────────┘  │
└──────────────────────┘      │  │ API      │                 ▼                 │
                               │  └──────────┘    ┌──────────────────────────┐  │
┌──────────────────────┐      │  ┌──────────┐    │  SQLite (one file)        │  │
│  Dashboard (web UI)   │◀────▶│  │ APSched  │──▶ │  relational + sqlite-vec  │  │
│  React + Vite         │      │  │ (trigger)│    │  + LangGraph checkpoints  │  │
│  + runs/HITL inbox    │      │  └──────────┘    │  + runs / hitl_tasks      │  │
└──────────────────────┘      │  ┌──────────────┐└──────────────────────────┘  │
                               │  │ WhatsApp mod │  (optional, Phase 5)          │
                               │  └──────────────┘                              │
                               └──────────────────────────────────────────────┘
                                              ▲
                                              │ webhook reply ⇒ resumes interrupted graph
                                     ┌────────┴─────────┐
                                     │ WhatsApp provider │ (Cloud API / Twilio)
                                     └───────────────────┘
```
Every multi-step flow is a **durable LangGraph** checkpointed into SQLite; APScheduler only *triggers* runs. Crashes resume from the last checkpoint; `interrupt()` gates surface in the dashboard's HITL inbox.

**Three deployables:**
1. **Chrome extension** (Manifest V3, TypeScript) — capture layer.
2. **Backend** (Python + FastAPI) — ingest, LLM processing, storage, scheduling, quiz logic, WhatsApp.
3. **Dashboard** (React + Vite + Tailwind) — review knowledge, take quizzes, see progress, configure settings.

Everything runs locally (e.g. `localhost:8000` backend, `localhost:5173` dashboard). The extension talks to the local backend.

---

## 4. Capture Layer (Chrome Extension)

### What gets captured
| Source | Trigger | Data captured |
|---|---|---|
| **Articles/blogs** | Page stays in foreground > N seconds (default 15s) and has article-like content | URL, title, author, main text (via Readability), reading time, scroll depth |
| **Google searches** | URL matches `google.com/search` | query, result links shown, which links you clicked |
| **LLM chats** | URL matches known hosts (chatgpt.com, claude.ai, gemini.google.com, perplexity.ai) | conversation turns (your prompts + model answers), title |

### Extension structure (Manifest V3)
```json
{
  "manifest_version": 3,
  "permissions": ["tabs", "activeTab", "scripting", "storage", "alarms", "webNavigation"],
  "host_permissions": ["http://localhost:8000/*"],
  "background": { "service_worker": "background.js", "type": "module" },
  "content_scripts": [
    { "matches": ["<all_urls>"], "js": ["readers/article.js"], "run_at": "document_idle" },
    { "matches": ["*://www.google.com/search*"], "js": ["readers/search.js"] },
    { "matches": ["*://chatgpt.com/*","*://claude.ai/*","*://gemini.google.com/*","*://www.perplexity.ai/*"],
      "js": ["readers/llmchat.js"] }
  ]
}
```
- **Content scripts** run *inside* the page — the only way to see real reading content, dwell time, and scroll. (`chrome.history` gives URLs/titles only, so it's insufficient.)
- **Background service worker** receives events and ships them to the backend.
- **Popup**: today's capture count, "pause capture" toggle, quick-quiz button.
- **Options page**: domain blocklist, min reading time, enable/disable each source, backend URL.
- `webNavigation` is used to catch SPA route changes (LLM chats) and search→result navigation.

### Detecting actual reading (not just an open tab)
Each content script runs a **dwell timer gated by page visibility**, so background tabs and quick bounces are ignored:
```js
let activeMs = 0, lastTick = null;
const start = () => { lastTick = performance.now(); };
const stop  = () => { if (lastTick) { activeMs += performance.now() - lastTick; lastTick = null; } };
document.addEventListener('visibilitychange', () => document.hidden ? stop() : start());
window.addEventListener('focus', start);
window.addEventListener('blur', stop);
window.addEventListener('beforeunload', () => { stop(); maybeCapture(); });
```
`maybeCapture()` fires only if `activeMs > threshold` (default 15s). **Max scroll depth** is recorded as an extra "really read it" signal.

### Capture strategies (per source)
**1. Articles/blogs — Mozilla Readability.js** (same lib as Firefox Reader Mode):
```js
import { Readability } from '@mozilla/readability';
const parsed = new Readability(document.cloneNode(true)).parse(); // {title, byline, textContent, length, excerpt}
const isArticle = (parsed && parsed.length > 1000)
  || document.querySelector('article')
  || document.querySelector('meta[property="og:type"][content="article"]');
```
Fallback when extraction is poor (paywalls/JS-heavy): capture title + URL + any user-selected text instead of full content.

**2. Google searches — query + clicked results.** Read `?q=` and listen for result clicks before navigation; backstop with `webNavigation` correlation (results page → external site):
```js
const query = new URL(location.href).searchParams.get('q');
document.addEventListener('click', (e) => {
  const a = e.target.closest('#search a');
  if (a) send({ type: 'search_click', query, clicked: a.href });
}, true);
```

**3. LLM chats — `MutationObserver` + per-site adapters.** SPAs stream content, so we watch the conversation container (debounced until the response settles). Selectors live in a per-site config so a site redesign is a config fix, not a logic change:
```js
const adapters = {
  'chatgpt.com': { turn: '[data-message-author-role]', role: el => el.getAttribute('data-message-author-role') },
  'claude.ai':   { turn: '[data-testid^="message"]', role: /* ... */ },
  // gemini, perplexity ...
};
new MutationObserver(debounce(extractConversation, 2000)).observe(chatContainer, { childList: true, subtree: true });
```

### Durable outbox (MV3-safe delivery)
**MV3 service workers are ephemeral** (Chrome kills them after ~30s idle), so an in-memory queue would lose events. Delivery is durable:
1. Content script → `chrome.runtime.sendMessage(event)`.
2. Background worker appends to an **outbox in `chrome.storage.local`** (survives worker death + browser restart).
3. A `chrome.alarms` timer (+ on-event flush) POSTs batches to `http://localhost:8000/ingest`.
4. Success → remove from outbox; failure (backend down/offline) → **keep + retry with backoff**.

So capture keeps working when the backend is off; events drain when it returns — mirroring the server-side "persist-input-first, nothing lost" principle.

### Privacy controls (checked before any capture)
- **Global pause** toggle (popup, in `chrome.storage`).
- **Domain blocklist** — banking/email/adult by default + your additions.
- **Incognito** windows never captured.
- **Non-http(s)** / `chrome://` / `localhost` pages skipped.
- Pages with visible **password fields** skipped by default (login/banking heuristic).

### Dedup & noise control
- Ignore tabs open < threshold; ignore reloads.
- Hash normalized content (title + main text) in-extension; don't re-send a recently-sent hash. (Backend then does heavier *semantic* dedup via sqlite-vec for near-dupes across different URLs.)

> **Known caveats:** LLM-chat DOM selectors need occasional upkeep when sites redesign; Readability isn't perfect on every page (paywalled/JS-heavy) → graceful fallback to title + URL + selected text.

### Capture event schema (POST /ingest)
Batches of events; envelope is shared, `payload` varies by `type`. `client_id` is the in-extension content hash for idempotent dedup.
```json
{
  "events": [
    {
      "type": "article",
      "url": "https://...",
      "title": "...",
      "client_id": "sha256(title+text)",
      "captured_at": "ISO-8601",
      "payload": {
        "text": "main extracted content",
        "meta": { "author": "...", "reading_seconds": 120, "scroll_depth": 0.8 }
      }
    },
    {
      "type": "search",
      "url": "https://www.google.com/search?q=...",
      "client_id": "...",
      "captured_at": "ISO-8601",
      "payload": { "query": "rag chunking strategies", "clicked": ["https://a...","https://b..."] }
    },
    {
      "type": "llm_chat",
      "url": "https://chatgpt.com/c/...",
      "title": "conversation title",
      "client_id": "...",
      "captured_at": "ISO-8601",
      "payload": {
        "host": "chatgpt.com",
        "turns": [ { "role": "user", "text": "..." }, { "role": "assistant", "text": "..." } ]
      }
    }
  ]
}
```
The backend responds with the `client_id`s it accepted so the extension can clear exactly those from its outbox (at-least-once delivery + idempotent ingest = no dupes, no loss).

---

## 5. Processing Pipeline (Backend)

When a capture event arrives:

1. **Persist raw** capture (so we never lose source data).
2. **Full-article fetch (enrichment):** for `article` captures, fetch the page from its URL server-side and extract the *complete* main content + metadata (author, date, sitename) with **trafilatura** — rather than relying on the partial/visible text the extension scraped. The full body replaces the snippet; pages that can't be fetched (login/JS-walled) fall back to the captured text. Marked `fetched_full` so reprocessing won't refetch.
3. **Clean/normalize** text; skip if too short or exact duplicate (content hash).
3. **Semantic dedup**: embed the cleaned text and check `sqlite-vec` for a near-duplicate of an existing document (cosine similarity above a threshold). If found, link to the existing document instead of re-processing (catches "same article, different URL").
4. **LLM extraction** (via pluggable provider) produces structured output:
   - `summary` (2–4 sentences)
   - `knowledge_items[]`: atomic concepts, each `{ concept, explanation, importance }`
   - `topics[]`: normalized topic tags (e.g. `llm/rag`, `python/asyncio`)
   - `difficulty`: estimated level (beginner/intermediate/advanced)
5. **Embed knowledge items & topics**: generate embeddings for each knowledge item and each extracted topic name; store them in `sqlite-vec`.
6. **Topic resolution**: map each extracted topic onto the growing **topic tree** by embedding similarity — if a near-identical topic exists, merge into it; otherwise create a new node (prevents "RAG" / "Retrieval-Augmented Generation" sprawl).
7. **Create review cards**: each knowledge item becomes a spaced-repetition card with an initial schedule.
8. **Update knowledge model**: link card → topic; recompute topic mastery.

All LLM/embedding calls go through a single `LLMProvider` interface so you can switch OpenAI ↔ Anthropic ↔ Ollama by changing config. Embeddings default to Ollama `nomic-embed-text` (local, free, private).

```python
class LLMProvider(Protocol):
    def complete(self, system: str, user: str, schema: dict | None) -> dict | str: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...
```

---

## 5.5. Embeddings & Vector Search

Vector search is first-class in this system. We do **not** use a dedicated vector DB (Qdrant/Pinecone/Weaviate) — those are built for millions of vectors and multi-tenant scale, and a standalone service conflicts with the local-only, single-file goal. For one user generating thousands–tens-of-thousands of items, an **embedded** vector store is the right fit.

### Why we need vectors (use cases)
1. **Topic deduplication** — merge synonymous topics ("RAG" ≈ "Retrieval-Augmented Generation") so mastery scores don't fragment across duplicate topics. *(biggest payoff)*
2. **Semantic capture dedup** — catch the same content read via different URLs, which content-hashing misses.
3. **Linking new reading to existing knowledge** — surface "you've seen this concept before" connections.
4. **Retrieval for quiz + "go deeper"** — pull the most semantically relevant knowledge items as context when generating questions or escalating difficulty (RAG over your own knowledge base).
5. **Dashboard semantic search** — find everything you've read about a topic by meaning, not keywords.

### Stack
- **`sqlite-vec`** — vector search *inside* the same SQLite file as the rest of the data. One DB, no extra service, transactional with relational rows.
- **Embedding model: Ollama `nomic-embed-text`** (768-dim) by default — local, free, private. Pluggable via the `LLMProvider.embed()` interface, so OpenAI/Anthropic embeddings can be swapped in by config.
- Embeddings generated for: **document text** (dedup), **knowledge items** (retrieval), and **topic names** (topic resolution).

### Alternatives considered
| Option | Verdict |
|---|---|
| `sqlite-vec` | **Chosen** — single local file, simplest, matches local-only goal |
| LanceDB / Chroma | Fine but adds a second data store/dependency |
| FAISS | In-process index only; we'd manage persistence/IDs by hand |
| Qdrant / Pinecone / Weaviate / Milvus | Overkill / server or cloud — conflicts with local-only |

> Note: vectors come online in **Phase 2** (topic resolution + semantic dedup). Phase 0/1 don't need them.

---

## 5.6. LLM Orchestration & Frameworks

**Decision: LangGraph is the durable execution layer for every stateful/multi-step flow.** Because we require (a) durability — no work lost on crash/restart, everything resumable — and (b) lightweight human-in-the-loop gates, those are precisely LangGraph's core primitives (checkpointed state + `interrupt()`), so we standardize on it rather than hand-rolling durability per flow.

**What is and isn't a graph:**
- **Graphs (durable):** any flow that spans multiple steps, can fail midway, runs long, or has a human gate → **ingest/processing**, **quiz/review (incl. WhatsApp)**, **deep-dive research agent**, **scheduled jobs**. Each is a LangGraph with `SqliteSaver` checkpointing into the same SQLite file, keyed by a stable `thread_id`.
- **Plain functions (called inside nodes):** trivial pure helpers — content hashing, text cleaning, a single structured LLM call, a single embedding. No ceremony where there's nothing to orchestrate.

**The call layer inside nodes uses LangChain chat models** (one ecosystem with LangGraph — no separate model-abstraction layer):
- **LangChain chat models** — `init_chat_model(...)` / `ChatOllama` / `ChatOpenAI` / `ChatAnthropic` behind our `LLMProvider` seam; switch providers via config.
- **`.with_structured_output(schema)`** — native Pydantic/JSON-schema-constrained outputs for extraction & grading (replaces a separate structured-output lib).
- Native **tool-calling + streaming** message abstractions, which the deep-dive agent's tools (§6.5) rely on.
- **Observability** — one tracing layer (**LangSmith**, or self-hosted **Langfuse**) wired once, so every node/flow is traceable uniformly.

So: LangGraph for *durability + HITL + orchestration*; LangChain chat models for the *actual model calls + structured outputs* within nodes; everything still runs on local Ollama by default and stays in one SQLite file. The `LLMProvider` seam keeps even this swappable.

See §5.7 for the cross-cutting durability & HITL model.

---

## 5.7. Durability & Human-in-the-Loop (cross-cutting)

### Durability — nothing is lost, everything resumes
- **Persist-input-first:** every external input (a capture, a WhatsApp reply, a scheduled trigger) is written to SQLite *before* processing. The raw row is the durable source of truth.
- **Checkpointed graphs:** each flow is a LangGraph compiled with `SqliteSaver`. State is snapshotted after every node, so a crash/restart resumes from the last completed node — no re-running expensive LLM calls already done.
- **Idempotent nodes:** nodes key their writes by stable IDs (capture id, card id, run id) so a resumed/retried node can't create duplicates.
- **Bounded retries + dead-letter:** transient failures (LLM/network) retry with backoff; permanent failures park the run in a `failed` state visible on the dashboard for manual retry — never silently dropped.
- **Stable `thread_id`s:** e.g. `ingest:{capture_id}`, `quiz:{session_id}`, `deepdive:{topic_id}`, `wa:{phone}:{session_id}` — so any flow is resumable/inspectable by id.

### Human-in-the-loop — small, deliberate, toggleable
Default to **autonomous** with a few optional `interrupt()` gates (each a setting, default off except the deep-dive gate):
| Gate | Where | Default |
|---|---|---|
| **Deep-dive approval** ("you've got X — ready for Y?") | before committing a deep dive (§6.5) | **on** |
| **Card review** (approve/edit auto-generated cards before they enter rotation) | end of processing graph | off |
| **Capture confirmation** (confirm a sensitive page before storing) | start of ingest graph | off |
| **Failed-run retry** (you decide to retry/discard a parked run) | on failure | on (it's just a button) |

An interrupt pauses the graph and surfaces a task on the dashboard (and optionally WhatsApp); accepting/declining resumes the exact checkpointed run. Because state is durable, gates can sit pending indefinitely without losing progress.

---

## 6. Knowledge Model & "Going Deeper"

### Topic mastery
Each topic has a rolling **mastery score (0–1)** computed from:
- quiz accuracy on its cards,
- recency (decays over time → resurfaces via spaced repetition),
- number of distinct sources read,
- card difficulty answered correctly.

### Weak areas
Topics with low mastery **or** high error rate **or** overdue cards bubble to the top of a "Focus" list on the dashboard.

### Going deeper (the smart part)
When a topic's mastery crosses a threshold (e.g. > 0.8 with ≥ N cards answered correctly), the system kicks off the **Deep-Dive Research Agent** (§6.5) rather than just bumping difficulty. At a high level it:
- assesses what you already know on the topic,
- finds the natural next-level subtopics and gaps,
- researches them (web + your own KB),
- synthesizes new advanced knowledge items + harder questions, and
- asks "you've got X down — ready for Y?" before committing the deep dive.

---

## 6.5. Deep-Dive Research Agent (LangGraph)

A stateful, cyclic agent that turns a *mastered* topic into a deeper learning path. This is the one flow worth a real agent framework because it loops, branches, uses tools, and benefits from checkpointing + human approval.

### Trigger
Scheduler detects `topic.mastery > threshold` with enough correctly-answered cards → enqueues a deep-dive run for that topic (de-duplicated so a topic isn't researched repeatedly).

### Tools the agent can call
| Tool | Purpose | Notes |
|---|---|---|
| `kb_search(query)` | Retrieve what you already know (`sqlite-vec` over knowledge items) | Local, always available |
| `web_search(query)` | Find advanced material on a gap | **Outbound network** — optional, can be disabled to stay fully offline |
| `fetch_url(url)` | Pull + clean an article (server-side Readability) | Outbound; reuses the capture extractor |
| `gen_items(text)` | LLM → advanced knowledge items | via `LLMProvider` |
| `gen_questions(item, level)` | LLM → application/synthesis questions | harder than recall |

> **Privacy note:** the agent's *research* (web_search/fetch_url) makes outbound requests to public pages — but only public queries leave the machine, and all results/knowledge are stored locally. If you disable web research, the agent runs purely on your local KB + the model's own knowledge.

### Graph (nodes & flow)
```
        ┌────────┐
        │ assess │  retrieve known items + mastery; summarize current understanding
        └───┬────┘
            ▼
      ┌───────────┐
      │ plan_gaps │  LLM proposes next-level subtopics / open questions
      └─────┬─────┘
            ▼
      ┌──────────┐   (tool node: web_search + fetch_url and/or kb_search)
      │ research │   gather material for the chosen gap
      └────┬─────┘
           ▼
     ┌────────────┐
     │ synthesize │  → advanced knowledge_items + harder questions
     └─────┬──────┘
           ▼
      ┌──────────┐   coverage/quality good?  ── no ──┐ (loop, bounded by max_iters)
      │ evaluate │ ─────────────────────────────────┘ → back to plan_gaps
      └────┬─────┘
           │ yes
           ▼
   ┌───────────────┐   human-in-the-loop INTERRUPT:
   │ await_approval│   "ready for Y?" surfaced on dashboard; user accepts/declines
   └───────┬───────┘
           ▼
       ┌────────┐
       │ commit │  persist new items, embeddings, cards (level=advanced), schedule
       └────────┘
```

### State (`AgentState`)
`topic`, `mastery`, `known_items[]`, `target_gaps[]`, `gathered_sources[]`, `new_items[]`, `new_questions[]`, `iterations`, `max_iterations`, `decision`.

### Why LangGraph specifically
- **Cyclic + conditional edges** — the plan → research → synthesize → evaluate loop with a bounded retry is exactly its model.
- **Checkpointing** via `SqliteSaver` into the **same SQLite file** — agent runs are durable/resumable and stay local.
- **Human-in-the-loop interrupts** — the `await_approval` node pauses the graph; the dashboard shows the proposed deep dive and resumes on accept. (This is clunky to hand-roll.)
- Still provider-agnostic: nodes call our `LLMProvider`, so Ollama/OpenAI/Anthropic all work.

> Alternative considered: **PydanticAI** agent/graph. Comparable; LangGraph chosen for its mature checkpointing + interrupt primitives, which we also rely on for the other durable flows (§5.6/§5.7). This agent is the most complex graph but not the only one.

---

## 7. Spaced Repetition & Scheduling

- Algorithm: **FSRS** (modern, accurate) or **SM-2** (simpler) — start with SM-2 for v1, FSRS-ready interface.
- Each card has `due_at`, `interval`, `ease`, `reps`, `lapses`.
- **APScheduler** is only the *trigger* — it fires on cadence and **enqueues a durable run** (writes a `runs` row + starts the graph thread). It never holds important state itself, so a missed/﻿crashed tick can't lose a session: the run row is the durable record and is picked up/resumed on restart.
- On each tick the scheduler: finds due cards → creates a quiz-session run → starts the **Quiz/Review graph** (dashboard and/or WhatsApp) → and enqueues any **deep-dive runs** for newly-mastered topics.
- Configurable cadence (e.g. morning + evening, or every N hours).
- **Startup recovery:** on boot, the backend scans for unfinished `runs` and resumes their graphs from the last checkpoint.

---

## 8. Quiz Delivery (durable graphs)

Both delivery channels are the **same durable Quiz/Review graph** with a different I/O adapter; state is checkpointed so an interrupted session resumes exactly where it left off.

Graph: `load_session → present_question → [interrupt: await answer] → grade → update_card+review → (next question | finish)`, checkpointed per `thread_id = quiz:{session_id}` (or `wa:{phone}:{session_id}`).

### Dashboard quizzes
- "Review now" page presents due cards (recall, MCQ, or short-answer).
- The `await answer` interrupt is satisfied by the UI POSTing your answer; the graph resumes, LLM **grades free-text** + gives feedback, you can self-rate (Again/Hard/Good/Easy) feeding the scheduler.

### WhatsApp quizzes (optional module, Phase 5)
- Same graph; the `await answer` **interrupt** is satisfied by an **inbound webhook** carrying your WhatsApp reply — so a quiz can sit pending for hours while you travel and resume the moment you reply, with zero lost state.
- Local-only constraint → backend must be reachable by the webhook via a tunnel (`ngrok`/`cloudflared`), documented in setup.
- LLM grades the reply, updates the card, sends back feedback + next question. Commands: `next`, `skip`, `stop`. Per-phone session is just the graph's checkpointed state.

---

## 9. Data Model (SQLite)

Relational tables:
```
captures(id, type, url, title, content_hash, raw_text, meta_json, captured_at, processed_at)
documents(id, capture_id, summary, difficulty, created_at)
topics(id, slug, name, parent_id, mastery, updated_at)
knowledge_items(id, document_id, concept, explanation, importance)
cards(id, knowledge_item_id, topic_id, question, answer, type,
      due_at, interval, ease, reps, lapses, level, created_at)
reviews(id, card_id, rating, user_answer, graded_score, channel, reviewed_at)
topic_links(document_id, topic_id)
settings(key, value)
whatsapp_sessions(phone, state_json, updated_at)
runs(id, kind, thread_id, status, payload_json, error, created_at, updated_at)
  -- kind: ingest|quiz|deepdive ; status: pending|running|interrupted|failed|done
  -- durable record of every flow; drives startup recovery + dashboard retry
hitl_tasks(id, run_id, kind, prompt_json, status, response_json, created_at, resolved_at)
  -- pending human gates (deep-dive approval, card review, etc.)
```

Durable-execution tables (managed by **LangGraph `SqliteSaver`**, same DB file):
```
checkpoints(...)         -- per-thread state snapshots after each node
checkpoint_writes(...)   -- pending writes for in-progress nodes
```
> These let any graph resume from its last node after a crash/restart. We never write them by hand; LangGraph owns them. Our `runs`/`hitl_tasks` tables are the human-readable index over them.

Vector tables (`sqlite-vec` virtual tables, `vec0`), each row keyed to a relational `id`:
```
vec_documents(document_id, embedding float[768])      -- semantic dedup, doc search
vec_knowledge_items(knowledge_item_id, embedding float[768])  -- retrieval / RAG
vec_topics(topic_id, embedding float[768])            -- topic resolution / merge
```
> Embedding dimension follows the chosen model (768 for `nomic-embed-text`); stored in `settings` so a model swap is detectable and we can re-embed if needed.

---

## 10. Tech Stack

| Layer | Choice | Why |
|---|---|---|
| Extension | TypeScript, Manifest V3, Vite (CRXJS), Readability.js | Modern, type-safe, clean content extraction |
| Full-article fetch | **trafilatura** (server-side) | Fetches the complete public article + metadata from its URL, not just the visible/rendered text |
| Backend | Python 3.11+, FastAPI, SQLModel/SQLAlchemy | Fast to build, great LLM ecosystem, easy local run |
| Orchestration | **LangGraph + `SqliteSaver`** (durable execution layer for all stateful flows) | Crash-safe, resumable, built-in `interrupt()` for HITL; checkpoints live in the same SQLite file |
| Scheduling | **APScheduler** (trigger only) | Fires cadence → enqueues durable runs; holds no critical state |
| DB | SQLite + `sqlite-vec` | Zero-config, local, single file; relational + vector + checkpoints together |
| Embeddings | Ollama `nomic-embed-text` (768-dim), pluggable | Local, free, private; swap to OpenAI/Anthropic via config |
| LLM | Pluggable: OpenAI / Anthropic / Ollama (start with Ollama) | Your requirement; swap via config |
| LLM call layer | **LangChain chat models** (`ChatOllama`/`ChatOpenAI`/`ChatAnthropic`) + `with_structured_output` | Same ecosystem as LangGraph; structured outputs + tool-calling built in; behind `LLMProvider` seam |
| Observability | **LangSmith** or self-hosted **Langfuse** | One uniform trace across all flows |
| Dashboard | React + Vite + Tailwind + Recharts | Quick, pretty, good charts for progress; plus runs/HITL inbox |
| WhatsApp | Meta WhatsApp Cloud API (or Twilio) + tunnel | Standard, optional module |
| Packaging | `uv`/`pip` + `.env` config; one-command start scripts | Easy local setup |

---

## 11. Build Phases (Milestones)

**Phase 0 — Scaffold + durability spine**
- Repo layout: `/extension`, `/backend`, `/dashboard`.
- Backend boots, SQLite schema created (incl. `runs`, `hitl_tasks`), `/health` + `/ingest` endpoints.
- **LangGraph + `SqliteSaver` wired up**: a trivial demo graph proves checkpoint/resume + `interrupt()` round-trips through the DB.
- LLMProvider abstraction (LangChain-chat-model-backed) with a `mock` provider (no API key needed) + Ollama.
- Startup recovery loop: on boot, resume any unfinished `runs`.

**Phase 1 — Capture → Store (durable ingest graph)**
- Extension captures articles + searches + LLM chats and POSTs to backend.
- **Ingest graph** (persist-input-first, idempotent nodes): raw capture stored before processing; dedup working; crash mid-ingest resumes cleanly.
- Popup with pause + capture count; options page with blocklist.

**Phase 2 — Understand (vectors come online here)**
- Extend ingest graph: LLM extraction → summaries, knowledge items, topics.
- `sqlite-vec` set up; embeddings (Ollama `nomic-embed-text`) for documents, knowledge items, topics.
- Semantic capture dedup + embedding-based topic resolution/merge (topic tree).
- Optional HITL gate: card-review approval (default off).
- Dashboard: captured docs + extracted knowledge + semantic search + **runs/HITL inbox**.

**Phase 3 — Remember & Quiz (durable Quiz/Review graph)**
- SM-2 scheduler (APScheduler trigger → enqueues runs) + cards + reviews.
- **Quiz/Review graph** with `await answer` interrupt; dashboard "Review now" resumes interrupted sessions; LLM grading + progress charts.
- Knowledge model: mastery, weak-areas Focus list.

**Phase 4 — Go Deeper (LangGraph research agent)**
- Mastery thresholds → enqueue deep-dive runs.
- LangGraph agent: `assess → plan_gaps → research → synthesize → evaluate (loop) → await_approval → commit`, with `SqliteSaver` checkpointing into the same DB.
- Tools: `kb_search`, `web_search`, `fetch_url` (server-side Readability), `gen_items`, `gen_questions`.
- Dashboard: review/approve proposed deep dives (human-in-the-loop interrupt).

**Phase 5 — WhatsApp**
- WhatsApp I/O adapter for the existing Quiz/Review graph: outbound sends + inbound webhook **resumes the interrupted run** + tunnel setup docs. (No new flow — reuses Phase 3's durable graph, so a quiz can pause for hours mid-travel and resume on reply.)

**Phase 6 — Polish**
- Settings UI, cadence config, export/backup, onboarding README.

---

## 12. Open Questions / Things to Confirm Before Building
1. **WhatsApp provider**: Meta WhatsApp Cloud API (free tier, more setup) vs. Twilio (easier, paid)? Or defer WhatsApp to Phase 5 and confirm later?
2. **First real LLM provider** to wire up alongside the mock (OpenAI? Anthropic? Ollama)? Pluggability stays regardless.
3. **Quiz cadence** default (e.g. twice daily) — fine to set a default and make it configurable?
4. **Capture aggressiveness**: default min reading time (15s?) and default domain blocklist (banking/email/adult) acceptable?
5. **Backend run model**: run manually when you want it, or auto-start on login (launchd on macOS)?

---

## 13. Risks & Mitigations
- **LLM cost/noise** → batch processing, dedup, cheap model for extraction, mock provider for dev.
- **Capture privacy** → blocklist + incognito exclusion + local-only storage + pause control.
- **WhatsApp reachability for local backend** → documented tunnel; degrade gracefully to dashboard-only.
- **Over-capturing junk** → reading-time threshold, content-quality filter, easy per-domain ignore.
- **Topic sprawl** → embedding-based topic merging + periodic topic-tree cleanup.
- **Lost work on crash** → durable LangGraph checkpoints + persist-input-first + startup recovery; idempotent nodes prevent duplicate side effects on resume.
- **Non-idempotent side effects on retry** (e.g. double-sending a WhatsApp message) → guard external sends with a dedup key per node/step before emitting.
- **Stuck/abandoned runs** (pending HITL forever, runaway agent loop) → bounded agent iterations + run timeouts + a dashboard inbox to resolve/cancel parked runs.
- **LangGraph API churn** → pin versions; keep node bodies as plain functions calling `LLMProvider`, so the framework is swappable if needed.
