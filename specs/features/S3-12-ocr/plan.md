# S3-12 OCR for scanned PDFs and images of text: plan

All paths are under `code/backend/` unless they start with `docs/`, `specs/`, `features/`,
`deploy/` or `.github/`. Engine: **Xiaomi-OCR-0**, one small open vision model run on the CPU
(team decision, 2026-12-06, see `bakeoff-2/notes.md`).

## Team decisions

From 2026-11-30 (AGENTS.md sections 3 and 4), still in force:

1. **UML (approved):** the class diagram (`docs/design/class.png`) gains an `OcrEngine`
   interface used by `CourseFile`. The sequence diagram gains an OCR step in "save a file".
2. **Gherkin (approved):** a new `features/reading_scanned_files.feature` with the three
   scenarios from #79.
3. **Images of text (S3-12d):** in Sprint 3.
4. **Failed tries:** remembered in an `ocr_tried` table in `index.db` (S3-12c), so a bad scan
   is not OCR'd again on every sync.

From 2026-12-06, after the round-2 bake-off (most scans students need read are handwritten):

5. **Engine:** Xiaomi-OCR-0 (0.9B parameters, Apache-2.0) only. Tesseract, RapidOCR and the
   two-engine pick are removed. On 172 handwritten pages it read 87.5% of words; RapidOCR 59%.
   Accurate over fast: about 20 to 45 s a page on a laptop CPU.
6. **Dependencies (approved):** the `[ocr]` extra becomes `torch`, `torchvision`, `transformers`,
   `pillow` and `pypdfium2`. On by default once installed; no opt-in setting. (Changed by #130,
   2026-12-20: off unless the user runs `canvas-getter ocr on`, or `canvas-getter sync --ocr` for
   one sync. The setting lives in `SyncChoices.ocr`; `cli.run_sync` picks the engine.)
7. **One-time download (approved):** the model (about 1.7 GB) is downloaded only by the new
   `canvas-getter ocr download` command, never during a sync (rule 6).
8. **Limits:** 50 pages and **1800 s** per file, and `MIN_OCR_LETTERS = 20`.
9. **Docker (#99):** the demo archive is built with OCR, in the Dockerfile's first stage.

## S3-12a Choose the OCR engine (spike)

- `specs/features/S3-12-ocr/`: requirements, plan, validation, `notes.md` (round 1, printed
  pages), `bakeoff-2/` (round 2, handwriting: notes, scripts, results).
- `docs/Reports/02_Design.md`: the design-decision bullet.
- `specs/constitution/roadmap.md`: OCR moves out of the Icebox.
- `pyproject.toml`: `ocr = ["torch>=2.6", "torchvision>=0.21", "transformers>=5.24,<5.25",
  "pillow>=10", "pypdfium2>=4"]`. The model's processor needs torchvision. transformers 5.25+
  needs huggingface-hub 2.x, which fastembed (S3-13; a main dependency since #132) does not
  allow, so they install together only below 5.25; Canvas Getter needs fastembed 0.8+ for the same
  reason. CI installs Canvas Getter with `[ocr]`, so a clash fails the build.

## S3-12b OCR scanned PDFs into the .md copy

- `src/canvas_getter/ocr.py`. The engine lives here, not in `models.py`, so the fake can replace it:
  - `class OcrEngine(Protocol)`: `name` and `read_image(image, timeout) -> str`.
  - `class XiaomiOcrEngine`: loads `OCR_MODEL` at the pinned `OCR_MODEL_REVISION` with
    `local_files_only=True`, in float32. Each page is scaled to about 1 megapixel, read greedily
    with the bake-off's prompt, and `generate(max_time=timeout)` stops it when the file's time
    runs out. A page that did not finish raises `TimeoutError`, so it is never saved half-read.
    Tables come back in OTSL; `plain_markdown()` turns them into rows of cells. Markdown and
    LaTeX are kept.
  - `class LazyEngine`: builds the engine on the first page that needs it and keeps it for the
    rest of the sync. A failed build is remembered, so it is tried once per sync.
  - `class OcrReader`: `read_pdf(path, pages)` and `read_image_file(path)`, each returning
    `(result, "")` or `(None, reason)`. PDF pages are drawn with `pypdfium2` at 200 dpi, at most
    `MAX_RENDER_SIDE = 3000` pixels on the long side (`render_scale()`).
  - `class MissingOcr`: no OCR, with `hint` (how to turn it on).
  - `find_engine()`: `MissingOcr(OCR_HINT)` if the extra does not import, `MissingOcr(MODEL_HINT)`
    if the model is not in the local cache (`model_downloaded()`, disk only), otherwise an
    `OcrReader` around a `LazyEngine`. It loads nothing.
  - `download_and_check()`: `canvas-getter ocr download`. Downloads the pinned model, then reads a
    drawn check image with it; plain-words messages for each failure.
- `src/canvas_getter/models.py` (additive only, everything gets a default, AGENTS.md section 3):
  - Constants `OCR_REASON`, `OCR_NO_TEXT_REASON`, `PAGES_NOT_READ`, `OCR_HEADER`.
  - `CourseFile.extract_text(self, path, ocr=None, on_ocr=None)`: PDF pages with no text, and
    PNG/JPG images, are read with `ocr`; the .md gets `OCR_HEADER` on top and the status stays
    `SAVED` with `OCR_REASON`. With `ocr=None` nothing changes, so the S2-11 tests are untouched.
  - In a PDF with typed pages, scanned pages where OCR finds no real text (blank, a figure) are
    not reported as "not read", and `ocr_tried` remembers it so they are not OCR'd again.
- `src/canvas_getter/sync.py`: `SyncCoursework.__init__(..., ocr=None)` passes it to
  `extract_text()` and `check_still_readable()`. Only the CLI turns OCR on.
- `src/canvas_getter/cli.py`: `canvas-getter sync` calls `ocr.find_engine()`; new
  `canvas-getter ocr download`.
- `tests/test_s3_12_ocr.py`.
- `docs/TraceabilityMatrix.md`: rows for the test file and the feature file.

## S3-12c Optional, no repeat work, limits

- `check_still_readable(self, path, ocr=None, tried="", on_ocr=None, pages_not_read="") -> bool`. **The trap:** on
  the unchanged-file branch this re-runs `_read_text`, which still says `SCANNED_REASON` for a
  scan OCR'd last time. Fix: if the .md beside it starts with `OCR_HEADER`, the file stays
  `SAVED` with `OCR_REASON` and OCR is not called. It now returns `True` when it wrote a new
  .md (OCR turned on later), so the sync indexes it. **Return type changed from `None` to
  `bool`**: noted in the PR for the team (AGENTS.md section 3).
- **Remembering a tried file.** `ocr_tried` in `index.db` (`path`, modified time, reason),
  written by the sync and read by `check_still_readable`. If the row's time matches, OCR is not
  called. Losing the table costs one more try per bad file. Erase already removes `index.db`.
- **Unchanged PDFs are not re-read (NFR-03, #110).** A PDF or Word file with a non-empty .md is
  not opened again on an unchanged sync, as on main. The only PDFs opened again are those the sync
  remembered as saved with pages not read (`pages_not_read` table in `index.db`, same shape as
  `ocr_tried`), or where OCR failed: to list the missing pages again, or to OCR them once OCR is
  turned on.
- **Turning OCR on later.** A scan saved while OCR was off is OCR'd once on the first sync with
  OCR, then indexed.
- `MissingOcr`: the reason is `SCANNED_REASON + "; " + hint`.
- Limits: `MAX_OCR_PAGES = 50`, `MAX_OCR_SECONDS = 1800` per file (tuning numbers the story owner
  can change). 1800 s covers about 40 handwritten pages at the bake-off's speed.
- `src/canvas_getter/sync_progress.py`: `ocr_started(f)` prints `  reading <name> with OCR...`;
  `ocr_done(f)` prints `  <name>: <status reason>` once the background read is finished.
- **Batched pages (#117, from Ryan's #118).** `XiaomiOcrEngine.read_images()` reads several
  page images in one left-padded `generate` call; `_strip_pad` trims each row's padding so
  `check_finished` decides per page as before. `OcrReader.read_pdf` draws and reads
  `OCR_BATCH_PAGES = 4` pages at a time (a tuning number), checking the time left before each
  chunk. `batched_read` falls back to `read_image` for an engine without `read_images`.
- **OCR in the background (#117).** `sync.py`: one `OcrWorker` (a single daemon thread; the
  model already uses every core) runs the reads. A file's first pass gets `_OcrHandoff` as
  its OCR reader: at the point `extract_text()` would read, it hands the read to the worker
  and raises `OcrHandedOff`, before anything is written. `_finish_ocr()`, on the sync's own
  thread, waits for each read in hand-over order and repeats the same `extract_text()` or
  `check_still_readable()` pass with the result (`_OcrResult`), so `models.py` is unchanged
  and every write, index change and report line stays on one thread, as in #110. It runs
  before the meaning index update and before the report is returned.
- `MIN_OCR_LETTERS = 20`, for PDFs and images alike.

## S3-12d Images of text (in Sprint 3)

- `src/canvas_getter/models.py`: `.png`/`.jpg`/`.jpeg` are read only when OCR is passed in; an
  image under `MIN_OCR_LETTERS` gets no .md and keeps its status (never `unreadable`, unlike a
  PDF).

## S3-12e Fixtures, fake engine, CI, Docker

- `tests/fakes.py`: `FakeOcr` (stands in for `OcrReader`: fixed text per page, `calls`, `fail`),
  `FakeEngine` (stands in for one engine), `drawn_text_image()` and `drawn_scan_pdf()` (Pillow's
  built-in font, the same on every OS).
- `tests/conftest.py`: an autouse fixture makes `find_engine()` return `MissingOcr` for every
  test; the OCR tests override it. The skip allowlist gains "real OCR model: not installed on
  this computer", for teammates without the model.
- `.github/workflows/ci.yml`: every OS installs torch (on Linux from PyTorch's CPU index), the
  `[ocr]` extra and the model (`python -m canvas_getter ocr download`, cached with `actions/cache`
  under a key naming the model revision). `CANVAS_GETTER_REQUIRE_OCR=1` turns a missing model into
  a failure, so the real-model tests run on all three systems.
- `src/canvas_getter/search_index.py`: the `ocr_tried` and `pages_not_read` tables, written
  through the sync's batch connection (`_open()`).
- `src/canvas_getter/ai_connector.py` (review of #103): `read_document` reads an OCR'd image
  through its .md, like a PDF. An image with no .md is still `saved`, never `unreadable`.
- `Dockerfile`: two stages. The first installs torch (CPU index) and `.[ocr]`, runs
  `canvas-getter ocr download` and builds the demo archive. The second, the image Railway runs,
  installs only `.` and copies the archive in, so it carries no torch or model.
- `deploy/make_demo_archive.py`: one drawn scanned handout (made-up text, rule 7), read with
  `find_engine()` at build time. `.github/workflows/docker.yml`: the smoke test searches for a
  phrase that is only in that scan.

## S3-12f OCR is off unless turned on (#130)

- `src/canvas_getter/ocr.py`: `OCR_OFF_HINT` and `LAPTOP_WARNING`.
- `src/canvas_getter/setup.py`: `SyncChoices.ocr: bool = False`. `src/canvas_getter/user.py`:
  saved and loaded with the other choices (only `true` means on).
- `src/canvas_getter/cli.py`: `sync_ocr()`, `run_sync(..., use_ocr=None)` (None follows the
  setting, so the web page's `sync_job.py` is unchanged), `canvas-getter sync --ocr/--no-ocr`,
  `canvas-getter ocr on|off|status`; `setup_choices` keeps the saved setting.
- `code/backend/src/canvas_getter/web/server.py`: the Setup page's save keeps the saved setting.
- Tests: `test_s3_12_ocr.py`; `test_s3_14_setup.py` and `test_s3_10_web_setup.py` (the saved
  `choices` block now has `ocr`, and saving choices keeps it).

Do not change other files except to wire the code in. If anything in `models.py` needs more
than a default-valued addition, that is a separate pull request first.
