"""S2-E Read-only stdio MCP connector (FR-09, issue #75).
Spec: specs/features/S2-E-ai-connector/

The tests build a small archive on disk with hand-written data (mission rule 7: no real Canvas,
no real coursework), run every connector tool, and check:

  - each of the nine tools returns correct data read from the archive
  - read_document refuses any path outside the archive and returns no content
  - every tool run leaves the archive byte-for-byte unchanged (nothing is ever written)
  - the connector never imports or calls CanvasConnection
  - search matches SearchIndex.search, empty when nothing matches
  - list_assignments honours a due_within_days window, soonest first
  - archive_status says "unknown", not "zero", for what disk cannot prove
  - the tool methods run with the MCP SDK not installed (serve() imports it lazily)
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from bard.ai_connector import AiConnector, PathOutsideArchive
from bard.models import Announcement, Assignment, CourseFile, Module, ModuleItem, Page
from bard.search_index import SearchIndex

# ---------------------------------------------------------------------------
# A hand-written archive on disk
# ---------------------------------------------------------------------------

def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    """An archive with two courses, a syllabus, a module, an assignment, an announcement, a
    readable file, an unreadable PDF, and a populated search index."""
    root = tmp_path / "BARD"
    index = SearchIndex(root / "index.db")

    # Course 1: CPT_S-322
    due = datetime.now(timezone.utc) + timedelta(days=3)
    asg = Assignment(item_id=101, title="Project 1", course_code="CPT_S-322",
                     due_date=due, points_possible=100.0, description="Build BARD.")
    _write(root / "CPT_S-322" / "assignments" / "Project 1-101.md", asg.to_text())

    syllabus = Page(item_id=1, title="Syllabus", course_code="CPT_S-322",
                    body="Late work policy: ten percent per day.")
    _write(root / "CPT_S-322" / "pages" / "Syllabus-1.md", syllabus.to_text())

    ann = Announcement(item_id=201, title="Welcome", course_code="CPT_S-322",
                       body="Welcome to the course.")
    _write(root / "CPT_S-322" / "announcements" / "Welcome-201.md", ann.to_text())

    module = Module(item_id=10, title="Week 1", course_code="CPT_S-322",
                    items=[ModuleItem(title="Slides", item_type="File", item_id=301),
                           ModuleItem(title="Read me", item_type="Page", item_id=1)])
    _write(root / "CPT_S-322" / "modules" / "Week 1-10.md", module.to_text())

    # A readable file (with its .md sidecar) and an unreadable PDF (no sidecar).
    (root / "CPT_S-322" / "files").mkdir(parents=True, exist_ok=True)
    (root / "CPT_S-322" / "files" / "notes-301.txt").write_text("plain notes", encoding="utf-8")
    (root / "CPT_S-322" / "files" / "notes-301.txt.md").write_text("plain notes", encoding="utf-8")
    (root / "CPT_S-322" / "files" / "scan-302.pdf").write_bytes(b"%PDF-1.4 fake scan, no text")

    # Course 2: MATH-171, assignment due far in the future
    far = datetime.now(timezone.utc) + timedelta(days=90)
    asg2 = Assignment(item_id=102, title="Homework 5", course_code="MATH-171",
                      due_date=far, points_possible=20.0, description="Integrals.")
    _write(root / "MATH-171" / "assignments" / "Homework 5-102.md", asg2.to_text())

    # Index the text items so search works.
    for item in (asg, syllabus, ann, module, asg2):
        index.add_item(item)
    index.add_item(CourseFile(item_id=301, title="notes-301.txt", course_code="CPT_S-322",
                              text="plain notes"))

    return root


def _connector(archive: Path) -> AiConnector:
    return AiConnector(archive)


def _tree_hash(root: Path) -> str:
    """A hash of every file's path and bytes under root, to prove nothing was written."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Each tool returns correct data
# ---------------------------------------------------------------------------

def test_list_courses_returns_all(archive: Path) -> None:
    codes = {c["code"] for c in _connector(archive).list_courses()}
    assert codes == {"CPT_S-322", "MATH-171"}


def test_list_courses_skips_hidden_folders(archive: Path) -> None:
    (archive / ".kiro").mkdir()
    codes = {c["code"] for c in _connector(archive).list_courses()}
    assert codes == {"CPT_S-322", "MATH-171"}


def test_list_courses_name_filter(archive: Path) -> None:
    codes = {c["code"] for c in _connector(archive).list_courses(name="math")}
    assert codes == {"MATH-171"}


def test_list_assignments_all(archive: Path) -> None:
    titles = {a["title"] for a in _connector(archive).list_assignments()}
    assert titles == {"Project 1", "Homework 5"}


def test_list_assignments_by_course(archive: Path) -> None:
    rows = _connector(archive).list_assignments(course="MATH-171")
    assert [r["title"] for r in rows] == ["Homework 5"]


def test_list_assignments_due_window_soonest_first(archive: Path) -> None:
    # Project 1 is due in 3 days, Homework 5 in 90; a 7-day window keeps only Project 1.
    rows = _connector(archive).list_assignments(due_within_days=7)
    assert [r["title"] for r in rows] == ["Project 1"]


def test_list_assignments_window_orders_soonest_first(archive: Path) -> None:
    rows = _connector(archive).list_assignments(due_within_days=365)
    assert [r["title"] for r in rows] == ["Project 1", "Homework 5"]


def test_list_announcements(archive: Path) -> None:
    rows = _connector(archive).list_announcements()
    assert [r["title"] for r in rows] == ["Welcome"]


def test_search_finds_passage_with_source(archive: Path) -> None:
    rows = _connector(archive).search("late work policy")
    assert rows and "ten percent" in rows[0]["snippet"]
    assert rows[0]["source"] == "CPT_S-322 / Syllabus"


def test_search_matches_search_index(archive: Path) -> None:
    conn = _connector(archive)
    index = SearchIndex(archive / "index.db")
    assert [r["path"] for r in conn.search("integrals")] == \
        [p.item.local_path for p in index.search("integrals")]


def test_search_no_match_is_empty(archive: Path) -> None:
    assert _connector(archive).search("parking permit") == []


def test_read_document(archive: Path) -> None:
    text = _connector(archive).read_document("CPT_S-322/pages/Syllabus-1.md")
    assert "ten percent per day" in text


def test_read_document_returns_extracted_text_of_a_pdf(archive: Path) -> None:
    files = archive / "CPT_S-322" / "files"
    files.mkdir(exist_ok=True)
    (files / "notes.pdf").write_bytes(b"%PDF-1.5\n\x00\x01binary")
    (files / "notes.pdf.md").write_text("extracted lecture text", encoding="utf-8")
    assert _connector(archive).read_document("CPT_S-322/files/notes.pdf") == "extracted lecture text"


@pytest.mark.parametrize("name", ["board-photo.png", "handout.jpg", "notes.JPEG"])
def test_read_document_returns_ocr_text_of_an_image(archive: Path, name: str) -> None:
    # S3-12: OCR writes a .md sidecar beside an image with text; read_document must use it.
    files = archive / "CPT_S-322" / "files"
    files.mkdir(exist_ok=True)
    (files / name).write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00binary")
    (files / f"{name}.md").write_text("> Text read from a scan with OCR.\n\nQuiz 4 covers chapter 7",
                                      encoding="utf-8")
    assert "Quiz 4 covers chapter 7" in _connector(archive).read_document(f"CPT_S-322/files/{name}")


def test_an_image_with_no_ocr_text_is_saved_not_unreadable(archive: Path) -> None:
    # S3-12: most images have no text, so an image without a sidecar is never "unreadable".
    files = archive / "CPT_S-322" / "files"
    (files / "diagram-303.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00binary")
    by_name = {r["name"]: r["status"] for r in _connector(archive).list_files()}
    assert by_name["diagram-303.png"] == "saved"
    with pytest.raises(ValueError, match="binary"):
        _connector(archive).read_document("CPT_S-322/files/diagram-303.png")


def test_read_document_refuses_binary_with_no_text(archive: Path) -> None:
    files = archive / "CPT_S-322" / "files"
    files.mkdir(exist_ok=True)
    (files / "scan.pdf").write_bytes(b"%PDF-1.5\n\x00\x01binary")
    with pytest.raises(ValueError, match="binary"):
        _connector(archive).read_document("CPT_S-322/files/scan.pdf")


def test_course_materials_in_order(archive: Path) -> None:
    mods = _connector(archive).course_materials("CPT_S-322")
    assert [m["title"] for m in mods] == ["Week 1"]
    assert [i["title"] for i in mods[0]["items"]] == ["Slides", "Read me"]


def test_course_materials_empty_when_no_modules(archive: Path) -> None:
    assert _connector(archive).course_materials("MATH-171") == []


def test_get_syllabus(archive: Path) -> None:
    assert "ten percent per day" in _connector(archive).get_syllabus("CPT_S-322")


def test_get_syllabus_missing(archive: Path) -> None:
    assert "No syllabus" in _connector(archive).get_syllabus("MATH-171")


def test_list_files_reports_saved_and_unreadable(archive: Path) -> None:
    rows = _connector(archive).list_files()
    by_name = {r["name"]: r["status"] for r in rows}
    assert by_name == {"notes-301.txt": "saved", "scan-302.pdf": "unreadable"}


def test_list_files_status_filter(archive: Path) -> None:
    rows = _connector(archive).list_files(status="unreadable")
    assert [r["name"] for r in rows] == ["scan-302.pdf"]


def test_list_files_off_disk_status_is_empty(archive: Path) -> None:
    # blocked/failed files leave nothing on disk, so they cannot be listed from disk alone.
    assert _connector(archive).list_files(status="blocked") == []


def test_list_files_unknown_status_rejected(archive: Path) -> None:
    with pytest.raises(ValueError):
        _connector(archive).list_files(status="banana")


def test_archive_status_counts(archive: Path) -> None:
    status = _connector(archive).archive_status()
    assert status["course_count"] == 2
    assert status["file_count"] == 2
    assert status["unreadable_file_count"] == 1
    assert status["index_present"] is True
    assert status["last_sync"] != "unknown"


def test_archive_status_unknown_not_zero_on_empty(tmp_path: Path) -> None:
    empty = tmp_path / "BARD"
    empty.mkdir()
    status = AiConnector(empty).archive_status()
    assert status["last_sync"] == "unknown"  # honest reporting: unknown, not a fake date


# ---------------------------------------------------------------------------
# read_document refuses anything outside the archive
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    "../secret.txt",
    "CPT_S-322/../../secret.txt",
    "CPT_S-322/../../../etc/passwd",
    "/etc/passwd",
])
def test_read_document_refuses_outside_path(archive: Path, bad: str) -> None:
    # A sentinel outside the archive must never be returned.
    (archive.parent / "secret.txt").write_text("top secret", encoding="utf-8")
    with pytest.raises((PathOutsideArchive, FileNotFoundError)):
        _connector(archive).read_document(bad)


def test_read_document_refuses_symlink_out(archive: Path) -> None:
    sentinel = archive.parent / "secret.txt"
    sentinel.write_text("top secret", encoding="utf-8")
    link = archive / "CPT_S-322" / "link.md"
    try:
        link.symlink_to(sentinel)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported on this platform")
    with pytest.raises(PathOutsideArchive):
        _connector(archive).read_document("CPT_S-322/link.md")


# ---------------------------------------------------------------------------
# Nothing is ever written
# ---------------------------------------------------------------------------

def test_every_tool_leaves_archive_unchanged(archive: Path) -> None:
    before = _tree_hash(archive)
    conn = _connector(archive)
    conn.list_courses()
    conn.list_courses(name="cpt")
    conn.list_assignments()
    conn.list_assignments(course="CPT_S-322", due_within_days=7)
    conn.list_announcements()
    conn.search("policy")
    conn.read_document("CPT_S-322/pages/Syllabus-1.md")
    conn.course_materials("CPT_S-322")
    conn.get_syllabus("CPT_S-322")
    conn.list_files()
    conn.archive_status()
    assert _tree_hash(archive) == before


def test_connector_never_opens_a_file_for_writing(archive: Path, monkeypatch) -> None:
    """Guard the whole run: any write-mode open raises, so a tool that tried to write fails."""
    import builtins
    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):  # noqa: ANN001
        if any(flag in mode for flag in ("w", "a", "x", "+")):
            raise AssertionError(f"connector opened {file!r} for writing (mode {mode!r})")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    conn = _connector(archive)
    conn.list_courses()
    conn.list_assignments(due_within_days=30)
    conn.list_announcements()
    conn.read_document("CPT_S-322/pages/Syllabus-1.md")
    conn.course_materials("CPT_S-322")
    conn.get_syllabus("CPT_S-322")
    conn.list_files()
    conn.archive_status()


def test_connector_module_does_not_import_canvas(archive: Path) -> None:
    """The connector reads only local files: it must not import or call CanvasConnection.

    Checked two ways: importing the connector into a fresh interpreter leaves
    bard.canvas_connection unloaded, and the source has no import of it.
    """
    import subprocess
    import sys

    # 1. A fresh interpreter: importing the connector must not pull canvas_connection in.
    check = (
        "import sys, bard.ai_connector;"
        "assert 'bard.canvas_connection' not in sys.modules,"
        "'importing the connector loaded canvas_connection'"
    )
    result = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    # 2. The source imports nothing from canvas_connection and names no CanvasConnection call.
    import bard.ai_connector as mod
    source = Path(mod.__file__).read_text(encoding="utf-8")
    assert "import canvas_connection" not in source
    assert "from .canvas_connection" not in source
    assert "CanvasConnection(" not in source


# ---------------------------------------------------------------------------
# The tool methods work with the MCP SDK not installed
# ---------------------------------------------------------------------------

def test_tools_work_without_mcp_installed(archive: Path, monkeypatch) -> None:
    """serve() imports mcp lazily, so every tool method runs even if the SDK is absent."""
    import builtins
    real_import = builtins.__import__

    def no_mcp(name, *args, **kwargs):  # noqa: ANN001
        if name == "mcp" or name.startswith("mcp.") or name == "anyio":
            raise ImportError(f"{name} is not installed (simulated)")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_mcp)
    conn = _connector(archive)
    # Every tool still works; only serve() would need the SDK.
    assert conn.list_courses()
    assert conn.get_syllabus("CPT_S-322")
    assert conn.search("policy") is not None
