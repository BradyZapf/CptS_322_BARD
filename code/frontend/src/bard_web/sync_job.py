"""One sync started from the web page, run in the background (S3-10, slice c).

The page cannot wait for a sync inside one request: a sync takes minutes. So the Sync button
starts a SyncJob and returns at once, and the page asks for the job's progress until it is done.

The sync itself is `bard.cli.run_sync`, the same function the `sync` command uses, so the page
and the CLI cannot drift apart. The scheduler's lock (S3-14) is held while the job runs, so a
web sync and a scheduled sync never write the archive at the same time.

Nothing here reads or keeps the token: `run_sync` loads the connection, and only
CanvasConnection holds the token (NFR-06).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from bard import schedule
from bard.cli import SAVED_TOKEN_REJECTED, SyncOutcome, run_sync
from bard.user import User

IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"

STARTED = "started"
ALREADY_RUNNING = "already running"
SCHEDULED_RUNNING = "scheduled sync running"

NOT_CONNECTED = "Not connected to Canvas yet. Run: python -m bard connect"
CRASHED = ("The sync stopped because of an unexpected error. Everything saved before that is "
           "kept. Try again, or run python -m bard sync to see the details.")


class SyncJob:
    """At most one sync at a time for this page, plus what it has said so far."""

    def __init__(self, user: User,
                 run: Callable[..., SyncOutcome] | None = None,
                 acquire_lock: Callable[[], Path | None] = schedule.acquire_lock,
                 release_lock: Callable[[Path], None] = schedule.release_lock) -> None:
        self.user = user
        self._run = run  # None: bard.cli.run_sync, looked up when the sync starts
        self._acquire_lock = acquire_lock
        self._release_lock = release_lock
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None
        self.state = IDLE
        self.lines: list[str] = []
        self.outcome: SyncOutcome | None = None
        self.message = ""  # one plain sentence when the job did not produce a report
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None

    def start(self) -> str:
        """Start a sync unless one is running. Returns STARTED, ALREADY_RUNNING or
        SCHEDULED_RUNNING (the scheduler's run holds the lock)."""
        with self._guard:
            if self.state == RUNNING:
                return ALREADY_RUNNING
            lock = self._acquire_lock()
            if lock is None:
                return SCHEDULED_RUNNING
            self.state, self.lines, self.outcome, self.message = RUNNING, [], None, ""
            self.started_at, self.finished_at = datetime.now(timezone.utc), None
            self._thread = threading.Thread(target=self._work, args=(lock,),
                                            name="bard-web-sync", daemon=True)
            self._thread.start()
        return STARTED

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the running job ends (for tests and shutdown). True if it ended."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.state != RUNNING

    def snapshot(self, since: int = 0) -> dict[str, object]:
        """The job as the page shows it: progress lines from `since` on, then the report."""
        with self._guard:
            outcome = self.outcome
            return {
                "state": self.state,
                "lines": self.lines[max(since, 0):],
                "next": len(self.lines),
                "message": self.message,
                "summary": outcome.summary if outcome else "",
                "coverage": outcome.coverage if outcome else "",
            }

    def _progress(self, line: str) -> None:
        with self._guard:
            self.lines.append(line)

    def _work(self, lock: Path) -> None:
        try:
            outcome = (self._run or run_sync)(self.user, self._progress)
        except Exception:  # never let a crash leave the job "running" forever
            self._finish(FAILED, None, CRASHED)
        else:
            if not outcome.connected:
                self._finish(FAILED, outcome, NOT_CONNECTED)
            elif outcome.token_rejected:
                kept = f" The {outcome.saved} items saved before that are kept." if outcome.saved else ""
                self._finish(FAILED, outcome, SAVED_TOKEN_REJECTED + kept)
            else:
                self._finish(DONE, outcome, "")
        finally:
            self._release_lock(lock)

    def _finish(self, state: str, outcome: SyncOutcome | None, message: str) -> None:
        with self._guard:
            self.state, self.outcome, self.message = state, outcome, message
            self.finished_at = datetime.now(timezone.utc)
