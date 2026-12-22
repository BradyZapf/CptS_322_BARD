"""#132: fixes from Ryan's try of the fake-data setup and the first-time student walkthrough.
Spec: specs/features/S3-10-move-off-cli/ (R9).

The rule: everything is expected. No step moves on by itself (Connect stays and says who is
connected; Terms' one way forward saves; Settings has one Save that stays; the finished first
sync stays with a "Setup complete" summary), nothing happens out of nowhere (a progress bar, the
search helper says what it is, the demo's sync takes visible time), OCR offers nothing it cannot
do, the Connect page is written for someone who never heard of a token, and the address and the
"Canvas Getter has closed" message survive between launches. Canvas is the hand-written FakeCanvas; the
scheduler and the file manager are recorders.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from canvas_getter import cli, ocr, schedule
from canvas_getter.cli import SyncOutcome
from canvas_getter.setup import SyncChoices
from canvas_getter.user import User
from canvas_getter.web import extras, launcher
from canvas_getter.web.server import WebServer
from canvas_getter.web.sync_job import SyncJob
from fakes import TOKEN, URL, FakeCanvas, text_pdf

WAIT = 30
ROOT = Path(__file__).resolve().parents[3]
STATIC = ROOT / "code" / "backend" / "src" / "canvas_getter" / "web" / "static"


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    calls: list[str] = []
    monkeypatch.setattr(schedule, "enable", calls.append)
    monkeypatch.setattr(schedule, "disable", lambda: calls.append("off"))
    monkeypatch.setattr(schedule, "status", lambda: calls[-1] if calls else "off")
    return calls


@pytest.fixture(autouse=True)
def no_real_models(monkeypatch):
    monkeypatch.setattr(extras, "ocr_status", lambda saved="": extras.NO_MODEL)
    monkeypatch.setattr(extras, "engine_offers", lambda: ["accurate"])  # as a Python install
    monkeypatch.setattr(extras, "engine_state", lambda engine: "needed")
    monkeypatch.setattr(extras, "meaning_status", lambda: extras.READY)


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


def _server(user: User | None, host: str = "127.0.0.1"):
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user)
    opened: list[Path] = []
    server.open_folder = lambda folder: opened.append(folder) or True
    server.opened = opened  # type: ignore[attr-defined]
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
    bio = fc.course(1, term="2026 Spring")
    bio.code, bio.name = "BIO-106", "Introductory Biology"
    for n in range(1, 4):
        bio.file(f"lecture-{n}.pdf", text_pdf(f"Lecture {n}"))
    bio.page("Syllabus", "<p>Labs on Thursday.</p>")
    only_files = fc.course(2, term="2026 Spring")
    only_files.code, only_files.name = "MATH-171", "Calculus I"
    only_files.file("worksheet.pdf", text_pdf("Worksheet"))


def _connected(fc: FakeCanvas, user: User):
    _canvas(fc)
    server, client = _server(user)
    assert _post(server, client, "connect", {"url": URL, "token": TOKEN}).status_code == 303
    assert server.setup_job.wait(WAIT)
    return server, client


def _synced(fc: FakeCanvas, user: User):
    server, client = _connected(fc, user)
    _post(server, client, "sync", {"then": "first-sync"})
    assert server.sync_job.wait(WAIT)
    return server, client


# ------------------------------------------------------------------ Connect


def test_connect_is_written_for_someone_who_never_heard_of_a_token(user):
    server, client = _server(user)
    page = " ".join(_get(server, client, "setup/connect").split())
    assert "access key" in page and "Canvas access key" in page
    assert page.count("&ldquo;token&rdquo;") == 1  # Canvas's word, said once
    # what it can see, and that Canvas Getter only reads
    assert "anyone who has it can use Canvas as you" in " ".join(page.split())
    assert "Canvas Getter only <strong>reads</strong>" in page
    # an end date, and that Canvas Getter says when it stops working
    assert "For the expiry date, pick one" in page and "Canvas Getter tells you" in page
    assert "leave the date empty" not in page
    # any Canvas link works
    assert "copy the address from the bar at the top" in page and "Any Canvas page works" in page
    # the school turned keys off
    assert "I don't see &ldquo;+ New Access Token&rdquo;" in page
    assert "Your school has probably turned access keys off" in page
    # the empty-address case has words, not a silent link
    assert 'id="token-link-hint"' in page and "Paste your Canvas address above first." in page
    assert "rejected" not in page  # nothing about rejection before anything was tried


def test_the_connect_script_explains_an_empty_address_and_shows_the_address_it_will_use():
    js = (STATIC / "js" / "connect.js").read_text()
    assert "event.preventDefault()" in js and "hint.hidden = false" in js and "input.focus()" in js
    assert "Canvas Getter will use: " in js
    assert "token.type = show.checked ? 'text' : 'password'" in js
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in js


def test_a_rejected_key_says_the_likely_reasons(user):
    with FakeCanvas():
        server, client = _server(user)
        resp = _post(server, client, "connect", {"url": URL, "token": "half-a-tok"})
    page = resp.data.decode()
    assert resp.status_code == 400
    assert "Canvas did not accept that access key." in page
    assert "Usually it was only partly copied" in page and "copy the whole thing" in page
    assert "expired or been deleted" in page and "turned access tokens off" in page


def test_connect_stays_on_connect_says_who_and_says_what_the_helper_download_is(user, monkeypatch):
    monkeypatch.setattr(extras, "meaning_status", lambda: extras.NO_MODEL)
    gate = threading.Event()

    def slow(say, progress):
        gate.wait(WAIT)
        return True
    with FakeCanvas() as fc:
        _canvas(fc)
        server, client = _server(user)
        server.download_job = extras.DownloadJob({"ocr": slow, "meaning": slow})
        try:
            resp = _post(server, client, "connect", {"url": URL, "token": TOKEN})
            assert resp.headers["Location"].endswith("/setup/connect?done=connected")
            page = " ".join(_get(server, client, "setup/connect?done=connected").split())
            assert "Connected to <strong>https://canvas.example.edu</strong> as <strong>Pat Student</strong>" in page
            assert "Next: choose terms" in page
            # the background download is on the page the moment it starts, saying what it is
            assert "Search by meaning: Canvas Getter is downloading a small helper" in page
            assert "js/settings.js" in page
        finally:
            gate.set()
            assert server.setup_job.wait(WAIT)


# ------------------------------------------------------------------ Terms


def test_terms_has_one_way_forward_and_it_saves(user):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    page = _get(server, client, "setup/terms")
    assert 'form="setup-choices" class="primary">Save and continue: settings' in page
    assert f'href="/{server.secret}/setup/settings">Next: settings' not in page  # no leaving unsaved
    resp = _post(server, client, "setup/save", {"scope": "chosen", "course": ["1001"]})
    assert resp.headers["Location"].endswith("/setup/settings?done=saved")
    assert user.load_choices().courses == [1001]


def test_terms_is_one_choice_and_the_boxes_show_only_for_picking(user):
    js = (STATIC / "js" / "setup.js").read_text(encoding="utf-8")
    assert "getElementById('pick-courses').hidden = scope !== 'chosen'" in js
    assert ".disabled = " not in js and ".checked = true" not in js  # a tick never changes the choice
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    page = _get(server, client, "setup/terms")
    assert page.count('type="radio" name="scope"') == 3 and 'name="past_terms"' not in page
    radios, boxes = page.split('id="pick-courses"')
    assert 'type="checkbox"' not in radios and 'name="course"' in boxes
    # boxes left ticked and then hidden do not count
    _post(server, client, "setup/save", {"scope": "everything", "course": ["1001"]})
    choices = user.load_choices()
    assert (choices.courses, choices.past_terms) == (None, True)


def test_an_older_choice_of_courses_plus_past_terms_shows_as_picked(user):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    user.save_choices(SyncChoices(courses=[1001], past_terms=True))
    page = _get(server, client, "setup/terms")
    assert 'value="chosen" checked>' in page
    past = [row["course_id"] for row in server.setup_job.snapshot()["courses"] if not row["current"]]
    ticked = {int(i) for i in re.findall(r'name="course" value="(\d+)"[^>]*? checked>', page)}
    assert ticked == {1001, *past}


# ------------------------------------------------------------------ Settings: one Save


def test_one_save_writes_the_whole_settings_page_and_stays(user, lock_home):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    page = _get(server, client, "setup/settings")
    assert page.count('action="/' + server.secret + '/setup/settings"') == 1
    assert 'form="settings-form"' in page and ">Save</button>" in page
    for gone in ("Save what to download", "Save schedule", "/setup/parts", "/setup/schedule",
                 "/setup/feature"):
        assert gone not in page, gone
    resp = _post(server, client, "setup/settings", {"part": ["files", "pages"], "every": "daily"})
    assert resp.headers["Location"].endswith("/setup/settings?done=settings-saved")
    choices = user.load_choices()
    assert choices.parts == {"files", "pages"} and choices.ocr is False
    assert lock_home == ["daily"]
    assert "Saved." in _get(server, client, "setup/settings?done=settings-saved")
    # saving again without changing the schedule leaves the computer's scheduler alone
    _post(server, client, "setup/settings", {"part": ["files"], "every": "daily"})
    assert lock_home == ["daily"]


def test_save_and_continue_saves_then_moves_on(user):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    resp = _post(server, client, "setup/settings",
                 {"part": ["files"], "every": "off", "ocr": "on", "then": "next"})
    assert resp.headers["Location"].endswith("/setup/first-sync")
    assert user.load_choices().ocr is True and user.load_choices().parts == {"files"}


@pytest.mark.parametrize("form, problem", [({"every": "off"}, "no-parts"),
                                           ({"part": ["grades"], "every": "off"}, "no-parts")])
def test_a_settings_save_with_nothing_to_download_saves_nothing(user, form, problem):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    before = user.load_choices().parts
    resp = _post(server, client, "setup/settings", form)
    assert resp.headers["Location"].endswith(f"problem={problem}")
    assert user.load_choices().parts == before


def test_a_bad_schedule_is_refused(user):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    assert _post(server, client, "setup/settings", {"part": ["files"], "every": "hourly"}).status_code == 400


def test_the_settings_save_needs_the_csrf_token(user):
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
    resp = client.post(f"/{server.secret}/setup/settings", data={"part": ["files"], "every": "off"})
    assert resp.status_code == 403


# ------------------------------------------------------------------ OCR download progress


def test_progress_text_gives_mb_and_the_time_left():
    assert extras.progress_text(0, 1700, started=0.0, start_mb=0, now=1.0) == "0 of about 1700 MB"
    # 100 MB in 10 s: 1600 MB more is about 160 s, so about 3 min
    assert extras.progress_text(100, 1700, 0.0, 0, now=10.0) == "100 of about 1700 MB, about 3 min left"
    assert extras.progress_text(1690, 1700, 0.0, 0, now=10.0).endswith("less than a minute left")
    assert extras.progress_text(1800, 1700, 0.0, 0, now=10.0) == "1700 of about 1700 MB"


def test_the_ocr_download_reports_mb_and_a_web_retry(monkeypatch):
    sizes = iter([0, 300, 600, 900, 900, 900, 900, 900])
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "model_downloaded", lambda: True)
    monkeypatch.setattr(extras, "ocr_downloaded_mb", lambda: next(sizes, 900))
    told: dict[str, str] = {}

    def download(say, again):
        told["again"] = again
        time.sleep(0.3)
        say(f"The download failed (OSError: x). {again}")
        return 1
    monkeypatch.setattr(ocr, "download_and_check", download)
    progress: list[str] = []
    lines: list[str] = []
    assert extras._download_ocr(lines.append, progress.append, every=0.05) is False
    assert told["again"] == extras.RETRY_BUTTON and "canvas-getter ocr download" not in lines[-1]
    assert any(p.startswith("300 of about 1700 MB") for p in progress)
    assert progress[-1] == ""  # cleared when it ends


def test_the_ocr_box_shows_the_progress_line(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    gate, reported = threading.Event(), threading.Event()

    def slow(say, progress):
        progress("640 of about 1700 MB, about 12 min left")
        reported.set()
        gate.wait(WAIT)
        return True
    server, client = _server(user)
    server.download_job = extras.DownloadJob({"ocr": slow, "meaning": slow})
    try:
        server.download_job.start("ocr")
        assert reported.wait(WAIT)
        page = _get(server, client, "setup/settings")
        part = page.split('id="ocr"', 1)[1].split("</section>", 1)[0]
        assert 'class="download-line"' in part and "640 of about 1700 MB, about 12 min left" in part
    finally:
        gate.set()
    js = (STATIC / "js" / "settings.js").read_text()
    assert "data-prefix" in js and "snapshot.progress" in js


def test_the_cli_still_says_its_own_command_when_the_download_fails(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)

    def broken():
        raise OSError("no internet")
    monkeypatch.setattr(ocr, "download_model", broken)
    lines: list[str] = []
    assert ocr.download_and_check(lines.append) == 1
    assert lines[-1].endswith(ocr.RETRY_COMMAND)


# ------------------------------------------------------------------ First sync: bar, then stay


def test_the_progress_bar_follows_a_real_sync(user):
    # Read from the real sync's own lines: a changed SyncProgress format fails here.
    with FakeCanvas() as fc:
        server, client = _connected(fc, user)
        seen: list[dict] = []
        job = server.sync_job
        real = job._progress

        def record(line: str) -> None:
            real(line)
            with job._guard:
                seen.append(dict(job._progress_view()))
        job._progress = record  # type: ignore[method-assign]
        _post(server, client, "sync", {"then": "first-sync"})
        assert job.wait(WAIT)
    percents = [s["percent"] for s in seen]
    assert percents == sorted(percents), percents  # it only moves forward
    texts = [s["text"] for s in seen]
    assert any(t.startswith("Course 1 of 2: BIO-106") for t in texts)
    assert any("of 3 files" in t for t in texts)  # BIO-106's three files
    assert any(t.startswith("Course 2 of 2: MATH-171") for t in texts)
    snap = job.snapshot()
    assert snap["progress"] == {"percent": 100, "text": "Finished."}
    page = _get(server, client, "setup/first-sync")
    assert '<progress id="sync-bar" max="100" value="100"' in page
    assert "<details><summary>Details</summary>" in page  # the raw log is folded away


def test_the_bar_counts_making_things_searchable_after_the_courses(user):
    job = SyncJob(user, run=lambda u, say: SyncOutcome())
    job.state = "running"
    job._progress("Course 1 of 1: X")
    assert job.snapshot()["progress"]["percent"] == 0
    for part in ("assignments", "pages", "files"):
        job._progress(f"  reading {part}...")
    # while Canvas lists the course, the bar already moves (half of the listing share)
    assert job.snapshot()["progress"] == {"percent": 13, "text": "Course 1 of 1: X"}
    for line in ("  found 1 page, 2 files", "  saved a.pdf   [1 saved, 0 unchanged, 0 skipped, 0 failed]"):
        job._progress(line)
    assert job.snapshot()["progress"] == {"percent": 58, "text": "Course 1 of 1: X, 1 of 2 files"}
    for line in ("  done: 2 saved, 0 unchanged, 0 skipped, 0 failed",
                 "Search by meaning: embedding 4 new or changed items...", "  embedded 2 of 4"):
        job._progress(line)
    assert job.snapshot()["progress"] == {"percent": 95, "text": "Making your files searchable: 2 of 4"}


def test_the_finished_first_sync_stays_with_setup_complete(user, monkeypatch):
    with FakeCanvas() as fc:
        fc.course(3, term="2026 Spring").block("files").page("Hidden", "<p>x</p>")
        server, client = _synced(fc, user)
    page = " ".join(_get(server, client, "setup/first-sync?finished=1").split())
    complete = page.split('id="setup-complete"', 1)[1].split("</section>", 1)[0]
    assert "Setup complete" in complete
    assert f"to <code class=\"folder-path\">{user.storage_path}</code>" in complete
    # per course, with its name
    assert "BIO-106 <span class=\"muted\">Introductory Biology</span>" in complete
    assert "MATH-171" in complete
    # what it could not get
    assert "Could not get" in complete or "Nothing was blocked or skipped." in complete
    assert "Read scanned files (OCR): off" in complete
    assert "Open folder" in complete and f'href="/{server.secret}/">See my courses' in complete
    assert "Sync again" in page
    assert "Saving to" in page and "Read scanned files (OCR)</dt>" in page


def test_open_folder_opens_only_the_archive_folder(user):
    with FakeCanvas() as fc:
        server, client = _synced(fc, user)
    resp = _post(server, client, "open-folder", {"then": "first-sync", "path": "/etc"})
    assert resp.headers["Location"].endswith("/setup/first-sync?folder=opened#setup-complete")
    assert server.opened == [user.storage_path]  # type: ignore[attr-defined]
    assert "Your Canvas Getter folder is open in a new window." in _get(server, client, "setup/first-sync?folder=opened")
    resp = _post(server, client, "open-folder")
    assert resp.headers["Location"].endswith(f"/{server.secret}/?folder=opened")
    # it needs the CSRF token, and the public demo has none
    assert client.post(f"/{server.secret}/open-folder").status_code == 403
    demo, demo_client = _server(None, host="0.0.0.0")
    assert demo_client.post(f"/{demo.secret}/open-folder",
                            data={"csrf_token": demo.csrf_token}).status_code == 404


def test_a_failed_open_says_so(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    server, client = _server(user)
    server.open_folder = lambda folder: False
    resp = _post(server, client, "open-folder")
    assert resp.headers["Location"].endswith("?folder=not-opened")
    assert "could not open the folder" in _get(server, client, "?folder=not-opened")


@pytest.mark.parametrize("platform, expected", [("linux", ["xdg-open"]), ("darwin", ["open"])])
def test_the_file_manager_is_started_with_the_folder_as_one_argument(monkeypatch, tmp_path,
                                                                    platform, expected):
    from canvas_getter.web import server as server_module
    started: list[list[str]] = []
    monkeypatch.setattr(server_module.sys, "platform", platform)
    monkeypatch.setattr(server_module.subprocess, "Popen", lambda args: started.append(args))
    assert server_module.open_in_file_manager(tmp_path / "my Canvas Getter; rm -rf") is True
    assert started == [expected + [str(tmp_path / "my Canvas Getter; rm -rf")]]

    def missing(args):
        raise FileNotFoundError("xdg-open")
    monkeypatch.setattr(server_module.subprocess, "Popen", missing)
    assert server_module.open_in_file_manager(tmp_path) is False


# ------------------------------------------------------------------ the course list after it


def test_the_course_list_shows_names_where_files_are_and_when_each_was_synced(user):
    with FakeCanvas() as fc:
        server, client = _synced(fc, user)
    page = " ".join(_get(server, client, "").split())
    assert ">Introductory Biology</a></h2> <p class=\"muted\">BIO-106</p>" in page
    assert ">Calculus I</a>" in page
    assert str(user.storage_path) in page and "Open folder" in page
    # MATH-171 has only files, which rewrite nothing on disk, yet this page just synced it
    math = page.split(">Calculus I</a>", 1)[1].split("</li>", 1)[0]
    assert "Last synced: unknown" not in math


# ------------------------------------------------------------------ the access key stops working


def test_a_key_that_stops_working_shows_a_banner_until_reconnecting(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    server, client = _server(user)
    server.sync_job = SyncJob(user, run=lambda u, say: SyncOutcome(token_rejected=True, saved=3))
    assert "stopped working" not in _get(server, client, "")
    server.sync_job.start()
    assert server.sync_job.wait(WAIT)
    for path in ("", "setup", "setup/settings", "sync"):
        page = _get(server, client, path)
        assert "Your Canvas access key stopped working" in page, path
        assert f'href="/{server.secret}/setup/connect">make a new one' in page
    with FakeCanvas():
        _post(server, client, "connect", {"url": URL, "token": TOKEN})
    assert server.setup_job.wait(WAIT)
    assert "stopped working" not in _get(server, client, "setup")


# ------------------------------------------------------------------ Canvas Getter closed; same address


def test_a_tab_left_open_says_canvas_getter_closed_instead_of_a_browser_error():
    js = (STATIC / "js" / "heartbeat.js").read_text()
    assert "'Canvas Getter closed after ' + minutes" in js and "Open it again from the Canvas Getter shortcut" in js
    assert "failures >= 2" in js  # one lost answer is not enough
    assert "if (wasQuiet) { beat(); }" in js  # checks as soon as someone comes back
    assert "textContent" in js and "innerHTML" not in js and "style=" not in js
    css = (STATIC / "css" / "style.css").read_text()
    assert ".closed-cover" in css


def _launch_once(user: User) -> WebServer:
    servers: list[WebServer] = []
    opened: list[str] = []

    def run() -> None:
        launcher.launch(user, open_browser=opened.append, on_server=servers.append,
                        idle_timeout=30, heartbeat_every=0.1, idle_check_every=0.05, warm_up=False)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    end = time.monotonic() + WAIT
    while not opened and time.monotonic() < end:
        time.sleep(0.05)
    server = servers[0]
    server.stop()
    thread.join(WAIT)
    return server


@pytest.fixture
def launch_user(tmp_path) -> User:
    u = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    u.storage_path.mkdir(parents=True)
    return u


def test_the_launcher_reuses_the_same_address_so_bookmarks_keep_working(launch_user):
    first = _launch_once(launch_user)
    path = launcher.address_file(launch_user)
    assert json.loads(path.read_text()) == {"port": first.port, "secret": first.secret}
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    second = _launch_once(launch_user)
    assert (second.port, second.secret) == (first.port, first.secret)
    assert path.exists()  # kept when the page stops


def test_a_taken_port_gets_a_new_one_but_keeps_the_secret(launch_user):
    import socket
    first = _launch_once(launch_user)
    with socket.socket() as squatter:
        squatter.bind(("127.0.0.1", first.port))
        squatter.listen(1)
        second = _launch_once(launch_user)
    assert second.port != first.port and second.secret == first.secret


def test_a_port_taken_at_the_last_moment_still_starts_the_page(launch_user, monkeypatch):
    """The port looked free, then another program took it before the page could."""
    import socket
    first = _launch_once(launch_user)
    monkeypatch.setattr(launcher, "port_free", lambda port: True)
    with socket.socket() as squatter:
        squatter.bind(("127.0.0.1", first.port))
        squatter.listen(1)
        second = _launch_once(launch_user)
    assert second.port != first.port and second.secret == first.secret


@pytest.mark.parametrize("content", ["{broken", '{"port": 5000, "secret": "short"}'])
def test_a_damaged_address_file_gets_a_fresh_secret(launch_user, content):
    path = launcher.address_file(launch_user)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    port, secret = launcher.stable_address(launch_user)
    assert len(secret) == 64 and secret != "short"


# ------------------------------------------------------------------ the demo's pace


def test_the_demo_slows_the_fake_canvas_only_during_a_sync():
    sys.path.insert(0, str(ROOT / "deploy"))
    try:
        import demo_first_setup as demo
    finally:
        sys.path.remove(str(ROOT / "deploy"))
    slept: list[float] = []
    syncing = {"now": False}
    answer = demo.paced(lambda request: ("answer", request), lambda: syncing["now"], 0.6,
                        sleep=slept.append)
    assert answer("connect") == ("answer", "connect") and slept == []
    syncing["now"] = True
    assert answer("files") == ("answer", "files") and slept == [0.6]
    no_delay = demo.paced(lambda request: request, lambda: True, 0, sleep=slept.append)
    no_delay("x")
    assert slept == [0.6]
    assert demo.DEMO_SIZES_MB["ocr"] == ocr.MODEL_DOWNLOAD_MB  # not the meaning model's 67 MB


# ------------------------------------------------------------------ installers


def test_the_installers_build_for_intel_macs_too_with_distinct_names():
    flow = (ROOT / ".github" / "workflows" / "installers.yml").read_text()
    assert "os: macos-latest" in flow and "os: macos-15-intel" in flow
    names = [line.split(":", 1)[1].strip() for line in flow.splitlines()
             if line.strip().startswith("artifact:")]
    assert len(names) == len(set(names)) == 4
    assert "CanvasGetter-macOS-apple-chip" in names and "CanvasGetter-macOS-intel" in names
    assert "name: ${{ matrix.artifact }}" in flow


def test_the_cli_connect_shares_the_reasons(tmp_path, monkeypatch, capsys):
    u = User(tmp_path / "B", tmp_path / "c" / "config.json")
    monkeypatch.setattr(cli, "User", lambda: u)
    monkeypatch.setattr("builtins.input", lambda prompt="": URL)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "wrong")
    with FakeCanvas():
        assert cli.main(["connect"]) == 1
    assert cli.REJECTED_REASONS in capsys.readouterr().out
