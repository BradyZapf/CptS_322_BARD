"""#132: the Settings step: OCR and search by meaning (S3-12, S3-13, #130 on the page).

Search by meaning is always on, with no setting: its model downloads by itself once the user
has connected, and the page shows one quiet status line (ready, downloading, or failed with a
retry). OCR is explained for a student (why, when, the cost, experimental, Read more), then a
download (its size shown first) and a separate on/off setting, off by default; without its
Python packages the page says exactly what to do instead. No real model is loaded or downloaded
here: the downloads are fakes, and the status checks are replaced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from canvas_getter import cli, ocr, schedule, semantic, setup
from canvas_getter.search_index import SearchIndex
from canvas_getter.sync import SyncCoursework
from canvas_getter.user import User
from canvas_getter.web import extras
from canvas_getter.web.server import WebServer
from fakes import TOKEN, URL, FakeCanvas, FakeEmbedder

ROOT = Path(__file__).resolve().parents[3]


WAIT = 30


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def user(tmp_path) -> User:
    u = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    with FakeCanvas():
        assert u.connect_canvas(URL, TOKEN)
    return u


@pytest.fixture
def status(monkeypatch):
    """What this computer has, set by each test: no real model is looked for."""
    now = {"ocr": extras.NO_MODEL, "meaning": extras.NO_MODEL}
    monkeypatch.setattr(extras, "ocr_status", lambda saved="": now["ocr"])
    # a Python install with only the accurate engine; test_s3_12_light_ocr.py covers both
    monkeypatch.setattr(extras, "engine_offers",
                        lambda: [] if now["ocr"] == extras.NO_EXTRA else [ocr.ACCURATE])
    monkeypatch.setattr(extras, "engine_state",
                        lambda engine: "ready" if now["ocr"] == extras.READY else "needed")
    monkeypatch.setattr(extras, "meaning_status", lambda: now["meaning"])
    return now


def _server(user: User | None, host: str = "127.0.0.1", **kwargs):
    archive = user.storage_path if user else Path("unused")
    archive.mkdir(parents=True, exist_ok=True)
    server = WebServer(archive, host=host, secret="s" * 64, user=user, **kwargs)
    return server, server.app.test_client()


def _post(server, client, action: str, data: dict | None = None, **extra):
    form = {"csrf_token": server.csrf_token}
    form.update(data or {})
    return client.post(f"/{server.secret}/{action}", data=form, **extra)


def _settings(server, client, query: str = "") -> str:
    resp = client.get(f"/{server.secret}/setup/settings{query}")
    assert resp.status_code == 200
    return resp.data.decode()


def _fake_downloads(server, said: list[str], worked: bool = True) -> None:
    def make(kind):
        def download(say, progress):
            said.append(kind)
            say(f"fetching {kind}")
            return worked
        return download
    server.download_job = extras.DownloadJob({kind: make(kind) for kind in extras.KINDS})


def _ocr_part(page: str) -> str:
    return page.split('id="ocr"', 1)[1].split("</section>", 1)[0]


# ------------------------------------------------------------------ what the page shows


def test_ocr_is_off_by_default_and_labelled_not_for_laptops(user, status):
    server, client = _server(user)
    page = _settings(server, client)
    assert '<strong id="ocr-now">off</strong>' in page
    assert ocr.LAPTOP_WARNING in page
    part = _ocr_part(page)
    # #136: Off or an engine inside the page's one form, Off ticked, saved with the page's Save
    assert 'id="ocr-off" type="radio" name="ocr" value="off" checked>' in part


def test_the_ocr_section_explains_why_when_the_cost_and_that_it_is_experimental(user, status):
    server, client = _server(user)
    part = " ".join(_ocr_part(_settings(server, client)).split())
    assert "optional" in part and "Most people skip it." in part
    # why: scans and photos are invisible to search without it
    assert "scanned readings" in part and "photos of notes" in part
    assert "cannot search inside them" in part
    # when: lots of scans, a desktop or always-on computer
    assert "lots of scans" in part and "desktop or a computer that stays on" in part
    # the cost: ONE size (#132: the page said 1.7 GB on the button and 2.5 GB in the text)
    assert f"Downloads {ocr.MODEL_DOWNLOAD_SIZE} once" in " ".join(part.split())
    assert "2.5 GB" not in part and "your AI tool" not in part
    assert "20 to 45 seconds a page" in part and "laptop" in part and "can take hours" in part
    assert "Still experimental:" in part


def test_the_ocr_section_links_to_its_guide_on_github(user, status):
    import re
    server, client = _server(user)
    part = _ocr_part(_settings(server, client))
    href = re.search(r'<a href="(https://github\.com/[^"]+)"[^>]*>Read more', part).group(1)
    assert href == "https://github.com/BradyZapf/CptS_322_BARD/blob/main/docs/guide/ocr.md"
    # A moved or retitled guide breaks the link, so this test fails.
    guide = ROOT / href.split("/blob/main/", 1)[1]
    assert guide.read_text(encoding="utf-8").startswith("# Reading scanned files (OCR)\n")


def test_each_download_shows_its_size_before_downloading(user, status):
    server, client = _server(user)
    page = _settings(server, client)
    assert f"Download ({ocr.MODEL_DOWNLOAD_SIZE})" in page and ocr.MODEL_DOWNLOAD_SIZE == "about 1.7 GB"
    assert 'form="ocr-setup-accurate"' in page  # its own small form, not the page's Save
    assert "nothing is downloaded until you click" in " ".join(page.split())


_TERMINAL_WORDS = ("pip", "python", "venv", "terminal", "canvas-getter-launch", "canvas-getter ocr", "PATH",
                   "Download ZIP", "PyTorch")


@pytest.mark.parametrize("app", [True, False])
def test_where_ocr_cannot_run_it_is_one_sentence_with_read_more_and_nothing_to_click(
        user, status, monkeypatch, app):
    # #132: in the installed app (sys.frozen) OCR's packages are never there; a Python install
    # may lack them too. Either way: one plain sentence, Read more, no download, no switch, and
    # never terminal steps on the page.
    status["ocr"] = extras.NO_EXTRA
    if app:
        monkeypatch.setattr(extras.sys, "frozen", True, raising=False)
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    part = " ".join(_ocr_part(_settings(server, client)).split())
    assert extras.ocr_unavailable_text(app) in part
    if app:
        assert "not available in this version of Canvas Getter yet" in part
    assert ">Read more</a>" in part
    for word in _TERMINAL_WORDS:
        assert word not in part, word
    assert "Download (" not in part and 'name="ocr"' not in part and "<ol>" not in part
    assert _post(server, client, "setup/download", {"kind": "ocr"}).status_code == 409
    assert "ocr" not in said


def test_ocr_cannot_be_turned_on_where_it_cannot_run(user, status):
    # #132: "Turn on" in the installed app used to work, and every sync then reported pip steps.
    status["ocr"] = extras.NO_EXTRA
    server, client = _server(user)
    assert _post(server, client, "setup/feature", {"kind": "ocr", "on": "1"}).status_code == 409
    resp = _post(server, client, "setup/settings", {"part": ["files"], "every": "off", "ocr": "on"})
    assert resp.status_code == 303 and "problem=ocr-unavailable" in resp.headers["Location"]
    assert user.load_choices().ocr is False
    assert "OCR is not available in this version of Canvas Getter" in _settings(
        server, client, "?done=settings-saved&problem=ocr-unavailable")


def test_ocr_saved_as_on_where_it_cannot_run_can_still_be_turned_off(user, status):
    status["ocr"] = extras.NO_EXTRA
    choices = user.load_choices()
    choices.ocr = True
    user.save_choices(choices)
    server, client = _server(user)
    part = _ocr_part(_settings(server, client))
    assert 'name="ocr" value="on" checked' in part and "untick and save to turn it off" in part
    _post(server, client, "setup/settings", {"part": ["files"], "every": "off"})
    assert user.load_choices().ocr is False
    assert _post(server, client, "setup/feature", {"kind": "ocr", "on": "0"}).status_code == 303


def test_a_ready_ocr_model_says_so(user, status):
    status["ocr"] = extras.READY
    server, client = _server(user)
    part = _ocr_part(_settings(server, client))
    assert ">Ready.</p>" in part and "Download (" not in part


# ------------------------------------------------------------------ downloading


def test_the_download_button_is_the_opt_in_and_runs_in_the_background(user, status):
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    resp = _post(server, client, "setup/download", {"kind": "ocr"})
    assert resp.status_code == 303 and resp.headers["Location"].endswith("?done=download#ocr")
    assert server.download_job.wait("ocr", WAIT)
    assert said == ["ocr"]
    assert user.load_choices().ocr is True  # #136: the click is the opt-in
    assert ocr.saved_engine(user.config_file) == ocr.ACCURATE
    snap = client.get(f"/{server.secret}/setup/download/status?kind=ocr").get_json()
    assert snap["state"] == "done" and snap["lines"] == ["fetching ocr"]
    page = _settings(server, client)
    assert "Ready." in page and '<strong id="ocr-now">on</strong>' in page


def test_a_failed_download_says_it_did_not_finish(user, status):
    server, client = _server(user)
    _fake_downloads(server, [], worked=False)
    _post(server, client, "setup/download", {"kind": "ocr"})
    assert server.download_job.wait("ocr", WAIT)
    assert "The setup did not finish." in _ocr_part(_settings(server, client))


def test_a_crashing_download_ends_plainly(user, status):
    def boom(say, progress):
        raise RuntimeError("internal detail")
    job = extras.DownloadJob({"ocr": boom, "meaning": boom})
    job.start("ocr")
    assert job.wait("ocr", WAIT)
    snap = job.snapshot("ocr")
    assert snap["state"] == "failed" and "internal detail" not in " ".join(snap["lines"])


def test_one_download_of_each_at_a_time(user):
    import threading
    gate = threading.Event()

    def slow(say, progress):
        gate.wait(WAIT)
        return True
    job = extras.DownloadJob({"ocr": slow, "meaning": slow})
    assert job.start("ocr") is True and job.busy()
    assert job.start("ocr") is False
    gate.set()
    assert job.wait("ocr", WAIT) and not job.busy()


def test_the_page_uses_the_commands_own_download_functions(monkeypatch):
    # Wiring: the OCR download is `canvas-getter ocr download`'s function; the meaning one is semantic's.
    calls: list[str] = []
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "model_downloaded", lambda: True)
    monkeypatch.setattr(ocr, "download_and_check",
                        lambda say, again: calls.append("ocr") or 0)
    monkeypatch.setattr(semantic, "download_model", lambda: calls.append("meaning") or Path("/m"))
    job = extras.DownloadJob()
    for kind in extras.KINDS:
        job.start(kind)
        assert job.wait(kind, WAIT)
        assert job.snapshot(kind)["state"] == "done"
    assert calls == ["ocr", "meaning"]


def test_the_meaning_download_without_the_extra_says_so(monkeypatch):
    def missing():
        raise ImportError("fastembed")
    monkeypatch.setattr(semantic, "download_model", missing)
    lines: list[str] = []
    assert extras._download_meaning(lines.append, lines.append) is False
    assert extras.MEANING_MISSING_TEXT in lines


# ------------------------------------------------------------------ search by meaning: always on


def _meaning_part(page: str) -> str:
    return page.split('id="meaning"', 1)[1].split("</div>", 1)[0]


def test_setup_downloads_the_meaning_model_by_itself_once_connected(user, status):
    # Setup (any step once connected) starts the download in the background, without asking.
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    _settings(server, client)
    assert server.download_job.wait("meaning", WAIT)
    assert said == ["meaning"]
    _settings(server, client)
    client.get(f"/{server.secret}/setup/first-sync")
    assert said == ["meaning"]  # once: never again while it ran or is on disk


def test_connecting_starts_the_meaning_download(tmp_path, status):
    fresh = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    server, client = _server(fresh)
    said: list[str] = []
    _fake_downloads(server, said)
    client.get(f"/{server.secret}/setup/welcome")  # not connected yet: nothing starts
    assert said == [] and server.download_job.state["meaning"] == extras.IDLE
    with FakeCanvas():
        resp = _post(server, client, "connect", {"url": URL, "token": TOKEN})
        assert resp.status_code == 303
        assert server.download_job.wait("meaning", WAIT)
        server.setup_job.wait(WAIT)
    assert said == ["meaning"]


def test_no_download_starts_when_the_model_is_there_or_cannot_run(user, status):
    for now in (extras.READY, extras.NO_EXTRA):
        status["meaning"] = now
        server, client = _server(user)
        said: list[str] = []
        _fake_downloads(server, said)
        _settings(server, client)
        assert said == [] and server.download_job.state["meaning"] == extras.IDLE


def test_there_is_no_search_by_meaning_setting(user, status):
    server, client = _server(user)
    page = _settings(server, client)
    assert 'id="meaning-now"' not in page
    assert 'name="kind" value="meaning"' not in page.split('id="meaning"', 1)[0]
    assert "Turn off" not in page  # OCR is off, and nothing else has a switch
    assert _post(server, client, "setup/feature", {"kind": "meaning", "on": "0"}).status_code == 400
    assert not hasattr(setup.SyncChoices(), "meaning")
    with pytest.raises(SystemExit):
        cli.main(["semantic", "off"])


def test_a_ready_model_shows_one_quiet_line(user, status):
    status["meaning"] = extras.READY
    server, client = _server(user)
    part = _meaning_part(_settings(server, client))
    assert "Search by meaning: ready." in part
    assert "<button" not in part


def test_the_line_shows_the_download_running_with_its_progress(user, status):
    import threading
    gate, reported = threading.Event(), threading.Event()

    def slow(say, progress):
        progress("23 of about 67 MB")
        reported.set()
        gate.wait(WAIT)
        return True
    server, client = _server(user)
    server.download_job = extras.DownloadJob({"ocr": slow, "meaning": slow})
    try:
        server.download_job.start("meaning")
        assert reported.wait(WAIT)
        part = " ".join(_meaning_part(_settings(server, client)).split())
        assert 'data-state="running"' in _settings(server, client)
        # #132: it says what it is the moment it starts, not just "downloading its model"
        assert "Search by meaning: Canvas Getter is downloading a small helper (about 67 MB, once)" in part
        assert 'searching "late work" also finds "extension policy"' in part
        assert "23 of about 67 MB" in part
        assert "uses keyword search; the next one adds meaning" in part
        first_sync = client.get(f"/{server.secret}/setup/first-sync").data.decode()
        assert "Search by meaning: Canvas Getter is downloading" in first_sync and "js/settings.js" in first_sync
        snap = client.get(f"/{server.secret}/setup/download/status?kind=meaning").get_json()
        assert snap["progress"] == "23 of about 67 MB"
    finally:
        gate.set()
    assert server.download_job.wait("meaning", WAIT)


def test_a_failed_meaning_download_says_syncs_still_work_and_offers_a_retry(user, status):
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said, worked=False)
    _settings(server, client)
    assert server.download_job.wait("meaning", WAIT)
    part = " ".join(_meaning_part(_settings(server, client)).split())
    assert "Search by meaning: the download failed. Syncs still work" in part
    assert "search finds your exact words until it is downloaded" in part
    assert "fetching meaning" in part  # what went wrong, in its own words
    assert "Retry download (about 67 MB)" in part
    assert said == ["meaning"]  # a failure is not retried by itself, only by the button
    resp = _post(server, client, "setup/download", {"kind": "meaning"})
    assert resp.status_code == 303
    assert server.download_job.wait("meaning", WAIT)
    assert said == ["meaning", "meaning"]


def test_the_real_meaning_download_reports_progress_and_a_failure_plainly(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(tmp_path / "m"))
    progress: list[str] = []
    lines: list[str] = []

    def slow_then_fail():
        (tmp_path / "m").mkdir()
        (tmp_path / "m" / "part").write_bytes(b"x" * 23_000_000)
        import time
        time.sleep(0.3)
        raise ConnectionError("internal detail")
    monkeypatch.setattr(semantic, "download_model", slow_then_fail)
    assert extras._download_meaning(lines.append, progress.append, every=0.05) is False
    assert "23 of about 67 MB" in progress
    # #132: plain words and what to click, no exception names
    assert lines[-1] == ("The download stopped. Check the internet connection, then click Retry "
                         "download; syncs and search for your exact words work meanwhile.")
    assert "ConnectionError" not in " ".join(lines) and "internal detail" not in " ".join(lines)


def test_sync_uses_search_by_meaning_with_no_setting(tmp_path):
    # The sync embeds whenever the model is there: nothing to turn on, and SyncChoices has no
    # switch for it.
    with FakeCanvas() as fc:
        fc.course(1).page("Welcome", "<p>Office hours Tuesday.</p>")
        archive = tmp_path / "a"
        report = SyncCoursework(fc.connection(), archive, embedder=FakeEmbedder(),
                                choices=setup.SyncChoices()).sync()
    assert report.meaning_note.startswith("Search by meaning: embedded 1 new or changed items")
    from canvas_getter.semantic import VectorIndex
    assert VectorIndex(archive / "index.db").passage_count() > 0


def test_an_old_meaning_off_setting_is_ignored(user, tmp_path):
    # 132c saved "meaning": false for anyone who turned it off; it means nothing now.
    config = json.loads(user.config_file.read_text())
    config["choices"] = {"courses": None, "parts": ["pages"], "schedule": "off", "ocr": False,
                         "meaning": False}
    user.config_file.write_text(json.dumps(config))
    choices = user.load_choices()
    assert choices.parts == {"pages"}
    user.save_choices(choices)
    assert "meaning" not in json.loads(user.config_file.read_text())["choices"]
    with FakeCanvas() as fc:
        fc.course(1).page("Welcome", "<p>Office hours Tuesday.</p>")
        archive = tmp_path / "old"
        SyncCoursework(fc.connection(), archive, embedder=FakeEmbedder(), choices=choices).sync()
    assert SearchIndex(archive / "index.db", embedder=FakeEmbedder()).search("office hours")


def test_web_and_cli_search_use_meaning_with_no_setting(user, status, monkeypatch, capsys):
    user.storage_path.mkdir(parents=True, exist_ok=True)
    server, client = _server(user, embedder=FakeEmbedder())
    page = client.get(f"/{server.secret}/search?q=late+policy").data.decode()
    assert "turned off" not in page
    monkeypatch.setattr(cli, "User", lambda: user)
    monkeypatch.setattr(cli, "SearchIndex", lambda path: SearchIndex(path, embedder=FakeEmbedder()))
    cli.main(["search", "anything"])
    assert "turned off" not in capsys.readouterr().out


def test_turning_ocr_on_and_off_saves_the_setting_and_keeps_the_rest(user, status):
    user.save_choices(setup.SyncChoices(courses=[1001], parts={"files"}, schedule="weekly"))
    server, client = _server(user)
    resp = _post(server, client, "setup/feature", {"kind": "ocr", "on": "1"})
    assert resp.headers["Location"].endswith("?done=ocr-on#ocr")
    choices = user.load_choices()
    assert choices.ocr is True and (choices.courses, choices.parts, choices.schedule) == (
        [1001], {"files"}, "weekly")
    page = _settings(server, client, "?done=ocr-on")
    assert '<strong id="ocr-now">on</strong>' in page and "not recommended on laptops" in page
    assert "It is on, but it cannot run until it is downloaded." in page
    _post(server, client, "setup/feature", {"kind": "ocr", "on": "0"})
    assert user.load_choices().ocr is False


def test_the_ocr_off_reason_points_to_the_setup_page_first():
    hint = ocr.OCR_OFF_HINT
    assert hint.index("Setup page") < hint.index("`canvas-getter ocr on`")
    assert "Settings" in hint and ocr.LAPTOP_WARNING in hint


# ------------------------------------------------------------------ safe


@pytest.mark.parametrize("action, data", [("setup/download", {"kind": "ocr"}),
                                          ("setup/feature", {"kind": "ocr", "on": "1"})])
def test_settings_actions_need_the_csrf_token_and_this_site(user, status, action, data):
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    assert client.post(f"/{server.secret}/{action}", data=data).status_code == 403
    assert _post(server, client, action, data, headers={"Origin": "https://evil.example"}).status_code == 403
    assert said == [] and user.load_choices().ocr is False


def test_an_unknown_kind_is_refused(user, status):
    server, client = _server(user)
    assert _post(server, client, "setup/download", {"kind": "torch"}).status_code == 400
    assert _post(server, client, "setup/feature", {"kind": "torch", "on": "1"}).status_code == 400
    assert client.get(f"/{server.secret}/setup/download/status?kind=x").status_code == 400


def test_the_public_demo_has_no_settings_actions(tmp_path):
    server, client = _server(None, host="0.0.0.0")
    assert server.download_job is None
    for action in ("setup/download", "setup/feature"):
        assert _post(server, client, action, {"kind": "ocr", "on": "1"}).status_code == 404
    assert client.get(f"/{server.secret}/setup/download/status?kind=ocr").status_code == 404


def test_the_settings_script_writes_text_never_html(user):
    server, client = _server(user)
    js = client.get(f"/{server.secret}/static/js/settings.js").get_data(as_text=True)
    assert "textContent" in js
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in js


def test_status_checks_look_on_disk_only(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: False)
    assert extras.ocr_status() == extras.NO_EXTRA
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "model_downloaded", lambda: False)
    assert extras.ocr_status() == extras.NO_MODEL
    monkeypatch.setattr(ocr, "model_downloaded", lambda: True)
    assert extras.ocr_status() == extras.READY
    monkeypatch.setattr(semantic, "load_embedder", lambda: (None, "off"))
    assert extras.meaning_status() in (extras.NO_EXTRA, extras.NO_MODEL)
