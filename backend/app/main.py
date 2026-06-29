"""FastAPI application entrypoint.

Lifespan wiring (PLAN.md §5.7):
  - create the relational schema,
  - bring up the LangGraph checkpointer,
  - run startup recovery for unfinished durable runs.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import data, deepdive, demo, health, ingest, review
from app.config import get_settings
from app.db import init_db
from app.graphs.checkpointer import get_checkpointer
from app.runs import recover_on_startup

# Built dashboard (vite `npm run build`) — served by this backend in deployment.
DASHBOARD_DIST = Path(__file__).resolve().parents[2] / "dashboard" / "dist"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("learning_assistant")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    logger.info("Starting Learning Assistant backend v%s", __version__)
    logger.info("LLM provider: %s | data dir: %s", settings.llm_provider, settings.data_dir)
    init_db()
    from app.vectorstore import init_vec_tables

    init_vec_tables()
    get_checkpointer()  # also creates checkpoint tables
    recover_on_startup()

    from app.scheduler import start_scheduler, stop_scheduler
    from app.worker import start_worker, stop_worker

    start_worker()
    start_scheduler()
    yield
    stop_scheduler()
    stop_worker()
    logger.info("Shutting down")


app = FastAPI(
    title="Learning Assistant",
    version=__version__,
    lifespan=lifespan,
)

# The Chrome extension and the dashboard talk to this local backend.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # local-only backend; extension origin varies by install id
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_routers = [
    health.router,
    ingest.router,
    demo.router,
    data.router,
    review.router,
    deepdive.router,
]
# Root paths (e.g. /ingest, /health) keep the Chrome extension working; the
# same routes are also exposed under /api for the dashboard (same-origin).
for r in _routers:
    app.include_router(r)
    app.include_router(r, prefix="/api")


# Serve the built dashboard SPA from this backend (one process at :8000).
# Mounted last so it never shadows API routes registered above. If the build
# doesn't exist yet (dev), we expose a small JSON root instead.
if DASHBOARD_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(DASHBOARD_DIST), html=True), name="dashboard")
    logger.info("Serving dashboard from %s", DASHBOARD_DIST)
else:
    @app.get("/")
    def root() -> dict:
        return {
            "name": "Learning Assistant",
            "version": __version__,
            "docs": "/docs",
            "note": "dashboard build not found; run `npm run build` in /dashboard",
        }


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
