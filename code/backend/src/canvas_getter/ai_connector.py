"""AiConnector: a read-only stdio MCP server over the archive (FR-09, issue #75).

The user's own AI app starts Canvas Getter itself and talks to it over a pipe (stdin/stdout). No
network port is opened, so there is no token on this path. Every tool reads what is already in
the archive folder; none writes anything, and none talks to Canvas.

Design
------
- Each tool is a plain method returning plain Python data, so every tool is testable without the
  MCP SDK installed.
- Reading the archive reuses the same helpers the web page uses
  (``canvas_getter.web.archive`` / ``canvas_getter.web.modules``) and the same search
  (``canvas_getter.search_index``), so the AI sees the archive exactly as the folder,
  the CLI and the web page do (mission rule 3).
- ``_resolve`` confines every path to the archive: a ``..`` segment, an absolute path or a path
  that resolves outside the archive is refused, and a symlink is never followed out.
- ``serve()`` wires the tools to an MCP ``Server`` over stdio. The ``mcp`` import is lazy, so
  importing this module (and running the whole test suite) does not require the SDK.

The guide file README-for-AI.md (S2-15, #45, ``canvas_getter.ai_guide``) at the archive root explains
how to set this connector up and names its tools.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from canvas_getter.web.archive import course_folders, read_course

from .names import SLUG
from .search_index import SearchIndex
from .semantic import Embedder

# A whole-course syllabus is saved as a Page titled exactly this (see CanvasConnection).
SYLLABUS_TITLE = "Syllabus"
# What list_files / archive_status can prove from disk, and what they cannot.
_DISK_STATUSES = ("saved", "unreadable")
_OFF_DISK_STATUSES = ("blocked", "failed")
# A PDF or Word original with no .md sidecar beside it could not be read at sync time (S2-11).
_TEXT_EXTRACTABLE = (".pdf", ".docx")
# S3-12: an image whose text OCR read also gets a .md sidecar. Unlike a PDF, an image with no
# sidecar is not "unreadable" (most images have no text), so it is only in this list.
_HAS_SIDECAR = _TEXT_EXTRACTABLE + (".png", ".jpg", ".jpeg")


class PathOutsideArchive(ValueError):
    """Raised when a tool is asked to read a path outside the archive folder."""


class AiConnector:
    """Read-only access to a Canvas Getter archive for the user's own AI app.

    All nine tools read ``archive_dir`` and never write. ``serve()`` exposes them over stdio MCP.
    """

    def __init__(self, archive_dir: str | os.PathLike, embedder: Embedder | None = None):
        """`embedder` is for tests (S3-13); left out, search loads the real model if installed."""
        self.archive_dir = Path(archive_dir)
        self.embedder = embedder

    # ------------------------------------------------------------------
    # Path safety
    # ------------------------------------------------------------------

    def _resolve(self, relative_path: str) -> Path:
        """The absolute path of ``relative_path`` inside the archive, or raise.

        A ``..`` segment, an absolute path, or anything that resolves outside the archive is
        refused. The archive root itself is resolved first so a symlinked archive still works,
        but a path that escapes it (including through a symlink) never does. This is the same
        rule the web page uses in ``canvas_getter.web.server._guard_path``."""
        cleaned = relative_path.replace("\\", "/")
        if ".." in cleaned.split("/"):
            raise PathOutsideArchive(f"refused: {relative_path!r} contains '..'")
        if Path(relative_path).is_absolute() or cleaned.startswith("/"):
            raise PathOutsideArchive(f"refused: {relative_path!r} is an absolute path")
        root = self.archive_dir.resolve()
        try:
            full = (root / cleaned).resolve()
        except (OSError, ValueError) as e:
            raise PathOutsideArchive(f"refused: {relative_path!r} ({e})") from e
        if not full.is_relative_to(root):
            raise PathOutsideArchive(f"refused: {relative_path!r} resolves outside the archive")
        return full

    # ------------------------------------------------------------------
    # Archive-reading helpers
    # ------------------------------------------------------------------

    def _courses(self) -> list[str]:
        # A hidden folder (such as .kiro or .git) in the archive directory is not a course.
        return [c for c in course_folders(self.archive_dir) if not c.startswith(".")]

    def _course_items(self, code: str) -> list[dict]:
        return read_course(self.archive_dir, code)["items"]

    def _read_md_body(self, local_path: str) -> str:
        """The text of one archived .md item, with its leading '# <title>' heading kept."""
        return self._resolve(local_path).read_text(encoding="utf-8")

    def _assignment_due(self, local_path: str) -> datetime | None:
        """Parse the 'Due: <iso>' line an assignment .md carries (Assignment.to_text)."""
        try:
            text = self._resolve(local_path).read_text(encoding="utf-8")
        except (OSError, PathOutsideArchive):
            return None
        for line in text.splitlines():
            if line.startswith("Due: "):
                value = line[len("Due: "):].strip()
                if value == "no due date":
                    return None
                try:
                    return datetime.fromisoformat(value)
                except ValueError:
                    return None
        return None

    # ------------------------------------------------------------------
    # The nine read-only tools
    # ------------------------------------------------------------------

    def list_courses(self, name: str | None = None) -> list[dict]:
        """Every course in the archive. ``name``: case-insensitive substring of the code."""
        codes = self._courses()
        if name:
            needle = name.lower()
            codes = [c for c in codes if needle in c.lower()]
        return [{"code": c, "name": c} for c in codes]

    def list_assignments(self, course: str | None = None,
                         due_within_days: int | None = None) -> list[dict]:
        """Assignments across the archive, or in one ``course``. ``due_within_days``: only those
        due within N days from now, soonest first. Assignments with no due date are kept only
        when no window is asked for."""
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=due_within_days) if due_within_days is not None else None
        codes = [course] if course else self._courses()
        out: list[dict] = []
        for code in codes:
            for item in self._course_items(code):
                if item["item_type"] != "assignment":
                    continue
                due = self._assignment_due(item["local_path"])
                if cutoff is not None:
                    if due is None or not (now <= due <= cutoff):
                        continue
                out.append({"course": code, "title": item["title"],
                            "path": item["local_path"],
                            "due": due.isoformat() if due else None})
        # Soonest first; no-due-date items (only possible without a window) sort last.
        out.sort(key=lambda a: (a["due"] is None, a["due"] or ""))
        return out

    def list_announcements(self, course: str | None = None) -> list[dict]:
        """Announcements across the archive, or in one ``course``."""
        codes = [course] if course else self._courses()
        out: list[dict] = []
        for code in codes:
            for item in self._course_items(code):
                if item["item_type"] == "announcement":
                    out.append({"course": code, "title": item["title"],
                                "path": item["local_path"]})
        return out

    def search(self, query: str, limit: int = 10, exact: bool = False) -> list[dict]:
        """FR-06, FR-11. The same search the CLI and web page use: keyword plus meaning (S3-13)
        when the model is installed, keyword only with `exact` or without the model. Each
        result names its source and how it matched. Empty list when nothing matches; never
        padded with unrelated passages, and never generated text (rule 4)."""
        if not self.archive_dir.is_dir():  # #132: opening the index would make the folder again
            return []
        index = (SearchIndex(self.archive_dir / "index.db") if self.embedder is None
                 else SearchIndex(self.archive_dir / "index.db", embedder=self.embedder))
        return [{"source": p.source(), "title": p.item.title,
                 "course": p.item.course_code, "path": p.item.local_path,
                 "snippet": p.snippet, "score": p.score, "match": p.match}
                for p in index.search(query, limit=limit, mode="exact" if exact else "hybrid")]

    def read_document(self, path: str) -> str:
        """The text of one archived document, named by its archive-relative path. A path outside
        the archive (``..``, absolute, or a symlink target) is refused with PathOutsideArchive."""
        full = self._resolve(path)
        if not full.is_file():
            raise FileNotFoundError(f"no such document in the archive: {path}")
        # A PDF, Word or OCR'd image original is read through the text Canvas Getter extracted from it
        # (its .md sidecar), which is what search returns hits from; the raw bytes are not text.
        sidecar = full.with_name(full.name + ".md")
        if full.suffix.lower() in _HAS_SIDECAR and sidecar.is_file():
            return sidecar.read_text(encoding="utf-8", errors="replace")
        if b"\0" in full.read_bytes()[:8192]:
            raise ValueError(f"{path} is a binary file with no extracted text, so it has nothing to read")
        return full.read_text(encoding="utf-8", errors="replace")

    def course_materials(self, course: str) -> list[dict]:
        """The modules of one course, in Canvas order (as Module.to_text saved them), so the AI
        sees the course the way the student does. Empty list if the course has no modules."""
        modules_dir = self._resolve(f"{course}/modules")
        if not modules_dir.is_dir():
            return []
        read = read_course(self.archive_dir, course)
        return [{"title": m["title"], "items": m["items"]} for m in read["modules"]]

    def get_syllabus(self, course: str) -> str:
        """The syllabus of ``course`` (saved as a page titled "Syllabus"), or a plain message
        when none was saved."""
        for item in self._course_items(course):
            if item["item_type"] == "page" and item["title"] == SYLLABUS_TITLE:
                return self._read_md_body(item["local_path"])
        return f"No syllabus saved for {course}."

    def list_files(self, status: str | None = None) -> list[dict]:
        """The files in the archive, with the status disk can prove (``saved`` or ``unreadable``).

        ``blocked`` and ``failed`` files leave nothing on disk, so they cannot be listed from
        disk alone (honest reporting, mission rule 8). Asking for one of those returns an empty
        list and a note is available from ``archive_status``."""
        if status is not None and status not in (*_DISK_STATUSES, *_OFF_DISK_STATUSES):
            raise ValueError(f"unknown status {status!r}; one of {(*_DISK_STATUSES, *_OFF_DISK_STATUSES)}")
        if status in _OFF_DISK_STATUSES:
            return []  # not recoverable from disk alone
        out: list[dict] = []
        for code in self._courses():
            files_dir = self.archive_dir / code / "files"
            if not files_dir.is_dir():
                continue
            for f in sorted(files_dir.iterdir()):
                if not f.is_file() or f.name.endswith(".md"):
                    continue
                file_status = self._file_status(f)
                if status is None or status == file_status:
                    out.append({"course": code, "name": f.name,
                                "path": f.relative_to(self.archive_dir).as_posix(),
                                "status": file_status})
        return out

    def _file_status(self, f: Path) -> str:
        """What disk can prove about one saved original: ``unreadable`` for a PDF/Word file with
        no .md sidecar (its text could not be extracted, S2-11), else ``saved``."""
        if f.suffix.lower() in _TEXT_EXTRACTABLE and not f.with_name(f.name + ".md").exists():
            return "unreadable"
        return "saved"

    def archive_status(self) -> dict:
        """Last sync, counts, and what is missing, stated honestly (mission rule 8)."""
        courses = self._courses()
        files = self.list_files()
        item_count = sum(len(self._course_items(c)) for c in courses)
        last_sync = self._last_sync()
        return {
            "archive_dir": str(self.archive_dir),
            "last_sync": last_sync.isoformat() if last_sync else "unknown",
            "course_count": len(courses),
            "item_count": item_count,
            "file_count": len(files),
            "unreadable_file_count": sum(1 for f in files if f["status"] == "unreadable"),
            "index_present": (self.archive_dir / "index.db").exists(),
            "note": ("Counts come from the archive folder. Files Canvas blocked or that failed "
                     "to download leave nothing on disk, so they are not counted here (unknown, "
                     "not zero)."),
        }

    def _last_sync(self) -> datetime | None:
        """The newest modification time of any file in the archive, as an aware UTC datetime, or
        None if the archive is empty. The best disk can say about when the last sync ran."""
        newest: float | None = None
        if not self.archive_dir.is_dir():
            return None
        for path in self.archive_dir.rglob("*"):
            if path.is_file():
                mtime = path.stat().st_mtime
                if newest is None or mtime > newest:
                    newest = mtime
        return datetime.fromtimestamp(newest, tz=timezone.utc) if newest is not None else None

    # ------------------------------------------------------------------
    # MCP stdio server
    # ------------------------------------------------------------------

    def serve(self) -> None:
        """Start the stdio MCP server exposing the nine tools above. Blocks until the pipe
        closes. The ``mcp`` import is lazy so the rest of Canvas Getter and the tests do not need it.

        Written for MCP Python SDK 2.x, where handlers are passed to the ``Server`` constructor
        (``on_list_tools=``, ``on_call_tool=``); 1.x's ``@server.list_tools()`` decorators are
        gone (issue #129)."""
        import anyio  # bundled with the mcp SDK
        import jsonschema  # a dependency of the mcp SDK; 2.x no longer validates tool input
        import mcp.types as types
        from mcp.server import Server
        from mcp.server.stdio import stdio_server

        tools = self._tool_schemas(types)
        schemas = {t.name: t.input_schema for t in tools}
        dispatch = self._dispatch_table()

        def text_result(text: str, is_error: bool = False):  # type: ignore[no-untyped-def]
            return types.CallToolResult(content=[types.TextContent(type="text", text=text)],
                                        is_error=is_error)

        async def _list_tools(ctx, params):  # type: ignore[no-untyped-def]
            return types.ListToolsResult(tools=tools)

        async def _call_tool(ctx, params):  # type: ignore[no-untyped-def]
            # Errors come back as an is_error result the AI can read, as SDK 1.x did.
            handler = dispatch.get(params.name)
            if handler is None:
                return text_result(f"unknown tool: {params.name}", is_error=True)
            arguments = params.arguments or {}
            try:
                jsonschema.validate(instance=arguments, schema=schemas[params.name])
            except jsonschema.ValidationError as e:
                return text_result(f"Input validation error: {e.message}", is_error=True)
            try:
                result = handler(**arguments)
            except (PathOutsideArchive, FileNotFoundError, ValueError) as e:
                return text_result(f"refused: {e}")
            except Exception as e:  # noqa: BLE001 - report it to the AI, keep serving
                return text_result(str(e), is_error=True)
            text = result if isinstance(result, str) else json.dumps(result, indent=2, default=str)
            return text_result(text)

        server = Server(SLUG, on_list_tools=_list_tools, on_call_tool=_call_tool)

        async def _run() -> None:
            async with stdio_server() as (read, write):
                await server.run(read, write, server.create_initialization_options())

        anyio.run(_run)

    def _dispatch_table(self) -> dict:
        """Tool name -> the plain Python method that implements it."""
        return {
            "list_courses": self.list_courses,
            "list_assignments": self.list_assignments,
            "list_announcements": self.list_announcements,
            "search": self.search,
            "read_document": self.read_document,
            "course_materials": self.course_materials,
            "get_syllabus": self.get_syllabus,
            "list_files": self.list_files,
            "archive_status": self.archive_status,
        }

    @staticmethod
    def _tool_schemas(types) -> list:  # type: ignore[no-untyped-def]
        """The MCP tool list: name, one-line description and JSON input schema for each."""
        def tool(name: str, description: str, properties: dict, required: list[str] | None = None):
            return types.Tool(name=name, description=description,
                              input_schema={"type": "object", "properties": properties,
                                            "required": required or []})
        s = {"type": "string"}
        i = {"type": "integer"}
        return [
            tool("list_courses", "List every course in the archive.",
                 {"name": {**s, "description": "optional case-insensitive code filter"}}),
            tool("list_assignments", "List assignments, optionally by course and due window.",
                 {"course": {**s, "description": "optional course code"},
                  "due_within_days": {**i, "description": "only those due within N days from now"}}),
            tool("list_announcements", "List announcements, optionally for one course.",
                 {"course": {**s, "description": "optional course code"}}),
            tool("search", "Search the archive in plain language, by words and by meaning; "
                 "results are real passages that name their source and how they matched.",
                 {"query": s, "limit": i,
                  "exact": {"type": "boolean", "description": "exact words only (keyword search)"}},
                 ["query"]),
            tool("read_document", "Read one archived document by its archive-relative path.",
                 {"path": s}, ["path"]),
            tool("course_materials", "The modules of one course, in Canvas order.",
                 {"course": s}, ["course"]),
            tool("get_syllabus", "The syllabus of one course, if one was saved.",
                 {"course": s}, ["course"]),
            tool("list_files", "List saved files; optional status filter.",
                 {"status": {**s, "enum": ["saved", "blocked", "failed", "unreadable"]}}),
            tool("archive_status", "Last sync, counts, and what is missing (stated honestly).",
                 {}),
        ]


def main() -> int:
    """Entry point for the ``canvas-getter-mcp`` console script. Serves the user's archive over stdio:
    the folder chosen in setup (#132), read once at start. When that folder is gone it says so
    and stops, so the AI tool never reports an empty archive."""
    import sys

    from .user import User

    user = User()
    problem = user.folder_problem()
    if problem:
        print(problem, file=sys.stderr)  # stdout belongs to the MCP protocol
        return 1
    AiConnector(user.storage_path).serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
