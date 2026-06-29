# Learning Assistant

A personal system that watches what you read in Chrome (articles, blogs, Google
searches, LLM chats), turns it into durable knowledge, quizzes you with spaced
repetition (dashboard + WhatsApp), tracks what you've mastered vs. your weak
areas, and goes deeper on topics once you've learned them.

> Full design: [`PLAN.md`](./PLAN.md). This README covers running what exists today.

## Status — Phases 0–3 working (capture → knowledge → spaced-repetition review)
- ✅ **Backend** (FastAPI) boots, creates the SQLite schema, loads `sqlite-vec`.
- ✅ **Durable execution** via LangGraph + `SqliteSaver`: flows checkpoint after every node, survive restarts, support human-in-the-loop interrupts.
- ✅ **Pluggable LLM** layer: `mock` (no setup) and `ollama` (local) behind one interface; LangChain chat models.
- ✅ **Idempotent `/ingest`**: persist-input-first, dedup by content hash.
- ✅ **Full-article fetch**: server-side `trafilatura` pulls the complete public article (not just the visible text).
- ✅ **Understand (Phase 2)**: LLM extraction → summaries, atomic concepts, topics; `sqlite-vec` embeddings for documents/items/topics; embedding-based topic merging (no "RAG" vs "Retrieval-Augmented Generation" sprawl).
- ✅ **Remember & quiz (Phase 3)**: SM-2 scheduling, LLM-graded free-text answers, per-topic **mastery**, **weak-areas Focus list**, APScheduler review trigger.
- ✅ **Go deeper (Phase 4)**: durable LangGraph research agent — when a topic is mastered it assesses what you know, plans next-level gaps, synthesizes advanced concepts + hard application questions, and pauses for your **approval** before committing them as advanced cards.
- ✅ **Chrome extension**: MV3 capture with a durable outbox, dwell timer, privacy controls, popup + options.
- ✅ **Dashboard** (React/Vite): "Review now" quiz, mastery bars + Focus list with "Go deeper", deep-dive approval inbox, "what you've learned" knowledge view, durable runs.

Next: Phase 5 (WhatsApp delivery — reuses the durable quiz graph). See `PLAN.md` §11.

## Endpoints (quick reference)
- `GET /health`, `POST /ingest`, `POST /process`
- `GET /stats` · `GET /topics` · `GET /knowledge[?topic=slug]` · `GET /focus`
- `GET /review/due` · `POST /review/answer` · `GET /review/stats`
- `POST /deepdive/start` · `GET /deepdive/proposals` · `POST /deepdive/resume`
- `POST /demo/start` · `POST /demo/resume` (durability demo)

## Architecture (3 local pieces)
```
Chrome extension  ──HTTP──▶  Backend (FastAPI + LangGraph + SQLite)  ◀──▶  Dashboard (React)
   capture layer              durable flows, knowledge model, quizzes        review & control
```
Everything runs locally; data stays in one SQLite file.

## Run it

### 1) Backend
```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000
# http://localhost:8000/docs  ·  curl localhost:8000/health
```

### 2) Dashboard
```bash
cd dashboard
npm install
npm run dev
# http://localhost:5173
```

### 3) Extension
- `chrome://extensions` → Developer mode → **Load unpacked** → select `extension/`.
- Open the popup; it should show **Backend: online**.

## Deploy: run it always-on locally (macOS)

For everyday use you don't need the dev servers. The backend can **serve the
built dashboard itself** (one process at `http://localhost:8000`), and a
`launchd` agent keeps it running and starts it at login. Data stays on your
machine.

```bash
# One-time: install the login agent (builds the dashboard, ensures Ollama,
# starts the backend, and keeps it alive).
./deploy/install.sh
```

Then just open **http://localhost:8000** — that single origin serves the
dashboard *and* the API (the extension keeps using `localhost:8000` too).

- Logs: `~/Library/Logs/learning-assistant.log`
- Stop / start:
  ```bash
  launchctl unload ~/Library/LaunchAgents/com.learningassistant.backend.plist
  launchctl load   ~/Library/LaunchAgents/com.learningassistant.backend.plist
  ```
- After pulling new dashboard changes, rebuild: `cd dashboard && npm run build`
  (the agent serves `dashboard/dist`).

Notes:
- Runs as a **single instance** by design (in-process worker, scheduler, write
  lock, SQLite) — don't run multiple copies.
- Phone/remote access while staying private: put the machine on **Tailscale**
  and hit its tailnet IP at `:8000`. (Same approach Phase 5 WhatsApp will use.)
- Back up `backend/data/` to keep your knowledge base safe.

## Prove the durability spine
On the dashboard click **Start demo run** → it pauses at a human-approval gate
(an `interrupt()`), shown as an `interrupted` run with **Approve / Decline**.
Resuming continues from the checkpoint. If you kill and restart the backend
while a run is paused, startup recovery finds it and it's still resumable —
nothing is lost.

## Repo layout
```
PLAN.md        # full design spec
backend/       # FastAPI + LangGraph + SQLite  (see backend/README.md)
extension/     # Chrome MV3 capture extension   (see extension/README.md)
dashboard/     # React + Vite local UI
```
