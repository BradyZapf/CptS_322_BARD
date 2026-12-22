"""Read the archive for the web page's views (S3-11). Read-only: nothing here writes.

archive.py stays as it is, because the AI connector and the export read it too. This module adds
what only the page shows: each item's type, due and posted dates, a file's text copy and status,
when a course was last synced, and which items are new.

Everything comes from the archive folder and index.db. The sync does not save a course's name,
the reasons Canvas refused a file, or the coverage report, so the page cannot show them (S3-11
plan.md, "Known limits").
"""

from __future__ import annotations

import html
import multiprocessing
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from canvas_getter.file_text import PICTURES_REASON, TEXT_SUFFIXES
from canvas_getter.models import (
    OCR_NO_TEXT_REASON,
    SCANNED_REASON,
    CourseFile,
    FileStatus,
    _starts_with_ocr_header,
    split_posted_header,
)
from canvas_getter.web.archive import course_folders
from canvas_getter.web.modules import parse_module_md

# (subfolder, the kind the page shows, the class name in index.db's first_seen keys)
KINDS: list[tuple[str, str, str]] = [
    ("assignments", "assignment", "Assignment"),
    ("pages", "page", "Page"),
    ("announcements", "announcement", "Announcement"),
    ("discussions", "discussion", "Discussion"),
    ("files", "file", "CourseFile"),
    ("submissions", "submission", "CourseFile"),
]
KIND_LABELS: dict[str, str] = {
    "assignment": "Assignment",
    "page": "Page",
    "announcement": "Announcement",
    "discussion": "Discussion",
    "file": "File",
    "submission": "Your submission",
    "module": "Module",
    "grades": "Grades",
}
# The folders the sync rewrites on every run, so their newest change is when it last ran.
_REWRITTEN_EVERY_SYNC = ("assignments", "pages", "announcements", "discussions", "modules")
# A Canvas module item's type -> the kind of saved item its id points at.
_MODULE_TYPE_KIND = {"Assignment": "assignment", "Page": "page", "Discussion": "discussion",
                     "File": "file"}
# One course's sync rewrites its text files within this long. Older text files are items
# Canvas no longer lists, so they do not mark when the last sync started.
SYNC_WINDOW = timedelta(hours=6)
_TEXT_COPY_SUFFIXES = (".pdf", ".docx", *TEXT_SUFFIXES)

NOT_IN_ARCHIVE = "not in the archive"
# Saved, openable files that search cannot fully read. Not problems: the page shows them in gray.
SCAN = "scan"  # no page has text
PARTLY_SCANNED = "partly scanned"  # some pages have text, the scanned ones were not read
NOT_IN_ARCHIVE_REASON = ("A module lists it, but it was not downloaded. The report printed after "
                         "the last sync says why.")


@dataclass
class ItemView:
    """One saved item as the page shows it."""

    kind: str  # "assignment", "page", "announcement", "discussion", "file", "submission"
    title: str
    local_path: str  # the original for a file, the .md for everything else
    item_id: int | None
    text_path: str = ""  # a PDF or Word file's .md text copy (S2-10), "" if none
    due_date: datetime | None = None  # assignments: aware UTC, as saved
    posted: str = ""  # discussions and announcements: the "Posted:" date, in local time
    # files: "" when saved and readable, else SCAN, PARTLY_SCANNED, a FileStatus or NOT_IN_ARCHIVE
    status: str = ""
    status_reason: str = ""
    first_seen: datetime | None = None
    is_new: bool = False

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind.title())

    @property
    def is_file(self) -> bool:
        return self.kind in ("file", "submission")

    @property
    def is_scan(self) -> bool:
        return self.status in (SCAN, PARTLY_SCANNED)


@dataclass
class ModuleView:
    title: str
    entries: list[dict] = field(default_factory=list)  # {"title", "indent", "item" | "kind"}


@dataclass
class CourseView:
    code: str
    items: list[ItemView] = field(default_factory=list)
    modules: list[ModuleView] = field(default_factory=list)
    last_synced: datetime | None = None
    missing: list[ItemView] = field(default_factory=list)  # module files not in the archive

    @property
    def new_count(self) -> int:
        return sum(1 for item in self.items if item.is_new)

    def module_of(self, local_path: str) -> str:
        """The title of the first module that lists this item, or ""."""
        for module in self.modules:
            for entry in module.entries:
                item = entry.get("item")
                if item is not None and item.local_path == local_path:
                    return module.title
        return ""


def format_local(when: datetime | None) -> str:
    """FR-05. A date in the timezone of the computer running the page, as `due` does."""
    if when is None:
        return ""
    local = when.astimezone()
    return f"{local:%a %b %d %Y, %H:%M} {local.tzname() or ''}".strip()


def _item_id(stem: str) -> int | None:
    try:
        return int(stem.rsplit("-", 1)[-1])
    except (ValueError, IndexError):
        return None


def _title(path: Path) -> str:
    try:
        first = path.read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError, UnicodeDecodeError):
        return path.stem
    return first.lstrip("#").strip() or path.stem


def _line_value(path: Path, prefix: str) -> str:
    """The rest of the first line that starts with `prefix`, or ""."""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(prefix):
                return line[len(prefix):].strip()
    except (OSError, UnicodeDecodeError):
        pass
    return ""


def _announcement_date(path: Path) -> datetime | None:
    """Only the header under the title counts, never a "Posted:" line inside the message."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    return split_posted_header("\n".join(lines[2:]))[0]


def due_date_of(path: Path) -> datetime | None:
    """The "Due:" line Assignment.to_text() writes, read the same way `due` reads it."""
    value = _line_value(path, "Due: ")
    if not value or value == "no due date":
        return None
    try:
        due = datetime.fromisoformat(value)
    except ValueError:
        return None
    return due if due.tzinfo else due.replace(tzinfo=timezone.utc)


def first_seen_times(storage: Path) -> dict[str, datetime]:
    """S2-01 first-seen times from index.db, opened read-only. {} if there is no index yet."""
    db_path = storage / "index.db"
    if not db_path.is_file():
        return {}
    try:
        db = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = db.execute("select key, seen_at from first_seen").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        db.close()
    times: dict[str, datetime] = {}
    for key, seen_at in rows:
        try:
            times[key] = datetime.fromisoformat(seen_at)
        except ValueError:
            continue
    return times


def _sync_times(course_dir: Path) -> tuple[datetime | None, datetime | None]:
    """(started, finished) of this course's last sync, from the files every sync rewrites.

    finished is the newest of them. started is the oldest of those written within SYNC_WINDOW
    of it; anything older is an item Canvas stopped listing. (None, None) if nothing is saved.
    """
    times = [p.stat().st_mtime for folder in _REWRITTEN_EVERY_SYNC
             for p in (course_dir / folder).glob("*.md")]
    if not times:
        return None, None
    newest = max(times)
    started = min(t for t in times if t >= newest - SYNC_WINDOW.total_seconds())
    as_dt = lambda t: datetime.fromtimestamp(t, tz=timezone.utc)  # noqa: E731
    return as_dt(started), as_dt(newest)


# _file_status results, so a file is read once per page run, not on every page load. Keyed on
# the file's size and modification time, so a re-downloaded file is read again. A text copy
# that appears later is seen before the cache is asked.
_STATUS_CACHE: dict[tuple[str, int, int], tuple[str, str]] = {}
_STATUS_CACHE_LOCK = threading.Lock()
# Files being read right now. The background warm-up and a page visit often reach the same file
# together; the second waits for the first's answer instead of reading the file again.
_STATUS_IN_FLIGHT: dict[tuple[str, int, int], threading.Event] = {}


def _file_status(path: Path, text_path: Path) -> tuple[str, str]:
    """A saved file's status for the page: ("", "") when readable or not a PDF/Word file.

    A PDF or Word original with no text copy is checked again, read-only, so the page gives the
    same reason the sync reported (a scan, a password, a damaged file). That check reads the
    whole file, so its answer is remembered until the file or its text copy changes."""
    if path.suffix.lower() not in _TEXT_COPY_SUFFIXES or text_path.is_file():
        return "", ""
    try:
        info = path.stat()
    except OSError:
        return "", ""
    key = (str(path), info.st_size, info.st_mtime_ns)
    with _STATUS_CACHE_LOCK:
        if key in _STATUS_CACHE:
            return _STATUS_CACHE[key]
    warm_up = _WARM_UP
    if warm_up is not None and warm_up.wait(WARM_UP_PATIENCE):
        # The background check had this file in hand: use its answer, do not read it twice.
        with _STATUS_CACHE_LOCK:
            if key in _STATUS_CACHE:
                return _STATUS_CACHE[key]
    with _STATUS_CACHE_LOCK:
        reading = _STATUS_IN_FLIGHT.get(key)
        if reading is None:
            _STATUS_IN_FLIGHT[key] = threading.Event()
    if reading is not None:
        reading.wait()
        with _STATUS_CACHE_LOCK:
            if key in _STATUS_CACHE:
                return _STATUS_CACHE[key]
        return _file_status(path, text_path)  # the other reader failed: try it here
    try:
        probe = CourseFile(item_id=0, title=path.name, course_code="")
        probe.check_still_readable(path)
        status = ("", "")
        if probe.status == FileStatus.UNREADABLE:
            # with no OCR given, a scan gets exactly SCANNED_REASON; anything else is broken
            scan = probe.status_reason in (SCANNED_REASON, PICTURES_REASON)
            status = (SCAN if scan else str(FileStatus.UNREADABLE), probe.status_reason)
        with _STATUS_CACHE_LOCK:
            _STATUS_CACHE[key] = status
        return status
    finally:
        with _STATUS_CACHE_LOCK:
            _STATUS_IN_FLIGHT.pop(key).set()


def _partly_read(storage: Path) -> dict[str, float]:
    """The PDFs the sync saved with some pages not read: archive path -> file time. Read-only;
    none if there is no index.db yet or it has no such table."""
    index = storage / "index.db"
    if not index.is_file():
        return {}
    try:
        with closing(sqlite3.connect(f"{index.resolve().as_uri()}?mode=ro", uri=True)) as db:
            # not those OCR has since read and found blank: nothing is missing from them
            return dict(db.execute(
                "select path, mtime from pages_not_read p where not exists (select 1 from ocr_tried t "
                "where t.path = p.path and abs(t.mtime - p.mtime) < 2 and t.reason = ?)",
                (OCR_NO_TEXT_REASON,)))
    except sqlite3.Error:
        return {}


def read_course_view(storage: Path, code: str, seen: dict[str, datetime] | None = None,
                     check_files: bool = True) -> CourseView:
    """Everything the course page shows for one course folder.

    check_files=False skips the unreadable-file check (it reads PDFs), for pages that do not
    show a file's status: the course list, Due next, an item's breadcrumb."""
    course_dir = storage / code
    seen = first_seen_times(storage) if seen is None else seen
    started, finished = _sync_times(course_dir)
    # A course with only files rewrites nothing on a later sync: then the newest first-seen time
    # is the best this computer knows.
    newest_seen = max((t for key, t in seen.items() if key.startswith(f"{code}/")), default=None)
    view = CourseView(code=code, last_synced=finished or newest_seen)
    partly = _partly_read(storage) if check_files else {}

    for folder, kind, class_name in KINDS:
        kind_dir = course_dir / folder
        if not kind_dir.is_dir():
            continue
        for path in sorted(kind_dir.iterdir()):
            if not path.is_file():
                continue
            rel = path.relative_to(storage).as_posix()
            is_file = kind in ("file", "submission")
            if is_file and path.name.endswith(".md") and (kind_dir / path.name[:-3]).is_file():
                continue  # a text copy: shown with its original
            item_id = _item_id(path.stem)  # "Welcome-7.md" and "slides-5.pdf" both end in the id
            item = ItemView(kind=kind, title=path.name if is_file else _title(path),
                            local_path=rel, item_id=item_id)
            if is_file:
                text_copy = path.with_name(path.name + ".md")
                if text_copy.is_file():
                    item.text_path = text_copy.relative_to(storage).as_posix()
                if check_files:
                    item.status, item.status_reason = _file_status(path, text_copy)
                    # the note is for this file time, and a later OCR text copy replaces it
                    if (rel in partly and abs(partly[rel] - path.stat().st_mtime) < 2
                            and text_copy.is_file() and not _starts_with_ocr_header(text_copy)):
                        item.status = PARTLY_SCANNED
            elif kind == "assignment":
                item.due_date = due_date_of(path)
            elif kind == "discussion":
                item.posted = format_local(_parse(_line_value(path, "Posted: ")))
            elif kind == "announcement":
                item.posted = format_local(_announcement_date(path))
            item.first_seen = seen.get(f"{code}/{class_name}/{item_id}")
            # New in the last sync: first seen after it started. The sync stamps first_seen
            # right after writing the item, so an item it added is never stamped before `started`.
            item.is_new = bool(started and item.first_seen and item.first_seen >= started)
            view.items.append(item)

    view.modules = _modules(course_dir, view)
    return view


def _parse(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value and value != "no date" else None
    except ValueError:
        return None


def _modules(course_dir: Path, view: CourseView) -> list[ModuleView]:
    """Each module with its entries matched to saved items by kind and id, in Canvas order."""
    modules_dir = course_dir / "modules"
    if not modules_dir.is_dir():
        return []

    def order(p: Path) -> tuple[int, str]:  # Canvas order: module ids grow as modules are made
        return (_item_id(p.stem) or 0, p.stem)

    by_kind_id = {(item.kind, item.item_id): item for item in view.items if item.item_id is not None}
    modules: list[ModuleView] = []
    for path in sorted(modules_dir.glob("*.md"), key=order):
        module = ModuleView(title=_title(path))
        for entry in parse_module_md(path.read_text(encoding="utf-8")):
            kind = _MODULE_TYPE_KIND.get(entry["item_type"])
            item = by_kind_id.get((kind, entry["item_id"])) if kind else None
            row: dict = {"title": entry["title"], "indent": entry["indent"],
                         "item_type": entry["item_type"], "item": item}
            if item is None and kind == "file" and entry["item_id"] is not None:
                missing = ItemView(kind="file", title=entry["title"], local_path="",
                                   item_id=entry["item_id"], status=NOT_IN_ARCHIVE,
                                   status_reason=NOT_IN_ARCHIVE_REASON)
                view.missing.append(missing)
                row["missing"] = missing
            module.entries.append(row)
        modules.append(module)
    return modules


def all_course_views(storage: Path, check_files: bool = False) -> list[CourseView]:
    """Every course. File status only when asked: the course list and Due next do not show it."""
    seen = first_seen_times(storage)
    return [read_course_view(storage, code, seen, check_files) for code in course_folders(storage)
            if not code.startswith(".")]


def warm_file_status(storage: Path) -> None:
    """Check every file once, so the first course view or Coverage visit finds the answers
    already remembered. Never raises: a failed warm-up only means the first visit does the
    reading itself."""
    try:
        all_course_views(storage, check_files=True)
    except Exception:  # noqa: BLE001 - anything at all; the page works without it
        pass


# How long a page waits for the background check before reading a file itself. The check takes
# seconds on a real archive; this only stops a stuck check from holding a page forever.
WARM_UP_PATIENCE = 120.0


def _warm_in_child(storage: str, send: multiprocessing.connection.Connection) -> None:
    """Runs in the warm-up process: check every file, send the answers back."""
    try:
        warm_file_status(Path(storage))
        with _STATUS_CACHE_LOCK:
            send.send(dict(_STATUS_CACHE))
    except Exception:  # noqa: BLE001 - the page works without the answers
        pass
    finally:
        send.close()


class WarmUp:
    """The file check, run in its own process when canvas-getter-web starts.

    Reading PDFs is pure Python, so in a thread it held the interpreter lock and made every
    other page wait (Courses went from 0.02 s to 2 s). A process has its own interpreter: the
    pages stay fast, and the answers join the cache when the check is done."""

    def __init__(self, storage: Path) -> None:
        # "spawn" on every OS: the same behaviour as Windows, and no fork of a threaded server.
        context = multiprocessing.get_context("spawn")
        self._receive, send = context.Pipe(duplex=False)
        self._process = context.Process(target=_warm_in_child, args=(str(storage), send),
                                        name="canvas-getter-web-warm-up", daemon=True)
        self._done = threading.Event()
        self._process.start()
        send.close()  # only the child writes; its exit then ends our receive
        threading.Thread(target=self._collect, name="canvas-getter-web-warm-up-results",
                         daemon=True).start()

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def _collect(self) -> None:
        try:
            answers = self._receive.recv()
            with _STATUS_CACHE_LOCK:
                for key, status in answers.items():
                    _STATUS_CACHE.setdefault(key, status)
        except (EOFError, OSError):  # the check failed or was stopped: pages read for themselves
            pass
        finally:
            self._receive.close()
            self._process.join()
            self._done.set()

    def wait(self, timeout: float | None = None) -> bool:
        """True once the check has finished (or failed) and its answers are in the cache."""
        return self._done.wait(timeout)


_WARM_UP: WarmUp | None = None


def start_warm_up(storage: Path) -> WarmUp:
    """Start the background file check; pages that need a file's status wait for it."""
    global _WARM_UP
    _WARM_UP = WarmUp(storage)
    return _WARM_UP


def upcoming(storage: Path, now: datetime) -> list[tuple[CourseView, ItemView]]:
    """FR-07, the `due` command's list: assignments due after `now`, soonest first."""
    rows = [(course, item) for course in all_course_views(storage) for item in course.items
            if item.kind == "assignment" and item.due_date is not None and item.due_date > now]
    return sorted(rows, key=lambda row: row[1].due_date)  # type: ignore[arg-type, return-value]


def kind_of_path(local_path: str) -> str:
    """The kind of an archive path from its folder: "CODE/pages/x.md" -> "page"."""
    parts = local_path.split("/")
    if len(parts) == 2 and parts[1] in ("grades.md", "grades.json"):  # #148
        return "grades"
    folder = parts[1] if len(parts) >= 3 else ""
    for name, kind, _ in KINDS:
        if folder == name:
            return kind
    return "module" if folder == "modules" else "page"


# Snippets come from the saved copies, and sync saves Canvas bodies as the HTML Canvas sent
# (#101). Only these names count as tags, so coursework like "x<y and y>z" or "List<String>"
# is left alone. Block tags become a space so "<p>a</p><p>b</p>" does not read "ab".
_BLOCK_TAGS = ("address|article|aside|blockquote|br|dd|div|dl|dt|figcaption|figure|footer|"
               "h[1-6]|header|hr|li|main|nav|ol|p|pre|section|table|tbody|td|tfoot|th|thead|"
               "tr|ul")
_INLINE_TAGS = ("a|abbr|b|bdi|bdo|big|caption|cite|code|col|colgroup|del|dfn|em|font|i|iframe|"
                "img|ins|kbd|label|link|mark|meta|picture|q|s|samp|small|source|span|strike|"
                "strong|sub|sup|time|u|var|video|audio|wbr")
_TAG_NAME = rf"(?:{_BLOCK_TAGS}|{_INLINE_TAGS})"
_HIDDEN_BLOCK = re.compile(r"<(script|style)\b[^>]*>.*?(?:</\1\s*>|$)", re.IGNORECASE | re.DOTALL)
_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
_BLOCK_TAG = re.compile(rf"</?(?:{_BLOCK_TAGS})\b(?:\s[^<>]*)?/?>", re.IGNORECASE)
_INLINE_TAG = re.compile(rf"</?{_TAG_NAME}\b(?:\s[^<>]*)?/?>", re.IGNORECASE)
# The index cuts a snippet at words, so a tag can be left half there at either end:
# 'class="intro">This week' at the start, or '<p class="x...' at the end.
_ATTR = r"""[\w-]+=(?:"[^"<>]*"|'[^'<>]*')"""
_CUT_TAG_START = re.compile(
    rf"^(\.\.\.)?(?:/?{_TAG_NAME}/?>|(?:/?{_TAG_NAME})?(?:\s*{_ATTR})+\s*/?>)", re.IGNORECASE)
_CUT_TAG_END = re.compile(rf"</?{_TAG_NAME}\b[^<>]*$", re.IGNORECASE)


def snippet_text(text: str) -> str:
    """A snippet as the words a reader sees: HTML tags, comments, scripts and styles taken
    out, entities turned back into characters, and runs of space made one (#101).

    The result is plain text: the template escapes it, so "&lt;script&gt;" in a Canvas body
    shows as "<script>" and never becomes a tag."""
    text = _HIDDEN_BLOCK.sub(" ", text)
    text = _COMMENT.sub(" ", text)
    text = _CUT_TAG_START.sub(r"\1", text)
    text = _CUT_TAG_END.sub("", text)
    text = _BLOCK_TAG.sub(" ", text)
    text = _INLINE_TAG.sub("", text)
    return " ".join(html.unescape(text).split())


def highlight_parts(text: str, query: str) -> list[tuple[str, bool]]:
    """Split `text` into (piece, matched) pairs, matched where a query word appears as a word.

    The caller escapes every piece and wraps only the matched ones, so highlighting never lets
    HTML through (S2-09): the text is never searched after escaping."""
    words = sorted({w for w in re.findall(r"\w+", query)}, key=len, reverse=True)
    if not words or not text:
        return [(text, False)] if text else []
    pattern = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.IGNORECASE)
    parts: list[tuple[str, bool]] = []
    last = 0
    for match in pattern.finditer(text):
        if match.start() > last:
            parts.append((text[last:match.start()], False))
        parts.append((match.group(0), True))
        last = match.end()
    if last < len(text):
        parts.append((text[last:], False))
    return parts
