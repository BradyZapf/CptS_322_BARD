"""S2-E Export part of the archive (FR-08).
Spec: specs/features/S2-E-export/
Gherkin: features/exporting_part_of_the_archive.feature

Covers the backend Exporter and the web export UI:

  Backend (canvas_getter.exporter.Exporter)
    - one document from a selection, each item a section with title/type/date/link
    - the size is known before copying (item_size, Selection.total_size)
    - over the limit: export() raises SelectionTooLarge; export_parts() splits into numbered parts
    - the assignment shortcut pre-fills description + same-module pages + matching announcements
    - classmates' replies stay behind a seam (off by default, no effect yet)

  Web UI (canvas_getter.web.export + the export routes)
    - an "Export this course" link on the course page
    - the export builder lists items with sizes and a running total
    - the document route returns Markdown; ?download=1 sets Content-Disposition: attachment
    - export.js is served from the same origin (CSP allows it)
    - a whole-course export (nothing ticked) includes every item

All tests use hand-written items or a tmp archive; no Canvas, no network.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from canvas_getter.exporter import Exporter, Selection, SelectionTooLarge
from canvas_getter.models import Announcement, Assignment, Course, Module, ModuleItem, Page

UTC = timezone.utc


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _assignment(i: int, title: str = "Homework 1", due: datetime | None = None,
                description: str = "Do the problems.") -> Assignment:
    return Assignment(item_id=i, title=title, course_code="CSCI-101",
                      local_path=f"CSCI-101/assignments/{title}-{i}.md",
                      due_date=due, points_possible=10, description=description)


def _page(i: int, title: str = "Lecture 1", body: str = "Notes.",
          updated: datetime | None = None) -> Page:
    return Page(item_id=i, title=title, course_code="CSCI-101",
                local_path=f"CSCI-101/pages/{title}-{i}.md", body=body, updated_at=updated)


def _announcement(i: int, title: str = "Notice", body: str = "") -> Announcement:
    return Announcement(item_id=i, title=title, course_code="CSCI-101",
                        local_path=f"CSCI-101/announcements/{title}-{i}.md", body=body)


# ---------------------------------------------------------------------------
# Scenario: Exporting one course -> one document with their text
# ---------------------------------------------------------------------------

def test_export_returns_one_document_with_every_item_text():
    items = [_assignment(1, description="Prove it."), _page(2, body="Chapter three.")]
    doc = Exporter().export(items)
    assert "Prove it." in doc
    assert "Chapter three." in doc


def test_each_item_has_a_header_with_title_type_and_link():
    doc = Exporter().render_item(_assignment(1, title="Midterm review"))
    assert "# Midterm review" in doc  # from the item's own to_text()
    assert "Type: Assignment" in doc
    assert "Source: CSCI-101/assignments/Midterm review-1.md" in doc


def test_header_shows_the_canvas_date_when_the_item_has_one():
    due = datetime(2026, 10, 1, 23, 59, tzinfo=UTC)
    doc = Exporter().render_item(_assignment(1, due=due))
    assert "Canvas date: 2026-10-01T23:59:00+00:00" in doc


def test_header_omits_the_date_when_the_item_has_none():
    # A module has no Canvas date; the header must not invent one.
    module = Module(item_id=9, title="Week 1", course_code="CSCI-101",
                    local_path="CSCI-101/modules/Week 1-9.md",
                    items=[ModuleItem(title="Intro", item_type="SubHeader")])
    doc = Exporter().render_item(module)
    assert "Canvas date" not in doc


def test_size_is_known_before_copying():
    exporter = Exporter()
    item = _page(1, body="x" * 100)
    assert exporter.item_size(item) == len(exporter.render_item(item))


def test_selection_total_size_sums_the_items():
    exporter = Exporter()
    items = [_page(1, body="a"), _page(2, body="b")]
    selection = exporter.selection(items)
    assert selection.count == 2
    assert selection.total_size == sum(exporter.item_size(i) for i in items)


def test_whole_course_exports_every_item_in_order():
    course = Course(course_id=1, course_name="C", code="CSCI-101", term="2026 Fall")
    a, p = _assignment(1), _page(2)
    course.items = [a, p]
    assert Exporter().whole_course(course) == [a, p]


# ---------------------------------------------------------------------------
# Scenario: A selection larger than the limit
# ---------------------------------------------------------------------------

def test_export_over_the_limit_raises_selection_too_large():
    exporter = Exporter(size_limit=200)
    big = [_page(1, body="x" * 500)]
    with pytest.raises(SelectionTooLarge) as caught:
        exporter.export(big)
    assert caught.value.limit == 200
    assert caught.value.size > 200


def test_too_large_message_offers_to_narrow_or_split():
    exporter = Exporter(size_limit=50)
    with pytest.raises(SelectionTooLarge) as caught:
        exporter.export([_page(1, body="x" * 200)])
    message = str(caught.value)
    assert "narrow" in message
    assert "split" in message


def test_export_parts_splits_into_numbered_parts():
    exporter = Exporter(size_limit=300)
    items = [_page(i, body="x" * 200) for i in range(1, 5)]  # four items, ~250 chars each
    parts = exporter.export_parts(items)
    assert len(parts) > 1
    assert parts[0].startswith(f"# Part 1 of {len(parts)}")
    assert parts[-1].startswith(f"# Part {len(parts)} of {len(parts)}")


def test_export_parts_keeps_every_item():
    exporter = Exporter(size_limit=300)
    items = [_page(i, body=f"body-{i} " + "x" * 200) for i in range(1, 6)]
    joined = "\n".join(exporter.export_parts(items))
    for i in range(1, 6):
        assert f"body-{i}" in joined


def test_export_parts_one_part_when_it_fits():
    exporter = Exporter(size_limit=10_000)
    parts = exporter.export_parts([_page(1, body="small")])
    assert len(parts) == 1
    assert parts[0].startswith("# Part 1 of 1")


def test_a_single_oversize_item_is_its_own_part_not_dropped():
    exporter = Exporter(size_limit=100)
    parts = exporter.export_parts([_page(1, body="x" * 500)])
    assert len(parts) == 1
    assert "x" * 500 in parts[0]


def test_is_over_limit_flags_a_big_selection():
    exporter = Exporter(size_limit=50)
    over = exporter.selection([_page(1, body="x" * 200)])
    under = Exporter(size_limit=10_000).selection([_page(1, body="ok")])
    assert over.is_over_limit()
    assert not under.is_over_limit()


# ---------------------------------------------------------------------------
# The assignment shortcut (pre-filled selection)
# ---------------------------------------------------------------------------

def _course_with_assignment_in_module() -> tuple[Course, Assignment]:
    course = Course(course_id=1, course_name="C", code="CSCI-101", term="2026 Fall")
    due = datetime(2026, 10, 10, tzinfo=UTC)
    assignment = _assignment(100, title="HW 5", due=due)
    near = _page(101, title="Lecture near", updated=datetime(2026, 10, 9, tzinfo=UTC))
    far = _page(102, title="Lecture far", updated=datetime(2026, 9, 1, tzinfo=UTC))
    other = _page(103, title="Unrelated", updated=datetime(2026, 10, 9, tzinfo=UTC))
    module = Module(item_id=200, title="Week 5", course_code="CSCI-101",
                    local_path="CSCI-101/modules/Week 5-200.md",
                    items=[ModuleItem(title="HW 5", item_type="Assignment", item_id=100),
                           ModuleItem(title="Lecture near", item_type="Page", item_id=101),
                           ModuleItem(title="Lecture far", item_type="Page", item_id=102)])
    course.items = [assignment, near, far, other, module]
    return course, assignment


def test_assignment_shortcut_includes_the_assignment_first():
    course, assignment = _course_with_assignment_in_module()
    chosen = Exporter().for_assignment(course, assignment)
    assert chosen[0] is assignment


def test_assignment_shortcut_includes_same_module_pages_only():
    course, assignment = _course_with_assignment_in_module()
    chosen = Exporter().for_assignment(course, assignment)
    titles = [c.title for c in chosen]
    assert "Lecture near" in titles
    assert "Lecture far" in titles
    assert "Unrelated" not in titles  # not in the assignment's module


def test_assignment_shortcut_orders_pages_nearest_the_due_date_first():
    course, assignment = _course_with_assignment_in_module()
    chosen = Exporter().for_assignment(course, assignment)
    pages = [c.title for c in chosen if c.title.startswith("Lecture")]
    assert pages == ["Lecture near", "Lecture far"]


def test_assignment_shortcut_includes_announcements_that_mention_it():
    course, assignment = _course_with_assignment_in_module()
    hit = _announcement(300, title="Date change", body="HW 5 is now due Friday.")
    miss = _announcement(301, title="Other", body="Office hours moved.")
    course.items.extend([hit, miss])
    chosen = Exporter().for_assignment(course, assignment)
    titles = [c.title for c in chosen]
    assert "Date change" in titles
    assert "Other" not in titles


# ---------------------------------------------------------------------------
# Classmates' replies (#73) stay behind a clean seam
# ---------------------------------------------------------------------------

def test_classmate_replies_are_off_by_default():
    assert Exporter().include_classmate_replies is False


def test_classmate_replies_flag_can_be_set_without_changing_export_shape():
    # Turning the seam on must not change today's output (the reply items do not exist yet).
    items = [_page(1, body="only content today")]
    off = Exporter(include_classmate_replies=False).export(items)
    on = Exporter(include_classmate_replies=True).export(items)
    assert off == on


# ---------------------------------------------------------------------------
# empty / failure paths
# ---------------------------------------------------------------------------

def test_export_of_nothing_is_empty_not_an_error():
    assert Exporter().export([]) == ""


def test_export_parts_of_nothing_returns_one_empty_part():
    assert Exporter().export_parts([]) == [""]


def test_selection_dataclass_defaults_are_independent():
    a = Selection()
    b = Selection()
    a.items.append(object())  # type: ignore[arg-type]
    assert b.items == []  # no shared mutable default


# ===========================================================================
# Web UI: the export routes and canvas_getter.web.export
# ===========================================================================

def _make_server(tmp_path):
    from canvas_getter.web.server import WebServer
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    server = WebServer(storage)
    return server, server.app.test_client()


def _get(client, server, path_suffix: str):
    return client.get(f"/{server.secret}/{path_suffix}")


def _populate(storage, course_code="CSCI-101"):
    """A course with one assignment, one page and one announcement saved to disk."""
    base = storage / course_code
    (base / "assignments").mkdir(parents=True)
    (base / "assignments" / "Homework 1-5001.md").write_text(
        "# Homework 1\n\nDue: no due date\nPoints: 10\n\nDo the work.\n", encoding="utf-8")
    (base / "pages").mkdir(parents=True)
    (base / "pages" / "Welcome-7.md").write_text(
        "# Welcome\n\nHello and welcome to the course.\n", encoding="utf-8")
    (base / "announcements").mkdir(parents=True)
    (base / "announcements" / "Exam moved-9.md").write_text(
        "# Exam moved\n\nThe exam is now Friday.\n", encoding="utf-8")


# ---- canvas_getter.web.export ------------------------------------------------------

def test_course_items_reads_exportable_items_with_sizes(tmp_path):
    from canvas_getter.web.export import course_items
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    _populate(storage)
    rows = course_items(storage, "CSCI-101")
    titles = {r["title"] for r in rows}
    assert {"Homework 1", "Welcome", "Exam moved"} <= titles
    assert all(r["size"] > 0 for r in rows)


def test_build_document_whole_course_includes_every_item(tmp_path):
    from canvas_getter.web.export import build_document
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    _populate(storage)
    parts = build_document(storage, "CSCI-101", chosen=set())
    doc = "\n".join(parts)
    assert "Do the work." in doc
    assert "welcome to the course" in doc
    assert "now Friday" in doc


def test_build_document_honours_the_selection(tmp_path):
    from canvas_getter.web.export import build_document
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    _populate(storage)
    chosen = {"CSCI-101/pages/Welcome-7.md"}
    doc = "\n".join(build_document(storage, "CSCI-101", chosen))
    assert "welcome to the course" in doc
    assert "Do the work." not in doc


def test_build_document_includes_item_title_and_metadata(tmp_path):
    # The section carries the item's own # Title (from to_text) plus the export metadata header.
    from canvas_getter.web.export import build_document
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    _populate(storage)
    doc = "\n".join(build_document(storage, "CSCI-101", {"CSCI-101/pages/Welcome-7.md"}))
    assert "# Welcome" in doc           # the item's own heading
    assert "Type: Page" in doc          # the export metadata
    assert "Source: CSCI-101/pages/Welcome-7.md" in doc


# ---- routes ---------------------------------------------------------------

def test_course_page_has_an_export_link(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "course/CSCI-101")
    assert b"/export/course/CSCI-101" in resp.data


def test_export_page_lists_items_with_sizes(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Homework 1" in body
    assert "chars" in body  # each item shows its size


def test_export_page_shows_a_running_total(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101")
    body = resp.data.decode()
    assert "Selected:" in body
    assert "characters" in body


def test_export_page_has_copy_and_download_buttons(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    body = _get(client, server, "export/course/CSCI-101").data.decode()
    assert "Copy" in body
    assert "Download as a text file" in body


def test_export_page_unknown_course_404(tmp_path):
    server, client = _make_server(tmp_path)
    resp = _get(client, server, "export/course/NO-SUCH")
    assert resp.status_code == 404


def test_document_route_returns_markdown(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101/document")
    assert resp.status_code == 200
    assert "text/markdown" in resp.headers["Content-Type"]
    assert b"Do the work." in resp.data  # whole course by default


def test_document_route_honours_selection(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server,
                "export/course/CSCI-101/document?item=CSCI-101/pages/Welcome-7.md")
    assert b"welcome to the course" in resp.data
    assert b"Do the work." not in resp.data


def test_download_sets_attachment_header(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101/document?download=1")
    disposition = resp.headers.get("Content-Disposition", "")
    assert "attachment" in disposition
    assert "CSCI-101-export.md" in disposition


def test_copy_route_has_no_attachment_header(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101/document")
    assert "attachment" not in resp.headers.get("Content-Disposition", "")


def test_document_route_dotdot_item_is_ignored(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    # A traversal attempt in the item list must not escape; it is simply dropped.
    resp = _get(client, server,
                "export/course/CSCI-101/document?item=../../etc/passwd")
    assert resp.status_code == 200
    assert b"root:" not in resp.data


def test_export_js_is_served_same_origin(tmp_path):
    server, client = _make_server(tmp_path)
    resp = _get(client, server, "export.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["Content-Type"]
    assert b"clipboard" in resp.data


def test_export_page_still_sends_csp_and_nosniff(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = _get(client, server, "export/course/CSCI-101")
    assert "Content-Security-Policy" in resp.headers
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"


def test_export_document_write_method_is_refused(tmp_path):
    server, client = _make_server(tmp_path)
    _populate(server.storage_path)
    resp = client.post(f"/{server.secret}/export/course/CSCI-101/document")
    assert resp.status_code == 405


def test_exported_assignment_keeps_its_real_due_date_and_points(tmp_path):
    """The saved .md already carries 'Due:' and 'Points:'; the export must read them back, not
    write a second 'Due: no due date / Points: None' header above the real one."""
    from canvas_getter.web.export import build_document
    base = tmp_path / "CSCI-101" / "assignments"
    base.mkdir(parents=True)
    (base / "Homework 2-6001.md").write_text(
        "# Homework 2\n\nDue: 2026-10-08T18:55:00+00:00\nPoints: 87.0\n\nDo the work.\n",
        encoding="utf-8")
    text = "\n".join(build_document(tmp_path, "CSCI-101", set()))
    assert text.count("Due:") == 1
    assert "Due: 2026-10-08T18:55:00+00:00" in text
    assert "Points: 87.0" in text
    assert "no due date" not in text and "Points: None" not in text
    assert "- Canvas date: 2026-10-08T18:55:00+00:00" in text
    assert "Do the work." in text
