# S2-E Keep the archive and config private: requirements

**Covers:** NFR-01 (data-local), NFR-06 (token file owner-only), issue #59.

**User story.** As a student, I want Canvas Getter's archive folder and the folder holding my
token to be readable by my account only, so that other users of a shared computer cannot read my
coursework or my Canvas token.

**Gherkin:** `features/the_archive_is_private.feature`.

## The problem

`~/Canvas Getter` (the archive) and `~/.canvas-getter` (the config folder holding the token) were
created with `mkdir(parents=True, exist_ok=True)`, which uses the process umask. On a typical
umask (022) that leaves them `0755`: group and other can list and read them. mission.md rule 5
requires the token to live in a file only the user can read, and NFR-01 means Canvas Getter hands
coursework to no one but the user; a world-readable parent folder undercuts both.

## Acceptance criteria

- `canvas-getter sync` creates `~/Canvas Getter` with mode `0700` (owner read/write/execute only)
  on Linux and macOS.
- Saving the config creates `~/.canvas-getter` with mode `0700` on Linux and macOS.
- If either folder already exists with looser permissions (an older Canvas Getter made it), the
  next run tightens it to `0700` and says so once (for the archive, as a sync progress line).
- A folder that is already `0700` is left alone and no notice is printed.
- Windows: the folder is created but no mode bits are changed; the user profile folder is already
  private to the user. The mode checks are skipped on Windows.

## Depends on / provides

- Provides: the private archive and config folders every other story writes into. No field or
  format changes, so nothing downstream reads differently.
- Depends on: nothing new.
