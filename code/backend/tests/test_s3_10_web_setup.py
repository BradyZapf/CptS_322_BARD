"""S3-10 Move off the CLI, slice (f): setup from the web page (NFR-05, FR-02, FR-04).
Spec: specs/features/S3-10-move-off-cli/ (R3)
Backend: S3-14 (canvas_getter.setup, User.save_choices, canvas_getter.schedule), unchanged here.

The scans here are real: the page runs S3-14's scan against the hand-written FakeCanvas. The
scheduler is never really changed: its enable/disable functions are replaced by recorders.
Tests check what the page shows, what it saves and what it refuses, not only status codes.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from canvas_getter import cli, schedule, setup
from canvas_getter.models import Course, CourseEstimate
from canvas_getter.user import User
from canvas_getter.web import setup_job
from canvas_getter.web.server import WebServer
from canvas_getter.web.setup_job import CRASHED, NOT_CONNECTED, SetupJob, size_text, time_text
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30  # seconds; a fake scan takes well under one


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    """The scheduler's files live under a throwaway home, never the real ~/.canvas-getter."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


@pytest.fixture
def scheduler(monkeypatch):
    """Record schedule changes instead of touching the computer's real scheduler."""
    calls: list[str] = []
    state = {"every": "off"}

    def enable(every: str) -> None:
        calls.append(every)
        state["every"] = every

    def disable() -> None:
        calls.append("off")
        state["every"] = "off"

    monkeypatch.setattr(schedule, "enable", enable)
    monkeypatch.setattr(schedule, "disable", disable)
    monkeypatch.setattr(schedule, "status", lambda: state["every"])
    return calls


def _server(user: User | None, host: str = "127.0.0.1") -> tuple[WebServer, object]:
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _post(server: WebServer, client, action: str, data: dict | None = None, **extra):
    form = {"csrf_token": server.csrf_token}
    form.update(data or {})
    return client.post(f"/{server.secret}/setup/{action}", data=form, **extra)


def _page(server: WebServer, client, query: str = "", step: str = "terms") -> str:
    """A step of the setup wizard (#132): the scan and the courses are the Terms step."""
    resp = client.get(f"/{server.secret}/setup/{step}{query}")
    assert resp.status_code == 200
    return resp.data.decode()


def _settings(server: WebServer, client, query: str = "") -> str:
    """The Settings step (#132): the parts to download and automatic sync."""
    return _page(server, client, query, step="settings")


def _canvas(fc: FakeCanvas) -> None:
    """Three courses over two terms: one with files in the Files tab, one that hides the tab and
    posts files through a module (the scan still counts them, as sync finds them), and a
    finished course from last term with no files."""
    c1 = fc.course(1, term="2026 Fall")
    c1.file("week1.pdf", text_pdf("Week one notes"))
    c1.file("week2.pdf", text_pdf("Week two notes"))
    c1.page("Welcome", "<p>Office hours are on Tuesday.</p>")
    c2 = fc.course(2, term="2026 Fall").block("files")
    c2.module("Week 1", [c2.file("slides.pdf", text_pdf("Slides"), listed=False)])
    c2.page("Intro", "<p>Read chapter one.</p>")
    fc.course(3, term="2026 Spring", active=False).page("Old syllabus")


def _scanned(fc: FakeCanvas, user: User) -> tuple[WebServer, object]:
    """A connected page whose scan has finished."""
    _canvas(fc)
    assert user.connect_canvas(URL, TOKEN)
    server, client = _server(user)
    assert _post(server, client, "scan").status_code == 303
    assert server.setup_job.wait(WAIT)
    return server, client


def _connect(user: User) -> None:
    """Save a connection through the fake, so no test ever looks up a real address."""
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)


def _config(user: User) -> dict:
    return json.loads(user.config_file.read_text())


# ------------------------------------------------------------------ R3 scan in the background


def test_scanning_lists_every_term_with_each_courses_file_count(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        resp = _post(server, client, "scan")
        assert resp.status_code == 303
        assert resp.headers["Location"].endswith(f"/{server.secret}/setup/terms?done=scan")
        assert server.setup_job.wait(WAIT)

    status = client.get(f"/{server.secret}/setup/status").get_json()
    assert status["state"] == "done" and status["count"] == 3
    counts = {row["code"]: (row["file_count"], row["current"], row["term"]) for row in status["courses"]}
    assert counts == {"FAKE-101": (2, True, "2026 Fall"), "FAKE-202": (1, True, "2026 Fall"),
                      "FAKE-303": (0, False, "2026 Spring")}
    page = _page(server, client, "?done=scan")
    assert "Scan started." in page
    assert "> 2026 Fall</label>" in page and "> 2026 Spring</label>" in page
    assert '<form id="setup-choices"' in page
    assert page.count('<span class="tag">Current</span>') == 3  # two courses and their term


def test_courses_appear_while_the_scan_is_still_running(user):
    released = threading.Event()
    courses = [Course(course_id=1, course_name="A", code="A-1", term="T"),
               Course(course_id=2, course_name="B", code="B-2", term="T")]

    def slow_scan(conn, listed, progress):
        progress(CourseEstimate(course=courses[0], file_count=4, total_bytes=2_500_000), 1, 2)
        released.wait(WAIT)
        progress(CourseEstimate(course=courses[1], file_count=1, total_bytes=10), 2, 2)
        return [], {}

    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = SetupJob(user, scan=slow_scan)
        _post(server, client, "scan")
        first = client.get(f"/{server.secret}/setup/status").get_json()
        while first["next"] < 1:
            first = client.get(f"/{server.secret}/setup/status").get_json()
        assert first["state"] == "running" and [r["code"] for r in first["courses"]] == ["A-1"]
        page = _page(server, client)
        assert "Looking at your courses&#8230; 1 of 3 so far." in page  # 3 listed by Canvas
        assert "<li>A-1: 4 files, 2.5 MB</li>" in page  # shown without JavaScript too
        assert '<form id="setup-choices"' not in page  # nothing to choose until it ends
        released.set()
        assert server.setup_job.wait(WAIT)
    later = client.get(f"/{server.secret}/setup/status?since=1").get_json()
    assert [r["code"] for r in later["courses"]] == ["B-2"] and later["next"] == 2


def test_a_second_press_while_scanning_does_not_start_another(user):
    released = threading.Event()
    runs: list[int] = []

    def slow_scan(conn, listed, progress):
        runs.append(1)
        released.wait(WAIT)
        return [], {}

    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = SetupJob(user, scan=slow_scan)
        _post(server, client, "scan")
        resp = _post(server, client, "scan")
        assert resp.headers["Location"].endswith("?done=scanning")
        assert "A scan is already running." in _page(server, client, "?done=scanning")
        released.set()
        assert server.setup_job.wait(WAIT)
    assert runs == [1]


# ------------------------------------------------------------------ R3 when the scan cannot run


def test_not_connected_disables_the_scan_and_says_how_to_connect(user):
    server, client = _server(user)
    page = _page(server, client)
    assert "Not connected to Canvas yet." in page and f'href="/{server.secret}/setup/connect"' in page
    assert "python -m canvas_getter connect" not in page  # #132: the page, not the terminal
    assert '<button type="submit" class="primary" disabled>Scan my courses</button>' in page
    _post(server, client, "scan")  # a forged press still cannot scan
    assert server.setup_job.wait(WAIT)
    assert server.setup_job.snapshot()["message"] == NOT_CONNECTED


def test_a_rejected_token_says_how_to_replace_it_and_never_shows_it(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        fc.fail(401)
        server, client = _server(user)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    page = _page(server, client)
    assert setup_job.TOKEN_REJECTED.split("\n")[1] in page  # #132: how to fix it on the page
    assert "The scan stopped." in page and TOKEN not in page


def test_canvas_out_of_reach_says_so_plainly(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        fc.fail("unreachable")
        server, client = _server(user)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    assert server.setup_job.snapshot()["message"].startswith("Could not list your courses:")


def test_a_crash_ends_the_scan_with_a_plain_message_and_no_details(user):
    def broken(conn, listed, progress):
        raise RuntimeError("secret internal detail")

    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = SetupJob(user, scan=broken)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    page = _page(server, client)
    assert CRASHED in page and "secret internal detail" not in page
    assert server.setup_job.state == "failed"


# ------------------------------------------------------------------ R3 choose and save


def test_saving_chosen_courses_and_parts_writes_them_and_keeps_the_token(user):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    before = _config(user)
    # #132: courses are the Terms step, the parts the Settings step; each keeps the other
    resp = _post(server, client, "save", {"scope": "chosen", "course": ["1001", "1003"]})
    assert resp.status_code == 303 and resp.headers["Location"].endswith("/setup/settings?done=saved")
    assert _config(user)["choices"]["courses"] == [1001, 1003]
    resp = _post(server, client, "parts", {"part": ["pages", "files"]})
    # #132: saving Settings stays on Settings
    assert resp.status_code == 303 and resp.headers["Location"].endswith("/setup/settings?done=settings-saved")
    after = _config(user)
    assert (after["url"], after["token"]) == (before["url"], before["token"])
    assert after["choices"] == {"courses": [1001, 1003], "parts": ["files", "pages"],
                                "schedule": "off", "ocr": False,
                                "past_terms": False}  # #115: not ticked
    page = _page(server, client, "?done=saved")
    assert "Choices saved." in page
    assert 'id="scope-chosen" type="radio" name="scope" value="chosen" checked' in page
    assert 'value="1001" data-term="1" checked' in page and 'value="1003" data-term="2" checked' in page
    assert 'value="1002" data-term="1">' in page  # not ticked
    settings = _settings(server, client, "?done=saved")
    assert 'id="part-files" type="checkbox" name="part" value="files" checked' in settings
    assert 'value="assignments">' in settings  # not ticked


def test_all_current_courses_saves_the_default_that_follows_new_terms(user):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    _post(server, client, "save", {"scope": "all", "course": ["1003"]})
    assert _config(user)["choices"]["courses"] is None
    assert user.load_choices().courses is None
    page = _page(server, client)
    # The current courses are ticked, ready if the user switches to choosing them one by one.
    assert 'value="1001" data-term="1" checked' in page and 'value="1002" data-term="1" checked' in page
    assert 'value="1003" data-term="2">' in page


@pytest.mark.parametrize("action, form, problem, message", [
    ("save", {"scope": "chosen", "course": ["999999"]}, "no-courses", "Tick at least one course"),
    ("save", {"scope": "chosen", "course": ["../1001", "1001; drop"]}, "no-courses",
     "Tick at least one course"),
    ("parts", {"part": ["grades", ""]}, "no-parts", "Tick at least one kind of coursework"),
    ("parts", {}, "no-parts", "Tick at least one kind of coursework"),
])
def test_a_choice_that_cannot_be_saved_saves_nothing_and_says_why(user, action, form, problem, message):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    before = user.config_file.read_text()
    resp = _post(server, client, action, form)
    step = "terms" if action == "save" else "settings"
    assert resp.headers["Location"].endswith(f"/setup/{step}?problem={problem}")
    assert user.config_file.read_text() == before
    page = _page(server, client, f"?problem={problem}", step=step)
    assert message in page and "Nothing was saved." in page


def test_choosing_courses_before_any_scan_asks_for_a_scan_first(user):
    _connect(user)
    server, client = _server(user)
    resp = _post(server, client, "save", {"scope": "chosen", "course": ["1001"], "part": ["pages"]})
    assert resp.headers["Location"].endswith("?problem=scan-first")
    assert "choices" not in _config(user)


def test_saving_without_a_connection_says_to_connect(user):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    user.config_file.unlink()  # disconnected in another window after the scan
    resp = _post(server, client, "save", {"scope": "all", "part": ["pages"]})
    assert resp.headers["Location"].endswith("?problem=not-connected")
    assert not user.config_file.exists()


def test_saving_keeps_the_automatic_sync_setting(user, scheduler):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
        _post(server, client, "schedule", {"every": "weekly"})
    _post(server, client, "save", {"scope": "all", "part": ["files"]})
    assert _config(user)["choices"]["schedule"] == "weekly"


def test_saving_keeps_the_ocr_setting(user):
    # #130: choosing courses on the page must not turn OCR back off.
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    choices = user.load_choices()
    choices.ocr = True
    user.save_choices(choices)
    _post(server, client, "save", {"scope": "all", "part": ["files"]})
    assert _config(user)["choices"]["ocr"] is True


def test_the_next_sync_uses_the_choices_saved_on_the_page(user):
    # The point of setup: a sync started from the page afterwards reads only what was chosen.
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
        _post(server, client, "save", {"scope": "chosen", "course": ["1001"]})
        _post(server, client, "parts", {"part": ["pages"]})
        client.post(f"/{server.secret}/sync", data={"csrf_token": server.csrf_token})
        assert server.sync_job.wait(WAIT)
    archive = user.storage_path
    assert (archive / "FAKE-101" / "pages").is_dir()
    assert not (archive / "FAKE-101" / "files").exists()
    assert not (archive / "FAKE-202").exists()


# ------------------------------------------------------------------ R3 the running total


def test_the_running_total_is_s3_14s_total_for_the_ticked_courses(user):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
    estimates = server.setup_job.estimates
    url = f"/{server.secret}/setup/total"
    one = client.get(f"{url}?scope=chosen&course=1001").get_json()["total"]
    expected = setup.total_for(estimates, selected=[1001])
    assert one.startswith(f"1 course: about {expected.file_count} files, {size_text(expected.total_bytes)}")
    assert one.endswith(", less than a minute")
    both = client.get(f"{url}?scope=chosen&course=1001&course=1002").get_json()["total"]
    assert both.startswith("2 courses: about 3 files,")
    every = client.get(f"{url}?scope=all").get_json()["total"]
    assert every.startswith("2 courses: about 3 files,")  # all current courses: FAKE-101 and FAKE-202
    none = client.get(f"{url}?scope=chosen").get_json()["total"]
    assert none == "Tick at least one course, or choose all current courses."
    page = _page(server, client)
    assert f'<p id="setup-total" class="setup-total" role="status" aria-live="polite">{every}</p>' in page


def test_a_course_that_could_not_be_counted_makes_the_total_a_lower_bound(user):
    def scan(conn, listed, progress):
        a = Course(course_id=1001, course_name="A", code="FAKE-101", term="T")
        b = Course(course_id=1002, course_name="B", code="FAKE-202", term="T")
        progress(CourseEstimate(course=a, file_count=2, total_bytes=3000,
                                estimated_seconds=0.003), 1, 2)
        progress(CourseEstimate(course=b, reason="Files tab is switched off"), 2, 2)
        return [], {}

    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = SetupJob(user, scan=scan)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    total = client.get(f"/{server.secret}/setup/total?scope=chosen&course=1001&course=1002").get_json()
    assert total["total"] == ("At least 2 courses: 2 files, 3.0 KB, less than a minute. "
                              "Some courses could not be counted, so it may take longer.")
    assert "Unknown: Files tab is switched off" in _page(server, client)


def test_size_and_time_read_like_a_person_would_say_them():
    assert [size_text(n) for n in (0, 999, 1000, 740_000, 12_500_000, 1_200_000_000,
                                   3_000_000_000_000)] == [
        "0 B", "999 B", "1.0 KB", "740 KB", "12.5 MB", "1.2 GB", "3.0 TB"]
    assert [time_text(s) for s in (None, 5, 90, 3600, 4800)] == [
        "", "less than a minute", "about 1 to 2 minutes", "about 40 minutes to over an hour",
        "about 55 minutes to over an hour"]


# ------------------------------------------------------------------ R3 automatic sync


def test_turning_automatic_sync_on_and_off_from_the_page(user, scheduler):
    _connect(user)
    server, client = _server(user)
    assert "Now: <strong id=\"schedule-now\">off</strong>" in _settings(server, client)
    resp = _post(server, client, "schedule", {"every": "daily"})
    assert resp.status_code == 303 and resp.headers["Location"].endswith("?done=schedule")
    assert scheduler == ["daily"] and _config(user)["choices"]["schedule"] == "daily"
    page = _settings(server, client, "?done=schedule")
    assert '<strong id="schedule-now">daily</strong>' in page
    assert '<option value="daily" selected>' in page
    _post(server, client, "schedule", {"every": "off"})
    assert scheduler == ["daily", "off"] and _config(user)["choices"]["schedule"] == "off"


def test_not_connected_the_page_points_to_connect_and_the_cli_to_the_command(user, scheduler, capsys):
    # #132: the same check, each in its own words: the page never sends a student to a terminal.
    server, client = _server(user)
    _post(server, client, "schedule", {"every": "weekly"})  # not connected
    page = _settings(server, client, "?done=schedule")
    assert f'<p class="status-reason" role="status">{NOT_CONNECTED}</p>' in page
    assert "python -m canvas_getter" not in page
    assert cli.set_schedule(user, "weekly") == 1
    assert capsys.readouterr().out.strip() == "Not connected yet. Run: python -m canvas_getter connect"
    assert scheduler == []


def test_a_scheduler_failure_is_shown_and_nothing_is_recorded(user, scheduler, monkeypatch):
    def failing(every: str) -> None:
        raise OSError("schtasks said no")

    monkeypatch.setattr(schedule, "enable", failing)
    _connect(user)
    server, client = _server(user)
    _post(server, client, "schedule", {"every": "daily"})
    page = _settings(server, client, "?done=schedule")
    assert "Could not change the sync schedule: schtasks said no" in page
    assert user.load_choices().schedule == "off"


def test_an_unknown_schedule_is_refused(user, scheduler):
    server, client = _server(user)
    assert _post(server, client, "schedule", {"every": "hourly"}).status_code == 400
    assert scheduler == []


def test_the_schedule_message_shows_only_right_after_a_change(user, scheduler):
    _connect(user)
    server, client = _server(user)
    _post(server, client, "schedule", {"every": "daily"})
    assert '<p class="notice" role="status">daily</p>' in _settings(server, client, "?done=schedule")
    assert '<p class="notice" role="status">daily</p>' not in _settings(server, client)


# ------------------------------------------------------------------ R1 the setup actions stay safe


@pytest.mark.parametrize("action", ["scan", "save", "schedule"])
def test_a_setup_action_without_the_csrf_token_is_refused(user, scheduler, action):
    server, client = _server(user)
    resp = client.post(f"/{server.secret}/setup/{action}", data={"every": "daily", "scope": "all",
                                                                  "part": "pages"})
    assert resp.status_code == 403
    assert server.setup_job.state == "idle" and scheduler == []


@pytest.mark.parametrize("action", ["scan", "save", "schedule"])
def test_a_setup_action_from_another_site_is_refused(user, scheduler, action):
    server, client = _server(user)
    resp = _post(server, client, action, {"every": "daily"},
                 headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403 and scheduler == []


@pytest.mark.parametrize("action", ["scan", "save", "schedule"])
def test_a_setup_action_without_the_secret_is_refused(user, action):
    server, client = _server(user)
    resp = client.post(f"/setup/{action}", data={"csrf_token": server.csrf_token})
    assert resp.status_code in (403, 405)
    assert server.setup_job.state == "idle"


@pytest.mark.parametrize("host, give_user", [("0.0.0.0", True), ("127.0.0.1", False)])
def test_no_setup_without_a_local_user(user, scheduler, host, give_user):
    # The public demo (another address, no user) can only browse: Setup says it is not here.
    server, client = _server(user if give_user else None, host=host)
    assert server.setup_job is None
    assert "Setup is not available on this page." in _page(server, client)
    for action in ("scan", "save", "schedule"):
        assert _post(server, client, action, {"every": "daily"}).status_code == 404
    for read in ("status", "total"):
        assert client.get(f"/{server.secret}/setup/{read}").status_code == 404
    assert scheduler == []


def test_a_setup_action_answers_only_post(user):
    server, client = _server(user)
    for action in ("scan", "save", "schedule"):
        assert client.get(f"/{server.secret}/setup/{action}").status_code == 405


def test_no_setup_response_contains_the_token(user, scheduler):
    with FakeCanvas() as fc:
        server, client = _scanned(fc, user)
        _post(server, client, "save", {"scope": "all", "part": ["pages"]})
        _post(server, client, "schedule", {"every": "daily"})
    for path in ("setup", "setup?done=saved", "setup?done=schedule", "setup/status",
                 "setup/total?scope=all"):
        assert TOKEN not in client.get(f"/{server.secret}/{path}").data.decode(), path


def test_a_course_name_with_markup_is_shown_as_text(user):
    def scan(conn, listed, progress):
        course = Course(course_id=7, course_name="<b>Bold</b> & co", code="<i>X</i>", term="<T>")
        progress(CourseEstimate(course=course, file_count=1, total_bytes=1), 1, 1)
        return [], {}

    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = SetupJob(user, scan=scan)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    page = _page(server, client)
    assert "&lt;b&gt;Bold&lt;/b&gt; &amp; co" in page and "&lt;i&gt;X&lt;/i&gt;" in page
    assert "> &lt;T&gt;</label>" in page
    assert "<b>Bold" not in page and "<i>X" not in page


def test_the_setup_script_writes_text_never_html(user):
    server, client = _server(user)
    resp = client.get(f"/{server.secret}/static/js/setup.js")
    assert resp.status_code == 200
    js = resp.get_data(as_text=True)
    assert "textContent" in js
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in js, unsafe


def test_the_header_and_the_sync_page_link_to_setup(user):
    server, client = _server(user)
    courses = client.get(f"/{server.secret}/due").data.decode()  # "/" opens the wizard (#132)
    assert f'<a href="/{server.secret}/setup"' in courses
    sync = client.get(f"/{server.secret}/sync").data.decode()
    assert f'you chose in <a href="/{server.secret}/setup">Setup</a>.' in sync
    assert 'aria-current="page"' in _page(server, client).split('/setup"', 1)[1][:40]


def test_the_scan_never_downloads_a_file(user, monkeypatch):
    # Setup only counts. The one-file speed probe (S3-14) is not offered on the page.
    fetched: list[int] = []
    from canvas_getter.canvas_connection import CanvasConnection
    real_fetch = CanvasConnection.fetch_file

    def recording_fetch(self, file_id):
        fetched.append(file_id)
        return real_fetch(self, file_id)

    monkeypatch.setattr(CanvasConnection, "fetch_file", recording_fetch)
    with FakeCanvas() as fc:
        _scanned(fc, user)
    assert fetched == []
    assert setup_job.SetupJob is SetupJob  # the page's job is the module's
