"""S2-E / #59: the archive (~/Canvas Getter) and the config folder (~/.canvas-getter) are private to the user.

Mission rule 5 keeps the token in a file only the user can read; NFR-01 keeps all coursework on
the user's own machine. A folder made with the default umask is group/other-readable, so Canvas Getter
must create these two folders 0700 and tighten an older, looser one on the next sync.

POSIX only: Windows has no mode bits and the user profile folder is already private, so the
mode tests are skipped there. The one platform-independent fact (a new sync still makes the
folder, and does not announce a tightening it did not do) is checked on every OS.
"""

import os
import stat
import sys

import pytest

from canvas_getter.sync import SyncCoursework
from canvas_getter.user import User, secure_dir
from fakes import FakeCanvas

posix_only = pytest.mark.skipif(sys.platform == "win32",
                                reason="file modes differ on Windows; the profile folder is "
                                       "already private")


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# ---------------------------------------------------------------- secure_dir, the shared helper

@posix_only
def test_secure_dir_creates_a_new_folder_owner_only(tmp_path):
    d = tmp_path / "Canvas Getter"
    assert not d.exists()
    changed = secure_dir(d)
    assert d.is_dir()
    assert mode(d) == 0o700
    assert changed is False  # a brand-new private folder is not news to the user


@posix_only
def test_secure_dir_tightens_an_existing_loose_folder_and_reports_it(tmp_path):
    d = tmp_path / "Canvas Getter"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)  # mkdir mode is masked by umask; set it plainly
    changed = secure_dir(d)
    assert mode(d) == 0o700
    assert changed is True  # it was readable by others, so say so once


@posix_only
def test_secure_dir_leaves_an_already_private_folder_alone(tmp_path):
    d = tmp_path / "Canvas Getter"
    d.mkdir()
    os.chmod(d, 0o700)
    assert secure_dir(d) is False
    assert mode(d) == 0o700


@pytest.mark.skipif(sys.platform != "win32", reason="checks the Windows branch")
def test_secure_dir_on_windows_only_creates_the_folder(tmp_path):
    d = tmp_path / "Canvas Getter"
    assert secure_dir(d) is False
    assert d.is_dir()


# ---------------------------------------------------------------- the archive, made by canvas-getter sync
# These run a real sync through FakeCanvas (S2-16), so the folder is made by the same code path
# a real `canvas-getter sync` uses, not by a stand-in for the connection.


def _one_course_canvas(fc: FakeCanvas) -> None:
    """Describe one course with a single assignment, enough to make the sync write the archive."""
    fc.course(1).assignment("Homework 1")


@posix_only
def test_sync_makes_a_new_archive_owner_only(tmp_path):
    archive = tmp_path / "Canvas Getter"  # does not exist yet
    with FakeCanvas() as fc:
        _one_course_canvas(fc)
        fc.sync(archive)
    assert mode(archive) == 0o700


@posix_only
def test_sync_tightens_a_loose_archive_and_says_so_once(tmp_path):
    archive = tmp_path / "Canvas Getter"
    archive.mkdir()
    os.chmod(archive, 0o755)
    lines: list[str] = []
    with FakeCanvas() as fc:
        _one_course_canvas(fc)
        SyncCoursework(fc.connection(), archive, progress=lines.append).sync()
    assert mode(archive) == 0o700
    said = [line for line in lines if "only you can read" in line]
    assert len(said) == 1
    assert str(archive) in said[0]


@posix_only
def test_sync_does_not_announce_tightening_for_a_new_archive(tmp_path):
    archive = tmp_path / "Canvas Getter"
    lines: list[str] = []
    with FakeCanvas() as fc:
        _one_course_canvas(fc)
        SyncCoursework(fc.connection(), archive, progress=lines.append).sync()
    assert not any("only you can read" in line for line in lines)


def test_sync_still_makes_the_archive_on_every_os(tmp_path):
    # Platform-independent: the folder exists after a sync, mode bits aside.
    archive = tmp_path / "Canvas Getter"
    with FakeCanvas() as fc:
        _one_course_canvas(fc)
        fc.sync(archive)
    assert archive.is_dir()
    assert (archive / "FAKE-101" / "assignments").is_dir()


# ---------------------------------------------------------------- the config folder, ~/.canvas-getter

@posix_only
def test_saving_config_makes_the_folder_owner_only(tmp_path):
    user = User(tmp_path / "Canvas Getter", tmp_path / ".canvas-getter" / "config.json")
    user._save_config('{"url": "https://example.test", "token": "x"}')
    assert mode(user.config_file.parent) == 0o700


@posix_only
def test_saving_config_tightens_a_loose_existing_folder(tmp_path):
    cfg_dir = tmp_path / ".canvas-getter"
    cfg_dir.mkdir()
    os.chmod(cfg_dir, 0o755)
    user = User(tmp_path / "Canvas Getter", cfg_dir / "config.json")
    user._save_config('{"url": "https://example.test", "token": "x"}')
    assert mode(cfg_dir) == 0o700


def test_wiring_secure_dir_into_sync_is_load_bearing(tmp_path, monkeypatch):
    # Delete the call and this test fails: secure_dir must run during a sync, not by accident.
    calls: list = []
    import canvas_getter.sync as sync_mod
    real = sync_mod.secure_dir

    def spy(path, **options):
        calls.append(path)
        return real(path, **options)
    monkeypatch.setattr(sync_mod, "secure_dir", spy)

    archive = tmp_path / "Canvas Getter"
    with FakeCanvas() as fc:
        fc.course(1).assignment("Homework 1")
        SyncCoursework(fc.connection(), archive).sync()
    assert archive in calls
