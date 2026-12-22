# S3-12 OCR for scanned PDFs and images of text: requirements

**Covers:** FR-06, FR-04, NFR-02, NFR-07

**User story.** As a student whose instructor posts scanned handouts and slides, I want the text
pulled out of scanned PDFs (and images of text) on my own computer, so that search, export and
my AI tool can find what is in them, instead of them being "unreadable".

**What it will mostly read:** handwriting. Most of the scanned text students need read is
handwritten (team, 2026-12-05), so engines are judged on handwriting first. See
`bakeoff-2/notes.md`.

**Issue:** #79. **Gherkin:** `features/reading_scanned_files.feature` (new; wording to be agreed by
the team, AGENTS.md section 3).

**Engine choice:** decided by the team on 2026-12-06: one engine, the Xiaomi-OCR-0 model run on
the CPU. Accurate over fast: it read 87.5% of handwritten
words in the round-2 bake-off, against 59% for RapidOCR. This replaces the 2026-11-30 choice
(Tesseract and RapidOCR side by side). See `bakeoff-2/notes.md`, `notes.md` and
`docs/Reports/02_Design.md`. Since #130 (2026-12-20) OCR on sync is off unless the user turns it
on (S3-12f); it was on by default once installed before.

**Depends on:** S2-10 (the .md copy beside the original), S2-11 (the unreadable check, which
this hooks into), S2-16 (FakeCanvas). **Provides:** OCR text in the .md copies and the search
index, which S3-07 export, S3-08 MCP and S3-13 semantic search read like any other .md.

## Rules (from the mission)

- OCR runs on the user's computer only. No cloud OCR service: Canvas Getter sends nothing anywhere
  (rule 2), and no network call during a sync or a search (rule 6, NFR-02).
- OCR reads text that is already on the page. It writes nothing of its own, so it fits rule 4
  ("Canvas Getter does not answer questions or write text"). The model can misread a word as another
  real word, so every OCR .md keeps the line saying it may contain mistakes (team, 2026-12-06).
- The model is downloaded once, only by `canvas-getter ocr download`, never during a sync or a
  search (rule 6). The model's revision is pinned in `ocr.py`.
- OCR is optional to install: `pip install .[ocr]`, then `canvas-getter ocr download`. Without them,
  Canvas Getter works exactly as today. Nothing installs or downloads OCR on its own (#130).
- Tests use hand-made scans only, never real coursework (rule 7).

## S3-12a Choose the OCR engine (spike)

### Acceptance criteria

- The engines compared, how they were measured, and the results are written in `notes.md`
- The chosen engines, their pip install size and install steps on Windows, macOS and Linux are
  written in `docs/Reports/02_Design.md` (the full numbers are in `notes.md`)
- The team approves the new dependencies before they are added (AGENTS.md section 4)
- The dependencies are an optional extra in `pyproject.toml` (`[ocr]`), not required ones
- `specs/constitution/roadmap.md` moves OCR out of the Icebox

## S3-12b OCR scanned PDFs into the .md copy and the search index

### Acceptance criteria

- Each page with no text layer is read by the Xiaomi-OCR-0 model. A sync loads it from the
  local cache only and never downloads it (rule 6)
- The model is loaded only when the first scan of a sync needs it, so a sync with no scans never
  loads it; if loading fails, the sync tries once, not once per file
- A page the model cannot finish within the time left is never saved half-read: the file gets
  the time-limit reason
- A PDF page drawn for OCR is at most 3000 pixels on its long side, so a poster-sized page
  cannot use gigabytes of memory
- A PDF with no text layer is OCR'd when OCR is turned on (S3-12f) and an engine is available: its text goes in the .md copy
  beside the original (same name as S2-10, `<name>.pdf.md`) and into the search index, so a
  phrase that is only in the scan is found by search
- The .md starts with one line saying the text was read from a scan with OCR and may contain
  mistakes
- The file's status is `saved` and its reason says it was read with OCR, so the report stays
  honest about where the text came from (rule 8)
- The original is always kept
- A password-locked or damaged PDF stays `unreadable` with its S2-11 reason; OCR is never tried
  on it
- A PDF with some text pages and some scanned pages keeps the text pages as they are and OCRs
  only the pages with no text
- A scan where OCR finds no real text (a scanned figure, a blank page) stays `unreadable` with a
  reason such as "no text found, even with OCR", and gets no .md. "Real text" uses the same
  minimum letter count as images (S3-12d), so a few stray marks never count as a read file
- In a PDF that has typed pages, pages with no text layer where OCR finds no real text (a blank
  page, a figure) are not missing: the file is saved with no "pages not read" note, and those
  pages are not OCR'd again on later syncs
- Erase removes the OCR .md copies (they are ordinary .md copies, so this needs a test, not new
  code)
- Deleting the OCR call in the sync makes a test fail (AGENTS.md wiring rule)

## S3-12c OCR is optional, does not redo work, and cannot stall the sync

### Acceptance criteria

- With no engine passed in (the default), the sync behaves exactly as S2-11: a scan is
  `unreadable` with the reason "no text found, probably a scan", word for word, so every
  existing S2-11 test passes unchanged
- When OCR is turned on (S3-12f) but not installed, or the model is not downloaded, a scan's
  reason is the S2-11 reason followed by how to turn OCR on ("no text found, probably a scan; OCR
  is not installed, see `pip install ".[ocr]"`, then `canvas-getter ocr download`", or "...; the
  OCR model is not downloaded yet, run `canvas-getter ocr download` once"). Finding OCR loads
  nothing: it checks the packages import and the model is on disk
- `canvas-getter ocr download` downloads the model, then reads a drawn check image with it, and
  says in plain words if either step fails
- On a later sync, an unchanged scan that already has an OCR .md is not OCR'd again, keeps its
  `saved` status and OCR reason, and its .md is not rewritten (same idea as S2-10, NFR-03)
- An unchanged scan that OCR already tried and could not read (no real text, over a limit, an
  engine error) is not OCR'd again either: it keeps its `unreadable` status and reason, so one
  bad file never adds its OCR time to every sync
- A scan saved before OCR was installed is OCR'd once on the first sync after OCR is turned on,
  even though the file is unchanged, and is then added to the search index
- A per-file page limit (50) and time limit (1800 s): a file over either is `unreadable` with a
  reason that names the limit, and the sync goes on to the next file
- An engine error on one file makes that file `unreadable` with a plain-words reason and does
  not stop the sync
- OCR does not hold up the rest of the sync (#117): a scan is read in the background while
  the sync goes on with the next files and courses. The sync waits for the scans still being
  read before it updates search by meaning and shows the report, so the report is complete.
  Ctrl+C or a crash does not wait for a page to finish
- A scan's pages are read a few at a time in one model call (#117), which is faster on the CPU;
  each page's text is the same as reading it on its own, and the page and time limits still
  apply to the whole file
- The live sync progress shows a line when a file is handed to OCR, since it is slow, and a
  line with how each scan came out once it is read
- The coverage report lists every file that could not be OCR'd, with its reason

## S3-12d OCR images of text (png, jpg). In Sprint 3 (team decision, 2026-11-30)

### Acceptance criteria

- A png or jpg in which OCR finds real text gets a .md copy and is searchable
- An image with no real text (a diagram, a photo) gets no .md and keeps exactly the status it
  has today: never `unreadable`. "Real text" means more than a minimum number of letters, set in
  `plan.md`, so a few stray marks don't produce a junk .md
- The same rules as for PDFs: optional, not OCR'd again when unchanged, the per-file limit, and
  erase removes the .md

## S3-12e Test fixtures, a fake engine, and CI that runs the real engine

### Acceptance criteria

- A fake OCR engine in `tests/fakes.py`: always gives the same output for the same input, counts
  its calls, and can be told to fail. Most tests use it, with the existing `scanned_pdf()`
  fixture, so they need no OCR install
- Scans with known text are made by the test code (Pillow's built-in font, so they build the
  same on all three systems); no image or PDF of real coursework is committed
- Tests that need the real model skip with a clear reason when it is not installed (the reason
  is on conftest.py's skip allowlist)
- CI installs OCR and the model on all three systems, and the real-model tests run and pass on
  each; there a missing model fails them (`CANVAS_GETTER_REQUIRE_OCR=1`) instead of skipping
- The public demo image (#99) builds its demo archive with OCR, and its smoke test finds a phrase
  that is only in a scanned demo file

## S3-12f OCR is off unless the user turns it on (#130)

OCR takes 20 to 45 s a page and about 4.5 GB of memory, so a sync reads scans only when the user
asked for it, even on a computer that has OCR installed.

### Acceptance criteria

- A saved setting `ocr`, kept with the other sync choices in the config file, is off by default.
  Anything other than `true` there means off
- `canvas-getter ocr on` / `canvas-getter ocr off` change it and keep the token and other choices;
  `canvas-getter ocr status` says which it is. Installing OCR never turns it on. Turning it on
  installs and downloads nothing: if the extra or the model is missing, it says how to get them.
  Without a connection it saves nothing and says why
- A sync runs OCR only when the setting is on and the engine is installed. With it off, the
  engine is never looked for or called, even when installed
- `canvas-getter sync --ocr` / `--no-ocr` override the setting for that one sync (also with
  `--quiet`, the scheduled sync) and do not change it
- The web page's Sync button follows the saved setting
- With OCR off, a scan is `unreadable` (a mixed PDF: saved with "pages not read") with the S2-11
  reason followed by "OCR is turned off, turn it on with `canvas-getter ocr on` (or
  `canvas-getter sync --ocr` for one sync); not recommended on laptops: it is slow and keeps the
  CPU busy", and the coverage report lists it. `canvas-getter ocr on` and the `--help` text say
  the same about laptops
- A later sync with OCR on reads the scans (and images) skipped while it was off, even though the
  files are unchanged, with no full re-sync and no new download; they are then searchable
- Saving choices again (`canvas-getter setup`, the web Setup page) keeps the OCR setting
- #132: the Setup page's Settings step explains OCR for a student who is not technical (why it
  is valuable, when to consider it, the cost, that it is experimental) with a Read more link
  to the README's "Reading scanned files (OCR)" section, then the download (size first) and the
  on/off switch (off by default). Where OCR's packages are missing it says step by step what
  to do instead; the installed app cannot run OCR (S3-10 R6 and R8)

## #136: two engines, page numbers and a time limit

This replaces, where they differ, the single engine, the 50-page cap per file, the per-file time
limit and "the installed app cannot run OCR" above.

- Light (RapidOCR 3.10.1, pinned; its three models ship in the package and are checked by
  SHA-256) is in the installer. Accurate (Xiaomi-OCR-0) is for Python installs; the installed app
  gets it in a later update.
- A `.md` made with OCR from a PDF has a line `[page N]` before every page (the PDF's own order,
  1-based). The header line is the old one, followed by ` Read by: Light.` or
  ` Read by: Accurate.`; the old header still counts. Page lines do not count toward the letter
  minimum.
- Each sync spends at most the saved time limit reading (default 1 hour); see S3-10 R6.
- Which pages are sent to OCR is unchanged.


## #136: picking what to read

With OCR on and able to run, this replaces "a page is read only when it has no text layer" above.
With OCR off or missing, nothing changes.

- Per page (`page_picker`): blank is skipped with no note; a page or picture already read in this
  sync reuses that text; no text layer or a garbled one is read; a typed page is read when the line
  finder (RapidOCR's detector alone, pinned and checked) finds about 8 words of writing outside its
  typed text, in pictures or drawn. Without RapidOCR, size alone decides.
- Typed text is saved first and never lost; only new lines are added under it. A garbled layer is replaced.
- PowerPoint and Word pictures are read; a slide's text goes under its `[slide N]` line.
- Picking is done once per file (kept with the unfinished-pages record, then in `index.db`), counts
  toward the sync's time limit, and resumes like reading. A file saved before OCR was turned on
  gets one pick. Past-term courses already stored as finished are not revisited.

Measured 2026-12-22 on one real archive (counts only; 110 sampled pages, "needed" = 20 or more words
not in the text layer, 61 pages): the old rule missed 42 and made 6 needless reads; the picker missed
1 and made 16. Picking: about 0.6 s a page where the line finder runs (1,262 of 4,865 pages); reading
with Light: about 5 s a page on that laptop, shared with other work.
