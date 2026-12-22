"""#132: the user chooses where the coursework is saved (FR-02, FR-10, NFR-01, NFR-05).
Spec: specs/features/S3-10-move-off-cli/ (R11).

Erase deletes the chosen folder, so most of these are about what may be chosen, and about a
chosen folder that went missing never coming back empty. Canvas is the hand-written FakeCanvas;
the computer's folder window is a stand-in and the home folder is a throwaway one.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from canvas_getter import ai_connector, archive_folder, cli, last_sync, schedule
from canvas_getter import user as user_module
from canvas_getter.search_index import SearchIndex
from canvas_getter.user import User
from canvas_getter.web import folder_dialog, launcher
from canvas_getter.web.server import WebServer
from canvas_getter.web.setup_job import SCAN_FILE
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch) -> Path:
    """A throwaway home folder: ~, the default archive and the settings are all inside it."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CANVAS_GETTER_HOME", raising=False)
    monkeypatch.setattr(user_module, "DEFAULT_HOME", home / "Canvas Getter")
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def config(home) -> Path:
    return home / "settings" / "config.json"


def _user(config: Path) -> User:
    return User(config_file=config)


def _make_archive(folder: Path, course: str = "FAKE-101") -> Path:
    (folder / course / "files").mkdir(parents=True)
    (folder / course / "files" / "notes.txt").write_text("mine")
    SearchIndex(folder / "index.db")._connect().close()  # creates the tables, as a sync does
    return folder


def _picked(config: Path, folder: Path) -> User:
    user = _user(config)
    user.choose_folder(folder)
    return user


def _server(user: User, **options):
    server = WebServer(user.storage_path, secret="s" * 64, user=user, **options)
    return server, server.app.test_client()


def _post(server, client, action: str, **data):
    return client.post(f"/{server.secret}/{action}", data={"csrf_token": server.csrf_token, **data})


def _get(server, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return " ".join(resp.data.decode().split())


# ------------------------------------------------------------------ which folders may be used


def test_a_new_an_empty_and_a_canvas_getter_folder_can_be_used(home, config):
    (home / "empty").mkdir()
    (home / "empty" / ".DS_Store").write_text("")  # the computer's own file, not the user's
    _make_archive(home / "old")
    for name, kind in (("new", archive_folder.NEW), ("empty", archive_folder.EMPTY),
                       ("old", archive_folder.ARCHIVE)):
        checked = archive_folder.check(str(home / name), config)
        assert (checked.problem, checked.kind, checked.path) == ("", kind, (home / name).resolve())
    assert not (home / "new").exists()  # checking changes nothing


def test_quotes_and_the_home_sign_are_understood(home, config):
    assert archive_folder.check(' "~/My courses" ', config).path == (home / "My courses").resolve()


def test_a_folder_with_other_files_is_refused_and_one_inside_it_offered(home, config):
    (home / "School").mkdir()
    (home / "School" / "essay.docx").write_text("mine")
    checked = archive_folder.check(str(home / "School"), config)
    assert "other files" in checked.problem
    assert checked.suggestion == (home / "School" / "Canvas Getter").resolve()


def test_another_programs_index_db_does_not_make_it_a_canvas_getter_folder(home, config):
    other = home / "other"
    other.mkdir()
    db = sqlite3.connect(other / "index.db")
    db.execute("create table docs (id)")
    db.commit()
    db.close()
    assert "other files" in archive_folder.check(str(other), config).problem
    (other / "index.db").write_text("not a database")
    assert "other files" in archive_folder.check(str(other), config).problem


def test_an_archive_from_the_first_version_is_still_a_canvas_getter_folder(home, config):
    # its index.db had only the search table
    (home / "old" / "FAKE-101").mkdir(parents=True)
    db = sqlite3.connect(home / "old" / "index.db")
    db.execute("create virtual table docs using fts5(key UNINDEXED, course, title, body)")
    db.commit()
    db.close()
    assert archive_folder.check(str(home / "old"), config).kind == archive_folder.ARCHIVE


def test_a_folder_from_when_the_program_was_called_bard_is_still_accepted(home, config):
    # #76: the default folder was ~/BARD. Choosing it brings the coursework back.
    server, client = _server(_picked(config, _make_archive(home / "BARD")))
    assert "It already has 1 saved course." in _get(server, client, "setup/folder")
    assert "FAKE-101" in _get(server, client, "")


def test_a_first_sync_cut_off_at_its_first_file_leaves_a_canvas_getter_folder(home, config, monkeypatch):
    # or neither Erase nor the Folder step would know the folder again
    user = _picked(config, home / "Mine")

    def die(self, *_args, **_kwargs):
        raise KeyboardInterrupt
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.page("Week 1")
        course.file("week1.pdf", text_pdf("Week one"))
        assert user.connect_canvas(URL, TOKEN)
        monkeypatch.setattr(SearchIndex, "add_item", die)
        with pytest.raises(KeyboardInterrupt):
            cli.run_sync(user)
    assert any(p.is_file() and p.name != "index.db" for p in (home / "Mine").rglob("*"))
    assert archive_folder.check(str(home / "Mine"), config).kind == archive_folder.ARCHIVE
    assert user.erase_refusal() is None


@pytest.mark.parametrize("name", ["Documents", "Desktop", "Downloads", "OneDrive", "OneDrive/Documents"])
def test_an_empty_shared_folder_is_still_refused(home, config, name):
    # empty today, full of the user's own files on the day they erase
    (home / name).mkdir(parents=True)
    checked = archive_folder.check(str(home / name), config)
    assert checked.problem and checked.suggestion == (home / name / "Canvas Getter").resolve()


def test_home_the_folders_around_it_a_drive_and_the_settings_are_refused(home, config):
    config.parent.mkdir()
    for folder in (home, home.parent, Path(home.anchor), config.parent, config.parent / "x"):
        assert archive_folder.check(str(folder), config).problem, folder


def test_a_mounted_drive_itself_is_refused(home, config, monkeypatch):
    drive = home / "usb"
    drive.mkdir()
    monkeypatch.setattr(archive_folder.os.path, "ismount", lambda p: Path(p) == drive.resolve())
    checked = archive_folder.check(str(drive), config)
    assert "whole drive" in checked.problem
    assert checked.suggestion == (drive / "Canvas Getter").resolve()


def test_a_folder_inside_an_archive_is_refused(home, config):
    _make_archive(home / "old")
    assert "inside a Canvas Getter folder" in archive_folder.check(str(home / "old" / "FAKE-101"), config).problem


@pytest.mark.parametrize("text", ["", "   ", "just-a-name", "bad\0name"])
def test_text_that_is_no_full_address_is_refused(config, text):
    assert archive_folder.check(text, config).problem


def _make_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):  # Windows gives this right only to some accounts
        pytest.skip("this OS account cannot make symbolic links")


def test_a_file_is_refused(home, config):
    (home / "file.txt").write_text("x")
    assert "file" in archive_folder.check(str(home / "file.txt"), config).problem


def test_a_link_is_stored_as_the_folder_it_leads_to(home, config):
    _make_archive(home / "real")
    _make_link(home / "link", home / "real")
    assert archive_folder.check(str(home / "link"), config).path == (home / "real").resolve()


# ------------------------------------------------------------------ the saved choice


def test_the_choice_is_used_next_time_and_survives_disconnecting(home, config):
    folder = home / "drive" / "Coursework"
    with FakeCanvas():
        user = _picked(config, folder)
        assert folder.is_dir() and user.storage_path == folder
        assert user.connect_canvas(URL, TOKEN)
    assert user.disconnect()
    assert _user(config).storage_path == folder
    if os.name == "posix":
        assert stat.S_IMODE(archive_folder.choice_file(config).stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_with_no_choice_the_default_is_used_and_canvas_getter_home_wins_over_a_choice(home, config, monkeypatch):
    assert _user(config).storage_path == home / "Canvas Getter"
    _picked(config, home / "Mine")
    monkeypatch.setenv("CANVAS_GETTER_HOME", str(home / "dev"))
    user = _user(config)
    assert user.storage_path == home / "dev" and user.folder_locked and not user.folder_picked


def test_a_folder_that_cannot_be_written_changes_nothing(home, config, monkeypatch):
    _picked(config, home / "Mine")
    user = _user(config)

    def full(*_args, **_kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(user_module.tempfile, "TemporaryFile", full)
    with pytest.raises(OSError, match="disk full"):
        user.choose_folder(home / "Other")
    assert user.storage_path == home / "Mine" == _user(config).storage_path
    assert not (home / "Other").exists()


@pytest.mark.skipif(os.name != "posix", reason="file modes differ on Windows")
def test_a_drive_that_cannot_limit_readers_still_works(home, config, monkeypatch):
    folder = home / "usb-folder"
    folder.mkdir(mode=0o755)
    real = os.chmod

    def chmod(path, mode, **kwargs):
        if Path(path) == folder:
            raise PermissionError("not on this drive")
        real(path, mode, **kwargs)
    monkeypatch.setattr(user_module.os, "chmod", chmod)
    server, client = _server(_picked(config, folder))
    assert server.storage_path == folder
    assert "cannot limit who reads" in _get(server, client, "setup/folder")
    with pytest.raises(PermissionError):  # the settings folder stays strict
        user_module.secure_dir(folder)


@pytest.mark.parametrize("text", ["{", "[]", '{"folder": 3}', '{"folder": "not/full"}'])
def test_a_damaged_choice_asks_again_and_never_falls_back(home, config, text):
    config.parent.mkdir()
    archive_folder.choice_file(config).write_text(text)
    user = _user(config)
    assert "Choose it again" in user.folder_problem()
    assert user.delete_all_data() is False
    user.choose_folder(home / "Mine")
    assert user.folder_problem() == "" and _user(config).storage_path == home / "Mine"


# ------------------------------------------------------------------ a missing folder


@pytest.fixture
def missing(home, config) -> User:
    """Connected, with a chosen folder that has gone away."""
    folder = home / "usb" / "Coursework"
    with FakeCanvas():
        assert _picked(config, folder).connect_canvas(URL, TOKEN)
    shutil.rmtree(home / "usb")
    user = _user(config)
    assert "cannot find your coursework folder" in user.folder_problem()
    return user


def test_no_command_or_scheduled_sync_makes_a_missing_folder_again(missing, monkeypatch, capsys):
    monkeypatch.setattr(cli, "User", lambda: missing)
    with FakeCanvas() as fc:
        fc.course(1).page("Week 1")
        for args in (["sync"], ["sync", "--quiet"], ["search", "week"], ["due"], ["setup"],
                     ["semantic", "status"]):
            assert cli.main(args) == 1, args
            assert "cannot find your coursework folder" in capsys.readouterr().out, args
    assert not missing.storage_path.exists()


def test_a_missing_folder_is_not_recorded_as_a_failed_sync(missing):
    with FakeCanvas():
        assert cli.run_sync(missing).folder_problem
    # the folder banner says it; a second banner would blame the internet
    assert last_sync.read(missing.config_file) is None


def test_the_page_says_so_everywhere_and_never_makes_it_again(missing):
    server, client = _server(missing)
    for path in ("", "due", "coverage", "search?q=x", "course/FAKE-101"):
        resp = client.get(f"/{server.secret}/{path}")
        assert resp.status_code == 303 and resp.headers["Location"].endswith("/setup/folder"), path
    assert _post(server, client, "open-folder").headers["Location"].endswith("/setup/folder")
    for path in ("setup", "setup/folder", "setup/connect", "sync"):
        assert "cannot find your coursework folder" in _get(server, client, path), path
    with FakeCanvas() as fc:
        fc.course(1).page("Week 1")
        _post(server, client, "setup/scan")
        assert server.setup_job.wait(WAIT)
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
    assert server.sync_job.state == "failed" and "cannot find" in server.sync_job.message
    resp = _post(server, client, "setup/folder", folder=str(missing.storage_path))
    assert resp.status_code == 400 and "still not there" in resp.data.decode()
    assert not missing.storage_path.exists()


def test_pointing_at_the_moved_folder_brings_everything_back(missing, home):
    _make_archive(home / "moved")
    server, client = _server(missing)
    assert _post(server, client, "setup/folder", folder=str(home / "moved")).status_code == 303
    assert "FAKE-101" in _get(server, client, "")
    assert "cannot find" not in _get(server, client, "setup")


def test_the_ai_connector_says_so_instead_of_an_empty_archive(missing, monkeypatch, capsys):
    monkeypatch.setattr(user_module, "User", lambda: missing)
    served = []
    monkeypatch.setattr(ai_connector.AiConnector, "serve", lambda self: served.append(self.archive_dir))
    assert ai_connector.main() == 1 and served == []
    assert "cannot find" in capsys.readouterr().err
    assert ai_connector.AiConnector(missing.storage_path).search("x") == []
    assert not missing.storage_path.exists()


def test_the_ai_connector_reads_the_chosen_folder(home, config, monkeypatch):
    user = _picked(config, home / "Mine")
    monkeypatch.setattr(user_module, "User", lambda: user)
    served = []
    monkeypatch.setattr(ai_connector.AiConnector, "serve", lambda self: served.append(self.archive_dir))
    assert ai_connector.main() == 0 and served == [home / "Mine"]


# ------------------------------------------------------------------ erase


def test_erase_removes_the_chosen_archive_and_forgets_the_choice(home, config):
    _make_archive(home / "Canvas Getter", "OTHER-1")  # an archive in the default place is not touched
    user = _picked(config, _make_archive(home / "Mine"))
    assert user.delete_all_data() is True
    assert not (home / "Mine").exists() and (home / "Canvas Getter" / "OTHER-1").is_dir()
    assert user.storage_path == home / "Canvas Getter" == _user(config).storage_path


def test_erase_refuses_a_chosen_folder_that_now_holds_other_files(home, config):
    user = _picked(config, home / "Mine")
    (home / "Mine" / "essay.docx").write_text("mine")
    assert "not Canvas Getter's" in (user.erase_refusal() or "")
    assert user.delete_all_data() is False
    assert (home / "Mine" / "essay.docx").exists() and _user(config).storage_path == home / "Mine"


def test_erase_refuses_a_missing_folder_and_keeps_the_key(missing, config):
    assert missing.delete_all_data() is False
    assert config.exists() and archive_folder.choice_file(config).exists()


def test_a_half_finished_erase_can_be_run_again(home, config, monkeypatch):
    user = _picked(config, _make_archive(home / "Mine"))
    real = shutil.rmtree

    def stuck(path, *_args, **_kwargs):
        raise PermissionError(13, "in use", str(path))
    monkeypatch.setattr(user_module.shutil, "rmtree", stuck)
    assert user.delete_all_data() is False
    monkeypatch.setattr(user_module.shutil, "rmtree", real)
    assert user.erase_refusal() is None
    assert user.delete_all_data() is True and not (home / "Mine").exists()


# ------------------------------------------------------------------ the page's folder step


def test_a_new_student_keeps_the_suggested_folder(home, config):
    server, client = _server(_user(config))
    page = _get(server, client, "setup/folder")
    assert f'value="{home / "Canvas Getter"}"' in page and "Next: connect to Canvas" not in page
    assert not (home / "Canvas Getter").exists()
    resp = _post(server, client, "setup/folder", folder=str(home / "Canvas Getter"))
    assert resp.status_code == 303 and resp.headers["Location"].endswith("/setup/folder?done=folder")
    page = _get(server, client, "setup/folder?done=folder")
    assert "Saved." in page and "Keep this folder where it is." in page
    assert "Next: connect to Canvas" in page
    assert (home / "Canvas Getter").is_dir()


def test_an_old_archive_is_found_and_nothing_downloads_again(home, config):
    with FakeCanvas() as fc:
        fc.course(1).file("week1.pdf", text_pdf("Week one"))
        first = User(home / "old", config)
        assert first.connect_canvas(URL, TOKEN)
        assert cli.run_sync(first).saved == 1
        before = {p: p.stat().st_mtime_ns for p in (home / "old").rglob("*.pdf")}
        assert before

        server, client = _server(_user(config))
        assert _post(server, client, "setup/folder", folder=str(home / "old")).status_code == 303
        assert "It already has 1 saved course." in _get(server, client, "setup/folder")
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
    assert server.sync_job.state == "done" and server.sync_job.outcome.saved == 0
    assert {p: p.stat().st_mtime_ns for p in (home / "old").rglob("*.pdf")} == before
    assert not (home / "Canvas Getter").exists()


def test_a_refused_folder_says_why_and_fills_in_one_that_works(home, config):
    (home / "Documents").mkdir()
    server, client = _server(_user(config))
    resp = _post(server, client, "setup/folder", folder=str(home / "Documents"))
    page = resp.data.decode()
    assert resp.status_code == 400 and "Canvas Getter needs its own folder" in page
    assert f'value="{(home / "Documents" / "Canvas Getter").resolve()}"' in page
    assert _user(config).folder_picked is False


def test_changing_the_folder_keeps_the_scan_and_moves_no_files(home, config):
    with FakeCanvas() as fc:
        fc.course(1).file("week1.pdf", text_pdf("Week one"))
        server, client = _server(_picked(config, home / "First"))
        _post(server, client, "connect", url=URL, token=TOKEN)
        assert server.setup_job.wait(WAIT)
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
    assert "Setup complete" in _get(server, client, "setup/first-sync")
    _post(server, client, "setup/folder", folder=str(home / "Second"))
    assert server.setup_job.state == "done" and (home / "Second" / SCAN_FILE).is_file()
    assert "Setup complete" not in _get(server, client, "setup/first-sync")
    assert list((home / "First").rglob("*.pdf")) and not list((home / "Second").rglob("*.pdf"))


def test_a_scan_is_not_left_behind_in_a_folder_that_never_held_coursework(home, config):
    with FakeCanvas() as fc:
        fc.course(1).page("Week 1")
        server, client = _server(_picked(config, home / "First"))
        _post(server, client, "connect", url=URL, token=TOKEN)
        assert server.setup_job.wait(WAIT)
    assert (home / "First" / SCAN_FILE).is_file()
    _post(server, client, "setup/folder", folder=str(home / "Second"))
    assert not (home / "First" / SCAN_FILE).exists() and (home / "Second" / SCAN_FILE).is_file()


def test_choosing_the_folder_the_default_links_to_keeps_the_scan(home, config):
    (home / "real").mkdir()
    _make_link(home / "Canvas Getter", home / "real")
    with FakeCanvas() as fc:
        fc.course(1).page("Week 1")
        server, client = _server(_user(config))
        _post(server, client, "connect", url=URL, token=TOKEN)
        assert server.setup_job.wait(WAIT)
    _post(server, client, "setup/folder", folder=str(home / "Canvas Getter"))
    assert (home / "real" / SCAN_FILE).is_file()


def test_erasing_on_the_page_goes_back_to_the_default_without_making_it(home, config):
    with FakeCanvas() as fc:
        fc.course(1).page("Week 1")
        server, client = _server(_picked(config, home / "Mine"))
        _post(server, client, "connect", url=URL, token=TOKEN)
        assert server.setup_job.wait(WAIT)
    _post(server, client, "erase", confirm="yes")
    assert not (home / "Mine").exists() and not (home / "Canvas Getter").exists()
    assert server.storage_path == home / "Canvas Getter" and server.setup_job.state == "idle"


def test_the_folder_cannot_change_while_a_sync_runs(home, config, monkeypatch):
    server, client = _server(_picked(config, home / "Mine"))
    server.sync_job.state = "running"
    assert _post(server, client, "setup/folder", folder=str(home / "Other")).status_code == 409
    server.sync_job.state = "idle"
    monkeypatch.setattr(schedule, "acquire_lock", lambda: None)  # the scheduler's sync has it
    resp = _post(server, client, "setup/folder", folder=str(home / "Other"))
    assert resp.status_code == 409 and "scheduled sync is running" in resp.data.decode()
    assert _user(config).storage_path == home / "Mine" and not (home / "Other").exists()


def test_canvas_getter_home_locks_the_step(home, config, monkeypatch):
    monkeypatch.setenv("CANVAS_GETTER_HOME", str(home / "dev"))
    server, client = _server(_user(config))
    page = _get(server, client, "setup/folder")
    assert "CANVAS_GETTER_HOME" in page and 'name="folder"' not in page
    assert _post(server, client, "setup/folder", folder=str(home / "Mine")).status_code == 409
    assert not archive_folder.choice_file(config).exists()


def test_the_step_needs_the_form_token_and_is_not_on_the_public_demo(home, config):
    server, client = _server(_user(config))
    asked = []
    server.ask_folder = lambda: asked.append(1) or (folder_dialog.CANCELLED, "")
    for action in ("setup/folder", "setup/folder/choose"):
        assert client.post(f"/{server.secret}/{action}", data={"folder": str(home / "x")}).status_code == 403
    demo = WebServer(home / "demo", host="0.0.0.0", secret="s" * 64, user=_user(config))
    for action in ("setup/folder", "setup/folder/choose"):
        assert _post(demo, demo.app.test_client(), action, folder=str(home / "x")).status_code == 404
    assert asked == [] and not (home / "x").exists()


# ------------------------------------------------------------------ the computer's folder window


def test_the_window_fills_in_the_box_and_saves_nothing(home, config):
    server, client = _server(_user(config))
    server.ask_folder = lambda: (folder_dialog.PICKED, str(home / "Mine"))
    resp = _post(server, client, "setup/folder/choose")
    assert resp.status_code == 303 and "Mine" not in resp.headers["Location"]
    assert f'value="{(home / "Mine").resolve()}"' in _get(server, client, "setup/folder?window=picked")
    assert not archive_folder.choice_file(config).exists() and not (home / "Mine").exists()


@pytest.mark.parametrize("result, words", [(folder_dialog.CANCELLED, "Nothing changed"),
                                           (folder_dialog.UNAVAILABLE, "Paste the")])
def test_cancelling_or_having_no_window_is_said(config, result, words):
    server, client = _server(_user(config))
    server.ask_folder = lambda: (result, "")
    resp = _post(server, client, "setup/folder/choose")
    assert words in _get(server, client, resp.headers["Location"].split(server.secret + "/")[1])


@pytest.mark.parametrize("result", [folder_dialog.CANCELLED, folder_dialog.UNAVAILABLE])
def test_a_pasted_folder_stays_in_the_box_when_no_folder_was_picked(home, config, result):
    server, client = _server(_user(config))
    server.ask_folder = lambda: (result, "")
    pasted = str(home / 'My "own" <place>')
    resp = _post(server, client, "setup/folder/choose", folder=pasted)
    assert "place" not in resp.headers["Location"]
    page = _get(server, client, resp.headers["Location"].split(server.secret + "/")[1])
    assert pasted in html.unescape(page) and "<place>" not in page
    # one form, so the browser sends the box along; the Enter key presses its first button, which saves
    form = page.split('id="folder-form"')[1].split("</form>")[0]
    assert form.index("Use this folder") < form.index("setup/folder/choose")


def test_only_one_window_opens_and_the_page_does_not_stop_meanwhile(config):
    server, client = _server(_user(config))
    opened, close = threading.Event(), threading.Event()
    calls = []

    def window():
        calls.append(1)
        opened.set()
        assert close.wait(WAIT)
        return folder_dialog.CANCELLED, ""
    server.ask_folder = window
    first = threading.Thread(target=_post, args=(server, server.app.test_client(), "setup/folder/choose"))
    first.start()
    assert opened.wait(WAIT) and server.busy()
    again = _post(server, client, "setup/folder/choose", folder="/pasted/here")
    page = _get(server, client, again.headers["Location"].split(server.secret + "/")[1])
    assert "already open" in page and "/pasted/here" in page
    close.set()
    first.join(WAIT)
    assert calls == [1] and not server.busy()


@pytest.mark.parametrize("platform, tool, program", [
    ("darwin", None, "osascript"),
    ("linux", "zenity", "zenity"), ("linux", "kdialog", "kdialog"), ("linux", None, None)])
def test_each_computer_has_its_own_window(monkeypatch, platform, tool, program):
    monkeypatch.setattr(folder_dialog.sys, "platform", platform)
    monkeypatch.setattr(folder_dialog.shutil, "which", lambda name: name if name == tool else None)
    args = folder_dialog.command()
    assert (args[0] if args else None) == program


@pytest.mark.parametrize("code, out, err, expected", [
    (0, "/home/me/My courses\n", "", (folder_dialog.PICKED, "/home/me/My courses")),
    (1, "", "", (folder_dialog.CANCELLED, "")),
    (1, "", "execution error: User canceled. (-128)", (folder_dialog.CANCELLED, "")),
    (1, "", "execution error: not allowed (-1743)", (folder_dialog.UNAVAILABLE, "")),
    (255, "", "cannot open display", (folder_dialog.UNAVAILABLE, "")),
    (OSError("gone"), "", "", (folder_dialog.UNAVAILABLE, "")),
    (subprocess.TimeoutExpired("x", 1), "", "", (folder_dialog.CANCELLED, ""))])
def test_what_the_window_answers(monkeypatch, code, out, err, expected):
    def run(args, **_kwargs):
        if isinstance(code, Exception):
            raise code
        return subprocess.CompletedProcess(args, code, out, err)
    monkeypatch.setattr(folder_dialog.sys, "platform", "linux")
    monkeypatch.setattr(folder_dialog, "command", lambda: ["window"])
    monkeypatch.setattr(folder_dialog.subprocess, "run", run)
    assert folder_dialog.ask() == expected


def test_the_installed_linux_app_does_not_pass_on_its_own_libraries(monkeypatch):
    monkeypatch.setattr(folder_dialog.sys, "platform", "linux")
    monkeypatch.setattr(folder_dialog.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/app/_internal")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    assert "LD_LIBRARY_PATH" not in folder_dialog.child_env()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/mine")
    assert folder_dialog.child_env()["LD_LIBRARY_PATH"] == "/mine"


# ------------------------------------------------------------------ the shortcut, and the demo


def test_after_a_change_the_shortcut_still_opens_the_same_page(home, config):
    user = _picked(config, home / "First")
    up, servers, opened = threading.Event(), [], []

    def browser(url):
        opened.append(url)
        up.set()
    page = threading.Thread(target=launcher.launch, args=(user, browser), daemon=True,
                            kwargs={"warm_up": False, "on_server": servers.append})
    page.start()
    assert up.wait(WAIT)
    server = servers[0]
    try:
        server.use_folder(home / "Second")
        again = []
        # the short idle time only matters if this wrongly starts a second page: it then ends
        assert launcher.launch(_user(config), again.append, idle_timeout=0.5,
                               idle_check_every=0.1, warm_up=False) == "opened"
        assert again == opened
    finally:
        server.stop()
        page.join(WAIT)
    assert not page.is_alive()
    left = list(config.parent.glob("web-*.json"))
    assert left == [launcher.address_file(_user(config))]  # so a bookmark keeps working
    assert json.loads(left[0].read_text())["port"] == server.port


def test_the_demo_never_uses_a_folder_outside_its_own(home):
    sys.path.insert(0, str(ROOT / "deploy"))
    try:
        from demo_first_setup import only_inside
    finally:
        sys.path.pop(0)
    real = _make_archive(home / "Canvas Getter")
    throwaway = home / "demo"
    throwaway.mkdir()
    user = _user(throwaway / "settings" / "config.json")
    server, client = _server(user)
    server.check_folder = only_inside(throwaway, server.check_folder)
    resp = _post(server, client, "setup/folder", folder=str(real))
    assert resp.status_code == 400 and "never touch your real files" in resp.data.decode()
    assert user.folder_picked is False
    inside = throwaway / "My coursework"
    assert _post(server, client, "setup/folder", folder=str(inside)).status_code == 303


def _broken():
    raise OSError("blocked")


@pytest.mark.parametrize("window, expected", [
    (lambda: "C:\\Mine", (folder_dialog.PICKED, "C:\\Mine")), (lambda: "", (folder_dialog.CANCELLED, "")),
    (_broken, (folder_dialog.UNAVAILABLE, ""))])
def test_windows_opens_its_own_window_without_starting_a_program(monkeypatch, capsys, window, expected):
    """The real window is checked on Windows by packaging/windows/check_folder_step.py."""
    monkeypatch.setattr(folder_dialog.sys, "platform", "win32")
    monkeypatch.setattr(folder_dialog, "_windows_window", window)
    monkeypatch.setattr(folder_dialog.subprocess, "run", lambda *a, **k: pytest.fail("started a program"))
    assert folder_dialog.ask() == expected
    assert ("did not open: blocked" in capsys.readouterr().err) == (window is _broken)
