# S3-10 Move off the CLI: requirements

**Covers:** NFR-05, FR-01, FR-02, FR-05, FR-06, FR-10

**User story.** As a student who doesn't use a terminal, I need to do everything (connect, sync,
see what's due, search, erase) from a graphical interface, so that I can use the app without
typing commands.

**Gherkin:** `features/using_canvas_getter_without_a_terminal.feature`.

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
- Actions exist only on the user's own page: `canvas-getter-web` gives the page the `User` only
  when it listens on 127.0.0.1. The public demo (another address) gets no user and can only
  browse; its Sync page says syncing is not available, and the action routes answer 404.
- No response, header or log line from the page contains the Canvas token. The page never
  reads it: actions call backend functions that load the connection themselves.
- The S2-09 tests are updated on purpose, not weakened: AC-6 names the one exception, and a new
  S2-09 test checks the action refuses a POST without the CSRF token.

### R2: Sync from the page (slice c)

- The header links to a Sync page. Its Sync now button starts a sync with the saved connection
  and the choices from setup (S3-14), and the page shows progress while it runs, then the report
  and the coverage report.
- The sync is `canvas_getter.cli.run_sync`, the function the `sync` command now also uses, so the
  page shows exactly the report the CLI prints and no logic is copied.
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

- The header links to a Setup page; the Sync page links to it where it mentions the choices. It
  does what `canvas-getter setup` and `canvas-getter schedule` do, through the same S3-14
  functions (`available_courses`, `scan_courses`, `total_for`, `User.save_choices`) and, for the
  schedule, `canvas_getter.cli.change_schedule`, which the `schedule` command now also uses. No
  setup logic is copied into the page.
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

- The Setup page says whether Canvas Getter is connected, to which Canvas and as whom (the name
  Canvas gave at connect time, saved beside the token; never the token), and links to a Connect
  page. Nothing on the page tells the user to run a command.
- Connect: the school's Canvas address, a "Get my access key" link that opens
  `<address>/profile/settings` in a new tab, three short steps, and the token in a password box
  (R9 says how the page words it). It goes through `cli.check_and_save_token`, the function
  `canvas-getter connect` uses: the address is cut down to `https://host` (a bare host name gets
  https; anything else is refused before Canvas is asked), the token is saved only after Canvas
  accepts it, a failed replace keeps the old token, and "could not reach Canvas" (ConnectionError,
  Timeout) and "did not answer like Canvas" (403, 500, ...) never say "rejected" (#17). A replace
  keeps the saved sync choices.
- The token is only in the POST body. It is never in an address, a redirect, a log line or a
  page sent back; after a failure the form keeps the address and asks for the token again.
- Disconnect goes through `cli.remove_token` (what `canvas-getter disconnect` says, including the
  revoke reminder); the archive is kept.
- Erase goes through the same checks as `canvas-getter erase`: an unsafe folder is refused first,
  the page lists what will be deleted (`cli.erase_preview`), nothing happens unless the user types
  yes, and every outcome but "nothing to erase" and "not confirmed" ends with the revoke reminder
  (`cli.erase_confirmed`). A partial erase lists what could not be removed and says the erase is
  not complete. The page's saved course scan is forgotten after an erase.
- Connect, disconnect and erase wait while a sync or a scan runs. They follow R1 (CSRF, Origin,
  secret) and do not exist on the public demo (404).

### R5: First-time setup as a wizard (#132)

- The Setup tab lists six steps, each with what is set now, and every step can be opened again at
  any time: **Welcome** (what Canvas Getter saves and where, and that the app itself talks
  only to Canvas), **Folder** (R11), **Connect** (R4), **Terms**, **Settings**, **First sync**. Every
  step page shows the steps with the current one marked, and Back / Next links.
- The first visit to the course list on the user's own page, when not connected and nothing is
  downloaded yet, opens the wizard's Welcome step. A user who disconnected but has an archive
  keeps the course list; the public demo never redirects.
- Connecting starts the course scan when none is saved and stays on Connect, saying who is
  connected, with a Next button to Terms (R9).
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
- Save on Terms saves only the courses (`/setup/save`); Settings saves the parts, the schedule
  and OCR's on/off with one Save (`/setup/settings`, R9). Each keeps the rest of the saved
  choices. (`/setup/parts`, `/setup/schedule` and `/setup/feature` still answer, and stay on
  Settings, but the page no longer uses them.)
- First sync: a summary (Canvas account, courses with the running total, parts, OCR, automatic
  sync, the folder it saves to) with links back to each step, Start sync (the same job as the
  Sync tab), a progress bar, and when it finishes the step stays with "Setup complete" (R9).
- A course chosen one by one from a past term is really synced: with chosen courses, sync looks
  them up among all of Canvas's courses (S3-14 change). "All my current courses" is unchanged.
- Terms is one choice: "My current courses", "My current courses and every past term", or "Let me
  pick". The term and course boxes show only for the last one. The past-terms answer is saved with the courses as `SyncChoices.past_terms` (#115, S3-14 R2): every past-term
  course downloads on the next sync, then is not fetched again. The running total and the First
  sync summary include past terms when that is chosen; saving Settings keeps the answer.
- A rescan shows a past-term course already fully downloaded from the archive, marked "Already
  saved", without asking Canvas for it again (#114, S3-14 R1).

### R6: Settings step: OCR and search by meaning (#132, after #130)

- Settings shows what to download (the parts), automatic sync (R3), OCR, and one quiet line for
  search by meaning.
- **Search by meaning is always included and always on (#132 revised).** There is no setting for
  it (no switch on the page, no `SyncChoices.meaning`, no `canvas-getter semantic on|off`; an old
  saved `"meaning"` key is ignored). Its model (about 67 MB) downloads by itself, once, in the
  background, as soon as the user has connected: on Connect, and on any setup step while it is
  missing and no download of it ran yet in this page's run
  (`DownloadJob.start_meaning_if_missing`), with the same function as
  `canvas-getter semantic download`. While it runs the line shows progress ("23 of about 67 MB",
  from the bytes on disk) and that a sync before it finishes uses keyword search. Ready: "Search
  by meaning: ready." If it fails: the line says syncs still work and search finds the exact words
  until it is downloaded, shows why, and offers **Retry download** (a failure is not retried by
  itself). The First sync step shows the same line.
- **OCR**, written for a student who is not technical: why it is valuable (scans and photos of
  notes and slides become searchable; most people skip it), and, folded under "Is it worth it for
  me?", when to consider it, the cost in time, that it is experimental, and a **Read more** link to
  `docs/guide/ocr.md`. Then **Off** (the default) or an engine (#136):
  - **Light (best for laptops)**: RapidOCR, inside the installer, nothing to download. The page
    says it often misreads handwriting but finds the right page, which a connected AI app that can
    read pictures can then open itself.
  - **Accurate (best for a desktop or server)**: offered only where its packages are installed
    (a Python install). The installed app says it is coming in a later update.
  - **One click sets up** ("Set up Light" / "Download"): saves the pick (`ocr-engine` beside the
    config) and turns OCR on, downloads if needed (saying first if there is no room), and checks on
    a drawn page. "Ready" only if the check passed; an unfinished or failed setup says so and offers
    the button again. Nothing is downloaded without the click and never during a sync. (This
    replaces "downloading never turns it on".) The First sync step names the engine and, while a
    setup still runs, says to wait or start without reading scans.
  - **Time limit** per sync: 1 hour (default), 3 hours, no limit. When it is up the sync finishes
    normally; finished pages are kept (`.ocr-pages/` beside the file) and the next sync continues,
    also inside one PDF, never reading a page twice. No page cap per file. Current courses are read
    before past ones, and a past course with pages left is visited again. The sync report and
    Coverage say how many pages are left, not as an error.
  - **Estimate**, apart from the sync estimate, only with OCR on: pages waiting, hours at this
    computer's measured speed, and days or weeks at the time limit; more than about a week says
    this computer is probably not a good fit and names the alternatives. Before any scan is
    queued it gives the time per 100 pages.
  - With neither engine there is no button and no switch (409 if forced; a saved "on" can still be
    turned off), one sentence, Read more, never terminal steps.
- OCR's off reason (`ocr.OCR_OFF_HINT`) names the Setup page's Settings step first, and the
  commands second.
- `canvas-getter setup` keeps the saved schedule and OCR setting when it saves.

### R7: The launcher and idle shutdown (slice a, #132)

- `canvas-getter-launch` (a `[project.scripts]` entry; what the installers' desktop shortcut
  runs): if Canvas Getter's page for this archive is already running, it only opens the browser to
  it; if not, it starts the page on 127.0.0.1 on a free port, waits until it answers, and opens
  the browser.
- A running page is found through a state file beside the config (`web-<archive hash>.json`:
  port, process id, the address's secret part, archive), owner-only, and trusted only when its
  health address answers with this archive. A stale, damaged or other-archive file is
  replaced. The file is removed when the page stops.
- The same address every launch (#132), so a bookmark works whenever Canvas Getter runs: the port
  and secret are kept in `web-address-<archive hash>.json` beside the config (owner-only, kept
  when the page stops) and reused; a port taken by another program gets a free one and keeps the
  secret. A missing or damaged file gets a new secret.
- Idle shutdown, only for a page the launcher started (`canvas-getter-web` and the public demo
  never stop by themselves): every open page sends a heartbeat every 30 s while there was mouse,
  keyboard, touch or scroll activity in the last 5 minutes (`static/js/heartbeat.js`); the server
  stops when no heartbeat came for 5 minutes. So closing every Canvas Getter tab, or leaving them
  untouched, stops it. It never stops while a sync, a scan or a model download runs, and that work
  counts as activity. A page left open checks as soon as someone uses it again, and if Canvas
  Getter has stopped (two checks with no answer) it covers itself with "Canvas Getter has closed":
  it closed after 5 minutes without use, open it again from the shortcut (#132), instead of the
  browser's "This site can't be reached" on the next click. The timings are WebServer arguments,
  so tests use fractions of a second.
- A windowed app has no console: the launcher then writes Flask's log to `web.log` beside the
  config.

### R8: Installers (#132)

- One program per OS, Python bundled, built with PyInstaller (`packaging/canvas-getter.spec`, one
  folder; `pyinstaller` is the build-only `[build]` extra, never a runtime dependency). Search by
  meaning is bundled (fastembed, ONNX Runtime, NumPy, tokenizers, huggingface_hub, Pillow; about
  120 MB more unpacked); its model is not (setup downloads it, R6). OCR is not bundled
  (PyTorch is gigabytes); the Settings step explains what to do instead. The entry point calls
  `multiprocessing.freeze_support()` so the page's helper process works in the frozen app.
- Linux: `sh packaging/linux/build.sh` makes `dist/CanvasGetter-linux.tar.gz`; its `install.sh` (no
  sudo) puts the app in `~/.local/share/canvas-getter-app`, a menu entry in
  `~/.local/share/applications` and a shortcut on the Desktop; `install.sh --remove` turns
  automatic sync off, takes them away and keeps the archive and settings. Updating or removing is
  refused, changing nothing, while the program is running. Built and smoke-tested locally.
- Windows: `CanvasGetter-setup.exe` (Inno Setup, `packaging/windows/canvas-getter.iss`), per user,
  no administrator prompt, Start menu entry and desktop shortcut. Updating closes a running app
  without asking for a restart; uninstalling closes it, turns automatic sync off and keeps the
  archive and settings. macOS: `CanvasGetter.dmg`
  holding `CanvasGetter.app` (`packaging/macos/build_dmg.sh`), built twice: for Apple chips
  (`macos-latest`, artifact `CanvasGetter-macOS-apple-chip`) and for Intel Macs (`macos-15-intel`,
  artifact `CanvasGetter-macOS-intel`; GitHub retired `macos-13`). Both are built only by
  `.github/workflows/installers.yml` (on a `v*` tag or by hand), which also builds and smoke-tests
  Linux and uploads all three. The Windows smoke test updates over a running app, turns
  automatic sync on and off in the real Task Scheduler and uninstalls. Unsigned: README.md explains the SmartScreen and Gatekeeper
  warnings.
- The program is the launcher (R7): double-clicked it opens the page for the same archive as
  `python -m canvas_getter` (`~/Canvas Getter`, or `CANVAS_GETTER_HOME`/`CANVAS_GETTER_CONFIG` if
  set); given a command it runs it, so automatic sync is scheduled as `CanvasGetter sync --quiet`
  (`schedule.sync_arguments`).
- A kill or logging out (SIGTERM) stops the page like Ctrl-C, so its state file is removed.
- Automatic sync on Windows is a Task Scheduler XML file in UTF-16, every value escaped, that also
  runs on battery.
- On a `v*` tag the `release` job puts the downloads on the Releases page (#138) as
  `CanvasGetter-setup.exe`, `CanvasGetter-linux.tar.gz`, `CanvasGetter-Mac-apple-chip.dmg`,
  `CanvasGetter-Mac-intel.dmg` and `SHA256SUMS.txt`, with `docs/releases/v<version>.md` as the
  notes. The tag must match `__version__`; a tag with a dash is a pre-release. It needs the Windows
  installer; a Linux or Mac build that failed or was cancelled is left out with a warning, and
  running it again adds the missing files.

### R9: Everything is expected (#132, Ryan's try and the first-time student walkthrough)

No step moves on by itself, and nothing happens out of nowhere without visible feedback.

- **Connect** stays on Connect after a good key: "Connected to <address> as <name>", a note that
  the course count has started, and Next: choose terms. The page calls the token an **access key**
  ("token", Canvas's word, said once), says that anyone with it can use
  Canvas as the student and that Canvas Getter only reads, suggests an expiry date (the page says when it
  stops working), says to paste any Canvas link from the browser (the address is cut down to its
  first part; the script shows "Canvas Getter will use: ..."), and has "I don't see + New Access
  Token" help (the school turned keys off). "Get my access key" with no address says to paste it
  first and focuses the box instead of doing nothing. A rejected key gets the likely reasons
  (`cli.REJECTED_REASONS`: partly copied, expired or deleted, keys turned off), the same in the
  CLI. "Show the key" shows the pasted key.
- **Search by meaning's download** says what it is when it starts (on Connect, Settings and
  First sync): a small helper, about 67 MB, once, so "late work" also finds "extension
  policy". A failure says what to click, never an exception name.
- **Terms**: the course and term boxes are never greyed out; ticking one chooses "Only the terms
  and courses I tick" and says so. With the choices form there is one way forward, "Save and
  continue: settings", which saves first; no link leaves without saving.
- **Settings**: one form, one **Save** (stays on Settings with "Saved") and **Save and continue:
  first sync** (saves, then moves on). A schedule is sent to the computer's scheduler only
  when it changed. Nothing to download -> nothing saved. OCR cannot be turned on where it cannot
  run (R6).
- **First sync**: a progress bar (courses and files done of the total, then "Making your files
  searchable"), read from the sync's own progress lines; the raw log is under Details. When it
  finishes, the step reloads itself once and stays: "Setup complete", the folder it saved to,
  each course (name and code) with what was saved now and what Canvas listed, what it could not
  get (or "Nothing was blocked or skipped"), OCR and automatic sync, **Open folder** and **See
  my courses**. It never opens another page by itself. The summary says a count once ("1 chosen
  course: 2 files", not "1 chosen course: 1 course: 2 files") and lists OCR and "Saving to".
- **Open folder** (POST `/<secret>/open-folder`, CSRF like every action, only on this computer's
  own page; 404 on the public demo) opens the archive folder, never a path from the request,
  in the OS file manager (`os.startfile`, `open`, `xdg-open`, the folder as one argument); a
  failure says so. The course list has it too, with the folder's path.
- **Course list**: each course's name with its code (names from the saved scan and this page's
  last sync), and "Last synced" from this page's last sync for courses it read, so a course with
  only files is not "unknown" right after it was synced.
- **Access key stopped working**: when this page's sync or scan finds Canvas no longer accepts
  the saved key, every page shows a banner with a link to make a new one and connect again,
  until the user reconnects.
- **Demo** (`deploy/demo_first_setup.py` only): the fake Canvas answers 0.6 s slower per
  request while a sync runs (`--delay`), so the demo's first sync takes about 15 to 20 seconds
  and the bar visibly fills; its pretend downloads count up to the real sizes. The real app and
  the tests have no delay.

### R10: The rest of the walkthrough, and how the last sync ended (#132)

- **Only Setup until something is downloaded.** On the user's own page, while the archive has no
  course, the header shows the Setup tab only: no other tabs and no search box, which would all
  be empty. They appear once a course is on disk. The public demo always has them.
- **Welcome** lists what the student will need: Canvas open and signed in, about 2 minutes to
  make an access key, an internet connection.
- **Automatic sync** says when it runs, the scheduler's own times (every day at 8 AM, or every
  Monday at 8 AM), and what happens when the computer was asleep or off then.
- **How the last sync ended** is written by every sync (`cli.run_sync`: the page,
  `canvas-getter sync`, the scheduler) to `last-sync.json` beside the config: running, done,
  failed or key rejected, the process id, when it started and ended. Owner-only; never a token, a
  course or an error text. A failure to write it never stops a sync. "Running" with no such
  process means the sync was cut off. A sync that raised, or could not get the course list, is
  failed; the page then says Canvas did not send the course list, never "Setup complete".
- Every page of the user's own page shows a banner, with a link to Sync, when the last sync was
  cut off or failed, unless it was this page's own (its step already says so) or one is running.
  A rejected key found by any sync shows the access-key banner (R9) until a new key is accepted.
- **Erase** says in plain words what goes (the folder and how many saved courses, the access key
  and settings), with the full list of files under it. The checks of R4 are unchanged. Erase
  also removes `last-sync.json`.
- **Demo** (`deploy/demo_first_setup.py` only): any address but the demo's own answers "Could not
  reach Canvas", as in the real app, instead of a server error.

### R11: The user chooses where the coursework is saved (#132)

- **Folder step**, between Welcome and Connect: the suggested folder (`~/Canvas Getter`) is filled in. The
  user keeps it, types another address, or presses **Choose folder**, which opens the computer's own
  folder window and only fills in the box. **Use this folder** saves and stays, saying where the
  coursework goes, how many saved courses are already there, and to keep the folder where it is.
- **What may be chosen** (`archive_folder.check`): a new folder, an empty one, or an archive Canvas Getter
  made (its `index.db` has Canvas Getter's search table). Refused, with a `Canvas Getter` folder inside it offered when that
  would work: a folder with other files, a whole drive, the home folder and those around it, the
  shared folders (Documents, Desktop, Downloads, ...) even when empty, Canvas Getter's settings folder, and a
  folder inside another archive. Erase deletes this folder, so none of these may ever be it.
- The choice is saved in `archive-folder.json` beside the config (owner-only), so it survives
  disconnecting. The page, every command, the scheduled sync and the AI connector use it.
  `CANVAS_GETTER_HOME` still wins, and then the step says so and is locked.
- **Changing it later** (Settings, First sync and the Setup tab link here) moves no files. It waits
  while a sync or scan runs, here or in the scheduler. The course scan is kept, and the shortcut
  and a bookmark still open the same page.
- **A chosen folder that is missing** (moved, renamed, drive unplugged) is never made again empty:
  syncs and commands stop and say so, the archive pages lead to the Folder step, and the AI
  connector does not start. A damaged choice is treated the same, never as "nothing chosen".
- **Erase** checks a chosen folder again: it refuses one that is missing or holds files that are not
  Canvas Getter's. After an erase the default folder is back in use.
- On a drive that cannot limit who reads a folder, the step says so.
- The demo only accepts folders inside its throwaway home. The public demo has no Folder step.

### R12: "Use it with AI", for any AI tool

- The page (`/<secret>/ai`, only the user's own page) says first that Canvas Getter has no AI and
  sends nothing itself, that what an AI tool reads goes to its maker, and to check class rules.
  It offers, in this order: any chatbot, the Claude app, the ChatGPT desktop app, coding tools.
- **Any chatbot**: each saved course downloads as one `.txt` file that starts with an instruction
  to the AI, holds assignments, pages, announcements and the text of PDF and Word files (each
  under a heading naming its source) and lists the files with no readable text. Discussions and
  the student's submitted files are only in it when ticked. Over 30 MB or 500,000 words it comes
  as numbered parts with a button each. No JavaScript is needed, the file name is safe on
  Windows, and the file holds no token, page address or Canvas file-link key.
- **Claude app**: a `canvas-getter.mcpb` made when asked for (manifest 0.3, a Node starter for
  the installed connector by its full path, which says so if the program has moved). The
  settings to paste stay, folded under "If that does not work".
- **ChatGPT desktop app**: the program address to copy and the steps. **Coding tools**: links for
  VS Code, Cursor and LM Studio, lines for Claude Code and Codex, and the open-the-folder way.
- Without the connector, the last three say why (run from code, broken install, or a Mac app
  not yet in Applications).

## Known limits of this slice

- #132: a running AI connector keeps the folder it started with; the step says to restart the AI tool.
- #132: files the user adds to a Canvas Getter folder themselves are deleted by Erase (it lists them first).

- Setup's one-file speed probe (S3-14 `measure_rate_from`) is not on the page: it downloads a
  real file and needs the user's consent, so the page's times use S3-14's rough 1 MB/s rate and
  say so. `canvas-getter setup` still offers the probe.
- The saved scan is not redone by itself: new courses show up after Rescan.
- The sync runs inside the page's process: closing `canvas-getter-web` mid-sync stops it. What was
  saved stays, as with an interrupted CLI sync.
- #132: a cut-off sync is recognised by its process id. If another program has that id by then,
  the sync counts as running and no banner shows until the next sync.
- #132: nothing shows on screen between clicking the shortcut and the browser opening (a few
  seconds); the README says so.
- #132: "Last synced" for a course with only files (nothing rewritten on disk when nothing
  changed) is known only for courses this page's last sync read; otherwise it stays "unknown".
- #132: the first-sync progress bar reads the text lines `SyncProgress` writes; a test runs a
  real sync through it, so a changed line format fails there.

## Depends on / provides

- Depends on: `SyncCoursework` and the coverage report (through `canvas_getter.cli.run_sync`),
  `User.load_connection` and `load_choices` (S3-14), the scheduler lock (`schedule.acquire_lock`,
  S3-14), and S3-11's shared layout.
- Slice (f) depends on S3-14's setup functions, `User.save_choices`/`load_choices`, and the
  scheduler (`canvas_getter.schedule` through `canvas_getter.cli.change_schedule`).
- Provides: the action rules (R1) and `WebServer(user=...)` for slices (a), (b) and (e).
  `canvas_getter.cli.run_sync` and `SyncOutcome` for any other front end.
