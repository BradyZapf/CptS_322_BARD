"""#132: the rest of the first-time student walkthrough. Spec: specs/features/S3-10-move-off-cli/ (R10).

Only Setup is offered until something is downloaded; Welcome says what is needed; Settings says
when automatic sync runs; Erase is in plain words; and every page says when the last sync,
whoever ran it (the scheduler, an earlier launch), was cut off, failed or had its access key
rejected. Canvas is the hand-written FakeCanvas; the scheduler is never touched.
"""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import requests

from canvas_getter import cli, last_sync, schedule
from canvas_getter.user import User
from canvas_getter.web import extras
from canvas_getter.web.server import WebServer
from canvas_getter.web.sync_job import SyncJob
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def nothing_real(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path / "home")
    monkeypatch.setattr(schedule, "status", lambda: "off")
    monkeypatch.setattr(extras, "ocr_status", lambda saved="": extras.NO_MODEL)
    monkeypatch.setattr(extras, "meaning_status", lambda: extras.READY)


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


@pytest.fixture
def connected_user(user) -> User:
    """Connected, with one course already on disk."""
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    (user.storage_path / "BIO-106").mkdir(parents=True)
    return user


def _server(user: User | None, host: str = "127.0.0.1", archive: Path | None = None):
    folder = user.storage_path if user else archive
    folder.mkdir(parents=True, exist_ok=True)
    server = WebServer(folder, host=host, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _post(server, client, action: str, data: dict | None = None):
    return client.post(f"/{server.secret}/{action}",
                       data={"csrf_token": server.csrf_token, **(data or {})})


def _get(server, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return resp.data.decode()


def _header(page: str) -> str:
    return page.split("<main")[0]


def _canvas(fc: FakeCanvas) -> None:
    bio = fc.course(1, term="2026 Spring")
    bio.code, bio.name = "BIO-106", "Introductory Biology"
    bio.file("lecture.pdf", text_pdf("Lecture"))


def _record(user: User, state: str, pid: int | None = None) -> None:
    """The file as another process (the scheduler, an earlier launch) left it."""
    last_sync.record_path(user.config_file).write_text(json.dumps({
        "state": state, "pid": os.getpid() if pid is None else pid,
        "started": "2026-12-20T16:00:00+00:00",
        "finished": None if state == "running" else "2026-12-20T16:05:00+00:00"}))


def _dead_pid() -> int:
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    return done.pid


# ------------------------------------------------------------------ setup pages


def test_only_setup_is_offered_until_something_is_downloaded(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        server, client = _server(user)
        _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert server.setup_job.wait(WAIT)
        header = _header(_get(server, client, "setup/connect"))
        assert ">Setup</a></li>" in header
        for tab in ("Courses", "Due next", "Coverage", "Search", "Sync"):
            assert f">{tab}</a></li>" not in header, tab
        assert 'id="site-search"' not in header
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    header = _header(_get(server, client, "setup/first-sync"))
    for tab in ("Courses", "Due next", "Coverage", "Search", "Sync", "Setup"):
        assert f">{tab}</a></li>" in header, tab
    assert 'id="site-search"' in header


def test_the_public_demo_always_has_its_tabs(tmp_path):
    server, client = _server(None, host="0.0.0.0", archive=tmp_path / "demo")
    header = _header(_get(server, client, ""))
    assert ">Courses</a></li>" in header and 'id="site-search"' in header


def test_welcome_says_what_the_student_will_need(user):
    server, client = _server(user)
    needs = _get(server, client, "setup/welcome").split('id="you-need"')[1].split("</ul>")[0]
    assert "Canvas open" in needs and "access key" in needs and "internet" in needs


def test_settings_says_when_automatic_sync_runs_as_the_scheduler_does(user):
    server, client = _server(user)
    page = _get(server, client, "setup/settings")
    assert "Every day at 8 AM" in page and "Every Monday at 8 AM" in page
    assert "OnCalendar=*-*-* 08:00:00" in schedule._linux_timer("daily")
    assert "OnCalendar=Mon *-*-* 08:00:00" in schedule._linux_timer("weekly")


def test_erase_is_in_plain_words_with_the_file_list_under_it(connected_user):
    server, client = _server(connected_user)
    page = _get(server, client, "setup/erase")
    summary = page.split('id="erase-summary"')[1].split("</ul>")[0]
    assert str(connected_user.storage_path) in summary and "1 saved course" in summary
    assert "Canvas access key" in summary and connected_user.config_file.name not in summary
    assert "BIO-106/" in page.split("<details>")[1].split("</details>")[0]


# ------------------------------------------------------------------ the last sync


@pytest.mark.parametrize("state, words", [("running", "did not finish"), ("failed", "did not work")])
def test_a_sync_cut_off_or_failed_elsewhere_is_said_on_every_page(connected_user, state, words):
    _record(connected_user, state, pid=_dead_pid())
    server, client = _server(connected_user)
    for path in ("", "setup", "coverage", "sync"):
        page = _get(server, client, path)
        assert words in page and f'href="/{server.secret}/sync">Go to Sync' in page, path


def test_a_good_running_or_unreadable_last_sync_shows_no_banner(connected_user):
    server, client = _server(connected_user)
    for state in ("done", "running"):  # running: this process is alive
        _record(connected_user, state)
        assert "sync-banner" not in _get(server, client, ""), state
    last_sync.record_path(connected_user.config_file).write_text("not json")
    assert "sync-banner" not in _get(server, client, "")


def test_syncing_again_from_the_page_clears_the_banner(connected_user):
    _record(connected_user, "failed")
    server, client = _server(connected_user)
    assert "sync-banner" in _get(server, client, "")
    with FakeCanvas() as fc:
        _canvas(fc)
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
    assert "sync-banner" not in _get(server, client, "")


def test_a_failure_after_this_pages_own_sync_still_shows(connected_user):
    server, client = _server(connected_user)
    with FakeCanvas() as fc:
        _canvas(fc)
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
    with pytest.raises(RuntimeError), last_sync.recording(connected_user.config_file):
        raise RuntimeError("the scheduled sync failed")
    assert "sync-banner" in _get(server, client, "")


def test_this_pages_own_failed_sync_is_not_said_twice(connected_user, monkeypatch):
    def offline(self):
        raise requests.ConnectionError("no internet")
    monkeypatch.setattr("canvas_getter.canvas_connection.CanvasConnection.verify_token", offline)
    server, client = _server(connected_user)
    _post(server, client, "sync")
    assert server.sync_job.wait(WAIT)
    assert last_sync.read(connected_user.config_file).state == last_sync.FAILED
    page = _get(server, client, "sync")
    assert "Canvas Getter could not reach Canvas, so nothing new was downloaded" in page
    assert "saved files are safe" in page and "press Sync now" in page
    assert "unexpected error" not in page and "sync-banner" not in page


def test_a_key_rejected_in_a_scheduled_sync_shows_the_banner_until_reconnecting(connected_user):
    with FakeCanvas(token="a-newer-key"):
        assert cli.run_sync(connected_user).token_rejected
    server, client = _server(connected_user)
    assert "Your Canvas access key stopped working" in _get(server, client, "")
    with FakeCanvas():
        _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert server.setup_job.wait(WAIT)
    assert "stopped working" not in _get(server, client, "")


def test_every_sync_records_how_it_ended_and_nothing_private(connected_user, monkeypatch):
    path = last_sync.record_path(connected_user.config_file)
    during = []
    with FakeCanvas() as fc:
        _canvas(fc)
        cli.run_sync(connected_user,
                     progress=lambda line: during.append(json.loads(path.read_text())["state"]))
    assert set(during) == {"running"}
    assert last_sync.read(connected_user.config_file).state == last_sync.DONE
    assert set(json.loads(path.read_text())) == {"state", "pid", "started", "finished"}
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def offline(self):
        raise requests.ConnectionError("no internet")
    monkeypatch.setattr("canvas_getter.canvas_connection.CanvasConnection.verify_token", offline)
    with pytest.raises(requests.ConnectionError):
        cli.run_sync(connected_user)
    assert last_sync.read(connected_user.config_file).state == last_sync.FAILED


def test_a_sync_without_the_course_list_counts_as_failed(connected_user):
    with FakeCanvas() as fc:
        fc.fail(500, "/api/v1/courses")
        cli.run_sync(connected_user)
    assert last_sync.read(connected_user.config_file).state == last_sync.FAILED


def test_a_first_sync_without_the_course_list_is_not_setup_complete(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        server, client = _server(user)
        _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert server.setup_job.wait(WAIT)
        fc.fail(500, "/api/v1/courses")
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    page = _get(server, client, "setup/first-sync")
    assert "Canvas did not send your course list" in page and "Stopped." in page
    assert "Setup complete" not in page


def test_a_record_that_cannot_be_written_never_stops_a_sync(connected_user, monkeypatch):
    def full(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(last_sync.tempfile, "mkstemp", full)
    with last_sync.recording(connected_user.config_file) as record:
        record.state = last_sync.DONE
    assert last_sync.read(connected_user.config_file) is None


def test_erase_removes_the_last_sync_record(connected_user):
    _record(connected_user, "failed")
    assert connected_user.delete_all_data()
    assert not last_sync.record_path(connected_user.config_file).exists()


# ------------------------------------------------------------------ the demo


def test_the_demo_answers_a_wrong_address_like_the_real_app(user):
    sys.path.insert(0, str(ROOT / "deploy"))
    try:
        import demo_first_setup as demo
    finally:
        sys.path.remove(str(ROOT / "deploy"))
    fc = FakeCanvas()
    fc._answer = demo.only_the_demo_canvas(fc._answer, URL)
    with fc:
        server, client = _server(user)
        resp = _post(server, client, "connect", {"url": "https://example.canvas.com", "token": TOKEN})
    assert resp.status_code == 400
    assert b"Could not reach Canvas at https://example.canvas.com" in resp.data


@pytest.mark.parametrize("error, words", [
    (requests.Timeout("slow"), "could not reach Canvas"),
    (OSError(errno.ENOSPC, "No space left on device"), "Your disk is full"),
    (sqlite3.OperationalError("database or disk is full"), "Your disk is full"),
    (PermissionError(errno.EACCES, "denied"), "unexpected error"),
])
def test_a_sync_that_raises_says_what_happened(connected_user, error, words):
    def run(user, progress):
        raise error
    job = SyncJob(connected_user, run=run)
    job.start()
    assert job.wait(WAIT)
    assert words in job.message


def _run_with(user, monkeypatch, missed):
    """A finished first-sync page whose report missed `missed`, for one chosen course."""
    real = cli.SyncCoursework.sync

    def sync(self, term=None):
        report = real(self, term)
        for code in [c.code for c in report.courses][:1]:
            report.record_missed(code, missed)
        return report

    monkeypatch.setattr(cli.SyncCoursework, "sync", sync)
    server, client = _server(user)
    with FakeCanvas() as fc:
        _canvas(fc)
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    return " ".join(_get(server, client, "setup/first-sync").split())


def test_a_skipped_course_is_not_setup_complete_nor_a_good_last_sync(connected_user, monkeypatch):
    page = _run_with(connected_user, monkeypatch,
                     "not tried: Canvas was unreachable for 3 courses in a row")
    assert "Setup is not finished" in page and "1 course is still missing" in page
    assert "saved files are safe" in page and "press Sync again" in page
    assert "Setup complete" not in page and "instructor's choice" not in page
    assert last_sync.read(connected_user.config_file).state == last_sync.FAILED


def test_a_course_canvas_refuses_still_finishes_setup(connected_user, monkeypatch):
    page = _run_with(connected_user, monkeypatch, "forbidden by the instructor (403)")
    assert "Setup complete" in page and "not finished" not in page
    assert last_sync.read(connected_user.config_file).state == last_sync.DONE


def test_a_scan_is_saved_but_not_searchable_and_more_points_to_the_full_report(
        connected_user, monkeypatch):
    real = cli.SyncCoursework.sync

    def sync(self, term=None):
        report = real(self, term)
        report.record_missed("scan.pdf", "no text found, probably a scan")
        for n in range(21):
            report.record_missed(f"locked{n}.pdf", "locked")
        return report

    monkeypatch.setattr(cli.SyncCoursework, "sync", sync)
    server, client = _server(connected_user)
    with FakeCanvas() as fc:
        _canvas(fc)
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    page = " ".join(_get(server, client, "setup/first-sync").split())
    assert "Saved, but not searchable" in page
    assert 'href="#sync-result">Full report</a>' in page and "Coverage page" not in page


def test_a_full_disk_is_not_setup_complete_nor_a_good_last_sync(connected_user, monkeypatch):
    from canvas_getter import models
    real = os.replace

    def replace(source, target):
        if models.SAVING_PREFIX in str(source):
            raise OSError(errno.ENOSPC, "No space left on device")
        real(source, target)

    monkeypatch.setattr(models.os, "replace", replace)
    server, client = _server(connected_user)
    with FakeCanvas() as fc:
        _canvas(fc)
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    page = " ".join(_get(server, client, "setup/first-sync").split())
    assert "Setup is not finished" in page and "Free up some space" in page
    assert "Check your internet" not in page and "Setup complete" not in page
    assert last_sync.read(connected_user.config_file).state == last_sync.FAILED
