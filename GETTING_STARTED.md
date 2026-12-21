# Getting started on Canvas Getter

**Just want to use Canvas Getter?** You don't need anything on this page. Follow the
[README](README.md): download the installer, click past the "unknown app" warning (the README
shows how on Windows, macOS and Linux), open the Canvas Getter shortcut, and the setup page in your
browser walks you through connecting Canvas, picking terms and your first sync. No terminal.

**This page is for working on Canvas Getter itself** (the team, and anyone who wants to build it).

Canvas Getter downloads your Canvas coursework to your own computer so you can search it and point
your own AI tool at it. It only reads from Canvas, and the app itself sends network requests
only to your school's Canvas (plus the search-by-meaning model, downloaded once during setup, and
any OCR model you ask for). What you let an AI tool read is sent to that AI's provider; that part
is your choice.

The code is a skeleton built from our UML diagrams. Every class in the class diagram has a
file, and every story has a spec and a test file waiting for it. A method that is not built yet
raises `NotImplementedError`, and its tests show as **skipped** until someone builds it.

## 1. Set up (10 minutes)

You need Python 3.11 or newer and Git.

```
git clone https://github.com/BradyZapf/CptS_322_BARD
cd CptS_322_BARD
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS / Linux
pip install -e ".[dev]"
pytest -rs
```

You should see a few tests passed and the rest skipped, each with the reason "not built yet".
That is the starting point: your job is to turn skips into passes. (On Windows a few extra tests
skip because they only apply to Linux and macOS; CI checks those.)

Search by meaning (S3-13) comes with Canvas Getter: `pip install -e ".[dev]"` installs fastembed,
and the model (about 67 MB) is downloaded by the web page's first-time setup right after
connecting, or with `canvas-getter semantic download`. There is no setting to turn it off. Tests
never download it.

Optional: OCR for scanned PDFs and images (S3-12), with the Xiaomi-OCR-0 model on your CPU. The
README's [Reading scanned files (OCR)](README.md#reading-scanned-files-ocr) section explains it
for students, including why the installed app cannot run it.
1. On Linux only, first: `pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu`
   (plain `pip install torch` on Linux pulls the NVIDIA build, about 2.5 GB more). Windows and
   macOS get the CPU build on their own.
2. `pip install -e ".[dev,ocr]"` (Python 3.11 to 3.13).
3. Download the model once: on the web page's Setup → Settings step (**Download**), or
   `canvas-getter ocr download`: it downloads the model (about 1.7 GB, into
   `~/.cache/huggingface`) and reads a test image to prove it works. A sync never downloads.
4. Turn it on (Setup → Settings, or `canvas-getter ocr on`): OCR on sync is off until you turn it
   on; installing it never turns it on. Not recommended on laptops: it is slow and keeps the CPU
   busy. To change it for one sync only: `canvas-getter sync --ocr` or
   `canvas-getter sync --no-ocr`. `canvas-getter ocr status` says which. The web page's Sync
   button follows the saved setting. A sync after turning it on reads the scans skipped while it
   was off, without downloading them again.

Reading a scan takes about 20 to 45 seconds a page and about 4.5 GB of memory. Without OCR, Canvas
Getter works as before: scans are reported as unreadable with how to turn OCR on (or, with OCR
off, that it is turned off and `canvas-getter ocr on` turns it on). Nothing installs OCR for you.
The tests that need the real model skip with the reason "real OCR model: not installed on this
computer" (CI always runs them).

Optional but recommended: install the GitHub CLI (`gh`) and run `gh auth login`. Then you and
your coding agent can read the issues from the terminal.

## 2. Pick your story

The work is tracked in **GitHub Issues**, and the Kanban board is **GitHub Projects**. They are
the only place that says who owns a story and what state it is in. No file in the repo does.

- Web: the repo's **Issues** tab, or the **Projects** tab for the board.
- Terminal: `gh issue list`, and `gh issue view <number>` for one story.

Assign yourself the issue you are taking. The issue links the story's spec folder.

## 3. Read the spec, then build

Everything about what to build is in `specs/features/<story>/` (the story IDs are in the issue
titles, like `S1-03`):

- `requirements.md`: the user story and acceptance criteria
- `plan.md`: which files the story touches and the steps
- `validation.md`: what "done" means

Then:

1. `git switch -c feature/s1-03-upcoming-work` (a branch per story, named after its spec folder).
2. Replace the `raise NotImplementedError(...)` lines in your methods with real code.
3. `pytest -k s1_03 -v` until your story's tests pass instead of skipping. Run plain `pytest`
   and `ruff check .` before you push.
4. Push, open a pull request, fill in the template, and write `Closes #<issue number>` in it.
   One teammate reviews before it merges. The board moves the card by itself.

If you change `models.py` (the shared types), do it in its own small pull request that the
whole team approves, because every other module imports from it.

If you add a `.feature` file or a test file, add a row for it in `docs/TraceabilityMatrix.md`.
CI fails until you do.

## 4. Using an AI coding agent

Start it with:

> Read AGENTS.md, then read the GitHub issue for story S1-03 and its spec folder in
> specs/features/. Tell me your plan before changing anything.

`CLAUDE.md` points Claude Code at `AGENTS.md`; other agents read `AGENTS.md` directly. Check the
agent's plan against `plan.md` before it starts writing, and note any AI use in the pull request.
The proof that something works is the `pytest` output, not the agent saying it is done.
Personal preferences go in `CLAUDE.local.md` or `AGENTS.local.md`, which are gitignored.

## 5. Find your way around

| You want | Look at |
|---|---|
| what Canvas Getter is, and the rules no change may break | `specs/constitution/mission.md` |
| the chosen tools and the folder layout | `specs/constitution/tech-stack.md` |
| the design | `docs/design/` (use case, class, collaboration, sequence diagrams) |
| a story's details | `specs/features/<story>/` |
| who owns a story, and its status | the GitHub issue and the board |
| the code | `code/backend/src/canvas_getter/` (one file per class) |
| a story's tests | `code/backend/tests/` |
| the expected behaviour in Gherkin | `features/` |
| which requirement is tested where | `docs/TraceabilityMatrix.md` |
| rules for AI coding agents | `AGENTS.md` |
