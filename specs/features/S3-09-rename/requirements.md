# S3-09 Rename BARD to Canvas Getter: requirements

**Covers:** none (a rename; no feature changes). Issue #76.

**User story.** As a student, I want the app to have one clear name everywhere, so that what I
install, open and read about is recognizably the same thing.

## The names

`canvas_getter/names.py` holds every name. Nothing else decides one.

| What | Was | Is |
|---|---|---|
| The product, as people read it | BARD | Canvas Getter |
| Command | `bard` | `canvas-getter` |
| Other commands | `bard-web`, `bard-launch`, `bard-mcp` | `canvas-getter-web`, `-launch`, `-mcp` |
| Python packages | `bard`, `bard_web` | `canvas_getter`, `canvas_getter.web` (one package) |
| Settings (environment) | `BARD_...` | `CANVAS_GETTER_...` |
| Archive folder | `~/BARD` | `~/Canvas Getter` |
| Settings folder | `~/.bard` | `~/.canvas-getter` |
| AI connector id | `bard` | `canvas-getter` |
| Installed program and downloads | `BARD`, `BARD-setup.exe`, ... | `CanvasGetter`, `CanvasGetter-setup.exe`, ... |
| Automatic sync entries | `bard-sync`, `com.bard.sync`, "BARD Sync" | `canvas-getter-sync`, `com.canvas-getter.sync`, "Canvas Getter Sync" |

## Acceptance criteria

- The old name is gone from the code, the page, the installers and the docs. There are no
  aliases for the old commands or settings.
- Turning automatic sync on **or off** also removes an entry an older BARD left behind, so an old
  job can never keep running unseen. This is the only code that still knows the old name.
- A test fails if an installer file, a workflow or `pyproject.toml` uses a name that differs from
  `names.py`.
- `.gitignore`, `.dockerignore` and `.gitleaks.toml` guard the new folders and still guard the old
  ones, so nobody's old archive can be committed.
- `CONTRIBUTING.md` says the project used to be called BARD.

## Not changed here

- The GitHub repository's name and the Docker Hub image (the repository owner's to change).
- History: meeting minutes, sprint reports, the sprint backlog, the UML pictures and recorded OCR
  comparisons keep the name they were written with.
- An existing `~/BARD` archive is not moved. Choosing the archive folder in setup is #132.

## Depends on / provides

- Provides: `canvas_getter.names` to every other story.
- Depends on: S3-10 (the installers and the page) being merged first.
