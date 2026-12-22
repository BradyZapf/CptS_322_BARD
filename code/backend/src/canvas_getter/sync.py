"""SyncCoursework: runs one sync, start to finish.

This method IS the sequence diagram (docs/design/sequence.png), step for step. The numbers in
the comments are the message numbers from the collaboration diagram (1.1.2, 1.1.3, ...). If you change the order
here, change the diagrams too, or they stop describing the code.

It only calls other classes, so the tests run it with a fake CanvasConnection.
"""

from __future__ import annotations

import inspect
import os
import queue
import re
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import grades
from .ai_guide import GUIDE_NAME, write_guide
from .canvas_connection import (
    LOCKED_REASON,
    CanvasConnection,
    CanvasUnreachable,
    NotAvailable,
    TokenRejected,
)
from .file_text import NOT_OPENED_REASON, TEXT_SUFFIXES
from .models import (
    SAVING_PREFIX,
    Assignment,
    Course,
    CourseFile,
    CourseItem,
    Discussion,
    FileStatus,
    Submission,
    is_partly_read,
    split_ocr_header,
    split_saved_description,
    write_atomic,
)
from .ocr import MissingOcr, unfinished
from .search_index import SearchIndex, item_key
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


class OcrHandedOff(Exception):
    """Raised by _OcrHandoff to stop extract_text() at the point it would read with OCR, before
    it has written anything. The read is running on the OCR worker; _finish_ocr() completes
    the file with its result later."""

    def __init__(self, future: Future[Any]):
        super().__init__("OCR handed to the background worker")
        self.future = future


class OcrWorker:
    """#117. One background thread that runs OCR reads in the order they are handed over. The
    model already uses every core for a page, so one worker is enough. Its thread is a daemon:
    Ctrl+C or a crash ends the sync at once, instead of waiting minutes for a page to finish,
    which a ThreadPoolExecutor worker would make Python do."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[tuple[Future[Any], Callable[..., Any], tuple[Any, ...]] | None] = queue.Queue()
        threading.Thread(target=self._run, name="canvas-getter-ocr", daemon=True).start()

    def submit(self, fn: Callable[..., Any], *args: Any) -> Future[Any]:
        future: Future[Any] = Future()
        self._jobs.put((future, fn, args))
        return future

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            future, fn, args = job
            if not future.set_running_or_notify_cancel():
                continue  # cancelled by stop() before it started
            try:
                future.set_result(fn(*args))
            except BaseException as e:  # handed to whoever waits on the future
                future.set_exception(e)

    def stop(self) -> None:
        """Cancel every read not started yet and let the thread end. A read already running
        finishes on its own, bounded by the per-file OCR time limit."""
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                break
            if job is not None:
                job[0].cancel()
        self._jobs.put(None)


class _OcrHandoff:
    """#117. Stands in for the OCR reader on a file's first pass: instead of reading (20 to 45 s
    a page), it gives the read to the OCR worker and stops the pass, so the sync goes on with
    the next file while the model works. Only the model runs on the worker; every write, index
    change and report line stays on the sync's own thread, as in #110."""

    def __init__(self, reader: Any, pool: OcrWorker):
        self.reader, self.pool = reader, pool
        self.name = getattr(reader, "name", "")
        self.picks = getattr(reader, "picks", False)

    def read_pictures(self, path: Path, pictures: list[Any]) -> Any:
        raise OcrHandedOff(self.pool.submit(self.reader.read_pictures, path, pictures))

    def read_pdf(self, path: Path, pages: list[int]) -> Any:
        raise OcrHandedOff(self.pool.submit(self.reader.read_pdf, path, list(pages)))

    def read_image_file(self, path: Path) -> Any:
        raise OcrHandedOff(self.pool.submit(self.reader.read_image_file, path))


class _OcrResult:
    """Stands in for the OCR reader on a file's second pass: gives back what the worker read."""

    def __init__(self, result: Any, name: str, picks: bool = False):
        self.result, self.name, self.picks = result, name, picks

    def read_pictures(self, path: Path, pictures: list[Any]) -> Any:
        return self.result

    def read_pdf(self, path: Path, pages: list[int]) -> Any:
        return self.result

    def read_image_file(self, path: Path) -> Any:
        return self.result


class _OcrJob:
    """A file waiting for its OCR result, with what its second pass needs."""

    def __init__(self, f: CourseFile, path: Path, future: Future[Any], unchanged: bool,
                 tried: str = "", pages_not_read: str = ""):
        self.f, self.path, self.future, self.unchanged = f, path, future, unchanged
        self.tried, self.pages_not_read = tried, pages_not_read
DEFAULT_MAX_WORKERS = 4

# The originals that get a .md text copy (S2-10, S3-12).
TEXT_SOURCES = {".pdf", ".docx", ".png", ".jpg", ".jpeg", *TEXT_SUFFIXES}


COULD_NOT_WRITE = "could not be saved on this computer"


def _not_saved(error: OSError) -> str:
    return (f"{COULD_NOT_WRITE} ({error.strerror or error}). Files saved before "
            "are safe. Check free space, then sync again")


class SyncCoursework:
    def __init__(self, connection: CanvasConnection, archive_dir: str | os.PathLike,
                 progress: Callable[[str], None] | None = None, choices: SyncChoices | None = None,
                 max_workers: int = DEFAULT_MAX_WORKERS,
                 embedder: Embedder | None | object = _NOT_LOADED, ocr: Any = None):
        """`progress` gets one line of text at a time while the sync runs (S2-03). `embedder` is
        for tests (S3-13); left out, the real model is used if it is installed. `ocr` is what
        canvas_getter.ocr.find_engine() returned (S3-12); None means no OCR, as before S3-12.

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
        self._handoff: _OcrHandoff | None = None  # set only while sync() runs its OCR worker
        self._onetime_ids: set[int] = set()  # S3-14: past-term courses downloaded once this run
        self._grades_only: list[Course] = []  # #148: done courses that still need their grades
        self._transient_failure = False  # S3-14: a file in the current course could not be fetched
        self._ocr_jobs: list[_OcrJob] = []
        self._indexed: dict[str, int] | None = None  # what index.db holds, read on first need
        self._to_mark: list[tuple[Course, int, int]] = []  # past-term courses to record as done
        self._text_failures: set[str] = set()  # course codes with a text copy not written

    def sync(self, term: str | None = None) -> SyncReport:
        report = SyncReport()
        self._indexed, self._to_mark, self._text_failures = None, [], set()

        # #59, NFR-01: the archive folder is owner-only (0700). If an older Canvas Getter left it
        # readable by others, tighten it and say so once before saving anything into it.
        if secure_dir(self.archive, strict=False):
            self.progress.message(f"Tightened {self.archive} so only you can read it.")
        for pattern in (f"*/{SAVING_PREFIX}*", f"*/*/{SAVING_PREFIX}*"):  # from a killed sync
            for leftover in self.archive.glob(pattern):
                shutil.rmtree(leftover, ignore_errors=True)

        # 1.1.2 verifyToken(): a rejected token stops the sync before anything is saved
        try:
            self.connection.verify_token()
        except TokenRejected:
            report.record_missed("everything", TOKEN_REJECTED)
            return report

        # 1.1.3 getCourses(term), 1.1.3.1 createCourse. #132/#115: courses chosen one by one in
        # setup may be from past terms (setup lists every term); _choose_courses looks those up
        # among all of Canvas's courses and downloads each once.
        try:
            courses = self.connection.get_courses(term)
        except (TokenRejected, NotAvailable) as e:
            report.record_missed("course list", getattr(e, "reason", TOKEN_REJECTED))
            return report
        except CanvasUnreachable as e:  # still failing after every retry
            report.record_missed("course list", str(e))
            return report
        self._onetime_ids, self._grades_only = set(), []
        if self.choices.courses is not None or (self.choices.past_terms and term is None):
            courses = self._choose_courses(courses, report, past_terms=term is None)
        report.courses = courses
        self.connection.on_part = self.progress.part_started  # "reading pages..." as each part starts
        # #117: one OCR worker reads scans while the sync goes on (see _OcrHandoff). It only
        # exists when OCR can run; without it, nothing changes from S2-11.
        worker = OcrWorker() if self._can_ocr() else None
        self._handoff = _OcrHandoff(self.ocr, worker) if worker is not None else None
        try:
            return self._sync_courses(courses, report)
        finally:
            self._handoff, self._ocr_jobs = None, []
            if worker is not None:  # after Ctrl+C or a crash, reads still queued are dropped
                worker.stop()

    def _choose_courses(self, courses: list[Course], report: SyncReport,
                        past_terms: bool = True) -> list[Course]:
        """S3-14. The courses this run syncs, from the active ones Canvas listed and the choices.

        An active chosen course syncs every run. A chosen course from a past term (not among
        the active ones), and with `past_terms` every past-term course, is resolved against all
        terms and downloaded once: it goes into `_onetime_ids` and, once fully stored, is skipped
        on later runs, because a finished course will not change. All terms are listed only when
        something needs them, so a run where every pick is active makes no extra Canvas call. A
        chosen id in no term at all is reported missed."""
        active_ids = {course.course_id for course in courses}
        by_id = {course.course_id: course for course in courses}
        if self.choices.courses is not None:
            wanted = list(self.choices.courses)
        else:
            wanted = [course.course_id for course in courses]  # None: every active course
        add_past = past_terms and self.choices.past_terms  # not when one term was asked for
        if add_past or any(course_id not in active_ids for course_id in wanted):
            try:
                all_term_courses = self.connection.get_courses(all_terms=True)
            except (TokenRejected, NotAvailable, CanvasUnreachable) as e:
                all_term_courses = []
                report.record_missed("past-term course list", getattr(e, "reason", str(e)) or TOKEN_REJECTED)
            for course in all_term_courses:
                by_id.setdefault(course.course_id, course)  # keep the active copy if present
            if add_past:
                wanted += [course.course_id for course in all_term_courses
                           if course.course_id not in active_ids and course.course_id not in wanted]
        done = self.index.done_courses()
        graded = self.index.graded_courses(grades.FORMAT_VERSION)
        selected: list[Course] = []
        for course_id in wanted:
            if course_id in active_ids:
                selected.append(by_id[course_id])  # active: sync every run
            elif course_id in by_id:
                stored = done.get(course_id)
                if stored is not None and (self.choices.parts or set()) <= stored.parts:
                    if course_id not in graded and "assignments" in stored.parts:
                        self._grades_only.append(by_id[course_id])
                    continue  # past term, already fully stored with these parts: no re-fetch
                self._onetime_ids.add(course_id)  # past term, not yet stored: fetch once now
                selected.append(by_id[course_id])
            else:
                report.record_missed(
                    f"course {course_id}",
                    "chosen course is no longer available in Canvas",
                )
        # #136: current courses first, so their scans are read before the time limit runs out
        return sorted(selected, key=lambda course: course.course_id not in active_ids)

    def _fully_stored(self, course: Course, report: SyncReport) -> bool:
        """S3-14. True if this run stored `course` completely enough to never fetch it again: no
        file or submission failed for a passing reason (Canvas unreachable) and no part kept
        failing. A blocked or locked file is permanent, so it does not count against it."""
        if self._transient_failure:
            return False
        return not any(code == course.code and outcome == "error"
                       for (code, _part), (outcome, _reason) in report.part_outcomes.items())

    def _sync_courses(self, courses: list[Course], report: SyncReport) -> SyncReport:
        in_a_row = 0  # courses in a row that Canvas could not answer after every retry
        # Listing and downloading share one bounded pool. The connection submits the independent
        # lists to this pool, then _save_files reuses it for the latency-bound downloads.
        with ThreadPoolExecutor(max_workers=self.max_workers,
                                thread_name_prefix="canvas-getter-sync") as pool:
            for number, course in enumerate(courses, start=1):
                try:
                    if in_a_row >= GIVE_UP_AFTER:
                        reason = f"not tried: Canvas was unreachable for {GIVE_UP_AFTER} courses in a row"
                        report.record_missed(course.code, reason)
                        self.progress.course_skipped(course, reason)
                        continue
                    self.progress.course_started(course, number, len(courses))
                    self._transient_failure = False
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
                    assignments = [item for item in items if isinstance(item, Assignment)]
                    graded = (self._prepare_grades(course, assignments)
                              if "assignments" in selected_parts else None)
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
                    self._write_grades(course, graded, assignments, report)
                    self.progress.course_finished()
                    if course.course_id in self._onetime_ids and self._fully_stored(course, report):
                        # S3-14: this past-term course has had its one-time download. Record it,
                        # with what it saved, so later syncs skip it and setup shows it from the
                        # archive (#114) instead of re-fetching a course that will not change.
                        saved = [f for f in files if f.status == FileStatus.SAVED]
                        self._to_mark.append((course, len(saved), sum(f.size for f in saved)))
                        if not any(job.f.course_code == course.code for job in self._ocr_jobs):
                            self._mark_done()  # else after its scans are read and written
                except TokenRejected:
                    # The token stopped working partway (expired or revoked in Canvas). Every later
                    # call would fail too, so stop here. What is already saved stays (S2-17).
                    report.record_missed(course.code, TOKEN_REJECTED)
                    self._finish_ocr(report)  # what OCR already read is kept too
                    self._mark_done()
                    return report

        if in_a_row < GIVE_UP_AFTER:
            self._sync_old_grades(report)
        self._read_saved_files(report)  # files an older version saved without their text

        # #117: wait for the scans still being read, and finish those files, before the
        # meaning index embeds the new .md files and before the report is shown
        self._finish_ocr(report)
        self._mark_done()

        # S3-13c updateVectors(): embed what is new or changed, so search by meaning finds it
        self._update_meaning_index(report)

        # S2-15 writeGuide(): README-for-AI.md at the archive root, for the user's own AI tool.
        # Rewritten only when its text changed. A failure here never undoes the sync.
        try:
            write_guide(self.archive)
        except OSError as e:
            self.progress.message(f"Could not write {GUIDE_NAME}: {e}. Your coursework is saved.")

        # 1.1.4 summarize() happens in the UI, which calls report.summarize()
        return report

    def _prepare_grades(self, course: Course, assignments: list[Assignment]) -> dict | None:
        """#148/#149. Work out grades.json before the assignments are saved, so each .md gets its
        group, comments and rubric. None when the connection read nothing about grades."""
        if not course.grade_data:
            return None
        results = getattr(self.connection, "part_results", None) or {}
        listed = results.get("assignments", "")
        if listed.startswith(("blocked: ", "error: ")):
            course.grade_data["assignments_problem"] = listed.split(": ", 1)[1]
            if listed.startswith("error: "):
                course.grade_data["transient"] = True  # worth asking again
        try:
            data = grades.build(course, assignments, grades.load(self.archive / safe_name(course.code)))
            grades.annotate(assignments, data)
        except Exception:  # an answer shaped in a way we did not expect
            for a in assignments:
                a.group_text = a.feedback = ""
            return {}  # _write_grades says so
        return data

    def _write_grades(self, course: Course, data: dict | None, assignments: list[Assignment],
                      report: SyncReport) -> None:
        """grades.json and grades.md. Not coursework items: not indexed, listed or counted."""
        if data is None:
            return
        not_read = "not saved: Canvas answered in a way Canvas Getter does not understand"
        if not data:
            report.record_missed(f"{course.code} grades", not_read)
            return
        paths = {a.item_id: a.local_path for a in assignments}
        for row in data["assignments"]:
            row["path"] = paths.get(row["id"]) or row.get("path") or ""
        folder = self.archive / safe_name(course.code)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            grades.write(folder, data)
        except (AttributeError, KeyError, TypeError, ValueError):
            report.record_missed(f"{course.code} grades", not_read)
            return
        except OSError as e:
            report.record_missed(f"{course.code} grades", _not_saved(e))
            self._transient_failure = True
            return
        if not course.grade_data.get("transient"):
            self.index.mark_course_graded(course.course_id, grades.FORMAT_VERSION)

    def _sync_old_grades(self, report: SyncReport) -> None:
        """#148. A past-term course stored before grades were saved gets them once: the
        assignment list and the grade reads. No files, pages or submissions are fetched."""
        in_a_row = 0
        for course in self._grades_only:
            if in_a_row >= GIVE_UP_AFTER:  # Canvas is down: the next sync asks again
                return
            try:
                items = self.connection.get_course_items(course, {"assignments"})
            except TokenRejected:
                report.record_missed(f"{course.code} grades", TOKEN_REJECTED)
                return
            except (NotAvailable, CanvasUnreachable) as e:
                report.record_missed(f"{course.code} grades", getattr(e, "reason", str(e)))
                in_a_row = in_a_row + 1 if isinstance(e, CanvasUnreachable) else 0
                continue
            in_a_row = 0
            assignments = [item for item in items if isinstance(item, Assignment)]
            data = self._prepare_grades(course, assignments)
            with self.index.batch():
                for a in assignments:
                    self._keep_saved_description(course, a)
                    self._save_text(course, a, report)
                self._write_grades(course, data, assignments, report)

    def _keep_saved_description(self, course: Course, a: Assignment) -> None:
        """A closed course can lock an assignment's description. Keep the one saved before."""
        if a.description:
            return
        folder = self.archive / safe_name(course.code) / "assignments"
        for path in folder.glob(f"*-{a.item_id}.md"):
            try:
                a.description = split_saved_description(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                pass

    def _mark_done(self) -> None:
        """S3-14. Record the past-term courses waiting to be marked, except one with scans still
        being read (a kill then must leave it to be visited again) or a text copy not written."""
        waiting = {job.f.course_code for job in self._ocr_jobs}
        for course, count, size in [entry for entry in self._to_mark if entry[0].code not in waiting]:
            self._to_mark.remove((course, count, size))
            if course.code not in self._text_failures:
                self.index.mark_course_done(course.course_id, file_count=count, total_bytes=size,
                                            parts=self.choices.parts or set())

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
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass  # the write into it fails next, and is recorded for that item
        return d

    def _save_text(self, course: Course, item: CourseItem, report: SyncReport) -> None:
        kind = type(item).__name__.lower() + "s"  # "assignments", "pages", ...
        path = self._folder(course, kind) / unique_name(safe_name(item.title) + ".md", item.item_id)
        try:
            write_atomic(path, item.to_text())
        except OSError as e:
            report.record_missed(item.title, _not_saved(e))
            self._transient_failure = True
            return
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
            not_read = self.index.pages_not_read_reason(f.local_path, mtime)
            has_copy = path.with_name(path.name + ".md").exists()
            picked = self.index.ocr_picked(f.local_path, mtime)
            # #136: a deck of pictures found unreadable still gets its one OCR read
            to_pick = (getattr(self.ocr, "picks", False) and not picked and not tried
                       and path.suffix.lower() in (".pptx", ".docx"))
            if (not has_copy and not to_pick
                    and (failed := self.index.text_unread_reason(f.local_path, mtime))):
                # NFR-03: read once already and could not be; say so without reading it again
                f.status, f.status_reason = FileStatus.UNREADABLE, failed
                self._finish_file(f, path, False, report)
                self.progress.file_done(f, unchanged=True)
                return
            rebuild = False
            try:
                # An interrupted sync can leave a saved file with no text copy or no index row.
                if path.suffix.lower() in TEXT_SOURCES:
                    md = path.with_name(path.name + ".md")
                    rebuild = self._index_text_copy(f, md, tried) if md.is_file() else not tried
                if rebuild:  # read the saved original again, without downloading it
                    wrote = f.extract_text(path, self._first_pass_ocr(),
                                           on_ocr=lambda: self.progress.ocr_started(f))
                else:
                    wrote = f.check_still_readable(path, self._first_pass_ocr(), tried,
                                                   on_ocr=lambda: self.progress.ocr_started(f),
                                                   pages_not_read=not_read, picked=picked)
            except OcrHandedOff as handed:  # #117: finished in _finish_ocr()
                self._ocr_jobs.append(
                    _OcrJob(f, path, handed.future, not rebuild, tried, not_read))
            except OSError as e:
                self._text_failed(f, e, report)
            else:
                self._finish_file(f, path, wrote, report)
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
                self._transient_failure = True  # S3-14: worth trying again, so not fully stored
            report.record_missed(f.file_name or f.title, f.status_reason)
            self.progress.file_done(f)
            return
        assert data is not None
        md = path.with_name(path.name + ".md")
        try:
            # Canvas's timestamp goes on the file, so is_unchanged() can compare next time. The
            # old text copy goes with the old original: left behind, it would pass for the new one.
            write_atomic(path, data, mtime=f.updated_at.timestamp() if f.updated_at else None,
                         outdated=md if path.suffix.lower() in TEXT_SOURCES else None)
        except OSError as e:
            f.status, f.status_reason = FileStatus.FAILED, _not_saved(e)
            self._transient_failure = True
            report.record_missed(f.file_name or f.title, f.status_reason)
            self.progress.file_done(f)
            return
        f.local_path = path.relative_to(self.archive).as_posix()
        f.status, f.status_reason = FileStatus.SAVED, "downloaded"
        self.index.stamp_first_seen(f)
        report.record_saved(f.local_path)
        self.progress.file_done(f)
        # S2-10: a PDF or Word file gets a .md copy, its text goes on the item, and into the
        # search index. Anything else is left alone (extract_text() returns False and nothing
        # here runs). S2-11: a PDF or Word file whose text could not be read is saved (the
        # original stays) but marked unreadable, with its reason, in the report.
        # S3-12: scanned pages and images are read with OCR, when this computer has it. #117: on
        # the OCR worker, while the sync goes on; _finish_ocr() completes the file.
        try:
            wrote = f.extract_text(path, self._first_pass_ocr(), on_ocr=lambda: self.progress.ocr_started(f))
        except OcrHandedOff as handed:
            self._ocr_jobs.append(_OcrJob(f, path, handed.future, False))
            return
        except OSError as e:
            self._text_failed(f, e, report)
            return
        self._finish_file(f, path, wrote, report)

    def _remember_unread(self, f: CourseFile, path: Path) -> None:
        """S2-10. A file found unreadable is not opened again until it changes (NFR-03)."""
        if (f.status == FileStatus.UNREADABLE and path.suffix.lower() in TEXT_SUFFIXES
                and f.status_reason != NOT_OPENED_REASON):
            self.index.record_text_unread(f.local_path, path.stat().st_mtime, f.status_reason)

    def _read_saved_files(self, report: SyncReport) -> None:
        """S2-10. Give saved files that have no text copy their text, from disk. A past-term
        course that is fully stored is never visited again, so the course loop misses these.
        A file with a text copy, or one already found unreadable, is not opened (NFR-03)."""
        with self.index.batch():
            for path in sorted(self.archive.glob("*/*/*")):
                if (path.parent.name not in ("files", "submissions")
                        or path.suffix.lower() not in TEXT_SUFFIXES):
                    continue
                number = re.search(r"-(\d+)$", path.stem)  # only files the sync named
                if not number or path.with_name(path.name + ".md").exists() or not path.is_file():
                    continue
                local_path = path.relative_to(self.archive).as_posix()
                if self.index.text_unread_reason(local_path, path.stat().st_mtime):
                    continue
                name = path.stem[:number.start()] + path.suffix
                f = CourseFile(item_id=int(number[1]), title=name, file_name=name,
                               course_code=path.parent.parent.name, local_path=local_path,
                               status=FileStatus.SAVED)
                self.index.stamp_first_seen(f)
                try:
                    if f.extract_text(path):
                        f.text_path = f.local_path + ".md"
                        self.index.add_item(f)
                    self._remember_unread(f, path)
                except OSError as e:
                    self._text_failed(f, e, report)

    def _index_text_copy(self, f: CourseFile, md: Path, tried: str) -> bool:
        """Make the index match an unchanged file's text copy. True if the copy cannot be
        trusted and the original must be read again. An OCR copy is indexed as it is."""
        try:
            text = md.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return True
        from_ocr, text = split_ocr_header(text)
        if self._indexed is None:
            self._indexed = self.index.indexed_hashes()
        indexed = self._indexed.get(item_key(f))
        if indexed == hash(text):
            return False
        if indexed is None and not from_ocr and not tried:
            return True
        f.text, f.text_path = text, f.local_path + ".md"
        self.index.add_item(f)
        return False

    def _text_failed(self, f: CourseFile, error: OSError, report: SyncReport) -> None:
        self._transient_failure = True
        self._text_failures.add(f.course_code)
        report.record_missed(f.file_name or f.title,
                             f"its text copy {_not_saved(error)}")

    def _finish_file(self, f: CourseFile, path: Path, wrote: bool, report: SyncReport) -> None:
        """After a file's text was read (or not): index a new .md, report the file if it is
        unreadable or partly read (S3-12: with why), and remember OCR's outcome."""
        if wrote:
            f.text_path = f.local_path + ".md"
            self.index.add_item(f)
        self._remember_ocr_results(f, path)
        if unfinished(path):  # S3-14: visit this course again until every page is read
            self._text_failures.add(f.course_code)
        self._remember_unread(f, path)
        if f.status == FileStatus.UNREADABLE or is_partly_read(f):
            report.record_missed(f.file_name or f.title, f.status_reason)

    def _first_pass_ocr(self) -> Any:
        """The OCR a file's first pass reads with: the hand-off to the worker during sync(), else
        the reader itself (read inline, as before #117)."""
        return self._handoff if self._handoff is not None else self.ocr

    def _finish_ocr(self, report: SyncReport) -> None:
        """#117. Wait for the files handed to the OCR worker, in the order they were handed over,
        and finish each one here, on the sync's own thread: the same extract_text() or
        check_still_readable() pass, now given the worker's result, so CourseFile decides
        exactly as it would have inline."""
        jobs, self._ocr_jobs = self._ocr_jobs, []
        if not jobs:
            return
        waiting = sum(not job.future.done() for job in jobs)
        if waiting:
            self.progress.message(f"Finishing OCR: {waiting} of {len(jobs)} files still being checked for scans...")
        name = getattr(self.ocr, "name", "")
        with self.index.batch():
            for job in jobs:
                try:
                    result = job.future.result()
                except Exception as e:  # the reader turns errors into reasons; this is a fallback
                    result = (None, f"OCR failed ({type(e).__name__})")
                f, reader = job.f, _OcrResult(result, name, getattr(self.ocr, "picks", False))
                try:
                    if job.unchanged:
                        wrote = f.check_still_readable(job.path, reader, job.tried,
                                                       pages_not_read=job.pages_not_read)
                    else:
                        wrote = f.extract_text(job.path, reader)
                except OSError as e:
                    self._text_failed(f, e, report)
                else:
                    self._finish_file(f, job.path, wrote, report)
                if f.status_reason not in ("downloaded", "unchanged since the last sync"):
                    self.progress.ocr_done(f)  # #136: nothing to say when OCR added nothing

    def _can_ocr(self) -> bool:
        return self.ocr is not None and not isinstance(self.ocr, MissingOcr)

    def _remember_ocr_results(self, f: CourseFile, path: Path) -> None:
        """S3-12. If OCR failed on this file, remember it, so the next sync does not try the
        same unchanged file again. If a PDF was saved with pages not read, remember that too,
        so the next sync re-checks this PDF and skips the fully read ones (NFR-03)."""
        mtime = path.stat().st_mtime
        if f.picked:
            self.index.record_ocr_picked(f.local_path, mtime)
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
            self._transient_failure = True  # S3-14: worth trying again, so not fully stored
            return
        if result is None:
            return  # nothing handed in: not an error
        if assignment.submission is None:
            assignment.submission = result
        else:  # keep what the assignment list said (#146, #148); only the files are new
            assignment.submission.attachments = result.attachments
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
