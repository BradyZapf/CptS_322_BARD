# S3-10 Move off the CLI: plan (slice c, sync)

Based on S3-11 (#<S3-11 PR>): it uses S3-11's shared layout, templates and static folder.

## Scope

A Sync button on the local page with live progress and the coverage report, and the POST rules
every later action reuses. No new dependency, no Canvas write, no change to what a sync does.

## Files

- `code/backend/src/bard/cli.py`: move the sync-and-report steps of `start_sync` into
  `run_sync(user, progress, term) -> SyncOutcome`, which `start_sync` now calls. What the CLI
  prints is unchanged.
- `code/frontend/src/bard_web/sync_job.py` (new): `SyncJob`, one background sync at a time,
  holding the scheduler lock, keeping progress lines and the outcome.
- `code/frontend/src/bard_web/server.py`: the action rules in `_check_secret` (POST only to
  action routes, CSRF token, Origin), `WebServer(user=...)`, the Sync page, the start route and
  the status route, and a Sync link in the header.
- `code/frontend/src/bard_web/__main__.py`: give the page the `User` only when it listens on
  127.0.0.1.
- `code/frontend/src/bard_web/templates/sync.html`, `static/js/sync.js` (new),
  `static/css/style.css` (a few sync styles).
- `code/backend/tests/test_s3_10_move_off_cli.py` (new).
- `code/backend/tests/test_s2_09_web_security.py`: AC-6 updated on purpose, one new test.
- `features/using_bard_without_a_terminal.feature` (new, the issue's Gherkin as written),
  `docs/TraceabilityMatrix.md` (one row), `specs/features/S3-10-move-off-cli/`.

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

## Rollback

Revert the pull request. `run_sync` can stay: the CLI prints the same either way.
