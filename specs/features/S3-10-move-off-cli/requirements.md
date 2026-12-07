# S3-10 Move off the CLI: requirements

**Covers:** NFR-05, FR-01, FR-02, FR-05, FR-06, FR-10

**User story.** As a student who doesn't use a terminal, I need to do everything (connect, sync,
see what's due, search, erase) from a graphical interface, so that I can use the app without
typing commands.

**Gherkin:** `features/using_bard_without_a_terminal.feature`.

**Decision.** Extend the local web page (it exists and runs on all three OSes) rather than build
a desktop window. Actions use POST to their own route, guarded as R1 says.

## The stack

The issue suggests splitting the story. Each slice is one pull request on top of the last:

| Slice | What | Status |
|---|---|---|
| (a) | Launch with one command or a double-click, and open the browser | later |
| (b) | Connect and disconnect from the page | later |
| (c) | Sync with live progress and the coverage report | **this PR** |
| (d) | Due and search | done by S3-11 (Due next and Search pages) |
| (e) | Erase with its confirmation and the revoke-the-token reminder | later |

(c) also lays the groundwork the later actions reuse: the POST rules, the CSRF token, and the
"actions only on the user's own page" rule.

## Acceptance criteria

### R1: Actions stay safe (all slices)

- The page still accepts only GET, except POST to an action route. Today the only action route
  is `/<secret>/sync`. PUT, DELETE and PATCH are refused everywhere (405), and so is POST to any
  other route.
- An action POST is refused (403) unless it carries this run's CSRF token: a fresh random value
  each time the page starts, put in every action form as a hidden field and compared in constant
  time. It is not the secret, and it is not in any address.
- When the browser sends an `Origin` header, it must be the page's own origin (403 otherwise).
- The secret in the address is still required: a request without it is refused.
- Actions exist only on the user's own page: `bard-web` gives the page the `User` only when it
  listens on 127.0.0.1. The public demo (another address) gets no user and can only browse;
  its Sync page says syncing is not available, and the action routes answer 404.
- No response, header or log line from the page contains the Canvas token. The page never
  reads it: actions call backend functions that load the connection themselves.
- The S2-09 tests are updated on purpose, not weakened: AC-6 names the one exception, and a new
  S2-09 test checks the action refuses a POST without the CSRF token.

### R2: Sync from the page (slice c)

- The header links to a Sync page. Its Sync now button starts a sync with the saved connection
  and the choices from setup (S3-14), and the page shows progress while it runs, then the report
  and the coverage report.
- The sync is `bard.cli.run_sync`, the function the `sync` command now also uses, so the page
  shows exactly the report the CLI prints and no logic is copied.
- The button returns at once (Post/Redirect/Get) and the sync runs in the background. The page
  fetches new progress lines once a second with a same-origin script (`static/js/sync.js`) that
  writes plain text only. Without JavaScript the page still shows the progress so far and the
  report when it is reloaded.
- One sync at a time: pressing Sync while one runs does not start another and says so. The
  scheduler's lock (S3-14) is held for the whole sync, so a web sync and a scheduled sync never
  run together; if a scheduled sync holds it, the page says to try again when it has finished.
- Not connected: the button is disabled and the page says how to connect. Canvas rejecting the
  saved token: the page gives the CLI's message (S2-17) and how many items were kept. An
  unexpected error ends the job with a plain message, releases the lock, and shows no error
  text (which might contain anything).
- Progress lines and reports are escaped like every other value on the page.

## Known limits of this slice

- Connecting is still `python -m bard connect` (slice b), and the token-rejected message still
  names `bard connect --replace`, until slice (b) gives the page a Connect form.
- The page does not start on its own or open the browser yet (slice a).
- The sync runs inside the page's process: closing `bard-web` mid-sync stops it. What was saved
  stays, as with an interrupted CLI sync.

## Depends on / provides

- Depends on: `SyncCoursework` and the coverage report (through `bard.cli.run_sync`),
  `User.load_connection` and `load_choices` (S3-14), the scheduler lock (`schedule.acquire_lock`,
  S3-14), and S3-11's shared layout.
- Provides: the action rules (R1) and `WebServer(user=...)` for slices (a), (b) and (e).
  `bard.cli.run_sync` and `SyncOutcome` for any other front end.
