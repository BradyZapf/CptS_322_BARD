"""#132 / S3-10 slice (a): the launcher (`canvas-getter-launch`, the desktop shortcut) and idle shutdown.
Spec: specs/features/S3-10-move-off-cli/ (R7).

These start the real page server on 127.0.0.1 (a free port) with timings shortened to fractions
of a second, and talk to it over HTTP. The browser is a recorder; nothing is installed.
"""

from __future__ import annotations

import io
import json
import os
import stat
import sys
import threading
import time
import tomllib
import urllib.request
from pathlib import Path

import pytest

from canvas_getter import schedule
from canvas_getter.user import User
from canvas_getter.web import launcher
from canvas_getter.web.server import WebServer

WAIT = 15
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)


@pytest.fixture
def user(tmp_path) -> User:
    u = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    u.storage_path.mkdir(parents=True)
    return u


def _serve(server: WebServer) -> threading.Thread:
    """Run the server in a thread; returns once it answers."""
    up = threading.Event()
    thread = threading.Thread(target=server.run, kwargs={"ready": up.set, "warm_up": False}, daemon=True)
    thread.start()
    assert up.wait(WAIT)
    return thread


def _get(server: WebServer, path: str) -> int:
    with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/{server.secret}/{path}", timeout=5) as r:
        return r.status


def _idle_server(user: User, timeout: float = 0.6) -> WebServer:
    return WebServer(user.storage_path, port=0, user=user, idle_timeout=timeout,
                     heartbeat_every=0.1, idle_check_every=0.05)


# ------------------------------------------------------------------ idle shutdown


def test_with_no_heartbeat_the_server_stops_by_itself(user):
    server = _idle_server(user)
    thread = _serve(server)
    thread.join(WAIT)
    assert not thread.is_alive() and server.stopped_for_idle


def test_starting_the_page_never_waits_for_a_dns_lookup(user, monkeypatch):
    """Python's HTTP server looks up its own name when it starts, which hung on macOS."""
    lookups = []
    monkeypatch.setattr("socket.getfqdn", lambda *a: lookups.append(a) or "localhost")
    server = _idle_server(user)
    thread = _serve(server)
    assert _get(server, "heartbeat") == 204
    thread.join(WAIT)
    assert lookups == []


def test_heartbeats_keep_it_running_and_it_stops_once_they_stop(user):
    server = _idle_server(user)
    thread = _serve(server)
    end = time.monotonic() + 2.0  # more than three idle timeouts
    while time.monotonic() < end:
        assert _get(server, "heartbeat") == 204
        time.sleep(0.1)
    assert thread.is_alive()
    thread.join(WAIT)
    assert not thread.is_alive()


@pytest.mark.parametrize("what", ["sync", "scan", "download"])
def test_it_never_stops_while_a_sync_a_scan_or_a_download_runs(user, monkeypatch, what):
    server = _idle_server(user)
    if what == "sync":
        monkeypatch.setattr(server.sync_job, "state", "running")
    elif what == "scan":
        monkeypatch.setattr(server.setup_job, "state", "running")
    else:
        monkeypatch.setitem(server.download_job.state, "ocr", "running")
    thread = _serve(server)
    time.sleep(1.5)
    assert thread.is_alive()
    monkeypatch.undo()  # the work ends: a fresh idle period, then it stops
    thread.join(WAIT)
    assert not thread.is_alive()


def test_canvas_getter_web_and_the_public_demo_never_stop_by_themselves(user):
    server = WebServer(user.storage_path, port=0, user=user)
    assert server.idle_timeout is None
    page = server.app.test_client().get(f"/{server.secret}/setup").data.decode()
    assert "data-heartbeat-url" not in page and "heartbeat.js" not in page
    thread = _serve(server)
    time.sleep(0.5)
    assert thread.is_alive()
    server.stop()
    thread.join(WAIT)


def test_pages_of_a_server_that_stops_when_idle_send_heartbeats(user):
    server = _idle_server(user, timeout=300)
    page = server.app.test_client().get(f"/{server.secret}/setup").data.decode()
    assert f'data-heartbeat-url="/{server.secret}/heartbeat"' in page
    assert 'data-heartbeat-ms="100"' in page and 'data-idle-ms="300000"' in page
    assert "js/heartbeat.js" in page


def test_a_heartbeat_resets_the_clock_and_needs_the_secret(user):
    server = _idle_server(user, timeout=300)
    client = server.app.test_client()
    server.last_seen -= 100
    assert client.get(f"/{server.secret}/heartbeat").status_code == 204
    assert server.idle_for() < 5
    assert client.get("/heartbeat").status_code == 403
    assert client.post(f"/{server.secret}/heartbeat").status_code == 405


def test_the_heartbeat_script_stops_after_the_idle_time_without_activity():
    js = (ROOT / "code" / "backend" / "src" / "canvas_getter" / "web" / "static" / "js" / "heartbeat.js").read_text()
    for event in ("mousemove", "keydown", "scroll", "touchstart"):
        assert f"'{event}'" in js
    assert "Date.now() - lastActive < idle" in js and "data-idle-ms" in js
    assert "innerHTML" not in js and "eval(" not in js


# ------------------------------------------------------------------ the launcher


def _launch_in_thread(user: User, opened: list[str], **kwargs):
    result: dict[str, str] = {}
    servers: list[WebServer] = []
    args = {"idle_timeout": 0.8, "heartbeat_every": 0.1, "idle_check_every": 0.05, "warm_up": False}
    args.update(kwargs)

    def run() -> None:
        result["outcome"] = launcher.launch(user, open_browser=opened.append,
                                            on_server=servers.append, **args)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    end = time.monotonic() + WAIT
    while not opened and time.monotonic() < end:
        time.sleep(0.05)
    return thread, result, servers


def test_the_launcher_starts_the_page_opens_the_browser_and_cleans_up(user):
    opened: list[str] = []
    thread, result, servers = _launch_in_thread(user, opened)
    assert len(opened) == 1
    server = servers[0]
    assert opened[0] == f"http://127.0.0.1:{server.port}/{server.secret}/"
    path = launcher.state_file(user)
    state = json.loads(path.read_text())
    assert state == {"port": server.port, "pid": os.getpid(), "secret": server.secret,
                     "home": str(user.storage_path.resolve())}
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with urllib.request.urlopen(opened[0] + "health", timeout=5) as r:
        assert json.loads(r.read()) == {"app": "canvas-getter", "home": str(user.storage_path.resolve())}
    thread.join(WAIT)  # nobody sends heartbeats: it stops by itself
    assert result["outcome"] == "stopped" and not path.exists()


def test_a_second_launch_only_opens_the_browser_to_the_running_page(user):
    opened: list[str] = []
    thread, _, servers = _launch_in_thread(user, opened, idle_timeout=30)
    again: list[str] = []
    assert launcher.launch(user, open_browser=again.append) == "opened"
    assert again == opened  # the same page, not a second server
    servers[0].stop()
    thread.join(WAIT)


def test_a_stale_state_file_is_replaced(user):
    path = launcher.state_file(user)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"port": 9, "pid": 1, "secret": "old", "home": str(user.storage_path)}))
    opened: list[str] = []
    thread, _, servers = _launch_in_thread(user, opened)
    assert opened and ":9/" not in opened[0]
    assert json.loads(path.read_text())["secret"] == servers[0].secret
    thread.join(WAIT)


def test_a_page_for_another_archive_is_not_reused(user, tmp_path):
    other = User(tmp_path / "OTHER", user.config_file)
    other.storage_path.mkdir()
    opened_other: list[str] = []
    thread_other, _, other_servers = _launch_in_thread(other, opened_other, idle_timeout=30)
    # pretend this archive's state file points at the other archive's page
    launcher.write_state(launcher.state_file(user), json.loads(launcher.state_file(other).read_text()))
    opened: list[str] = []
    thread, _, servers = _launch_in_thread(user, opened)
    assert opened[0] != opened_other[0]
    thread.join(WAIT)
    other_servers[0].stop()
    thread_other.join(WAIT)


@pytest.mark.parametrize("content", ["{broken", '{"port": "x", "secret": 1}', "[]"])
def test_a_damaged_state_file_counts_as_not_running(tmp_path, content):
    path = tmp_path / "web.json"
    path.write_text(content)
    assert launcher.read_state(path) is None


def test_canvas_getter_launch_is_an_installed_command():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["canvas-getter-launch"] == "canvas_getter.web.launcher:main"


def test_a_windowed_app_logs_to_a_file_instead_of_a_missing_console(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    launcher.quiet_output(tmp_path / "logs")
    print("hello")
    sys.stdout.flush()
    assert "hello" in (tmp_path / "logs" / "web.log").read_text()


def test_main_uses_the_users_archive(monkeypatch, user):
    seen: list[User] = []
    monkeypatch.setattr(launcher, "User", lambda: user)
    monkeypatch.setattr(launcher, "launch", lambda u: seen.append(u) or "stopped")
    handlers: list[object] = []
    monkeypatch.setattr(launcher.signal, "signal", lambda sig, handler: handlers.append((sig, handler)))
    assert launcher.main([]) == 0 and seen == [user]
    # a kill or logging out stops it like Ctrl-C, so launch() removes the state file
    assert handlers == [(launcher.signal.SIGTERM, launcher.signal.default_int_handler)]
