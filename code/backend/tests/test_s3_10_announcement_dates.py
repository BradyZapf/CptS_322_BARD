"""An announcement keeps the date Canvas posted it: saved, shown in local time, exported."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from canvas_getter.exporter import Exporter
from canvas_getter.models import Announcement, split_posted_header
from canvas_getter.web.export import course_items
from canvas_getter.web.server import WebServer
from fakes import FIRST_SEEN, FakeCanvas

ISO = FIRST_SEEN.isoformat()
LOCAL = FIRST_SEEN.astimezone().strftime("%a %b %d %Y, %H:%M")


def _synced(archive: Path, message: str = "<p>Exam moved to Friday.</p>") -> Path:
    with FakeCanvas() as fc:
        fc.course(1).announcement("Exam moved", message)
        fc.sync(archive)
    [path] = (archive / "FAKE-101" / "announcements").glob("*.md")
    return path


def _get(archive: Path, page: str) -> str:
    server = WebServer(archive)
    resp = server.app.test_client().get(f"/{server.secret}/{page}")
    assert resp.status_code == 200
    return resp.data.decode()


def _pages(archive: Path, path: Path) -> list[str]:
    return [_get(archive, "course/FAKE-101"),
            _get(archive, f"item/{path.relative_to(archive).as_posix()}")]


def _export(archive: Path) -> str:
    [entry] = course_items(archive, "FAKE-101")
    return Exporter().render_item(entry["item"])


def test_the_sync_saves_the_date_under_the_title(archive):
    path = _synced(archive)
    assert path.read_text() == f"# Exam moved\n\nPosted: {ISO}\n\n<p>Exam moved to Friday.</p>\n"


def test_course_row_and_item_page_show_the_local_date_once(archive):
    path = _synced(archive)
    for body in _pages(archive, path):
        assert body.count(f"Posted {LOCAL}") == 1
        assert "Posted:" not in body and ISO not in body


def test_export_has_the_date_once(archive):
    _synced(archive)
    doc = _export(archive)
    assert doc.count("Posted:") == 1 and f"Posted: {ISO}" in doc
    assert f"Canvas date: {ISO}" in doc


@pytest.mark.parametrize("message", [
    "<p>Exam moved to Friday.</p>",
    "Posted: tomorrow, the new room list.",
    "<p>Hello.</p>\nPosted: 2020-01-01T00:00:00+00:00\n\nBye.",
])
def test_a_copy_saved_without_the_line_reads_correctly_and_a_sync_adds_it(archive, message):
    path = _synced(archive, message)
    new = path.read_text()
    path.write_text(f"# Exam moved\n\n{message}\n")
    for body in _pages(archive, path):
        assert "Posted " not in body
    item_page = _pages(archive, path)[1]
    assert ("Posted: tomorrow" in item_page) == message.startswith("Posted:")
    doc = _export(archive)
    assert message in doc and "no date" not in doc and "Canvas date" not in doc
    _synced(archive, message)
    assert path.read_text() == new


def test_a_message_that_starts_with_its_own_posted_line_keeps_it(archive):
    message = "Posted: 2020-01-01T00:00:00+00:00\n\nThe old notice."
    path = _synced(archive, message)
    assert message in _get(archive, f"item/{path.relative_to(archive).as_posix()}")
    assert message in _export(archive)


def test_no_date_round_trips():
    text = Announcement(item_id=1, title="T", course_code="C", body="Hi").to_text()
    assert split_posted_header(text.split("\n", 2)[2]) == (None, "Hi\n")
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert split_posted_header(f"Posted: {when.isoformat()}\n\nHi") == (when, "Hi")


def test_the_search_page_does_not_show_the_raw_line(archive):
    _synced(archive)
    body = _get(archive, "search?q=Friday")
    assert "Friday" in body and "Posted:" not in body and ISO not in body
