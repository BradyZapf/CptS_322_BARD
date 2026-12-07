# BARD — your Canvas coursework, on your computer

BARD downloads a student's Canvas coursework to their own computer so they can search it,
see what is due, and point their own AI tool at it. Everything stays on the user's machine,
and BARD only reads from Canvas; it never writes to it.

New here? See [GETTING_STARTED.md](GETTING_STARTED.md).

## What it does

- Downloads assignments, pages, announcements, discussions, files and submissions from
  Canvas, read-only, into a local archive.
- Reads scanned PDFs and images of text with on-device OCR, so handwriting and scans are
  searchable too.
- A local web page to browse courses, see what is due next, check sync coverage, and search
  by keyword or by meaning.
- An MCP server so an AI app or agent can search and read your coursework on your behalf, and
  an export for pasting a course into a browser AI.

## Why

Canvas holds a lot (assignments, due dates, announcements, files) but makes it hard to act on
quickly. Students juggling several courses lose track of what is due or where a file is. BARD
pulls it all local, makes it searchable, and lets an AI tool work from it, without any of it
leaving the student's machine.

## How it works

BARD uses the Canvas API (read-only) to download coursework, saves each item as text plus the
original file, and builds a search index (keyword and semantic). A local web page and an MCP
server both read that archive. See
[docs/Reports/02_Design.md](docs/Reports/02_Design.md) for the architecture.

## Who it is for

- **Any student:** download your coursework and search it locally.
- **With a browser AI:** export a course and paste it in.
- **With an AI app or agent:** point it at the MCP server to search and read your coursework.

## Demo

A guided, press-Enter walkthrough runs the whole flow on made-up data (no real token, no
network): connect, set up courses, sync with live progress, browse, search by meaning, and the
MCP server answering a tool call.

```bash
# from a clone with the dev + ocr extras installed (see Setup)
python demo/demo.sh          # or: see demo/README.md
```

## Setup

You need Python 3.11–3.13 and Git. Full steps are in
[GETTING_STARTED.md](GETTING_STARTED.md).

```bash
git clone https://github.com/BradyZapf/CptS_322_BARD
cd CptS_322_BARD
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # add ,ocr for scanned-document OCR: ".[dev,ocr]"
```

Then connect and sync:

```bash
bard connect                     # paste your Canvas URL and a read-only token
bard setup                       # choose courses and content (optional; defaults to all active)
bard sync                        # download your coursework
bard-web                         # open the local web page
```

## Team

- Ryan Brenner — `scope` / setup, scheduling, OCR backend
- Brady Zapf — semantic search, project lead
- Aiden Boyer — local web page and move-off-the-CLI
- Michael (Drew) Ramsay — OCR engine and sync pipeline

## Repository structure

See [CONTRIBUTING.md](CONTRIBUTING.md) for how we work, `code/` for the backend and frontend,
and `docs/` for requirements, design, meeting notes and project-management artifacts.

## License

BARD is released under the MIT License. See [LICENSE](LICENSE).
