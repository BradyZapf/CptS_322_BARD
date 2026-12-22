# S3-12 OCR for scanned PDFs and images of text: validation

Done means all of these are true. The pull request template has the checklist to tick.

- `pytest code/backend/tests/test_s3_12_ocr.py` passes, and on all three CI systems the
  real-model tests run (not skipped; `CANVAS_GETTER_REQUIRE_OCR=1`)
- `pytest` (everything) still passes, including every S2-11 test in `test_s2_c_file_work.py`
  unchanged
- `ruff check .` is clean
- `python scripts/check_traceability.py` passes (rows for `test_s3_12_ocr` and
  `reading_scanned_files`)
- Every acceptance criterion in requirements.md is ticked
- A scanned PDF with known text gets a .md copy that starts with the OCR line, and search finds a
  phrase that is only in the scan
- With no engine, a scan is still unreadable with the S2-11 reason, and `canvas-getter sync` adds
  how to turn OCR on
- With the extra missing or the model not downloaded, `find_engine()` says which, and loads
  nothing; with the model on disk it loads the model only when the first page needs it
- A sync never downloads: the real engine loads and reads with the network blocked
- `canvas-getter ocr download` downloads, reads a check image, and explains each failure in plain
  words
- A page the model cannot finish in the time left is a time-limit reason, never half-read text
- A blank page in a typed PDF is not reported as "not read" and is not OCR'd again
- A second sync over an unchanged scan that OCR could not read does not call the engine again
- An image of text gets a .md and is searchable; an image with no text gets none and keeps its
  status
- A second sync over an unchanged, OCR'd scan does not call the engine (the fake counts calls)
  and keeps the file `saved`
- Deleting the OCR call in `extract_text()` makes a test fail
- No test file or fixture holds a real scan; the test scans are drawn by the test code
- #130: with the OCR setting off (the default), the fake engine is never called, even when
  installed; `--ocr` and `--no-ocr` override it both ways; the skip reason names
  `canvas-getter ocr on`; a later sync with OCR on reads the scan skipped before; the web Sync
  button follows the setting
- Tried by hand: install `.[ocr]` and run `canvas-getter ocr download` (Python 3.11 to 3.13), sync a
  course with a scanned PDF, open its .md and search for a phrase from it; then uninstall and
  sync again and read the reason
- The team approved the UML change and the new feature file (2026-11-30), and the Xiaomi-OCR
  engine, its dependencies and the one-time download (2026-12-06)
- Pull request reviewed by one teammate, linked to #79, then merged
- AI use, if any, written in the pull request
