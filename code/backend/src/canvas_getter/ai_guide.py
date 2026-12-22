"""The guide file for the user's own AI tool (S2-15, #45): README-for-AI.md at the archive root.

This is not AGENTS.md. AGENTS.md is for agents working on this repo; this file is for whatever
AI tool the student points at their own archive. It says what the tool is, how the archive got
there, how it is laid out, what each file status means, and how to search or connect.

The text is fixed: it holds no token, no course names and no coursework, only how things work,
so a test can check it against fake data. The sync rewrites it only when the text changed, so an
unchanged guide keeps its timestamp.

The product and command names come from names.py, so renaming the product changes this guide too.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .models import OCR_HEADER, PAGES_NOT_READ, FileStatus
from .names import APP_NAME, SLUG
from .study import STUDY_STEPS

PRODUCT_NAME = APP_NAME
CLI = SLUG  # the command line
WEB_COMMAND = f"{SLUG}-web"  # the local web page
MCP_COMMAND = f"{SLUG}-mcp"  # the AI connector (stdio MCP)
GUIDE_NAME = "README-for-AI.md"
PROJECT_URL = "https://github.com/BradyZapf/CptS_322_BARD"  # install steps and source

# One plain explanation per FileStatus. A test fails if FileStatus gains a status not listed here.
STATUS_MEANINGS: dict[FileStatus, str] = {
    FileStatus.SAVED: "downloaded and in this folder.",
    FileStatus.BLOCKED: ("Canvas refused it (403) or could not find it (404). Usually the "
                         "instructor's choice, so this is normal, not an error. Nothing is on disk."),
    FileStatus.LOCKED: ("Canvas lists the file but gives no download link (for example, not yet "
                        "unlocked). Also the instructor's choice. Nothing is on disk."),
    FileStatus.FAILED: ("tried and kept failing (Canvas unreachable or a server error). The next "
                        "sync tries again. Nothing is on disk."),
    FileStatus.UNREADABLE: ("the original was saved, but its text could not be read (a scan "
                            "without OCR, a password-locked PDF, a damaged file), so it has no "
                            "`.md` copy and search cannot find what is inside."),
}

# The connector's tools, one line each. A test checks every tool AiConnector serves is named here.
CONNECTOR_TOOLS: dict[str, str] = {
    "list_courses": "every course in the archive",
    "list_assignments": "assignments, by course and due window",
    "list_announcements": "announcements, optionally for one course",
    "search": "search by words and by meaning; returns real passages with their source",
    "read_document": "read one file by its path inside this folder",
    "view_page": "see one page of a PDF, or an image, as a picture",
    "course_materials": "one course's modules, in Canvas order",
    "get_syllabus": "one course's syllabus, if one was saved",
    "study_overview": "one course at a glance for studying: past work, scores, what is next",
    "list_files": "saved files, with a `saved` or `unreadable` status",
    "archive_status": "last sync and counts, with a note on what the counts cannot show",
}


def guide_text() -> str:
    """The whole guide. Fixed text built from the constants above, never from coursework."""
    p, cli = PRODUCT_NAME, CLI
    partly = PAGES_NOT_READ.rstrip(": ")  # "pages not read"
    statuses = "\n".join(f"- `{s.value}`: {STATUS_MEANINGS[s]}" for s in FileStatus)
    study = "\n".join(f"- {step}" for step in STUDY_STEPS)
    tools = "\n".join(f"- `{name}`: {what}" for name, what in CONNECTOR_TOOLS.items())
    return f"""# README for AI tools

This folder is a {p} archive: a student's own Canvas coursework, saved on their computer. This
file tells an AI tool (a coding agent, a desktop AI app, anything that can read files) what is
here and how to use it. {p} writes this file after each sync; edits to it are replaced.

## What {p} is

{p} is an archive and search tool for one student's coursework. It is not an AI: it does not
answer questions or write text. It downloads what Canvas shows the student, keeps every
original, makes a plain-text copy of everything readable, and builds a search index. You (the
AI) do the reading and answering; {p} gives you the material and real passages to quote.

## How this archive got here

1. The student connected {p} to their own Canvas with an access token. The token is not in
   this folder. Never look for it or ask for it.
2. A sync read the student's courses from Canvas, read-only: {p} only sends GET requests and
   never changes anything in Canvas.
3. Each assignment, page, announcement, discussion and module was saved as a `.md` text file.
   Each file (PDF, slides, Word, images) was saved as the original, and a PDF, Word, PowerPoint,
   Excel, HTML, notebook, text or code file also gets a text copy beside it named after the whole original name (`slides-102.pdf` ->
   `slides-102.pdf.md`).
4. Scanned PDF pages and PNG/JPG images are read with OCR only when the student turned OCR on
   (`{cli} ocr download`); OCR runs on this computer. A text copy made with OCR starts with
   this line, so treat its words with care and check the original when a word matters:
   `{OCR_HEADER}`
5. Everything readable went into the search index (`index.db`). Search by meaning is always
   on: once its model is downloaded (setup does that by itself, or `{cli} semantic download`),
   the index also holds embeddings made on this computer, so a search can find passages that
   mean the same thing in other words.
6. Later syncs download only what is new or changed.

## Layout and names

```
README-for-AI.md          this file
index.db                  search index (SQLite); rebuilt from the files, never edit it
<course code>/
    assignments/          <title>-<id>.md  (title, due date, points, description)
    pages/                <title>-<id>.md
    announcements/        <title>-<id>.md  (title, posted date, message)
    discussions/          <title>-<id>.md  (the topic and its replies)
    modules/              <module name>-<id>.md
    grades.md             the grade Canvas shows, group weights, drop rules, every score
    grades.json           the same for a program (has a "version" number)
    files/                <name>-<id>.<ext>  and its text copy <name>-<id>.<ext>.md
    submissions/          <assignment title>-<file name>-<id>.<ext>  (the student's own hand-ins)
```

- A folder only exists if that course had something of that kind.
- `-<id>` is the Canvas id. It keeps two items with the same title apart, and it is how
  modules point at items.
- Characters that are not allowed in file names on Windows, macOS or Linux become `_`.
- Read the `.md` copies first; open an original when you need its layout or images, or when its
  text was read from a scan (see below).

## Scans, handwriting and pictures

Text read from a scan is often wrong, above all for handwriting and equations. Use it to find the
right page, then look at that page yourself before quoting or relying on it. In a text copy of a
PDF, a `[page N]` line comes before each page when the page numbers are known.

- With the connector: `view_page` shows one page as a picture. Each picture uses more of the
  student's limit than text, so open only the pages you need.
- Reading this folder directly: open the original PDF page (or image) beside the `.md` copy.
  A PDF with no `.md` copy is usually a scan with no text: open it the same way.

## When the student wants help studying

With the connector, call `study_overview` for the course first. Reading this folder directly, start
with the syllabus, the announcements and the course's `grades.md` if there is one. Then:

{study}

## Grades and feedback

`<course code>/grades.md` and `grades.json` hold what Canvas says about the student's grade. Each
assignment's `.md` ends with a `## Grade and feedback (private)` part when there are instructor
comments or a rubric. Use them when the student asks what to study: look for low scores, rubric
rows that lost points and what the comments say. Nothing there is predicted by {p}, and "final"
counts ungraded work as zero. Work not handed in through Canvas is never "missing".

## Modules

Each file in `modules/` is one Canvas module: its name, then its entries in Canvas order,
indented as in Canvas. An entry names its item by id, for example `- Week 1 slides (File 123)`
means the file saved as `files/<name>-123.<ext>`, and `(Assignment 456)` means
`assignments/<title>-456.md`. Match by id, not by title. Headings and outside links have no id.

## First-seen times

{p} records when it first saw each item: the `first_seen` table in `index.db`, keyed
`<course code>/<item type>/<id>` with a UTC time, for example `CS101/Assignment/456` or
`CS101/CourseFile/123`. This is not a Canvas date (an instructor can create a whole term on
one day); it is when the item was first seen by this archive, and it never changes. The coverage report uses it to list what is new since the last sync.

## Earlier copies

If you see a file named like `<name> (earlier <date>).<ext>`, it is an earlier version of a
file the instructor re-uploaded, kept beside the current one. The plain name is the current
version. Say which version you are quoting. (Not every archive has these.)

## File statuses

Every file Canvas lists gets one of these statuses after a sync:

{statuses}

Only `saved` and `unreadable` files are on disk. A `blocked`, `locked` or `failed` file is
missing from this folder, so "not in the folder" means "unknown", never "does not exist". A
module entry whose id matches no file in the course folder is usually one of these, or a part
the student chose not to download in setup. A `saved` PDF can
still be partly read: some scanned pages had no OCR, and the coverage report says
"<n> of <m> {partly}" for it.

## The coverage report

After each sync {p} shows the student a coverage report (at the end of `{cli} sync`, and on
the web page after a sync there): what is new since the last sync, one row per course with each
part (files, modules, assignments, pages, announcements) marked ok, empty, blocked, error or
n/a (not recorded yet), and what was not saved and why. Blocked is normal: it means the
instructor switched that part off. A blocked Files tab does not mean the course has no files;
many are still saved through modules, pages and links, and the report says how many.

The report is not saved in this folder, so you cannot read it here. If what is missing
matters, ask the student for the report from their last sync.

## Searching

- Read the folder directly: it is plain text, so grep or any file tool works.
- With the Python version of {p}, `{cli} search "late policy"` searches by words and by meaning (once its model is downloaded) and
  prints real passages, each naming its course and item. `--exact` matches exact words only;
  `--meaning` searches by meaning only. Quote what it returns; do not invent passages.
  The installed app has no `{cli}` command: read the files directly.

## Connecting an AI app ({MCP_COMMAND})

{p} has a read-only connector for AI apps that speak MCP (the Model Context Protocol). The app
starts `{MCP_COMMAND}` itself and talks to it over a pipe; no network port is opened and no
token is involved. In the installed app, {p}'s "Use it with AI" page has the settings to copy, with the right path
already in them. With the Python version, add this to the AI app's MCP settings. It
reads the folder chosen in setup. If {p} is installed in a
virtual environment, the app will not find `{MCP_COMMAND}` by name: put its full path in
`"command"` (`which {MCP_COMMAND}` on macOS and Linux, `where {MCP_COMMAND}` on Windows).

```json
{{
  "mcpServers": {{
    "{CLI}": {{
      "command": "{MCP_COMMAND}"
    }}
  }}
}}
```

Its tools, all read-only:

{tools}

## What is shared, and with whom

The {p} app's only network requests go to the student's own Canvas (read-only), plus the OCR
and search-by-meaning model downloads that the student asks for or that setup does. It sends
nothing anywhere else. Anything an AI tool reads from this folder, from `{cli} search` or
through `{MCP_COMMAND}` is sent to that AI's provider, under the provider's terms. Letting an AI
read the archive is the student's choice.

## Setting it up yourself

1. Install {p} (the steps are in the README at {PROJECT_URL}), then run
   `{cli} connect` with your Canvas address and an access token (Canvas: Account >
   Settings > New Access Token).
2. `{cli} setup` to choose which courses (from any term) and which parts to download.
3. `{cli} sync` to download. `{cli} schedule daily` (or `weekly`) syncs
   automatically.
4. `{WEB_COMMAND}` opens the local web page to browse, search, sync and set up without a
   terminal.
5. `{cli} semantic download` if setup has not already fetched the search-by-meaning model;
   optional: `{cli} ocr download` (scans).
6. Point your AI tool at this folder, or add `{MCP_COMMAND}` as above.
"""


def write_guide(archive: str | os.PathLike) -> bool:
    """Write the guide at the archive root if it is missing or differs. True if it wrote.

    Written to a temp file in the same folder and swapped in, so a failed write keeps the old
    guide and leaves no temp file behind."""
    path = Path(archive) / GUIDE_NAME
    text = guide_text()
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass  # missing or unreadable: write it
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".guide-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True
