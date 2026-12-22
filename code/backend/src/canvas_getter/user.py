"""User: the person running Canvas Getter and their settings.

User 1 <>-- 0..1 CanvasConnection (composition): the connection belongs to the user.
User 1 --- 0..* Course (association: "enrolled in").
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import archive_folder, last_sync
from .canvas_connection import CanvasConnection, TokenRejected
from .models import Assignment, Course
from .names import ARCHIVE_FOLDER, CONFIG_FOLDER

if TYPE_CHECKING:
    from .setup import SyncChoices

DEFAULT_HOME = Path(os.environ.get("CANVAS_GETTER_HOME", Path.home() / ARCHIVE_FOLDER))
CONFIG_FILE = Path(os.environ.get("CANVAS_GETTER_CONFIG", Path.home() / CONFIG_FOLDER / "config.json"))


def secure_dir(path: Path, strict: bool = True) -> bool:
    """#59, NFR-01/NFR-06. Make `path` a directory only its owner can read (0700), creating it
    and its parents if needed. If it already exists with looser bits (an older Canvas Getter made it with
    the default umask, so group/other could read the coursework or the token folder), tighten it
    and return True so the caller can say so once. Returns False when nothing had to change.

    Windows has no POSIX mode bits: the user profile folder is already private to the user, so
    there we only create the folder and never claim to have tightened anything.

    strict=False (#132, the archive only): a USB drive's file system may not be able to limit who
    reads a folder. That is not an error then; the page says so where the folder is chosen."""
    existed = path.exists()
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "posix":
        return False
    current = stat.S_IMODE(path.stat().st_mode)
    if current == 0o700:
        return False
    try:
        os.chmod(path, 0o700)
    except OSError:
        if strict:
            raise
        return False
    # Only report a change for a folder that was already there and readable by others; a
    # brand-new folder we just made private is not news to the user.
    return existed and bool(current & 0o077)


class User:
    def __init__(self, storage_path: str | os.PathLike | None = None,
                 config_file: str | os.PathLike = CONFIG_FILE):
        """The archive folder is `storage_path` if given, else CANVAS_GETTER_HOME (developers, the
        public demo), else the folder the user chose in setup (#132), else ~/Canvas Getter."""
        self.user_id: str = ""  # Canvas user id, filled in by connect_canvas (optional)
        self.timezone: str | None = None  # None = the computer's own timezone (FR-05)
        self.config_file = Path(config_file)
        self.folder_locked = storage_path is None and "CANVAS_GETTER_HOME" in os.environ
        self.folder_picked = False  # True: storage_path is the user's own choice
        self._folder_damaged = False  # a choice was saved but cannot be read
        may_choose = storage_path is None and not self.folder_locked
        if storage_path is None:
            storage_path = os.environ.get("CANVAS_GETTER_HOME", DEFAULT_HOME)
        self.default_folder = Path(storage_path)
        self.storage_path = self.default_folder  # the archive folder
        if may_choose:
            self._load_folder()
        self.connection: CanvasConnection | None = None
        self.courses: list[Course] = []

    def _load_folder(self) -> None:
        try:
            chosen = archive_folder.read_choice(self.config_file)
        except archive_folder.DamagedChoice:
            self._folder_damaged = True
            return
        if chosen is not None:
            self.storage_path, self.folder_picked = chosen, True

    def folder_problem(self) -> str:
        """#132. Why the archive folder cannot be used now, or "". A chosen folder that is gone
        (moved, renamed, its drive unplugged) must never be made again as an empty one: the
        coursework would look lost and everything would download again."""
        if self._folder_damaged:
            return ("Canvas Getter cannot read which folder you chose for your coursework. Choose it again "
                    "on the Setup page.")
        if self.folder_picked and not self.storage_path.is_dir():
            return (f"Canvas Getter cannot find your coursework folder, {self.storage_path}. It may have "
                    "been moved or renamed, or its drive is not connected. Put it back, or choose "
                    "where it is now on the Setup page.")
        return ""

    def choose_folder(self, folder: Path) -> None:
        """#132. Use `folder` (one `archive_folder.check` accepted) from now on: make it if it is
        new, prove it can be written, and save the choice. Moves no files. An OSError leaves the
        old folder in use."""
        existed = folder.exists()
        try:
            secure_dir(folder, strict=False)
            with tempfile.TemporaryFile(dir=folder):
                pass
            secure_dir(self.config_file.parent)
            archive_folder.write_choice(self.config_file, folder)
        except OSError:
            if not existed:
                with suppress(OSError):
                    folder.rmdir()
            raise
        self.storage_path, self.folder_picked, self._folder_damaged = folder, True, False
        self.courses = []

    def connect_canvas(self, url: str, token: str) -> bool:
        """FR-01, NFR-06. Check the token with Canvas; only if Canvas accepts it, save the
        address and token to config_file, readable by this user only (chmod 600).
        A rejected token is NOT saved. If Canvas cannot be reached, the requests
        ConnectionError or Timeout is passed to the caller, which says so: that is not a
        rejection, so it must not say "rejected"."""
        conn = CanvasConnection(url, token)
        try:
            conn.verify_token()
        except TokenRejected:
            return False

        # #132: keep the saved sync choices on a replace, and the owner's name (not secret) so
        # the page can say who is connected without asking Canvas on every visit.
        config: dict[str, object] = {"url": url, "token": token}
        if conn.user_name:
            config["name"] = conn.user_name
        choices = self._read_config().get("choices")
        if not isinstance(choices, dict):
            choices = self._read_kept_choices()  # kept by the last disconnect
        if choices is not None:
            config["choices"] = choices
        self._save_config(json.dumps(config))
        with suppress(OSError):
            self.choices_file.unlink(missing_ok=True)
        self.connection = conn
        return True

    @property
    def choices_file(self) -> Path:
        """Where the sync choices wait between a disconnect and the next connect."""
        return self.config_file.with_name("sync-choices.json")

    def _read_kept_choices(self) -> dict | None:
        try:
            choices = json.loads(self.choices_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return choices if isinstance(choices, dict) else None

    def _read_config(self) -> dict:
        """The saved config as a dict, or {} when there is none or it is damaged."""
        try:
            config = json.loads(self.config_file.read_text())
        except (OSError, ValueError):
            return {}
        return config if isinstance(config, dict) else {}

    def connected_as(self) -> tuple[str, str] | None:
        """#132. (Canvas address, the owner's name or "") for the saved connection, or None
        when not connected. Never returns the token."""
        config = self._read_config()
        if not isinstance(config.get("url"), str) or "token" not in config:
            return None
        name = config.get("name")
        return config["url"], name if isinstance(name, str) else ""

    def _save_config(self, payload: str, target: Path | None = None) -> None:
        """NFR-06, #60. Write the config next to the old one, then swap it in with os.replace,
        so a crash or a full disk partway through leaves the old token as it was, never an
        empty file. mkstemp creates the temp file 0600, so the token is never readable by
        anyone else, not even for a moment. If anything fails, the temp file is removed and
        the error goes to the caller."""
        folder = self.config_file.parent
        secure_dir(folder)  # #59: the folder holding the token is owner-only (0700)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".config-", suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)  # mkstemp already does this on POSIX; say it plainly
            os.replace(tmp, target or self.config_file)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load_choices(self) -> SyncChoices:
        """Read optional S3-14 choices; an old or damaged choice block means the old defaults."""
        from .setup import SyncChoices

        try:
            choices = json.loads(self.config_file.read_text()).get("choices", {})
        except (OSError, ValueError, AttributeError):
            return SyncChoices()
        if not isinstance(choices, dict):
            return SyncChoices()
        courses = choices.get("courses")
        if not (courses is None or (isinstance(courses, list)
                                   and all(isinstance(course, int) and not isinstance(course, bool)
                                           for course in courses))):
            courses = None
        parts = choices.get("parts")
        if not isinstance(parts, list) or not all(isinstance(part, str) for part in parts):
            parts = None
        schedule = choices.get("schedule")
        return SyncChoices(courses=courses, parts=set(parts) if parts is not None else None,
                           schedule=schedule if isinstance(schedule, str) else "off",
                           ocr=choices.get("ocr") is True,  # #132: an old "meaning" key is ignored
                           past_terms=choices.get("past_terms") is True)

    def save_choices(self, choices: SyncChoices) -> None:
        """Save choices alongside the token through the existing atomic owner-only writer."""
        try:
            config = json.loads(self.config_file.read_text())
        except (OSError, ValueError) as error:
            raise ValueError("Connect to Canvas before saving sync choices.") from error
        if not isinstance(config, dict) or "url" not in config or "token" not in config:
            raise ValueError("Connect to Canvas before saving sync choices.")
        config["choices"] = {
            "courses": choices.courses,
            "parts": sorted(choices.parts),
            "schedule": choices.schedule,
            "ocr": choices.ocr,
            "past_terms": choices.past_terms,
        }
        self._save_config(json.dumps(config))

    def load_connection(self) -> CanvasConnection | None:
        """The saved connection, or None if the user has not connected yet."""
        if not self.config_file.exists():
            return None
        try:
            cfg = json.loads(self.config_file.read_text())
            self.connection = CanvasConnection(cfg["url"], cfg["token"])
        except (ValueError, KeyError):
            return None  # damaged config: treat as not connected

        return self.connection

    def disconnect(self) -> bool:
        """S2-17. Remove the saved token file: the archive and the sync choices stay. The choices
        move to their own file, with automatic sync off. False if no token was saved. An OSError
        from removing the token file is left for the caller to report."""
        if not self.config_file.exists():
            return False
        choices = self._read_config().get("choices")
        if isinstance(choices, dict):
            with suppress(OSError):  # keeping the choices must never stop the key being removed
                self._save_config(json.dumps({**choices, "schedule": "off"}), self.choices_file)
        self.config_file.unlink()
        self.connection = None
        return True

    def load_courses(self) -> None:
        """NFR-02 (S1-03a). Reconstruct self.courses from the archive on disk.

        Reads every direct subfolder of storage_path as a Course, and every .md
        file inside its assignments/ subfolder as an Assignment.  Files at the
        top level (e.g. index.db) and missing/non-directory storage paths are
        silently ignored.  submission_types is not stored in the .md format, so
        every loaded Assignment defaults to ["online_upload"] — see plan.md for
        the known limitation and future-work note."""
        self.courses = []
        if not self.storage_path.is_dir():
            return

        for entry in sorted(self.storage_path.iterdir()):
            if not entry.is_dir():
                continue
            course = Course(course_id=0, course_name=entry.name, code=entry.name, term="")
            assignments_dir = entry / "assignments"
            if assignments_dir.is_dir():
                for md in sorted(assignments_dir.glob("*.md")):
                    course.items.append(self._assignment_from_md(md, course.code))
            self.courses.append(course)

    def _assignment_from_md(self, path: Path, course_code: str) -> Assignment:
        """Parse one assignment .md file written by Assignment.to_text().

        The format is:
            # <title>
            (blank line)
            Due: <iso-timestamp>  OR  Due: no due date
            Points: <float>       OR  Points: None
            Score: <result>       (#146; absent in older archives, and not read back here)
            (blank line)
            <html body ...>
        """
        lines = path.read_text(encoding="utf-8").splitlines()

        # title: first line, strip the "# " prefix
        title = lines[0].lstrip("#").strip() if lines else path.stem

        # due_date: find the "Due: " line
        due_date: datetime | None = None
        for line in lines:
            if line.startswith("Due: "):
                value = line[len("Due: "):].strip()
                if value != "no due date":
                    try:
                        due_date = datetime.fromisoformat(value)
                    except ValueError:
                        due_date = None
                break

        # points_possible: find the "Points: " line
        points_possible: float | None = None
        for line in lines:
            if line.startswith("Points: "):
                value = line[len("Points: "):].strip()
                if value != "None":
                    try:
                        points_possible = float(value)
                    except ValueError:
                        points_possible = None
                break

        # item_id: integer after the last '-' in the stem
        item_id = 0
        try:
            item_id = int(path.stem.rsplit("-", 1)[-1])
        except (ValueError, IndexError):
            item_id = 0

        return Assignment(
            item_id=item_id,
            title=title,
            course_code=course_code,
            due_date=due_date,
            points_possible=points_possible,
            submission_types=["online_upload"],
        )

    def list_upcoming_work(self, now: datetime) -> list[Assignment]:

        """FR-07. Upcoming assignments from ALL courses in one list, soonest first.
        Auto-loads from the archive if self.courses is empty (S1-03a)."""
        if not self.courses:
            self.load_courses()
        all_work = [item for course in self.courses for item in course.upcoming_work(now)]
        return sorted(all_work, key=lambda a: a.due_date)  # type: ignore[return-value]

    def delete_all_data(self) -> bool:
        """FR-10. Remove the archive folder and the saved token. Returns False and names what
        could not be removed if anything is left. Refuses, removing nothing, if storage_path
        is somewhere dangerous (see _unsafe_reason).

        A refusal keeps the token too (#14). A refusal means CANVAS_GETTER_HOME is set wrong, so the
        user fixes it and erases again. Removing only the token would leave a half-done erase
        that looks finished while the archive is still on disk. The CLI reminds the user to
        revoke the token in Canvas either way."""
        refusal = self.erase_refusal()
        if refusal:
            print(refusal)
            return False

        failed: list[str] = []
        if self.storage_path.exists():  # already gone counts as erased
            try:
                if self.folder_picked:
                    self._erase_all_but_index()
                shutil.rmtree(self.storage_path)
            except OSError as e:
                failed.append(f"{e.filename or self.storage_path}: {e.strerror or e}")
        for saved in (self.config_file, self.choices_file, last_sync.record_path(self.config_file),
                      last_sync.result_path(self.config_file)):
            try:
                saved.unlink(missing_ok=True)
            except OSError as e:
                failed.append(f"{saved}: {e.strerror or e}")

        if not failed:  # #132: a half-erased folder stays known, so erase can be run again
            try:
                archive_folder.choice_file(self.config_file).unlink(missing_ok=True)
                self.storage_path, self.folder_picked = self.default_folder, False
            except OSError as e:
                failed.append(f"{e.filename}: {e.strerror or e}")

        for f in failed:
            print(f"Could not remove {f}")
        self.connection = None
        self.courses = []
        return not failed

    def _erase_all_but_index(self) -> None:
        """#132. index.db is how a chosen folder is known to be Canvas Getter's, so it goes last: if
        something else cannot be removed, the next erase still recognises the folder."""
        for entry in self.storage_path.iterdir():
            if entry.name == "index.db":
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()

    def erase_refusal(self) -> str | None:
        """S2-14. The message saying why erase will not touch storage_path, or None if it may.
        The CLI calls this before asking "Type yes", and delete_all_data calls it again so the
        web page gets the same protection."""
        reason = self._unsafe_reason()
        if reason is None:
            return None
        check = "the folder on the Setup page" if self.folder_picked or self._folder_damaged \
            else "the CANVAS_GETTER_HOME setting"
        return (f"Refusing to erase {self.storage_path}: {reason}. Nothing was removed, "
                f"not even the saved token. Check {check}.")

    def _unsafe_reason(self) -> str | None:
        """Why storage_path must not be erased, or None if it is safe. A wrong CANVAS_GETTER_HOME must
        never delete the home folder or a whole drive. normcase: Windows paths ignore case.
        A link is refused before it is resolved: erase never follows one (#14)."""
        if self.storage_path.is_symlink():
            return (f"it is a link to {self.storage_path.readlink()}, and erase does not follow "
                    "links")
        folder = Path(os.path.normcase(self.storage_path.resolve()))
        home = Path(os.path.normcase(Path.home().resolve()))
        if folder == folder.parent:
            return "it is the top of a drive"
        if folder == home:
            return "it is your home folder"
        if home.is_relative_to(folder):
            return "your home folder is inside it"
        if self._folder_damaged:
            return "Canvas Getter cannot read which folder you chose"
        if self.folder_picked:  # #132: the folder may have changed since it was chosen
            if not folder.is_dir():
                return "Canvas Getter cannot find it (moved, renamed, or its drive is not connected)"
            if not (archive_folder.is_archive(folder) or archive_folder.is_unused(folder)):
                return "it has files in it that are not Canvas Getter's"
        return None
