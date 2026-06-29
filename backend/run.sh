#!/usr/bin/env bash
# Production-style local run: builds the dashboard (if needed), ensures Ollama
# is up, and starts the backend which serves BOTH the API and the dashboard at
# http://localhost:8000.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT/backend"

# 1) Ensure the dashboard is built (so FastAPI can serve it).
if [ ! -f "$REPO_ROOT/dashboard/dist/index.html" ]; then
  echo "[run] building dashboard…"
  ( cd "$REPO_ROOT/dashboard" && npm install --silent && npm run build )
fi

# 2) Ensure Ollama is running (only if the provider is ollama).
PROVIDER="${LA_LLM_PROVIDER:-$(grep -E '^LA_LLM_PROVIDER=' .env 2>/dev/null | cut -d= -f2 || echo mock)}"
if [ "$PROVIDER" = "ollama" ]; then
  if ! curl -fsS http://localhost:11434/api/version >/dev/null 2>&1; then
    echo "[run] starting ollama serve…"
    nohup ollama serve >/tmp/ollama.log 2>&1 &
    sleep 3
  fi
fi

# 3) Start the backend (single instance — required by the worker/scheduler design).
echo "[run] starting backend on http://localhost:8000"
exec uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level info
