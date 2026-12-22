# S3-11 Web page easier to read and get around: plan

## Scope

Make the local page (S2-06/S2-07) easier to read and get around, reading only what the archive
already holds. No change to the sync, `models.py`, a dependency, a network request, or a
`<script>` on any page but the export page.

## Files

- `code/backend/src/canvas_getter/web/server.py`: the course list, course, item, search, due and
  coverage views. The sanitiser, the security guards, the file route and the export routes are
  unchanged, except that the export page stops escaping titles twice and gets the shared
  breadcrumb. No HTML or CSS in the Python: the views render templates.
- `code/backend/src/canvas_getter/web/templates/` (new): `base.html` (the shared layout: skip link,
  header, breadcrumb, landmarks), `_macros.html` (an item row), and one file per page:
  `courses`, `course`, `item`, `search`, `due`, `coverage`, `export`.
- `code/backend/src/canvas_getter/web/static/` (new): `css/style.css`, and `js/export.js` moved
  out of `server.py` unchanged (its old address `/<secret>/export.js` still serves it).
  `js/loading.js`: the loading indicator.
- `code/backend/src/canvas_getter/web/browse.py` (new): reads the archive for the page: item
  types, due and posted dates, text copies, file status, first-seen times, last sync, new items.
- `code/backend/tests/test_s3_11_web_ui.py` (new).
- `code/backend/tests/test_s2_09_web_security.py`, `test_s2_b_web_page.py`: one item-page check
  each narrowed to allow the page's own loading script (see below).
- `features/browsing_the_archive_on_the_web_page.feature` (new, the issue's Gherkin as written).
- `docs/TraceabilityMatrix.md`: one row.
- `pyproject.toml`: `package-data` for the templates and static files, so `pip install .`
  (the Docker image) ships them.
- `specs/features/S3-11-web-ui-improvements/`: requirements, plan, validation.

`archive.py` stays as it is: the AI connector and the export read it, and adding discussions to
its item list would put classmates' replies in exports (#74's decision, not this story's).

## Implementation choices

- **Escaping.** Flask's templates escape every value, so views pass plain text.
  Only HTML this module builds is marked safe: the sanitised item body (as before) and the
  highlighted snippet, which is split on the plain text and escaped piece by piece.
- **Templates and static files in their own folders**, Flask's standard layout. Static files are
  served under `/<secret>/static/`, so they are behind the secret like every page, and same
  origin, so the CSP allows them.
- **No JavaScript for the new features.** Collapsible modules use `<details>`; search filters are
  a plain GET form.
- **Links.** Archive paths in links are URL-quoted with the slashes kept, so a title with a space
  or `#` still links correctly.
- **Dates** use the computer's timezone (`astimezone()`), the same as `due` and
  `Assignment.due_local()`, with the timezone's name after the time.
- **Unreadable-file check.** It reads the whole PDF or Word file, so only the course view and
  Coverage run it, and each answer is remembered until the file's size or time changes. On a real
  6-course archive with 105 PDFs lacking text copies, the course list and Due next went from about
  7.5 s to 0.02 s; Coverage costs that once per page run, and `run()` pays it in a background
  process at start, so a user rarely sees it. A process, not a thread: PDF reading is pure Python,
  so in a thread it held the interpreter lock and slowed every other page from 0.02 s to up to 2
  s; in a process Courses and Due next stay at 0.02 s throughout. The process is started with
  "spawn" on every OS and is a daemon, so Ctrl-C still stops `canvas-getter-web` at once. A course
  view or Coverage visit during the check waits for its answers rather than reading the files too
  (reading both at once doubled the wait: 16.5 s instead of 8 s on the real archive).
- **Loading indicator.** A same-origin script toggles a hidden `role="status"` element in the
  layout; the text is in the template, so the script writes no markup and the CSP is unchanged.
  A 250 ms delay keeps fast pages from flashing it. The page now has one `<script>` of its own,
  so the item-page checks in S2-09 and S2-B that no `<script` appears were narrowed: they remove
  exactly that one tag and then check, so a coursework script still fails them (owners tagged).
- **Last sync and "new"** are worked out from file times and first-seen times, as requirements.md
  "Known limits" describes. The page never writes to `index.db`; it opens it read-only.

## Rollback

Revert the pull request. Nothing on disk is written or migrated by this story.
