"""#132 / S3-10 slices (b) and (e): connect, disconnect and erase from the web page
(NFR-05, FR-01, FR-10). Spec: specs/features/S3-10-move-off-cli/ (R4).

The page uses the CLI's own functions (cli.check_and_save_token, cli.remove_token,
cli.erase_confirmed), so these tests check what the page shows and saves, what it refuses, and
that the token never comes back in any response. Canvas is the hand-written FakeCanvas.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

import pytest

from canvas_getter import cli, schedule
from canvas_getter.cli import REVOKE_HINT
from canvas_getter.user import User
from canvas_getter.web.server import WebServer
from fakes import TOKEN, UNREACHABLE, URL, FakeCanvas, text_pdf

WAIT = 30
NEW_TOKEN = "fake-token-NEW-9876"


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def user(tmp_path) -> User:
    return User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")


def _server(user: User | None, host: str = "127.0.0.1"):
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _post(server, client, action: str, data: dict | None = None, **extra):
    form = {"csrf_token": server.csrf_token}
    form.update(data or {})
    return client.post(f"/{server.secret}/{action}", data=form, **extra)


def _get(server, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, resp.status_code
    return resp.data.decode()


def _connect(server, client, url: str = URL, token: str = TOKEN):
    return _post(server, client, "connect", {"url": url, "token": token})


# ------------------------------------------------------------------ connect


def test_the_connect_page_explains_the_three_steps_and_links_to_canvas_token_page(user):
    server, client = _server(user)
    page = _get(server, client, "setup/connect")
    assert 'action="/' + server.secret + '/connect"' in page
    assert f'name="csrf_token" value="{server.csrf_token}"' in page
    assert "Get my access key" in page and 'target="_blank"' in page and 'rel="noopener noreferrer"' in page
    assert "Approved Integrations" in page and "New Access Token" in page
    assert 'type="password"' in page  # the token is not shown while it is typed
    assert "python -m canvas_getter" not in page


def test_connecting_with_a_good_token_saves_it_and_shows_who_is_connected(user):
    with FakeCanvas():
        server, client = _server(user)
        resp = _connect(server, client)
    assert resp.status_code == 303
    # #132: it stays on Connect (saying who is connected); only Next goes on to Terms
    assert resp.headers["Location"].endswith("/setup/connect?done=connected")
    assert TOKEN not in resp.headers["Location"]
    assert json.loads(user.config_file.read_text())["token"] == TOKEN
    page = _get(server, client, "setup/connect")
    assert "Connected to <strong>https://canvas.example.edu</strong> as <strong>Pat Student</strong>" in page
    assert f"{URL}/profile/settings" in page  # the token link now points at this school
    assert TOKEN not in page
    setup = _get(server, client, "setup")
    assert "Pat Student" in setup and "Not connected" not in setup


def test_a_typed_address_without_https_is_accepted_and_saved_cleaned(user):
    with FakeCanvas():
        server, client = _server(user)
        assert _connect(server, client, url="canvas.example.edu/courses/1").status_code == 303
    assert json.loads(user.config_file.read_text())["url"] == URL


def test_a_rejected_token_saves_nothing_says_so_and_is_not_sent_back(user):
    with FakeCanvas():
        server, client = _server(user)
        resp = _connect(server, client, token=NEW_TOKEN)
    assert resp.status_code == 400
    page = resp.data.decode()
    assert "Canvas did not accept that access key." in page
    assert NEW_TOKEN not in page
    assert f'value="{URL}"' in page  # the address is kept, so only the token is typed again
    assert not user.config_file.exists()


def test_canvas_out_of_reach_says_so_and_does_not_say_rejected(user):
    with FakeCanvas() as fc:
        fc.fail(UNREACHABLE)
        server, client = _server(user)
        resp = _connect(server, client)
    page = resp.data.decode()
    assert resp.status_code == 400
    assert f"Could not reach Canvas at {URL}" in page and "rejected" not in page
    assert not user.config_file.exists()


@pytest.mark.parametrize("status", [403, 500])
def test_a_canvas_error_does_not_crash_the_page_and_saves_nothing(user, status):
    with FakeCanvas() as fc:
        fc.fail(status)
        server, client = _server(user)
        resp = _connect(server, client)
    assert resp.status_code == 400
    assert "did not answer like Canvas does" in resp.data.decode()
    assert not user.config_file.exists()


def test_a_bad_address_is_refused_before_canvas_is_asked(user):
    with FakeCanvas() as fc:
        server, client = _server(user)
        resp = _connect(server, client, url="javascript:alert(1)")
    assert resp.status_code == 400 and fc.requests == []
    assert "is not a web address" in resp.data.decode()


def test_a_failed_replace_keeps_the_old_token(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        page = _get(server, client, "setup/connect")
        assert "Use a different access key" in page
        resp = _connect(server, client, token=NEW_TOKEN)
    assert "new access key was not saved; your old one is still saved" in resp.data.decode()
    assert json.loads(user.config_file.read_text())["token"] == TOKEN


def test_the_page_says_the_same_as_the_cli(user, monkeypatch, capsys):
    # One function for both: the page shows the lines `canvas-getter connect` prints.
    with FakeCanvas():
        server, client = _server(user)
        page = _connect(server, client, token=NEW_TOKEN).data.decode()
        monkeypatch.setattr(cli, "User", lambda: user)
        monkeypatch.setattr("builtins.input", lambda prompt="": URL)
        monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": NEW_TOKEN)
        assert cli.main(["connect"]) == 1
    for line in capsys.readouterr().out.strip().splitlines():
        assert f"<p>{line}</p>" in page


def test_connecting_is_refused_while_a_sync_runs(user, monkeypatch):
    server, client = _server(user)
    monkeypatch.setattr(server.sync_job, "state", "running")
    with FakeCanvas() as fc:
        resp = _connect(server, client)
    assert resp.status_code == 409 and fc.requests == []
    assert "A sync is running" in resp.data.decode()
    assert not user.config_file.exists()


def test_the_token_is_never_logged(user, caplog):
    caplog.set_level(logging.DEBUG)
    with FakeCanvas():
        server, client = _server(user)
        _connect(server, client)
        _connect(server, client, token=NEW_TOKEN)
    assert TOKEN not in caplog.text and NEW_TOKEN not in caplog.text


def test_the_connect_script_builds_only_web_links_and_writes_no_html():
    js = (Path(__file__).resolve().parents[2] / "backend" / "src" / "canvas_getter" / "web" / "static" / "js"
          / "connect.js").read_text(encoding="utf-8")
    assert "'https:'" in js and "innerHTML" not in js and "eval(" not in js


# ------------------------------------------------------------------ disconnect


def test_disconnecting_removes_the_token_keeps_the_archive_and_reminds_to_revoke(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    (user.storage_path / "FAKE-101").mkdir(parents=True)
    server, client = _server(user)
    resp = _post(server, client, "disconnect")
    assert resp.status_code == 303 and resp.headers["Location"].endswith("?done=disconnected")
    assert not user.config_file.exists()
    assert (user.storage_path / "FAKE-101").is_dir()
    page = _get(server, client, "setup/connect?done=disconnected")
    assert REVOKE_HINT.replace(">", "&gt;") in page
    assert "Check and connect" in page  # back to the first-connect form
    # the message shows only right after the action
    assert REVOKE_HINT.replace(">", "&gt;") not in _get(server, client, "setup/connect")


def test_a_disconnect_that_cannot_remove_the_token_says_so(user, monkeypatch):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    server, client = _server(user)

    def refuse(self):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(User, "disconnect", refuse)
    resp = _post(server, client, "disconnect")
    assert resp.headers["Location"].endswith("?done=not-disconnected")
    page = _get(server, client, "setup/connect?done=not-disconnected")
    assert "Could not remove the saved token" in page and "Nothing was changed." in page
    assert user.config_file.exists()


# ------------------------------------------------------------------ erase


def _archive(user: User) -> None:
    (user.storage_path / "FAKE-101").mkdir(parents=True, exist_ok=True)
    (user.storage_path / "FAKE-101" / "notes.md").write_text("my notes")


def test_the_erase_page_shows_what_will_be_deleted_before_asking(user):
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    _archive(user)
    server, client = _server(user)
    page = _get(server, client, "setup/erase")
    assert "This will permanently delete:" in page and "FAKE-101/" in page
    assert "Saved Canvas token" in page and TOKEN not in page
    assert 'name="confirm"' in page


def test_erase_without_typing_yes_erases_nothing(user):
    _archive(user)
    server, client = _server(user)
    resp = _post(server, client, "erase", {"confirm": "no"})
    assert resp.headers["Location"].endswith("?problem=not-confirmed")
    assert (user.storage_path / "FAKE-101" / "notes.md").exists()
    assert "Nothing was erased" in _get(server, client, "setup/erase?problem=not-confirmed")


def test_erase_with_yes_removes_the_archive_and_the_token_and_reminds_to_revoke(user):
    with FakeCanvas() as fc:
        fc.course(1).file("a.pdf", text_pdf("A"))
        assert user.connect_canvas(URL, TOKEN)
        _archive(user)
        server, client = _server(user)
        _post(server, client, "setup/scan")
        assert server.setup_job.wait(WAIT)
    assert server.setup_job.known_ids()
    resp = _post(server, client, "erase", {"confirm": "YES "})
    assert resp.headers["Location"].endswith("?done=erased")
    assert not user.storage_path.exists() and not user.config_file.exists()
    assert server.setup_job.known_ids() == set()  # the scan of an erased account is forgotten
    page = _get(server, client, "setup/erase?done=erased")
    assert "Erased." in page and REVOKE_HINT.replace(">", "&gt;") in page


def test_erase_refuses_an_unsafe_folder_and_removes_nothing(user, monkeypatch):
    # The same refusal as `canvas-getter erase` (S2-14): a CANVAS_GETTER_HOME that is the home folder, a drive or
    # a link is never erased, not even the token. The reason is faked so it runs on every OS.
    _archive(user)
    user.config_file.parent.mkdir()
    user.config_file.write_text(json.dumps({"url": URL, "token": TOKEN}))
    monkeypatch.setattr(User, "_unsafe_reason", lambda self: "it is your home folder")
    server, client = _server(user)
    page = _get(server, client, "setup/erase")
    assert "Refusing to erase" in page and 'name="confirm"' not in page
    _post(server, client, "erase", {"confirm": "yes"})  # a forged form is refused too
    assert (user.storage_path / "FAKE-101" / "notes.md").exists() and user.config_file.exists()
    page = _get(server, client, "setup/erase?done=not-erased")
    assert "Refusing to erase" in page and REVOKE_HINT.replace(">", "&gt;") in page


def test_an_erase_that_cannot_finish_says_it_is_not_complete(user, monkeypatch):
    _archive(user)
    server, client = _server(user)

    def fail(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(path))
    monkeypatch.setattr(shutil, "rmtree", fail)
    _post(server, client, "erase", {"confirm": "yes"})
    page = _get(server, client, "setup/erase?done=not-erased")
    assert "Could not remove" in page and "NOT complete" in page
    assert REVOKE_HINT.replace(">", "&gt;") in page


def test_nothing_to_erase_says_so(user):
    server, client = _server(user)
    shutil.rmtree(user.storage_path)
    assert "Nothing to erase." in _get(server, client, "setup/erase")


def test_erase_waits_while_a_sync_runs(user, monkeypatch):
    _archive(user)
    server, client = _server(user)
    monkeypatch.setattr(server.sync_job, "state", "running")
    assert "A sync is running" in _get(server, client, "setup/erase")
    _post(server, client, "erase", {"confirm": "yes"})
    assert (user.storage_path / "FAKE-101" / "notes.md").exists()


# ------------------------------------------------------------------ the actions stay safe


@pytest.mark.parametrize("action, data", [("connect", {"url": URL, "token": TOKEN}),
                                          ("disconnect", {}), ("erase", {"confirm": "yes"})])
def test_an_account_action_without_the_csrf_token_is_refused(user, action, data):
    _archive(user)
    server, client = _server(user)
    with FakeCanvas() as fc:
        resp = client.post(f"/{server.secret}/{action}", data=data)
    assert resp.status_code == 403 and fc.requests == []
    assert (user.storage_path / "FAKE-101").is_dir()


@pytest.mark.parametrize("action", ["connect", "disconnect", "erase"])
def test_an_account_action_from_another_site_is_refused(user, action):
    _archive(user)
    server, client = _server(user)
    resp = _post(server, client, action, {"confirm": "yes", "url": URL, "token": TOKEN},
                 headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403
    assert (user.storage_path / "FAKE-101").is_dir()


@pytest.mark.parametrize("action", ["connect", "disconnect", "erase"])
def test_an_account_action_without_the_secret_is_refused(user, action):
    server, client = _server(user)
    resp = client.post(f"/{action}", data={"csrf_token": server.csrf_token})
    assert resp.status_code in (403, 405)


def test_the_public_demo_has_no_connect_or_erase(tmp_path):
    server, client = _server(None, host="0.0.0.0")
    for path in ("setup/connect", "setup/erase"):
        assert client.get(f"/{server.secret}/{path}").status_code == 404
    for action in ("connect", "disconnect", "erase"):
        assert _post(server, client, action, {"confirm": "yes"}).status_code == 404


def test_a_get_to_an_account_action_is_not_an_action(user):
    server, client = _server(user)
    for action in ("connect", "disconnect", "erase"):
        assert client.get(f"/{server.secret}/{action}").status_code in (404, 405)
