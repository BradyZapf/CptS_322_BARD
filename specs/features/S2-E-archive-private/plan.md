# S2-E Keep the archive and config private: plan

## Files this story touches

- `user.py`: new `secure_dir(path)` helper; `_save_config()` calls it for the config folder.
- `sync.py`: `SyncCoursework.sync()` calls `secure_dir(self.archive)` first and prints one line
  if it tightened a pre-existing loose folder.
- `sync_progress.py`: new `message(line)` for a one-off progress line not tied to a course/file.

No change to `models.py`, the UML, or any `features/*.feature` behaviour of other stories.

## Steps

1. `secure_dir(path)`: create the folder (and parents) if missing; on POSIX set it `0700`,
   creating-or-tightening. Return True only when it tightened a folder that already existed and
   was readable by group/other, so the caller can say so once. On Windows create the folder and
   return False (no mode bits; the profile folder is already private).
2. `_save_config()`: replace `folder.mkdir(...)` with `secure_dir(folder)`. The token file
   itself is already `0600` via `mkstemp` + `os.chmod`; this protects the folder around it.
3. `sync()`: call `secure_dir(self.archive)` before verifying the token (before anything is
   saved). If it returns True, emit `progress.message(...)`.

## Decided alone

- The archive notice is a sync progress line (stderr), matching every other S2-03 progress line,
  not a report entry, so `canvas-getter sync > report.txt` keeps it out of the report.
- A brand-new private folder prints nothing: it is not news to the user.
