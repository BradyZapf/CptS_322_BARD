# S3-14 First-run setup and automatic sync: requirements

**Covers:** FR-02, FR-04, NFR-06, NFR-07

**User story.** As a student setting up Canvas Getter, I want to select the courses and content I
want downloaded and optionally schedule that same read-only sync, so that my archive stays
current without repeated setup or unnecessary downloads.

**Gherkin:** `features/first_run_setup_and_automatic_sync.feature`.

## Acceptance criteria

### R1: Course setup and estimates

- `canvas-getter setup` lists all Canvas terms through `available_courses(conn)`, grouped by term
  in its output. The course list shows each course's file count and total bytes, found the way
  sync finds files, so the numbers match what sync will download.
- `estimate(conn, course)` counts a course's files the way sync does, through
  `get_course_items` (the Files list, File items in modules, and `/files/<id>` links in
  assignment, page, announcement and syllabus HTML), so the count and total bytes match what
  sync will download. A course that hides its Files tab but posts files through modules is
  counted correctly, where the Files list alone would read zero. Its duration (`duration`, the
  one helper `estimate`, `scan_courses` and `retime` share, #125) is a request round trip per
  file (`REQUEST_SECONDS` = 0.5 s, spread over `PARALLEL_DOWNLOADS` = 4, sync's own worker
  count) plus the bytes at a bytes/second rate: a conservative fallback by default, or a rate
  measured by `measure_rate` when the user allowed the speed probe. `rate_measured` on `CourseEstimate` records which was
  used. A course with no files has no duration, so it is not shown with a misleading time.
- `measure_rate(conn, courses, choices)` measures real download speed by downloading exactly one
  file: the largest file up to `PROBE_MAX_BYTES` (5 MB) the user's choices would actually sync
  (a selected course with the `files` part on), or the smallest when every file is bigger
  (#125: a tiny file times the round trip, not the transfer, and made 2 GB look like 17,800 h). It downloads nothing outside the user's chosen courses and parts, discards
  the bytes after timing, and returns `None` (so the estimate falls back to the conservative
  rate) when there is no in-scope file, the file is blocked or locked, or the download fails.
  The CLI asks for consent before any download; declining keeps the rough estimate.
- The CLI's per-course times list only the chosen courses, under the numbers the course list
  showed (#125). Course numbers may be separated by commas and/or spaces; a bad answer (not a
  number, or a number outside the list) or an unknown part says why and asks again, so the slow
  scan never runs twice.
- An inaccessible or timed-out Files list is **unknown**, never zero. Setup continues with the
  other courses.
- A past-term course already fully stored in the archive (see R2) is not scanned in Canvas again
  (#114). `stored_courses(archive_dir, active_ids)` reads the stored courses from the archive's
  `index.db` without creating it (setup before the first sync finds none), and
  `scan_courses(..., stored=...)` serves such a course's estimate from it: the stored file count
  and bytes, `CourseEstimate.stored=True`, and no time, since nothing is left to download. It is
  left out of the files the speed probe picks from. `total_for` counts its files and bytes but no
  time. `canvas-getter setup` passes its archive's stored courses and labels them "already saved".
- The estimate pass scans every course in one full discovery pass (the same read work as sync,
  minus downloads), with no time cap. It is as slow as a sync read and runs once at setup; a
  caller is given per-course progress so the wait is shown live, not hidden behind a hang.

### R2: Saved choices and selected sync

- `SyncChoices.courses=None` means all active courses, exactly as sync behaved before S3-14.
  A chosen course from a past term is synced (#132), once (#115, below); a chosen course Canvas
  no longer has in any term is reported as missed ("chosen course is no longer available in
  Canvas"). All terms are listed only when a choice needs them.
  `parts` defaults to assignments, pages, files, announcements, discussions, and submissions.
- Choices are stored in the existing atomic, owner-only `config.json` without changing its URL or
  token. A config from before S3-14, with no `choices` object, loads the same defaults. The
  `choices` object also holds `ocr` (S3-12f, #130: off by default); saving courses and parts keeps
  it. `canvas-getter setup` keeps the saved `schedule` and `ocr` when it saves courses and parts
  (#132). Search by meaning has no setting (always on); an old saved `meaning` key is ignored. It
  also holds `past_terms` (#115, below).
- A sync requests only selected content parts and skips unselected courses. A selected course from
  the active term syncs on every run. A selected course from a past term (not returned among the
  active Canvas courses) is resolved against all terms and downloaded once, on the first sync
  after it is picked; later syncs skip it without re-fetching it and do not report it as missed,
  because a finished course will not change. Only a selected id in no term at all is reported as
  missed with a plain reason. The one-time download is recorded per course in the archive's
  `index.db` (a `done_courses` table, with the file count, bytes and content parts it saved), the
  same store Canvas Getter already uses for its own per-item state, so the marker survives
  restarts. A course is recorded only when **fully stored**: a file or submission Canvas could not
  be reached for, or a part that kept failing, leaves it unrecorded so the next sync tries again;
  a blocked or locked file is permanent and does not. A stored course is fetched once more if the
  user later turns on a part it was not stored with.
- First-run setup asks one question, "download all your past terms too? (one time)", saved as
  `SyncChoices.past_terms` (default False, round-tripped in `config.json`; anything but `true`
  loads as False). True adds every past-term course to the chosen courses, each downloaded once as
  above, and does not freeze `courses`: `courses=None` still means every active course, including
  a later term's. If the all-terms list cannot be read, the sync says so as one missed "past-term
  course list" line and still syncs the active courses. A sync for one named term
  (`canvas-getter sync --term`) does not add past terms; a course chosen one by one that is not in
  that term is still looked up among all terms and downloaded once. The question is asked by
  `canvas-getter setup` (after "all") and by the web wizard's Terms step (S3-10 R5).
- `CourseEstimate` and `StorageTotal` are additive shared-contract classes whose fields all
  have defaults. `total_for(estimates, selected)` sums the chosen courses' file count, total
  bytes, and time for a running total as the user ticks courses, and flags the total a lower
  bound (`complete=False`) when any chosen course's estimate is unknown.

### R3: Automatic sync

- `canvas-getter schedule daily|weekly|off|status` uses the current user's native scheduler: a
  systemd user timer with crontab fallback on Linux, launchd on macOS, and schtasks on Windows.
- The scheduler entry invokes the absolute Python interpreter as `-m canvas_getter sync --quiet`.
  It contains no token. Its output appends to owner-only `~/.canvas-getter/sync.log` and quiet sync
  prints only the final coverage result.
- A `~/.canvas-getter/sync.lock` prevents overlapping quiet syncs. A second run exits and writes
  `already running` through the scheduler's log redirection.
- `status` names a missing interpreter, and `off` removes Canvas Getter's entry. `enable` and
  `disable` remove the unit, plist, or task files even when the scheduler command fails, so a
  failed schedule change cannot leave a dangling entry behind; the command's failure is still
  raised.
- A run missed while the machine was off or asleep catches up when the machine is next
  available: Windows uses an XML task with `StartWhenAvailable`, macOS launchd runs a skipped
  calendar interval on wake, and the Linux user systemd timer uses `Persistent=true`. The Linux
  crontab fallback (used only when there is no user systemd) does not catch up a missed run;
  this is a documented limitation.

## Decisions recorded for PB-04

1. **Token while Canvas Getter is closed (NFR-06):** the unattended process reads the existing
   owner-only `~/.canvas-getter/config.json` through `User` and gives the token only to
   `CanvasConnection`. The scheduler entries, command output, and log never contain the token.
2. **Scheduler per OS (NFR-07):** Canvas Getter writes a per-user systemd timer and service when
   user systemd exists, otherwise a tagged crontab line on Linux; a per-user launchd plist on
   macOS; and a current-user schtasks entry on Windows. No system-wide scheduler or elevated
   privilege is used.

## Depends on / provides

- Provides: setup and scheduling functions for S3-10's local page (#77), plus a stable
  `SyncChoices` and `CourseEstimate` contract.
- Depends on: `User`'s atomic config writer, `SyncCoursework`, `CanvasConnection`, and the
  coverage report. Discussion fetching is supplied by #108 and uses the `discussions` choice when
  that change lands.
