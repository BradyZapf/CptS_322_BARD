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
| (a) | Launch with one command or a double-click, and open the browser | done (#132) |
| (b) | Connect and disconnect from the page | done (#132) |
| (c) | Sync with live progress and the coverage report | done (its own PR) |
| (d) | Due and search | done by S3-11 (Due next and Search pages) |
| (e) | Erase with its confirmation and the revoke-the-token reminder | done (#132) |
| (f) | Setup: choose courses and parts with S3-14's estimates, and automatic sync | done |

(c) also lays the groundwork the later actions reuse: the POST rules, the CSRF token, and the
"actions only on the user's own page" rule.

## Acceptance criteria

### R1: Actions stay safe (all slices)

- The page still accepts only GET, except POST to an action route. Today the only action route
  are `/<secret>/sync`, the Setup actions `/<secret>/setup/scan`, `/setup/save` and
  `/setup/schedule`, and the account actions `/<secret>/connect`, `/disconnect` and `/erase` (#132). PUT, DELETE and PATCH are refused everywhere (405), and so is POST to any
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

### R3: Setup from the page (slice f)

- The header links to a Setup page; the Sync page links to it where it mentions the choices.
  It does what `bard setup` and `bard schedule` do, through the same S3-14 functions
  (`available_courses`, `scan_courses`, `total_for`, `User.save_choices`) and, for the
  schedule, `bard.cli.change_schedule`, which the `schedule` command now also uses. No setup
  logic is copied into the page.
- Scan my courses lists every term's courses and counts each one's files and size the way sync
  finds them (S3-14 R1). The scan runs in the background (Post/Redirect/Get): each course
  appears as it is counted, once a second with a same-origin script (`static/js/setup.js`)
  that writes plain text only. Without JavaScript the page shows the courses so far when it is
  reloaded. A second press while one runs does not start another and says so. The scan never
  downloads a file.
- When the scan ends, the page shows the courses grouped by term (current ones marked), with
  files, size and a rough time, or "Unknown" and the reason when a course could not be counted.
  The user chooses "all my current courses" (saved as `courses=None`, which follows new terms)
  or ticks courses, and ticks the parts to download. The running total updates as boxes change;
  the page asks the server, which uses `total_for`, and it says "at least" when a chosen course
  could not be counted.
- Save choices writes them with `User.save_choices`, keeping the URL, the token and the
  automatic-sync setting. Only ids the last scan listed are saved, so a forged form cannot save
  another course. Choosing courses before a scan, no course, no part, or no saved connection
  saves nothing and says why. The next sync, from the page or the scheduler, uses the choices.
- Automatic sync: off, every day or every week, through `change_schedule`; the page shows the
  scheduler's status and the same line the CLI prints, including its failure message. An
  unknown value is refused (400).
- Not connected: the scan button is disabled and the page says how to connect. A rejected token
  gives the CLI's message; Canvas out of reach says so; an unexpected error ends the scan with a
  plain message and shows no error text.
- The public demo has no Setup: the page says it is not available, and the Setup routes answer
  404. Course names and codes are escaped like every other value on the page.

### R4: Connect, disconnect and erase from the page (slices b and e, #132)

- The Setup page says whether BARD is connected, to which Canvas and as whom (the name Canvas
  gave at connect time, saved beside the token; never the token), and links to a Connect page.
  Nothing on the page tells the user to run a command.
- Connect: the school's Canvas address, a "Get my token" link that opens
  `<address>/profile/settings` in a new tab, three short steps, and the token in a password
  box. It goes through `cli.check_and_save_token`, the function `bard connect` uses: the address
  is cut down to `https://host` (a bare host name gets https; anything else is refused before
  Canvas is asked), the token is saved only after Canvas accepts it, a failed replace keeps the
  old token, and "could not reach Canvas" (ConnectionError, Timeout) and "did not answer like
  Canvas" (403, 500, ...) never say "rejected" (#17). A replace keeps the saved sync choices.
- The token is only in the POST body. It is never in an address, a redirect, a log line or a
  page sent back; after a failure the form keeps the address and asks for the token again.
- Disconnect goes through `cli.remove_token` (what `bard disconnect` says, including the
  revoke reminder); the archive is kept.
- Erase goes through the same checks as `bard erase`: an unsafe folder is refused first, the
  page lists what will be deleted (`cli.erase_preview`), nothing happens unless the user types
  yes, and every outcome but "nothing to erase" and "not confirmed" ends with the revoke
  reminder (`cli.erase_confirmed`). A partial erase lists what could not be removed and says
  the erase is not complete. The page's saved course scan is forgotten after an erase.
- Connect, disconnect and erase wait while a sync or a scan runs. They follow R1 (CSRF, Origin,
  secret) and do not exist on the public demo (404).

### R5: First-time setup as a wizard (#132)

- The Setup tab lists five steps, each with what is set now, and every step can be opened again
  at any time: **Welcome** (what BARD saves and where, and that BARD itself talks only to Canvas),
  **Connect** (R4), **Terms**, **Settings**, **First sync**. Every step page shows the steps
  with the current one marked, and Back / Next links.
- The first visit to the course list on the user's own page, when not connected and nothing is
  downloaded yet, opens the wizard's Welcome step. A user who disconnected but has an archive
  keeps the course list; the public demo never redirects.
- Connecting starts the course scan when none is saved, and lands on Terms.
- Terms: the scan (R3) is **saved** in the archive folder (`.setup-scan.json`, owner-only, no
  token) and loaded when the page starts, so the user scans once; later visits, even after a
  restart, show the saved terms and courses with when they were scanned and a Rescan button,
  and courses can be chosen and totalled from the saved scan. A missing or damaged file is
  treated as no scan. Erase removes it.
- Terms are listed newest first, read from names like "2026 Fall", "Spring 2026" or "2026
  Winter" (Winter, Spring, Summer, Fall/Autumn within a year); a name without a year comes after
  the dated ones and "No term" last. Each term shows its course count, files and size, is marked
  Current when it has current courses, and has a box that ticks or unticks all its courses
  (script; without it, tick courses one by one); the courses are behind "Show the courses".
- Save on Terms saves only the courses (`/setup/save`); Settings saves only the parts
  (`/setup/parts`) and the schedule. Each keeps the rest of the saved choices.
- First sync: a summary (Canvas account, courses with the running total, parts, automatic sync)
  with links back to each step, Start sync (the same job as the Sync tab), live progress, and
  when it finishes the page opens the course list (without a script, a link appears).
- A course chosen one by one from a past term is really synced: with chosen courses, sync looks
  them up among all of Canvas's courses (S3-14 change). "All my current courses" is unchanged.
- Terms asks one question, "Download all your past terms too? (one time)" (a box, off until
  ticked), saved with the courses as `SyncChoices.past_terms` (#115, S3-14 R2): every past-term
  course downloads on the next sync, then is not fetched again. The running total and the First
  sync summary include past terms when it is ticked; saving Settings keeps the answer.
- A rescan shows a past-term course already fully downloaded from the archive, marked "Already
  saved", without asking Canvas for it again (#114, S3-14 R1).

### R6: Settings step: OCR and search by meaning (#132, after #130)

- Settings shows what to download (the parts), automatic sync (R3), OCR, and one quiet line for
  search by meaning.
- **Search by meaning is always included and always on (#132 revised).** There is no setting
  for it (no switch on the page, no `SyncChoices.meaning`, no `bard semantic on|off`; an old
  saved `"meaning"` key is ignored). Its model (about 67 MB) downloads by itself, once, in the
  background, as soon as the user has connected: on Connect, and on any setup step while it is
  missing and no download of it ran yet in this page's run (`DownloadJob.start_meaning_if_missing`),
  with the same function as `bard semantic download`. While it runs the line shows progress
  ("23 of about 67 MB", from the bytes on disk) and that a sync before it finishes uses keyword
  search. Ready: "Search by meaning: ready." If it fails: the line says syncs still work and
  search finds the exact words until it is downloaded, shows why, and offers **Retry download**
  (a failure is not retried by itself). The First sync step shows the same line.
- **OCR**, written for a student who is not technical: why it is valuable (scans and photos of
  notes and slides become searchable; otherwise they are invisible to search and to their AI
  tool), when to consider it (lots of scans; a desktop or always-on computer), the cost (about
  2.5 GB in all, slow and CPU-heavy, a big first sync can take hours on a laptop), that it is
  still experimental, and a **Read more** link to the README's "Reading scanned files (OCR)"
  section on GitHub. Then two separate halves:
  - **Download:** a button that says the size first (about 1.7 GB) and runs `bard ocr
    download`'s own function (`ocr.download_and_check`) in the background, with live progress
    (`static/js/settings.js`, text only).
  - **On/off:** a saved setting, off by default and labelled "not recommended on laptops"
    (`ocr.LAPTOP_WARNING`). Downloading never turns it on.
  - Without OCR's Python packages there is no download button (409 if forced). Instead the
    page says step by step what to do: in the installed app (`sys.frozen`), that the app
    cannot run OCR and how to run the Python version of BARD with `.[ocr]` on the same archive;
    in a Python install, the pip commands.
- OCR's off reason (`ocr.OCR_OFF_HINT`) names the Setup page's Settings step first, and the
  commands second.
- `bard setup` keeps the saved schedule and OCR setting when it saves.

### R7: The launcher and idle shutdown (slice a, #132)

- `bard-launch` (a `[project.scripts]` entry; what the installers' desktop shortcut runs): if
  BARD's page for this archive is already running, it only opens the browser to it; if not, it
  starts the page on 127.0.0.1 on a free port, waits until it answers, and opens the browser.
- A running page is found through a state file beside the config (`web-<archive hash>.json`:
  port, process id, the address's secret part, archive), owner-only, and trusted only when its
  health address answers with this archive. A stale, damaged or other-archive file is
  replaced. The file is removed when the page stops.
- Idle shutdown, only for a page the launcher started (`bard-web` and the public demo never
  stop by themselves): every open page sends a heartbeat every 30 s while there was mouse,
  keyboard, touch or scroll activity in the last 5 minutes (`static/js/heartbeat.js`); the
  server stops when no heartbeat came for 5 minutes. So closing every BARD tab, or leaving them
  untouched, stops it. It never stops while a sync, a scan or a model download runs, and that
  work counts as activity. The timings are WebServer arguments, so tests use fractions of a
  second.
- A windowed app has no console: the launcher then writes Flask's log to `web.log` beside the
  config.

### R8: Installers (#132)

- One program per OS, Python bundled, built with PyInstaller (`packaging/bard.spec`, one
  folder; `pyinstaller` is the build-only `[build]` extra, never a runtime dependency). Search by
  meaning is bundled (fastembed, ONNX Runtime, NumPy, tokenizers, huggingface_hub, Pillow; about
  120 MB more unpacked); its model is not (setup downloads it, R6). OCR is not bundled
  (PyTorch is gigabytes); the Settings step explains what to do instead. The entry point calls
  `multiprocessing.freeze_support()` so the page's helper process works in the frozen app.
- Linux: `sh packaging/linux/build.sh` makes `dist/BARD-linux.tar.gz`; its `install.sh` (no
  sudo) puts the app in `~/.local/share/bard-app`, a menu entry in
  `~/.local/share/applications` and a shortcut on the Desktop; `install.sh --remove` takes
  them away and keeps the archive and settings. Built and smoke-tested locally.
- Windows: `BARD-setup.exe` (Inno Setup, `packaging/windows/bard.iss`), per user, no
  administrator prompt, Start menu entry and desktop shortcut. macOS: `BARD.dmg` holding
  `BARD.app` (`packaging/macos/build_dmg.sh`). Both are built only by
  `.github/workflows/installers.yml` (on a `v*` tag or by hand), which also builds and
  smoke-tests Linux and uploads all three. Unsigned: README.md explains the SmartScreen and
  Gatekeeper warnings.
- The program is the launcher (R7): double-clicked it opens the page for the same archive as
  `python -m bard` (`~/BARD`, or `BARD_HOME`/`BARD_CONFIG` if set); given a command it runs
  it, so automatic sync is scheduled as `BARD sync --quiet` (`schedule.sync_arguments`).
- A kill or logging out (SIGTERM) stops the page like Ctrl-C, so its state file is removed.

## Known limits of this slice

- Setup's one-file speed probe (S3-14 `measure_rate_from`) is not on the page: it downloads a
  real file and needs the user's consent, so the page's times use S3-14's rough 1 MB/s rate and
  say so. `bard setup` still offers the probe.
- The saved scan is not redone by itself: new courses show up after Rescan.
- The sync runs inside the page's process: closing `bard-web` mid-sync stops it. What was saved
  stays, as with an interrupted CLI sync.

## Depends on / provides

- Depends on: `SyncCoursework` and the coverage report (through `bard.cli.run_sync`),
  `User.load_connection` and `load_choices` (S3-14), the scheduler lock (`schedule.acquire_lock`,
  S3-14), and S3-11's shared layout.
- Slice (f) depends on S3-14's setup functions, `User.save_choices`/`load_choices`, and the
  scheduler (`bard.schedule` through `bard.cli.change_schedule`).
- Provides: the action rules (R1) and `WebServer(user=...)` for slices (a), (b) and (e).
  `bard.cli.run_sync` and `SyncOutcome` for any other front end.
