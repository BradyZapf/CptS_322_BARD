# S3-10 Move off the CLI: plan (slice c, sync)

Based on S3-11 (#119): it uses S3-11's shared layout, templates and static folder.

## Scope

A Sync button on the local page with live progress and the coverage report, and the POST rules
every later action reuses. No new dependency, no Canvas write, no change to what a sync does.

## Files

- `code/backend/src/canvas_getter/cli.py`: move the sync-and-report steps of `start_sync` into
  `run_sync(user, progress, term) -> SyncOutcome`, which `start_sync` now calls. What the CLI
  prints is unchanged.
- `code/backend/src/canvas_getter/web/sync_job.py` (new): `SyncJob`, one background sync at a time,
  holding the scheduler lock, keeping progress lines and the outcome.
- `code/backend/src/canvas_getter/web/server.py`: the action rules in `_check_secret` (POST only to
  action routes, CSRF token, Origin), `WebServer(user=...)`, the Sync page, the start route and
  the status route, and a Sync link in the header.
- `code/backend/src/canvas_getter/web/__main__.py`: give the page the `User` only when it listens on
  127.0.0.1.
- `code/backend/src/canvas_getter/web/templates/sync.html`, `static/js/sync.js` (new),
  `static/css/style.css` (a few sync styles).
- `code/backend/tests/test_s3_10_move_off_cli.py` (new).
- `code/backend/tests/test_s2_09_web_security.py`: AC-6 updated on purpose, one new test.
- `features/using_canvas_getter_without_a_terminal.feature` (new, the issue's Gherkin as written),
  `docs/TraceabilityMatrix.md` (one row), `specs/features/S3-10-move-off-cli/`.

## #132 fixes: everything is expected (R9)

- `server.py`: Connect stays on Connect; `/setup/settings` (one Save for the Settings step);
  `/open-folder` and `open_in_file_manager`; the First sync "Setup complete" summary; course
  names and this page's sync times on the course list; the access-key banner (`key_stopped`);
  OCR cannot be turned on where it cannot run.
- `sync_job.py`: the progress bar's numbers, read from the sync's own progress lines.
- `extras.py`: OCR download progress in MB with the time left, one-sentence "not available"
  text instead of terminal steps. `ocr.py`: `MODEL_DOWNLOAD_MB`, `download_and_check(again=...)`.
  `cli.py`: `SyncOutcome.courses`/`missed`, `REJECTED_REASONS`.
- `launcher.py`: the same port and secret every launch (`address_file`, `stable_address`).
- Templates `connect.html`, `setup_terms.html`, `setup_settings.html`, `setup_sync.html`,
  `sync.html`, `courses.html`, `base.html`, `_meaning_line.html`; scripts `connect.js`,
  `setup.js`, `settings.js`, `sync.js`, `heartbeat.js`; `style.css`.
- `deploy/demo_first_setup.py`: `paced()` and realistic pretend download sizes (demo only).
- `.github/workflows/installers.yml`: an Intel macOS build. README.md: the new wording.
- `code/backend/tests/test_s3_10_setup_fixes.py` (new); the S3-10 web tests that asserted a
  jump or the old OCR steps now assert the new behaviour.

## #132: the rest of the walkthrough (R10)

- `code/backend/src/canvas_getter/last_sync.py` (new): the record of how the last sync ended.
  `cli.py`: `run_sync` writes it, an accepted key clears a rejection, `SyncOutcome.no_course_list`
  (`sync_job.py` ends as failed on it). `user.py`: erase removes it.
- `server.py`: `setting_up`, `sync_trouble`, `key_stopped` reads the record, the schedule times,
  the erase summary. Templates `base.html`, `setup_welcome.html`, `setup_settings.html`,
  `erase.html`. README.md. `deploy/demo_first_setup.py`: `only_the_demo_canvas`.
- `code/backend/tests/test_s3_10_last_sync.py` (new).

## #132: choosing the folder (R11)

- `code/backend/src/canvas_getter/archive_folder.py` (new): the saved choice, and the one check of what may
  be chosen. `user.py`: which folder is used, `folder_problem`, `choose_folder`, erase's extra
  checks, `secure_dir(strict=False)` for the archive. `cli.py`: `SyncOutcome.folder_problem`, and
  commands stop on it. `ai_connector.py`: the chosen folder. `sync.py`: one word (`strict=False`).
- `code/backend/src/canvas_getter/web/folder_dialog.py` (new): the computer's folder window.
  `server.py`: the Folder step; every route reads the folder in use now. `setup_job.py`,
  `sync_job.py`, `launcher.py`: follow a change. Template `setup_folder.html` (new); `base.html`,
  `setup.html`, `setup_welcome.html`, `setup_settings.html`, `setup_sync.html`.
- `deploy/demo_first_setup.py`: `only_inside`. README.md.
- `code/backend/tests/test_s3_10_archive_folder.py` (new); the wizard and installer tests that
  named the steps or the default folder.

## Implementation choices

- **Why POST and a CSRF token, not a GET link.** GET must be safe: a browser prefetch or link
  preview could otherwise start a sync. The secret alone does not stop a forged form, because
  the secret is in the address (and so in the history); the CSRF token is only inside forms.
- **The CSRF token is per run, not per session.** The page has no sessions or cookies; like the
  secret, a new token each start is enough for one local user, and needs no state.
- **Background thread, not a subprocess.** It reuses the process's `User` and keeps the job's
  state in memory for the status route. `SyncJob` looks up `run_sync` when the sync starts, so
  tests can give it a fake run.
- **Polling, not server-sent events.** One small JSON request a second, with the lines not yet
  shown; it works through any proxy and needs nothing beyond `fetch`.
- **No UML change.** The page plays the `SyncCourseworkUI` boundary role the CLI plays; the
  sequence from `SyncCoursework` on is unchanged.

## Slice (f): setup from the page

Based on slice (c): it reuses the action rules, the CSRF token and `WebServer(user=...)`.

- `code/backend/src/canvas_getter/cli.py`: move the body of `set_schedule` into
  `change_schedule(user, every) -> (worked, line)`, which `set_schedule` prints. What the CLI
  prints is unchanged; a damaged config when turning the schedule off now gives the "Could not
  change the sync schedule" line instead of a traceback (it also catches `ValueError`).
- `code/backend/src/canvas_getter/web/setup_job.py` (new): `SetupJob`, one background scan at a time
  through `setup.available_courses` and `setup.scan_courses`, keeping each course as it is
  counted; `size_text` and `time_text` for the page.
- `code/backend/src/canvas_getter/web/server.py`: the Setup page, its three action routes (added to
  `_ACTION_PATHS`), the status and running-total routes, and a Setup link in the header.
- `code/backend/src/canvas_getter/web/templates/setup.html`, `static/js/setup.js` (new),
  `templates/sync.html` (a link to Setup), `static/css/style.css` (a few setup styles).
- `code/backend/tests/test_s3_10_web_setup.py` (new), `docs/TraceabilityMatrix.md` (the S3-10
  row names it).

Choices:

- **The running total is asked from the server**, not worked out in the script, so it is
  S3-14's `total_for` and the page cannot disagree with the CLI.
- **No speed probe on the page yet**: it is a real download that needs consent (see Known
  limits). Without it the scan reads only.
- **Only scanned ids are saved**: the form is checked against the last scan, never trusted.
- **No UML change**, as for (c): the page plays the setup boundary role the CLI plays.

## Rollback

Revert the pull request. `run_sync` can stay: the CLI prints the same either way.
