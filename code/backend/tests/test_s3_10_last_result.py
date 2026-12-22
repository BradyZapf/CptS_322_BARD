"""The last finished sync's result is kept, so the page can show it after a restart or after a
scheduled sync. Canvas is the hand-written FakeCanvas; the scheduler is never touched.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime
from pathlib import Path

import pytest

from canvas_getter import cli, last_sync, schedule
from canvas_getter.user import User
from canvas_getter.web import extras
from canvas_getter.web.server import WebServer, _next_sync
from fakes import TOKEN, URL, FakeCanvas, text_pdf


@pytest.fixture(autouse=True)
def nothing_real(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path / "home")
    monkeypatch.setattr(schedule, "status", lambda: "off")
    monkeypatch.setattr(extras, "ocr_status", lambda saved="": extras.NO_MODEL)
    monkeypatch.setattr(extras, "meaning_status", lambda: extras.READY)


@pytest.fixture
def user(tmp_path) -> User:
    user = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    return user


def _sync(user: User, blocked: bool = False, down: bool = False) -> None:
    with FakeCanvas() as fc:
        bio = fc.course(1, term="2026 Spring")
        bio.code, bio.name = "BIO-106", "Introductory Biology"
        bio.file("lecture.pdf", text_pdf("Lecture"))
        if blocked:
            bio.file("answers.pdf", locked=True)
        if down:
            fc.fail(500, "/api/v1/courses")
        cli.run_sync(user)


def _page(user: User, path: str) -> str:
    """A page of a server started now, as after a restart."""
    server = WebServer(user.storage_path, host="127.0.0.1", secret="s" * 64, user=user)
    response = server.app.test_client().get(f"/{server.secret}/{path}")
    assert response.status_code == 200
    return response.data.decode()


def _result(user: User) -> last_sync.SyncResult | None:
    return last_sync.read_result(user.config_file, user.storage_path)


def test_a_sync_is_saved_privately_without_the_access_key(user):
    _sync(user, blocked=True)
    path = last_sync.result_path(user.config_file)
    if os.name == "posix":  # Windows has no owner-only mode bits
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert TOKEN not in path.read_text(encoding="utf-8")
    result = _result(user)
    assert result.courses[0][:2] == ("BIO-106", "Introductory Biology")
    assert result.saved and not result.unfinished
    assert [(c, w) for c, w, _, _ in result.missed] == [("BIO-106", "answers.pdf")]


def test_the_pages_show_it_after_a_restart(user):
    _sync(user, blocked=True)
    sync = _page(user, "sync")
    assert "Last synced: " in sync and "BIO-106" in sync and "has been recorded" not in sync
    first = _page(user, "setup/first-sync")
    assert "Setup complete" in first and "Last synced: " in first and "Not started" not in first
    coverage = _page(user, "coverage")
    assert "What could not be saved" in coverage and "answers.pdf" in coverage
    assert "BIO-106: 1 not saved" in coverage
    due = _page(user, "due")
    assert "As of the last sync, " in due and '/sync">Sync</a> to check' in due


def test_an_unfinished_sync_still_says_so_after_a_restart(user, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("canvas_getter.sync.write_atomic", full)
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Spring").assignment("Lab 1")
        cli.run_sync(user)
    assert _result(user).not_written
    page = _page(user, "setup/first-sync")
    assert "Setup is not finished" in page and "Setup complete" not in page


def test_a_sync_that_read_nothing_keeps_the_older_result(user):
    _sync(user)
    before = last_sync.result_path(user.config_file).read_bytes()
    _sync(user, down=True)
    assert last_sync.result_path(user.config_file).read_bytes() == before


def test_a_later_scheduled_sync_wins_over_what_an_open_page_holds(user):
    server = WebServer(user.storage_path, host="127.0.0.1", secret="s" * 64, user=user)
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Spring")
        assert server.sync_job.start() == "started"
        assert server.sync_job.wait(30)
    assert server.saved_result() is None  # its own result is the current one
    _sync(user, blocked=True)
    assert server.saved_result().missed_total == 1


def test_the_saved_result_is_cut_to_size_and_keeps_its_counts(user):
    many = [("BIO-106", "x" * 1000 + str(i), "é" * 1000, False) for i in range(5000)]
    last_sync.write_result(user.config_file, last_sync.SyncResult(
        str(user.storage_path), 1, True, 2, 3, [], many, missed_total=5000))
    assert last_sync.result_path(user.config_file).stat().st_size <= last_sync.MAX_BYTES
    result = _result(user)
    assert (result.missed_total, result.unfinished, result.not_written) == (5000, True, 3)
    assert 0 < len(result.missed) <= last_sync.MAX_MISSED
    made_up = "7~" + "k" * 40  # the shape of a Canvas access key
    last_sync.write_result(user.config_file, last_sync.SyncResult(
        str(user.storage_path), 0, False, 0, 0, [], [("", "a", f"bad {made_up}", False)]))
    assert made_up not in last_sync.result_path(user.config_file).read_text(encoding="utf-8")


def test_scans_never_push_a_file_that_was_not_saved_out_of_the_list(user):
    scans = [("BIO-106", f"scan{i}.pdf", "a scan", True) for i in range(600)]
    last_sync.write_result(user.config_file, last_sync.SyncResult(
        str(user.storage_path), 600, False, 0, 0, [],
        [*scans, ("BIO-106", "gone.pdf", "refused", False)], missed_total=601))
    assert "gone.pdf" in [what for _, what, _, _ in _result(user).missed]


def test_a_key_rejected_partway_says_so_after_a_restart(user):
    with FakeCanvas() as fc:
        for number, code in ((1, "BIO-106"), (2, "CPTS-322")):
            course = fc.course(number, term="2026 Spring")
            course.code = code
            course.assignment("Lab 1")
        fc.fail(401, "/api/v1/courses/1002/assignments")
        assert cli.run_sync(user).token_rejected
    assert _result(user).unfinished and _result(user).saved
    for path in ("sync", "setup/first-sync"):
        page = _page(user, path)
        assert "Canvas stopped accepting your access key" in page
        assert "Check your internet" not in page and "Press Sync now to get the rest" not in page


@pytest.mark.parametrize("damage", ["not json", "[]", "{}", '{"when": 5}', "[" * 100000,
                                    " " * (600 * 1024)])
def test_a_damaged_file_is_treated_as_none(user, damage):
    last_sync.result_path(user.config_file).write_text(damage)
    assert _result(user) is None
    assert "No sync has been recorded yet." in _page(user, "sync")


def test_another_folders_result_is_not_shown(user):
    _sync(user)
    saved = json.loads(last_sync.result_path(user.config_file).read_text(encoding="utf-8"))
    assert last_sync.read_result(user.config_file, Path(saved["folder"]) / "other") is None


def test_disconnect_keeps_it_and_erase_removes_it(user):
    _sync(user)
    user.disconnect()
    assert last_sync.result_path(user.config_file).exists()
    assert "Last synced: " in _page(user, "sync")
    assert user.delete_all_data()
    assert not last_sync.result_path(user.config_file).exists()


@pytest.mark.parametrize("every, now, expected", [
    ("daily", "2026-12-22 07:00", "2026-12-22 08:00"),
    ("daily", "2026-12-22 09:00", "2026-12-23 08:00"),
    ("weekly", "2026-12-22 07:00", "2026-12-28 08:00"),
])
def test_the_next_automatic_sync(monkeypatch, every, now, expected):
    monkeypatch.setattr(schedule, "status", lambda: every)
    when = _next_sync(datetime.fromisoformat(now))
    assert when.replace(tzinfo=None) == datetime.fromisoformat(expected)


def test_no_next_sync_when_it_is_off_or_broken(user, monkeypatch):
    for status in ("off", "daily (interpreter missing: /x)"):
        monkeypatch.setattr(schedule, "status", lambda status=status: status)
        assert _next_sync(datetime(2026, 12, 22)) is None
    monkeypatch.setattr(schedule, "status", lambda: "daily")
    assert "Next automatic sync: " in _page(user, "sync")
