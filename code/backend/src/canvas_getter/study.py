"""What a connected AI needs before it helps a student study: one course at a glance.

Canvas Getter is not a tutor (mission rule 4): it writes no questions and gives no advice. This only
gathers what is already saved (past work and its scores, what is coming up, which files there are),
and STUDY_STEPS tells the student's own AI how it could use that. The student chooses how to study.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# One list for the connector's instructions, the study_overview tool and README-for-AI.md.
STUDY_STEPS = (
    "Look before you ask: what is coming up, what was covered, and the scores and comments are "
    "already saved here.",
    "Check the syllabus and announcements for exam dates and what an exam covers.",
    "Go back through earlier work, not only this week's. Start with low scores, rubric rows that "
    "lost points and instructor comments, then open the assignment, what the student handed in and "
    "the lecture files on that topic.",
    "A low score is a hint, not a diagnosis. A quick question shows what the student knows now.",
    "Let the student choose how to study: practice questions, a review, worked examples, a plan. "
    "If they want a quiz, ask one question at a time, wait for the answer, and give a hint before "
    "the solution.",
    "Prefer the method the course's own files use, and name the file and page. Say so when you use "
    "another method. What the student handed in is not course material and can be wrong.",
    "Do not guess. No score does not mean zero, and no hand-in does not mean missed: it may have "
    "been collected somewhere else. If something is not saved here, say you could not find it.",
)

_EXAM = re.compile(r"\b(exams?|midterms?|finals?|quiz(?:zes)?|tests?|practice|review|study guide)\b", re.I)
_MOST = 60  # rows in one list, so an app does not cut the answer short


def saved_grades(course_dir: Path) -> dict[str, Any]:
    """The course's grades.json, or {} when there is none or it cannot be read."""
    try:
        data = json.loads((course_dir / "grades.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("version") == 1 else {}


def _when(value: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat(value) if value else None
    except ValueError:
        return None
    return when.replace(tzinfo=timezone.utc) if when and when.tzinfo is None else when


def _local(when: datetime | None) -> str | None:
    """In this computer's time: 11:59 PM must not turn into the next day."""
    return when.astimezone().isoformat(timespec="minutes") if when else None


def _capped(rows: list, notes: list[str], what: str, *, keep_last: bool = False) -> list:
    if len(rows) > _MOST:
        notes.append(f"{what}: {_MOST} of {len(rows)} shown.")
        return rows[-_MOST:] if keep_last else rows[:_MOST]
    return rows


def overview(course: str, course_dir: Path, items: list[dict],
             due_of: Callable[[str], datetime | None], now: datetime | None = None) -> dict[str, Any]:
    """Everything below comes from the archive. `items` are the course's saved items and `due_of`
    reads the due date out of an assignment's .md, for a course with no saved grades."""
    now = now or datetime.now(timezone.utc)
    grades = saved_grades(course_dir)
    notes = [str(n) for n in grades.get("notes") or []]

    rows = grades.get("assignments") or []
    if not rows:
        notes.append("No scores are saved for this course, so weak spots cannot be seen from them.")
        rows = [{"title": i["title"], "path": i["local_path"], "due": due_of(i["local_path"])}
                for i in items if i["item_type"] == "assignment"]
    work = []
    for row in rows:
        due = row.get("due") or _when(row.get("due_date"))
        score, possible = row.get("score"), row.get("points_possible")
        lost = round(possible - score, 2) if score is not None and possible else None
        work.append((due, {
            "title": row.get("title"), "path": row.get("path"), "group": row.get("group"),
            "due": _local(due), "status": row.get("status") or "not known",
            "score": score, "points_possible": possible, "percent": row.get("percent"),
            "points_lost": max(lost, 0) if lost is not None else None,
            "has_comments": bool(row.get("has_comments")), "has_rubric": bool(row.get("has_rubric"))}))
    work.sort(key=lambda w: (w[0] is None, w[0] or now))

    past = [w for due, w in work if w["status"] == "graded" or (due and due < now)]
    coming = [w for due, w in work if due and due >= now and w["status"] != "graded"]
    undated = [w["title"] for due, w in work if due is None and w["status"] != "graded"]
    weak = sorted((w for w in past if w["points_lost"] and w["percent"] is not None),
                  key=lambda w: w["percent"])[:10]

    kinds: dict[str, int] = {}
    for item in items:
        kinds[item["item_type"]] = kinds.get(item["item_type"], 0) + 1
    exam_like = [{"title": i["title"], "path": i["local_path"], "type": i["item_type"]}
                 for i in items if _EXAM.search(i["title"].replace("_", " "))]
    if grades:
        notes.append(f"Scores are from the sync at {grades.get('saved_at')}.")
    return {
        "course": course,
        "today": _local(now),
        "how_to_help": list(STUDY_STEPS),
        "course_grade": (grades.get("overall") or {}).get("text") or "not saved",
        "groups": [{"name": g.get("name"), "weight": g.get("weight")} for g in grades.get("groups") or []],
        "lowest_scores": [w["path"] for w in weak],
        "work_so_far": _capped(past, notes, "Work so far", keep_last=True),
        "coming_up": _capped(coming, notes, "Coming up"),
        "no_due_date": _capped(undated, notes, "Work with no due date"),
        "maybe_about_exams": _capped(exam_like, notes, "Items that may be about exams"),
        "modules": _capped([i["title"] for i in items if i["item_type"] == "module"], notes, "Modules"),
        "saved_items": kinds,
        "notes": notes + ["Exam items are found by their titles only. An exam may be named only in the "
                          "syllabus or an announcement."],
    }
