"""Process-wide write serialization for SQLite.

SQLite allows only one writer at a time. When two threads each begin a
transaction with a read and then try to write (e.g. the capture worker doing
deletes while the extension POSTs /ingest), they deadlock with "database is
locked" that busy_timeout cannot resolve.

We serialize all write transactions through this lock. The rule: acquire it
only around SHORT, LLM-free write bursts — never hold it across a model call.
"""

from __future__ import annotations

import threading

write_lock = threading.RLock()
