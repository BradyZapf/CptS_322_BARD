"""S3-10: the "Use it with AI" page, and the check that the installed app's connector answers."""

from __future__ import annotations

import base64
import html
import importlib.metadata
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode

import pytest

import canvas_getter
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


def test_the_page_warns_first_and_gives_the_ways_in_order(tmp_path, monkeypatch):
    path = _installed(monkeypatch, tmp_path)
    server = _server(tmp_path)
    body = _get(server, "/ai")
    text = html.unescape(body)
    order = ["Canvas Getter has no AI and sends nothing itself.", "1. Any chatbot",
             "2. Claude app", "3. ChatGPT desktop app", "4. Coding tools"]
    assert [text.index(words) for words in order] == sorted(text.index(words) for words in order)
    for words in ("classmates' names", "class's rules", "ChatGPT, Gemini, Claude, Copilot, NotebookLM",
                  "Free ChatGPT", "Download the Claude extension", "Extensions", "Install",
                  "If that does not work", "Developer", "Edit Config", "Quit the Claude app",
                  "MCP servers", "Add server", "STDIO", "Restart", "ChatGPT plan"):
        assert words in text, words
    blocks = _blocks(body)
    assert set(blocks) == {"ai-config", "ai-entry", "ai-question", "ai-folder", "ai-prompt",
                           "ai-add", "ai-codex", "ai-program"}
    assert json.loads(blocks["ai-config"]) == {
        "mcpServers": {"canvas-getter": {"command": str(path)}}}
    assert json.loads("{" + blocks["ai-entry"] + "}") == {"canvas-getter": {"command": str(path)}}
    assert blocks["ai-add"] == f'claude mcp add --scope user canvas-getter -- "{path}"'
    assert blocks["ai-codex"] == f'codex mcp add canvas-getter -- "{path}"'
    assert blocks["ai-program"] == str(path)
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


@pytest.mark.parametrize("frozen, says", [(False, "runs from the code, not from the installed app"),
                                          (True, "was not found")])
def test_without_the_connector_the_page_says_why(tmp_path, monkeypatch, frozen, says):
    _installed(monkeypatch, tmp_path, with_connector=False)
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    server = _server(tmp_path)
    body = _get(server, "/ai")
    text = " ".join(html.unescape(body).split())
    assert text.count(says) == 3 and "Edit Config" not in body  # sections 2, 3 and 4
    assert set(_blocks(body)) == {"ai-folder", "ai-prompt"}
    assert "1. Any chatbot" in body and "/ai/download" in body
    for gone in ("canvas-getter.mcpb", "vscode:", "cursor:", "lmstudio:"):
        assert gone not in body
    _get(server, "/ai/canvas-getter.mcpb", 404)


def test_a_mac_app_still_on_the_disk_image_is_asked_to_move(tmp_path, monkeypatch):
    server = _server(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(web, "connector_path",
                        lambda: Path("/Volumes/Canvas Getter/CanvasGetter.app/x/canvas-getter-mcp"))
    body = _get(server, "/ai")
    assert "Applications folder" in body and "ai-config" not in body
    _get(server, "/ai/canvas-getter.mcpb", 404)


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
    for path in ("/ai", "/ai/download?course=DEMO-101", "/ai/canvas-getter.mcpb"):
        _get(server, path, 404)


def test_open_folder_comes_back_to_this_page(tmp_path):
    server = _server(tmp_path)
    opened: list[Path] = []
    server.open_folder = lambda folder: opened.append(folder) or True
    response = server.app.test_client().post(
        f"/{server.secret}/open-folder", data={"csrf_token": server.csrf_token, "then": "ai"})
    assert response.headers["Location"] == f"/{server.secret}/ai?folder=opened"
    assert opened == [server.storage_path]


# ------------------------------------------------------------------ the one file for a chatbot


def _course(server: web.WebServer) -> Path:
    course = server.storage_path / "DEMO-101"
    for name, text in {
        "pages/Welcome-1.md": "# Welcome\n\n<p>Read <a href='https://canvas.example/files/9?verifier=LINKKEY"
                              "&amp;wrap=1'>the handout</a></p><img alt='a map' src='x'>\n",
        "assignments/Essay-2.md": "# Essay\n\nDue: no due date\nPoints: 5.0\n\n<p>Write it.</p>\n",
        "discussions/Hello-3.md": "# Hello\n\n- **Made Up Classmate** (no date): <p>hi all</p>\n",
        "files/slides-4.pdf": "%PDF",
        "files/slides-4.pdf.md": "if a < b and c > d then PDFWORDS",
        "files/notes-5.txt": "NOTESWORDS",
        "files/deck-6.pptx": "binary",
        "submissions/Essay-mine-7.docx": "binary",
        "submissions/Essay-mine-7.docx.md": "MYOWNWORDS",
    }.items():
        path = course / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return course


def _file(server: web.WebServer, query: str) -> tuple[str, str]:
    response = server.app.test_client().get(f"/{server.secret}/ai/download?{query}")
    assert response.status_code == 200, (query, response.status_code)
    return response.get_data(as_text=True), response.headers["Content-Disposition"]


def test_the_course_file_holds_the_text_and_names_each_source(tmp_path):
    server = _server(tmp_path)
    _course(server)
    text, disposition = _file(server, "course=DEMO-101")
    assert disposition == 'attachment; filename="canvas-getter DEMO-101.txt"'
    assert text.startswith("Instructions for the AI:")
    for words in ("Answer from this file", "Name the source", "not in the file",
                  "## Source: DEMO-101/pages/Welcome-1.md",
                  "the handout (https://canvas.example/files/9?wrap=1)", "[picture: a map]",
                  "Write it.", "## Source: DEMO-101/files/slides-4.pdf",
                  "if a < b and c > d then PDFWORDS", "## Source: DEMO-101/files/notes-5.txt",
                  "NOTESWORDS", "- deck-6.pptx", "discussions and the files the student handed in"):
        assert words in text, words
    for words in ("Made Up Classmate", "MYOWNWORDS", "LINKKEY", "<p>", server.secret):
        assert words not in text, words


def test_discussions_and_own_work_are_only_there_when_ticked(tmp_path):
    server = _server(tmp_path)
    _course(server)
    text = _file(server, "course=DEMO-101&discussions=1")[0]
    assert "Made Up Classmate" in text and "hi all" in text and "MYOWNWORDS" not in text
    text = _file(server, "course=DEMO-101&mine=1")[0]
    assert "MYOWNWORDS" in text and "Made Up Classmate" not in text
    assert 'name="discussions" value="1">' in _get(server, "/ai")  # not ticked to start with


@pytest.mark.parametrize("limit, value", [("MAX_WORDS", 150), ("MAX_BYTES", 900)])
def test_a_big_course_comes_in_parts_within_the_limits(tmp_path, monkeypatch, limit, value):
    server = _server(tmp_path)
    course = _course(server)
    words = [f"wörd{n}" for n in range(400)]
    (course / "files" / "slides-4.pdf.md").write_text(
        "\n".join(" ".join(words[i:i + 8]) for i in range(0, 200, 8)) + "\n" + " ".join(words[200:]),
        encoding="utf-8")  # many short lines, then one line bigger than a part
    monkeypatch.setattr(web.ai_files, limit, value)
    response = server.app.test_client().get(
        f"/{server.secret}/ai/download?course=DEMO-101&mine=1")
    assert response.status_code == 303
    where = response.headers["Location"]
    assert where.endswith("/ai?split=DEMO-101&mine=1#ai-parts")
    page = html.unescape(_get(server, "/ai?split=DEMO-101&mine=1"))
    form = re.search(r'<div id="ai-parts".*?</form>', page, re.S).group()
    assert "/ai/download" in form
    hidden = re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form)
    assert hidden == [("course", "DEMO-101"), ("mine", "1")]
    links = [f"?{urlencode([*hidden, ('part', number)])}" for number in
             re.findall(r'<button type="submit" name="part" value="(\d+)"', form)]
    assert len(links) > 2
    parts = [_file(server, link.split("?", 1)[1]) for link in links]
    for number, (text, disposition) in enumerate(parts, start=1):
        assert f"part {number} of {len(links)}.txt" in disposition
        assert f"This is part {number} of {len(links)}." in text and "Instructions for the AI" in text
        assert len(text.encode("utf-8")) <= web.ai_files.MAX_BYTES
        assert len(text.split()) <= web.ai_files.MAX_WORDS
    together = " ".join(text for text, _ in parts)
    assert set(words) <= set(together.split()) and "MYOWNWORDS" in together
    assert "slides-4.pdf (continued)" in together
    _get(server, f"/ai/download?course=DEMO-101&mine=1&part={len(links) + 1}", 404)


def test_only_a_saved_course_can_be_downloaded(tmp_path):
    server = _server(tmp_path)
    (server.storage_path / ".hidden").mkdir()
    for course in ("", "..", ".hidden", "NOPE-1", "DEMO-101/.."):
        _get(server, f"/ai/download?course={course}", 404)


def test_file_names_are_safe_on_windows():
    name = web.ai_files.file_name('A:B*C?"<>|/\\ .', 2, 3)
    assert name == "canvas-getter A_B_C_______ part 2 of 3.txt"


# ------------------------------------------------------------------ the Claude extension


def _extension(connector: str) -> tuple[dict, str]:
    with zipfile.ZipFile(io.BytesIO(web.ai_files.extension(connector, "win32"))) as archive:
        assert sorted(archive.namelist()) == ["manifest.json", "server/index.js"]
        return (json.loads(archive.read("manifest.json")),
                archive.read("server/index.js").decode("utf-8"))


def test_the_extension_is_offered_with_this_computers_connector(tmp_path, monkeypatch):
    path = _installed(monkeypatch, tmp_path)
    server = _server(tmp_path)
    body = _get(server, "/ai")
    assert re.search(r'action="[^"]*/ai/canvas-getter\.mcpb">\s*<button type="submit">', body)
    response = server.app.test_client().get(f"/{server.secret}/ai/canvas-getter.mcpb")
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == "attachment; filename=canvas-getter.mcpb"
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        starter = archive.read("server/index.js").decode("utf-8")
        assert all(server.secret.encode() not in archive.read(n) for n in archive.namelist())
    assert f"const program = {json.dumps(str(path))};" in starter
    assert manifest["manifest_version"] == "0.3" and manifest["name"] == "canvas-getter"
    assert manifest["version"] == canvas_getter.__version__
    assert manifest["description"] and manifest["author"]["name"]
    assert manifest["compatibility"] == {"platforms": [sys.platform]}
    assert manifest["server"] == {
        "type": "node", "entry_point": "server/index.js",
        "mcp_config": {"command": "node", "args": ["${__dirname}/server/index.js"]}}


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node is not on this computer")
def test_the_extension_passes_messages_and_the_exit_code_through(tmp_path):
    starter = tmp_path / "index.js"
    starter.write_text(_extension(sys.executable)[1], encoding="utf-8")  # Python as the "connector"
    result = subprocess.run(  # with no arguments it runs the program it reads
        [NODE, str(starter)], capture_output=True, text=True, timeout=60,
        input="import sys\nprint('from stdin')\nprint('to stderr', file=sys.stderr)\nsys.exit(7)\n")
    assert (result.returncode, result.stdout.strip(), result.stderr.strip()) == (
        7, "from stdin", "to stderr")


@pytest.mark.skipif(NODE is None, reason="Node is not on this computer")
def test_the_extension_says_so_when_the_program_has_moved(tmp_path):
    gone = tmp_path / "Zoë's apps" / "canvas-getter-mcp"
    starter = tmp_path / "index.js"
    starter.write_text(_extension(str(gone))[1], encoding="utf-8")
    result = subprocess.run([NODE, str(starter)], capture_output=True, encoding="utf-8",
                            input="", timeout=60)
    assert result.returncode == 1 and result.stdout == ""
    assert str(gone) in result.stderr and "download the Claude extension again" in result.stderr


# ------------------------------------------------------------------ one-link installs


def test_the_coding_tool_links_carry_the_program(tmp_path, monkeypatch):
    path = r"C:\Users\Zoë & Jo\canvas-getter-mcp.exe"
    links = web.ai_files.install_links(path)
    assert unquote(links["vscode"].removeprefix("vscode:mcp/install?")) == json.dumps(
        {"name": "canvas-getter", "command": path}, separators=(",", ":"))
    for key, start in (("cursor", "cursor://anysphere.cursor-deeplink/mcp/install?"),
                       ("lmstudio", "lmstudio://add_mcp?")):
        assert links[key].startswith(start)
        query = parse_qs(links[key].split("?", 1)[1])
        assert query["name"] == ["canvas-getter"]
        assert json.loads(base64.b64decode(query["config"][0])) == {"command": path}
    exe = _installed(monkeypatch, tmp_path)
    body = _get(_server(tmp_path), "/ai")
    for link in web.ai_files.install_links(str(exe)).values():
        assert f'href="{html.escape(link)}"' in body
        assert not web._safe_url(link)  # Canvas pages still cannot use these schemes


# ------------------------------------------------------------------ packaging/check_connector.py


def _check(tmp_path: Path, *command: str) -> subprocess.CompletedProcess:
    env = os.environ | {"CANVAS_GETTER_HOME": str(_archive(tmp_path)),
                        "CANVAS_GETTER_CONFIG": str(tmp_path / "cfg" / "config.json"),
                        "PYTHONPATH": os.pathsep.join(
                            [str(ROOT / "code" / "backend" / "src"), os.environ.get("PYTHONPATH", "")]
                        ).rstrip(os.pathsep)}
    return subprocess.run([sys.executable, str(CHECK), *command], env=env, capture_output=True,
                          text=True, timeout=300)


def test_the_connector_check_passes_on_the_python_connector(tmp_path):
    if int(importlib.metadata.version("mcp").split(".")[0]) < 2:
        pytest.skip("the connector needs MCP 2.x")
    pytest.importorskip("pypdfium2", reason="page pictures need pypdfium2 and Pillow")
    pytest.importorskip("PIL", reason="page pictures need pypdfium2 and Pillow")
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
