"""Where the archive lives when the user chose the folder themselves (#132).

The choice is one small owner-only file beside the config (`archive-folder.json`), not in the
config: disconnecting deletes the config, and the folder is chosen before connecting. `check` is
the one place that says whether a folder may hold the archive. Erase deletes that folder with
everything in it, so only a new folder, an empty one or an archive Canvas Getter made is accepted, and
erase asks `is_archive` again before it deletes anything.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .names import ARCHIVE_FOLDER

FOLDER_NAME = ARCHIVE_FOLDER  # the default folder's name, and the one offered inside a fuller folder
NEW, EMPTY, ARCHIVE = "new", "empty", "archive"

# What tells Canvas Getter's index.db from another program's: the search table every version has made
# since the first, with these columns. A sync makes it before it saves any coursework.
_OUR_COLUMNS = {"key", "course", "title", "body"}
# What does not make a folder "used": the page's saved course scan, and files the computer adds.
_IGNORED = {".setup-scan.json", ".ds_store", ".localized", "desktop.ini", "thumbs.db"}
# Folders the computer gives everyone. One may be empty today and full of the user's own files
# when they erase, so Canvas Getter makes its own folder inside instead.
_SHARED = {"applications", "desktop", "documents", "downloads", "library", "movies", "music",
           "pictures", "public", "templates", "videos", "dropbox", "google drive", "onedrive"}


class DamagedChoice(ValueError):
    """The saved choice cannot be read. Never treated as "nothing chosen"."""


@dataclass
class Checked:
    """What `check` found: `problem` is one plain sentence, or "" when the folder can be used."""

    path: Path | None = None
    kind: str = ""  # NEW, EMPTY or ARCHIVE when it can be used
    problem: str = ""
    suggestion: Path | None = None  # a folder that would work instead


def choice_file(config_file: Path) -> Path:
    return config_file.parent / "archive-folder.json"


def read_choice(config_file: Path) -> Path | None:
    """The folder the user chose, or None if they never did."""
    try:
        text = choice_file(config_file).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise DamagedChoice(str(error)) from error
    try:
        folder = Path(json.loads(text)["folder"])
    except (ValueError, KeyError, TypeError) as error:
        raise DamagedChoice(str(error)) from error
    if not folder.is_absolute():
        raise DamagedChoice("not a full path")
    return folder


def write_choice(config_file: Path, folder: Path) -> None:
    """Owner-only, swapped in whole. The caller made the config folder private."""
    fd, tmp = tempfile.mkstemp(dir=config_file.parent, prefix=".archive-folder-", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"folder": str(folder)}))
        os.replace(tmp, choice_file(config_file))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def is_archive(folder: Path) -> bool:
    """True if `folder` holds an archive Canvas Getter made. Opens index.db read-only."""
    index = folder / "index.db"
    if not index.is_file():
        return False
    try:
        db = sqlite3.connect(f"{index.resolve().as_uri()}?mode=ro", uri=True)
        try:
            columns = {row[1] for row in db.execute("pragma table_info(docs)")}
        finally:
            db.close()
    except (sqlite3.Error, OSError):
        return False
    return _OUR_COLUMNS <= columns


def is_unused(folder: Path) -> bool:
    """True if nothing of the user's is in `folder`."""
    return all(entry.name.lower() in _IGNORED for entry in folder.iterdir())


def is_private(folder: Path) -> bool:
    """False when others on this computer could read it: some USB drives cannot limit that."""
    return os.name != "posix" or not folder.stat().st_mode & 0o077


def free_space(folder: Path) -> int | None:
    """Bytes free where `folder` is, or will be."""
    with suppress(OSError):
        return shutil.disk_usage(_nearest(folder)).free
    return None


def check(text: str, config_file: Path) -> Checked:
    """May the folder at `text` (typed, or from the computer's folder window) hold the archive?
    Changes nothing on disk."""
    text = text.strip().strip("\"'").strip()
    if not text:
        return Checked(problem="Type a folder, or press Choose folder.")
    try:
        typed = Path(text).expanduser()
        if not typed.is_absolute():
            return Checked(problem="Type the folder's full address, starting from the drive or /.")
        # resolved, so a link is stored as the folder it leads to: erase never follows a link
        return _check(typed.resolve(), config_file)
    except (OSError, ValueError, RuntimeError):
        return Checked(problem="Canvas Getter cannot open that folder. Check the address, or "
                               "choose another one.")


def _check(folder: Path, config_file: Path) -> Checked:
    problem = _place_problem(folder, config_file)
    if problem:
        return Checked(folder, problem=problem, suggestion=_inside(folder, config_file))
    if not folder.exists():
        nearest = _nearest(folder)
        if not nearest.is_dir() or not os.access(nearest, os.W_OK):
            return Checked(folder, problem=f"Canvas Getter is not allowed to make a folder in {nearest}.")
        return Checked(folder, NEW)
    if not folder.is_dir():
        return Checked(folder, problem="That is a file, not a folder.")
    if not os.access(folder, os.W_OK):
        return Checked(folder, problem="Canvas Getter is not allowed to save files in that folder.")
    if is_archive(folder):
        return Checked(folder, ARCHIVE)
    if is_unused(folder):
        return Checked(folder, EMPTY)
    return Checked(folder, problem="That folder already has other files in it. Canvas Getter needs its own "
                                   "folder, so your files are never mixed up or erased.",
                   suggestion=_inside(folder, config_file))


def _place_problem(folder: Path, config_file: Path) -> str:
    here = _same_case(folder)
    home = _same_case(Path.home().resolve())
    settings = _same_case(config_file.parent.resolve())
    if here == here.parent or os.path.ismount(folder):
        return "That is a whole drive. Canvas Getter needs its own folder on it."
    if home.is_relative_to(here):
        return "That is your home folder, or a folder around it. Canvas Getter needs its own folder."
    if here.is_relative_to(settings) or settings.is_relative_to(here):
        return "Canvas Getter keeps its settings there. Choose another folder."
    shared_parent = here.parent == home or here.parent.name.lower().startswith("onedrive")
    if shared_parent and (here.name.lower() in _SHARED or here.name.lower().startswith("onedrive")):
        return "Other programs save files there too. Canvas Getter needs its own folder."
    if any(is_archive(parent) for parent in folder.parents):
        return ("That folder is inside a Canvas Getter folder. Choose that whole folder, or one "
                "outside it.")
    return ""


def _inside(folder: Path, config_file: Path) -> Path | None:
    """A folder of our own inside `folder`, if that one would work."""
    inner = folder / FOLDER_NAME
    if folder.name == FOLDER_NAME or _place_problem(inner, config_file):
        return None
    if inner.exists():
        usable = inner.is_dir() and os.access(inner, os.W_OK) and (is_archive(inner) or is_unused(inner))
    else:
        usable = os.access(_nearest(inner), os.W_OK)
    return inner if usable else None


def _same_case(path: Path) -> Path:
    return Path(os.path.normcase(path))  # Windows paths ignore case


def _nearest(folder: Path) -> Path:
    """`folder`, or its closest parent that exists."""
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder
