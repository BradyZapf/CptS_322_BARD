# S3-12 OCR for scanned PDFs and images of text: plan

All paths are under `code/backend/` unless they start with `docs/`, `specs/`, `features/`,
`deploy/` or `.github/`. Engines: **Tesseract and RapidOCR, run side by side** on every page;
BARD keeps the better text per page (team decision, 2026-11-30, see `notes.md`).

## Team decisions (2026-11-30, AGENTS.md sections 3 and 4)

1. **Engines:** both Tesseract and RapidOCR 3.10, run side by side on each page. The page's
   text is whichever engine read more real words. If only one engine works on a machine, BARD
   uses that one.
2. **New dependencies (approved):** `pytesseract`, `pypdfium2`, `rapidocr` and `onnxruntime`,
   as an optional `[ocr]` extra (Pillow, NumPy and OpenCV come with them), plus the Tesseract
   program installed separately on each system.
3. **UML (approved):** the class diagram (`docs/design/class.png`) gains an `OcrEngine`
   interface used by `CourseFile`, with `TesseractEngine`, `RapidOcrEngine` and `BothEngines`
   (which picks the better page) behind it. The sequence diagram gains an OCR step in "save a
   file".
4. **Gherkin (approved):** a new `features/reading_scanned_files.feature` with the three
   scenarios from #79.
5. **Docker (#99):** the public demo runs both engines. The image installs `tesseract-ocr` and
   the `[ocr]` extra, about 300 MB bigger.
6. **Images of text (S3-12d):** in Sprint 3.
7. **Limits (approved):** 50 pages and **600 s** per file, across both engines, and
   `MIN_OCR_LETTERS = 20`.
8. **Failed tries:** remembered in an `ocr_tried` table in `index.db` (S3-12c), so a bad scan
   is not OCR'd again on every sync.

## S3-12a Choose the OCR engine (spike)

- `specs/features/S3-12-ocr/` (this folder): requirements, plan, validation, notes (bake-off).
- `docs/Reports/02_Design.md`: one design-decision bullet.
- `specs/constitution/roadmap.md`: OCR moves out of the Icebox.
- `pyproject.toml`: under `[project.optional-dependencies]`,
  `ocr = ["pytesseract>=0.3.10", "pypdfium2>=4", "rapidocr>=3.10", "onnxruntime>=1.20"]`.
  onnxruntime had no wheel for Python 3.15 on 2026-11-30, so on 3.15 `pip install .[ocr]`
  fails. The install docs say to use Python 3.11 to 3.13 for OCR until it does.

## S3-12b OCR scanned PDFs into the .md copy

- `src/bard/ocr.py` (new). The engines live here, not in `models.py`, so the fake can replace
  them:
  - `class OcrEngine(Protocol)`: `name: str` and `read_image(image) -> str`.
  - `class TesseractEngine`: calls `pytesseract.image_to_string` with the default page layout
    (`--psm 3`: in both bake-off runs it got two-column pages in the right order).
  - `class RapidOcrEngine`: `rapidocr.RapidOCR()` with its **bundled** models only, joining the
    lines it returns. It must never download a model (rule 6, NFR-02): switching models would
    fetch them from the internet. A test checks the engine is built with no network.
  - `class BothEngines`: holds two engines and runs both on each page at the same time (a
    `ThreadPoolExecutor` with 2 workers). It keeps the text with more real words, counted as
    runs of 2 or more letters plus runs of digits. When the counts are within 2% or 3 words of each other, whichever is larger (3 words added while building: on a normal page 2% is under one word, and the bake-off's two-column page went to RapidOCR by one word)
    it keeps Tesseract's, since Tesseract keeps two-column pages in order and RapidOCR does not.
    If one engine raises on a page, it keeps the other's text. Its `name` is
    `"tesseract+rapidocr"`.
  - `class MissingOcr`: no engine, with `hint` (how to turn OCR on). It never reads anything.
  - `find_engine() -> OcrEngine | MissingOcr`: tries each engine by running a tiny real OCR on
    a built-in image, so a missing program **or** missing English data counts as not working
    (the conda Tesseract in the first bake-off had the program but no English data). Both work:
    `BothEngines`. One works: that one. None: `MissingOcr`.
    On Windows, if `tesseract` is not on PATH, it also tries the installer's default folder
    (`C:\Program Files\Tesseract-OCR\tesseract.exe`). **Checked 2026-11-30:** the UB Mannheim
    installer from `winget install UB-Mannheim.TesseractOCR` puts it there and does not add it
    to PATH, so this lookup is needed.
  - `ocr_pdf(path, engine, pages_without_text, max_pages, max_seconds) -> tuple[str | None, str]`:
    renders only the given pages with `pypdfium2` at 200 dpi and OCRs them. Returns
    `(text, "")` or `(None, reason)` for over-limit and engine errors.
- `src/bard/models.py` (additive only, everything gets a default, AGENTS.md section 3):
  - New constants `OCR_REASON = "read from a scan with OCR"`, `OCR_HEADER` (the first line of
    the .md), `OCR_LIMIT_REASON`, `OCR_FAILED_REASON`.
  - `CourseFile.extract_text(self, path, ocr=None)`: when `_read_text` gives `SCANNED_REASON`
    (or a PDF has some pages with no text) and `ocr` is an `OcrEngine`, call `ocr.ocr_pdf` and
    write the .md with `OCR_HEADER` on top; status stays `SAVED` with `OCR_REASON`. With
    `ocr=None` nothing changes, so the S2-11 tests are untouched.
  - `_pdf_text` also returns which pages had no text, so a mixed PDF OCRs only those pages.
- `src/bard/sync.py`: `SyncCoursework.__init__(..., ocr=None)` stores it, and `_save_file` passes
  it to `extract_text()` and `check_still_readable()`. Default `None`, so every existing caller
  and test behaves as before. Only the CLI turns OCR on.
- `src/bard/cli.py`: `bard sync` calls `ocr.find_engine()` and passes the result in.
- `tests/test_s3_12_ocr.py` (new).
- `docs/TraceabilityMatrix.md`: a row for the new test file and the new feature file.

## S3-12c Optional, no repeat work, limits

- `src/bard/models.py`, `check_still_readable(self, path, ocr=None)`. **The trap here:** on the
  unchanged-file branch this re-runs `_read_text`, which still says `SCANNED_REASON` for a scan
  that was OCR'd last time, so without a fix the file would flip back to `unreadable`. Fix: if
  the .md beside it exists and starts with `OCR_HEADER`, the file stays `SAVED` with
  `OCR_REASON`, and OCR is **not** called.
- **Remembering a failed try (team decision 8).** A scan that OCR could not read (no real text,
  over a limit, an engine error) has no .md to show it was tried, so without a record it would
  be OCR'd with both engines on every sync. A file that hit the 600 s limit would then add ten
  minutes to every sync. A small `ocr_tried` table in `index.db` (`path`, the file's modified
  time, the reason) is written by the sync and read by `check_still_readable`. If the row's
  modified time matches the file, the file keeps that reason and OCR is not called. `index.db`
  can be rebuilt at any time; losing the table only costs one more try per bad file. Erase
  already removes `index.db`. (A `<name>.pdf.ocr-failed` file beside the original was rejected:
  it puts extra files in the folder the user browses, rule 3.)
- **Turning OCR on later.** A scan saved while OCR was off has no OCR .md and no `ocr_tried`
  row. On the first sync with an engine it is OCR'd once, even though it is unchanged (the user
  asked for it by installing OCR). This means:
  - `check_still_readable` can now write a .md, so its docstring ("re-check ... without writing
    anything") changes; say so in the PR. It returns `True` when it wrote new text.
  - The unchanged-file branch of `SyncCoursework._save_file` does not set `text_path` or call
    `index.add_item` today. When `check_still_readable` returns `True`, it must do both, as the
    new-file branch does, or the text never reaches search. This needs its own test.
- `MissingOcr`: `extract_text`/`check_still_readable` set the reason to
  `SCANNED_REASON + "; " + hint`.
- Limits: `MAX_OCR_PAGES = 50` and `MAX_OCR_SECONDS = 600` per file, counting both engines
  together since they run at the same time (constants in `ocr.py`, tuning numbers the story
  owner can change, AGENTS.md section 3). Measured RapidOCR speeds ranged from about 2 s a page
  (second laptop) to 30 s a page (first laptop); 600 s covers a 20-page scan at the slow end.
- `src/bard/sync_progress.py`: new `ocr_started(f)` prints `  reading <name> with OCR...`.
- The coverage report already lists `unreadable` files with their reason (S2-11); no change.
- `MIN_OCR_LETTERS = 20` (in `ocr.py`), used for PDFs and images alike: OCR text with fewer
  letters than this counts as "no real text". In the bake-off a box-and-arrow diagram gave 0 to
  11 characters of junk, and a short photo of text gave about 170.

## S3-12d Images of text (in Sprint 3)

- `src/bard/models.py`: `_read_text` handles `.png`/`.jpg`/`.jpeg` only when an engine is
  passed in; an image under `MIN_OCR_LETTERS` gets no .md and keeps its status (never
  `unreadable`, unlike a PDF).

## S3-12e Fixtures, fake engine, CI, Docker

- `tests/fakes.py`: `FakeOcr` (fixed text per call or per file, `calls` counter,
  `fail=True`), plus `text_scan_pdf(*lines)` and `text_image(*lines)`, which draw the lines with
  `PIL.ImageFont.load_default(size=...)` (no system fonts, so they build the same on all three
  systems). The helpers are only imported by the real-engine tests, behind
  `pytest.importorskip`. `BothEngines` is tested with two `FakeOcr`s: the one with more words
  wins, a tie goes to the first (Tesseract), and one failing engine still gives the other's text.
- `.github/workflows/ci.yml`: on `ubuntu-latest` only, `sudo apt-get install -y tesseract-ocr`
  and `pip install -e ".[dev,ocr]"`, so the real-engine tests run for both engines there. The
  Windows and macOS jobs stay as they are, so they test the "OCR not installed" path.
- Existing tests that run `cli.main(["sync"])` with PDFs in the fake course
  (`test_s1_01_connect.py`, `test_s2_04_coverage_report.py`) would now call the real
  `find_engine()`, so their result would depend on what that machine has installed. An
  autouse fixture in the existing `tests/conftest.py` patches `bard.ocr.find_engine` to return
  `MissingOcr` for every test. Only the OCR tests that want an engine override it.
- `src/bard/search_index.py`: the `ocr_tried` table (S3-12c), created with the others in
  `SCHEMA`, plus `ocr_tried_reason(path, mtime)` and `record_ocr_tried(path, mtime, reason)`.
- `Dockerfile` (team decision 5): `apt-get install -y --no-install-recommends tesseract-ocr
  tesseract-ocr-eng` (plus `libgl1 libglib2.0-0` if OpenCV needs them on the slim image), and
  `pip install ".[ocr]"` instead of `pip install .`.
- `deploy/make_demo_archive.py`: adds one drawn scanned handout (made-up text, rule 7) and runs
  it through `CourseFile.extract_text` with `find_engine()` at build time, so the demo shows OCR
  text. `.github/workflows/docker.yml`: the smoke test also searches for a phrase that is only
  in that scan.

Do not change other files except to wire the code in. If anything in `models.py` needs more
than a default-valued addition, that is a separate pull request first.
