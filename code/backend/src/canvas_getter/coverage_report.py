"""The coverage report (S2-03, S2-04, FR-04): what is new, what each course gave, what went wrong.

Three parts, always in this order:
  1. New since the last sync: items first seen during this sync (S2-04).
  2. A table with one row per course and one cell per part: ok, empty, blocked or error (S2-03).
  3. The real problems, each with its reason. Blocked and locked files are only counted.

Blocked is the instructor's choice, so it is never mixed with error and never listed as a problem.
Pure text in, text out: build_coverage() reads finished courses and renders nothing, render() only
formats, so the tests need no Canvas and no archive folder.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from .file_text import unread_reason
from .models import Course, CourseFile, CourseItem, FileStatus

PARTS = ("files", "modules", "assignments", "pages", "announcements")  # table columns, in order
BLOCKED_IS_NORMAL = ("Blocked is normal: the instructor switched that part off, "
                     "so a column of blocked is not a failure.")
# A whole course Canvas refused on purpose ends its reason like this. Any other reason (unreachable,
# server error) is a problem, so it is told apart by reason and works with or without retries.
REFUSED_ENDINGS = ("(403)", "(404)")
# These two names are what sync.py passes to record_missed when the whole sync stops early.
SYNC_STOPPED = ("everything", "course list")


class Outcome(StrEnum):
    """What one part of one course gave (S2-03). Four outcomes, never merged into pass or fail."""

    OK = "ok"  # Canvas answered with items
    EMPTY = "empty"  # Canvas answered with nothing
    BLOCKED = "blocked"  # Canvas refused because the instructor switched it off (normal)
    ERROR = "error"  # it kept failing after every retry (a real problem)
    NOT_ASKED = "n/a"  # the sync does not record this part yet, so "empty" would be a guess


@dataclass
class Problem:
    where: str  # a course code, or "sync" when the whole run stopped
    what: str  # a file name, a part name, or a short description
    reason: str


@dataclass
class Coverage:
    """Everything the report shows, already decided. render() only turns it into text."""

    first_sync: bool
    new_items: list[tuple[str, str, str]] = field(default_factory=list)  # (course, part, title)
    cells: dict[str, dict[str, Outcome]] = field(default_factory=dict)  # course code -> part -> outcome
    not_accessible: dict[str, str] = field(default_factory=dict)  # course code -> reason
    file_counts: Counter = field(default_factory=Counter)  # FileStatus -> number of files
    course_errors: dict[str, str] = field(default_factory=dict)  # course code -> reason (row says error)
    # (course code, part) -> how many items of a blocked tab were still saved through modules or links
    saved_another_way: dict[tuple[str, str], int] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    # S2-10: saved files of a type that is never read, as (type, why, [(course, file)]). Not problems.
    unread: list[tuple[str, str, list[tuple[str, str]]]] = field(default_factory=list)


def group_unread(files: Iterable[tuple[str, str]]) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(course, file name) pairs of saved files, keeping those whose type is never read, grouped
    by type with the reason."""
    groups: dict[str, tuple[str, list[tuple[str, str]]]] = {}
    for course, name in files:
        if reason := unread_reason(name):
            kind = Path(name).suffix.lower() or "no file type"
            groups.setdefault(kind, (reason, []))[1].append((course, name))
    return [(kind, reason, sorted(found)) for kind, (reason, found) in sorted(groups.items())]


def saved_files(courses: list[Course]) -> list[tuple[str, str]]:
    """(course, file name) of every file this sync holds, the user's handed-in ones included."""
    out = []
    for course in courses:
        files = [i for i in course.items if isinstance(i, CourseFile)]
        for item in course.items:
            if submission := getattr(item, "submission", None):
                files += submission.attachments
        out += [(course.code, f.file_name or f.title) for f in files
                if f.status is FileStatus.SAVED]
    return out


def part_of(item: CourseItem) -> str:
    """The table column an item belongs to: CourseFile is "files", Page is "pages"."""
    name = type(item).__name__
    return "files" if name == "CourseFile" else name.lower() + "s"  # a Module becomes "modules"


def _files_cell(files: list[CourseFile]) -> Outcome:
    """Derived from the files alone, until the sync records what the Files tab itself answered."""
    if not files:
        return Outcome.EMPTY
    statuses = {f.status for f in files}
    if FileStatus.SAVED in statuses:
        return Outcome.OK  # files found some other way still count as saved
    if FileStatus.FAILED in statuses:
        return Outcome.ERROR
    return Outcome.BLOCKED  # every file was blocked or locked


def build_coverage(courses: list[Course], missed: list[tuple[str, str]], sync_started: datetime,
                   part_outcomes: dict[tuple[str, str], tuple[Outcome | str, str]] | None = None,
                   synced_before: bool = False) -> Coverage:
    """courses and missed come from a finished sync (SyncReport.courses and .missed).
    sync_started is SyncReport.sync_date: an item is new when it was first seen at or after it.
    part_outcomes lets a later part of the sync say what a tab really answered, as
    {(course code, part): (Outcome, reason)}; it wins over what is derived from the items.
    synced_before says the archive already held items when this sync started."""
    part_outcomes = part_outcomes or {}
    seen_times = [i.first_seen for c in courses for i in c.items if i.first_seen]
    # sync_started is made when the sync starts and first_seen when each item is saved, so a new
    # item is never earlier than it. With no earlier item at all, every item is new. That says nothing, so list nothing (S2-04).
    # This sync may have read none of the earlier items, so the caller's answer counts too.
    first_sync = not synced_before and not any(t < sync_started for t in seen_times)
    cov = Coverage(first_sync=first_sync)
    codes = {c.code for c in courses}
    missed_files = set()

    for course in sorted(courses, key=lambda c: c.code):
        refused = [reason for what, reason in missed if what == course.code]
        if refused and refused[0].endswith(REFUSED_ENDINGS):
            cov.not_accessible[course.code] = refused[0]
            continue
        if refused:  # the whole course failed for another reason: a real problem
            cov.course_errors[course.code] = refused[0]
            cov.problems.append(Problem(course.code, "whole course", refused[0]))
            continue
        by_part: dict[str, list[CourseItem]] = {p: [] for p in PARTS}
        for item in course.items:
            by_part.setdefault(part_of(item), []).append(item)
        row = {}
        for part in PARTS:
            items = by_part[part]
            if part == "files":
                row[part] = _files_cell(items)  # type: ignore[arg-type]
            elif items:
                row[part] = Outcome.OK
            else:  # no list was asked about, so an empty one proves nothing
                row[part] = Outcome.NOT_ASKED if part == "modules" else Outcome.EMPTY
            if (course.code, part) in part_outcomes:
                outcome, reason = part_outcomes[(course.code, part)]
                try:
                    row[part] = Outcome(outcome)  # the sync passes plain strings
                except ValueError:  # an outcome nobody knows: show an error, keep what was said
                    row[part], reason = Outcome.ERROR, f"unknown outcome {outcome!r}: {reason}"
                if row[part] is Outcome.ERROR:
                    cov.problems.append(Problem(course.code, part, reason))
            if row[part] is Outcome.BLOCKED:
                saved = [i for i in items if not isinstance(i, CourseFile) or i.status is FileStatus.SAVED]
                if saved:
                    cov.saved_another_way[(course.code, part)] = len(saved)
        cov.cells[course.code] = row
        for item in sorted(course.items, key=lambda i: (part_of(i), i.title)):
            if isinstance(item, CourseFile) and item.status is not None:
                cov.file_counts[item.status] += 1
                name = item.file_name or item.title
                missed_files.add(name)
                if item.status in (FileStatus.FAILED, FileStatus.UNREADABLE):
                    cov.problems.append(Problem(course.code, name, item.status_reason))
            if not first_sync and item.first_seen and item.first_seen >= sync_started:
                cov.new_items.append((course.code, part_of(item), item.title))

    cov.unread = group_unread(saved_files([c for c in courses if c.code in cov.cells]))

    for what, reason in missed:  # the sync stopped before it reached any course
        if what in SYNC_STOPPED or (what not in codes and what not in missed_files):
            cov.problems.append(Problem("sync", what, reason))
    return cov


def render(cov: Coverage) -> str:
    """The report as plain text for the terminal. New first, then the table, then the problems."""
    lines = ["New since the last sync"]
    if cov.first_sync:
        lines.append("  This is the first sync, so everything is new. Nothing is listed here.")
    elif not cov.new_items:
        lines.append("  Nothing new.")
    for course, part, title in cov.new_items:
        lines.append(f"  {course}  {part}  {title}")

    lines += ["", "Coverage", f"  {BLOCKED_IS_NORMAL}"]
    width = max([len("Course"), *map(len, [*cov.cells, *cov.not_accessible, *cov.course_errors])])
    lines.append("  " + "  ".join([f"{'Course':<{width}}", *(f"{p:<13}" for p in PARTS)]).rstrip())
    rows = {**dict.fromkeys([*cov.not_accessible, *cov.course_errors]), **cov.cells}
    for code in sorted(rows):
        if code in cov.not_accessible:
            lines.append(f"  {code:<{width}}  not accessible: {cov.not_accessible[code]}")
        elif code in cov.course_errors:
            lines.append(f"  {code:<{width}}  error: {cov.course_errors[code]}")
        else:
            lines.append("  " + "  ".join([f"{code:<{width}}",
                                           *(f"{cov.cells[code][p]:<13}" for p in PARTS)]).rstrip())
    if not rows:
        lines.append("  No courses.")
    counted = [f"{n} {s}" for s in (FileStatus.BLOCKED, FileStatus.LOCKED) if (n := cov.file_counts[s])]
    if counted:
        lines.append(f"  Files counted, not listed: {', '.join(counted)}.")
    for (code, part), n in sorted(cov.saved_another_way.items()):
        what = part if n != 1 else part.removesuffix("s")
        lines.append(f"  {code}: the {part} tab is blocked; {n} {what} still saved another way "
                     "(modules, links or the syllabus).")

    lines += ["", "Problems"]
    if not cov.problems:
        lines.append("  None.")
    for p in sorted(cov.problems, key=lambda p: (p.where, p.what)):
        lines.append(f"  {p.where}  {p.what}: {p.reason}")
    if cov.unread:
        lines += ["", "Saved, but search does not look inside (nothing is wrong)"]
        for kind, reason, files in cov.unread:
            lines.append(f"  {kind}: {reason}")
            lines += [f"    {course}  {name}" for course, name in files]
    return "\n".join(lines)
