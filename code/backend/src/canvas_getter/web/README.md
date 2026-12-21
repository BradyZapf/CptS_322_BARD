# The web page

`canvas_getter.web` is a local Flask web page that lets you browse and search your Canvas Getter
archive in a browser. Browsing reads only the archive folder. Setup and sync, on your own
computer, also talk to Canvas.

## Setup

### Prerequisites

- Python 3.11 or newer
- A Canvas Getter archive (created by running `python -m canvas_getter sync` at least once)

### Install

From the repository root:

```bash
pip install -e ".[dev]"
```

This installs the `canvas-getter` package, which includes this page, and Flask.

### Layout

Everything is in `code/backend/src/canvas_getter/web/`:

| Path | What it is |
|---|---|
| `__main__.py` | The `canvas-getter-web` command |
| `launcher.py` | `canvas-getter-launch`, what the desktop shortcut runs |
| `server.py` | The Flask server and its routes |
| `archive.py`, `browse.py`, `modules.py`, `export.py` | Read the archive for the pages |
| `setup_job.py`, `sync_job.py`, `extras.py` | Background work: course scan, sync, model downloads |
| `templates/`, `static/` | The HTML pages, and their CSS and JavaScript |

The tests are in `code/backend/tests/`.

## Running

After you have synced at least once (so the archive exists), start the web page:

```bash
canvas-getter-web
```

Or, without installing the entry point:

```bash
python -m canvas_getter.web
```

The server prints a URL like:

```
Canvas Getter web page: http://127.0.0.1:5000/7cfb9dff.../
Press Ctrl-C to stop.
```

Copy that URL into your browser. The long hex token in the path is a per-session
secret — a new one is generated every time the server starts, and requests without it
are refused. The server binds to `127.0.0.1` only, so it is not reachable from the
network.

### What you can do

- **Course list** — the home page lists every course folder in your archive
- **Browse a course** — click a course to see its items grouped by module
- **Read an item** — click an assignment, page, or announcement to read its text
- **Open a file** — PDFs and images open in the browser; other file types download
- **Search** — type in the search box on any page to search across your entire archive

## Testing

From the repository root:

```bash
pytest code/backend/tests/test_s2_b_web_page.py -v
pytest code/backend/tests/test_s2_09_web_security.py -v
```

Or run the full suite:

```bash
pytest
```

Tests use Flask's test client — no browser or network access is needed.
