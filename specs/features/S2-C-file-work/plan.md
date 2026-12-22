# S2-C File work: plan

One section per item. Each engineer adds the section for their own item in that item's pull
request, same pattern as S2-D. All paths under `code/backend/` unless they start with `docs/`
or `specs/`.

## S2-10 Text from PDF and Word files

- `src/canvas_getter/models.py`: `CourseFile.extract_text()` body only (pypdf, python-docx); no
  other change — the signature, and every other field it uses, already existed.
- `src/canvas_getter/sync.py`: `_save_file` calls `extract_text()` after a new or changed file is
  downloaded, sets `text_path`, and adds the item to the search index on success. The
  "unchanged since last sync" branch is untouched, so a second sync never re-extracts (NFR-03).
- `tests/test_s2_c_file_work.py` (new): the shared test file for S2-10, S2-11 and S2-12.
- `docs/TraceabilityMatrix.md`: a row for the new test file (FR-03, FR-06, NFR-03).

**Deferred:** the "earlier copy keeps its `.md` too" bullet needs the re-upload work on
`feature/S2-partA-reupload-versions`, not yet in `main`. See `notes.md`.

**Other file types:**

- `src/canvas_getter/file_text.py` (new): reads slides, sheets, HTML, notebooks, text and code, and
  lists and reads the pictures embedded in .pptx and .docx (for OCR page picking later).
- `models.py`: `_read_text()` hands those types to it.
- `sync.py`: they join `TEXT_SOURCES`; `_read_saved_files()` picks up files saved earlier.
- `search_index.py`: remembers unreadable files; names the slide or sheet in a snippet.
- `coverage_report.py`, `sync_report.py`, `web/`, `ai_connector.py`: list unread types, show the
  text copy as written.
- `tests/test_s2_c_file_types.py`.

## S2-11 Mark scanned and locked PDFs as unreadable

- `src/canvas_getter/models.py`: `CourseFile.extract_text()` now sets `status`/`status_reason` to
  `FileStatus.UNREADABLE` (with a plain-words reason) when a PDF or Word file's text cannot be
  read, instead of just returning `False`. A new `check_still_readable()` re-checks a saved,
  unchanged original without writing anything, for the second-sync case. Both share a new
  private `_read_text()` (and `_pdf_text()`/`_word_text()`, which now return `(text, reason)`
  instead of a bare string).
- `src/canvas_getter/sync.py`: `_save_file` calls `check_still_readable()` on the unchanged-file
  branch and reports `UNREADABLE` files (on either branch) with `report.record_missed(...)`.
- `tests/test_s2_c_file_work.py`: the S2-11 tests, same shared file as S2-10.

## S2-12 Download the user's own submission files

- `src/canvas_getter/canvas_connection.py`: new `get_own_submission(course, assignment_id)`.
  Always asks for user "self" (`get_assignment(id).get_submission("self")`) — there is no
  parameter through which it could ask for anyone else's. Returns `None` when nothing has been
  handed in (`submitted_at` is empty); otherwise a `Submission` with its attachments as
  `CourseFile`s (not yet downloaded — same shape `get_course_items()` hands back files in).
- `src/canvas_getter/sync.py`: new `_save_submission(course, assignment, report)`, called for every
  `Assignment` right after its own `.md` is saved. `_save_file` gained two optional parameters,
  `folder` and `name` (both default to the old behaviour, so every existing caller is
  unaffected), so submission attachments reuse all of its existing logic — the unchanged-file
  skip, `extract_text()`/`check_still_readable()`, status and report — saved under the course's
  new `submissions/` folder, named `"<assignment title>-<file name>"`.
- `tests/fakes.py`: `FakeConnection.get_own_submission()` returns `None` (it predates
  submissions and has none); `FakeCanvas`'s `_course_route` gained a route for
  `GET .../assignments/:id` (not just the list), since canvasapi fetches the assignment object
  before its submission.
- `tests/test_s2_c_file_work.py`: the S2-12 tests, same shared file.
- `models.py`: unchanged — `Submission.attachments` already existed (added in #34).

## #146 Save the student's scores with each assignment

- `src/bard/canvas_connection.py`: both assignment listings ask for `include[]=submission`; new
  `_listed_submission()` turns it into a `Submission`.
- `src/bard/models.py`: `Submission` gains `workflow_state`, `excused`, `missing` and `late`, all
  with defaults, and `score_text()`; `Assignment.to_text()` writes the `Score:` line.
- `src/bard/user.py`: docstring only, the format of the saved .md.
- `tests/fakes.py`: `FakeAssignment.graded()`, and the assignment list answers
  `include[]=submission` only when asked, as Canvas does.
- `tests/test_s2_c_file_work.py`: the #146 tests. `README.md`: scores are saved.

## #148 and #149 Course grade, comments and rubric scores

- `src/canvas_getter/grades.py` (new): builds and writes `grades.json`, `grades.md` and each
  assignment's private section. No network.
- `canvas_connection.py`: the course list also asks for `total_scores` and `teachers`; per course,
  one paged `students/submissions` (with `submission_comments` and `rubric_assessment`), one
  `assignment_groups`, and one grading standard only when the course names one.
  `get_own_submission()` answers from the bulk read and never asks for the assignment itself.
- `sync.py`: writes the grade files, and gives finished courses their grades once.
  `search_index.py`: the `done_grades` table.
- `models.py` (additive, all with defaults): the grade fields and `without_private()`.
- `exporter.py`, `web/server.py`, `web/browse.py`, `web/templates/course.html`, `style.css`,
  `ai_guide.py`: leave private text out of exports and show it on the pages.
- `tests/test_s2_c_grades.py`, `tests/fakes.py`.

Do not change other files except to wire your code in. If a later item needs a `models.py`
change beyond a default-valued addition, open a separate pull request for it first.
