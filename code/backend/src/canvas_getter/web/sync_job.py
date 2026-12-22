"""One sync started from the web page, run in the background (S3-10, slice c).

The page cannot wait for a sync inside one request: a sync takes minutes. So the Sync button
starts a SyncJob and returns at once, and the page asks for the job's progress until it is done.

The sync itself is `canvas_getter.cli.run_sync`, the same function the `sync` command uses, so
the page and the CLI cannot drift apart. The scheduler's lock (S3-14) is held while the job runs, so a
web sync and a scheduled sync never write the archive at the same time.

Nothing here reads or keeps the token: `run_sync` loads the connection, and only
CanvasConnection holds the token (NFR-06).
"""

from __future__ import annotations

import errno
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import requests

from canvas_getter import schedule
from canvas_getter.cli import SyncOutcome, run_sync
from canvas_getter.user import User
from canvas_getter.web.setup_job import TOKEN_REJECTED

IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"

STARTED = "started"
ALREADY_RUNNING = "already running"
SCHEDULED_RUNNING = "scheduled sync running"

NOT_CONNECTED = "Not connected to Canvas yet. Connect on the Setup page first."
# #132: the progress bar reads the lines SyncProgress (canvas_getter.sync_progress) and the meaning
# index (canvas_getter.semantic) write. A test runs a real sync through SyncJob, so a changed
# line format fails it.
_COURSE = re.compile(r"^Course (\d+) of (\d+): (.+)$")
_FOUND_FILES = re.compile(r"\b(\d+) files?(?:,|$)")
_TALLY = re.compile(r"(\d+) saved, (\d+) unchanged, (\d+) skipped, (\d+) failed\]?$")
_EMBEDDING = re.compile(r"^Search by meaning: embedding (\d+) ")
_EMBEDDED = re.compile(r"^\s*embedded (\d+) of (\d+)")
COURSES_SHARE = 90  # percent of the bar for the courses; the rest is making them searchable
# Within one course: asking Canvas for its lists (about this many parts) is the first LISTING
# share, downloading its files the rest, so the bar moves while Canvas is still listing.
LISTING_PARTS = 6
LISTING = 0.3
# #125: time left is shown only once this much of the bar and this many seconds have passed.
LEFT_AFTER_PERCENT = 10
LEFT_AFTER_SECONDS = 20

NO_COURSE_LIST = ("Canvas did not send your course list, so nothing was downloaded. Everything "
                  "already saved is kept. Try again in a few minutes.")
CRASHED = ("The sync stopped because of an unexpected error. Everything saved before that is "
           "kept. Try again.")
OFFLINE = ("Canvas Getter could not reach Canvas, so nothing new was downloaded. Your saved files "
           "are safe. Check your internet, then press Sync now.")
DISK_FULL = ("Your disk is full, so the sync stopped. Everything saved before that is kept. Free "
             "up some space, then press Sync now.")


def left_text(seconds: float) -> str:
    """Time left in plain, rough words: whole minutes, to the nearest 5 from 10 minutes on."""
    if seconds < 60:
        return "less than a minute left"
    if seconds >= 3600:
        return "over an hour left"
    minutes = round(seconds / 60)
    minutes = minutes if minutes < 10 else 5 * round(minutes / 5)
    return f"about {minutes} minute{'' if minutes == 1 else 's'} left"


def crash_message(error: Exception) -> str:
    """The sentence for a sync that raised. requests' errors are OSErrors too, so ask first."""
    if isinstance(error, (requests.ConnectionError, requests.Timeout)):
        return OFFLINE
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return DISK_FULL
    if isinstance(error, sqlite3.OperationalError) and "disk is full" in str(error):
        return DISK_FULL
    return CRASHED


class SyncJob:
    """At most one sync at a time for this page, plus what it has said so far."""

    def __init__(self, user: User,
                 run: Callable[..., SyncOutcome] | None = None,
                 acquire_lock: Callable[[], Path | None] = schedule.acquire_lock,
                 release_lock: Callable[[Path], None] = schedule.release_lock) -> None:
        self.user = user
        self._run = run  # None: canvas_getter.cli.run_sync, looked up when the sync starts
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
        self._reset_progress()

    def _reset_progress(self) -> None:
        """#132: where the sync is, for the page's progress bar (read from its lines)."""
        self.course_number = 0  # the course being read (1-based), 0 before the first
        self.course_total = 0
        self.course_code = ""
        self.course_over = False  # the current course is finished (done or skipped)
        self.parts_read = 0  # "reading files..." lines for the current course
        self.listed = False  # Canvas has listed the current course ("found ...")
        self.files_found = 0  # files Canvas listed for the current course
        self.started = time.monotonic()
        self.ends: float | None = None  # #125: when the sync should end, smoothed
        self.ends_at = 0.0  # when `ends` was last moved
        self.files_done = 0  # of those, saved, unchanged, skipped or failed so far
        self.embed_total = 0  # items being made searchable by meaning (0: not that phase yet)
        self.embed_done = 0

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
            self._reset_progress()
            self.started_at, self.finished_at = datetime.now(timezone.utc), None
            self._thread = threading.Thread(target=self._work, args=(lock,),
                                            name="canvas-getter-web-sync", daemon=True)
            self._thread.start()
        return STARTED

    def forget(self) -> None:
        """#132. Drop the last sync's result (the archive folder changed). Not while one runs."""
        with self._guard:
            if self.state != RUNNING:
                self.state, self.lines, self.outcome, self.message = IDLE, [], None, ""
                self._reset_progress()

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
                "progress": self._progress_view(),
                "unfinished": bool(outcome and outcome.unfinished),
                "unreached": len(outcome.unreached) if outcome else 0,
                "not_written": outcome.not_written if outcome else 0,
            }

    def _progress_view(self) -> dict[str, object]:
        """#132: the bar's percent and one plain line ("Course 2 of 3: BIO-106, 4 of 9 files").
        Called with the guard held."""
        if self.state == DONE:
            return {"percent": 100, "text": "Finished."}
        if self.embed_total:
            share = COURSES_SHARE + (100 - COURSES_SHARE) * self.embed_done // self.embed_total
            return {"percent": share, "text": f"Making your files searchable: {self.embed_done} "
                                              f"of {self.embed_total}"}
        if not self.course_total:
            return {"percent": 0, "text": "Asking Canvas for your courses…" if self.state == RUNNING else ""}
        if self.course_over:
            within = 1.0
        elif not self.listed:
            within = LISTING * min(self.parts_read, LISTING_PARTS) / LISTING_PARTS
        else:
            files = min(self.files_done / self.files_found, 1.0) if self.files_found else 0.0
            within = LISTING + (1 - LISTING) * files
        percent = int(COURSES_SHARE * (self.course_number - 1 + min(within, 1.0)) / self.course_total)
        text = f"Course {self.course_number} of {self.course_total}: {self.course_code}"
        if self.files_found and not self.course_over:
            text += f", {min(self.files_done, self.files_found)} of {self.files_found} files"
        now = time.monotonic()
        if percent >= LEFT_AFTER_PERCENT and now - self.started >= LEFT_AFTER_SECONDS:
            ends = now + (now - self.started) * (100 - percent) / percent
            # move to a new guess over 30 seconds, however often the page asks, so it never jumps
            self.ends = ends if self.ends is None else \
                self.ends + (ends - self.ends) * min((now - self.ends_at) / 30, 1.0)
            self.ends_at = now
            text += f", {left_text(self.ends - now)}"
        return {"percent": percent, "text": text}

    def _progress(self, line: str) -> None:
        with self._guard:
            self.lines.append(line)
            self._read_progress(line)

    def _read_progress(self, line: str) -> None:
        """Move the bar on from one progress line. Called with the guard held."""
        stripped = line.strip()
        course = _COURSE.match(line)
        if course:
            self.course_number, self.course_total = int(course.group(1)), int(course.group(2))
            self.course_code, self.course_over = course.group(3), False
            self.files_found = self.files_done = self.parts_read = 0
            self.listed = False
        elif stripped.startswith("reading ") and not self.listed:
            self.parts_read += 1
        elif stripped.startswith("found "):
            self.listed = True
            found = _FOUND_FILES.search(stripped)
            self.files_found = int(found.group(1)) if found else 0
        elif stripped.startswith("done: ") or stripped.startswith("skipped the whole course"):
            self.course_over = True
        elif _EMBEDDING.match(stripped):
            self.embed_total = int(_EMBEDDING.match(stripped).group(1))  # type: ignore[union-attr]
        elif _EMBEDDED.match(line):
            self.embed_done = int(_EMBEDDED.match(line).group(1))  # type: ignore[union-attr]
        else:
            tally = _TALLY.search(stripped)
            if tally:
                self.files_done = sum(int(n) for n in tally.groups())

    def _work(self, lock: Path) -> None:
        try:
            outcome = (self._run or run_sync)(self.user, self._progress)
        except Exception as error:  # never let a crash leave the job "running" forever
            self._finish(FAILED, None, crash_message(error))
        else:
            if not outcome.connected:
                self._finish(FAILED, outcome, NOT_CONNECTED)
            elif outcome.folder_problem:
                self._finish(FAILED, outcome, outcome.folder_problem)
            elif outcome.token_rejected:
                kept = f" The {outcome.saved} items saved before that are kept." if outcome.saved else ""
                self._finish(FAILED, outcome, TOKEN_REJECTED + kept)
            elif outcome.no_course_list:  # #132: never "Setup complete" with nothing synced
                self._finish(FAILED, outcome, NO_COURSE_LIST)
            else:
                self._finish(DONE, outcome, "")
        finally:
            self._release_lock(lock)

    def _finish(self, state: str, outcome: SyncOutcome | None, message: str) -> None:
        with self._guard:
            self.state, self.outcome, self.message = state, outcome, message
            self.finished_at = datetime.now(timezone.utc)
