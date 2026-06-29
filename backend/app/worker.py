"""Single background processing worker.

Heavy capture processing (LLM extraction, study notes, embeddings) is slow
(~tens of seconds). Doing it inside the /ingest request caused SQLite write
contention when the extension and dashboard hit the DB concurrently.

Instead we persist captures fast in the request (persist-input-first) and let
ONE worker thread process them serially here. Serialization means there's never
more than one heavy writer, so ingest INSERTs never lose the lock. This is the
lightweight stand-in for the durable LangGraph ingest graph (PLAN.md §5.7).
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

_wake = threading.Event()
_stop = threading.Event()
_purge = threading.Event()
_thread: threading.Thread | None = None

# Poll interval when idle; also woken immediately by notify() on new ingest.
IDLE_SECONDS = 5.0


def notify() -> None:
    """Signal the worker that there is new work."""
    _wake.set()


def request_purge() -> None:
    """Ask the worker to run a noise-purge pass (kept on this single thread so
    it never races capture processing for the SQLite write lock)."""
    _purge.set()
    _wake.set()


def _loop() -> None:
    from app.graphs.ingest import process_pending
    from app.processing import dedupe_existing, purge_noise, recluster_existing

    logger.info("processing worker started")
    while not _stop.is_set():
        _wake.wait(timeout=IDLE_SECONDS)
        _wake.clear()
        if _stop.is_set():
            break
        try:
            # Process one at a time so writes stay serialized and short.
            n = 1
            while n > 0 and not _stop.is_set():
                n = process_pending(limit=1)
            if _purge.is_set():
                _purge.clear()
                logger.info("worker: running noise purge")
                result = purge_noise()
                logger.info("worker: purge done %s", result)
                logger.info("worker: running dedupe")
                dd = dedupe_existing()
                logger.info("worker: dedupe done %s", dd)
                logger.info("worker: running recluster")
                rc = recluster_existing()
                logger.info("worker: recluster done %s", rc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker processing error: %s", exc)
    logger.info("processing worker stopped")


def start_worker() -> None:
    global _thread
    if _thread is not None:
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="processing-worker", daemon=True)
    _thread.start()
    # Kick once on boot to drain any backlog left from a previous run.
    notify()


def stop_worker() -> None:
    global _thread
    _stop.set()
    _wake.set()
    _thread = None
