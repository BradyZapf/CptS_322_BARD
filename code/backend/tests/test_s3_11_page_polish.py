"""S3-11 page polish: narrow screens and contrast, quiet but useful screen reader messages,
course names, and search snippets without the saved header."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from canvas_getter.web.server import WebServer, _highlight
from fakes import FakeCanvas

WEB = Path(__file__).resolve().parents[1] / "src" / "canvas_getter" / "web"
DUE = datetime(2030, 1, 15, 23, 59, tzinfo=timezone.utc)


def _read(path: str) -> str:
    return (WEB / path).read_text(encoding="utf-8")


def _get(server: WebServer, path: str) -> str:
    resp = server.app.test_client().get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return resp.data.decode()


@pytest.fixture
def server(archive):
    with FakeCanvas() as fc:
        c1 = fc.course(1)
        hw = c1.assignment("Homework 1", due=DUE)
        notes = c1.file("notes.docx", b"not really a docx")
        c1.module("Week 1", [hw, notes])
        c1.page("Welcome", "<p>Office hours and the midterm review.</p>")
        fc.sync(archive)
    return WebServer(archive)


def _luminance(colour: str) -> float:
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_text_box_edges_have_three_to_one_contrast_in_light_and_dark():
    css = _read("static/css/style.css")
    edges = re.findall(r"--input-border: (#\w{6})", css)
    assert len(edges) == 2 and "border-color: var(--input-border)" in css
    for i, edge in enumerate(edges):
        for name in ("bg", "surface"):
            back = re.findall(rf"--{name}: (#\w{{6}})", css)[i]
            low, high = sorted((_luminance(edge), _luminance(back)))
            assert (high + 0.05) / (low + 0.05) >= 3, (edge, back)


def test_narrow_screen_rules():
    css = _read("static/css/style.css")
    assert re.search(r"\.search-form \{[^}]*min-width: 0", css)
    assert re.search(r"\.search-filters \.exact-toggle \{[^}]*flex-direction: row", css)
    assert re.search(r"\.course-card p\.muted \{ font-size: \.9rem", css)
    assert re.search(r"input, select, textarea \{[^}]*max-width: 100%", css)
    assert "nowrap" not in re.search(r"\n\.tag \{[^}]*\}", css).group(0)


def test_the_download_script_never_reloads_and_does_not_announce_every_second():
    js = _read("static/js/settings.js")
    assert "location.reload" not in js and "location.replace" not in js
    assert "removeAttribute('aria-live')" in js
    for words in ("download started", "download halfway", "download finished"):
        assert words in js
    assert '<span class="tag">optional</span>' in _read("templates/setup_settings.html")


def test_sync_progress_is_announced():
    for name in ("templates/sync.html", "templates/setup_sync.html"):
        page = _read(name)
        assert 'aria-label="Sync progress"' in re.search(r'<progress id="sync-bar".*?>.*', page)[0], name
        assert re.search(r'<p id="sync-message"[^>]*role="alert"', page), name
    js = _read("static/js/sync.js")
    assert "setAttribute('role', 'status')" in js and "announce.textContent = course" in js


def test_lost_contact_says_what_to_do():
    for name in ("settings", "sync", "setup"):
        js = _read(f"static/js/{name}.js")
        assert "may have closed. Open it again from" in js, name
        assert "Your saved files are safe" in js and "Reload to see" not in js, name


def test_the_course_page_shows_the_name_and_names_each_text_copy_link(server):
    server.sync_job = SimpleNamespace(
        outcome=SimpleNamespace(courses=[("FAKE-101", "Intro to Testing", 2, 2)], unreached=[]),
        finished_at=datetime.now(timezone.utc), state="done")
    page = _get(server, "course/FAKE-101")
    assert "<title>Intro to Testing (FAKE-101) - " in page
    assert re.search(r"<h1>Intro to Testing <span[^>]*>\(FAKE-101\)</span></h1>", page)
    assert "Not in a module" in page and "Unorganised items" not in page
    assert 'aria-label="Text copy of {{ item.title }}"' in _read("templates/_macros.html")


@pytest.mark.parametrize("query", ["Homework", "Points", "midterm"])
def test_snippets_do_not_show_the_saved_header(server, query):
    body = _get(server, f"search?q={query}&exact=1")
    assert '<ol class="search-results">' in body
    for snippet in re.findall(r'<p class="snippet">(.*?)</p>', body, re.DOTALL):
        plain = re.sub(r"</?mark>", "", snippet)
        assert not re.search(r"#|Due: |Points:|2030-01", plain), plain
    if query == "midterm":
        assert "<mark>midterm</mark>" in body


def test_a_header_cut_by_the_search_is_removed_and_the_body_stays():
    for cut in ("...15T23:59:00+00:00 Points: 10.0 Read the frost chapter.",
                "# Lab Due: no due date Points: None Read the frost chapter.",
                "Read the frost chapter. Due: 2030-01-15T23..."):
        shown = str(_highlight(cut, "frost", "Lab"))
        assert "<mark>frost</mark>" in shown
        assert "Points" not in shown and "Due:" not in shown and "#" not in shown, shown
    # without a title (a file's own words) nothing is taken out
    assert "Points: 5" in str(_highlight("Points: 5", "x"))
