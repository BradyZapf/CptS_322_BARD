"""S3-10 release fixes: one Copy button per part of a large export, and a warning on the Terms
step when the chosen courses will not fit on the disk. No Canvas, no network."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from canvas_getter import archive_folder
from canvas_getter.exporter import Exporter
from canvas_getter.models import Page
from canvas_getter.web import server as web_server
from canvas_getter.web.server import WebServer
from canvas_getter.web.setup_job import size_text
from fakes import FakeCanvas
from test_s3_10_web_wizard import _connected_and_scanned, _get, _post, lock_home, user  # noqa: F401

EXPORT_JS = Path(web_server.__file__).parent / "static" / "js" / "export.js"
SPARE = 10**9


def _page(i: int, body: str) -> Page:
    return Page(item_id=i, title=f"P{i}", course_code="X-1", body=body)


@pytest.mark.parametrize("bodies", [
    ["a" * 150] * 6,
    ["short", "line of text\n" * 100, "after"],  # one item far over the limit
    ["x" * 1000],  # no line end to cut at
])
def test_every_paste_part_fits_the_limit_and_nothing_is_lost(bodies):
    exporter = Exporter(size_limit=300)
    items = [_page(i, body) for i, body in enumerate(bodies)]
    parts = exporter.paste_parts(items)
    assert len(parts) > 1
    assert all(len(part) <= 300 for part in parts)
    for number, part in enumerate(parts, start=1):
        assert part.startswith(f"# Part {number} of {len(parts)}\n\n")
    kept = "".join(part.split("\n\n", 1)[1] for part in parts).replace("\n", "")
    assert kept == "".join(exporter.render_item(item) for item in items).replace("\n", "")


def test_a_small_selection_is_one_paste_part():
    exporter = Exporter()
    items = [_page(1, "small")]
    assert exporter.paste_parts(items) == exporter.export_parts(items)


def _big_course(tmp_path):
    """Three pages of about 150,000 characters: no two fit in one part."""
    storage = tmp_path / "Canvas Getter"
    pages = storage / "CSCI-101" / "pages"
    pages.mkdir(parents=True)
    for i in (1, 2, 3):
        (pages / f"Big-{i}.md").write_text(f"# Big {i}\n\n" + "word \n" * 25_000, encoding="utf-8")
    server = WebServer(storage)
    return server, server.app.test_client()


def test_the_parts_follow_the_ticks_and_the_download_stays_whole(tmp_path):
    server, client = _big_course(tmp_path)
    base = f"/{server.secret}/export/course/CSCI-101"
    every = client.get(f"{base}/document?as=parts").get_json()["parts"]
    assert len(every) == 3 and all(len(part) <= 200_000 for part in every)
    one = client.get(f"{base}/document?as=parts&item=CSCI-101/pages/Big-2.md").get_json()["parts"]
    assert len(one) == 1 and "# Big 2" in one[0] and "# Big 1" not in one[0]
    assert "(3 parts)" in client.get(base).get_data(as_text=True)
    download = client.get(f"{base}/document?download=1")
    assert "attachment" in download.headers["Content-Disposition"]
    text = download.get_data(as_text=True)
    assert all(f"# Big {i}" in text for i in (1, 2, 3))


# Just enough of a page for export.js to build and press its buttons.
_HARNESS = """
const script = process.argv[1], answers = JSON.parse(process.argv[2]);
const el = () => ({children: [], hidden: false, listeners: {}, _text: '',
  set textContent(t) { this._text = t; this.children = []; }, get textContent() { return this._text; },
  appendChild(c) { this.children.push(c); }, addEventListener(n, f) { this.listeners[n] = f; },
  getAttribute: () => '100', classList: {add() {}, remove() {}}, querySelectorAll: () => []});
const byId = {'export-form': el(), 'export-total': el(), 'export-status': el(),
              'copy-btn': el(), 'part-buttons': el()};
global.document = {getElementById: (id) => byId[id], createElement: el};
const copied = [], seen = [];
Object.defineProperty(global, 'navigator',
    {value: {clipboard: {writeText: async (t) => { copied.push(t); }}}});
let call = 0;
global.fetch = async () => { const parts = answers[call++]; return {ok: true, json: async () => ({parts})}; };
const later = () => new Promise((done) => setTimeout(done, 10));
const look = () => seen.push({single: !byId['copy-btn'].hidden,
  buttons: byId['part-buttons'].children.map((b) => b.textContent)});
require(script);
(async () => {
  await later(); look();
  byId['part-buttons'].children[0].listeners.click(); await later();
  const said = byId['export-status'].textContent;
  byId['export-form'].listeners.change(); await later(); look();
  byId['copy-btn'].listeners.click(); await later();
  console.log(JSON.stringify({seen, copied, said, last: byId['export-status'].textContent}));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
def test_the_page_shows_one_button_per_part_and_says_which_was_copied():
    answers = json.dumps([["AA", "BB", "CC"], ["DDDD"]])
    run = subprocess.run(["node", "-e", _HARNESS, str(EXPORT_JS), answers], check=True,
                         capture_output=True, text=True, timeout=60)
    out = json.loads(run.stdout)
    assert out["seen"] == [
        {"single": False, "buttons": [f"Copy part {i} of 3" for i in (1, 2, 3)]},
        {"single": True, "buttons": []},
    ]
    assert out["copied"] == ["AA", "DDDD"]
    assert out["said"] == "Copied part 1 of 3."
    assert out["last"] == "Copied 4 characters."


# ------------------------------------------------------------------ free disk space


def _setup(user):  # noqa: F811
    with FakeCanvas() as fc:
        return _connected_and_scanned(fc, user)


def _space(server, client, query: str = "scope=all") -> str:
    return client.get(f"/{server.secret}/setup/total?{query}").get_json()["space"]


def test_a_selection_too_big_for_the_disk_is_warned_about_but_can_be_saved(user, monkeypatch):  # noqa: F811
    server, client = _setup(user)
    need = server.setup_job.total(None).total_bytes
    assert need > 0
    monkeypatch.setattr(archive_folder, "free_space", lambda folder: need + SPARE - 1)
    warning = _space(server, client)
    assert f"need {size_text(need)} " in warning
    assert f"has {size_text(need + SPARE - 1)} free (1 GB is kept spare)" in warning
    page = _get(server, client, "setup/terms")
    assert '<p id="setup-space" class="status-reason">' in page and warning.split(".")[0] in page
    assert f'href="/{server.secret}/setup/folder">choose another folder</a>' in page
    assert _post(server, client, "setup/save", {"scope": "all"}).status_code == 303
    assert _space(server, client, "scope=chosen") == ""  # nothing ticked


@pytest.mark.parametrize("free", [None, "enough"])
def test_no_warning_when_it_fits_or_the_free_space_is_unknown(user, monkeypatch, free):  # noqa: F811
    server, client = _setup(user)
    need = server.setup_job.total(None).total_bytes
    monkeypatch.setattr(archive_folder, "free_space",
                        lambda folder: need + SPARE if free else None)
    assert _space(server, client) == ""
    assert '<p id="setup-space" class="status-reason" hidden>' in _get(server, client, "setup/terms")


def test_no_warning_without_a_size_and_at_least_for_a_partial_one(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_folder, "free_space", lambda folder: 0)
    total = web_server.canvas_getter_setup.StorageTotal(course_count=1, complete=False)
    assert web_server._space_warning(total, tmp_path) == ""
    total.total_bytes = 5_000_000
    assert "need at least 5.0 MB" in web_server._space_warning(total, tmp_path)


def test_the_terms_script_updates_the_warning_as_boxes_are_ticked():
    js = (EXPORT_JS.parent / "setup.js").read_text(encoding="utf-8")
    assert "showSpace(data.space)" in js and "spaceEl.hidden = !warning" in js


def test_files_already_saved_do_not_count_as_space_needed(user, monkeypatch):  # noqa: F811
    server, client = _setup(user)
    need = server.setup_job.total(None).total_bytes
    monkeypatch.setattr(archive_folder, "free_space", lambda folder: need + SPARE - 1)
    assert _space(server, client)
    other = server.storage_path / "FAKE-101" / "files" / "notes-1.pdf"  # a course not chosen
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"x")
    assert _space(server, client)
    saved = server.storage_path / "FAKE-202" / "files" / "notes-1.pdf"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_bytes(b"x")
    assert _space(server, client) == ""
