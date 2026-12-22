"""The course scan for first-run setup, run in the background (S3-10, slice f; #132).

Setup has to look at every course before the user can choose: `setup.scan_courses` finds each
course's files the way a sync does (several requests per course, no downloads), so it takes as
long as a sync's reading phase. The page cannot wait for that inside one request, so the Scan
button starts a SetupJob and returns at once, and the page shows each course as its count
arrives (S3-14's hand-off: "run it in the background and fill counts in as they arrive").

All Canvas work goes through the S3-14 functions: `available_courses`, `scan_courses` and
`total_for`. Nothing here reads or keeps the token: `User.load_connection` builds the
connection, and only CanvasConnection holds the token (NFR-06). The scan only reads: no file
is downloaded (the optional one-file speed probe is not offered on the page yet).

#132: the scan's result is saved (SCAN_FILE in the archive folder) and loaded when the page
starts, so the user scans once and every later visit shows the same terms and courses, with a
Rescan button. It holds course names, codes, terms and counts (never the token), sits in the
archive folder so `erase` removes it with the coursework, and is owner-only like the archive.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from pathlib import Path

from canvas_getter import archive_folder, setup
from canvas_getter.canvas_connection import CanvasUnreachable, NotAvailable, TokenRejected
from canvas_getter.models import Course, CourseEstimate
from canvas_getter.user import User, secure_dir

SCAN_FILE = ".setup-scan.json"  # in the archive folder; a file, so no course list shows it
_SCAN_VERSION = 1

# What the page says when Canvas no longer accepts the saved token (#132: the page's own fix,
# not the CLI's `canvas-getter connect --replace`).
TOKEN_REJECTED = ("Canvas did not accept your saved token: it expired or was removed in Canvas.\n"
                  "Put in a new one on the Setup page, under Connect.")

IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"
STARTED, ALREADY_RUNNING = "started", "already running"

NOT_CONNECTED = "Not connected to Canvas yet. Connect on the Setup page first."
CRASHED = "The scan stopped because of an unexpected error. Nothing was changed. Try again."


def size_text(n: int) -> str:
    """Bytes as a short size a person reads: "0 B", "740 KB", "12.5 MB", "1.2 GB"."""
    if n < 1000:
        return f"{n} B"
    value = float(n)
    for unit in ("KB", "MB", "GB"):
        value /= 1000
        if value < 1000:
            return f"{value:.0f} {unit}" if value >= 100 else f"{value:.1f} {unit}"
    value /= 1000
    return f"{value:.1f} TB"


def _minutes(seconds: float) -> int:
    """Whole minutes, at least 1; from 10 minutes on, to the nearest 5."""
    minutes = max(round(seconds / 60), 1)
    return minutes if minutes < 10 else 5 * round(minutes / 5)


def time_text(seconds: float | None) -> str:
    """A rough duration as a range, never to the second: "", "less than a minute",
    "about 5 to 10 minutes", "over an hour". The range runs from 0.7 to 1.5 times the guess."""
    if seconds is None:
        return ""
    low, high = seconds * 0.7, seconds * 1.5
    if high < 60:
        return "less than a minute"
    first = _minutes(low)
    if first >= 60:
        return "over an hour"
    if high >= 3600:
        return f"about {first} minutes to over an hour"
    last = _minutes(high)
    if first == last:
        return f"about {first} minute{'' if first == 1 else 's'}"
    return f"about {first} to {last} minutes"


@dataclass
class CourseRow:
    """One scanned course as the page shows it. Plain values only: the template escapes them."""

    course_id: int
    code: str
    name: str
    term: str
    current: bool  # among the active courses, which "all my current courses" means
    file_count: int
    total_bytes: int
    size: str
    time: str
    reason: str  # why the estimate is unknown; "" when it is known
    seconds: float | None = None  # the rough duration behind `time`, kept for the saved scan
    stored: bool = False  # #114: a past-term course already fully in the archive, not rescanned
    items: dict[str, int] = field(default_factory=dict)  # #125: see CourseEstimate.items

    def as_dict(self) -> dict[str, object]:
        return dict(self.__dict__)

    def estimate(self) -> CourseEstimate:
        """This row back as S3-14's CourseEstimate, so total_for works on a loaded scan."""
        course = Course(course_id=self.course_id, course_name=self.name, code=self.code,
                        term="" if self.term == "No term" else self.term)
        return setup.ScannedEstimate(course=course, file_count=self.file_count,
                              total_bytes=self.total_bytes, estimated_seconds=self.seconds,
                              reason=self.reason, stored=self.stored, items=self.items)


_SEASONS = {"winter": 0, "spring": 1, "summer": 2, "fall": 3, "autumn": 3}


def term_order(term: str) -> tuple[int, int]:
    """#132. A sort key that puts the newest term first: the year and season in a name like
    "2026 Fall", "Spring 2025" or "2026 Winter". A name without a year sorts after every dated
    term (its scan order is kept by a stable sort); "No term" goes last."""
    if term == "No term":
        return (2, 0)
    year = re.search(r"(?<!\d)(19|20)\d{2}(?!\d)", term)
    if year is None:
        return (1, 0)
    season = next((rank for word, rank in _SEASONS.items() if word in term.lower()), 0)
    return (0, -(int(year.group()) * 10 + season))


def _row(estimate: CourseEstimate, current: set[int]) -> CourseRow:
    course = estimate.course
    assert course is not None  # scan_courses always fills it
    seconds = setup.for_parts(estimate, setup.SYNC_PARTS).estimated_seconds
    return CourseRow(course_id=course.course_id, code=course.code, name=course.course_name,
                     term=course.term or "No term", current=course.course_id in current,
                     file_count=estimate.file_count, total_bytes=estimate.total_bytes,
                     size=size_text(estimate.total_bytes), time=time_text(seconds),
                     reason=estimate.reason, seconds=estimate.estimated_seconds,
                     stored=estimate.stored, items=getattr(estimate, "items", {}))


class SetupJob:
    """At most one course scan at a time for this page, and the estimates it found."""

    def __init__(self, user: User,
                 scan: Callable[..., tuple[list[CourseEstimate], dict]] | None = None) -> None:
        self.user = user
        self._scan = scan  # None: canvas_getter.setup.scan_courses, looked up when the scan starts
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None
        self.state = IDLE
        self.message = ""  # one plain sentence when the scan could not finish
        self.course_count = 0  # how many courses the scan will look at
        self.estimates: list[CourseEstimate] = []
        self.rows: list[CourseRow] = []
        self._current: set[int] = set()
        self.scanned_at: datetime | None = None  # when the shown scan finished
        self._load()

    @property
    def scan_file(self) -> Path:
        return self.user.storage_path / SCAN_FILE

    def _load(self) -> None:
        """The last finished scan, saved by an earlier page (#132). A missing, old or damaged
        file leaves the page as if it never scanned."""
        try:
            saved = json.loads(self.scan_file.read_text(encoding="utf-8"))
            if saved.get("version") != _SCAN_VERSION:
                return
            names = {f.name for f in fields(CourseRow)}
            rows = [CourseRow(**{k: v for k, v in row.items() if k in names}) for row in saved["rows"]]
            current = {int(i) for i in saved["current"]}
            when = datetime.fromisoformat(saved["scanned_at"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return
        self.rows, self._current, self.scanned_at = rows, current, when
        self.estimates = [row.estimate() for row in rows]
        for row, item in zip(rows, self.estimates, strict=True):  # #125: today's words
            row.time = time_text(setup.for_parts(item, setup.SYNC_PARTS).estimated_seconds)
        self.course_count, self.state = len(rows), DONE

    def _save(self) -> None:
        """Write the finished scan beside the coursework, owner-only, swapped in whole."""
        if self.user.folder_problem():  # #132: never make a missing folder again, empty
            return
        folder = self.user.storage_path
        try:
            secure_dir(folder, strict=False)
            payload = json.dumps({"version": _SCAN_VERSION, "rows": [r.as_dict() for r in self.rows],
                                  "current": sorted(self._current),
                                  "scanned_at": (self.scanned_at or datetime.now(timezone.utc)).isoformat()})
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".setup-scan-", suffix=".tmp")
            try:
                with open(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.replace(tmp, self.scan_file)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        except OSError:
            pass  # not saved: this page still shows it; the next start asks for a scan again

    def current_ids(self) -> set[int]:
        """The ids of the courses Canvas calls current, from the last scan."""
        with self._guard:
            return set(self._current)

    def start(self) -> str:
        """Start a scan unless one is running. Returns STARTED or ALREADY_RUNNING."""
        with self._guard:
            if self.state == RUNNING:
                return ALREADY_RUNNING
            self.state, self.message, self.course_count = RUNNING, "", 0
            self.estimates, self.rows, self._current = [], [], set()
            self.scanned_at = None
            self._thread = threading.Thread(target=self._work, name="canvas-getter-web-setup-scan",
                                            daemon=True)
            self._thread.start()
        return STARTED

    def _reset(self) -> None:
        self.state, self.message, self.course_count = IDLE, "", 0
        self.estimates, self.rows, self._current = [], [], set()
        self.scanned_at = None

    def folder_changed(self, old: Path, keep_scan: bool = True) -> None:
        """#132. Another folder is in use: keep this page's finished scan with it, or read the
        one saved there (always, after an erase: keep_scan=False). An old folder that never held
        coursework keeps no scan."""
        with self._guard:
            if self.state == RUNNING:
                return
            done = self.state == DONE and keep_scan
            if not done:
                self._reset()
        if done:
            self._save()
        else:
            self._load()
        with suppress(OSError):  # the old folder may be gone
            # samefile: the default may be a link to the folder just chosen
            if not os.path.samefile(old, self.user.storage_path) and not archive_folder.is_archive(old):
                (old / SCAN_FILE).unlink(missing_ok=True)

    def forget(self) -> None:
        """#132. Drop the last scan's results (after an erase). Does nothing while one runs."""
        with self._guard:
            if self.state == RUNNING:
                return
            self._reset()
        try:
            self.scan_file.unlink(missing_ok=True)
        except OSError:
            pass

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the running scan ends (for tests). True if it ended."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.state != RUNNING

    def snapshot(self, since: int = 0) -> dict[str, object]:
        """The scan as the page shows it: the course rows from `since` on."""
        with self._guard:
            return {
                "state": self.state,
                "courses": [row.as_dict() for row in self.rows[max(since, 0):]],
                "next": len(self.rows),
                "count": self.course_count,
                "message": self.message,
            }

    def rows_now(self) -> list[dict[str, object]]:
        """The finished scan's rows with what the folder already holds: `saved_files`, and the
        time for the rest of the course's files."""
        with self._guard:
            now = setup.with_saved(self.estimates, self.user.storage_path, self._current)
            shown = []
            for row, item in zip(self.rows, now, strict=True):
                seconds = setup.for_parts(item, setup.SYNC_PARTS).estimated_seconds
                shown.append(row.as_dict() | {"saved_files": getattr(item, "saved_files", 0),
                                              "time": time_text(seconds)})
            return shown

    def known_ids(self) -> set[int]:
        """The ids of the courses the last scan listed: the only ids a saved choice may hold."""
        with self._guard:
            return {row.course_id for row in self.rows}

    def total(self, selected: list[int] | None, past_terms: bool = False) -> setup.StorageTotal:
        """S3-14's running total for these course ids; None means all current courses.
        `past_terms` (#115) adds every scanned course that is not current, as the sync will.
        #125: only the chosen parts count, and a past course already saved adds no files."""
        parts = self.user.load_choices().parts
        with self._guard:
            chosen = sorted(self._current) if selected is None else list(selected)
            if past_terms:
                chosen += [row.course_id for row in self.rows
                           if row.course_id not in self._current and row.course_id not in chosen]
            saved = setup.stored_courses(self.user.storage_path, active_ids=self._current)
            estimates = [setup.for_parts(replace(e, stored=True) if e.course.course_id in saved else e,
                                         parts)
                         for e in setup.with_saved(self.estimates, self.user.storage_path, self._current)]
            return setup.total_for(estimates, selected=chosen)

    def _progress(self, estimate: CourseEstimate, number: int, count: int) -> None:
        with self._guard:
            self.estimates.append(estimate)
            self.rows.append(_row(estimate, self._current))

    def _work(self) -> None:
        try:
            conn = self.user.load_connection()
            if conn is None:
                self._finish(FAILED, NOT_CONNECTED)
                return
            courses = setup.available_courses(conn)
            current = {course.course_id for course in conn.get_courses()}
            with self._guard:
                self.course_count, self._current = len(courses), current
            if self._scan is not None:
                self._scan(conn, courses, progress=self._progress)
            else:
                # #114: a past-term course already fully in the archive is shown from it, not
                # scanned in Canvas again (a finished course does not change)
                stored = setup.stored_courses(self.user.storage_path, active_ids=current)
                setup.scan_courses(conn, courses, progress=self._progress, stored=stored)
        except TokenRejected:
            self._finish(FAILED, TOKEN_REJECTED)
        except (CanvasUnreachable, NotAvailable) as error:
            self._finish(FAILED, f"Could not list your courses: {getattr(error, 'reason', error)}")
        except Exception:  # never let a crash leave the scan "running" forever
            self._finish(FAILED, CRASHED)
        else:
            self._finish(DONE, "")

    def _finish(self, state: str, message: str) -> None:
        with self._guard:
            self.state, self.message = state, message
            if state == DONE:
                self.scanned_at = datetime.now(timezone.utc)
        if state == DONE:
            self._save()
