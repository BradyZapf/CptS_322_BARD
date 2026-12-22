# Design

## 1. Architecture Overview

Canvas Getter is one Python package that runs on the student's computer. A sync reads Canvas and writes an archive folder. Everything else reads that folder.

```mermaid
flowchart LR
    canvas["Canvas (school)"]
    subgraph computer["Student's computer"]
        cli["Command line"]
        web["Web page"]
        sync["SyncCoursework"]
        conn["CanvasConnection"]
        archive[("Archive folder")]
        mcp["AiConnector"]
        ai["Student's own AI app"]
    end
    cli --> sync
    web --> sync
    sync --> conn
    conn -->|"GET only"| canvas
    sync -->|"writes"| archive
    cli -->|"search, due"| archive
    web -->|"browse, search, export"| archive
    ai -->|"stdio MCP"| mcp
    mcp -->|"reads"| archive
```

How a sync runs:

1. Check the token with Canvas. A rejected token stops the sync before any coursework is saved.
2. List the courses, then apply the choices saved in setup.
3. For each course, read its items, save each one, and add its text to the search index. Unchanged files are not downloaded again.
4. Finish any OCR, update the search-by-meaning index, and write `README-for-AI.md`.
5. Show the coverage report.

Course lists and downloads share up to four worker threads. Coursework is written to disk on one thread, so the order stays the same.

### UML diagrams

These four diagrams show the original design. The code has grown since, so none of them matches it fully. Where they differ, the code is right.

| Diagram | What no longer matches |
|---------|------------------------|
| [Use case](../design/usecase.png) | Uses the old name, BARD. Leaves out search by meaning (FR-11), setup and automatic sync. Names one AI app, but the connector is not tied to one |
| [Class](../design/class.png) | Leaves out `Discussion`, `Module`, `VectorIndex`, `Embedder`, `OcrReader`, `SyncChoices` and `WebServer`. `AiConnector` shows three methods; the code has nine tools |
| [Sequence](../design/sequence.png) | `CanvasConnection` creates the courses and items, not `SyncCoursework`. Leaves out setup choices, submissions, discussions, indexing, OCR, search by meaning and the guide file. The caller asks for the summary, not `SyncCoursework` |
| [Collaboration](../design/collab.png) | Same gaps as the sequence diagram. Also shows Canvas calling `CanvasConnection`; in the code every call goes the other way |

## 2. Components

All modules are in [`code/backend/src/canvas_getter/`](../../code/backend/src/canvas_getter).

| Component | Module | Responsibility |
|-----------|--------|----------------|
| `CanvasConnection` | `canvas_connection.py` | The only class that talks to Canvas. Retries, slows down when the quota is low, and turns errors into plain reasons |
| `SyncCoursework` | `sync.py`, `sync_progress.py` | Runs one sync from start to finish |
| `SyncReport`, coverage report | `sync_report.py`, `coverage_report.py` | What was saved, what was missed and why |
| `User` | `user.py`, `archive_folder.py`, `last_sync.py` | The saved token, settings and folder choice; upcoming work; erase |
| Entities | `models.py` | The shared data types, and text from PDF and Word files |
| `SearchIndex` | `search_index.py` | Keyword search, merged with search by meaning |
| `VectorIndex` | `semantic.py` | Search by meaning: passages, the model and the vectors |
| `OcrReader` | `ocr.py` | Reads scanned pages and images. Optional |
| `Exporter` | `exporter.py`, `web/export.py` | Turns selected items into one Markdown document, split into parts when too large |
| `AiConnector` | `ai_connector.py` | Read-only MCP tools over the archive |
| Guide file | `ai_guide.py` | Writes `README-for-AI.md` into the archive |
| Setup and schedule | `setup.py`, `schedule.py` | Course choices, size estimates and automatic sync |
| Command line | `cli.py` | The commands, and `run_sync`, which the web page also uses |
| `WebServer` | `web/server.py`, `web/browse.py`, `web/archive.py`, `web/modules.py` | The local web page |
| Background jobs | `web/sync_job.py`, `web/setup_job.py`, `web/extras.py` | Syncs, course scans and model downloads started from the page |
| Launcher | `web/launcher.py` | What the desktop shortcut runs: starts the page and opens the browser |

## 3. Data Model

The entities are in `models.py`.

- A `Course` has many `CourseItem` objects. `CourseItem` is abstract and has six kinds: `Assignment`, `Announcement`, `Page`, `Discussion`, `Module` and `CourseFile`.
- An `Assignment` has at most one `Submission`, the student's own. A `Submission` can have attached `CourseFile` objects.
- A `Discussion` holds `DiscussionReply` objects, which can hold more replies.
- A `Module` holds `ModuleItem` entries in Canvas order. An entry points at its item by id. Headings and links have no id.
- A `Passage` is one search result. It quotes one item and names its course and title.

Every item has an id, a title, a course code, a path in the archive and the time it was first seen. Dates are stored in UTC. Due dates are shown in the computer's timezone.

A `CourseFile` also has a status: `saved`, `blocked`, `locked`, `failed` or `unreadable`. Blocked and locked are the instructor's choice, so the report counts them as normal.

### On disk

The archive is `~/Canvas Getter` unless the student picks another folder.

```text
Canvas Getter/
  <course code>/
    assignments/  announcements/  pages/  discussions/  modules/    one .md per item
    files/          originals, with a .md copy when the text could be read
    submissions/    the student's own handed-in files
  index.db
  README-for-AI.md
```

`index.db` is one SQLite file with these tables:

| Table | Holds |
|-------|-------|
| `docs` | The text of each item, for keyword search |
| `vec_info`, `vec_items`, `vec_passages` | The passages and vectors for search by meaning |
| `first_seen` | When each item was first saved |
| `ocr_tried`, `pages_not_read` | Files OCR could not read, and PDFs with unread pages |
| `done_courses` | Past-term courses already downloaded in full |

The token, sync choices and folder choice are kept outside the archive, in `~/.canvas-getter`. On Linux and macOS, both folders are set so only the user's account can read them. On Windows, they rely on the user profile being private.

## 4. Interfaces / APIs

**Canvas.** `CanvasConnection` calls the Canvas API with the student's token. Its main methods are `verify_token`, `get_courses`, `get_course_items`, `fetch_file` and `get_own_submission`. Refusals and failures become `TokenRejected`, `NotAvailable` or `CanvasUnreachable`.

**Commands.** `pyproject.toml` defines four. They come with the Python version. The installed app has one program, which works like the launcher.

| Command | What it does |
|---------|--------------|
| `canvas-getter` | `connect`, `disconnect`, `setup`, `sync`, `schedule`, `due`, `search`, `semantic`, `ocr`, `erase` |
| `canvas-getter-launch` | Starts the web page if needed and opens it in the browser |
| `canvas-getter-web` | Runs the web page server |
| `canvas-getter-mcp` | Runs the AI connector |

**Web page.** Flask on `127.0.0.1`.

- Every address starts with a secret. The launcher keeps the same one between launches, so a bookmark works while the page is running.
- Pages use GET. Actions such as sync, connect and erase use POST and need a form token that is new each time the server starts.
- The public demo listens on the network, shows made-up data only, and has no actions.

**AI connector.** MCP over stdin and stdout, with no network port. It has eleven read-only tools: `list_courses`, `list_assignments`, `list_announcements`, `search`, `read_document`, `view_page`, `course_materials`, `get_syllabus`, `study_overview`, `list_files` and `archive_status`. Paths outside the archive are refused.

**Between modules.** The search index and the exporter call `CourseItem.to_text()`, so they work on every kind of item. The command line, web page and connector all search through `SearchIndex.search()`.

## 5. Technology Stack

The [tech stack](../../specs/constitution/tech-stack.md) says how to change a choice.

| Area | Choice |
|------|--------|
| Language | Python 3.11 or newer |
| Canvas API | `canvasapi` and `requests` |
| Storage and keyword search | SQLite with FTS5 |
| Search by meaning | `fastembed` (ONNX Runtime) with `BAAI/bge-small-en-v1.5` |
| Text from files | `pypdf` and `python-docx` |
| OCR (optional) | Xiaomi-OCR-0 with `transformers` and PyTorch. Not in the installers |
| Web page | Flask with plain HTML, CSS and JavaScript |
| AI connector | MCP Python SDK 2.x |
| Tests | `pytest` and `responses`, on Windows, macOS and Linux in CI |
| Lint | `ruff` |
| Installers | PyInstaller, and Inno Setup on Windows |

The `features/` files describe behaviour but are not run as tests yet.

## 6. Design Decisions & Trade-offs
* Canvas Getter only reads from Canvas: every call is a GET, and the token stays inside `CanvasConnection` (NFR-01, S2-02)
* A part of a course the instructor switched off, such as a hidden Files tab, is reported as blocked, not as an error (S2-03, FR-04)
* Files and pages are still found through modules and `/files/<id>` links in assignment, page, announcement and syllabus text (S2-02, FR-03)
* Search by meaning (S3-13, FR-11) is always included and always on (#132): fastembed, a main dependency bundled in the installer, runs `BAAI/bge-small-en-v1.5` (384 numbers per passage, about 67 MB, MIT licence) with ONNX Runtime and no PyTorch. The model is downloaded once into `~/.canvas-getter/models`, by the web page's first-time setup right after connecting (in the background) or by `canvas-getter semantic download`; a sync or a search loads it from disk only. Items are split into passages of at most 1,000 characters at headings and sentence ends, and their vectors are kept in `index.db` beside the keyword index, so there is one file to rebuild or erase. Search compares the query with every passage (an archive is a few thousand passages, about 0.1 s), keeps only passages above a similarity floor so unanswerable questions still get nothing, and merges the meaning ranking with the keyword ranking by reciprocal rank fusion, with items holding the exact query first. Without fastembed or the model, search is keyword only and says why. Alternatives set aside: sentence-transformers (needs PyTorch, hundreds of MB more), sqlite-vec and vector databases (one more native dependency for no gain at this size)
* A saved token is replaced only after Canvas accepts the new one, so a failed `connect --replace` keeps the old one, and `disconnect` removes the token and never the archive (S2-17, FR-01)
* When Canvas stops accepting the token partway through a sync, the sync stops with one message saying how to put in a new token, and keeps what it already saved (S2-17, FR-01)
* A link is followed only when it is relative or on the same Canvas, so a link to another site never makes Canvas Getter ask for an unrelated file (FR-03)
* A file counts as missing only if Canvas still links it today, so a page the instructor edited to point at a new copy leaves no gap (S2-03, FR-04)
* When an instructor re-uploads a file, the next sync overwrites the old copy with the new one. Keeping earlier versions (S2-19) is not in the code. A failed download leaves the old copy untouched (FR-03)
* A sync with no term set, and no courses picked in setup, pulls every active enrollment, including non-class hub courses such as the advising and resource hubs, because they hold things a student uses (FR-02)
* The user's own submission files and text from PDF and Word files are separate stories, not part of the Part A sync (S2-12, S2-10). Discussions are a separate story too (S73). A sync now covers all of them unless setup turns a part off
* **OCR engine (S3-12, team decision 2026-12-06):** scanned PDFs and images of text are read by **Xiaomi-OCR-0**, a small open vision model (0.9B parameters, Apache-2.0) run on the CPU with `transformers`. Most scans students need read are handwritten, and in the round-2 bake-off on 172 handwritten pages it read 87.5% of words, against 59% for RapidOCR and about 10% for Tesseract (which, side by side, were the 2026-11-30 choice). Accurate over fast: about 20 to 45 s a page and about 4.5 GB of memory while reading. It comes as an optional `pip install .[ocr]` extra (`torch`, `torchvision`, `transformers`, `pillow`, `pypdfium2`; on Linux torch from PyTorch's CPU index), plus a one-time model download of about 1.7 GB by `canvas-getter ocr download`. A sync only loads the model from the local cache, at a pinned revision, and never downloads (rule 6). Limits: 50 pages and 1800 s per file; a scan OCR could not read is remembered in `index.db` so it is not retried on every sync. Without OCR installed, Canvas Getter works exactly as before. Since #130, OCR on sync is off until the user turns it on (`canvas-getter ocr on`, saved with the sync choices; not recommended on laptops, as it is slow and CPU-heavy; `canvas-getter sync --ocr` / `--no-ocr` for one sync), and a later sync with it on reads the scans skipped before. Full results: `specs/features/S3-12-ocr/bakeoff-2/notes.md` (FR-06, NFR-07)
