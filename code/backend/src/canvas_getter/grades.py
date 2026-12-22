"""#148 and #149: what a course grade is made of, and why points were lost.

Turns what CanvasConnection read into `<course>/grades.json` (for programs), `<course>/grades.md`
(for people) and the private section of each assignment's .md. It only reports what Canvas says:
it never calculates or predicts a grade. Spec: specs/features/S2-C-file-work/requirements.md.

Everything here is private to the student. Exports leave it out (models.without_private).
No network: it works on what was already fetched.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import PRIVATE_HEADING, Assignment, Course, write_atomic

FORMAT_VERSION = 1  # of grades.json; raise it when a field changes meaning or goes away
GRADES_JSON = "grades.json"
GRADES_MD = "grades.md"

NOT_PREDICTED = ("These are the numbers Canvas shows. Nothing here is calculated or predicted, and "
                 "rules written only in a syllabus or announcement are not applied.")
CURRENT_AND_FINAL = ("Current counts only work graded so far. Final counts everything not graded "
                     "yet as zero.")


def load(course_dir: Path) -> dict[str, Any]:
    """The saved grades.json, or {} when there is none, it is damaged, or it is a newer format."""
    try:
        data = json.loads((course_dir / GRADES_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("version") == FORMAT_VERSION else {}


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


def _overall(course: Course) -> dict[str, Any]:
    """The grade Canvas shows for the whole course, or in words why there is none."""
    said = course.canvas_grade
    out: dict[str, Any] = {"status": "not_given", "text": "Canvas did not say",
                           "current_score": None, "current_grade": None,
                           "final_score": None, "final_grade": None}
    if said.get("hidden"):
        out.update(status="hidden", text="hidden by the instructor")
    elif said.get("not_student"):
        out.update(status="not_student", text="you are not enrolled in this course as a student")
    elif said.get("scores") is not None:
        out.update(said["scores"])
        if all(value is None for value in said["scores"].values()):
            out.update(status="none", text="no grade yet")
        else:
            out.update(status="shown", text=(f"current {_grade(out, 'current')}, "
                                             f"final {_grade(out, 'final')}"))
    return out


def _grade(overall: dict[str, Any], which: str) -> str:
    score, letter = overall.get(f"{which}_score"), overall.get(f"{which}_grade")
    if score is None:
        return letter or "not given"
    return f"{score:g}%" + (f" ({letter})" if letter else "")


def _comments(a: Assignment, raw: dict[str, Any], teachers: dict) -> tuple[list[dict], int]:
    """(the comments to save, how many were left out). The student's own and the course staff's
    are saved. On group and peer-review work a classmate can comment, so there only the student,
    a listed teacher or whoever graded it is saved."""
    kept: list[dict] = []
    left_out = 0
    for c in raw.get("comments") or []:
        author = c.get("author_id")
        if author is not None and author == raw.get("user_id"):
            role, name = "you", "you"
        elif author is not None and (author in teachers or author == raw.get("grader_id")):
            role, name = "instructor", teachers.get(author) or c.get("author_name") or ""
        elif author is not None and not a.shared_feedback:
            role, name = "course staff", c.get("author_name") or ""
        else:
            left_out += 1
            continue
        kept.append({"author_role": role, "author_name": name, "date": c.get("created_at"),
                     "text": c.get("comment") or "",
                     "attachments": [f.get("display_name") or f.get("filename") or "file"
                                     for f in c.get("attachments") or []],
                     "audio_or_video": bool(c.get("media_comment"))})
    return kept, left_out


def _rubric(a: Assignment, raw: dict[str, Any]) -> list[dict]:
    marks = raw.get("rubric_assessment") or {}
    rows = []
    for criterion in a.rubric:
        mark = marks.get(str(criterion.get("id"))) or {}
        ratings = {str(r.get("id")): r.get("description") for r in criterion.get("ratings") or []}
        rows.append({"criterion": criterion.get("description") or "",
                     "details": criterion.get("long_description") or "",
                     "points_possible": criterion.get("points"),
                     "points": mark.get("points"),
                     "rating": ratings.get(str(mark.get("rating_id"))),
                     "comment": mark.get("comments") or ""})
    return rows


def _row(a: Assignment) -> dict[str, Any]:
    s = a.submission
    score = s.score if s else None
    percent = (round(100 * score / a.points_possible, 2)
               if score is not None and a.points_possible else None)
    return {"id": a.item_id, "title": a.title, "path": a.local_path, "group": None,
            "group_id": a.group_id, "points_possible": a.points_possible, "score": score,
            "grade": s.grade if s else None, "percent": percent, "due_date": _iso(a.due_date),
            "graded_date": _iso(s.graded_at) if s else None,
            "status": s.status(a.collected_elsewhere) if s else "not graded",
            "late": bool(s and s.late), "omit_from_final_grade": a.omit_from_final_grade,
            "collected_elsewhere": a.collected_elsewhere,
            "submission_types": list(a.submission_types),
            "has_comments": False, "has_rubric": False,
            "comments": [], "comments_left_out": 0, "rubric": []}


def build(course: Course, assignments: list[Assignment], previous: dict[str, Any]) -> dict[str, Any]:
    """The course's grades.json as a dict. What Canvas would not give this time is kept from
    `previous` (the last saved copy), with a note saying so."""
    got = course.grade_data
    notes: list[str] = []

    groups = got.get("groups")
    if groups is None:
        groups = previous.get("groups") or []
        notes.append(f"Assignment groups: Canvas would not show them ({got.get('groups_problem')})."
                     + (" Showing the ones saved before." if groups else ""))
    weighted = got.get("weighted")
    groups = [{**g, "weight": g.get("weight") if weighted is not False else None} for g in groups]

    old_rows = {row.get("id"): row for row in previous.get("assignments") or []}
    submissions = got.get("submissions")
    if submissions is None:
        notes.append("Comments and rubric scores: Canvas would not show them "
                     f"({got.get('submissions_problem')}). Anything saved before is kept.")
    rows = []
    teachers = course.canvas_grade.get("teachers") or {}
    for a in assignments:
        row = _row(a)
        old = old_rows.get(a.item_id) or {}
        if submissions is None:
            row.update(comments=old.get("comments") or [],
                       comments_left_out=old.get("comments_left_out") or 0,
                       rubric=old.get("rubric") or _rubric(a, {}))
        else:
            raw = submissions.get(a.item_id) or {}
            row["comments"], row["comments_left_out"] = _comments(a, raw, teachers)
            row["rubric"] = _rubric(a, raw)
        row["has_comments"] = bool(row["comments"] or row["comments_left_out"])
        row["has_rubric"] = bool(row["rubric"])
        rows.append(row)
    if got.get("assignments_problem"):
        rows = previous.get("assignments") or []
        notes.append(f"Assignments: Canvas would not list them ({got['assignments_problem']})."
                     + (" Showing the ones saved before." if rows else ""))

    by_id = {g.get("id"): g for g in groups}
    for row in rows:
        group = by_id.get(row.get("group_id"))
        row["group"] = group.get("name") if group else None

    scheme = got.get("scheme")
    if scheme is None and got.get("scheme_failed"):
        scheme = previous.get("grading_scheme")
    return {"version": FORMAT_VERSION,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": f"{NOT_PREDICTED} {CURRENT_AND_FINAL}",
            "course": {"id": course.course_id, "code": course.code, "name": course.course_name,
                       "term": course.term},
            "overall": _overall(course), "weighted": weighted,
            "grading_scheme": scheme, "grading_scheme_note": got.get("scheme_note") or "",
            "groups": groups, "assignments": rows, "notes": notes}


def _group_words(group: dict[str, Any], weighted: bool | None) -> str:
    if weighted is False:
        return "no weight: this course does not use weights"
    if weighted is None:
        return "Canvas did not say whether this course uses weights"
    weight = group.get("weight")
    if weight is None:
        return "weight not given"
    return f"{weight:g}% of the course grade"


def _drop_words(group: dict[str, Any], titles: dict) -> str:
    rules = [f"drops the {group[key]} {word}" for key, word in
             (("drop_lowest", "lowest"), ("drop_highest", "highest")) if group.get(key)]
    if group.get("never_drop"):
        rules.append("never drops " + ", ".join(str(titles.get(i, i)) for i in group["never_drop"]))
    return "; ".join(rules) or "nothing dropped"


def _indented(text: str) -> str:
    """Later lines of a comment are indented, so none of them can look like a heading."""
    return "\n  ".join(text.splitlines())


def _feedback(row: dict[str, Any], data: dict[str, Any]) -> str:
    """The private section of one assignment's .md, or "" when there is nothing to say."""
    lines: list[str] = []
    if row["comments"] or row["comments_left_out"]:
        lines += ["Comments:"]
        for c in row["comments"]:
            who = c["author_role"] if c["author_role"] == "you" else f"{c['author_role']} {c['author_name']}"
            said = c["text"] + (" [audio or video comment, not saved]" if c["audio_or_video"] else "")
            lines.append(f"- {(c['date'] or 'no date')[:10]}, {who.strip()}: {_indented(said)}")
            if c["attachments"]:
                lines.append(f"  Files on this comment (not downloaded): {', '.join(c['attachments'])}")
        if row["comments_left_out"]:
            lines.append(f"- {row['comments_left_out']} group or peer comment(s) by others: not saved.")
    if row["rubric"]:
        scored = any(r["points"] is not None or r["rating"] or r["comment"] for r in row["rubric"])
        lines += ([""] if lines else []) + ["Rubric:" if scored else "Rubric (not scored yet):"]
        for r in row["rubric"]:
            possible = r["points_possible"]
            points = (f"{r['points']:g} of {possible:g}" if r["points"] is not None and possible is not None
                      else f"{possible:g} points" if possible is not None else "")
            line = f"- {r['criterion']}: {points}"
            if r["rating"]:
                line += f". Rating: {r['rating']}"
            if r["comment"]:
                line += f". Comment: {_indented(r['comment'])}"
            lines.append(line)
            if r["details"]:
                lines.append(f"  {_indented(r['details'])}")
    return "\n".join(lines)


def annotate(assignments: list[Assignment], data: dict[str, Any]) -> None:
    """Give each assignment its group line and private section, from the merged data."""
    rows = {row["id"]: row for row in data["assignments"]}
    groups = {g.get("id"): g for g in data["groups"]}
    for a in assignments:
        row = rows.get(a.item_id)
        if row is None:
            continue
        group = groups.get(row.get("group_id"))
        a.group_text = f"{group.get('name')} ({_group_words(group, data['weighted'])})" if group else ""
        a.feedback = _feedback(row, data)


def _cell(value: object) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")


def render(data: dict[str, Any]) -> str:
    """grades.md."""
    overall = data["overall"]
    lines = [f"# Grades: {data['course']['name']}", "", PRIVATE_HEADING, "", data["note"], "",
             "## Overall", ""]
    if overall["status"] == "shown":
        lines += [f"- Current: {_grade(overall, 'current')}", f"- Final: {_grade(overall, 'final')}"]
    else:
        lines.append(f"- Course grade: {overall['text']}")
    weighted = data["weighted"]
    lines += ["", "## Assignment groups", ""]
    if weighted is False:
        lines += ["This course does not use weights: Canvas adds up points.", ""]
    titles = {row["id"]: row["title"] for row in data["assignments"]}
    lines += [f"- {g['name']}: {_group_words(g, weighted)}; {_drop_words(g, titles)}"
              for g in data["groups"]] or ["No groups saved."]
    scheme = data.get("grading_scheme")
    lines += ["", "## Grading scheme", ""]
    if scheme:
        for level in scheme.get("levels") or []:
            value = level.get("value")
            least = f"{round(value * 100, 2):g}% and up" if isinstance(value, (int, float)) else "not given"
            lines.append(f"- {level.get('name') or '?'}: {least}")
    else:
        lines.append(data.get("grading_scheme_note") or "Canvas did not give one.")
    lines += ["", "## Assignments", "", "| Assignment | Group | Score | Points | Status |",
              "| --- | --- | --- | --- | --- |"]
    for row in data["assignments"]:
        score = row["score"] if row["score"] is not None else row["grade"]
        status = row["status"] + (", late" if row["late"] else "")
        if row["collected_elsewhere"] and row["status"] == "not graded":
            status += " (not handed in through Canvas)"
        cells = (row["title"], row["group"] or "not given", "-" if score is None else score,
                 "-" if row["points_possible"] is None else row["points_possible"], status)
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    if data["notes"]:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in data["notes"]]
    return "\n".join(lines) + "\n"


def write(course_dir: Path, data: dict[str, Any]) -> None:
    write_atomic(course_dir / GRADES_JSON, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    write_atomic(course_dir / GRADES_MD, render(data))
