"""Exporter: one Markdown document from a selection, to paste into a browser chatbot (FR-08).

A student whose only AI tool is a browser chatbot picks part of their archive and gets a single
Markdown document to paste into a conversation. Each item becomes a section with a header (its
title, type, the Canvas date Canvas Getter recorded, and a link to its local copy) followed by the item's
own text (``CourseItem.to_text()``, so every kind works). The document shows its size so the
student can see it against the chatbot's paste limit before copying, and a selection that is too
large is split into numbered parts.

This module reads only the ``CourseItem`` objects it is handed. It never calls Canvas, never
generates text of its own, and keeps everything on the user's machine (mission rules 1, 2, 4).

Classmates' discussion replies (#73) are out of this story: they are off by default and are added
behind a clean seam (``include_classmate_replies``) so that story can wire them in without
changing this module's shape. Until #73 lands, selecting them has no effect.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .models import (
    Announcement,
    Assignment,
    Course,
    CourseFile,
    CourseItem,
    Module,
    Page,
    without_private,
)


class SelectionTooLarge(Exception):
    """The selection is too big for one document.

    Raised by :meth:`Exporter.export` when the caller asked for a single document. The web UI
    shows the size first and offers Copy/Download only within the limit, so it uses
    :meth:`Exporter.export_parts` instead and never sees this. The message names the size and the
    limit so the caller can tell the user to narrow the selection or split it into parts.
    """

    def __init__(self, size: int, limit: int):
        self.size = size
        self.limit = limit
        super().__init__(
            f"the selection is {size:,} characters, over the {limit:,} limit: "
            "narrow it, or split it into numbered parts"
        )


# The human-readable type shown in each item's header.
_TYPE_LABEL: dict[type, str] = {
    Assignment: "Assignment",
    Announcement: "Announcement",
    Page: "Page",
    Module: "Module",
    CourseFile: "File",
}


def _item_type(item: CourseItem) -> str:
    return _TYPE_LABEL.get(type(item), type(item).__name__)


def _canvas_date(item: CourseItem) -> datetime | None:
    """The Canvas date Canvas Getter recorded for this item, or None if it has none.

    Each kind keeps its date under a different name (an assignment's due date, an announcement's
    posted date, a page's or file's updated date); a module has none.
    """
    for attribute in ("due_date", "posted_at", "updated_at"):
        value = getattr(item, attribute, None)
        if isinstance(value, datetime):
            return value
    return None


@dataclass
class SelectionItem:
    """One item chosen for export, with the running size the UI shows.

    ``size`` is the number of characters the item contributes to the document (its rendered
    section), so a running total can be built without assembling the whole document first.
    """

    item: CourseItem
    size: int


@dataclass
class Selection:
    """What the student chose to export, and the running total against the paste limit.

    Built from items the UI already has in memory. ``total_size`` is the sum of every item's
    rendered section, so the UI can show it before the student copies. ``is_over_limit`` says
    whether one document would exceed the limit (so the UI offers parts instead).
    """

    items: list[SelectionItem] = field(default_factory=list)
    size_limit: int = 200_000

    @property
    def total_size(self) -> int:
        return sum(entry.size for entry in self.items)

    @property
    def count(self) -> int:
        return len(self.items)

    def is_over_limit(self) -> bool:
        return self.total_size > self.size_limit


class Exporter:
    """Turn a selection of course items into one Markdown document (FR-08).

    ``size_limit`` is the paste limit in characters. It is only a guide: nothing is dropped, and
    the student is always shown the size. Over the limit, :meth:`export_parts` splits the
    document into numbered parts that each fit.
    """

    def __init__(self, size_limit: int = 200_000, *, include_classmate_replies: bool = False):
        self.size_limit = size_limit  # characters
        # Seam for #73. When classmates' anonymised discussion replies land, that story sets this
        # and supplies the reply items; here it only records the choice and changes nothing.
        self.include_classmate_replies = include_classmate_replies

    # -- rendering one item ------------------------------------------------

    def render_item(self, item: CourseItem) -> str:
        """One item as a Markdown section: a metadata header then the item's own text.

        The item's ``to_text()`` already leads with its ``# Title`` heading, so the header here
        adds only what that text does not carry: the type, the Canvas date Canvas Getter recorded, and a
        link to the local copy. The header is honest about what Canvas Getter stored: the link points at
        the item's local copy (``local_path``), because Canvas Getter keeps no Canvas URL, and the date is
        omitted when the item has none (a module), rather than inventing one.
        """
        meta = [f"- Type: {_item_type(item)}"]
        date = _canvas_date(item)
        if date is not None:
            meta.append(f"- Canvas date: {date.isoformat()}")
        if item.local_path:
            meta.append(f"- Source: {item.local_path}")
        body = item.to_text()
        if isinstance(item, Assignment):  # #148: scores, comments and rubric stay here
            body = without_private(body)
        body = body.strip("\n")
        if isinstance(item, Announcement) and item.posted_at is None:
            body = body.replace("\n\nPosted: no date", "", 1)  # saved before dates: claim nothing
        return "\n".join(meta) + "\n\n" + body + "\n"

    def item_size(self, item: CourseItem) -> int:
        """How many characters this item adds to the document (its rendered section)."""
        return len(self.render_item(item))

    def selection(self, items: list[CourseItem]) -> Selection:
        """A :class:`Selection` of these items, with each item's size and the running total."""
        return Selection(
            items=[SelectionItem(item=item, size=self.item_size(item)) for item in items],
            size_limit=self.size_limit,
        )

    # -- assembling the document ------------------------------------------

    def _document(self, items: list[CourseItem]) -> str:
        return "\n".join(self.render_item(item) for item in items)

    def export(self, items: list[CourseItem]) -> str:
        """One document holding every item's text (FR-08).

        Raises :class:`SelectionTooLarge` when the selection is over the limit, so the caller can
        offer to narrow or split it. Use :meth:`export_parts` to split it automatically.
        """
        document = self._document(items)
        if len(document) > self.size_limit:
            raise SelectionTooLarge(len(document), self.size_limit)
        return document

    def export_parts(self, items: list[CourseItem]) -> list[str]:
        """The selection as one or more documents that each fit the limit.

        Items are kept whole and in order; a new part starts whenever adding the next item would
        push the current part over the limit. A single item larger than the limit is still its own
        part on its own (it cannot be split without cutting an item in half), so the student at
        least gets it; the UI warns about the size. Each part is headed ``# Part N of M`` so the
        order is clear once pasted into separate messages.
        """
        return self._pack([self.render_item(item) for item in items], self.size_limit)

    def paste_parts(self, items: list[CourseItem]) -> list[str]:
        """Like :meth:`export_parts`, but every part, heading included, fits the limit, so each
        can be pasted on its own. An item too big for one part is cut at a line end."""
        room = max(1, self.size_limit - len("# Part 99999 of 99999\n\n"))
        pieces: list[str] = []
        for item in items:
            section = self.render_item(item)
            while len(section) >= room:
                cut = section.rfind("\n", 0, room) + 1 or room
                pieces.append(section[:cut])
                section = section[cut:]
            if section:
                pieces.append(section)
        return self._pack(pieces, room)

    @staticmethod
    def _pack(sections: list[str], limit: int) -> list[str]:
        """Whole sections, in order, into headed parts of at most ``limit`` characters each."""
        parts: list[list[str]] = []
        current: list[str] = []
        current_size = 0
        for section in sections:
            section_size = len(section) + 1  # +1 for the join newline
            if current and current_size + section_size > limit:
                parts.append(current)
                current, current_size = [], 0
            current.append(section)
            current_size += section_size
        if current:
            parts.append(current)
        if not parts:
            return [""]
        total = len(parts)
        return [
            f"# Part {number} of {total}\n\n" + "\n".join(part)
            for number, part in enumerate(parts, start=1)
        ]

    # -- the assignment shortcut (pre-filled selection) -------------------

    def whole_course(self, course: Course) -> list[CourseItem]:
        """Every archived item in a course, in the order the course holds them.

        The "whole course" option (FR-08 scenario 1): one document of the course's text.
        """
        return list(course.items)

    def for_assignment(self, course: Course, assignment: Assignment) -> list[CourseItem]:
        """A pre-filled selection for one assignment (the main entry, assignment shortcut).

        Gathers, in this order, what past study sessions actually used (see the research note):

        1. the assignment itself (its description, due date and points);
        2. pages in the same module as the assignment, nearest the due date first (lecture notes
           and slides live in pages);
        3. announcements that mention the assignment by title (date changes often live only there).

        Worksheets and handouts are course files; they are offered through normal browse-and-add
        rather than guessed here, because a file's role (worksheet vs. unrelated slide deck) is not
        something Canvas Getter can tell apart without reading it. The student adds them from the course
        view. Nothing here reaches Canvas; it reads only the already-synced ``course.items``.
        """
        chosen: list[CourseItem] = [assignment]

        module_ids = self._modules_containing(course, assignment.item_id)
        pages = [
            item
            for item in course.items
            if isinstance(item, Page) and self._item_in_modules(course, item.item_id, module_ids)
        ]
        chosen.extend(self._pages_nearest_due(pages, assignment.due_date))

        title_lower = assignment.title.lower()
        chosen.extend(
            item
            for item in course.items
            if isinstance(item, Announcement) and title_lower in (item.body or "").lower()
        )
        return chosen

    @staticmethod
    def _modules_containing(course: Course, item_id: int) -> set[int]:
        """The ids of modules whose entries point at ``item_id`` (matched by id, never by title)."""
        found: set[int] = set()
        for module in course.items:
            if isinstance(module, Module) and any(
                entry.item_id == item_id for entry in module.items
            ):
                found.add(module.item_id)
        return found

    @staticmethod
    def _item_in_modules(course: Course, item_id: int, module_ids: set[int]) -> bool:
        for module in course.items:
            if (
                isinstance(module, Module)
                and module.item_id in module_ids
                and any(entry.item_id == item_id for entry in module.items)
            ):
                return True
        return False

    @staticmethod
    def _pages_nearest_due(pages: list[Page], due: datetime | None) -> list[Page]:
        """Pages ordered nearest the due date first; pages with no date go last, in their order."""
        if due is None:
            return pages

        def distance(page: Page) -> tuple[int, float]:
            if page.updated_at is None:
                return (1, 0.0)
            return (0, abs((page.updated_at - due).total_seconds()))

        return sorted(pages, key=distance)
