"""SyncCoursework: runs one sync, start to finish.

This method IS the sequence diagram (docs/design/sequence.png), step for step. The numbers in
the comments are the message numbers from the collaboration diagram (1.1.2, 1.1.3, ...). If you change the order
here, change the diagrams too, or they stop describing the code.

It only calls other classes, so the tests run it with a fake CanvasConnection.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .canvas_connection import (
    LOCKED_REASON,
    CanvasConnection,
    CanvasUnreachable,
    NotAvailable,
    TokenRejected,
)
from .models import Assignment, Course, CourseFile, CourseItem, Discussion, FileStatus
from .search_index import SearchIndex
from .sync_progress import SyncProgress
from .sync_report import SyncReport
from .user import secure_dir

# The reason a sync records when Canvas stops accepting the token. The CLI looks for it (S2-17).
TOKEN_REJECTED = "Canvas rejected the access token"

WINDOWS_RESERVED ={"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10))}


def safe_name(name: str) -> str:
    """A file name that works on Windows, macOS and Linux (NFR-07). Keeps the extension."""
    bad = '<>:"/\\|?*'
    out = "".join("_" if c in bad or ord(c) < 32 else c for c in name).strip(" .")
    stem, dot, ext = out.rpartition(".") if "." in out else (out, "", "")
    if len(ext) > 10:  # not really an extension
        stem, dot, ext = out, "", ""
    stem = stem[:110]
    if stem.upper() in WINDOWS_RESERVED:
        stem += "_"
    return (stem + dot + ext) or "untitled"


def unique_name(name: str, item_id: int) -> str:
    """Two items can share a title ("Welcome", "slides.pdf"). The id keeps them apart."""
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    return f"{stem}-{item_id}{dot}{ext}"


GIVE_UP_AFTER = 2  # a Canvas that is down fails every course; stop waiting through retries for each
DEFAULT_MAX_WORKERS = 4


class SyncCoursework:
    def __init__(self, connection: CanvasConnection, archive_dir: str | os.PathLike,
                 progress: Callable[[str], None] | None = None,
                 max_workers: int = DEFAULT_MAX_WORKERS):
        """`progress` gets one line of text at a time while the sync runs (S2-03).

        Downloads use a bounded pool, while all local writes, extraction and report updates stay
        in the calling thread so progress and report ordering remain deterministic.
        """
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self.progress = SyncProgress(progress)
        self.connection = connection
        self.archive = Path(archive_dir)
        self.index = SearchIndex(self.archive / "index.db")
        self.max_workers = max_workers

    def sync(self, term: str | None = None) -> SyncReport:
        report = SyncReport()

        # #59, NFR-01: the archive folder is owner-only (0700). If an older BARD left it
        # readable by others, tighten it and say so once before saving anything into it.
        if secure_dir(self.archive):
            self.progress.message(f"Tightened {self.archive} so only you can read it.")

        # 1.1.2 verifyToken(): a rejected token stops the sync before anything is saved
        try:
            self.connection.verify_token()
        except TokenRejected:
            report.record_missed("everything", TOKEN_REJECTED)
            return report

        # 1.1.3 getCourses(term), 1.1.3.1 createCourse
        try:
            courses = self.connection.get_courses(term)
        except (TokenRejected, NotAvailable) as e:
            report.record_missed("course list", getattr(e, "reason", TOKEN_REJECTED))
            return report
        except CanvasUnreachable as e:  # still failing after every retry
            report.record_missed("course list", str(e))
            return report
        report.courses = courses
        self.connection.on_part = self.progress.part_started  # "reading pages..." as each part starts
        in_a_row = 0  # courses in a row that Canvas could not answer after every retry
        for number, course in enumerate(courses, start=1):
            try:
                if in_a_row >= GIVE_UP_AFTER:
                    reason = f"not tried: Canvas was unreachable for {GIVE_UP_AFTER} courses in a row"
                    report.record_missed(course.code, reason)
                    self.progress.course_skipped(course, reason)
                    continue
                self.progress.course_started(course, number, len(courses))
                # getCourseItems(course): every page of results (sequence diagram)
                try:
                    items = self.connection.get_course_items(course)
                except (NotAvailable, CanvasUnreachable) as e:
                    reason = e.reason if isinstance(e, NotAvailable) else str(e)
                    report.record_missed(course.code, reason)
                    self.progress.course_skipped(course, reason)
                    in_a_row = in_a_row + 1 if isinstance(e, CanvasUnreachable) else 0
                    continue
                in_a_row = 0
                self._note_part_outcomes(course, report)
                self.progress.items_found(items)
                files: list[CourseFile] = []
                for item in items:
                    if isinstance(item, CourseFile):
                        files.append(item)
                    else:
                        self._save_text(course, item, report)  # an assignment, page or announcement
                        if isinstance(item, Assignment):
                            self._save_submission(course, item, report)  # S2-12
                        elif isinstance(item, Discussion) and item.blocked:
                            # #73: the topic message is saved, but its replies could not be read
                            # (hidden until you post, or the tab switched off). Report it honestly.
                            report.record_missed(f"{item.title} (replies)", item.blocked_reason)
                    course.items.append(item)
                self._save_files(course, files, report)
                self.progress.course_finished()
            except TokenRejected:
                # The token stopped working partway (expired or revoked in Canvas). Every later
                # call would fail too, so stop here. What is already saved stays (S2-17).
                report.record_missed(course.code, TOKEN_REJECTED)
                return report

        # 1.1.4 summarize() happens in the UI, which calls report.summarize()
        return report

    def _note_part_outcomes(self, course: Course, report: SyncReport) -> None:
        """What each tab answered, for the coverage report. A connection that does not say (the
        fake one) leaves the report to derive it from the items. Only what the items cannot show
        is kept: a switched-off tab, a part that kept failing, and modules that came back empty. A switched-off tab stays
        blocked even when its files or pages were found another way (S2-03); the report says how
        many were still saved."""
        results = getattr(self.connection, "part_results", None) or {}
        for part, result in results.items():
            if result.startswith("blocked"):
                report.part_outcomes[(course.code, part)] = ("blocked", result.removeprefix("blocked: "))
            elif result.startswith("error"):  # still failing after every retry (S2-03)
                report.part_outcomes[(course.code, part)] = ("error", result.removeprefix("error: "))
            elif part == "modules" and result == "empty":
                report.part_outcomes[(course.code, part)] = ("empty", "")

    def _folder(self, course: Course, kind: str) -> Path:
        d = self.archive / safe_name(course.code) / kind
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save_text(self, course: Course, item: CourseItem, report: SyncReport) -> None:
        kind = type(item).__name__.lower() + "s"  # "assignments", "pages", ...
        path = self._folder(course, kind) / unique_name(safe_name(item.title) + ".md", item.item_id)
        path.write_text(item.to_text(), encoding="utf-8")
        item.local_path = path.relative_to(self.archive).as_posix()
        report.record_saved(item.local_path)
        self.index.stamp_first_seen(item)
        self.index.add_item(item)  # FR-06: the CLI searches <archive>/index.db

    def _file_path(self, course: Course, f: CourseFile, folder: str, name: str | None) -> Path:
        return self._folder(course, folder) / unique_name(safe_name(name or f.file_name or f.title), f.item_id)

    def _fetch_file(self, file_id: int) -> tuple[bytes | None, NotAvailable | CanvasUnreachable | None]:
        try:
            return self.connection.fetch_file(file_id), None
        except (NotAvailable, CanvasUnreachable) as error:
            return None, error

    def _save_files(self, course: Course, files: list[CourseFile], report: SyncReport) -> None:
        """Fetch changed course files concurrently, then save them in Canvas order.

        The worker threads only perform Canvas I/O. Local writes, extraction, indexing, progress,
        and report updates stay ordered in this thread. That keeps the archive deterministic while
        allowing the latency-bound downloads to overlap.
        """
        if not files:
            return
        with ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="bard-download") as pool:
            jobs: list[tuple[CourseFile, Path, Future[tuple[bytes | None,
                                                               NotAvailable | CanvasUnreachable | None]] | None]] = []
            for f in files:
                path = self._file_path(course, f, "files", None)
                future = None if f.is_unchanged(path) else pool.submit(self._fetch_file, f.item_id)
                jobs.append((f, path, future))
            for f, _path, future in jobs:
                if future is None:
                    self._save_file(course, f, report)
                else:
                    data, error = future.result()
                    self._save_file(course, f, report, data=data, fetch_error=error)

    def _save_file(self, course: Course, f: CourseFile, report: SyncReport,
                   folder: str = "files", name: str | None = None,
                   data: bytes | None = None,
                   fetch_error: NotAvailable | CanvasUnreachable | None = None) -> None:
        """`folder` and `name` let a caller save a file somewhere other than the course's plain
        "files" folder, under a different name (S2-12: the user's own submission files, saved
        under "submissions", named so it is clear which assignment they belong to).

        `data` and `fetch_error` are used by the bounded download pool. They are mutually exclusive
        with a fetch performed here, and keep all state changes in the calling thread.
        """
        path = self._file_path(course, f, folder, name)
        # alt [unchanged since last sync]: skip (NFR-03)
        if f.is_unchanged(path):
            f.local_path = path.relative_to(self.archive).as_posix()
            f.status, f.status_reason = FileStatus.SAVED, "unchanged since the last sync"
            self.index.stamp_first_seen(f)
            # S2-11: re-check a saved PDF/Word original without downloading it again, so a file
            # that was unreadable keeps reporting its reason; its .md, if any, is not rewritten.
            f.check_still_readable(path)
            if f.status == FileStatus.UNREADABLE:
                report.record_missed(f.file_name or f.title, f.status_reason)
            self.progress.file_done(f, unchanged=True)
            return
        # alt [new or changed]: fetchFile(fileId), either here or in the bounded pool.
        if fetch_error is None and data is None:
            data, fetch_error = self._fetch_file(f.item_id)
        if fetch_error is not None:
            if isinstance(fetch_error, NotAvailable):
                f.status = FileStatus.LOCKED if fetch_error.reason == LOCKED_REASON else FileStatus.BLOCKED
                f.status_reason = fetch_error.reason
            else:
                f.status, f.status_reason = FileStatus.FAILED, str(fetch_error)
            report.record_missed(f.file_name or f.title, f.status_reason)
            self.progress.file_done(f)
            return
        assert data is not None
        path.write_bytes(data)
        if f.updated_at:  # remember Canvas's timestamp, so is_unchanged() can compare next time
            os.utime(path, (f.updated_at.timestamp(), f.updated_at.timestamp()))
        f.local_path = path.relative_to(self.archive).as_posix()
        f.status, f.status_reason = FileStatus.SAVED, "downloaded"
        self.index.stamp_first_seen(f)
        report.record_saved(f.local_path)
        self.progress.file_done(f)
        # S2-10: a PDF or Word file gets a .md copy, its text goes on the item, and into the
        # search index. Anything else is left alone (extract_text() returns False and nothing
        # here runs). S2-11: a PDF or Word file whose text could not be read is saved (the
        # original stays) but marked unreadable, with its reason, in the report.
        if f.extract_text(path):
            f.text_path = f.local_path + ".md"
            self.index.add_item(f)
        elif f.status == FileStatus.UNREADABLE:
            report.record_missed(f.file_name or f.title, f.status_reason)

    def _save_submission(self, course: Course, assignment: Assignment, report: SyncReport) -> None:
        """S2-12. The user's own files handed in for `assignment` (never another student's:
        CanvasConnection.get_own_submission() only ever asks for "self"), saved under the
        course's "submissions" folder, named so it is clear which assignment they belong to.
        An assignment with nothing handed in saves nothing and is not an error."""
        try:
            submission = self.connection.get_own_submission(course, assignment.item_id)
        except NotAvailable as e:
            report.record_missed(f"{assignment.title} (submission)", e.reason)
            return
        except CanvasUnreachable as e:
            report.record_missed(f"{assignment.title} (submission)", str(e))
            return
        if submission is None:
            return  # nothing handed in: not an error
        assignment.submission = submission
        for attachment in submission.attachments:
            self._save_file(course, attachment, report, folder="submissions",
                            name=f"{assignment.title}-{attachment.file_name or attachment.title}")
