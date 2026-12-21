"""#132: first-time setup as a step-by-step wizard on the web page (NFR-05, FR-01, FR-02, FR-04).
Spec: specs/features/S3-10-move-off-cli/ (R5).

Welcome -> Connect -> Terms -> Settings -> First sync, each step re-runnable from the Setup tab.
The course scan is saved, so the user scans once and later visits (even after the page
restarts) show the same terms and courses. Canvas is the hand-written FakeCanvas; the scheduler
is replaced by recorders.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from bard_web.server import WebServer
from bard_web.setup_job import SCAN_FILE, term_order

from bard import schedule
from bard.user import User
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30
STEPS = ("welcome", "connect", "terms", "settings", "first-sync")


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    calls: list[str] = []
    monkeypatch.setattr(schedule, "enable", calls.append)
    monkeypatch.setattr(schedule, "disable", lambda: calls.append("off"))
    monkeypatch.setattr(schedule, "status", lambda: calls[-1] if calls else "off")
    return home


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "BARD", tmp_path / "cfg" / "config.json")


def _server(user: User | None, host: str = "127.0.0.1"):
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _post(server, client, action: str, data: dict | None = None):
    form = {"csrf_token": server.csrf_token}
    form.update(data or {})
    return client.post(f"/{server.secret}/{action}", data=form)


def _get(server, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return resp.data.decode()


def _canvas(fc: FakeCanvas) -> None:
    """Four terms named the way schools name them, including a Winter term, in scan order that
    is not newest first."""
    old = fc.course(1, term="2025 Fall", active=False)
    old.file("old.pdf", text_pdf("Old notes"))
    now = fc.course(2, term="2026 Winter")
    now.file("w1.pdf", text_pdf("Winter week one"))
    now.file("w2.pdf", text_pdf("Winter week two"))
    fc.course(3, term="2026 Winter").page("Welcome", "<p>Hi.</p>")
    fc.course(4, term="Spring 2026", active=False).page("Syllabus")
    fc.course(5, term="Orientation", active=False).page("Intro")


def _connected_and_scanned(fc: FakeCanvas, user: User):
    _canvas(fc)
    server, client = _server(user)
    resp = _post(server, client, "connect", {"url": URL, "token": TOKEN})
    assert resp.status_code == 303
    assert server.setup_job.wait(WAIT)
    return server, client


# ------------------------------------------------------------------ first visit


def test_the_first_visit_opens_the_wizard(user):
    server, client = _server(user)
    resp = client.get(f"/{server.secret}/")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/setup/welcome")


def test_a_connected_user_gets_the_course_list(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    server, client = _server(user)
    assert client.get(f"/{server.secret}/").status_code == 200


def test_someone_who_disconnected_keeps_their_course_list(user):
    (user.storage_path / "FAKE-101").mkdir(parents=True)
    server, client = _server(user)
    assert client.get(f"/{server.secret}/").status_code == 200


def test_the_public_demo_never_opens_the_wizard(tmp_path):
    server, client = _server(None, host="0.0.0.0")
    assert client.get(f"/{server.secret}/").status_code == 200
    for step in STEPS:
        page = client.get(f"/{server.secret}/setup/{step}")
        assert page.status_code in (200, 404)
        if page.status_code == 200:
            assert "Setup is not available on this page." in page.data.decode()


# ------------------------------------------------------------------ the steps


def test_every_step_lists_all_steps_and_marks_where_you_are(user):
    server, client = _server(user)
    for step in STEPS:
        page = _get(server, client, f"setup/{step}")
        for other in STEPS:
            assert f'href="/{server.secret}/setup/{other}"' in page, (step, other)
        assert f'href="/{server.secret}/setup/{step}" aria-current="step"' in page
        assert page.count('aria-current="step"') == 1
        assert "python -m bard" not in page and "bard connect" not in page


def test_the_welcome_step_says_what_bard_saves_and_that_it_stays_here(user):
    server, client = _server(user)
    page = _get(server, client, "setup/welcome")
    for label in ("Assignments", "Pages", "Files", "Announcements", "Discussions", "Your submissions"):
        assert f"<li>{label}</li>" in page
    assert "Everything stays on your computer" in page
    assert str(user.storage_path) in page
    assert f'href="/{server.secret}/setup/connect">Next: connect to Canvas' in page


def test_the_setup_tab_shows_each_step_and_what_is_set_now(user):
    server, client = _server(user)
    page = _get(server, client, "setup")
    assert "Start setup" in page and "Not connected to Canvas yet." in page
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    page = _get(server, client, "setup")
    assert "Start setup" not in page
    assert "Connected to <strong>https://canvas.example.edu</strong> as <strong>Pat Student</strong>" in page
    assert "All your current courses" in page and "Courses last looked at" in page
    assert "Automatic sync: <strong>off</strong>" in page


# ------------------------------------------------------------------ Terms: scan once, saved


def test_connecting_starts_the_course_scan_and_lands_on_terms(user):
    with FakeCanvas() as fc:
        _canvas(fc)
        server, client = _server(user)
        resp = _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert resp.headers["Location"].endswith("/setup/terms?done=connected")
        assert server.setup_job.wait(WAIT)
    page = _get(server, client, "setup/terms?done=connected")
    assert "Connected. BARD is looking at your courses now" in page
    assert server.setup_job.state == "done"


def test_the_scan_is_saved_and_a_restarted_page_shows_it_without_scanning_again(user):
    with FakeCanvas() as fc:
        first, _ = _connected_and_scanned(fc, user)
        seen = len(fc.requests)
        again, client = _server(user)  # the page started again (a new bard-web)
        page = _get(again, client, "setup/terms")
        assert len(fc.requests) == seen  # nothing asked of Canvas
    assert again.setup_job.state == "done"
    assert "Rescan my courses" in page and "Scan my courses" not in page
    assert "Courses as of" in page and "BARD keeps this list" in page
    assert "> 2026 Winter</label>" in page
    # and courses can be chosen one by one without a new scan
    resp = _post(again, client, "setup/save", {"scope": "chosen", "course": ["1002"]})
    assert resp.headers["Location"].endswith("/setup/settings?done=saved")
    assert user.load_choices().courses == [1002]
    # the running total works on the saved scan too
    total = client.get(f"/{again.secret}/setup/total?scope=chosen&course=1002").get_json()["total"]
    assert total.startswith("1 course: 2 files,")


def test_connecting_again_with_a_saved_scan_does_not_scan_again(user):
    with FakeCanvas() as fc:
        _connected_and_scanned(fc, user)
        server, client = _server(user)
        before = len(fc.requests)
        _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert server.setup_job.wait(WAIT)
        assert len(fc.requests) == before + 1  # only the token check
    assert server.setup_job.state == "done"


def test_rescan_replaces_the_saved_scan(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        fc.course(6, term="2026 Fall").page("New course")
        _post(server, client, "setup/scan")
        assert server.setup_job.wait(WAIT)
    saved = json.loads((user.storage_path / SCAN_FILE).read_text(encoding="utf-8"))
    assert 1006 in {row["course_id"] for row in saved["rows"]}
    again, client = _server(user)
    assert "> 2026 Fall</label>" in _get(again, client, "setup/terms")


def test_the_saved_scan_is_private_has_no_token_and_is_not_a_course(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    path = user.storage_path / SCAN_FILE
    text = path.read_text(encoding="utf-8")
    assert TOKEN not in text
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(user.storage_path.stat().st_mode) == 0o700
    assert client.get(f"/{server.secret}/").status_code == 200  # connected: course list
    assert SCAN_FILE not in _get(server, client, "")


def test_erase_removes_the_saved_scan(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    _post(server, client, "erase", {"confirm": "yes"})
    assert not (user.storage_path / SCAN_FILE).exists()
    again, client = _server(user)
    assert again.setup_job.state == "idle"


@pytest.mark.parametrize("content", ["{damaged", '{"version": 99}', '{"version": 1, "rows": "x"}'])
def test_a_damaged_saved_scan_is_as_if_there_was_none(user, content):
    user.storage_path.mkdir(parents=True)
    (user.storage_path / SCAN_FILE).write_text(content, encoding="utf-8")
    server, client = _server(user)
    assert server.setup_job.state == "idle"
    assert "BARD has not looked at your courses yet." in _get(server, client, "setup/terms")


def test_terms_are_listed_newest_first_with_their_course_count_and_size(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    page = _get(server, client, "setup/terms")
    order = [page.index(f"> {name}</label>") for name in
             ("Spring 2026", "2026 Winter", "2025 Fall", "Orientation")]
    assert order == sorted(order)
    winter = page.split("> 2026 Winter</label>", 1)[1]
    assert '<span class="tag">Current</span>' in winter.split("</h3>", 1)[0]  # the current term
    assert "2 courses, 2 files," in winter.split("</p>", 1)[0]
    # the current term's courses are ticked (all current courses is the default)
    assert 'value="1002" data-term="2" checked' in page and 'value="1003" data-term="2" checked' in page
    assert 'value="1001" data-term="3">' in page  # last year's course is not
    assert "<details" in page and "Show the courses" in page  # expand to untick courses


def test_term_order_reads_year_and_season():
    names = ["2025 Fall", "Orientation", "2026 Winter", "No term", "Spring 2026", "2026 Summer",
             "Fall 2026", "2026 Autumn Quarter"]
    assert sorted(names, key=term_order) == [
        "Fall 2026", "2026 Autumn Quarter", "2026 Summer", "Spring 2026", "2026 Winter",
        "2025 Fall", "Orientation", "No term"]


def test_the_terms_script_ticks_a_whole_term_and_writes_no_html(user):
    server, client = _server(user)
    js = client.get(f"/{server.secret}/static/js/setup.js").get_data(as_text=True)
    assert "term-box" in js and "indeterminate" in js
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in js


# ------------------------------------------------------------------ Settings and First sync


def test_settings_saves_the_parts_and_keeps_the_courses_and_schedule(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        _post(server, client, "setup/save", {"scope": "chosen", "course": ["1002"]})
        _post(server, client, "setup/schedule", {"every": "weekly"})
    resp = _post(server, client, "setup/parts", {"part": ["files"]})
    assert resp.headers["Location"].endswith("/setup/first-sync?done=saved")
    choices = user.load_choices()
    assert (choices.courses, choices.parts, choices.schedule) == ([1002], {"files"}, "weekly")
    page = _get(server, client, "setup/settings")
    assert 'value="files" checked' in page and 'value="pages">' in page
    assert f'href="/{server.secret}/setup/first-sync">Next: first sync' in page


def test_first_sync_shows_a_summary_then_syncs_and_leads_to_the_course_list(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        _post(server, client, "setup/save", {"scope": "chosen", "course": ["1002"]})
        page = _get(server, client, "setup/first-sync")
        assert "1 chosen course: 1 course: 2 files," in page
        assert "Pat Student" in page and 'name="then" value="first-sync"' in page
        assert f'data-done-url="/{server.secret}/"' in page
        resp = _post(server, client, "sync", {"then": "first-sync"})
        assert resp.headers["Location"].endswith("/setup/first-sync?started=started")
        assert server.sync_job.wait(WAIT)
    assert (user.storage_path / "FAKE-202").is_dir() and not (user.storage_path / "FAKE-101").exists()
    page = _get(server, client, "setup/first-sync")
    assert f'Finished. <a href="/{server.secret}/">See your courses</a>' in page
    assert "Coverage" in page
    assert "Done: your courses are on this computer." in _get(server, client, "setup")


def test_a_sync_from_the_sync_tab_still_goes_to_the_sync_tab(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        resp = _post(server, client, "sync")
        assert resp.headers["Location"].endswith("/sync?started=started")
        assert server.sync_job.wait(WAIT)


def test_the_sync_script_opens_the_courses_only_where_asked():
    js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "bard_web" / "static" / "js"
          / "sync.js").read_text(encoding="utf-8")
    assert "data-done-url" in js and "snapshot.state === 'done'" in js


def test_no_wizard_page_contains_the_token(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    for path in ("setup",) + tuple(f"setup/{s}" for s in STEPS):
        assert TOKEN not in _get(server, client, path), path
