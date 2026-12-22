"""#132: first-time setup as a step-by-step wizard on the web page (NFR-05, FR-01, FR-02, FR-04).
Spec: specs/features/S3-10-move-off-cli/ (R5).

Welcome -> Folder -> Connect -> Terms -> Settings -> First sync, each step re-runnable from the Setup tab.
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

from canvas_getter import schedule
from canvas_getter.user import User
from canvas_getter.web import extras
from canvas_getter.web.server import WebServer
from canvas_getter.web.setup_job import SCAN_FILE, term_order
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30
STEPS = ("welcome", "folder", "connect", "terms", "settings", "first-sync")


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
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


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
        assert "python -m canvas_getter" not in page and "canvas-getter connect" not in page


def test_the_welcome_step_says_what_canvas_getter_saves_and_that_it_stays_here(user):
    server, client = _server(user)
    page = _get(server, client, "setup/welcome")
    for label in ("Assignments", "Pages", "Files", "Announcements",
                  "Discussions (with classmates&#39; names and replies)", "Your submissions"):
        assert f"<li>{label}</li>" in page
    assert "Saved on your computer" in page
    assert str(user.storage_path) in page
    assert f'href="/{server.secret}/setup/folder">Next: choose a folder' in page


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


def test_connecting_starts_the_course_scan_and_stays_on_connect_until_next(user):
    # #132: no jumping ahead. Connect stays on Connect, says who is connected, and only its
    # Next button goes to Terms; the scan for Terms runs meanwhile.
    with FakeCanvas() as fc:
        _canvas(fc)
        server, client = _server(user)
        resp = _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert resp.headers["Location"].endswith("/setup/connect?done=connected")
        assert server.setup_job.wait(WAIT)
    page = _get(server, client, "setup/connect?done=connected")
    assert "as <strong>Pat Student</strong>" in page
    assert "Canvas Getter has started counting the files in your courses" in page
    assert f'href="/{server.secret}/setup/terms">Next: choose terms' in page
    assert server.setup_job.state == "done"


def test_the_scan_is_saved_and_a_restarted_page_shows_it_without_scanning_again(user):
    with FakeCanvas() as fc:
        first, _ = _connected_and_scanned(fc, user)
        seen = len(fc.requests)
        again, client = _server(user)  # the page started again (a new canvas-getter-web)
        page = _get(again, client, "setup/terms")
        assert len(fc.requests) == seen  # nothing asked of Canvas
    assert again.setup_job.state == "done"
    assert "Rescan my courses" in page and "Scan my courses" not in page
    assert "Courses as of" in page and "Canvas Getter keeps this list" in page
    assert "> 2026 Winter</label>" in page
    # and courses can be chosen one by one without a new scan
    resp = _post(again, client, "setup/save", {"scope": "chosen", "course": ["1002"]})
    assert resp.headers["Location"].endswith("/setup/settings?done=saved")
    assert user.load_choices().courses == [1002]
    # the running total works on the saved scan too
    total = client.get(f"/{again.secret}/setup/total?scope=chosen&course=1002").get_json()["total"]
    assert total.startswith("1 course: about 2 files,")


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
    assert "Canvas Getter has not looked at your courses yet." in _get(server, client, "setup/terms")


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
    # #132: saving stays on Settings (it used to jump to First sync)
    assert resp.headers["Location"].endswith("/setup/settings?done=settings-saved")
    choices = user.load_choices()
    assert (choices.courses, choices.parts, choices.schedule) == ([1002], {"files"}, "weekly")
    page = _get(server, client, "setup/settings?done=settings-saved")
    assert 'value="files" checked' in page and 'value="pages">' in page
    assert "Saved." in page
    # the only way on is the button that saves first
    assert 'form="settings-form" name="then" value="next"' in page
    assert f'href="/{server.secret}/setup/first-sync">Next: first sync' not in page


def test_first_sync_shows_a_summary_then_syncs_and_stays_with_setup_complete(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        _post(server, client, "setup/save", {"scope": "chosen", "course": ["1002"]})
        page = _get(server, client, "setup/first-sync")
        # #132: the count is said once, not "1 chosen course: 1 course: 2 files"
        assert "1 chosen course " in page and "About 2 files," in page and "1 course:" not in page
        assert "Pat Student" in page and 'name="then" value="first-sync"' in page
        assert str(user.storage_path) in page  # where the files go
        assert "Setup complete" not in page
        # it reloads itself, never opens another page
        assert f'data-reload-when-done="/{server.secret}/setup/first-sync?finished=1#setup-complete"' in page
        assert "data-done-url" not in page
        resp = _post(server, client, "sync", {"then": "first-sync"})
        assert resp.headers["Location"].endswith("/setup/first-sync?started=started")
        assert server.sync_job.wait(WAIT)
    assert (user.storage_path / "FAKE-202").is_dir() and not (user.storage_path / "FAKE-101").exists()
    page = _get(server, client, "setup/first-sync?finished=1")
    complete = page.split('id="setup-complete"', 1)[1].split("</section>", 1)[0]
    assert "Setup complete" in complete and str(user.storage_path) in complete
    assert "FAKE-202" in complete and "Open folder" in complete
    assert f'href="/{server.secret}/">See my courses' in complete
    assert "Done: your courses are on this computer." in _get(server, client, "setup")


def test_a_sync_from_the_sync_tab_still_goes_to_the_sync_tab(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
        resp = _post(server, client, "sync")
        assert resp.headers["Location"].endswith("/sync?started=started")
        assert server.sync_job.wait(WAIT)


def test_the_sync_script_never_opens_another_page_by_itself():
    # #132: the finished first sync stays on its step: the script only reloads that step (the
    # address the page gives it), never the course list, and only where asked.
    js = (Path(__file__).resolve().parents[2] / "backend" / "src" / "canvas_getter" / "web" / "static" / "js"
          / "sync.js").read_text(encoding="utf-8")
    assert "data-reload-when-done" in js and "snapshot.state === 'done'" in js
    assert "data-done-url" not in js and "setTimeout(function () { window.location" not in js


def test_no_wizard_page_contains_the_token(user):
    with FakeCanvas() as fc:
        server, client = _connected_and_scanned(fc, user)
    for path in ("setup",) + tuple(f"setup/{s}" for s in STEPS):
        assert TOKEN not in _get(server, client, path), path


# ------------------------------------------------------------------ past terms, once (#115, #114)


def _past_term_canvas(fc: FakeCanvas, user: User):
    """A current "2026 Fall" course and a finished "2026 Winter" one, connected and scanned."""
    fc.course(1, term="2026 Fall").file("now.pdf", text_pdf("Fall week one"))
    winter = fc.course(2, term="2026 Winter", active=False)
    winter.file("winter.pdf", text_pdf("Winter notes"))
    server, client = _server(user)
    assert _post(server, client, "connect", {"url": URL, "token": TOKEN}).status_code == 303
    assert server.setup_job.wait(WAIT)
    return server, client


def _course_requests(fc: FakeCanvas, course_id: int) -> list[str]:
    return [path for _, path in fc.requests if f"/courses/{course_id}/" in path]


def test_the_terms_step_asks_once_about_past_terms_and_saves_the_answer(user, monkeypatch):
    monkeypatch.setattr(extras, "ocr_status", lambda: extras.NO_MODEL)  # OCR can run here
    with FakeCanvas() as fc:
        server, client = _past_term_canvas(fc, user)
        page = _get(server, client, "setup/terms")
        assert "Download every past term too (one time)" in page
        assert 'name="past_terms" value="on">' in page  # not ticked until the user says so
        resp = _post(server, client, "setup/save", {"scope": "all", "past_terms": "on"})
        assert resp.headers["Location"].endswith("/setup/settings?done=saved")
        assert user.load_choices().past_terms is True and user.load_choices().courses is None
        assert 'name="past_terms" value="on" checked>' in _get(server, client, "setup/terms")
        # the Settings step (parts, automatic sync and OCR) keeps the answer
        _post(server, client, "setup/parts", {"part": ["files"]})
        assert user.load_choices().past_terms is True
        _post(server, client, "setup/schedule", {"every": "weekly"})
        assert user.load_choices().past_terms is True
        _post(server, client, "setup/feature", {"kind": "ocr", "on": "1"})
        assert user.load_choices().ocr is True and user.load_choices().past_terms is True
        assert "plus all your past terms (downloaded once)" in _get(server, client, "setup/first-sync")
        # saving the Terms step without the box turns it off again
        _post(server, client, "setup/save", {"scope": "all"})
        assert user.load_choices().past_terms is False


def test_the_running_total_counts_past_terms_only_when_asked(user):
    with FakeCanvas() as fc:
        server, client = _past_term_canvas(fc, user)
    without = client.get(f"/{server.secret}/setup/total?scope=all").get_json()["total"]
    with_past = client.get(f"/{server.secret}/setup/total?scope=all&past_terms=on").get_json()["total"]
    assert without.startswith("1 course:") and with_past.startswith("2 courses:")
    js = (Path(__file__).resolve().parents[2] / "backend" / "src" / "canvas_getter" / "web" / "static" / "js"
          / "setup.js").read_text(encoding="utf-8")
    assert "past_terms=on" in js


def test_past_terms_download_once_and_a_rescan_serves_them_from_the_archive(user):
    # #115 end to end: the wizard's yes downloads the "2026 Winter" course on the first sync,
    # the next sync does not touch it, and (#114) a rescan shows it from the archive.
    with FakeCanvas() as fc:
        server, client = _past_term_canvas(fc, user)
        _post(server, client, "setup/save", {"scope": "all", "past_terms": "on"})
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
        assert (user.storage_path / "FAKE-202" / "files").is_dir()
        fc.requests.clear()
        _post(server, client, "sync")
        assert server.sync_job.wait(WAIT)
        assert _course_requests(fc, 1002) == [] and _course_requests(fc, 1001) != []
        fc.requests.clear()
        _post(server, client, "setup/scan")
        assert server.setup_job.wait(WAIT)
        assert _course_requests(fc, 1002) == [] and _course_requests(fc, 1001) != []
    page = _get(server, client, "setup/terms")
    winter = page.split("> 2026 Winter</label>", 1)[1]
    assert "Already saved" in winter.split("</table>", 1)[0]
    saved = json.loads((user.storage_path / SCAN_FILE).read_text(encoding="utf-8"))
    assert {row["course_id"]: row["stored"] for row in saved["rows"]} == {1001: False, 1002: True}


def test_without_past_terms_the_wizard_never_downloads_a_past_course(user):
    with FakeCanvas() as fc:
        server, client = _past_term_canvas(fc, user)
        _post(server, client, "setup/save", {"scope": "all"})
        _post(server, client, "sync", {"then": "first-sync"})
        assert server.sync_job.wait(WAIT)
    assert (user.storage_path / "FAKE-101").is_dir() and not (user.storage_path / "FAKE-202").exists()
