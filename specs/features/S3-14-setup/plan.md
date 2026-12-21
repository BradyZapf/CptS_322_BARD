# S3-14 First-run setup and automatic sync: plan

## Scope

Build the S3-14 backend and thin CLI for first-run course selection, estimates, and PB-04
automatic sync. The local page in #77 calls these functions later. Do not add a network service,
a dependency, a Canvas write request, or a real scheduler test.

## Files

- `code/backend/src/canvas_getter/models.py`: add default-only `CourseEstimate` and `StorageTotal`
  (and `CourseEstimate.stored`, default False, for #114).
- `code/backend/src/canvas_getter/setup.py`: choices (including `past_terms`), all-term course
  listing, sync-style file discovery estimates, stored past-term courses served from the archive
  (`stored_courses`, #114), the one-file speed probe, and the running total across selected
  courses.
- `code/backend/src/canvas_getter/user.py`: atomic config choices round-trip.
- `code/backend/src/canvas_getter/canvas_connection.py`: all-term listing, one Files-list
  estimator call, and a selected-parts argument.
- `code/backend/src/canvas_getter/sync.py`: skip unselected courses and pass selected parts;
  resolve a chosen past-term course against all terms and download it once (one-time inactive
  sync).
- `code/backend/src/canvas_getter/search_index.py`: a `done_courses` table marking a past-term
  course's one-time download (with its file count, bytes and parts), so later syncs skip it and
  setup can read it without creating index.db (`read_done_courses`).
- `code/backend/src/canvas_getter/schedule.py`: current-user Linux, macOS, and Windows scheduler
  entries, status, and overlap lock.
- `code/backend/src/canvas_getter/cli.py`: `setup` (with the one-time past-terms question and stored
  courses shown from the archive), `schedule`, and `sync --quiet`.
- `code/backend/tests/fakes.py`: only if a new fake case becomes necessary.
- `code/backend/tests/test_s3_14_setup.py`: choices, old config, estimates, sync wiring,
  scheduler output, lock, and token safety tests.
- `features/first_run_setup_and_automatic_sync.feature`, `docs/TraceabilityMatrix.md`, and
  `docs/ProjectManagement/SprintBacklog.md`: behavior and traceability.
- `specs/features/S3-14-setup/`: requirements, plan, validation.
- `code/backend/demo_setup.py`: an offline demo of the setup flow against the in-memory
  FakeCanvas (no real Canvas, no network), for showing the feature before the web page exists.
  Not imported by the package and not a test.

## Implementation choices

The estimate counts files the way sync does, through `get_course_items` (Files list, module
File items, and `/files/<id>` links), so a course that hides its Files tab but posts files
through modules or links is counted correctly rather than shown as empty. Duration uses a
bytes/second rate: the conservative local fallback (1 MB/s) by default, or a rate measured by
`measure_rate`. A course with no files has no duration. estimate_all scans every course in one
full discovery pass with no time cap, reporting per-course progress, because this is the same
read work sync does and it must finish, not time out; it runs once at setup. The probe
downloads exactly one file, the smallest the user's choices would sync, after the CLI
asks for consent; it never downloads a file outside the chosen courses and parts, and discards
the bytes after timing. No in-scope file, a blocked or locked file, or a failed download falls
back to the conservative rate and marks `CourseEstimate.rate_measured` False.

For automatic sync, Windows uses an XML task with `StartWhenAvailable` so a run missed while the
machine was off or asleep catches up; macOS launchd and the Linux user systemd timer
(`Persistent=true`) already catch up. The Linux crontab fallback does not, a documented
limitation.

A full default choices object preserves the old direct `SyncCoursework` call shape. The sync
passes a parts filter only when the user turned a part off, reducing conflicts with #103, #104,
#108, and #110 in `sync.py` and `canvas_connection.py`.

## Rollback

`canvas-getter schedule off` removes Canvas Getter's user scheduler entry. Removing the feature
branch restores pre-S3-14 behavior. No scheduler or token is changed during automated tests.
