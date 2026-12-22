"""Hand-written fake Canvas data. NEVER paste a real Canvas response in here: it would contain
real students' names, grades and work.

Three kinds of fake:
- FakeConnection stands in for CanvasConnection, for testing the classes ABOVE it (sync).
- canvas_json_*() build the JSON Canvas itself sends, for testing CanvasConnection with the
  `responses` library (stories S1-01, S1-02a and S1-02b).
- FakeCanvas (S2-16) is a whole fake Canvas: a test describes courses in code and Canvas Getter talks to
  it through the real CanvasConnection. New tests should use this one.
"""

from __future__ import annotations

import io
import json
import re
import threading
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import docx
import requests
import responses
from pypdf import PdfReader, PdfWriter

from canvas_getter import canvas_connection
from canvas_getter.canvas_connection import (
    LOCKED_REASON,
    QUOTA_HEADER,
    CanvasConnection,
    CanvasUnreachable,
    NotAvailable,
    TokenRejected,
)
from canvas_getter.models import Assignment, Course, CourseFile, CourseItem, FileStatus
from canvas_getter.sync import SyncCoursework
from canvas_getter.sync_report import SyncReport

URL = "https://canvas.example.edu"
TOKEN = "fake-token-1234"


def course(n: int = 1, term: str = "2026 Fall") -> Course:
    return Course(course_id=1000 + n, course_name=f"Fake Course {n}", code=f"FAKE-{n}0{n}", term=term)


def assignment(i: int, course_code: str = "FAKE-101", due: datetime | None = None,
               types: list[str] | None = None) -> Assignment:
    return Assignment(item_id=i, title=f"Homework {i}", course_code=course_code, due_date=due,
                      points_possible=10, submission_types=types or ["online_upload"])


class FakeConnection:
    """Same methods as CanvasConnection, answers from memory.

    S2-01 "FakeConnection fills both": first-seen time and file status are Canvas Getter's own, set by the
    sync and the index, never sent by Canvas, so this fake does not invent them. It fills the
    format by making every status reachable through a real sync: forbidden_files (blocked, 403),
    missing_files (blocked, 404), locked_files, failing_files (failed). pdf(status=...) and
    seen() build items already in the finished state."""

    def __init__(self, courses: dict[str, list[CourseItem]] | None = None,
                 reject_token: bool = False, forbidden_files: set[int] | None = None,
                 locked_files: set[int] | None = None, missing_files: set[int] | None = None,
                 failing_files: set[int] | None = None,
                 file_bytes: bytes | None = None):
        self.courses = courses or {}
        self.reject_token = reject_token
        self.forbidden = forbidden_files or set()
        self.locked = locked_files or set()  # Canvas describes them but gives no download link
        self.missing = missing_files or set()  # Canvas answers 404
        self.failing = failing_files or set()  # Canvas keeps failing after every retry
        self.file_bytes = file_bytes if file_bytes is not None else text_pdf("fake file")
        self.fetched: list[int] = []

    def verify_token(self) -> bool:
        if self.reject_token:
            raise TokenRejected("401")
        return True

    def get_courses(self, term=None) -> list[Course]:
        return [course(i + 1) for i, _ in enumerate(self.courses)]

    def get_course_items(self, c: Course) -> list[CourseItem]:
        return list(self.courses[list(self.courses)[c.course_id - 1001]])

    def fetch_file(self, file_id: int) -> bytes:
        self.fetched.append(file_id)
        if file_id in self.forbidden:
            raise NotAvailable("forbidden by the instructor (403)")
        if file_id in self.missing:
            raise NotAvailable("not found (404)")
        if file_id in self.locked:
            raise NotAvailable(LOCKED_REASON)
        if file_id in self.failing:
            raise CanvasUnreachable("cannot reach Canvas: Connection reset by peer")
        return self.file_bytes

    def get_own_submission(self, course: Course, assignment_id: int):
        """S2-12. FakeConnection predates submissions; every assignment here has none handed
        in. A test that needs an actual submission uses FakeCanvas instead (S2-16)."""
        return None


class SetupConnection:
    """In-memory Canvas boundary for S3-14 setup tests; downloads a file only when the setup
    speed probe asks, and records which file ids it was asked to fetch."""

    def __init__(self) -> None:
        self.courses = [
            Course(1, "Current course", "CURRENT", "2026 Fall"),
            Course(2, "Ended course", "ENDED", "2026 Spring"),
        ]
        self.file_calls: list[int] = []
        self.item_calls: list[tuple[int, set[str] | None]] = []
        self.fetched: list[int] = []

    def get_courses(self, term: str | None = None, all_terms: bool = False) -> list[Course]:
        return self.courses if all_terms else self.courses[:1]

    def _files_for(self, c: Course) -> list[CourseFile]:
        """Course 1 has two files; course 2's content is forbidden (its tabs are off)."""
        if c.course_id == 2:
            raise NotAvailable("forbidden by the instructor (403)")
        return [
            CourseFile(10, "small.pdf", c.code, file_name="small.pdf", size=100),
            CourseFile(11, "large.pdf", c.code, file_name="large.pdf", size=900),
        ]

    def list_course_files(self, c: Course) -> list[CourseFile]:
        self.file_calls.append(c.course_id)
        return self._files_for(c)

    def get_course_items(self, c: Course, parts: set[str] | None = None) -> list[CourseItem]:
        # S3-14: the estimate finds files the way sync does, through get_course_items with the
        # files part. A sync with files turned off gets no files, as on a real Canvas.
        self.item_calls.append((c.course_id, parts))
        if parts is not None and "files" not in parts:
            return []
        return list(self._files_for(c))

    def fetch_file(self, file_id: int) -> bytes:
        # #125: each file's own size, so the probe's rate is worked out from the right bytes
        self.fetched.append(file_id)
        size = next((f.size for c in self.courses if c.course_id != 2 for f in self._files_for(c)
                     if f.item_id == file_id), 100)
        return b"x" * size

    def verify_token(self) -> bool:
        return True


def pdf(i: int, size: int | None = None, status: FileStatus | None = None, reason: str = "",
       name: str | None = None) -> CourseFile:
    """A fake file. Leave status empty for a file the sync has not tried yet. Pass a status and
    reason to build one as the sync would leave it, e.g. pdf(2, status=FileStatus.BLOCKED,
    reason="forbidden by the instructor (403)"). `name` overrides the generated file name: pass
    one with a non-pdf/docx extension (e.g. "file1.bin") for a test that is about the shared
    status format, not PDF content, so S2-10/S2-11's real text extraction never runs on this
    fixture's placeholder bytes."""
    return CourseFile(item_id=i, title=f"Slides {i}", course_code="FAKE-101",
                      file_name=name or f"slides{i}.pdf", linked_from="modules", size=len(text_pdf("fake file")) if size is None else size,
                      status=status, status_reason=reason)


FIRST_SEEN = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


def seen(item: CourseItem, when: datetime = FIRST_SEEN) -> CourseItem:
    """The item with a first-seen time already set, as if an earlier sync had saved it."""
    item.first_seen = when
    return item


# ---------------------------------------------------------------- raw Canvas JSON

def canvas_json_user() -> dict:
    return {"id": 42, "name": "Pat Student", "short_name": "Pat"}


def canvas_json_assignments(n: int, course_id: int = 1001) -> list[dict]:
    start = datetime(2026, 9, 21, 6, 59, tzinfo=timezone.utc)
    return [{"id": 5000 + i, "course_id": course_id, "name": f"Homework {i}",
             "due_at": (start + timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "points_possible": 10, "submission_types": ["online_upload"],
             "description": f"<p>Do problem set {i}.</p>"} for i in range(1, n + 1)]


def canvas_json_page(page_id: int, title: str = "Welcome", body: str = "<p>Hello.</p>") -> dict:
    return {"page_id": page_id, "url": f"page-{page_id}", "title": title, "body": body,
            "updated_at": "2026-09-01T12:00:00Z"}


def canvas_json_announcement(topic_id: int, title: str = "Exam moved",
                             message: str = "<p>The exam is now on Friday.</p>") -> dict:
    return {"id": topic_id, "title": title, "message": message,
            "posted_at": "2026-09-02T15:30:00Z"}


def canvas_json_file(file_id: int, name: str | None = None, size: int = 1000) -> dict:
    """A file as GET /files/:id or the Files list describes it (not the file itself)."""
    name = name or f"slides{file_id}.pdf"
    return {"id": file_id, "display_name": name, "filename": name.replace(" ", "%20"),
            "size": size, "updated_at": "2026-09-03T09:00:00Z",
            "url": f"{URL}/files/{file_id}/download"}


def canvas_json_module_item(item_id: int, file_id: int | None = None, title: str = "Notes",
                            kind: str = "File", **more) -> dict:
    """One entry in a module. For kind="File", content_id is the file's id. `more` adds the
    other fields Canvas sends: page_url (Page), external_url (ExternalUrl), indent."""
    item = {"id": item_id, "type": kind, "title": title, **more}
    if file_id is not None:
        item["content_id"] = file_id
    return item


# ---------------------------------------------------------------- files built in code (S2-16)
# Every PDF and Word file a test needs is made here, so no real coursework is ever committed.

def _build_pdf(page_resources: bytes, content: bytes, resource_object: bytes) -> bytes:
    """A one-page PDF written by hand: catalog, page list, page, content stream, and one
    resource (a font or an image). The xref table records where each object starts."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources " + page_resources
        + b" /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        resource_object,
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def text_pdf(*lines: str) -> bytes:
    """A PDF whose text pypdf can read, one line per argument."""
    def escaped(line: str) -> bytes:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1")
    shown = b" 0 -16 Td ".join(b"(" + escaped(line) + b") Tj" for line in lines)
    return _build_pdf(b"<< /Font << /F1 5 0 R >> >>",
                      b"BT /F1 12 Tf 72 720 Td " + shown + b" ET",
                      b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")


def scanned_pdf() -> bytes:
    """A PDF like a scan: one page that is only an image (an 8x8 grey square), with no text."""
    pixels = bytes(range(0, 256, 4))  # 64 shades of grey, one byte per pixel
    image = (b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace /DeviceGray"
             b" /BitsPerComponent 8 /Length %d >>\nstream\n" % len(pixels) + pixels + b"\nendstream")
    return _build_pdf(b"<< /XObject << /Im1 5 0 R >> >>", b"q 200 0 0 200 72 500 cm /Im1 Do Q", image)


def locked_pdf(*lines: str, password: str = "secret") -> bytes:
    """text_pdf(*lines) locked with `password`. password="" makes a PDF that is encrypted but
    opens with an empty password, which Canvas Getter should read normally (S2-11). RC4 is used because
    pypdf does it without the extra `cryptography` package."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pdf(*lines))))
    writer.encrypt(user_password=password, owner_password="owner-only", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def mixed_pdf(*lines: str) -> bytes:
    """A two-page PDF: page 1 is text_pdf(*lines), page 2 is a scan with no text (S3-12: only
    the page with no text gets OCR'd)."""
    writer = PdfWriter()
    for part in (text_pdf(*lines), scanned_pdf()):
        writer.append(PdfReader(io.BytesIO(part)))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# ---------------------------------------------------------------- OCR fakes (S3-12)

SCAN_TEXT = "Exam 1 is on October 12 in Sloan 175. Bring a pencil and your student ID card."


class FakeOcr:
    """Stands in for canvas_getter.ocr.OcrReader, so OCR tests need no OCR install and never draw a page.

    Every page reads as `text` (or `pages[i]` for page i, when given), the same each time.
    `calls` records every read, so a test can check OCR was not run again. `fail` makes every
    read return (None, fail), as the real reader does for an engine error or a limit."""

    def __init__(self, text: str = SCAN_TEXT, pages: dict[int, str] | None = None, fail: str = "",
                 name: str = "fake"):
        self.text, self.pages, self.fail, self.name = text, pages or {}, fail, name
        self.calls: list[tuple[str, str, tuple[int, ...]]] = []

    def read_pdf(self, path, pages: list[int]) -> tuple[list[str] | None, str]:
        self.calls.append(("pdf", path.name, tuple(pages)))
        if self.fail:
            return None, self.fail
        return [self.pages.get(i, self.text) for i in pages], ""

    def read_image_file(self, path) -> tuple[str | None, str]:
        self.calls.append(("image", path.name, ()))
        if self.fail:
            return None, self.fail
        return self.text, ""


class FakeEngine:
    """Stands in for one OCR engine (canvas_getter.ocr.OcrEngine), for testing OcrReader: reads any
    "image" as `text`, or raises `error`. `calls` counts the reads."""

    def __init__(self, name: str, text: str = "", error: Exception | None = None):
        self.name, self.text, self.error = name, text, error
        self.calls = 0

    def read_image(self, image, timeout: float | None = None) -> str:
        self.calls += 1
        if self.error:
            raise self.error
        return self.text


def drawn_text_image(*lines: str):
    """A Pillow image of `lines` in Pillow's built-in font (no system fonts, so it draws the same
    on every OS). Only for the tests that run a real OCR engine; needs the [ocr] extra."""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=40)
    image = Image.new("RGB", (1700, 160 + 70 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        draw.text((100, 80 + 70 * n), line, fill="black", font=font)
    return image


def drawn_scan_pdf(*lines: str) -> bytes:
    """A scanned-looking PDF: drawn_text_image(*lines) as a one-page PDF with no text layer.
    Only for the real-engine tests; needs the [ocr] extra."""
    out = io.BytesIO()
    drawn_text_image(*lines).save(out, format="PDF", resolution=200)
    return out.getvalue()


def word_file(*paragraphs: str) -> bytes:
    """A Word (.docx) file, one paragraph per argument."""
    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- FakeCanvas (S2-16)

UNREACHABLE = "unreachable"  # pass to FakeCanvas.fail() instead of a status code
TABS = ("assignments", "pages", "announcements", "modules", "files", "discussions")
FAKE_USER = {"id": 42, "name": "Pat Student", "short_name": "Pat"}


def _iso(when: datetime | None) -> str | None:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None


@dataclass
class FakeFile:
    file_id: int
    name: str
    data: bytes
    updated_at: datetime = FIRST_SEEN
    locked: bool = False  # Canvas describes it but gives no download link

    def replace(self, data: bytes) -> None:
        """The instructor uploads a new version: same id, new bytes, a later timestamp."""
        self.data = data
        self.updated_at += timedelta(days=1)

    def json(self) -> dict:
        return {"id": self.file_id, "display_name": self.name, "filename": self.name.replace(" ", "%20"),
                "size": len(self.data), "updated_at": _iso(self.updated_at), "locked_for_user": self.locked,
                "url": "" if self.locked else f"{URL}/files/{self.file_id}/download"}


@dataclass
class FakePage:
    page_id: int
    title: str
    body: str
    slug: str

    def json(self) -> dict:
        return {"page_id": self.page_id, "url": self.slug, "title": self.title, "body": self.body,
                "updated_at": _iso(FIRST_SEEN)}


@dataclass
class FakeAssignment:
    assignment_id: int
    course_id: int
    title: str
    due: datetime | None
    description: str
    submission_id: int
    canvas: FakeCanvas
    attachments: list[FakeFile] = field(default_factory=list)
    submitted_at: datetime | None = None
    # #146: what grading adds to the submission: score, grade, workflow_state, excused, ...
    result: dict = field(default_factory=dict)
    # #148, #149: extra fields of the assignment (assignment_group_id, rubric, peer_reviews,
    # submission_types, ...), and the comments and rubric scores on the submission
    extra: dict = field(default_factory=dict)
    comments: list[dict] = field(default_factory=list)
    assessment: dict = field(default_factory=dict)

    def comment(self, author_id: int, name: str, text: str, files: tuple[str, ...] = ()) -> dict:
        """A submission comment, as Canvas sends one. author_id FAKE_USER["id"] is the student."""
        c = {"id": self.canvas._new_id(), "author_id": author_id, "author_name": name, "comment": text,
             "created_at": _iso(FIRST_SEEN), "attachments": [{"display_name": f} for f in files]}
        self.comments.append(c)
        return c

    def graded(self, score: float | None, grade: str | None = None, **more: object) -> FakeAssignment:
        """The instructor grades it (again). Works with nothing handed in, like a paper exam."""
        self.result = {"score": score, "grade": str(score) if grade is None else grade,
                       "workflow_state": "graded", **more}
        return self

    def submit(self, name: str, data: bytes) -> FakeFile:
        """The user hands in a file. Canvas keeps it with the submission, not in the course Files."""
        attachment = self.canvas._new_file(name, data, locked=False)
        self.attachments.append(attachment)
        self.submitted_at = self.submitted_at or FIRST_SEEN
        return attachment

    def json(self) -> dict:
        return {"id": self.assignment_id, "course_id": self.course_id, "name": self.title,
                "due_at": _iso(self.due), "points_possible": 10, "submission_types": ["online_upload"],
                "description": self.description, **self.extra}

    def listed_json(self, with_submission: bool) -> dict:
        """One entry of the assignment list. Canvas adds the submission only when asked to
        (include[]=submission), and without its attachments' text."""
        return {**self.json(), "submission": self.submission_json()} if with_submission else self.json()

    def graded_json(self) -> dict:
        """One entry of students/submissions with comments and rubric scores included."""
        out = {**self.submission_json(), "submission_comments": self.comments}
        return {**out, "rubric_assessment": self.assessment} if self.assessment else out

    def submission_json(self) -> dict:
        """The user's own submission. Canvas answers this even when nothing was handed in."""
        return {"id": self.submission_id, "assignment_id": self.assignment_id, "user_id": FAKE_USER["id"],
                "submitted_at": _iso(self.submitted_at),
                "workflow_state": "submitted" if self.submitted_at else "unsubmitted",
                "score": None, "grade": None, "excused": False, "missing": False, "late": False,
                "attachments": [a.json() for a in self.attachments], **self.result}


def _author_id(author: str) -> int:
    """A stable fake user id for a display name (999 for an anonymous author)."""
    return 1000 + sum(map(ord, author)) % 100000 if author else 999


def _walk_replies(replies):
    for r in replies:
        yield r
        yield from _walk_replies(r.replies)


@dataclass
class FakeReply:
    """One reply in a discussion thread (#73). `replies` are the replies to it, so the thread
    keeps its shape. `author` is the classmate's display name; "" makes an anonymous discussion."""

    entry_id: int
    author: str
    body: str
    created_at: datetime = FIRST_SEEN
    replies: list[FakeReply] = field(default_factory=list)

    def view_json(self) -> dict:
        """One entry in the topic's /view, as Canvas sends it: message, author, nested replies."""
        out = {"id": self.entry_id, "user_id": _author_id(self.author),
               "created_at": _iso(self.created_at), "message": self.body}
        if self.replies:
            out["replies"] = [r.view_json() for r in self.replies]
        return out


@dataclass
class FakeDiscussion:
    """A discussion topic (#73). A course topic unless it belongs to a group. `blocked` makes a
    topic whose replies are hidden until the student posts (locked_for_user): the /view is never
    served. `is_announcement` marks a topic Canvas Getter should skip here (it syncs as an Announcement)."""

    topic_id: int
    title: str
    message: str
    canvas: FakeCanvas
    posted_at: datetime = FIRST_SEEN
    replies: list[FakeReply] = field(default_factory=list)
    blocked: bool = False
    is_announcement: bool = False

    def reply(self, author: str, body: str, to: FakeReply | None = None) -> FakeReply:
        """Add a reply by `author`. `to` nests it under an existing reply; otherwise it is a
        top-level reply to the topic."""
        r = FakeReply(self.canvas._new_id(), author, body)
        (to.replies if to is not None else self.replies).append(r)
        return r

    def topic_json(self) -> dict:
        """The topic as the discussion_topics list sends it: metadata and the opening message."""
        return {"id": self.topic_id, "title": self.title, "message": self.message,
                "posted_at": _iso(self.posted_at), "locked_for_user": self.blocked,
                "is_announcement": self.is_announcement}

    def view_json(self) -> dict:
        """The threaded view (GET .../discussion_topics/:id/view)."""
        # Canvas sends only a user_id on each entry and the names in `participants`
        authors = sorted({r.author for r in _walk_replies(self.replies) if r.author})
        participants = [{"id": _author_id(a), "display_name": a} for a in authors]
        return {"unread_entries": [], "participants": participants,
                "view": [r.view_json() for r in self.replies]}


class FakeGroup:
    """A group the student is in (#73), with its own discussions, listed under the course's
    /groups and read through /api/v1/groups/:id/discussion_topics."""

    def __init__(self, canvas: FakeCanvas, group_id: int, name: str):
        self.canvas = canvas
        self.group_id = group_id
        self.name = name
        self.discussions: list[FakeDiscussion] = []

    def discussion(self, title: str, message: str = "<p>Group topic.</p>") -> FakeDiscussion:
        d = FakeDiscussion(self.canvas._new_id(), title, message, canvas=self.canvas)
        self.discussions.append(d)
        self.canvas._topics[d.topic_id] = d
        return d

    def json(self) -> dict:
        return {"id": self.group_id, "name": self.name}


class FakeCourse:
    """One course in a FakeCanvas. Build it with page(), file(), module(), assignment(), ..."""

    def __init__(self, canvas: FakeCanvas, n: int, term: str, active: bool):
        self.canvas = canvas
        self.course_id = 1000 + n
        self.name, self.code, self.term, self.active = f"Fake Course {n}", f"FAKE-{n}0{n}", term, active
        self.syllabus = ""
        self.blocked: set[str] = set()
        self.pages: list[FakePage] = []
        self.files: list[FakeFile] = []  # the ones in the Files list
        self.assignments: list[FakeAssignment] = []
        self.announcements: list[dict] = []
        self.discussions: list[FakeDiscussion] = []  # #73: course discussion topics
        self.groups: list[FakeGroup] = []  # #73: the student's groups in this course
        self.modules: list[tuple[int, str, list[dict]]] = []  # (module id, name, items as Canvas sends them)
        # #148: what Canvas says about the grade. Empty/None is left out of the JSON.
        self.assignment_groups: list[dict] = []
        self.weighted: bool | None = None
        self.scores: dict | None = None  # computed_current_score, computed_final_grade, ...
        self.hide_final_grades = False
        self.teachers: dict[int, str] = {}
        self.standard: dict | None = None  # {"id", "title", "grading_scheme"}

    def assignment_group(self, name: str, weight: float = 0, **rules: object) -> int:
        group_id = self.canvas._new_id()
        self.assignment_groups.append({"id": group_id, "name": name, "group_weight": weight,
                                       "rules": rules})
        return group_id

    def grade_json(self, query: dict[str, list[str]]) -> dict:
        """The course list entry, with what include[]=total_scores and teachers add."""
        out = self.json()
        include = query.get("include[]", [])
        if "teachers" in include and self.teachers:
            out["teachers"] = [{"id": i, "display_name": n} for i, n in self.teachers.items()]
        if "total_scores" in include and self.scores is not None:
            shown = {} if self.hide_final_grades else self.scores
            out["enrollments"] = [{"type": "student", **shown}]
        return out

    def as_course(self) -> Course:
        """This course as Canvas Getter's own Course, for calling CanvasConnection.get_course_items."""
        return Course(course_id=self.course_id, course_name=self.name, code=self.code, term=self.term)

    def block(self, *tabs: str) -> FakeCourse:
        """The instructor switched these tabs off: their list answers 403. Items stay reachable
        one by one (a file by id, a page by url name), as on a real Canvas."""
        unknown = set(tabs) - set(TABS)
        assert not unknown, f"no such tab {unknown}; tabs are {TABS}"
        self.blocked.update(tabs)
        return self

    def page(self, title: str, body: str = "<p>Hello.</p>", listed: bool = True) -> FakePage:
        """A page. listed=False leaves it out of the Pages list, so only a module can name it."""
        page = FakePage(self.canvas._new_id(), title, body, slug=re.sub(r"[^a-z0-9]+", "-", title.lower()))
        self.canvas._pages[(self.course_id, page.slug)] = page
        if listed:
            self.pages.append(page)
        return page

    def file(self, name: str, data: bytes | None = None, listed: bool = True,
             locked: bool = False) -> FakeFile:
        """A file. listed=False leaves it out of the Files list, so only a module or a link finds it."""
        f = self.canvas._new_file(name, data if data is not None else text_pdf("fake file"), locked)
        if listed:
            self.files.append(f)
        return f

    def module(self, name: str, items: list[FakeFile | FakePage | FakeAssignment | str]) -> int:
        """A module holding these items in order. A str is a text header (SubHeader).
        Returns the module id."""
        module_id = self.canvas._new_id()
        self.modules.append((module_id, name, [self._module_item(item) for item in items]))
        return module_id

    def _module_item(self, item: FakeFile | FakePage | FakeAssignment | str) -> dict:
        entry = {"id": self.canvas._new_id(), "indent": 0}
        if isinstance(item, FakeFile):
            return entry | {"type": "File", "title": item.name, "content_id": item.file_id}
        if isinstance(item, FakePage):
            return entry | {"type": "Page", "title": item.title, "page_url": item.slug}
        if isinstance(item, FakeAssignment):
            return entry | {"type": "Assignment", "title": item.title, "content_id": item.assignment_id}
        return entry | {"type": "SubHeader", "title": item}

    def assignment(self, title: str, due: datetime | None = None,
                   description: str = "<p>Do the problems.</p>") -> FakeAssignment:
        """An assignment with no submission yet. Call .submit(name, data) on it to hand a file in."""
        a = FakeAssignment(self.canvas._new_id(), self.course_id, title, due, description,
                           submission_id=self.canvas._new_id(), canvas=self.canvas)
        self.assignments.append(a)
        return a

    def announcement(self, title: str, message: str = "<p>Exam moved to Friday.</p>") -> int:
        topic_id = self.canvas._new_id()
        self.announcements.append({"id": topic_id, "title": title, "message": message,
                                   "posted_at": _iso(FIRST_SEEN), "context_code": f"course_{self.course_id}"})
        return topic_id

    def discussion(self, title: str, message: str = "<p>Course topic.</p>", blocked: bool = False,
                   is_announcement: bool = False) -> FakeDiscussion:
        """A course discussion topic (#73). Call .reply(author, body) on it to add replies.
        blocked=True hides its replies until the student posts (its /view is never served).
        is_announcement=True marks a topic Canvas Getter should skip here (it syncs as an Announcement)."""
        d = FakeDiscussion(self.canvas._new_id(), title, message, canvas=self.canvas,
                           blocked=blocked, is_announcement=is_announcement)
        self.discussions.append(d)
        self.canvas._topics[d.topic_id] = d
        return d

    def group(self, name: str) -> FakeGroup:
        """A group the student is in (#73). Call .discussion(title) on it for a group topic."""
        g = FakeGroup(self.canvas, self.canvas._new_id(), name)
        self.groups.append(g)
        self.canvas._groups[g.group_id] = g
        return g

    def json(self) -> dict:
        out = {"id": self.course_id, "name": self.name, "course_code": self.code,
               "term": {"name": self.term}, "syllabus_body": self.syllabus}
        if self.weighted is not None:
            out["apply_assignment_group_weights"] = self.weighted
        if self.hide_final_grades:
            out["hide_final_grades"] = True
        if self.standard:
            out["grading_standard_id"] = self.standard["id"]
        return out


@dataclass
class _Fault:
    status: int | str  # an HTTP status, or UNREACHABLE
    path: str | None   # None = every request
    times: int | None  # how many requests fail before Canvas answers normally; None = all of them


class FakeCanvas:
    """A fake Canvas that Canvas Getter reaches through the real CanvasConnection (S2-16).

        with FakeCanvas() as fc:
            c = fc.course(1).block("files")
            slides = c.file("week1.pdf", text_pdf("Cells divide"), listed=False)
            c.module("Week 1", [slides])
            report = fc.sync(archive)

    Every request is answered from what the test described, and recorded in `requests` as
    (method, path). Anything that is not a GET to the fake Canvas fails the test at once
    (mission rule: GET only). Retry waits are recorded in `waits` instead of slept.
    Errors: fail(403 | 404 | 429 | 500 | ... | UNREACHABLE, path=..., times=...).
    """

    def __init__(self, token: str = TOKEN):
        self.token = token
        self.courses: list[FakeCourse] = []
        self.requests: list[tuple[str, str]] = []
        self.waits: list[float] = []
        self._faults: list[_Fault] = []
        self._files: dict[int, FakeFile] = {}
        self._pages: dict[tuple[int, str], FakePage] = {}
        self._topics: dict[int, FakeDiscussion] = {}  # #73: topic id -> topic (course or group)
        self._groups: dict[int, FakeGroup] = {}  # #73: group id -> group
        self._last_id = 100
        self._state_lock = threading.Lock()
        self._mock = responses.RequestsMock(assert_all_requests_are_fired=False)
        self._real_sleep = canvas_connection._sleep

    # --- describing Canvas

    def course(self, n: int = 1, term: str = "2026 Fall", active: bool = True) -> FakeCourse:
        """Course n gets id 1000+n and code FAKE-n0n, like fakes.course(n). active=False is a
        finished course, left out when Canvas Getter asks for the current term."""
        c = FakeCourse(self, n, term, active)
        self.courses.append(c)
        return c

    def fail(self, status: int | str, path: str | None = None, times: int | None = None) -> None:
        """Answer `status` (or be unreachable) for requests to `path`, e.g.
        "/api/v1/courses/1001/files", or for every request when path is None. With `times`,
        only that many requests fail and later ones are answered normally."""
        self._faults.append(_Fault(status, path, times))

    def _new_id(self) -> int:
        self._last_id += 1
        return self._last_id

    def _new_file(self, name: str, data: bytes, locked: bool) -> FakeFile:
        f = FakeFile(self._new_id(), name, data, locked=locked)
        self._files[f.file_id] = f
        return f

    # --- using it

    def connection(self, token: str | None = None) -> CanvasConnection:
        """The real CanvasConnection, pointed at this fake. Another token is rejected (401)."""
        return CanvasConnection(URL, self.token if token is None else token)

    def sync(self, archive, term: str | None = None) -> SyncReport:
        """Run one real sync of everything described so far into `archive`."""
        return SyncCoursework(self.connection(), archive).sync(term)

    def __enter__(self) -> FakeCanvas:
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            self._mock.add_callback(method, re.compile(r".*"), callback=self._answer)
        self._mock.start()
        canvas_connection._sleep = self.waits.append  # record the 1, 2, 4, 8 s waits, never sleep
        return self

    def __exit__(self, *exc) -> None:
        canvas_connection._sleep = self._real_sleep
        self._mock.stop()
        self._mock.reset()

    # --- answering requests

    def _answer(self, request: requests.PreparedRequest) -> tuple[int, dict, bytes | Exception]:
        url = urlparse(request.url or "")
        with self._state_lock:
            self.requests.append((request.method or "", url.path))
            fault = self._fault_for(url.path)
        if request.method != "GET":
            raise AssertionError(f"Canvas Getter sent {request.method} {url.path}: Canvas may only be read (GET)")
        if f"{url.scheme}://{url.netloc}" != URL:
            raise AssertionError(f"Canvas Getter called {url.netloc}, which is not the user's Canvas")

        if fault is not None:
            return self._error(fault.status)
        if url.path.startswith("/api/") and request.headers.get("Authorization") != f"Bearer {self.token}":
            return self._error(401)

        found = self._route(url.path, parse_qs(url.query))
        if found is None:
            return self._error(404)
        if isinstance(found, int):
            return self._error(found)
        if isinstance(found, bytes):
            return 200, {"Content-Type": "application/octet-stream", QUOTA_HEADER: "700"}, found
        return 200, {"Content-Type": "application/json", QUOTA_HEADER: "700"}, json.dumps(found).encode()

    def _fault_for(self, path: str) -> _Fault | None:
        for fault in self._faults:
            if fault.path in (None, path) and fault.times != 0:
                if fault.times is not None:
                    fault.times -= 1
                return fault
        return None

    @staticmethod
    def _error(status: int | str) -> tuple[int, dict, bytes | Exception]:
        if status == UNREACHABLE:
            return 0, {}, requests.ConnectionError("Failed to establish a new connection: refused")
        assert isinstance(status, int)
        headers = {"Content-Type": "application/json"}
        message = {401: "Invalid access token.", 403: "user not authorized to perform that action",
                   404: "The specified resource does not exist.", 429: "Rate Limit Exceeded"}
        if status == 401:
            headers["WWW-Authenticate"] = 'Bearer realm="canvas-lms"'
        if status == 429:
            headers["X-Rate-Limit-Remaining"] = "0"
        body = {"errors": [{"message": message.get(status, "Internal server error")}]}
        return status, headers, json.dumps(body).encode()

    def _route(self, path: str, query: dict[str, list[str]]) -> dict | list | bytes | int | None:
        """What Canvas would send for this path: JSON, file bytes, an error status, or None (404)."""
        if path == "/api/v1/users/self":
            return FAKE_USER
        if path == "/api/v1/courses":
            active_only = query.get("enrollment_state") == ["active"]
            return [c.grade_json(query) for c in self.courses if c.active or not active_only]
        if path == "/api/v1/announcements":
            codes = query.get("context_codes[]", [])
            wanted = [c for c in self.courses if f"course_{c.course_id}" in codes]
            if any("announcements" in c.blocked for c in wanted):
                return 403
            return [t for c in wanted for t in c.announcements]
        if m := re.fullmatch(r"/api/v1/files/(\d+)", path):
            f = self._files.get(int(m.group(1)))
            return f.json() if f else None
        if m := re.fullmatch(r"/files/(\d+)/download", path):
            f = self._files.get(int(m.group(1)))
            return f.data if f and not f.locked else None
        if m := re.fullmatch(r"/api/v1/groups/(\d+)(/.*)?", path):  # #73: group discussions
            g = self._groups.get(int(m.group(1)))
            return self._group_route(g, m.group(2) or "") if g else None
        if m := re.fullmatch(r"/api/v1/courses/(\d+)(/.*)?", path):
            c = next((c for c in self.courses if c.course_id == int(m.group(1))), None)
            return self._course_route(c, m.group(2) or "", query) if c else None
        return None

    def _group_route(self, g: FakeGroup, rest: str) -> dict | list | int | None:
        """#73. A group's own discussion routes: the topics list and each topic's threaded view."""
        if rest == "/discussion_topics":
            return [d.topic_json() for d in g.discussions]
        if m := re.fullmatch(r"/discussion_topics/(\d+)/view", rest):
            d = self._topics.get(int(m.group(1)))
            return d.view_json() if d else None
        return None

    def _course_route(self, c: FakeCourse, rest: str,
                      query: dict[str, list[str]]) -> dict | list | int | None:
        with_submission = "submission" in query.get("include[]", [])  # #146
        lists = {"/assignments": lambda: [a.listed_json(with_submission) for a in c.assignments],
                 "/pages": lambda: [p.json() for p in c.pages],
                 "/modules": lambda: [{"id": m, "name": name} for m, name, _ in c.modules],
                 "/files": lambda: [f.json() for f in c.files],
                 "/discussion_topics": lambda: [d.topic_json() for d in c.discussions],  # #73
                 "/groups": lambda: [g.json() for g in c.groups]}  # #73
        if rest == "":
            return c.json()
        if rest == "/assignment_groups":  # #148
            return c.assignment_groups
        if rest == "/students/submissions":
            assert query.get("student_ids[]") == ["self"], "only the user's own submissions"
            include = set(query.get("include[]", []))
            assert include == {"submission_comments", "rubric_assessment"}  # never read_status
            return [a.graded_json() for a in c.assignments]
        if m := re.fullmatch(r"/grading_standards/(\d+)", rest):
            return c.standard if c.standard and c.standard["id"] == int(m.group(1)) else None
        if rest in lists:
            blocked_tab = "discussions" if rest == "/discussion_topics" else rest[1:]
            return 403 if blocked_tab in c.blocked else lists[rest]()
        if m := re.fullmatch(r"/discussion_topics/(\d+)/view", rest):  # #73: threaded replies
            d = self._topics.get(int(m.group(1)))
            return d.view_json() if d else None
        if m := re.fullmatch(r"/pages/([^/]+)", rest):
            page = self._pages.get((c.course_id, m.group(1)))
            return page.json() if page else None
        if m := re.fullmatch(r"/modules/(\d+)/items", rest):
            return next((items for module_id, _, items in c.modules if module_id == int(m.group(1))), None)
        if m := re.fullmatch(r"/assignments/(\d+)/submissions/self", rest):
            a = next((a for a in c.assignments if a.assignment_id == int(m.group(1))), None)
            return a.submission_json() if a else None
        if m := re.fullmatch(r"/assignments/(\d+)", rest):
            # A real Canvas marks the assignment viewed on this GET, so a sync never sends it.
            a = next((a for a in c.assignments if a.assignment_id == int(m.group(1))), None)
            return a.json() if a else None
        return None


# ---------------------------------------------------------------- S3-13 search by meaning


class FakeEmbedder:
    """A hand-written stand-in for the embedding model (S3-13), so no test downloads one.

    Each word is mapped to a "concept": words in one group of CONCEPTS share a number, the way a
    real model puts "midterm" near "exam". Any other word gets its own number by a stable hash.
    A text's vector counts its concepts, so "when is the midterm" is close to "Exam 1 is on Oct
    12" and far from "parking permit". It also counts what it was asked to embed, and can be told
    to fail, so the tests can check what the sync embeds and what happens when embedding breaks.
    """

    DIM = 256
    STOPWORDS = frozenset(
        "a an and are as at be by can do every for from how i in is it my of on or our should "
        "that the there this to we what which with".split())
    CONCEPTS = [
        "exam midterm quiz",
        "when date oct day deadline schedule week friday december monday thursday tuesday",
        "late penalty lose after",
        "submit submitting handed turn",
        "professor dr instructor",
        "where abelson hall room office",
        "energy atp powerhouse mitochondria",
        "organelle nucleu ribosome cell",
        "leave leaf plant light sunlight food glucose chloroplast photosynthesi",
        "protective eyewear goggle safety",
        "rule required policy",
        "inheritance gene allele parent offspring mom dad trait",
        "book textbook buy copy edition",
        "version control git branch branching merging",
        "lecture clas cancelled",
        "bug check test testing pytest program",
        "show finished app demo present presentation application",
        "collapse fall ancient rome roman empire",
        "format reference citation footnote cite source style",
        "extension moved accepted until",
        "paper essay",
        "rivalry competed america united state russia soviet union",
        "trade merchant route road asia china silk spice",
        "help tutor writing draft grammar center",
    ]

    def __init__(self, model_name: str = "fake-embedder-1", fail_on: str | None = None):
        self.model_name = model_name
        self.min_similarity = 0.5  # between the scores scripts/eval_search.py reports for it
        self.fail_on = fail_on  # embedding a text containing this raises, like a broken model
        self.embedded: list[str] = []  # every passage text it was asked to embed
        self.queries: list[str] = []
        self._concept = {w: i for i, group in enumerate(self.CONCEPTS) for w in group.split()}

    @staticmethod
    def _words(text: str) -> list[str]:
        words = []
        for raw in re.findall(r"[a-z0-9]+", text.lower()):
            words.append(raw[:-1] if raw.endswith("s") and len(raw) > 3 else raw)
        return words

    def _vector(self, text: str) -> list[float]:
        v = [0.0] * self.DIM
        for w in self._words(text):
            if w in self.STOPWORDS:
                continue
            if w in self._concept:
                v[self._concept[w]] += 1.0
            else:
                v[len(self.CONCEPTS) + zlib.crc32(w.encode()) % (self.DIM - len(self.CONCEPTS))] += 1.0
        return v

    def embed_passages(self, texts):
        out = []
        for t in texts:
            if self.fail_on and self.fail_on in t:
                raise RuntimeError("the fake model broke")
            self.embedded.append(t)
            out.append(self._vector(t))
        return out

    def embed_query(self, text):
        self.queries.append(text)
        return self._vector(text)
