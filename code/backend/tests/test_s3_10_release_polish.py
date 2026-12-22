"""#138, first release: small fixes to pages and wording. Canvas is the hand-written FakeCanvas.
Automatic sync is stood in for, so no test touches the computer's scheduler."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import pytest

from canvas_getter import __version__, cli, schedule
from canvas_getter.user import User
from canvas_getter.web.browse import format_local
from canvas_getter.web.server import WebServer
from fakes import TOKEN, URL, FakeCanvas

RELEASES = "https://github.com/BradyZapf/CptS_322_BARD/releases"
DUE = datetime(2030, 3, 4, 7, 59, tzinfo=timezone.utc)
EXPORT_JS = Path(__file__).resolve().parents[1] / "src/canvas_getter/web/static/js/export.js"


@pytest.fixture
def user(tmp_path, monkeypatch) -> User:
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path / "home")
    user = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    user.storage_path.mkdir()
    user.config_file.parent.mkdir()
    user.config_file.write_text(json.dumps({"url": URL, "token": TOKEN}))
    return user


def _server(user: User):
    server = WebServer(user.storage_path, secret="s" * 64, user=user)
    return server, server.app.test_client()


def _get(server, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return resp.data.decode()


@pytest.fixture
def synced(user):
    with FakeCanvas() as fc:
        course = fc.course(1)
        hw = course.assignment("Homework 1", due=DUE)
        course.page("Welcome", "<p>Office hours.</p>")
        fc.sync(user.storage_path)
    return user, hw


# ------------------------------------------------------- automatic sync stops with the key


def _sync_is_on(monkeypatch, fails: bool = False) -> list[bool]:
    turned_off: list[bool] = []

    def disable() -> None:
        turned_off.append(True)
        if fails:
            raise OSError("scheduler said no")

    monkeypatch.setattr(schedule, "status", lambda: "daily")
    monkeypatch.setattr(schedule, "disable", disable)
    return turned_off


ACTIONS = [("disconnect", {}, "setup/connect?done=disconnected"),
           ("erase", {"confirm": "yes"}, "setup/erase?done=erased")]


@pytest.mark.parametrize("action, form, after", ACTIONS)
@pytest.mark.parametrize("fails, line", [
    (False, "Automatic sync was turned off too."),
    (True, "Automatic sync could not be turned off: scheduler said no."),
])
def test_disconnect_and_erase_turn_automatic_sync_off_and_say_so(
        user, monkeypatch, action, form, after, fails, line):
    turned_off = _sync_is_on(monkeypatch, fails)
    server, client = _server(user)
    resp = client.post(f"/{server.secret}/{action}", data={"csrf_token": server.csrf_token, **form})
    assert resp.status_code == 303 and resp.headers["Location"].endswith(after.split("?")[1])
    assert turned_off == [True]
    assert not user.config_file.exists()  # a scheduler error never stops the key being removed
    assert line in _get(server, client, after)


@pytest.mark.parametrize("remove", [cli.remove_token, cli.erase_confirmed])
def test_nothing_is_said_about_automatic_sync_when_it_was_off(user, monkeypatch, remove):
    monkeypatch.setattr(schedule, "status", lambda: "off")
    monkeypatch.setattr(schedule, "disable", lambda: pytest.fail("it was off already"))
    worked, lines = remove(user)
    assert worked and "Automatic sync" not in " ".join(lines)


# ------------------------------------------------------------------ pages


def test_an_assignment_page_shows_one_local_due_date_its_points_and_no_saved_header(synced):
    user, _ = synced
    saved = next(user.storage_path.glob("*/assignments/*.md"))
    text = saved.read_text(encoding="utf-8")
    assert "\nDue: 2030-03-04" in text  # the saved header, in UTC
    saved.write_text(re.sub(r"Points: .*", "Points: 25.0", text), encoding="utf-8")
    server, client = _server(user)
    page = _get(server, client, "item/" + saved.relative_to(user.storage_path).as_posix())
    assert page.count(f"Due {format_local(DUE)}") == 1
    assert "<span>25 points</span>" in page
    assert "Due:" not in page and "Points:" not in page and "2030-03-04T" not in page
    assert "Do the problems." in page


def test_the_export_download_button_gives_an_attachment_through_the_form(synced):
    user, _ = synced
    code = next(user.storage_path.glob("*/assignments")).parent.name
    server, client = _server(user)
    page = _get(server, client, f"export/course/{code}")
    form = re.search(r'<form id="export-form" action="([^"]+)"[^>]*method="get"(.*?)</form>',
                     page, re.S)
    assert form
    button = re.search(r'<button type="submit" id="download-btn" name="(\w+)" value="(\w+)">',
                       form.group(2))
    assert button and "formaction" not in form.group(2)
    item = html.unescape(re.search(r'name="item" value="([^"]+)"', form.group(2)).group(1))
    # What a browser sends: the ticked boxes, then the button that was pressed.
    resp = client.get(f"{form.group(1)}?{urlencode([('item', item), button.groups()])}")
    assert resp.status_code == 200
    assert resp.headers["Content-Disposition"].startswith("attachment; filename=")


def test_the_export_page_says_what_is_not_included(synced):
    user, _ = synced
    code = next(user.storage_path.glob("*/assignments")).parent.name
    server, client = _server(user)
    page = _get(server, client, f"export/course/{code}")
    assert "<strong>files, modules and discussions are not included</strong>" in page


def test_back_on_the_connect_step_goes_to_the_folder_step(user):
    server, client = _server(user)
    page = _get(server, client, "setup/connect")
    assert re.findall(r'<a href="([^"]+)">Back</a>', page) == [f"/{server.secret}/setup/folder"]


@pytest.mark.parametrize("path", ["setup/welcome", "due"])
def test_the_footer_shows_the_version_and_links_to_newer_ones(user, path):
    server, client = _server(user)
    footer = _get(server, client, path).split("<footer", 1)[1]
    assert f"Canvas Getter {__version__} " in footer
    assert (f'<a href="{RELEASES}" target="_blank" rel="noopener noreferrer">'
            "Get the newest version</a>") in footer


# ------------------------------------------------------------------ copy


_HARNESS = """
const [script, ok] = [process.argv[1], process.argv[2] === 'ok'];
const copied = [];
let click;
const status = {textContent: ''};
const total = {getAttribute: () => '100', classList: {add() {}, remove() {}}};
const form = {getAttribute: () => 'x', querySelectorAll: () => [], addEventListener() {}};
const button = {addEventListener: (_, f) => { click = f; }};
const byId = {'export-form': form, 'export-total': total, 'export-status': status,
              'copy-btn': button, 'part-buttons': {children: [], textContent: ''}};
global.document = {getElementById: (id) => byId[id]};
Object.defineProperty(global, 'navigator',
    {value: {clipboard: {writeText: async (t) => { copied.push(t); }}}});
global.fetch = async () => ({ok, status: ok ? 200 : 500, json: async () => ({parts: ['BODY']})});
require(script);
setTimeout(() => click(), 20);
setTimeout(() => console.log(JSON.stringify({copied, status: status.textContent})), 40);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
@pytest.mark.parametrize("answer, copied, said", [
    ("ok", ["BODY"], "Copied 4 characters."),
    ("error", [], "Could not copy. Your saved files are safe. Reload this page and try again."),
])
def test_copy_puts_only_a_good_answer_on_the_clipboard(answer, copied, said):
    run = subprocess.run(["node", "-e", _HARNESS, str(EXPORT_JS), answer], check=True,
                         capture_output=True, text=True, timeout=60)
    assert json.loads(run.stdout) == {"copied": copied, "status": said}
