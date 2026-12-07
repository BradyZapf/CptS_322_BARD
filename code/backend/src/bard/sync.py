"""SyncCoursework: runs one sync, start to finish.

This method IS the sequence diagram (docs/design/sequence.png), step for step. The numbers in
the comments are the message numbers from the collaboration diagram (1.1.2, 1.1.3, ...). If you change the order
here, change the diagrams too, or they stop describing the code.

It only calls other classes, so the tests run it with a fake CanvasConnection.
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .canvas_connection import (
    LOCKED_REASON,
    CanvasConnection,
    CanvasUnreachable,
    NotAvailable,
    TokenRejected,
)
from .models import (
    Assignment,
    Course,
    CourseFile,
    CourseItem,
    Discussion,
    FileStatus,
    Submission,
    is_partly_read,
)
from .ocr import MissingOcr
from .search_index import SearchIndex
from .semantic import INSTALL_HINT, Embedder, UpdateResult, VectorIndex, load_embedder
from .sync_progress import SyncProgress
from .sync_report import SyncReport
from .user import secure_dir

if TYPE_CHECKING:
    from .setup import SyncChoices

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


_NOT_LOADED = object()


def describe_meaning_update(result: UpdateResult) -> str:
    """S3-13c. The report's one line about search by meaning after a sync or a rebuild."""
    if result.rebuilt:
        return (f"Search by meaning: rebuilt, {result.items_embedded} items "
                f"({result.passages_embedded} passages) embedded.")
    if result.items_embedded:
        return (f"Search by meaning: embedded {result.items_embedded} new or changed items "
                f"({result.passages_embedded} passages); {result.items_unchanged} unchanged.")
    return f"Search by meaning: up to date ({result.items_unchanged} items)."


GIVE_UP_AFTER = 2  # a Canvas that is down fails every course; stop waiting through retries for each
DEFAULT_MAX_WORKERS = 4


class SyncCoursework:
    def __init__(self, connection: CanvasConnection, archive_dir: str | os.PathLike,
                 progress: Callable[[str], None] | None = None, choices: SyncChoices | None = None,
                 max_workers: int = DEFAULT_MAX_WORKERS,
                 embedder: Embedder | None | object = _NOT_LOADED, ocr: Any = None):
        """`progress` gets one line of text at a time while the sync runs (S2-03). `embedder` is
        for tests (S3-13); left out, the real model is used if it is installed. `ocr` is what
        bard.ocr.find_engine() returned (S3-12); None means no OCR, as before S3-12.

        Downloads use a bounded pool, while all local writes, extraction and report updates stay
        in the calling thread so progress and report ordering remain deterministic.
        """
        from .setup import SYNC_PARTS, SyncChoices

        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self.progress = SyncProgress(progress)
        self.ocr = ocr
        self.connection = connection
        self.archive = Path(archive_dir)
        self.index = SearchIndex(self.archive / "index.db")
        self.embedder = embedder
        self.choices = choices or SyncChoices()
        self._all_parts_chosen = self.choices.parts == SYNC_PARTS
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
        selected_ids = self.choices.courses
        if selected_ids is not None:
            available_ids = {course.course_id for course in courses}
            for course_id in selected_ids:
                if course_id not in available_ids:
                    report.record_missed(
                        f"course {course_id}",
                        "chosen course is not active or is no longer available in Canvas",
                    )
            courses = [course for course in courses if course.course_id in selected_ids]
        report.courses = courses
        self.connection.on_part = self.progress.part_started  # "reading pages..." as each part starts
        in_a_row = 0  # courses in a row that Canvas could not answer after every retry
        # Listing and downloading share one bounded pool. The connection submits the independent
        # lists to this pool, then _save_files reuses it for the latency-bound downloads.
        with ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="bard-sync") as pool:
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
                        items = self._get_course_items(course, pool)
                    except (NotAvailable, CanvasUnreachable) as e:
                        reason = e.reason if isinstance(e, NotAvailable) else str(e)
                        report.record_missed(course.code, reason)
                        self.progress.course_skipped(course, reason)
                        in_a_row = in_a_row + 1 if isinstance(e, CanvasUnreachable) else 0
                        continue
                    in_a_row = 0
                    self._note_part_outcomes(course, report)
                    self.progress.items_found(items)
                    selected_parts = self.choices.parts or set()
                    submission_jobs = {
                        item.item_id: pool.submit(self._fetch_submission, course, item)
                        for item in items if isinstance(item, Assignment)
                    } if "submissions" in selected_parts else {}
                    with self.index.batch():
                        files: list[CourseFile] = []
                        for item in items:
                            if isinstance(item, CourseFile):
                                files.append(item)  # 1.1.3.1.1 createCourseFile, in _save_files
                                course.items.append(item)
                            elif isinstance(item, Assignment):
                                if "assignments" in selected_parts:
                                    self._save_text(course, item, report)
                                    course.items.append(item)
                                if "submissions" in selected_parts:
                                    self._save_submission(  # S2-12
                                        course, item, report,
                                        submission_future=submission_jobs[item.item_id], pool=pool)
                            else:
                                self._save_text(course, item, report)  # a page, announcement or discussion
                                if isinstance(item, Discussion) and item.blocked:
                                    # #73: the topic message is saved, but its replies could not be
                                    # read (hidden until you post, or the tab switched off). Report
                                    # it honestly.
                                    report.record_missed(f"{item.title} (replies)", item.blocked_reason)
                                course.items.append(item)
                        self._save_files(course, files, report, pool=pool)
                    self.progress.course_finished()
                except TokenRejected:
                    # The token stopped working partway (expired or revoked in Canvas). Every later
                    # call would fail too, so stop here. What is already saved stays (S2-17).
                    report.record_missed(course.code, TOKEN_REJECTED)
                    return report

        # S3-13c updateVectors(): embed what is new or changed, so search by meaning finds it
        self._update_meaning_index(report)

        # 1.1.4 summarize() happens in the UI, which calls report.summarize()
        return report

    def _update_meaning_index(self, report: SyncReport) -> None:
        """S3-13c. Optional: without the model, the sync is exactly as before and the report
        says how to turn search by meaning on. A failure here never undoes the sync."""
        if self.embedder is _NOT_LOADED:
            embedder, reason = load_embedder()
        else:
            embedder, reason = self.embedder, INSTALL_HINT  # type: ignore[assignment]
        if embedder is None:
            report.meaning_note = reason or INSTALL_HINT
            return
        try:
            result = VectorIndex(self.archive / "index.db").update(
                embedder, progress=self.progress.message)  # type: ignore[arg-type]
        except Exception as e:
            report.meaning_note = (f"Search by meaning was not updated: {e}. Your coursework is "
                                   "saved, and the next sync tries again.")
            return
        report.meaning_note = describe_meaning_update(result)

    def _get_course_items(self, course: Course, pool: ThreadPoolExecutor) -> list[CourseItem]:
        """Pass the chosen parts (S3-14) and the shared pool to the real adapter, while keeping
        old test fakes that take neither compatible."""
        method = self.connection.get_course_items
        params = inspect.signature(method).parameters
        args: tuple[object, ...] = () if self._all_parts_chosen else (self.choices.parts,)
        if "executor" in params:
            return method(course, *args, executor=pool)
        return method(course, *args)

    def _note_part_outcomes(self, course: Course, report: SyncReport) -> None:
        """What each tab answered, for the coverage report. A connection that does not say (the
        fake one) leaves the report to derive it from the items. Only what the items cannot show
        is kept: a switched-off tab, a part that kept failing, and modules that came back empty. A switched-off tab stays
        blocked even when its files or pages were found another way (S2-03); the report says how
        many were still saved."""
        results = getattr(self.connection, "part_results", None) or {}
        for part in ("files", "modules", "assignments", "pages", "announcements"):
            result = results.get(part)
            if result is None:
                continue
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

    def _save_files(self, course: Course, files: list[CourseFile], report: SyncReport,
                    pool: ThreadPoolExecutor) -> None:
        """Fetch changed course files concurrently, then save them in Canvas order.

        The worker threads only perform Canvas I/O. Local writes, extraction, indexing, progress,
        and report updates stay ordered in this thread. That keeps the archive deterministic while
        allowing the latency-bound downloads to overlap.
        """
        if not files:
            return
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
            # S2-11: re-check a saved PDF/Word original without downloading it again, so a file
            # that was unreadable keeps reporting its reason; its .md, if any, is not rewritten.
            # S3-12: unless it is a scan OCR has not tried yet; then it is OCR'd once, now. Set
            # "unchanged" first, so the OCR or "pages not read" reason the check sets is kept.
            f.status, f.status_reason = FileStatus.SAVED, "unchanged since the last sync"
            self.index.stamp_first_seen(f)
            mtime = path.stat().st_mtime
            tried = self.index.ocr_tried_reason(f.local_path, mtime) if self._can_ocr() else ""
            if f.check_still_readable(path, self.ocr, tried,
                                      on_ocr=lambda: self.progress.ocr_started(f),
                                      pages_not_read=self.index.pages_not_read_reason(f.local_path, mtime)):
                f.text_path = f.local_path + ".md"
                self.index.add_item(f)
            self._remember_ocr_results(f, path)
            if f.status == FileStatus.UNREADABLE or is_partly_read(f):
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
        # S3-12: scanned pages and images are read with OCR, when this computer has it.
        if f.extract_text(path, self.ocr, on_ocr=lambda: self.progress.ocr_started(f)):
            f.text_path = f.local_path + ".md"
            self.index.add_item(f)
        # S3-12: a PDF saved with some scanned pages unread is listed too, with why
        if f.status == FileStatus.UNREADABLE or is_partly_read(f):
            report.record_missed(f.file_name or f.title, f.status_reason)
        self._remember_ocr_results(f, path)

    def _can_ocr(self) -> bool:
        return self.ocr is not None and not isinstance(self.ocr, MissingOcr)

    def _remember_ocr_results(self, f: CourseFile, path: Path) -> None:
        """S3-12. If OCR failed on this file, remember it, so the next sync does not try the
        same unchanged file again. If a PDF was saved with pages not read, remember that too,
        so the next sync re-checks this PDF and skips the fully read ones (NFR-03)."""
        mtime = path.stat().st_mtime
        if f.ocr_tried:
            self.index.record_ocr_tried(f.local_path, mtime, f.ocr_tried)
        if is_partly_read(f):
            self.index.record_pages_not_read(f.local_path, mtime, f.status_reason)

    def _fetch_submission(self, course: Course, assignment: Assignment) -> Submission | None | NotAvailable | CanvasUnreachable:
        try:
            return self.connection.get_own_submission(course, assignment.item_id)
        except (NotAvailable, CanvasUnreachable) as error:
            return error

    def _save_submission(
        self, course: Course, assignment: Assignment, report: SyncReport,
        submission_future: Future[Submission | None | NotAvailable | CanvasUnreachable] | None = None,
        pool: ThreadPoolExecutor | None = None,
    ) -> None:
        """S2-12. Save the user's own files handed in for `assignment`.

        Submission lookups may already be running in the shared pool. The result is still applied
        in assignment order so the report and archive remain deterministic.
        """
        result = (submission_future.result() if submission_future is not None
                  else self._fetch_submission(course, assignment))
        if isinstance(result, NotAvailable):
            report.record_missed(f"{assignment.title} (submission)", result.reason)
            return
        if isinstance(result, CanvasUnreachable):
            report.record_missed(f"{assignment.title} (submission)", str(result))
            return
        if result is None:
            return  # nothing handed in: not an error
        assignment.submission = result
        jobs: list[tuple[CourseFile, str, Future[tuple[bytes | None,
                                                       NotAvailable | CanvasUnreachable | None]] | None]] = []
        for attachment in result.attachments:
            name = f"{assignment.title}-{attachment.file_name or attachment.title}"
            path = self._file_path(course, attachment, "submissions", name)
            future = (None if pool is None or attachment.is_unchanged(path)
                      else pool.submit(self._fetch_file, attachment.item_id))
            jobs.append((attachment, name, future))
        for attachment, name, future in jobs:
            if future is None:
                self._save_file(course, attachment, report, folder="submissions", name=name)
            else:
                data, error = future.result()
                self._save_file(course, attachment, report, folder="submissions", name=name,
                                data=data, fetch_error=error)
