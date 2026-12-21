# S2-E Export part of the archive: validation

Done means all of these are true.

- `pytest code/backend/tests/test_s2_e_export.py` passes.
- `pytest` (everything) still passes. (Note: `test_s1_04_search::test_search_is_fast` is a timing
  assertion that needs a disk with normal `fsync`; it passes in CI and on a normal disk.)
- `ruff check .` is clean.
- `python scripts/check_traceability.py` passes: the FR-08 row names the test and spec, and the
  S2-E web-UI row is present.
- Every acceptance criterion in `requirements.md` has a test, and each would fail if the feature
  broke:
  - one document with every item's text (Gherkin scenario 1)
  - the size shown before copying (Gherkin scenario 1)
  - over the limit: `SelectionTooLarge` with a narrow/split message, and `export_parts` numbered
    parts (Gherkin scenario 2)
  - a single oversize item is still returned, not dropped
  - each item's header carries type, Canvas date (when present) and a link
  - the assignment shortcut: assignment first, same-module pages nearest the due date, matching
    announcements; module matched by id not title
  - the whole-course option
  - the export page lists items with sizes, shows a running total, and has Copy/Download
  - Download sets `Content-Disposition: attachment`; Copy does not
  - the export page keeps the secret, CSP, nosniff and write-method refusal; `export.js` is
    same-origin
  - a `../` in a selected item is ignored
  - classmates' replies are off by default and the seam changes nothing yet
- Wiring is tested, not just the units: deleting the `/export/course/<code>/document` route, or the
  export link on the course page, makes a test fail.
- Tried by hand: start the page, open a course, open its export page, tick items, watch the total
  change, Copy and Download.
- Pull request reviewed by one teammate, linked to #74, then merged.
- AI use written in the pull request.

## Not done / out of scope here

- Classmates' discussion replies (#73): seam only, no reply items yet.
- A `canvas-getter export` CLI subcommand: the `Exporter` is reusable, but no CLI command is added.
- Course files and modules in the default document: left out (see plan.md).
- Class meeting times/rooms, and OCR for handwritten scans (agreed out of scope on #74).
