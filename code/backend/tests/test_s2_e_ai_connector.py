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
  - end to end: the real server, started over stdio as an AI app starts it, lists the nine
    tools and answers a tool call with real archive data (issue #129)
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from canvas_getter.ai_connector import AiConnector, PathOutsideArchive
from canvas_getter.models import Announcement, Assignment, CourseFile, Module, ModuleItem, Page
from canvas_getter.search_index import SearchIndex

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
    root = tmp_path / "Canvas Getter"
    index = SearchIndex(root / "index.db")

    # Course 1: CPT_S-322
    due = datetime.now(timezone.utc) + timedelta(days=3)
    asg = Assignment(item_id=101, title="Project 1", course_code="CPT_S-322",
                     due_date=due, points_possible=100.0, description="Build Canvas Getter.")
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
    empty = tmp_path / "Canvas Getter"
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
    canvas_getter.canvas_connection unloaded, and the source has no import of it.
    """
    import subprocess
    import sys

    # 1. A fresh interpreter: importing the connector must not pull canvas_connection in.
    check = (
        "import sys, canvas_getter.ai_connector;"
        "assert 'canvas_getter.canvas_connection' not in sys.modules,"
        "'importing the connector loaded canvas_connection'"
    )
    result = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    # 2. The source imports nothing from canvas_connection and names no CanvasConnection call.
    import canvas_getter.ai_connector as mod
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


# ---------------------------------------------------------------------------
# End to end: the real server over stdio, the way an AI app starts it (issue #129)
# ---------------------------------------------------------------------------
#
# Every test above calls the tool methods directly. These start the real `canvas-getter-mcp` server as a
# subprocess and talk to it over stdin/stdout in plain JSON-RPC, the same messages Claude Code
# sends. They speak the wire protocol rather than use the SDK's client, so they check what an
# AI app sees and do not move when the SDK's client API changes. If serve() breaks (an SDK
# upgrade renames its API, a handler crashes) the server dies or never answers, and they fail.

_NINE_TOOLS = {"list_courses", "list_assignments", "list_announcements", "search",
               "read_document", "course_materials", "get_syllabus", "list_files",
               "archive_status"}
_REPO = Path(__file__).resolve().parents[3]


def _canvas_getter_mcp_script() -> Path | None:
    """The installed `canvas-getter-mcp` console script for this interpreter, if `pip install` made one."""
    scripts = Path(sys.executable).parent
    for name in ("canvas-getter-mcp", "canvas-getter-mcp.exe"):
        if (scripts / name).is_file():
            return scripts / name
    return None


def _server_command() -> list[str]:
    """Start the real `canvas-getter-mcp` command an AI app runs. Without an install (no console script,
    e.g. only PYTHONPATH set) fall back to `python -m canvas_getter.ai_connector`, which runs the same
    main(); the mapping is checked in test_canvas_getter_mcp_console_script_runs_the_served_main."""
    script = _canvas_getter_mcp_script()
    return [str(script)] if script else [sys.executable, "-m", "canvas_getter.ai_connector"]


class _StdioServer:
    """The real Canvas Getter MCP server in a subprocess, spoken to in newline-delimited JSON-RPC."""

    TIMEOUT = 60  # seconds to wait for one answer: a dead or hung server fails, never hangs

    def __init__(self, archive: Path, stderr_path: Path) -> None:
        env = dict(os.environ)
        env["CANVAS_GETTER_HOME"] = str(archive)  # main() serves DEFAULT_HOME, which reads CANVAS_GETTER_HOME
        # Import the canvas-getter package under test, not some other installed copy of it.
        src = [str(_REPO / "code" / "backend" / "src")]
        env["PYTHONPATH"] = os.pathsep.join(src + [env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
        self.stderr_path = stderr_path
        self._stderr = stderr_path.open("wb")
        self.proc = subprocess.Popen(
            _server_command(), env=env, cwd=str(archive.parent),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._stderr)
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self._next_id = 0

    def _read(self) -> None:
        for line in self.proc.stdout:  # type: ignore[union-attr]
            self._lines.put(line)
        self._lines.put(None)  # the server closed its stdout (it exited)

    def _send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())  # type: ignore[union-attr]
        self.proc.stdin.flush()  # type: ignore[union-attr]

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def request(self, method: str, params: dict | None = None) -> dict:
        """Send one request and return its response, skipping any server notifications."""
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": self._next_id, "method": method,
                    "params": params or {}})
        while True:
            try:
                line = self._lines.get(timeout=self.TIMEOUT)
            except queue.Empty:
                pytest.fail(f"no answer to {method} in {self.TIMEOUT}s; stderr:\n{self.log()}")
            if line is None:
                pytest.fail(f"server exited during {method}; stderr:\n{self.log()}")
            reply = json.loads(line)
            if reply.get("id") == self._next_id:
                return reply

    def call_tool(self, name: str, arguments: dict) -> dict:
        reply = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "result" in reply, f"tools/call {name} failed: {reply}"
        return reply["result"]

    def log(self) -> str:
        self._stderr.flush()
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")[-4000:]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()  # end of input: a stdio server exits on its own
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()  # type: ignore[union-attr]
        self._stderr.close()


@pytest.fixture
def live_server(archive: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    server = _StdioServer(archive, tmp_path / "canvas-getter-mcp-stderr.log")
    try:
        init = server.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "canvas-getter-e2e-test", "version": "1"}})
        assert "result" in init, f"initialize failed: {init}; stderr:\n{server.log()}"
        assert init["result"]["serverInfo"]["name"] == "canvas-getter"
        assert "tools" in init["result"]["capabilities"]
        server.notify("notifications/initialized")
        yield server
    finally:
        server.close()


def _text(result: dict) -> str:
    (block,) = result["content"]
    assert block["type"] == "text"
    return block["text"]


def test_real_server_over_stdio_lists_the_nine_tools(live_server: _StdioServer) -> None:
    tools = {t["name"]: t for t in live_server.request("tools/list")["result"]["tools"]}
    assert set(tools) == _NINE_TOOLS
    assert tools["read_document"]["inputSchema"]["required"] == ["path"]
    assert tools["search"]["inputSchema"]["properties"]["exact"]["type"] == "boolean"


def test_real_server_over_stdio_returns_real_archive_data(live_server: _StdioServer) -> None:
    courses = live_server.call_tool("list_courses", {})
    assert not courses.get("isError")
    assert {c["code"] for c in json.loads(_text(courses))} == {"CPT_S-322", "MATH-171"}

    syllabus = live_server.call_tool("get_syllabus", {"course": "CPT_S-322"})
    assert "Late work policy: ten percent per day." in _text(syllabus)


def test_real_server_over_stdio_refuses_and_reports_errors(live_server: _StdioServer,
                                                           archive: Path) -> None:
    (archive.parent / "outside.txt").write_text("keep out", encoding="utf-8")
    refused = _text(live_server.call_tool("read_document", {"path": "../outside.txt"}))
    assert refused.startswith("refused:") and "keep out" not in refused

    unknown = live_server.call_tool("delete_everything", {})
    assert unknown["isError"] is True and "unknown tool: delete_everything" in _text(unknown)

    bad = live_server.call_tool("read_document", {"path": 42})
    assert bad["isError"] is True and "Input validation error" in _text(bad)

    # Still serving after the errors.
    assert live_server.request("tools/list")["result"]["tools"]


def test_canvas_getter_mcp_console_script_runs_the_served_main() -> None:
    """The e2e tests run `python -m canvas_getter.ai_connector`; canvas-getter-mcp must run that same main()."""
    import tomllib

    pyproject = tomllib.loads((_REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["scripts"]["canvas-getter-mcp"] == "canvas_getter.ai_connector:main"
