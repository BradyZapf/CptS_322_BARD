"""S3-11 Web page easier to read and get around (NFR-05, FR-04, FR-05, FR-06).
Spec: specs/features/S3-11-web-ui-improvements/
Gherkin: features/browsing_the_archive_on_the_web_page.feature

The archives here are written by a real sync against the hand-written FakeCanvas, so the page is
tested on the layout the sync really writes, not a hand-built imitation of it. Tests check what
is on the page (text, links, escaping), not only the status code.
"""

from __future__ import annotations

import html
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote

import pytest

from canvas_getter import __version__
from canvas_getter.models import SCANNED_REASON, CourseFile, Page
from canvas_getter.names import FEEDBACK_EMAIL
from canvas_getter.search_index import SearchIndex
from canvas_getter.user import User
from canvas_getter.web import browse
from canvas_getter.web.server import CONTENT_SECURITY_POLICY, WebServer
from fakes import FIRST_SEEN, FakeCanvas, scanned_pdf, text_pdf

DUE = datetime(2030, 1, 15, 23, 59, tzinfo=timezone.utc)
LOCAL_FORMAT = "%a %b %d %Y, %H:%M"


def _client(archive: Path):
    server = WebServer(archive)
    return server, server.app.test_client()


def _get(server: WebServer, client, path: str) -> str:
    resp = client.get(f"/{server.secret}/{path}")
    assert resp.status_code == 200, (path, resp.status_code)
    return resp.data.decode()


def _without_own_script(server: WebServer, body: str) -> str:
    """The page with its one script, the loading indicator, removed (exactly once), so a check
    for "<script" still catches any other script tag."""
    own = f'<script src="/{server.secret}/static/js/loading.js" defer></script>'
    assert body.count(own) == 1
    return body.replace(own, "")


def _local(when: datetime) -> str:
    """The date as the computer's own timezone shows it, worked out here, not by the page."""
    return when.astimezone().strftime(LOCAL_FORMAT)


def _seen_an_hour_earlier(archive: Path) -> None:
    """Pretend the sync so far happened an hour ago (its first-seen times move back)."""
    db = sqlite3.connect(archive / "index.db")
    with db:
        for key, seen_at in db.execute("select key, seen_at from first_seen").fetchall():
            earlier = datetime.fromisoformat(seen_at) - timedelta(hours=1)
            db.execute("update first_seen set seen_at = ? where key = ?", (earlier.isoformat(), key))
    db.close()


@pytest.fixture
def synced(archive):
    """Two synced courses. FAKE-101: a module with an assignment, a readable PDF, a file Canvas
    refused (403) and a SubHeader; a scanned PDF; an announcement. FAKE-202: one page."""
    with FakeCanvas() as fc:
        c1 = fc.course(1)
        hw = c1.assignment("Homework 1", due=DUE)
        notes = c1.file("notes.pdf", text_pdf("Lecture notes about recursion"))
        refused = c1.file("answers.pdf", listed=False)
        c1.file("scan.pdf", scanned_pdf())
        c1.module("Week 1", ["Read first", hw, notes, refused])
        c1.announcement("Exam moved", "<p>The midterm is on Friday.</p>")
        fc.fail(403, f"/files/{refused.file_id}/download")
        c2 = fc.course(2)
        c2.page("Welcome", "<p>Office hours and the midterm review.</p>")
        fc.sync(archive)
    return archive


# ------------------------------------------------------------------ R1 shared layout


def test_every_page_has_the_shared_header_breadcrumb_and_landmarks(synced):
    server, client = _client(synced)
    base = f"/{server.secret}"
    for path in ("", "course/FAKE-101", "due", "coverage", "search?q=midterm",
                 "export/course/FAKE-101"):
        body = _get(server, client, path)
        assert '<a class="skip-link" href="#main">' in body, path
        assert '<header class="site-header">' in body and '<main id="main"' in body, path
        assert '<nav class="site-nav" aria-label="Main">' in body, path
        for href, label in (("/", "Courses"), ("/due", "Due next"), ("/coverage", "Coverage"),
                            ("/search", "Search")):
            assert f'<a href="{base}{href}"' in body and f">{label}</a>" in body, (path, label)
        assert f'action="{base}/search"' in body, path
        assert f'<link rel="stylesheet" href="{base}/static/css/style.css">' in body, path
        assert "<style" not in body, path  # the CSP blocks inline style; the stylesheet is a file
    course = _get(server, client, "course/FAKE-101")
    crumbs = re.search(r'<nav class="breadcrumb" aria-label="Breadcrumb">(.*?)</nav>', course, re.S)
    assert crumbs, "no breadcrumb on the course page"
    assert f'<a href="{base}/">Courses</a>' in crumbs.group(1)
    assert '<span aria-current="page">FAKE-101</span>' in crumbs.group(1)


def test_the_current_section_is_marked_in_the_header(synced):
    server, client = _client(synced)
    base = f"/{server.secret}"
    assert f'<a href="{base}/due" aria-current="page">' in _get(server, client, "due")
    assert f'<a href="{base}/" aria-current="page">' in _get(server, client, "")
    assert f'<a href="{base}/due" aria-current="page">' not in _get(server, client, "")


def test_the_stylesheet_is_served_locally_with_light_dark_and_phone_layouts(synced):
    server, client = _client(synced)
    resp = client.get(f"/{server.secret}/static/css/style.css")
    assert resp.status_code == 200
    assert resp.mimetype == "text/css"
    css = resp.data.decode()
    assert "@media (prefers-color-scheme: dark)" in css
    assert "@media (max-width:" in css
    assert ":focus-visible" in css
    assert resp.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY


def test_static_files_are_refused_without_the_secret(synced):
    server, client = _client(synced)
    assert client.get("/static/css/style.css").status_code == 403
    assert client.get("/wrong-secret/static/css/style.css").status_code == 403
    assert client.get(f"/{server.secret}/static/js/export.js").status_code == 200


def test_the_export_page_loads_its_script_from_the_static_folder(synced):
    server, client = _client(synced)
    body = _get(server, client, "export/course/FAKE-101")
    src = re.search(r'<script src="([^"]+)"></script>', body).group(1)
    assert src == f"/{server.secret}/static/js/export.js"
    resp = client.get(src)
    assert resp.mimetype in ("application/javascript", "text/javascript")
    assert "getElementById('export-form')" in resp.data.decode()


def test_every_template_and_static_file_is_packaged():
    # The Docker image runs `pip install .`, which ships non-Python files only when
    # pyproject.toml lists them. A template left out would break the deployed page.
    import tomllib

    root = Path(__file__).resolve().parents[3]
    package_dir = root / "code" / "backend" / "src" / "canvas_getter" / "web"
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["canvas_getter.web"]
    packaged = {p for pattern in patterns for p in package_dir.glob(pattern)}
    on_disk = {p for folder in ("templates", "static") for p in (package_dir / folder).rglob("*")
               if p.is_file()}
    assert on_disk, "no templates or static files found"
    assert on_disk <= packaged, sorted(str(p.relative_to(package_dir)) for p in on_disk - packaged)


def test_nothing_is_loaded_from_another_site(synced):
    # Mission rule 2: no CDN fonts or scripts. Every src/href is the page's own.
    server, client = _client(synced)
    pages = [_get(server, client, p) for p in ("", "course/FAKE-101", "due", "coverage",
                                                "search?q=midterm")]
    pages.append(client.get(f"/{server.secret}/static/css/style.css").data.decode())
    # The one outside address: the footer's link to newer versions, which is only followed on a click.
    releases = ('<a href="https://github.com/BradyZapf/CptS_322_BARD/releases" target="_blank" '
                'rel="noopener noreferrer">')
    assert all(page.count(releases) == 1 for page in pages[:-1])
    for text in (page.replace(releases, "<a>") for page in pages):
        assert "http://" not in text and "https://" not in text and "//fonts" not in text
        assert "@import" not in text


def test_every_form_control_has_a_label(synced):
    server, client = _client(synced)
    for path in ("", "search?q=midterm"):
        body = _get(server, client, path)
        ids = re.findall(r'<(?:input|select)[^>]*\bid="([^"]+)"', body)
        controls = re.findall(r"<(?:input|select)\b", body)
        assert len(ids) == len(controls), f"a control without an id on {path!r}"
        for control_id in ids:
            assert f'<label class="visually-hidden" for="{control_id}">' in body or \
                   f'for="{control_id}"' in body, (path, control_id)


# ------------------------------------------------------------------ R2 course list


def test_course_list_shows_code_item_count_and_last_sync(synced):
    # Gherkin scenario 1 (the course name is not saved by the sync: plan.md, Known limits).
    newest = datetime(2026, 11, 30, 18, 5, tzinfo=timezone.utc)
    # grades.md (#148) is not an item, so it does not date a course
    md_files = [p for p in synced.rglob("*.md") if p.parent.name != "files" and p.name != "grades.md"]
    for path in md_files:
        os.utime(path, (newest.timestamp() - 60, newest.timestamp() - 60))
    one = next(p for p in md_files if "FAKE-101" in p.parts)
    os.utime(one, (newest.timestamp(), newest.timestamp()))

    server, client = _client(synced)
    body = _get(server, client, "")

    cards = dict(re.findall(r'<li class="course-card">\s*<h2><a href="[^"]+">([^<]+)</a></h2>(.*?)</li>',
                            body, re.S))
    assert set(cards) == {"FAKE-101", "FAKE-202"}
    # FAKE-101: assignment, announcement, notes.pdf, scan.pdf. A module is not an item, and the
    # refused file was not saved.
    assert re.search(r"\b4 items\b", cards["FAKE-101"])
    assert re.search(r"\b1 item\b", cards["FAKE-202"])
    assert f"Last synced: {_local(newest)}" in cards["FAKE-101"]
    assert "Last synced: " in cards["FAKE-202"] and "unknown" not in cards["FAKE-202"]


def test_a_course_with_nothing_the_sync_rewrites_says_last_sync_unknown(archive):
    # Honest reporting: "unknown" is not a made-up date.
    (archive / "OLD-1" / "files").mkdir(parents=True)
    (archive / "OLD-1" / "files" / "slides-3.pdf").write_bytes(b"%PDF-1.4")
    server, client = _client(archive)
    assert "Last synced: unknown" in _get(server, client, "")


def test_a_course_with_only_files_shows_one_last_synced_time_on_all_three_pages(archive):
    (archive / "OLD-1" / "files").mkdir(parents=True)
    (archive / "OLD-1" / "files" / "slides-3.pdf").write_bytes(b"%PDF-1.4")
    when = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)
    with sqlite3.connect(archive / "index.db") as db:
        db.execute("create table if not exists first_seen (key text primary key, seen_at text not null)")
        db.execute("insert into first_seen values (?, ?)", ("OLD-1/CourseFile/3", when.isoformat()))
    server, client = _client(archive)
    assert f"Last synced: {_local(when)}" in _get(server, client, "")
    assert f"Last synced: {_local(when)}" in _get(server, client, "course/OLD-1")
    coverage = _get(server, client, "coverage")
    assert _local(when) in coverage and "unknown" not in coverage


def test_hidden_folders_are_not_courses(synced):
    (synced / ".cache").mkdir()
    server, client = _client(synced)
    body = _get(server, client, "")
    assert ".cache" not in body
    assert client.get(f"/{server.secret}/course/.cache").status_code == 404


def test_new_since_last_sync_marks_only_the_items_the_last_sync_added(archive):
    with FakeCanvas() as fc:
        c1 = fc.course(1)
        c1.page("Old page")
        fc.sync(archive)
        _seen_an_hour_earlier(archive)
        c1.page("Brand new page")
        fc.sync(archive)

    server, client = _client(archive)
    assert "1 new since last sync" in _get(server, client, "")
    rows = re.findall(r"<li[^>]*>(.*?)</li>", _get(server, client, "course/FAKE-101"), re.S)
    new_rows = [r for r in rows if "badge-new" in r]
    assert len(new_rows) == 1 and "Brand new page" in new_rows[0]
    assert any("Old page" in r and "badge-new" not in r for r in rows)


def test_nothing_is_new_after_a_sync_that_added_nothing(archive):
    with FakeCanvas() as fc:
        fc.course(1).page("Old page")
        fc.sync(archive)
        _seen_an_hour_earlier(archive)
        fc.sync(archive)
    server, client = _client(archive)
    assert "new since last sync" not in _get(server, client, "")
    assert "badge-new" not in _get(server, client, "course/FAKE-101")


def test_empty_archive_still_says_nothing_downloaded(archive):
    server, client = _client(archive)
    body = _get(server, client, "")
    assert "nothing downloaded yet" in body
    assert "python -m canvas_getter sync" in body


# ------------------------------------------------------------------ R3 course view


def _row(body: str, text: str) -> str:
    """The list row that contains `text`."""
    for row in re.findall(r"<li[^>]*>(.*?)</li>", body, re.S):
        if text in row:
            return row
    raise AssertionError(f"no row with {text!r}")


def test_each_item_shows_its_type_and_the_assignment_its_local_due_date(synced):
    # Gherkin scenario 2, first half.
    server, client = _client(synced)
    body = _get(server, client, "course/FAKE-101")
    assert '<span class="tag">Assignment</span>' in _row(body, "Homework 1")
    assert f"Due {_local(DUE)}" in _row(body, "Homework 1")
    assert '<span class="tag">File</span>' in _row(body, "notes")
    assert '<span class="tag">Announcement</span>' in _row(body, "Exam moved")
    assert DUE.isoformat() not in body  # the local date, never the raw UTC timestamp


def test_a_refused_file_shows_its_status_and_reason(synced):
    # Gherkin scenario 2, second half: the module lists it, the archive does not have it.
    server, client = _client(synced)
    row = _row(_get(server, client, "course/FAKE-101"), "answers")
    assert f'<span class="tag status">{browse.NOT_IN_ARCHIVE}</span>' in row
    assert browse.NOT_IN_ARCHIVE_REASON in row
    assert "/file/" not in row  # nothing to open


def test_an_unreadable_file_shows_the_reason_the_sync_gave(synced):
    server, client = _client(synced)
    row = _row(_get(server, client, "course/FAKE-101"), "scan")
    assert '<span class="tag">scan</span>' in row  # gray, and no repeated sentence
    assert SCANNED_REASON not in row and "tag status" not in row


@pytest.fixture
def pdf_reads(monkeypatch):
    """Count how often the page reads a PDF or Word file to check it, with a fresh cache."""
    monkeypatch.setattr(browse, "_STATUS_CACHE", {})
    calls: list[str] = []
    original = CourseFile.check_still_readable

    def counting(self, path):
        calls.append(Path(path).name)
        return original(self, path)

    monkeypatch.setattr(CourseFile, "check_still_readable", counting)
    return calls


def test_the_course_list_due_and_item_pages_never_read_a_pdf(synced, pdf_reads):
    # They show no file status, so reading every PDF there only made them slow.
    server, client = _client(synced)
    path = next((synced / "FAKE-101" / "assignments").glob("*.md")).relative_to(synced).as_posix()
    for page in ("", "due", f"item/{path}"):
        _get(server, client, page)
    assert pdf_reads == []


def test_a_file_is_read_once_then_remembered_until_it_changes(synced, pdf_reads):
    server, client = _client(synced)
    first = _get(server, client, "course/FAKE-101")
    assert len(pdf_reads) == 1 and pdf_reads[0].startswith("scan")  # the PDF with no text copy
    second = _get(server, client, "course/FAKE-101")
    _get(server, client, "coverage")
    assert len(pdf_reads) == 1  # remembered, and still shown the same
    assert ">scan</span>" in _row(first, "scan") and ">scan</span>" in _row(second, "scan")

    scan = next((synced / "FAKE-101" / "files").glob("scan-*.pdf"))
    later = scan.stat().st_mtime + 60
    os.utime(scan, (later, later))  # re-downloaded: read it again
    _get(server, client, "course/FAKE-101")
    assert len(pdf_reads) == 2


def test_a_text_copy_that_appears_later_clears_the_status(synced, pdf_reads):
    server, client = _client(synced)
    assert ">scan</span>" in _row(_get(server, client, "course/FAKE-101"), "scan")
    scan = next((synced / "FAKE-101" / "files").glob("scan-*.pdf"))
    scan.with_name(scan.name + ".md").write_text("Now readable.", encoding="utf-8")
    assert ">scan</span>" not in _row(_get(server, client, "course/FAKE-101"), "scan")


def test_a_pdf_links_to_both_the_original_and_its_text_copy(synced):
    server, client = _client(synced)
    row = _row(_get(server, client, "course/FAKE-101"), "notes")
    original = re.search(r'href="([^"]*/file/FAKE-101/files/notes-\d+\.pdf)"', row)
    copy = re.search(r'href="([^"]*/item/FAKE-101/files/notes-\d+\.pdf\.md)"', row)
    assert original and copy, row
    assert client.get(original.group(1)).status_code == 200
    assert "Lecture notes about recursion" in client.get(copy.group(1)).data.decode()


def test_the_text_copy_is_not_listed_as_a_second_item(synced):
    server, client = _client(synced)
    body = _get(server, client, "course/FAKE-101")
    assert not re.search(r">notes-\d+\.pdf\.md<", body)


def test_a_discussion_shows_its_type_and_local_posted_date(archive):
    with FakeCanvas() as fc:
        fc.course(1).discussion("Week 1 intros")
        fc.sync(archive)
    server, client = _client(archive)
    row = _row(_get(server, client, "course/FAKE-101"), "Week 1 intros")
    assert '<span class="tag">Discussion</span>' in row
    assert f"Posted {_local(FIRST_SEEN)}" in row
    path = next((archive / "FAKE-101" / "discussions").glob("*.md")).relative_to(archive).as_posix()
    assert f"Posted {_local(FIRST_SEEN)}" in _get(server, client, f"item/{path}")


def test_a_corrupt_first_seen_value_is_skipped_not_fatal(archive):
    with FakeCanvas() as fc:
        fc.course(1).page("Kept")
        fc.sync(archive)
    db = sqlite3.connect(archive / "index.db")
    with db:
        db.execute("insert into first_seen (key, seen_at) values ('FAKE-101/Page/999', 'garbage')")
    db.close()
    assert "FAKE-101/Page/999" not in browse.first_seen_times(archive)
    server, client = _client(archive)
    assert "Kept" in _get(server, client, "course/FAKE-101")


def test_modules_are_collapsible_and_long_courses_start_collapsed(archive):
    with FakeCanvas() as fc:
        c1 = fc.course(1)
        c1.module("Week 1", [c1.page("One")])
        c2 = fc.course(2)
        for week in range(1, 8):
            c2.module(f"Week {week}", [c2.page(f"Page {week}")])
        fc.sync(archive)
    server, client = _client(archive)
    short = _get(server, client, "course/FAKE-101")
    long = _get(server, client, "course/FAKE-202")
    assert re.search(r'<details class="module" id="module-1" open>', short)
    assert len(re.findall(r'<details class="module"', long)) == 7
    assert not re.search(r'<details class="module"[^>]*\bopen>', long)


def test_a_title_with_markup_is_shown_once_escaped(archive):
    with FakeCanvas() as fc:
        fc.course(1).page("Q&A <b>session</b>")
        fc.sync(archive)
    server, client = _client(archive)
    body = _get(server, client, "course/FAKE-101")
    assert "Q&amp;A &lt;b&gt;session&lt;/b&gt;" in body
    assert "&amp;amp;" not in body and "<b>session" not in body


# ------------------------------------------------------------------ R4 item view


def test_an_assignment_shows_its_type_due_date_and_module_in_the_breadcrumb(synced):
    server, client = _client(synced)
    path = next((synced / "FAKE-101" / "assignments").glob("*.md")).relative_to(synced).as_posix()
    body = _get(server, client, f"item/{path}")
    assert '<span class="tag">Assignment</span>' in body
    assert f"Due {_local(DUE)}" in body
    assert "First saved by Canvas Getter" in body
    crumbs = re.search(r'aria-label="Breadcrumb">(.*?)</nav>', body, re.S).group(1)
    assert [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<li>(.*?)</li>", crumbs, re.S)] \
        == ["Courses", "FAKE-101", "Week 1", "Homework 1"]
    assert "#module-1" in crumbs


def test_a_text_copy_links_back_to_its_original(synced):
    server, client = _client(synced)
    copy = next((synced / "FAKE-101" / "files").glob("notes-*.pdf.md")).relative_to(synced).as_posix()
    body = _get(server, client, f"item/{copy}")
    assert re.search(r'href="[^"]*/file/FAKE-101/files/notes-\d+\.pdf">Open the original', body)
    assert "This page is its text copy." in body


def test_opening_an_original_as_an_item_sends_you_to_the_file(synced):
    server, client = _client(synced)
    scan = next((synced / "FAKE-101" / "files").glob("scan-*.pdf")).relative_to(synced).as_posix()
    resp = client.get(f"/{server.secret}/item/{scan}")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"/{server.secret}/file/{scan}")


def test_the_item_page_still_strips_script(synced):
    path = synced / "FAKE-202" / "pages" / "Evil-99.md"
    path.write_text("# Evil\n\n<p onclick=\"x()\">Hi</p><script>alert(1)</script>\n", encoding="utf-8")
    server, client = _client(synced)
    body = _without_own_script(server, _get(server, client, "item/FAKE-202/pages/Evil-99.md"))
    assert "<script" not in body and "onclick" not in body and "Hi" in body


# ------------------------------------------------------------------ R5 due next


def test_due_next_lists_the_same_assignments_as_the_due_command(archive):
    now = datetime.now(timezone.utc)
    soon, later = now + timedelta(days=2), now + timedelta(days=9)
    with FakeCanvas() as fc:
        c1 = fc.course(1)
        c1.assignment("Later essay", due=later)
        c1.assignment("Already past", due=now - timedelta(days=1))
        c1.assignment("No date")
        fc.course(2).assignment("Soon quiz", due=soon)
        fc.sync(archive)

    server, client = _client(archive)
    body = _get(server, client, "due")
    rows = re.findall(r"<tr>\s*<td>(.*?)</td>\s*<td><a[^>]*>(.*?)</a></td>\s*<td><a[^>]*>(.*?)</a></td>",
                      body, re.S)
    expected = [(a.course_code, a.title) for a in User(archive).list_upcoming_work(now)]
    assert [(course, title) for _, course, title in rows] == expected
    assert expected == [("FAKE-202", "Soon quiz"), ("FAKE-101", "Later essay")]
    assert rows[0][0].startswith(_local(soon))  # then the timezone's name
    assert "Already past" not in body and "No date" not in body


def test_due_next_with_nothing_upcoming_says_so(archive):
    server, client = _client(archive)
    assert "Nothing in your archive is due after now." in _get(server, client, "due")


# ------------------------------------------------------------------ R6 coverage


def test_coverage_counts_saved_items_and_lists_what_is_missing_or_unreadable(synced):
    server, client = _client(synced)
    body = _get(server, client, "coverage")
    row = re.search(r'<th scope="row"><a[^>]*>FAKE-101</a></th>(.*?)</tr>', body, re.S).group(1)
    cells = re.findall(r"<td>(.*?)</td>", row)
    # Assignment, Page, Announcement, Discussion, File, Your submission, Text copies, Last synced
    assert cells[:7] == ["1", "0", "1", "0", "2", "0", "1"]
    problems = body.split("Not readable or not saved", 1)[1]
    assert "answers" in problems and browse.NOT_IN_ARCHIVE in problems
    assert "FAKE-101: 1 scanned file<" in problems and ">scan</span>" in _row(problems, "scan-")
    assert "report printed after" in body  # says plainly what it cannot know


# ------------------------------------------------------------------ R7 search


def _seed(archive: Path, code: str, item_id: int, title: str, body: str, kind: str = "pages") -> None:
    rel = f"{code}/{kind}/{title}-{item_id}.md"
    (archive / rel).parent.mkdir(parents=True, exist_ok=True)
    (archive / rel).write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    SearchIndex(archive / "index.db").add_item(
        Page(item_id=item_id, title=title, course_code=code, local_path=rel, body=body))


def test_search_highlights_the_word_and_counts_results(synced):
    # Gherkin scenario 3, first half.
    server, client = _client(synced)
    body = _get(server, client, "search?q=midterm")
    assert "<mark>midterm</mark>" in body
    assert '<p class="result-count" role="status">2 results</p>' in body


def test_search_can_be_filtered_by_course(synced):
    # Gherkin scenario 3, second half.
    server, client = _client(synced)
    body = _get(server, client, "search?q=midterm&course=FAKE-202")
    assert "1 result<" in body
    assert "FAKE-202 / Welcome" in body and "Exam moved" not in body
    assert '<option value="FAKE-202" selected>' in body


def test_search_can_be_filtered_by_type(synced):
    server, client = _client(synced)
    body = _get(server, client, "search?q=midterm&type=announcement")
    assert "Exam moved" in body and "Welcome" not in body
    assert '<span class="tag">Announcement</span>' in body


def test_a_filter_that_removes_every_result_says_so(synced):
    server, client = _client(synced)
    body = _get(server, client, "search?q=midterm&type=discussion")
    assert "Nothing matches with these filters." in body
    assert '<ol class="search-results">' not in body


def test_an_unknown_course_filter_is_ignored_not_trusted(synced):
    server, client = _client(synced)
    body = _without_own_script(server, _get(server, client, "search?q=midterm&course=%3Cscript%3E"))
    assert "2 results" in body and "<script" not in body


def test_highlighting_never_lets_html_through(archive):
    # S2-09: snippets stay escaped. Searching for "script" must mark the word, not make a tag.
    # Real tags are taken out of the snippet (#101), the script's contents with them.
    _seed(archive, "SEC-1", 1, "Trap", "Watch <script>alert(1)</script> and <b>bold</b> script here")
    server, client = _client(archive)
    body = _without_own_script(server, _get(server, client, "search?q=script"))
    assert "<script" not in body and "<b>bold" not in body and "alert(1)" not in body
    assert "Watch and bold <mark>script</mark> here" in body


def test_an_escaped_tag_in_a_snippet_is_shown_as_text_never_run(archive):
    # Canvas HTML that writes "<script>" as text (&lt;script&gt;) shows those characters,
    # escaped once by the template, so turning entities back into characters lets no tag in.
    _seed(archive, "SEC-1", 3, "Lesson", "<p>Never write &lt;script&gt;alert(1)&lt;/script&gt; in a page.</p>")
    server, client = _client(archive)
    body = _without_own_script(server, _get(server, client, "search?q=script"))
    assert "<script" not in body
    assert "Never write &lt;<mark>script</mark>&gt;alert(1)&lt;/<mark>script</mark>&gt; in a page." in body
    assert "&amp;lt;" not in body


def test_a_query_word_inside_an_html_entity_is_not_highlighted(archive):
    _seed(archive, "SEC-1", 2, "Amp", "Fish & chips amp")
    server, client = _client(archive)
    body = _get(server, client, "search?q=amp")
    assert "&amp; chips <mark>amp</mark>" in body
    assert "&<mark>amp</mark>;" not in body


def test_a_snippet_shows_the_text_of_an_html_body_not_its_tags(archive):
    # #101: Canvas bodies are saved as HTML, so the snippet showed "&lt;p&gt;" and "&#x27;".
    with FakeCanvas() as fc:
        # Short enough that the index's snippet (about 20 words) holds all of it.
        fc.course(1).announcement(
            "Lab moved",
            "<p>This week's greenhouse lab is on Thursday.</p><p>Bring gloves &amp; boots.</p>")
        fc.sync(archive)
    server, client = _client(archive)
    body = _get(server, client, "search?q=greenhouse")
    snippet = re.search(r'<p class="snippet">(.*?)</p>', body, re.DOTALL).group(1)
    # The snippet is escaped by html.escape ("&#x27;"), the rest of the page by Jinja ("&#39;").
    assert "This week&#x27;s <mark>greenhouse</mark> lab is on Thursday. Bring gloves &amp; boots." in snippet
    assert "&lt;p&gt;" not in snippet and "&lt;/p&gt;" not in snippet
    assert "&amp;#" not in snippet and "&amp;amp;" not in snippet


def test_an_apostrophe_is_escaped_once_on_the_search_course_and_item_pages(archive):
    # #101: the page used to escape titles twice ("Bob&amp;#x27;s notes").
    with FakeCanvas() as fc:
        fc.course(1).page("Bob's notes", "Plain text, it's simple.")
        fc.sync(archive)
    server, client = _client(archive)
    path = next((archive / "FAKE-101" / "pages").glob("*.md")).relative_to(archive).as_posix()
    pages = {
        "search": _get(server, client, "search?q=simple"),
        "course": _get(server, client, "course/FAKE-101"),
        "item": _get(server, client, f"item/{path}"),
    }
    for name, body in pages.items():
        assert "Bob&#39;s notes" in body, name
        assert "&amp;#" not in body, name
    assert "Plain text, it&#x27;s <mark>simple</mark>." in pages["search"]


def test_a_file_result_opens_its_text_copy_not_the_binary(synced):
    server, client = _client(synced)
    body = _get(server, client, "search?q=recursion")
    href = re.search(r'<a href="([^"]+)">notes', body).group(1)
    assert href.endswith(".pdf.md") and "/item/" in href
    assert "Lecture notes about recursion" in client.get(href).data.decode()


# ------------------------------------------------------------------ helpers in browse.py


def test_highlight_parts_matches_whole_words_case_insensitively():
    parts = browse.highlight_parts("Midterm on midterms day, MIDTERM.", "midterm")
    assert [p for p, matched in parts if matched] == ["Midterm", "MIDTERM"]
    assert "".join(p for p, _ in parts) == "Midterm on midterms day, MIDTERM."
    assert browse.highlight_parts("", "x") == []
    assert browse.highlight_parts("text", "  ") == [("text", False)]


def test_snippet_text_drops_tags_and_keeps_the_words():
    assert browse.snippet_text("<p>One</p><p>two&nbsp;&amp; <b>three</b></p>") == "One two & three"
    assert browse.snippet_text('<div class="x"><style>p {}</style>Hi<br/>there</div>') == "Hi there"
    assert browse.snippet_text("<!-- note --><P CLASS='a'>Up</P>") == "Up"


def test_snippet_text_drops_a_tag_the_search_cut_in_half():
    # The index cuts the snippet at words, so a tag can be left open at either end.
    assert browse.snippet_text('...class="intro">This week') == "...This week"
    assert browse.snippet_text("p>This week") == "This week"
    assert browse.snippet_text('the frost.</p><p class="x...') == "the frost."
    assert browse.snippet_text("the frost.</p><p...") == "the frost."


def test_snippet_text_leaves_plain_text_alone():
    # Comparisons and text that only looks a little like HTML are coursework, not tags.
    for text in ["if x<y and y>z then", "a < b > c", "Fish & chips", "I <3 recursion",
                 "List<String> names", "", "Bob's notes"]:
        assert browse.snippet_text(text) == text, text


def test_kind_of_path_reads_the_folder():
    assert browse.kind_of_path("C/assignments/a-1.md") == "assignment"
    assert browse.kind_of_path("C/discussions/d-1.md") == "discussion"
    assert browse.kind_of_path("C/files/x-1.pdf") == "file"
    assert browse.kind_of_path("C/modules/m-1.md") == "module"
    assert browse.kind_of_path("odd.md") == "page"


def test_first_seen_times_tolerates_a_missing_or_foreign_index(tmp_path):
    assert browse.first_seen_times(tmp_path) == {}
    sqlite3.connect(tmp_path / "index.db").close()  # an index with no first_seen table
    assert browse.first_seen_times(tmp_path) == {}


def test_a_malformed_due_line_is_no_due_date(tmp_path):
    md = tmp_path / "a-1.md"
    md.write_text("# A\n\nDue: next tuesday\n", encoding="utf-8")
    assert browse.due_date_of(md) is None
    md.write_text("# A\n\nDue: 2030-01-15T23:59:00\n", encoding="utf-8")  # no zone: UTC, as saved
    assert browse.due_date_of(md) == DUE


# ---------------------------------------------------------------- loading indicator and warm-up


def test_every_page_has_the_hidden_loading_indicator_and_its_script(synced):
    server, client = _client(synced)
    item = next((synced / "FAKE-101" / "assignments").glob("*.md")).relative_to(synced).as_posix()
    for page in ("", "course/FAKE-101", f"item/{item}", "search?q=lab", "due", "coverage"):
        html = _get(server, client, page)
        assert re.search(r'<div id="page-loading"[^>]*role="status"[^>]*hidden>Loading', html), page
        assert f'src="/{server.secret}/static/js/loading.js"' in html, page


def test_the_loading_script_is_served_toggles_hidden_only_and_skips_file_links(synced):
    server, client = _client(synced)
    resp = client.get(f"/{server.secret}/static/js/loading.js")
    assert resp.status_code == 200 and "javascript" in resp.content_type
    js = resp.get_data(as_text=True)
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "document.write" not in js
    assert "box.hidden = false" in js and "pageshow" in js
    assert '"/file/"' in js and '"/export/"' in js  # these send a file; the page never unloads
    assert resp.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY


def test_after_the_warm_up_the_first_coverage_visit_reads_no_pdf(synced, pdf_reads):
    browse.warm_file_status(synced)
    assert len(pdf_reads) == 1  # the scan with no text copy, read once in the background
    server, client = _client(synced)
    assert "FAKE-101: 1 scanned file<" in _get(server, client, "coverage")
    assert len(pdf_reads) == 1


def test_run_starts_the_warm_up_in_the_background(synced, monkeypatch):
    import canvas_getter.web.server as server_module

    started: list[Path] = []
    monkeypatch.setattr(server_module, "start_warm_up", started.append)
    server, _ = _client(synced)
    monkeypatch.setattr(server.app, "run", lambda **kwargs: None)
    server.run()
    assert started == [server.storage_path]


@pytest.fixture
def no_warm_up(monkeypatch):
    """Each test starts with no background check and an empty cache, and leaves none behind."""
    monkeypatch.setattr(browse, "_WARM_UP", None)
    monkeypatch.setattr(browse, "_STATUS_CACHE", {})


def test_the_warm_up_reads_the_pdfs_in_another_process(synced, no_warm_up, pdf_reads):
    # In a thread, pure-Python PDF reading held the interpreter lock and slowed every other
    # page from 0.02 s to 2 s. In its own process it cannot.
    warm = browse.start_warm_up(synced)
    assert warm.pid is not None and warm.pid != os.getpid()
    assert warm.wait(60)
    assert pdf_reads == []  # nothing was read in this (the page's) process
    assert ("scan", SCANNED_REASON) in browse._STATUS_CACHE.values()
    server, client = _client(synced)
    assert ">scan</span>" in _row(_get(server, client, "course/FAKE-101"), "scan")
    assert pdf_reads == []  # the page used the answer it was handed


def test_a_course_view_during_the_warm_up_waits_for_it_instead_of_reading(synced, no_warm_up,
                                                                         pdf_reads, monkeypatch):
    import threading

    class Running:
        def __init__(self) -> None:
            self.done = threading.Event()

        def wait(self, timeout=None):
            return self.done.wait(timeout)

    running = Running()
    monkeypatch.setattr(browse, "_WARM_UP", running)
    server, client = _client(synced)
    result: list[str] = []
    visit = threading.Thread(target=lambda: result.append(_get(server, client, "course/FAKE-101")))
    visit.start()
    visit.join(0.5)
    assert visit.is_alive()  # waiting for the check's answers
    scan = next((synced / "FAKE-101" / "files").glob("scan-*.pdf"))
    info = scan.stat()
    browse._STATUS_CACHE[(str(scan), info.st_size, info.st_mtime_ns)] = ("unreadable", "from the check")
    running.done.set()
    visit.join(5)
    assert pdf_reads == [] and "from the check" in _row(result[0], "scan")


def test_the_courses_and_due_pages_never_wait_for_the_warm_up(synced, no_warm_up, monkeypatch):
    class Stuck:
        def wait(self, timeout=None):
            raise AssertionError("this page should not wait for the file check")

    monkeypatch.setattr(browse, "_WARM_UP", Stuck())
    server, client = _client(synced)
    _get(server, client, "")
    _get(server, client, "due")


def test_a_warm_up_that_fails_leaves_the_page_reading_for_itself(synced, tmp_path, no_warm_up, pdf_reads):
    not_a_folder = tmp_path / "not-a-folder"
    not_a_folder.write_text("x", encoding="utf-8")
    warm = browse.start_warm_up(not_a_folder)  # the check fails in its process
    assert warm.wait(60)
    server, client = _client(synced)
    assert ">scan</span>" in _row(_get(server, client, "course/FAKE-101"), "scan")
    assert len(pdf_reads) == 1


def test_a_warm_up_that_fails_never_raises(synced, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk went away")

    monkeypatch.setattr(browse, "all_course_views", broken)
    browse.warm_file_status(synced)  # no exception


def test_a_visit_during_the_warm_up_waits_for_a_file_instead_of_reading_it_again(synced, monkeypatch):
    # Reading the same PDFs twice at once made the first Coverage visit twice as slow.
    import threading

    monkeypatch.setattr(browse, "_STATUS_CACHE", {})
    started, release = threading.Event(), threading.Event()
    reads: list[str] = []
    original = CourseFile.check_still_readable

    def slow(self, path):
        reads.append(Path(path).name)
        started.set()
        release.wait(5)
        return original(self, path)

    monkeypatch.setattr(CourseFile, "check_still_readable", slow)
    warm = threading.Thread(target=browse.warm_file_status, args=(synced,))
    warm.start()
    assert started.wait(5)  # the warm-up is reading the scan now
    server, client = _client(synced)
    result: list[str] = []
    visit = threading.Thread(target=lambda: result.append(_get(server, client, "coverage")))
    visit.start()
    visit.join(0.5)
    assert visit.is_alive()  # waiting for the warm-up's answer, not reading the file itself
    release.set()
    visit.join(5)
    warm.join(5)
    assert len(reads) == 1 and "scanned file" in result[0]


def test_if_the_reader_fails_a_waiting_visit_reads_the_file_itself(synced, monkeypatch):
    import threading

    monkeypatch.setattr(browse, "_STATUS_CACHE", {})
    scan = next((synced / "FAKE-101" / "files").glob("scan-*.pdf"))
    info = scan.stat()
    key = (str(scan), info.st_size, info.st_mtime_ns)
    gone = threading.Event()
    monkeypatch.setitem(browse._STATUS_IN_FLIGHT, key, gone)  # someone is "reading" it
    threading.Timer(0.2, lambda: (browse._STATUS_IN_FLIGHT.pop(key), gone.set())).start()
    status = browse._file_status(scan, scan.with_name(scan.name + ".md"))  # their read failed
    assert status == ("scan", SCANNED_REASON)


# ------------------------------------------------------------------ send feedback


@pytest.mark.parametrize("path", ["", "setup", "search?q=recursion"])
def test_every_page_offers_send_feedback_with_nothing_from_the_archive(synced, path):
    server, client = _client(synced)
    body = _get(server, client, path)
    link = html.unescape(re.search(r'<a href="(mailto:[^"]+)">Send feedback</a>', body).group(1))
    address, _, query = link.removeprefix("mailto:").partition("?")
    sent = parse_qs(query, strict_parsing=True)
    assert address == FEEDBACK_EMAIL and f"or email {FEEDBACK_EMAIL}." in body
    assert set(sent) == {"subject", "body"} and sent["subject"] == ["Canvas Getter feedback"]
    assert f"Canvas Getter {__version__} on " in sent["body"][0]
    for private in (server.secret, str(synced), "FAKE-101", "recursion"):
        assert private not in unquote(link)


def test_the_readme_gives_the_same_feedback_address():
    readme = Path(__file__).resolve().parents[3] / "README.md"
    assert FEEDBACK_EMAIL in readme.read_text(encoding="utf-8")
