"""S2-E study_overview: what a connected AI sees first when a student wants help studying.
Spec: specs/features/S2-E-ai-connector/

Hand-written data only (mission rule 7). Checked here: earlier work is listed with its scores and
the lowest first; what was never graded or handed in is not called zero or missed; it works with no
saved grades; the steps reach the AI through the tool, the connector and README-for-AI.md; and the
app itself writes no questions or advice (mission rule 4).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from canvas_getter import study
from canvas_getter.ai_connector import INSTRUCTIONS, AiConnector, PathOutsideArchive
from canvas_getter.ai_guide import guide_text
from canvas_getter.models import Announcement, Assignment

COURSE = "DEMO-101"
NOW = datetime.now(timezone.utc)


def _row(title: str, days: int | None, score: float | None, possible: float = 10.0, **more) -> dict:
    due = (NOW + timedelta(days=days)).isoformat() if days is not None else None
    return {"title": title, "path": f"{COURSE}/assignments/{title}-1.md", "group": "Homework",
            "due_date": due, "score": score, "points_possible": possible,
            "percent": None if score is None or not possible else 100 * score / possible,
            "status": "not graded" if score is None else "graded", **more}


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    root = tmp_path / "Canvas Getter"
    hw = Assignment(item_id=1, title="Homework 1", course_code=COURSE, points_possible=10.0,
                    due_date=NOW - timedelta(days=30), description="Limits.")
    exam = Announcement(item_id=2, title="Midterm 2 room", course_code=COURSE, body="Room 5.")
    for folder, item in (("assignments", hw), ("announcements", exam)):
        path = root / COURSE / folder / f"{item.title}-{item.item_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item.to_text(), encoding="utf-8")
    return root


def _save_grades(root: Path, rows: list[dict], version: int = 1) -> None:
    (root / COURSE / "grades.json").write_text(json.dumps(
        {"version": version, "saved_at": "2026-01-02T03:04:05+00:00", "assignments": rows,
         "overall": {"text": "current 80%, final 60%"}, "groups": [{"name": "Homework", "weight": 40}],
         "notes": []}), encoding="utf-8")


def test_past_work_and_lowest_scores_first(archive: Path) -> None:
    _save_grades(archive, [_row("Good", -20, 10), _row("Weak", -10, 3, has_comments=True),
                           _row("Middle", -40, 7), _row("Next", 5, None)])
    seen = AiConnector(archive).study_overview(COURSE)
    assert [w["title"] for w in seen["work_so_far"]] == ["Middle", "Good", "Weak"]  # oldest first
    assert seen["lowest_scores"] == [f"{COURSE}/assignments/{t}-1.md" for t in ("Weak", "Middle")]
    assert seen["work_so_far"][-1]["points_lost"] == 7 and seen["work_so_far"][-1]["has_comments"]
    assert [w["title"] for w in seen["coming_up"]] == ["Next"]
    assert seen["course_grade"] == "current 80%, final 60%"


def test_no_score_is_not_a_zero(archive: Path) -> None:
    _save_grades(archive, [_row("On paper", -3, None), _row("Real zero", -4, 0), _row("Survey", -5, 0, 0),
                           _row("Any time", None, None)])
    seen = AiConnector(archive).study_overview(COURSE)
    by_title = {w["title"]: w for w in seen["work_so_far"]}
    assert by_title["On paper"]["score"] is None and by_title["On paper"]["points_lost"] is None
    assert seen["lowest_scores"] == [f"{COURSE}/assignments/Real zero-1.md"]
    assert seen["no_due_date"] == ["Any time"]


@pytest.mark.parametrize("damage", [None, "{not json", '{"version": 99}'])
def test_works_without_saved_grades(archive: Path, damage: str | None) -> None:
    if damage:
        (archive / COURSE / "grades.json").write_text(damage, encoding="utf-8")
    seen = AiConnector(archive).study_overview(COURSE)
    assert [w["title"] for w in seen["work_so_far"]] == ["Homework 1"]
    assert seen["course_grade"] == "not saved" and seen["lowest_scores"] == []
    assert any("No scores are saved" in n for n in seen["notes"])


def test_exam_items_are_offered_as_a_maybe(archive: Path) -> None:
    seen = AiConnector(archive).study_overview(COURSE)
    assert [i["title"] for i in seen["maybe_about_exams"]] == ["Midterm 2 room"]
    assert any("titles only" in n for n in seen["notes"])


def test_a_long_list_is_cut_and_says_so(archive: Path) -> None:
    _save_grades(archive, [_row(f"Old {n:03}", n - 100, 9) for n in range(90)])
    seen = AiConnector(archive).study_overview(COURSE)
    assert len(seen["work_so_far"]) == 60 and seen["work_so_far"][-1]["title"] == "Old 089"
    assert "Work so far: 60 of 90 shown." in seen["notes"]


def test_unknown_or_outside_course_is_refused(archive: Path) -> None:
    with pytest.raises(ValueError):
        AiConnector(archive).study_overview("NOPE-1")
    with pytest.raises(PathOutsideArchive):
        AiConnector(archive).study_overview("../elsewhere")


def test_every_way_in_gives_the_same_generic_steps(archive: Path) -> None:
    assert AiConnector(archive).study_overview(COURSE)["how_to_help"] == list(study.STUDY_STEPS)
    assert "study_overview" in INSTRUCTIONS and all(step in guide_text() for step in study.STUDY_STEPS)
    steps = " ".join(study.STUDY_STEPS)
    assert "Let the student choose" in steps and "Do not guess" in steps
