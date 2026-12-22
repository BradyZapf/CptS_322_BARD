"""First-run setup: course choices and bounded, read-only storage estimates."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from time import perf_counter
from typing import Protocol

from .canvas_connection import CanvasUnreachable, NotAvailable
from .models import (
    Announcement,
    Assignment,
    Course,
    CourseEstimate,
    CourseFile,
    CourseItem,
    Discussion,
    Page,
    StorageTotal,
)
from .search_index import DoneCourse, read_done_courses

SYNC_PARTS = frozenset({"assignments", "pages", "files", "announcements", "discussions", "submissions"})
# Conservative fallback download rate used when the user declines the setup speed probe or no
# in-scope file can be measured. measure_rate replaces it with a rate measured from one download.
DEFAULT_DOWNLOAD_BYTES_PER_SECOND = 1_000_000
# #125: the speed probe times the largest in-scope file up to this size, so what it measures is
# the transfer, not the request round trip (a tiny file is nearly all round trip).
PROBE_MAX_BYTES = 5_000_000
# #125: every file costs a request round trip (Canvas, then the redirect to file storage) on
# top of its bytes; sync downloads this many files at a time (sync.DEFAULT_MAX_WORKERS).
REQUEST_SECONDS = 0.5
PARALLEL_DOWNLOADS = 4
# #125: the web page's model of a whole sync, not only its downloads. These are guesses, not yet
# checked against a timed real sync.
COURSE_SECONDS = 5.0  # listing one course: its lists and modules
READ_SECONDS = 0.3  # reading one file's text for search (one at a time)
_ITEM_PARTS = {Assignment: "assignments", Page: "pages", Announcement: "announcements",
               Discussion: "discussions"}
_clock = perf_counter


class SetupConnection(Protocol):
    def get_courses(self, term: str | None = None, all_terms: bool = False) -> list[Course]: ...

    def list_course_files(self, course: Course) -> list[CourseFile]: ...

    def get_course_items(self, course: Course, parts: set[str] | None = None) -> list[CourseItem]: ...

    def fetch_file(self, file_id: int) -> bytes: ...


@dataclass
class SyncChoices:
    """What a later sync reads. Defaults preserve the original sync behavior.

    `past_terms` is first-run setup's one question "download all your past terms too? (one
    time)": True adds every course from a past term to `courses`, each downloaded once and then
    skipped. It does not freeze `courses`, so `courses=None` still means every active course,
    including next term's."""

    courses: list[int] | None = None
    parts: set[str] | None = None
    schedule: str = "off"
    ocr: bool = False  # #130: read scans with OCR on sync; off unless the user turns it on
    past_terms: bool = False  # #115: download every past-term course once

    def __post_init__(self) -> None:
        self.courses = list(self.courses) if self.courses is not None else None
        self.parts = set(SYNC_PARTS) if self.parts is None else set(self.parts) & SYNC_PARTS
        if self.schedule not in {"off", "daily", "weekly"}:
            self.schedule = "off"
        self.past_terms = self.past_terms is True


def stored_courses(archive_dir: str | os.PathLike,
                   active_ids: set[int] | None = None) -> dict[int, DoneCourse]:
    """S3-14 (#114). The past-term courses already fully stored in the archive at `archive_dir`,
    by course id, for `scan_courses(stored=...)`. Reads the archive's index.db without creating
    it, so setup before the first sync finds none. A course in `active_ids` (when the caller
    knows the active courses) is left out: an active course can still change."""
    done = read_done_courses(Path(archive_dir) / "index.db")
    if active_ids:
        done = {course_id: course for course_id, course in done.items() if course_id not in active_ids}
    return done


def duration(file_count: int, total_bytes: int, rate: float) -> float | None:
    """#125. Rough seconds to download `file_count` files of `total_bytes` in all at `rate`
    bytes/second: a round trip per file, spread over the parallel downloads, plus the bytes.
    None for no files, so a course without files shows no misleading time. The one place this
    is worked out (estimate, scan_courses and retime all use it)."""
    if file_count <= 0:
        return None
    return file_count * REQUEST_SECONDS / PARALLEL_DOWNLOADS + total_bytes / max(rate, 1.0)


@dataclass
class ScannedEstimate(CourseEstimate):
    """A scanned course that also knows how many of each part it has, e.g. {"pages": 3}."""

    items: dict[str, int] = field(default_factory=dict)
    saved_files: int = 0  # how many of its files the coursework folder already holds
    saved_bytes: int = 0


def with_saved(estimates: list[CourseEstimate], archive_dir: str | os.PathLike,
               first: set[int] | None = None) -> list[CourseEstimate]:
    """The estimates, each knowing how many of its files are already in the folder at
    `archive_dir`, so the time and size left are only for the rest. Looks at the disk now, so it
    is right for a folder chosen after the scan. A sync skips a file it already has.

    A count, not a file-by-file match: a file changed in Canvas since is counted as saved. Two
    courses with the same code share a folder: its files count for a course in `first` (the
    current ones) before any other, and never twice."""
    from .sync import safe_name  # here, because sync.py imports this module

    left: dict[str, tuple[int, int]] = {}
    result = list(estimates)
    order = sorted(range(len(result)), key=lambda i: (
        result[i].course is None or result[i].course.course_id not in (first or set())))
    for i in order:
        item = result[i]
        if item.course is None or item.reason or item.stored or not item.file_count:
            continue
        name = safe_name(item.course.code)
        if name not in left:
            left[name] = _saved_in(Path(archive_dir) / name / "files")
        count, size = left[name]
        files = min(count, item.file_count)
        saved = item.total_bytes if files == item.file_count else min(size, item.total_bytes)
        left[name] = (count - files, max(size - saved, 0))
        known = {f.name: getattr(item, f.name) for f in fields(item)}
        result[i] = ScannedEstimate(**{**known, "saved_files": files, "saved_bytes": saved})
    return result


def _saved_in(folder: Path) -> tuple[int, int]:
    """How many files, and bytes, a course's files folder holds. The .md text Canvas Getter
    writes beside a file is not a file from Canvas."""
    count = size = 0
    try:
        with os.scandir(folder) as entries:
            sizes = {entry.name: entry.stat().st_size for entry in entries if entry.is_file()}
    except OSError:
        return 0, 0  # not saved yet, or not readable: nothing to take off
    for name, length in sizes.items():
        if not (name.endswith(".md") and name[:-3] in sizes):
            count, size = count + 1, size + length
    return count, size


def for_parts(item: CourseEstimate, parts: set[str]) -> CourseEstimate:
    """#125. A scanned course as a sync of `parts` sees it, timed for the whole sync: a fixed
    cost for the course, its downloads and their text, and a request for each submission and
    discussion. A course already saved has nothing left; an unknown one stays unknown."""
    if item.reason:
        return item
    if item.stored:
        return replace(item, file_count=0, total_bytes=0, estimated_seconds=None)
    have, have_bytes = getattr(item, "saved_files", 0), getattr(item, "saved_bytes", 0)
    files, size = (item.file_count - have, item.total_bytes - have_bytes) if "files" in parts else (0, 0)
    items = getattr(item, "items", {})
    requests = (items.get("assignments", 0) if "submissions" in parts else 0) \
        + (items.get("discussions", 0) if "discussions" in parts else 0)
    seconds = (COURSE_SECONDS + (duration(files, size, DEFAULT_DOWNLOAD_BYTES_PER_SECOND) or 0.0)
               + files * READ_SECONDS + requests * REQUEST_SECONDS / PARALLEL_DOWNLOADS)
    return replace(item, file_count=files, total_bytes=size, estimated_seconds=seconds)


def probe_file(files: Iterable[CourseFile]) -> CourseFile | None:
    """#125. The file the speed probe downloads: the largest with a known size up to
    PROBE_MAX_BYTES, or the smallest when every file is bigger than that. None without one."""
    sized = [file for file in files if file.size > 0]
    fits = [file for file in sized if file.size <= PROBE_MAX_BYTES]
    if fits:
        return max(fits, key=lambda file: file.size)
    return min(sized, key=lambda file: file.size, default=None)


def available_courses(conn: SetupConnection) -> list[Course]:
    """All courses Canvas still exposes, including completed terms, grouped by the caller."""
    return conn.get_courses(all_terms=True)


def _course_files(conn: SetupConnection, course: Course,
                  counts: dict[str, int] | None = None) -> list[CourseFile]:
    """Every file sync would download for this course, found the same way sync finds them:
    the Files list, File items in modules, and /files/<id> links in assignment, page,
    announcement and syllabus HTML. All parts are scanned (parts=None), because sync pulls
    files linked inside assignment and page bodies too, so a files-only scan would undercount.
    This is why a course that hides its Files tab but posts files through modules or links is
    counted correctly, where the Files list alone would read zero."""
    items = conn.get_course_items(course, parts=None)
    for item in items:
        part = _ITEM_PARTS.get(type(item))
        if counts is not None and part:
            counts[part] = counts.get(part, 0) + 1
    return [item for item in items if isinstance(item, CourseFile)]


def estimate(conn: SetupConnection, course: Course,
             rate: float = DEFAULT_DOWNLOAD_BYTES_PER_SECOND,
             rate_measured: bool = False) -> CourseEstimate:
    """Estimate a course by finding its files the way sync does (not the Files list alone), so
    the count and size match what sync will download.

    `rate` is bytes/second for the duration estimate: the measured rate from measure_rate when
    the user allowed the probe, otherwise the conservative fallback. `rate_measured` records
    which, so a caller can label the time as measured or rough. A course with no files has no
    duration (None), so it is not shown with a misleading non-zero time."""
    try:
        files = _course_files(conn, course)
    except (NotAvailable, CanvasUnreachable) as error:
        return CourseEstimate(course=course, reason=getattr(error, "reason", str(error)))
    total_bytes = sum(file.size for file in files)
    return CourseEstimate(course=course, file_count=len(files), total_bytes=total_bytes,
                          estimated_seconds=duration(len(files), total_bytes, rate),
                          rate_measured=rate_measured)


def _probe_file_in_scope(conn: SetupConnection, courses: list[Course],
                         choices: SyncChoices) -> CourseFile | None:
    """The probe file (see probe_file) among the files the user's choices would actually sync.

    Only courses the user selected and only the files part are considered, so the probe never
    downloads coursework outside the user's choices. Files are found the way sync finds them
    (via get_course_items), so a modules-only course is still covered. A course whose scan
    fails is skipped. Files with no known size are ignored (nothing to time)."""
    if "files" not in choices.parts:
        return None
    chosen = set(choices.courses) if choices.courses is not None else None
    found: list[CourseFile] = []
    for course in courses:
        if chosen is not None and course.course_id not in chosen:
            continue
        try:
            found += _course_files(conn, course)
        except (NotAvailable, CanvasUnreachable):
            continue
    return probe_file(found)


def measure_rate(conn: SetupConnection, courses: list[Course],
                 choices: SyncChoices) -> float | None:
    """Measure download bytes/second by downloading one real file, or None when it cannot.

    Picks the largest file up to PROBE_MAX_BYTES the user's choices would sync (#125: a tiny
    file times the round trip, not the transfer), downloads it once, and times it. The
    bytes are discarded; the probe never downloads a file outside the user's chosen courses and
    parts, so nothing out of scope is fetched. Returns None when there is no in-scope file, the
    chosen file is blocked or locked, or the download fails, in which case the caller falls back
    to the conservative rate and the estimate is marked not measured. The caller must get the
    user's consent before calling this, since it performs one real download."""
    file = _probe_file_in_scope(conn, courses, choices)
    if file is None:
        return None
    started = _clock()
    try:
        data = conn.fetch_file(file.item_id)
    except (NotAvailable, CanvasUnreachable):
        return None
    elapsed = max(_clock() - started, 0.001)
    if not data:
        return None
    return len(data) / elapsed


def estimate_all(conn: SetupConnection, courses: list[Course],
                 rate: float | None = None,
                 progress: Callable[[CourseEstimate, int, int], None] | None = None,
                 stored: dict[int, DoneCourse] | None = None) -> list[CourseEstimate]:
    """Estimate every course by finding its files the way sync does (no downloads).

    This is one full discovery pass, the same per-course work sync does minus `fetch_file`, so
    it is as slow as a sync's read phase and is meant to run once at setup. It does not cap or
    skip courses: a long course history is a long wait, reported live through `progress`.

    `rate` is a measured bytes/second (from measure_rate) when the user allowed the probe; None
    uses the conservative fallback and marks each estimate's time as not measured. `progress`, if
    given, is called with each finished estimate and its 1-based position, so a caller can show
    "Scanning <course>... N files" as the pass runs."""
    estimates, _ = scan_courses(conn, courses, rate=rate, progress=progress, stored=stored)
    return estimates


def scan_courses(conn: SetupConnection, courses: list[Course],
                 rate: float | None = None,
                 progress: Callable[[CourseEstimate, int, int], None] | None = None,
                 stored: dict[int, DoneCourse] | None = None
                 ) -> tuple[list[CourseEstimate], dict[int, list[CourseFile]]]:
    """One discovery pass that returns both the estimates and the files found per course, so a
    caller can estimate, measure a probe and recompute times without ever rescanning a course.

    The returned mapping is keyed by course id and holds the files sync would download for that
    course; a course whose scan failed is absent from the mapping (its estimate carries the
    reason). This is the single scan setup relies on; `estimate_all` is a thin wrapper that
    drops the files.

    `stored` (from `stored_courses`) names past-term courses already fully stored in the
    archive (#114). Such a course is not scanned in Canvas again, since a finished course does
    not change: its estimate is the stored file count and bytes, marked `stored`, with no time
    (nothing is left to download), and it has no entry in the mapping, so the speed probe never
    downloads from it."""
    measured = rate is not None
    effective_rate = rate if measured else DEFAULT_DOWNLOAD_BYTES_PER_SECOND
    estimates: list[CourseEstimate] = []
    files_by_course: dict[int, list[CourseFile]] = {}
    for number, course in enumerate(courses, start=1):
        done = (stored or {}).get(course.course_id)
        if done is not None:
            item = CourseEstimate(course=course, file_count=done.file_count,
                                  total_bytes=done.total_bytes, stored=True)
            estimates.append(item)
            if progress is not None:
                progress(item, number, len(courses))
            continue
        counts: dict[str, int] = {}
        try:
            files = _course_files(conn, course, counts)
        except (NotAvailable, CanvasUnreachable) as error:
            item = CourseEstimate(course=course, reason=getattr(error, "reason", str(error)))
        else:
            files_by_course[course.course_id] = files
            total_bytes = sum(file.size for file in files)
            item = ScannedEstimate(course=course, file_count=len(files), total_bytes=total_bytes,
                                   estimated_seconds=duration(len(files), total_bytes, effective_rate),
                                   rate_measured=measured, items=counts)
        estimates.append(item)
        if progress is not None:
            progress(item, number, len(courses))
    return estimates, files_by_course


def retime(estimates: list[CourseEstimate], rate: float | None) -> list[CourseEstimate]:
    """Return copies of the cached estimates with their durations recomputed for `rate`, without
    rescanning. `rate` is a measured bytes/second (marks the time measured) or None for the
    conservative fallback. A course with no files (or an unknown reason) keeps no duration."""
    measured = rate is not None
    effective_rate = rate if measured else DEFAULT_DOWNLOAD_BYTES_PER_SECOND
    retimed: list[CourseEstimate] = []
    for item in estimates:
        if item.reason or item.stored:  # #114: a stored course has nothing left to download
            seconds = None
        else:
            seconds = duration(item.file_count, item.total_bytes, effective_rate)
        retimed.append(replace(item, estimated_seconds=seconds, rate_measured=measured))
    return retimed


def _probe_file_from(files_by_course: dict[int, list[CourseFile]],
                     choices: SyncChoices) -> CourseFile | None:
    """The probe file (see probe_file) the choices would sync, chosen from already-scanned files
    so no course is read again. Only selected courses and only the files part count, so the
    probe stays in the user's scope."""
    if "files" not in choices.parts:
        return None
    chosen = set(choices.courses) if choices.courses is not None else None
    return probe_file(file for course_id, files in files_by_course.items()
                      if chosen is None or course_id in chosen for file in files)


def measure_rate_from(conn: SetupConnection, files_by_course: dict[int, list[CourseFile]],
                      choices: SyncChoices) -> float | None:
    """Measure download bytes/second from one already-discovered in-scope file, with no rescan.

    Picks the probe file (largest up to PROBE_MAX_BYTES, #125) from the cached scan, downloads
    it once and times it. The
    bytes are discarded; nothing outside the user's chosen courses and parts is fetched. Returns
    None when there is no in-scope file, the file is blocked or locked, or the download fails, in
    which case the caller falls back to the conservative rate. Get the user's consent first, as
    this performs one real download."""
    file = _probe_file_from(files_by_course, choices)
    if file is None:
        return None
    started = _clock()
    try:
        data = conn.fetch_file(file.item_id)
    except (NotAvailable, CanvasUnreachable):
        return None
    elapsed = max(_clock() - started, 0.001)
    if not data:
        return None
    return len(data) / elapsed


def total_for(estimates: list[CourseEstimate],
              selected: list[int] | None = None) -> StorageTotal:
    """Sum the download size and time across the selected courses, for a live running total as
    the user ticks courses on and off in setup.

    `selected` is the chosen course ids; None means every estimate. A course with an unknown
    estimate (unavailable, or past the time cap) is counted in but contributes no size or time,
    and sets `complete` False so the caller can show the total as a lower bound. Durations add
    only when present, so the time is None until at least one included course has one. A course
    already stored in the archive (#114) adds its files and bytes (they are on disk) but no
    time, since nothing is left to download."""
    chosen = set(selected) if selected is not None else None
    total = StorageTotal()
    for item in estimates:
        if chosen is not None and (item.course is None or item.course.course_id not in chosen):
            continue
        total.course_count += 1
        if item.reason:
            total.complete = False
            continue
        total.file_count += item.file_count
        total.total_bytes += item.total_bytes
        total.saved_files += getattr(item, "saved_files", 0)
        total.saved_bytes += getattr(item, "saved_bytes", 0)
        if item.estimated_seconds is not None:
            total.estimated_seconds = (total.estimated_seconds or 0.0) + item.estimated_seconds
    return total
