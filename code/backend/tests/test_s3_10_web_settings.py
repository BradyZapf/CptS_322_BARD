"""#132: the Settings step: OCR and search by meaning (S3-12, S3-13, #130 on the page).

Each is a download (its size shown first; the page can fetch the model but cannot install the
Python extra) and a separate on/off setting. Downloading never turns OCR on; OCR is off by
default and labelled not recommended on laptops. No real model is loaded or downloaded here:
the downloads are fakes, and the status checks are replaced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from bard_web import extras
from bard_web.server import WebServer

from bard import cli, ocr, schedule, semantic, setup
from bard.sync import SyncCoursework
from bard.user import User
from fakes import TOKEN, URL, FakeCanvas, FakeEmbedder

WAIT = 30


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    return home


@pytest.fixture
def user(tmp_path) -> User:
    u = User(tmp_path / "BARD", tmp_path / "cfg" / "config.json")
    with FakeCanvas():
        assert u.connect_canvas(URL, TOKEN)
    return u


@pytest.fixture
def status(monkeypatch):
    """What this computer has, set by each test: no real model is looked for."""
    now = {"ocr": extras.NO_MODEL, "meaning": extras.NO_MODEL}
    monkeypatch.setattr(extras, "ocr_status", lambda: now["ocr"])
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
        def download(say):
            said.append(kind)
            say(f"fetching {kind}")
            return worked
        return download
    server.download_job = extras.DownloadJob({kind: make(kind) for kind in extras.KINDS})


# ------------------------------------------------------------------ what the page shows


def test_ocr_is_off_by_default_and_labelled_not_for_laptops(user, status):
    server, client = _server(user)
    page = _settings(server, client)
    assert '<strong id="ocr-now">off</strong>' in page
    assert ocr.LAPTOP_WARNING in page
    assert '<strong id="meaning-now">on</strong>' in page  # S3-13 kept: on unless turned off
    assert "Turn on" in page.split('id="ocr"', 1)[1].split("</section>", 1)[0]


def test_each_download_shows_its_size_before_downloading(user, status):
    server, client = _server(user)
    page = _settings(server, client)
    assert f"Download ({ocr.MODEL_DOWNLOAD_SIZE})" in page and ocr.MODEL_DOWNLOAD_SIZE == "about 1.7 GB"
    assert f"Download ({semantic.MODEL_DOWNLOAD_SIZE})" in page
    assert "Downloading does not turn it on." in page


def test_without_the_python_extra_the_page_explains_and_offers_no_download(user, status):
    status["ocr"] = extras.NO_EXTRA
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    page = _settings(server, client)
    ocr_part = page.split('id="ocr"', 1)[1].split("</section>", 1)[0]
    assert extras.NO_EXTRA_TEXT["ocr"].split(" (", 1)[0] in ocr_part
    assert "Download (" not in ocr_part
    assert _post(server, client, "setup/download", {"kind": "ocr"}).status_code == 409
    assert said == []


def test_a_ready_model_says_so(user, status):
    status["meaning"] = extras.READY
    server, client = _server(user)
    part = _settings(server, client).split('id="meaning"', 1)[1].split("</section>", 1)[0]
    assert "Downloaded and ready." in part and "Download (" not in part


# ------------------------------------------------------------------ downloading


def test_downloading_runs_in_the_background_and_never_turns_ocr_on(user, status):
    server, client = _server(user)
    said: list[str] = []
    _fake_downloads(server, said)
    resp = _post(server, client, "setup/download", {"kind": "ocr"})
    assert resp.status_code == 303 and resp.headers["Location"].endswith("?done=download#ocr")
    assert server.download_job.wait("ocr", WAIT)
    assert said == ["ocr"]
    assert user.load_choices().ocr is False  # installing is not turning it on (#130)
    snap = client.get(f"/{server.secret}/setup/download/status?kind=ocr").get_json()
    assert snap["state"] == "done" and snap["lines"] == ["fetching ocr"]
    page = _settings(server, client)
    assert "Download finished." in page and '<strong id="ocr-now">off</strong>' in page


def test_a_failed_download_says_it_did_not_finish(user, status):
    server, client = _server(user)
    _fake_downloads(server, [], worked=False)
    _post(server, client, "setup/download", {"kind": "meaning"})
    assert server.download_job.wait("meaning", WAIT)
    assert "The download did not finish." in _settings(server, client)


def test_a_crashing_download_ends_plainly(user, status):
    def boom(say):
        raise RuntimeError("internal detail")
    job = extras.DownloadJob({"ocr": boom, "meaning": boom})
    job.start("ocr")
    assert job.wait("ocr", WAIT)
    snap = job.snapshot("ocr")
    assert snap["state"] == "failed" and "internal detail" not in " ".join(snap["lines"])


def test_one_download_of_each_at_a_time(user):
    import threading
    gate = threading.Event()

    def slow(say):
        gate.wait(WAIT)
        return True
    job = extras.DownloadJob({"ocr": slow, "meaning": slow})
    assert job.start("ocr") is True and job.busy()
    assert job.start("ocr") is False
    gate.set()
    assert job.wait("ocr", WAIT) and not job.busy()


def test_the_page_uses_the_commands_own_download_functions(monkeypatch):
    # Wiring: the OCR download is `bard ocr download`'s function; the meaning one is semantic's.
    calls: list[str] = []
    monkeypatch.setattr(ocr, "download_and_check", lambda say: calls.append("ocr") or 0)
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
    assert extras._download_meaning(lines.append) is False
    assert extras.NO_EXTRA_TEXT["meaning"] in lines


# ------------------------------------------------------------------ on and off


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


def test_turning_search_by_meaning_off_is_used_by_web_search(user, status):
    user.storage_path.mkdir(parents=True, exist_ok=True)
    server, client = _server(user, embedder=FakeEmbedder())
    _post(server, client, "setup/feature", {"kind": "meaning", "on": "0"})
    assert user.load_choices().meaning is False
    page = client.get(f"/{server.secret}/search?q=late+policy").data.decode()
    assert "Search by meaning is turned off" in page


def test_search_by_meaning_off_is_used_by_cli_search(user, monkeypatch, capsys):
    choices = user.load_choices()
    choices.meaning = False
    user.save_choices(choices)
    monkeypatch.setattr(cli, "User", lambda: user)
    monkeypatch.setattr(semantic, "load_embedder", lambda: pytest.fail("loaded the model while off"))
    cli.main(["search", "anything"])
    assert semantic.TURNED_OFF_HINT in capsys.readouterr().out


def test_search_by_meaning_off_embeds_nothing_on_sync(tmp_path):
    class Refuses(FakeEmbedder):
        def embed_passages(self, texts):
            raise AssertionError("embedded while search by meaning is off")
    with FakeCanvas() as fc:
        fc.course(1).page("Welcome", "<p>Office hours Tuesday.</p>")
        report = SyncCoursework(fc.connection(), tmp_path / "a", embedder=Refuses(),
                                choices=setup.SyncChoices(meaning=False)).sync()
    assert report.meaning_note == semantic.TURNED_OFF_HINT


def test_cli_semantic_on_and_off(user, monkeypatch, capsys):
    monkeypatch.setattr(cli, "User", lambda: user)
    assert cli.main(["semantic", "off"]) == 0
    assert user.load_choices().meaning is False
    assert cli.main(["semantic", "status"]) == 0
    assert semantic.TURNED_OFF_HINT in capsys.readouterr().out
    assert cli.main(["semantic", "on"]) == 0 and user.load_choices().meaning is True


def test_an_old_config_has_search_by_meaning_on(user):
    config = json.loads(user.config_file.read_text())
    config["choices"] = {"courses": None, "parts": ["files"], "schedule": "off", "ocr": False}
    user.config_file.write_text(json.dumps(config))
    assert user.load_choices().meaning is True


def test_the_ocr_off_reason_points_to_the_setup_page_first():
    hint = ocr.OCR_OFF_HINT
    assert hint.index("Setup page") < hint.index("`bard ocr on`")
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
