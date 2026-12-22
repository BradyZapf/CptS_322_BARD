"""Build an export selection from the archive on disk (FR-08, web side of S2-E).

:class:`canvas_getter.exporter.Exporter` works on ``CourseItem`` objects. The web page only
has the archive on disk, so this module reads the .md files a course saved back into the item
objects the Exporter renders, and exposes helpers the export routes call:

- :func:`course_items` -- every item of a course as ``CourseItem`` objects, with sizes;
- :func:`selected_items` -- the subset the student ticked (by local_path), in archive order;
- :func:`build_document` -- the Markdown document (or numbered parts) for a selection.

It reads only the archive folder: no Canvas, no network (mission rules 1, 2).
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from canvas_getter.exporter import Exporter
from canvas_getter.models import (
    Announcement,
    Assignment,
    CourseItem,
    Page,
    split_posted_header,
)
from canvas_getter.web.archive import read_course

# How read_course() labels each kind -> the CourseItem class that renders it.
# Files and modules are left out of the default export: a file's text (if any) already lives in a
# .md the sync wrote, and a module is a table of contents, not content. The student can still add
# a file from the browse view once that is wired in.
_ITEM_CLASS = {
    "assignment": Assignment,
    "page": Page,
    "announcement": Announcement,
}


def body_from_md(md_text: str) -> str:
    """The body of a saved .md, without the leading '# Title' header line the sync wrote."""
    lines = md_text.splitlines()
    if lines and lines[0].startswith("# "):
        rest = lines[1:]
        while rest and not rest[0].strip():
            rest.pop(0)
        return "\n".join(rest)
    return md_text


def split_assignment_header(body: str) -> tuple[datetime | None, float | None, str]:
    """The due date and points an assignment's saved .md carries, and the text after them.

    Assignment.to_text() writes 'Due: <iso or "no due date">' and 'Points: <n or None>' above the
    description, so the saved body starts with them. They are read back into the item, otherwise
    the export would write a second, wrong 'Due: no due date' header above the real one.
    """
    lines = body.splitlines()
    due: datetime | None = None
    points: float | None = None
    i = 0
    if i < len(lines) and (m := re.fullmatch(r"Due: (.*)", lines[i])):
        try:
            due = datetime.fromisoformat(m.group(1).strip())
        except ValueError:
            due = None  # "no due date"
        i += 1
        if i < len(lines) and (m := re.fullmatch(r"Points: (.*)", lines[i])):
            try:
                points = float(m.group(1).strip())
            except ValueError:
                points = None  # "None"
            i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
        return due, points, "\n".join(lines[i:])
    return None, None, body


def _to_item(storage: Path, entry: dict) -> CourseItem | None:
    """One archive entry as a CourseItem, or None for a kind the export skips (files, modules)."""
    cls = _ITEM_CLASS.get(entry["item_type"])
    if cls is None:
        return None
    md_text = (storage / entry["local_path"]).read_text(encoding="utf-8")
    body = body_from_md(md_text)
    item = cls(
        item_id=entry["item_id"] or 0,
        title=entry["title"],
        course_code=entry["local_path"].split("/", 1)[0],
        local_path=entry["local_path"],
    )
    # Assignment keeps its text in .description; Page and Announcement in .body.
    if isinstance(item, Assignment):
        item.due_date, item.points_possible, item.description = split_assignment_header(body)
    elif isinstance(item, Announcement):
        item.posted_at, item.body = split_posted_header(body)
    else:
        item.body = body  # type: ignore[attr-defined]
    return item


def course_items(storage: Path, course_code: str, exporter: Exporter | None = None) -> list[dict]:
    """Every exportable item of a course, each with its CourseItem, local_path, title and size.

    Size is the item's rendered section length, so the page can show a running total. Returned in
    archive order (the order ``read_course`` lists them).
    """
    exporter = exporter or Exporter()
    data = read_course(storage, course_code)
    out: list[dict] = []
    for entry in data["items"]:
        item = _to_item(storage, entry)
        if item is None:
            continue
        out.append({
            "item": item,
            "local_path": entry["local_path"],
            "title": entry["title"],
            "type": entry["item_type"],
            "size": exporter.item_size(item),
        })
    return out


def selected_items(storage: Path, course_code: str, chosen: set[str],
                   exporter: Exporter | None = None) -> list[CourseItem]:
    """The CourseItems whose local_path is in ``chosen``, in archive order.

    An empty ``chosen`` means "whole course": every exportable item. This matches the page's
    "select all / whole course" option.
    """
    rows = course_items(storage, course_code, exporter)
    if not chosen:
        return [row["item"] for row in rows]
    return [row["item"] for row in rows if row["local_path"] in chosen]


def build_document(storage: Path, course_code: str, chosen: set[str],
                   exporter: Exporter | None = None) -> list[str]:
    """The export as numbered parts (one part when it fits the limit).

    Always returns a list so the caller handles one and many parts the same way; a single part is
    the whole document. Uses ``export_parts`` so an over-limit selection is split rather than
    refused, matching the Gherkin's "split it into numbered parts".
    """
    exporter = exporter or Exporter()
    items = selected_items(storage, course_code, chosen, exporter)
    return exporter.export_parts(items)


def build_paste_parts(storage: Path, course_code: str, chosen: set[str],
                      exporter: Exporter | None = None) -> list[str]:
    """The parts the Copy buttons put on the clipboard, one each, all within the paste limit."""
    exporter = exporter or Exporter()
    return exporter.paste_parts(selected_items(storage, course_code, chosen, exporter))
