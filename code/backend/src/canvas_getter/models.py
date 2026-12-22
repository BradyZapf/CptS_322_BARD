"""The entity classes from the class diagram (docs/design/class.png).

This file is the contract between everyone's code: every module takes and returns these
types. Change it only in a pull request that changes nothing else, and get the whole team
to approve it, because a change here can break every other module.

UML -> Python naming: the diagram's camelCase becomes snake_case here
(dueDate -> due_date, toText() -> to_text()). Class names stay the same.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import docx
from pypdf import PasswordType, PdfReader

from . import file_text, page_picker
from .ocr import (
    MIN_OCR_LETTERS,
    WAITING,
    MissingOcr,
    clear_pages,
    count_letters,
    pages_left,
    unfinished,
)

# pypdf warns about fonts and slightly broken PDFs on almost every file; a sync of a real course
# printed hundreds of lines. Real errors (ERROR and above) still show.
logging.getLogger("pypdf").setLevel(logging.ERROR)

# S2-10: only these two kinds get a .md text copy. Anything else is left alone.
_PDF_SUFFIX = ".pdf"
_WORD_SUFFIX = ".docx"

# S2-11: why a PDF or Word file's text could not be read.
# not canvas_connection.LOCKED_REASON
PASSWORD_LOCKED_REASON = "locked with a password Canvas Getter does not have"
SCANNED_REASON = "no text found, probably a scan"
NO_TEXT_REASON = "no text found"
DAMAGED_FILE_REASON = "damaged file: could not be read"

# S3-12: OCR. Images get a .md copy only when OCR finds real text in them.
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
# The reason where this copy cannot run OCR at all, so there is nothing to turn on.
PLAIN_SCAN_REASON = "This file is a scan. You can open it, but search cannot look inside it."
OCR_REASON = "read from a scan with OCR"
OCR_NO_TEXT_REASON = "no text found, even with OCR"
PAGES_NOT_READ = "pages not read: "  # e.g. "1 of 3 pages not read: OCR failed (ValueError)"
# The first line of every .md made by OCR. It tells the reader the text may have mistakes, and
# tells a later sync that this file was already OCR'd (check_still_readable).
OCR_HEADER = "> Text read from a scan with OCR. It may contain mistakes."
# #136: the header line may go on to say which engine read the file, so a reader can weigh it.
_READ_BY = {"rapidocr": "Light", "xiaomi-ocr": "Accurate"}
_OCR_HEADER_LINE = re.compile(re.escape(OCR_HEADER) + r"( Read by: (Light|Accurate)\.)?")


def ocr_header(engine: str) -> str:
    label = _READ_BY.get(engine)
    return f"{OCR_HEADER} Read by: {label}." if label else OCR_HEADER


def split_ocr_header(text: str) -> tuple[bool, str]:
    """(True, the text under the header) for a .md made by OCR, else (False, `text`)."""
    first, newline, rest = text.partition("\n")
    if newline and _OCR_HEADER_LINE.fullmatch(first):
        return True, rest.removeprefix("\n")
    return False, text


def pages_to_ocr(pages: list[str]) -> list[int]:
    """Which pages of a PDF need OCR, given each page's own text: those with none. The one place
    that decides."""
    return [number for number, text in enumerate(pages) if not text.strip()]


_PICTURE_SUFFIXES = (".docx", ".pptx")  # whose pictures the page picker can have read (#136)
_SLIDE_LINE = re.compile(r"^(?=\[slide \d+\]$)", re.MULTILINE)
_A_WORD = re.compile(r"[^\W\d_]{2,}|\d+")


def new_lines(typed: str, read: str) -> list[str]:
    """#136: the lines OCR read that the typed text does not already say: a line most of whose
    words are typed is the typed text read back."""
    known = set(_A_WORD.findall(typed.lower()))
    return [line for line in read.splitlines()
            if (words := _A_WORD.findall(line.lower()))
            and sum(word in known for word in words) < 0.8 * len(words)]


def add_read_text(typed: str, read: str) -> str:
    """A page's text after OCR: what was read where there was no real text layer (none, or
    garbled), else the typed text with only the new lines under it."""
    if not read.strip():
        return typed
    if not typed.strip() or page_picker.is_garbled(typed):
        return read
    return "\n".join([typed, *new_lines(typed, read)])


def page_marked(pages: list[str]) -> str:
    """#136: the pages of a PDF that had OCR, each under its own `[page N]` line (1-based, the
    PDF's page order), so a search hit says which page to open."""
    return "\n".join(f"[page {number}]\n{text}" for number, text in enumerate(pages, start=1))


@dataclass
class Course:
    """One Canvas course. The folder name on disk is `code`."""

    course_id: int
    course_name: str
    code: str  # e.g. "CPT_S-322-PULLM-1-LEC"
    term: str  # e.g. "2026 Fall"
    syllabus: str = ""
    items: list[CourseItem] = field(default_factory=list)  # composition: Course 1 -- 0..* CourseItem
    # #148: what the course list said about the user's grade ({} when it said nothing), and what
    # get_course_items read to work out grades.json ({} when it read nothing). Private.
    canvas_grade: dict[str, Any] = field(default_factory=dict)
    grade_data: dict[str, Any] = field(default_factory=dict)

    def upcoming_work(self, now: datetime) -> list[Assignment]:
        """FR-07. Assignments in this course due after `now`, soonest first."""
        return sorted(
            (item for item in self.items
             if isinstance(item, Assignment) and item.due_date is not None and item.due_date > now),
            key=lambda a: a.due_date,  # type: ignore[return-value]
        )


@dataclass
class CourseEstimate:
    """A setup-time storage and rough-duration estimate. Every field has a safe default.
    rate_measured is True when the duration used a rate measured from one real download
    (the consented setup probe), False when it used the conservative fallback rate."""

    course: Course | None = None
    file_count: int = 0
    total_bytes: int = 0
    estimated_seconds: float | None = None
    rate_measured: bool = False
    reason: str = ""
    # S3-14 (#114): True when the numbers come from the local archive (a past-term course that is
    # already fully stored), not a Canvas scan; such a course has nothing left to download.
    stored: bool = False


@dataclass
class StorageTotal:
    """The combined download size and time for a set of selected courses (S3-14). Additive;
    every field has a safe default. `complete` is False when any included course's estimate is
    unknown, so a caller can show the total as a lower bound."""

    course_count: int = 0
    file_count: int = 0
    total_bytes: int = 0
    estimated_seconds: float | None = None
    complete: bool = True
    # files of these courses the coursework folder already holds; not in file_count or total_bytes
    saved_files: int = 0
    saved_bytes: int = 0


class FileStatus(StrEnum):
    """What happened to one file (S2-01). Prints and compares as its plain text, e.g. "saved". Blocked and locked are the instructor's choice, so the
    report counts them as normal. Failed and unreadable are problems and are listed with a reason."""

    SAVED = "saved"  # downloaded and in the archive
    BLOCKED = "blocked"  # Canvas refused (403) or could not find it (404)
    LOCKED = "locked"  # Canvas describes the file but gives no download link
    FAILED = "failed"  # tried and kept failing: Canvas unreachable, or a server error
    UNREADABLE = "unreadable"  # saved, but its text could not be read (set by the file work, S2-11)


@dataclass
class CourseItem(ABC):
    """Anything inside a course.
    Search (FR-06) and export (FR-08) only ever call to_text(), so they work on every kind."""

    item_id: int
    title: str
    course_code: str
    local_path: str = ""  # where the .md copy lives, relative to the archive folder
    # When Canvas Getter first saw this item, timezone-aware UTC. Not a Canvas date: an instructor can
    # create a whole term on setup day. Set by the sync and kept between runs; None until saved.
    first_seen: datetime | None = None

    @abstractmethod
    def to_text(self) -> str:
        """The readable text of this item, as saved in its .md file."""


# #148/#149: everything under this heading in an assignment's .md is private (comments and rubric
# scores). So are the Score and Group lines above the description.
PRIVATE_HEADING = "## Grade and feedback (private)"
_HEADER_LINES = ("# ", "Due: ", "Points: ", "Score: ", "Group: ")
# Canvas's submission types for work that is not handed in through Canvas.
_ELSEWHERE = {"none", "on_paper", "external_tool", "not_graded"}


def without_private(text: str) -> str:
    """An assignment's text with the score, group, comments and rubric taken out, for anything
    that leaves this computer. It cuts at the first private heading, so a doubt removes more."""
    lines = text.split(f"\n{PRIVATE_HEADING}\n", 1)[0].split("\n")
    start = 0
    while start < len(lines) and (not lines[start].strip() or lines[start].startswith(_HEADER_LINES)):
        start += 1
    header = [x for x in lines[:start] if not x.startswith(("Score: ", "Group: "))]
    return "\n".join(header + lines[start:])


def split_saved_description(text: str) -> str:
    """The description inside an assignment's saved .md: after the header, before the private
    section."""
    lines = text.split(f"\n{PRIVATE_HEADING}\n", 1)[0].split("\n")
    start = 0
    while start < len(lines) and (not lines[start].strip() or lines[start].startswith(_HEADER_LINES)):
        start += 1
    return "\n".join(lines[start:]).strip("\n")


def _same_number(grade: str, score: float) -> bool:
    """True if Canvas's grade text only repeats the score ("17.5" for 17.5)."""
    try:
        return abs(float(grade) - score) < 0.01
    except ValueError:
        return False


@dataclass
class Submission:
    """The user's own submission to an assignment (an assignment has at most one)."""

    submission_id: int
    submitted_at: datetime | None
    grade: str | None = None
    score: float | None = None
    # The files the user handed in. Filled by the submission download (S2-12); empty until then.
    attachments: list[CourseFile] = field(default_factory=list)
    # #146: what Canvas says about it, so the saved text can tell "not graded yet" from zero.
    workflow_state: str = ""  # Canvas's own word: "unsubmitted", "submitted", "graded", ...
    excused: bool = False
    missing: bool = False
    late: bool = False
    graded_at: datetime | None = None  # #148

    def status(self, elsewhere: bool = False) -> str:
        """#148. One of "excused", "graded", "hidden", "missing", "not graded". Work collected
        outside Canvas (`elsewhere`) is never "missing": Canvas cannot know."""
        if self.excused:
            return "excused"
        if self.score is not None or self.grade:
            return "graded"
        if self.workflow_state == "graded":
            return "hidden"
        return "missing" if self.missing and not elsewhere else "not graded"

    def score_text(self, elsewhere: bool = False) -> str:
        """#146. The result in words: "17.5", "5.0 (complete)", "excused", "not graded yet".
        Never 0 unless the score really is 0 (mission rule 8)."""
        if self.excused:
            return "excused"
        if self.score is not None:
            result = str(round(self.score, 4))  # Canvas can send 2.3000000000000003
            if self.grade and not _same_number(self.grade, self.score):
                result += f" ({self.grade})"
        elif self.grade:
            result = self.grade
        elif self.workflow_state == "graded":
            result = "graded, but Canvas does not show the score yet"
        else:
            result = "not graded yet"
        missing = self.missing and not elsewhere
        flags = [name for name, on in (("late", self.late), ("missing", missing)) if on]
        return ", ".join([result, *flags])

    def is_late(self, due_date: datetime | None) -> bool:
        return bool(due_date and self.submitted_at and self.submitted_at > due_date)


@dataclass
class Assignment(CourseItem):
    """An assignment. due_date is always timezone-aware UTC, the way Canvas sends it."""

    due_date: datetime | None = None
    points_possible: float | None = None
    # How it is handed in. "none" / "external_tool" / "on_paper" mean Canvas is NOT where the
    # work goes, so "no submission" does not mean missing.
    submission_types: list[str] = field(default_factory=list)
    description: str = ""
    submission: Submission | None = None
    group_id: int | None = None  # #148: its assignment group
    omit_from_final_grade: bool = False  # #148
    rubric: list[dict[str, Any]] = field(default_factory=list)  # #149: Canvas's criteria
    shared_feedback: bool = False  # #149: group or peer-review work, where classmates can comment
    group_text: str = ""  # #148: "Homework (30% of the course grade)"
    feedback: str = ""  # #149: private comments and rubric scores, written under the description

    @property
    def collected_elsewhere(self) -> bool:
        """True when Canvas is not where this work is handed in."""
        return bool(self.submission_types) and set(self.submission_types) <= _ELSEWHERE

    def is_graded(self) -> bool:
        return bool(self.submission and self.submission.score is not None)

    def due_local(self) -> datetime | None:
        """FR-05. The due date in the timezone of the user's computer."""
        return self.due_date.astimezone() if self.due_date else None

    def to_text(self) -> str:
        due = self.due_date.isoformat() if self.due_date else "no due date"
        # #146: no Score line when Canvas said nothing about a submission (unknown is not zero)
        score = (f"Score: {self.submission.score_text(self.collected_elsewhere)}\n"
                 if self.submission else "")
        group = f"Group: {self.group_text}\n" if self.group_text else ""
        private = f"\n{PRIVATE_HEADING}\n\n{self.feedback}\n" if self.feedback else ""
        return (f"# {self.title}\n\nDue: {due}\nPoints: {self.points_possible}\n{score}{group}"
                f"\n{self.description}\n{private}")


# The header line Announcement.to_text() writes under the title. Strict, so that a message which
# itself begins with "Posted:" (in a copy saved before the line existed) is left alone.
_POSTED_HEADER = re.compile(
    r"Posted: (no date|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?[+-]\d\d:\d\d)")


def split_posted_header(body: str) -> tuple[datetime | None, str]:
    """An announcement's saved text after the title, as (posted date, message). A copy saved
    before the date was written has no header: (None, body)."""
    first, _, rest = body.partition("\n")
    found = _POSTED_HEADER.fullmatch(first)
    second, _, message = rest.partition("\n")
    if not found or second:
        return None, body
    date = found.group(1)
    return (None if date == "no date" else datetime.fromisoformat(date)), message


@dataclass
class Announcement(CourseItem):
    posted_at: datetime | None = None
    body: str = ""

    def to_text(self) -> str:
        posted = self.posted_at.isoformat() if self.posted_at else "no date"
        return f"# {self.title}\n\nPosted: {posted}\n\n{self.body}\n"


@dataclass
class Page(CourseItem):
    updated_at: datetime | None = None
    body: str = ""

    def to_text(self) -> str:
        return f"# {self.title}\n\n{self.body}\n"


@dataclass
class DiscussionReply:
    """One reply in a discussion thread (#73). A classmate's HTML, stored as sent. Its own
    `replies` are the replies to it, so a thread keeps its shape."""

    author: str  # the display name Canvas sends, or "" when it hid it (an anonymous discussion)
    posted_at: datetime | None
    body: str  # the message HTML, kept as Canvas sent it, same as a page or announcement body
    replies: list[DiscussionReply] = field(default_factory=list)


@dataclass
class Discussion(CourseItem):
    """A discussion topic and its replies (#73). GET only, like every other item. A course or a
    group topic: `group_name` says which group when it came from one, "" for a course topic.

    A topic that hides replies until the student posts, or whose Discussions tab is switched off,
    is `blocked` with a reason; its own message is still kept, and the rest of the course syncs.
    Classmates' replies are stored as sent (their HTML) so search can find them; leaving them out
    of an export is #74's job, not this one."""

    posted_at: datetime | None = None
    body: str = ""  # the topic's own opening message HTML
    group_name: str = ""  # "" for a course topic; the group's name for a group discussion
    replies: list[DiscussionReply] = field(default_factory=list)
    blocked: bool = False  # replies could not be read (hidden until you post, or tab switched off)
    blocked_reason: str = ""

    def to_text(self) -> str:
        where = f" (group: {self.group_name})" if self.group_name else ""
        posted = self.posted_at.isoformat() if self.posted_at else "no date"
        lines = [f"# {self.title}{where}", "", f"Posted: {posted}", "", self.body]
        if self.blocked:
            lines += ["", f"Replies not available: {self.blocked_reason}"]
        else:
            lines.append("")
            lines += _reply_lines(self.replies, depth=0)
        return "\n".join(lines) + "\n"


def _reply_lines(replies: list[DiscussionReply], depth: int) -> list[str]:
    """One discussion thread as indented markdown, deepest replies nested under their parent."""
    out: list[str] = []
    indent = "  " * depth
    for reply in replies:
        posted = reply.posted_at.isoformat() if reply.posted_at else "no date"
        author = reply.author or "unknown"
        out.append(f"{indent}- **{author}** ({posted}): {reply.body}")
        out += _reply_lines(reply.replies, depth + 1)
    return out


@dataclass
class ModuleItem:
    """One entry in a module: a file, page, assignment, link or heading. Not a CourseItem; it is
    saved inside its Module."""

    title: str
    item_type: str  # Canvas's own word: "File", "Page", "Assignment", "ExternalUrl", "SubHeader", ...
    indent: int = 0  # how far Canvas indents it under a heading
    # The id of the item it points at, the same item_id Canvas Getter saves that item under, so a module
    # can be matched to its pages, files and assignments by id, not by title. None for headings
    # and links.
    item_id: int | None = None
    page_url: str = ""  # a Page item's url name; Canvas sends this instead of the page's id


@dataclass
class Module(CourseItem):
    """A module (S2-02). `items` stay in the order Canvas gives them."""

    items: list[ModuleItem] = field(default_factory=list)

    def to_text(self) -> str:
        lines = [f"{'  ' * i.indent}- {i.title} ({i.item_type}"
                 + (f" {i.item_id})" if i.item_id is not None else ")") for i in self.items]
        return f"# {self.title}\n\n" + "\n".join(lines) + "\n"


@dataclass
class CourseFile(CourseItem):
    """A file (PDF, slides, ...). The original is kept; its text goes in text_path beside it."""

    file_name: str = ""
    linked_from: str = ""  # where the link was found: "files", "modules", "assignment 123", ...
    text_path: str = ""
    status: FileStatus | None = None  # None until the sync has tried this file
    status_reason: str = ""  # plain words, e.g. "forbidden by the instructor (403)"
    size: int = 0
    updated_at: datetime | None = None
    text: str = ""
    # S3-12: why OCR could not read this file on this sync; "" if OCR was not tried or worked.
    # The sync remembers it in index.db, so an unchanged file is not OCR'd again every sync.
    ocr_tried: str = ""
    picked: bool = False  # #136: its pages or pictures were picked over for OCR, all of them

    def to_text(self) -> str:
        return self.text

    def is_unchanged(self, path: Path) -> bool:
        """NFR-03. True if the copy at `path` matches this file's size and Canvas timestamp."""
        if not path.exists() or path.stat().st_size != self.size:
            return False
        return self.updated_at is None or abs(path.stat().st_mtime - self.updated_at.timestamp()) < 2

    def extract_text(self, path: Path, ocr: Any = None,
                     on_ocr: Callable[[], None] | None = None) -> bool:
        """Write the readable text to a .md beside the original (pypdf, python-docx).

        The .md is named after the whole original name (e.g. "report.pdf.md"), so a PDF and a
        Word file that share a stem never collide (S2-10). Only PDF and Word files are handled
        (and images, with OCR); anything else is left alone and this returns False, with
        status untouched.

        A PDF or Word file whose text cannot be read (a scan, a locked PDF, a damaged file:
        S2-11) also returns False, but sets status to UNREADABLE with a plain-words reason, and
        writes no .md.

        S3-12: `ocr` is what canvas_getter.ocr.find_engine() returned (None in older callers: no OCR).
        PDF pages with no text are read with it, and so are PNG/JPG images. A .md made with OCR
        starts with OCR_HEADER. `on_ocr` is called just before OCR starts (a progress line).
        If OCR fails, `ocr_tried` says why.
        """
        suffix = path.suffix.lower()
        if suffix == _PDF_SUFFIX:
            return self._save_pdf_text(path, ocr, on_ocr)
        if suffix in _IMAGE_SUFFIXES:
            return self._ocr_image(path, ocr, on_ocr)
        if suffix in _PICTURE_SUFFIXES and getattr(ocr, "picks", False):
            return self._save_with_pictures(path, ocr, on_ocr)
        text, reason = self._read_text(path)
        if text is None:
            if reason:  # a Word file that could not be read, not just "not applicable"
                self.status, self.status_reason = FileStatus.UNREADABLE, reason
            return False
        self._write_md(path, text)
        return True

    def check_still_readable(self, path: Path, ocr: Any = None, tried: str = "",
                             on_ocr: Callable[[], None] | None = None,
                             pages_not_read: str = "", picked: bool = False) -> bool:
        """S2-11. On a sync where `path` is unchanged (so it is not re-downloaded and its .md,
        if any, is not rewritten), re-check the saved original so a file that was unreadable is
        still reported as unreadable, with its reason, instead of silently going quiet. Only
        PDF and Word files are checked; anything else (an image, ...) is left exactly as the
        caller already set it.

        S3-12: a file whose .md was made with OCR is not read again. A scan or image that OCR
        has not tried yet (OCR was installed after the last sync) is read with OCR now, and
        this returns True: it wrote a new .md, so the caller should index it. `tried` is why
        OCR failed on this same file before (remembered by the sync); it is not tried again.

        NFR-03 (#110): a PDF or Word file whose text was already saved is not read again, so an
        unchanged sync does not re-extract every PDF. The one exception is a PDF the sync
        remembered as saved with pages not read (`pages_not_read` is that reason, or ""), or one
        where OCR failed: it is re-checked, to report the missing pages again, or to OCR them
        now that OCR is installed.

        #136: with a reader that picks pages, a PDF, slide deck or Word file saved without OCR
        is picked over once; `picked` says the sync remembers that it was.
        """
        md = path.with_name(path.name + ".md")
        if left := unfinished(path):  # the time limit stopped a sync partway through this file
            if _can_ocr(ocr) and not tried:
                return self.extract_text(path, ocr, on_ocr)
            self.status_reason = _pages_waiting(left)
            return False
        if _starts_with_ocr_header(md):
            # pages OCR failed on are still missing: keep saying so
            self.status, self.status_reason = FileStatus.SAVED, pages_not_read or OCR_REASON
            return False
        suffix = path.suffix.lower()
        if suffix in _IMAGE_SUFFIXES:
            if _can_ocr(ocr) and not tried and not md.exists():
                return self.extract_text(path, ocr, on_ocr)
            return False
        has_text = md.is_file() and md.stat().st_size > 0
        if (getattr(ocr, "picks", False) and not picked and not tried
                and (suffix in _PICTURE_SUFFIXES or (suffix == _PDF_SUFFIX and has_text))):
            return self.extract_text(path, ocr, on_ocr)
        if suffix != _PDF_SUFFIX:
            if has_text:
                return False
            _, reason = self._read_text(path)
            if reason:
                self.status, self.status_reason = FileStatus.UNREADABLE, reason
            return False
        if picked and pages_not_read:  # #136: pictures of typed pages OCR failed on
            self.status_reason = pages_not_read
            return False
        if has_text and not pages_not_read and tried in ("", OCR_NO_TEXT_REASON):
            return False  # every page was read, or its blank pages were OCR'd and are empty
        pages, reason = _pdf_pages(path)
        pages = pages or []
        blank = len(pages_to_ocr(pages))
        if not reason and blank == len(pages):  # no text on any page (or no pages at all)
            reason = SCANNED_REASON
        if blank and not tried and (_can_ocr(ocr) or (reason and isinstance(ocr, MissingOcr))):
            return self.extract_text(path, ocr, on_ocr)
        if blank and not reason and tried == OCR_NO_TEXT_REASON:
            return False  # its scanned pages were read and are blank (or a figure): nothing missing
        if blank and not reason and ocr is not None:  # some pages read, some not: say so again
            self.status_reason = _pages_not_read(blank, len(pages), tried or _no_ocr_reason(ocr))
            return False
        if reason == SCANNED_REASON and tried:
            reason = tried
        if reason:
            self.status, self.status_reason = FileStatus.UNREADABLE, reason
        return False

    def _write_md(self, path: Path, text: str, read_by: str | None = None) -> None:
        """Save the text copy. `read_by` is the OCR engine's name when OCR made any of it."""
        self.text = text
        body = text if read_by is None else f"{ocr_header(read_by)}\n\n{text}"
        write_atomic(path.with_name(path.name + ".md"), body)

    def _save_pdf_text(self, path: Path, ocr: Any, on_ocr: Callable[[], None] | None) -> bool:
        """A PDF: pages with text are read with pypdf; pages without are read with OCR."""
        pages, reason = _pdf_pages(path)
        if pages is None:
            self.status, self.status_reason = FileStatus.UNREADABLE, reason
            return False
        if pages and getattr(ocr, "picks", False):
            return self._save_picked_pdf(path, pages, ocr, on_ocr)
        blank = pages_to_ocr(pages)
        if not blank:
            if not pages:  # a PDF with no pages at all
                self.status, self.status_reason = FileStatus.UNREADABLE, SCANNED_REASON
                return False
            self._write_md(path, "\n".join(pages))
            return True
        if _can_ocr(ocr):
            if on_ocr:
                on_ocr()
            texts, why = ocr.read_pdf(path, blank)
            left = sum(text is None for text in texts or [])
            if texts is not None and not left and count_letters("".join(texts)) < MIN_OCR_LETTERS:
                texts, why = None, OCR_NO_TEXT_REASON
            if texts is not None and left < len(blank):
                for number, text in zip(blank, texts, strict=True):
                    pages[number] = text if text is not None else (
                        "(not read yet)" if pages_left(path) else "(not read)")
                self._write_md(path, page_marked(pages), read_by=getattr(ocr, "name", ""))
                self.status, self.status_reason = FileStatus.SAVED, OCR_REASON
                if waiting := pages_left(path):
                    self.status_reason = _pages_waiting(waiting)
                    return True
                clear_pages(path)
                if left:  # OCR failed on these
                    self.ocr_tried = why
                    self.status_reason = _pages_not_read(left, len(pages), why)
                return True
            if texts is not None:  # the time was up before a page was read: waiting, not an error
                self.status = FileStatus.SAVED
                self.status_reason = _pages_waiting(pages_left(path) or left)
                if len(blank) == len(pages):
                    return False
                self._write_md(path, "\n".join(pages))
                return True
            clear_pages(path)
            self.ocr_tried = why
        else:
            why = _no_ocr_reason(ocr)
        if len(blank) == len(pages):  # nothing at all to save
            self.status, self.status_reason = FileStatus.UNREADABLE, why
            return False
        self._write_md(path, "\n".join(pages))  # the pages that do have text
        if why == OCR_NO_TEXT_REASON:
            # OCR read the pages with no text layer and found nothing on them: a blank page or a
            # figure in a typed PDF. Nothing is missing, so no "pages not read" note.
            return True
        if ocr is not None:  # with no OCR given at all, exactly as S2-11: no note
            self.status_reason = _pages_not_read(len(blank), len(pages), why)
        return True

    def _save_picked_pdf(self, path: Path, pages: list[str], ocr: Any,
                         on_ocr: Callable[[], None] | None) -> bool:
        """#136: the reader picks which pages to read. Typed text is saved first and never
        lost: what OCR reads is added to it."""
        typed = "\n".join(pages)
        untyped = pages_to_ocr(pages)
        if len(untyped) < len(pages):
            self._write_md(path, typed)  # there to search while OCR works, or if it is stopped
        if untyped and on_ocr:
            on_ocr()
        texts, why = ocr.read_pdf(path, list(range(len(pages))))
        merged = pages if texts is None else [add_read_text(p, t or "")
                                              for p, t in zip(pages, texts, strict=True)]
        added = merged != pages
        if added and len(untyped) == len(pages) and count_letters("".join(merged)) < MIN_OCR_LETTERS:
            merged, added = pages, False
        waiting = 0 if texts is None else pages_left(path)
        missed = [i for i in range(len(pages)) if texts is None or texts[i] is None]
        if added:
            for i in missed:
                if i in untyped:
                    merged[i] = "(not read yet)" if waiting else "(not read)"
            self._write_md(path, page_marked(merged), read_by=getattr(ocr, "name", ""))
        if not waiting:
            clear_pages(path)
            self.picked = True
            self.ocr_tried = why if missed else ""
        if not added and len(untyped) == len(pages):  # nothing to save
            if waiting:
                self.status, self.status_reason = FileStatus.SAVED, _pages_waiting(waiting)
            else:
                self.ocr_tried = why or OCR_NO_TEXT_REASON
                self.status, self.status_reason = FileStatus.UNREADABLE, self.ocr_tried
            return False
        if added:
            self.status, self.status_reason = FileStatus.SAVED, OCR_REASON
        else:
            self.text = typed
        if waiting:
            self.status, self.status_reason = FileStatus.SAVED, _pages_waiting(waiting)
        elif missed and why:
            self.status_reason = _pages_not_read(len(missed), len(pages), why)
        return len(untyped) < len(pages) or added

    def _save_with_pictures(self, path: Path, ocr: Any, on_ocr: Callable[[], None] | None) -> bool:
        """#136: a slide deck or Word file, and the writing in its pictures: a slide's under its
        `[slide N]` line, a Word file's at the end."""
        typed, reason = self._read_text(path)
        deck = path.suffix.lower() != _WORD_SUFFIX
        pictures = (file_text.pptx_pictures if deck else file_text.docx_pictures)(path)
        if not pictures:
            self.picked = True
            if typed is None:
                self.status, self.status_reason = FileStatus.UNREADABLE, reason
                return False
            self._write_md(path, typed)
            return True
        if typed is not None:
            self._write_md(path, typed)
        elif on_ocr:
            on_ocr()
        texts, why = ocr.read_pictures(path, pictures)
        parts = _SLIDE_LINE.split(typed or "") if deck else [typed or ""]
        parts = [part.rstrip("\n") for part in parts if part.strip()]
        added = False
        for picture, read in zip(pictures, texts or [], strict=False):
            if not read:
                continue
            heading = f"[slide {picture.slide}]"
            at = next((i for i, part in enumerate(parts)
                       if not deck or part.split("\n")[0] == heading), None)
            if at is None:
                parts.append(heading if deck else "")
                at = len(parts) - 1
            if lines := new_lines(parts[at], read):
                parts[at] = "\n".join([*([parts[at]] if parts[at] else []), *lines])
                added = True
        if deck:
            parts.sort(key=lambda part: int(found[1]) if (found := re.match(r"\[slide (\d+)", part)) else 0)
        waiting = 0 if texts is None else pages_left(path)
        if added:
            self._write_md(path, "\n\n".join(parts), read_by=getattr(ocr, "name", ""))
            self.status, self.status_reason = FileStatus.SAVED, OCR_REASON
        if waiting:
            self.status, self.status_reason = FileStatus.SAVED, _pages_waiting(waiting)
        else:
            clear_pages(path)
            self.picked = True
            self.ocr_tried = why
            if not added and typed is None:
                self.status, self.status_reason = FileStatus.UNREADABLE, why or reason
        return added or typed is not None

    def _ocr_image(self, path: Path, ocr: Any, on_ocr: Callable[[], None] | None) -> bool:
        """A PNG/JPG: read with OCR when OCR is installed. An image with no real text in it
        (a photo, a diagram) is normal, so its status is left alone either way."""
        if not _can_ocr(ocr):
            return False
        if on_ocr:
            on_ocr()
        text, why = ocr.read_image_file(path)
        if why == WAITING:
            self.status_reason = _pages_waiting(1)
            return False
        if text is not None and count_letters(text) < MIN_OCR_LETTERS:
            text, why = None, OCR_NO_TEXT_REASON
        if text is None:
            self.ocr_tried = why
            return False
        self._write_md(path, text, read_by=getattr(ocr, "name", ""))
        self.status, self.status_reason = FileStatus.SAVED, OCR_REASON
        return True

    def _read_text(self, path: Path) -> tuple[str | None, str]:
        """The text at `path`, read but not written. (None, "") if this type is not read.
        (None, reason) if it should be readable but is not. (text, "") on success.
        """
        suffix = path.suffix.lower()
        if suffix == _PDF_SUFFIX:
            return _pdf_text(path)
        if suffix == _WORD_SUFFIX:
            return _word_text(path)
        if suffix in file_text.TEXT_SUFFIXES:  # slides, sheets, HTML, notebooks, text and code
            return file_text.read_text(path)
        return None, ""


SAVING_PREFIX = ".saving-"


def write_atomic(path: Path, data: bytes | str, mtime: float | None = None,
                 outdated: Path | None = None) -> None:
    """Write `path` whole or not at all, so a full disk or a kill never damages the old copy.

    The temporary copy sits in a hidden folder beside `path`: everything that lists coursework
    skips folders there. `outdated` (the old text copy) is removed just before the swap."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=SAVING_PREFIX,
                                     ignore_cleanup_errors=True) as folder:
        part = Path(folder) / path.name
        if isinstance(data, str):
            part.write_text(data, encoding="utf-8")
        else:
            part.write_bytes(data)
        if mtime is not None:
            os.utime(part, (mtime, mtime))
        if outdated is not None:
            outdated.unlink(missing_ok=True)
        os.replace(part, path)


def _pages_not_read(blank: int, total: int, why: str) -> str:
    """The reason on a PDF saved with only some of its pages: the scanned ones were not read."""
    if why == PLAIN_SCAN_REASON:
        why = "those pages are scans. You can open the file, but search cannot look inside them."
    return f"{blank} of {total} {PAGES_NOT_READ}{why}"


def _pages_waiting(left: int) -> str:
    return f"{left} page{'' if left == 1 else 's'} {WAITING}"


def is_partly_read(f: CourseFile) -> bool:
    """S3-12. True if `f` was saved, but some of its pages (scans) could not be read. The sync
    lists it in the report, like an unreadable file, so the missing pages are not hidden."""
    return f.status != FileStatus.UNREADABLE and PAGES_NOT_READ in f.status_reason


def _no_ocr_reason(ocr: Any) -> str:
    """Why scanned pages were not read when there is no OCR: the S2-11 reason, plus how to turn
    OCR on when `canvas-getter sync` looked and found none. An empty hint means OCR cannot run
    in this copy, so nothing is suggested."""
    if isinstance(ocr, MissingOcr) and not ocr.hint:
        return PLAIN_SCAN_REASON
    return SCANNED_REASON + (f"; {ocr.hint}" if isinstance(ocr, MissingOcr) else "")


def _can_ocr(ocr: Any) -> bool:
    """True if `ocr` can really read (an OcrReader or a test fake), not None or MissingOcr."""
    return ocr is not None and not isinstance(ocr, MissingOcr)


def _starts_with_ocr_header(md: Path) -> bool:
    try:
        with md.open(encoding="utf-8") as f:
            return _OCR_HEADER_LINE.fullmatch(f.readline().rstrip("\n")) is not None
    except (OSError, UnicodeDecodeError):
        return False


def _pdf_pages(path: Path) -> tuple[list[str] | None, str]:
    """The text of each page ("" for a page with none), or (None, reason) if the PDF is
    locked or damaged."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and reader.decrypt("") == PasswordType.NOT_DECRYPTED:
            return None, PASSWORD_LOCKED_REASON  # a real password Canvas Getter was not given
        return [page.extract_text() or "" for page in reader.pages], ""
    except Exception:
        return None, DAMAGED_FILE_REASON


def _pdf_text(path: Path) -> tuple[str | None, str]:
    pages, reason = _pdf_pages(path)
    if pages is None:
        return None, reason
    text = "\n".join(pages)
    return (text, "") if text.strip() else (None, SCANNED_REASON)


def _word_text(path: Path) -> tuple[str | None, str]:
    try:
        document = docx.Document(path)
        text = "\n".join(p.text for p in document.paragraphs)
    except Exception:
        return None, DAMAGED_FILE_REASON
    return (text, "") if text.strip() else (None, NO_TEXT_REASON)


@dataclass
class Passage:
    """One search result (FR-06). It quotes exactly one CourseItem."""

    item: CourseItem
    snippet: str
    score: float
    # S3-13: how it matched: "exact words", "similar meaning" or "exact words + meaning".
    match: str = ""
    key: str = ""  # the item's search_index.item_key(), so results from two rankings can be merged

    def source(self) -> str:
        """'<course> / <title>', so every result names where it came from (FR-06 scenario 1)."""
        return f"{self.item.course_code} / {self.item.title}"
