# S2-E Read-only stdio MCP connector: requirements

**Covers:** FR-09

**Issue:** #75

**User story.** As a student running my own desktop AI app, I want it to read my Canvas Getter
archive directly over a pipe so that I do not have to paste anything myself, and I want it to be
unable to change anything in Canvas or on disk.

**Gherkin:** `features/my_own_ai_tool_reading_the_archive.feature`.

## What it is

A read-only stdio MCP server. The user's own AI app starts Canvas Getter itself and talks to it
over a pipe (stdin/stdout). No network port is opened, so there is no token on this path (NFR-05
is about the web page only). Every tool reads what is already in the archive folder; none writes
anything, and none talks to Canvas.

Built on the official MCP Python SDK (the `mcp` package), version 2.x (`mcp>=2,<3`; 2.0 is the
first release with the constructor handlers `serve()` uses, issue #129). The new dependency is
approved with this pull request (tech-stack.md lists it already). The connector works without the #45 guide
file and uses it once #45 lands; it does not wait on #45.

## The eleven tools (all read-only)

- `list_courses` — every course in the archive. Optional `name` filter (case-insensitive
  substring over the course code).
- `list_assignments` — assignments across the archive. Optional `course` filter (course code)
  and optional `due_within_days` ("due in the next N days", from now).
- `list_announcements` — announcements across the archive. Optional `course` filter.
- `search` — the same FTS5 search the CLI and web page use (`SearchIndex.search`), each result
  naming its source. Empty list when nothing matches; never pad with unrelated passages.
- `read_document` — the text of one archived document named by its archive-relative path. A
  path outside the archive, or one containing `..`, is refused.
- `view_page`: one page of a saved PDF (`path`, `page` from 1), or a saved PNG/JPG (`page`
  ignored), as an MCP image the AI reads itself. Long side about 1500 pixels, under about 1 MB as
  sent (JPEG, or PNG when smaller). Text read from a scan is for finding the page; this is for
  reading it.
- `course_materials` — the modules of one course in Canvas order (as `Module.to_text` saved
  them), so the AI sees the course the way the student does.
- `get_syllabus` — the syllabus of one course (saved as a page titled "Syllabus"), or a plain
  "no syllabus saved" message.
- `list_files` — the files in the archive. Optional `status` filter: `saved`, `blocked`,
  `failed`, `unreadable`. Only statuses that can be told from disk are reported; see the
  honest-reporting note below.
- `study_overview` — for an AI asked to help study: one course's past work with scores, lowest
  scores, what is coming up, items whose title suggests an exam, and generic steps for using them.
  It gathers saved data only; it writes no questions, notes or advice of its own (mission rule 4).
- `archive_status` — last sync (the newest file time in the archive), course/item/file counts,
  and what is missing, stated honestly.

## Acceptance criteria

- Each of the eleven tools returns correct data read from the archive folder.
- Every tool refuses hidden files and folders (a name starting with `.`), asked for directly or
  through a link.
- `view_page` keeps the same path rule. A page that does not exist (saying how many there are),
  a locked or damaged PDF, a broken or too large image and another file type each give a plain
  error. One page per call; huge pages and images cannot exhaust memory.
- Search results and documents from a file read with OCR say it was read from a scan, may have
  mistakes and should be opened with `view_page`, and give the page number when it is known from
  a `[page N]` line (never guessed). Other files get no such note.
- `read_document` never returns the raw bytes of a PDF or other binary file. With no text copy,
  it (and `list_files`, for a PDF) says it is usually a scan and that `view_page` can open it.
- `read_document` refuses any path outside the archive (plain `..`, encoded `..`, an absolute
  path, a symlink target) and returns no content for it.
- No tool writes, creates or deletes anything: a test runs every tool and asserts the archive
  tree is byte-for-byte unchanged, and the connector opens no file for writing.
- No tool imports or calls `CanvasConnection`: the connector only reads local files and the
  index.
- `search` returns the same passages as `SearchIndex.search`, empty when nothing matches.
- `list_assignments` with `due_within_days=N` returns only assignments due within N days from
  now, soonest first.
- `archive_status` reports "unknown", not "zero", for anything disk cannot prove (honest
  reporting, mission rule 8).
- The tool methods are plain Python, tested without the MCP SDK installed. `serve()` wires them
  to an `mcp.server.Server` over stdio; importing `mcp` is lazy so the rest of Canvas Getter and the
  tests do not need it.
- The server is tested end to end (issue #129): a test starts the real server as a subprocess
  over stdio, the way an AI app starts it, against a hand-written archive, completes the MCP
  `initialize` handshake, sees all eleven tools in `tools/list`, and gets real archive data back
  from a `tools/call`. Refusals, an unknown tool and bad arguments come back as readable
  results and the server keeps serving. If `serve()` breaks (for example an SDK upgrade
  changes its API) the server dies or never answers, and the test fails.

## Honest reporting (mission rule 8)

The archive on disk does not record every file's final status. `list_files` and
`archive_status` report only what disk proves:

- A file present under a course's `files/` folder was `saved`.
- A PDF, Word, slides, sheet, HTML or notebook file with no `.md` sidecar beside it is reported `unreadable` (its text could
  not be extracted at sync time).
- `blocked` and `failed` files leave nothing on disk, so they cannot be listed from disk alone;
  the tools say this plainly rather than reporting zero. A future sync-manifest (its own story)
  would let them be listed.

## Depends on / provides

- Reads: the archive folder written by the sync
  (`<course>/{assignments,pages,announcements,modules,files}/`), and `index.db` via
  `SearchIndex`. Reuses `canvas_getter.web.archive.read_course` and
  `canvas_getter.web.modules.parse_module_md` for reading the archive, and `canvas_getter.models`
  / `canvas_getter.search_index` for types and search. `view_page` uses `pypdfium2` and `Pillow`,
  imported only when it is called. The OCR header (`split_ocr_header`) and `[page N]` lines come
  from S3-12.
- Provides: the `AiConnector` class and a `canvas-getter-mcp` console entry point.
- Changes `models.py`: none.
