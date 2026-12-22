"""S3-10: the "Use it with AI" page, and the check that the installed app's connector answers."""

from __future__ import annotations

import html
import importlib.metadata
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from canvas_getter.user import User
from canvas_getter.web import server as web

ROOT = Path(__file__).resolve().parents[3]
CHECK = ROOT / "packaging" / "check_connector.py"
NAME = "canvas-getter-mcp.exe" if sys.platform == "win32" else "canvas-getter-mcp"


def _archive(tmp_path: Path) -> Path:
    course = tmp_path / "Canvas Getter" / "DEMO-101"
    course.mkdir(parents=True, exist_ok=True)
    (course / "page.md").write_text("# Made-up page\n", encoding="utf-8")
    return course.parent


def _server(tmp_path: Path, demo: bool = False) -> web.WebServer:
    folder = _archive(tmp_path)
    user = None if demo else User(folder, config_file=tmp_path / "cfg" / "config.json")
    return web.WebServer(folder, user=user, secret="s3cret-address")


def _get(server: web.WebServer, path: str, status: int = 200) -> str:
    response = server.app.test_client().get(f"/{server.secret}{path}")
    assert response.status_code == status, (path, response.status_code)
    return response.get_data(as_text=True)


def _blocks(body: str) -> dict[str, str]:
    """What each Copy button copies."""
    found = re.findall(r'<pre id="([\w-]+)"[^>]*>(.*?)</pre>', body, re.S)
    return {name: html.unescape(text) for name, text in found}


def _installed(monkeypatch, tmp_path: Path, with_connector: bool = True) -> Path:
    app = tmp_path / "app"
    app.mkdir()
    if with_connector:
        (app / NAME).write_text("")
    monkeypatch.setattr(sys, "executable", str(app / "CanvasGetter"))
    return app / NAME


def test_the_page_warns_first_and_gives_the_three_ways(tmp_path, monkeypatch):
    path = _installed(monkeypatch, tmp_path)
    server = _server(tmp_path)
    body = _get(server, "/ai")
    assert body.index("Canvas Getter has no AI.") < body.index("1. The Claude app")
    for words in ("classmates' names", "class's rules", "Developer", "Edit Config",
                  "Quit the Claude app", "2. Claude Code", "3. Any chatbot", "Export this course",
                  "Files such as PDFs"):
        assert words in html.unescape(body), words
    blocks = _blocks(body)
    assert set(blocks) == {"ai-config", "ai-entry", "ai-question", "ai-folder", "ai-prompt",
                           "ai-add"}
    assert json.loads(blocks["ai-config"]) == {
        "mcpServers": {"canvas-getter": {"command": str(path)}}}
    assert json.loads("{" + blocks["ai-entry"] + "}") == {"canvas-getter": {"command": str(path)}}
    assert blocks["ai-add"] == f'claude mcp add canvas-getter -- "{path}"'
    assert blocks["ai-folder"] == str(server.storage_path)
    assert blocks["ai-prompt"] == ("Read README-for-AI.md first, then answer from these files and "
                                   "name the file you used. Do not change anything.")
    assert all(server.secret not in text for text in blocks.values())
    assert set(re.findall(r'data-copy="([\w-]+)"', body)) == set(blocks)
    assert "/static/js/copy.js" in body and "<style" not in body and "onclick" not in body


def test_a_windows_path_is_escaped_for_json_and_for_the_page(monkeypatch, tmp_path):
    server = _server(tmp_path)
    path = r"C:\Users\Zoë & <Jo>\AppData\Local\Programs\CanvasGetter\canvas-getter-mcp.exe"

    class Installed:
        def __str__(self) -> str:
            return path

        def is_file(self) -> bool:
            return True

    monkeypatch.setattr(web, "connector_path", Installed)
    body = _get(server, "/ai")
    config = _blocks(body)["ai-config"]
    assert r"C:\\Users\\Zoë & <Jo>\\AppData" in config and "<Jo>" not in body
    assert json.loads(config)["mcpServers"]["canvas-getter"]["command"] == path


@pytest.mark.parametrize("platform, name", [("win32", "canvas-getter-mcp.exe"),
                                            ("linux", "canvas-getter-mcp")])
def test_the_connector_is_looked_for_beside_the_program(monkeypatch, tmp_path, platform, name):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert web.connector_path() == tmp_path / name


def test_without_the_connector_the_other_two_ways_are_shown(tmp_path, monkeypatch):
    _installed(monkeypatch, tmp_path, with_connector=False)
    body = _get(_server(tmp_path), "/ai")
    assert "was not found" in body and "Edit Config" not in body
    assert set(_blocks(body)) == {"ai-folder", "ai-prompt"}
    assert "3. Any chatbot" in body


def test_a_mac_app_still_on_the_disk_image_is_asked_to_move(tmp_path, monkeypatch):
    server = _server(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(web, "connector_path",
                        lambda: Path("/Volumes/Canvas Getter/CanvasGetter.app/x/canvas-getter-mcp"))
    body = _get(server, "/ai")
    assert "Applications folder" in body and "ai-config" not in body


def test_the_menu_has_it_after_sync_and_first_sync_links_to_it(tmp_path):
    nav = _get(_server(tmp_path), "/").split('<nav class="site-nav"')[1].split("</nav>")[0]
    labels = re.findall(r">([^<>]+)</a>", nav)
    assert labels.index("Use it with AI") == labels.index("Sync") + 1
    template = (Path(web.__file__).parent / "templates" / "setup_sync.html").read_text()
    assert '{% if not complete.unfinished %}<a href="{{ base }}/ai">' in template


def test_the_menu_leaves_it_out_while_setting_up(tmp_path):
    user = User(tmp_path / "empty", config_file=tmp_path / "cfg" / "config.json")
    server = web.WebServer(tmp_path / "empty", user=user)
    assert "Use it with AI" not in _get(server, "/setup/welcome")


def test_the_public_demo_has_no_page_and_no_link(tmp_path):
    server = _server(tmp_path, demo=True)
    assert "Use it with AI" not in _get(server, "/")
    _get(server, "/ai", 404)


def test_open_folder_comes_back_to_this_page(tmp_path):
    server = _server(tmp_path)
    opened: list[Path] = []
    server.open_folder = lambda folder: opened.append(folder) or True
    response = server.app.test_client().post(
        f"/{server.secret}/open-folder", data={"csrf_token": server.csrf_token, "then": "ai"})
    assert response.headers["Location"] == f"/{server.secret}/ai?folder=opened"
    assert opened == [server.storage_path]


# ------------------------------------------------------------------ packaging/check_connector.py


def _check(tmp_path: Path, *command: str) -> subprocess.CompletedProcess:
    env = os.environ | {"CANVAS_GETTER_HOME": str(_archive(tmp_path)),
                        "CANVAS_GETTER_CONFIG": str(tmp_path / "cfg" / "config.json"),
                        "PYTHONPATH": str(ROOT / "code" / "backend" / "src")}
    return subprocess.run([sys.executable, str(CHECK), *command], env=env, capture_output=True,
                          text=True, timeout=300)


def test_the_connector_check_passes_on_the_python_connector(tmp_path):
    if int(importlib.metadata.version("mcp").split(".")[0]) < 2:
        pytest.skip("the connector needs MCP 2.x")
    result = _check(tmp_path, sys.executable, "-m", "canvas_getter.ai_connector")
    assert result.returncode == 0, result.stderr
    assert "listed DEMO-101" in result.stdout


@pytest.mark.parametrize("program, says", [
    ("print('hello', flush=True); input()", "not MCP on stdout"),
    ("import sys; sys.exit('broken on purpose')", "broken on purpose"),
])
def test_the_connector_check_fails_clearly(tmp_path, program, says):
    result = _check(tmp_path, sys.executable, "-c", program)
    assert result.returncode == 1 and says in result.stderr
