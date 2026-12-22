"""S3-10 Move off the CLI, slice (c): sync from the web page (NFR-05, FR-02, FR-04).
Spec: specs/features/S3-10-move-off-cli/
Gherkin: features/using_canvas_getter_without_a_terminal.feature (scenario "Sync from the page")

The syncs here are real: the web page runs canvas_getter.cli.run_sync against the hand-written FakeCanvas.
Tests check what the page shows and what it refuses, not only status codes.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest

from canvas_getter import schedule
from canvas_getter.cli import SyncOutcome
from canvas_getter.user import User
from canvas_getter.web import __main__ as web_main
from canvas_getter.web import setup_job, sync_job
from canvas_getter.web.server import WebServer
from canvas_getter.web.sync_job import SyncJob
from fakes import TOKEN, URL, FakeCanvas

WAIT = 30  # seconds; a fake sync takes well under one


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    """The scheduler's lock lives under a throwaway home, never the real ~/.canvas-getter."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


def _server(user: User | None, host: str = "127.0.0.1") -> tuple[WebServer, object]:
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _press_sync(server: WebServer, client, **extra):
    data = {"csrf_token": server.csrf_token}
    data.update(extra.pop("data", {}))
    return client.post(f"/{server.secret}/sync", data=data, **extra)


def _status(server: WebServer, client, since: int = 0) -> dict:
    resp = client.get(f"/{server.secret}/sync/status?since={since}")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    return resp.get_json()


def _course(fc: FakeCanvas) -> None:
    c1 = fc.course(1)
    c1.page("Welcome", "<p>Office hours are on Tuesday.</p>")
    c1.assignment("Homework 1")


# ------------------------------------------------------------------ R1 sync with live progress


def test_pressing_sync_runs_a_real_sync_and_shows_progress_then_the_report(user):
    # Gherkin: Given I am connected, When I press Sync, Then I see live progress and then the
    # coverage report, as the CLI shows today.
    with FakeCanvas() as fc:
        _course(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        resp = _press_sync(server, client)
        assert resp.status_code == 303
        assert resp.headers["Location"].endswith(f"/{server.secret}/sync?started=started")
        assert server.sync_job.wait(WAIT)

    snapshot = _status(server, client)
    assert snapshot["state"] == "done"
    assert "Course 1 of 1: FAKE-101" in snapshot["lines"]
    assert any("reading pages" in line for line in snapshot["lines"])
    assert "FAKE-101" in snapshot["coverage"]
    assert snapshot["summary"]
    assert (user.storage_path / "FAKE-101" / "pages").is_dir()  # it really synced
    page = client.get(f"/{server.secret}/sync?started=started").data.decode()
    assert '<p class="notice" role="status">Sync started.</p>' in page
    assert "Course 1 of 1: FAKE-101" in page  # shown without JavaScript too
    assert "Finished." in page


def test_the_page_shows_exactly_the_report_the_cli_builds(user, monkeypatch):
    # No logic copied: the page shows run_sync's texts verbatim, the same ones the CLI prints.
    canned = SyncOutcome(saved=3, summary="Saved 3 items.", coverage="FAKE-101\n  pages: 3 saved")
    monkeypatch.setattr(sync_job, "run_sync", lambda u, progress: canned)
    user.storage_path.mkdir(parents=True)
    server = WebServer(user.storage_path, user=user)
    client = server.app.test_client()
    _press_sync(server, client)
    assert server.sync_job.wait(WAIT)
    snapshot = _status(server, client)
    assert (snapshot["summary"], snapshot["coverage"]) == (canned.summary, canned.coverage)
    page = client.get(f"/{server.secret}/sync").data.decode()
    assert '<pre id="sync-coverage" class="sync-report">FAKE-101\n  pages: 3 saved</pre>' in page


def test_status_returns_only_the_lines_not_yet_shown(user):
    released = threading.Event()

    def slow_sync(u, progress):
        progress("Course 1 of 2: A")
        progress("Course 2 of 2: B")
        released.wait(WAIT)
        progress("done reading")
        return SyncOutcome(summary="ok", coverage="ok")

    server, client = _server(user)
    server.sync_job = SyncJob(user, run=slow_sync)
    _press_sync(server, client)
    first = _status(server, client)
    while first["next"] < 2:
        first = _status(server, client)
    assert first["state"] == "running" and first["lines"][:2] == ["Course 1 of 2: A", "Course 2 of 2: B"]
    released.set()
    assert server.sync_job.wait(WAIT)
    later = _status(server, client, since=2)
    assert later["lines"] == ["done reading"] and later["next"] == 3


def test_a_progress_line_with_markup_is_shown_as_text(user):
    server, client = _server(user)
    server.sync_job = SyncJob(user, run=lambda u, progress: (progress("<script>x()</script>"),
                                                             SyncOutcome(coverage="<b>c</b>"))[1])
    _press_sync(server, client)
    assert server.sync_job.wait(WAIT)
    page = client.get(f"/{server.secret}/sync").data.decode()
    assert "&lt;script&gt;x()&lt;/script&gt;" in page and "&lt;b&gt;c&lt;/b&gt;" in page
    assert "<script>x()" not in page and "<b>c</b>" not in page


def test_the_script_writes_text_never_html():
    js = (Path(__file__).resolve().parents[2] / "backend" / "src" / "canvas_getter" / "web" / "static"
          / "js" / "sync.js").read_text(encoding="utf-8")
    assert "textContent" in js
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js


# ------------------------------------------------------------------ R2 when the sync cannot run


def test_not_connected_disables_the_button_and_says_how_to_connect(user):
    server, client = _server(user)
    page = client.get(f"/{server.secret}/sync").data.decode()
    assert 'id="sync-button" disabled' in page
    assert "Not connected to Canvas yet." in page
    _press_sync(server, client)  # a stale form still cannot sync without a connection
    assert server.sync_job.wait(WAIT)
    snapshot = _status(server, client)
    assert snapshot["state"] == "failed"
    assert snapshot["message"] == sync_job.NOT_CONNECTED


def test_a_rejected_token_says_how_to_replace_it_and_never_shows_it(user):
    bad = "tok-REJECTED-7f3a9c"
    user.config_file.parent.mkdir(parents=True)
    user.config_file.write_text(json.dumps({"url": URL, "token": bad}), encoding="utf-8")
    with FakeCanvas() as fc:
        _course(fc)
        server, client = _server(user)
        _press_sync(server, client)
        assert server.sync_job.wait(WAIT)
    snapshot = _status(server, client)
    assert snapshot["state"] == "failed"
    # #132: the page's own fix (the Connect page), not the CLI command
    assert snapshot["message"].startswith(setup_job.TOKEN_REJECTED)
    assert "canvas-getter connect" not in snapshot["message"]
    page = client.get(f"/{server.secret}/sync")
    assert bad not in json.dumps(snapshot) and bad.encode() not in page.data


def test_a_second_press_while_syncing_does_not_start_another(user):
    released = threading.Event()
    calls = []

    def slow_sync(u, progress):
        calls.append(1)
        released.wait(WAIT)
        return SyncOutcome()

    server, client = _server(user)
    server.sync_job = SyncJob(user, run=slow_sync)
    _press_sync(server, client)
    again = _press_sync(server, client)
    assert again.headers["Location"].endswith("?started=already%20running")
    page = client.get(again.headers["Location"]).data.decode()
    assert "A sync is already running." in page and 'id="sync-button" disabled' in page
    released.set()
    assert server.sync_job.wait(WAIT)
    assert calls == [1]


def test_a_scheduled_sync_holding_the_lock_blocks_a_web_sync(user, lock_home):
    held = schedule.acquire_lock()
    assert held is not None
    server, client = _server(user)
    resp = _press_sync(server, client)
    assert resp.headers["Location"].endswith("?started=scheduled%20sync%20running")
    assert server.sync_job.state == "idle"
    assert "A scheduled sync is running now." in client.get(resp.headers["Location"]).data.decode()
    schedule.release_lock(held)


def test_the_lock_is_held_during_the_sync_and_released_after(user, lock_home):
    seen = []
    server, client = _server(user)
    server.sync_job = SyncJob(user, run=lambda u, p: (seen.append(schedule.acquire_lock()),
                                                     SyncOutcome())[1])
    _press_sync(server, client)
    assert server.sync_job.wait(WAIT)
    assert seen == [None]  # a scheduled run could not have started meanwhile
    assert not (lock_home / ".canvas-getter" / "sync.lock").exists()


def test_a_crash_ends_the_job_releases_the_lock_and_says_so(user, lock_home):
    def broken(u, progress):
        raise RuntimeError(f"boom with {TOKEN}")

    server, client = _server(user)
    server.sync_job = SyncJob(user, run=broken)
    _press_sync(server, client)
    assert server.sync_job.wait(WAIT)
    snapshot = _status(server, client)
    assert snapshot["state"] == "failed" and snapshot["message"] == sync_job.CRASHED
    assert TOKEN not in json.dumps(snapshot)  # the error text is not shown, so neither is the token
    assert schedule.acquire_lock() is not None  # released


# ------------------------------------------------------------------ R3 security of the action


def test_a_sync_without_the_csrf_token_is_refused(user):
    server, client = _server(user)
    for data in ({}, {"csrf_token": "guess"}, {"csrf_token": server.secret}):
        resp = client.post(f"/{server.secret}/sync", data=data)
        assert resp.status_code == 403, data
    assert server.sync_job.state == "idle"


def test_a_sync_without_the_secret_is_refused(user):
    server, client = _server(user)
    for path in ("/sync", "/wrong-secret/sync", f"/{server.secret[:-1]}/sync"):
        resp = client.post(path, data={"csrf_token": server.csrf_token})
        assert resp.status_code in (403, 405), path
    assert server.sync_job.state == "idle"


def test_a_sync_from_another_site_is_refused(user):
    server, client = _server(user)
    resp = _press_sync(server, client, headers={"Origin": "http://evil.example"})
    assert resp.status_code == 403
    assert server.sync_job.state == "idle"
    ok = _press_sync(server, client, headers={"Origin": "http://localhost"})
    assert ok.status_code == 303


def test_post_is_refused_everywhere_but_the_sync_action(user):
    server, client = _server(user)
    base = f"/{server.secret}"
    for path in ("/", "/search", "/due", "/coverage", "/sync/status", "/static/css/style.css",
                 "/item/x.md", "/export/course/X"):
        resp = client.post(base + path, data={"csrf_token": server.csrf_token})
        assert resp.status_code == 405, path
    for method in (client.put, client.delete, client.patch):
        assert method(f"{base}/sync", data={"csrf_token": server.csrf_token}).status_code == 405


def test_the_csrf_token_is_fresh_each_run_and_is_not_the_secret(user):
    a, _ = _server(user)
    b, _ = _server(user)
    assert a.csrf_token != b.csrf_token
    assert a.csrf_token != a.secret and a.csrf_token not in a.url()


def test_the_form_carries_the_csrf_token(user):
    server, client = _server(user)
    page = client.get(f"/{server.secret}/sync").data.decode()
    assert f'<input type="hidden" name="csrf_token" value="{server.csrf_token}">' in page
    assert f'action="/{server.secret}/sync"' in page and 'method="post"' in page


@pytest.mark.parametrize("host,give_user", [("0.0.0.0", True), ("127.0.0.1", False)])
def test_no_sync_without_a_local_user(user, host, give_user):
    # The public demo (another address) and a page without a user can only browse.
    server, client = _server(user if give_user else None, host=host)
    assert server.sync_job is None
    page = client.get(f"/{server.secret}/sync").data.decode()
    assert "Syncing is not available on this page." in page
    assert "csrf_token" not in page and "<form class=\"sync-form\"" not in page
    assert _press_sync(server, client).status_code == 404
    assert client.get(f"/{server.secret}/sync/status").status_code == 404


def test_no_response_ever_contains_the_token(user):
    with FakeCanvas() as fc:
        _course(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        responses = [_press_sync(server, client)]
        assert server.sync_job.wait(WAIT)
    base = f"/{server.secret}"
    for path in ("/", "/sync", "/sync/status", "/due", "/coverage", "/search?q=office",
                 "/course/FAKE-101", "/static/js/sync.js"):
        responses.append(client.get(base + path))
    for resp in responses:
        assert TOKEN.encode() not in resp.data, resp.request.path
        assert TOKEN not in str(resp.headers)


def test_the_header_links_to_the_sync_page(user):
    server, client = _server(user)
    (user.storage_path / "BIO-106").mkdir()  # before anything is saved only Setup shows (#132)
    page = client.get(f"/{server.secret}/due").data.decode()  # "/" opens the wizard (#132)
    assert f'<a href="/{server.secret}/sync">Sync</a>' in page


# ------------------------------------------------------------------ R4 wiring in canvas-getter-web


def _run_main(monkeypatch, env: dict[str, str]) -> WebServer:
    started: list[WebServer] = []
    for name in ("CANVAS_GETTER_WEB_HOST", "PORT", "CANVAS_GETTER_WEB_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(WebServer, "run", lambda self: started.append(self))
    assert web_main.main() == 0
    return started[0]


def test_canvas_getter_web_on_this_computer_can_sync(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVAS_GETTER_HOME", str(tmp_path / "Canvas Getter"))
    server = _run_main(monkeypatch, {})
    assert server.sync_job is not None


def test_the_public_demo_cannot_sync(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVAS_GETTER_HOME", str(tmp_path / "Canvas Getter"))
    server = _run_main(monkeypatch, {"CANVAS_GETTER_WEB_HOST": "0.0.0.0", "CANVAS_GETTER_WEB_SECRET": "d" * 40})
    assert server.sync_job is None


def test_the_status_since_value_is_forgiving(user):
    server, client = _server(user)
    resp = client.get(f"/{server.secret}/sync/status?since=abc")
    assert resp.status_code == 200 and resp.get_json()["state"] == "idle"
    assert re.fullmatch(r"\d+", str(resp.get_json()["next"]))
