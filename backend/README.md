# Learning Assistant — Backend

Local FastAPI backend: durable ingest, knowledge model, spaced-repetition quizzes,
and the LangGraph durability spine. See `../PLAN.md` for the full design.

## Requirements
- Python 3.11+ (use `uv` — it manages the interpreter for you)
- (Optional) [Ollama](https://ollama.com) running locally for the real LLM provider

## Setup & run
```bash
cd backend
uv sync                      # creates .venv and installs deps
cp .env.example .env         # optional; defaults work out of the box (mock provider)
uv run uvicorn app.main:app --reload --port 8000
```

Then open http://localhost:8000/docs (Swagger UI) or:
```bash
curl localhost:8000/health
```

## Provider
- Default `LA_LLM_PROVIDER=mock` — no API key, no network, fully deterministic.
- Set `LA_LLM_PROVIDER=ollama` (and `ollama serve`) to use a local model.

## Durability demo (Phase 0)
Proves checkpoint/resume + human-in-the-loop interrupt through SQLite:
```bash
# 1) start a run — pauses at the approval gate
curl -s -X POST localhost:8000/demo/start \
  -H 'content-type: application/json' \
  -d '{"topic":"vector databases"}'

# 2) resume it with a decision (use the thread_id from step 1)
curl -s -X POST localhost:8000/demo/resume \
  -H 'content-type: application/json' \
  -d '{"thread_id":"demo:XXXX","approve":true}'
```
Because state is checkpointed, a paused run survives a server restart and can
still be resumed.

## Layout
```
app/
  main.py            # FastAPI app + lifespan (init db, checkpointer, recovery)
  config.py          # settings (.env, LA_ prefix)
  db.py              # SQLite engine, schema, sqlite-vec loading
  models.py          # relational tables (PLAN.md §9)
  runs.py            # durable-run bookkeeping + startup recovery
  llm/               # pluggable provider (mock + ollama via LangChain chat models)
  graphs/            # LangGraph checkpointer + demo durable graph
  api/               # /health, /ingest, /demo
```
