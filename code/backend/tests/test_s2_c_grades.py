"""#148 and #149: what a course grade is made of, and why points were lost. Saved in each
course's grades.json and grades.md and in each assignment's .md, private, and left out of exports.
Spec: specs/features/S2-C-file-work/
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest

from canvas_getter.ai_connector import AiConnector
from canvas_getter.models import PRIVATE_HEADING, without_private
from canvas_getter.search_index import SearchIndex
from canvas_getter.setup import SyncChoices, stored_courses
from canvas_getter.sync import SyncCoursework
from canvas_getter.web.ai_files import course_parts
from canvas_getter.web.browse import kind_of_path
from canvas_getter.web.export import build_document, build_paste_parts
from fakes import FAKE_USER, FakeCanvas, FakeCourse, word_file
from test_s3_11_web_ui import _client, _get

ME, PROF, PEER, GRADER = FAKE_USER["id"], 7001, 7002, 7003
RUBRIC = [{"id": "c1", "description": "Correctness", "long_description": "Loops end",
           "points": 6, "ratings": [{"id": "r1", "description": "Mostly right", "points": 4}]}]


@pytest.fixture
def fc():
    with FakeCanvas() as fake:
        yield fake


@pytest.fixture
def archive(tmp_path) -> Path:
    return tmp_path / "archive"


def weighted_course(fc: FakeCanvas, **kwargs) -> FakeCourse:
    """Two weighted groups with drop rules, one graded assignment with everything on it."""
    c = fc.course(1, **kwargs)
    c.weighted, c.teachers = True, {PROF: "Dr. Stone"}
    c.scores = {"computed_current_score": 91.5, "computed_current_grade": "A-",
                "computed_final_score": 40.2, "computed_final_grade": "F"}
    homework = c.assignment_group("Homework", 30, drop_lowest=1, never_drop=[])
    c.assignment_group("Exams", 70, drop_highest=2)
    a = c.assignment("Essay 1").graded(8.0, graded_at="2026-10-02T18:00:00Z")
    a.extra = {"assignment_group_id": homework, "rubric": RUBRIC}
    a.assessment = {"c1": {"points": 4, "rating_id": "r1", "comments": "Off by one zebra"}}
    a.comment(PROF, "Dr. Stone", "Watch your boundaries", files=("marked.pdf",))
    a.comment(ME, "Me", "Thanks, resubmitting")
    return c


def saved(archive: Path) -> dict:
    return json.loads((archive / "FAKE-101" / "grades.json").read_text(encoding="utf-8"))


def text(archive: Path, name: str = "grades.md") -> str:
    return (archive / "FAKE-101" / name).read_text(encoding="utf-8")


def essay(archive: Path) -> str:
    (path,) = (archive / "FAKE-101" / "assignments").glob("Essay 1-*.md")
    return path.read_text(encoding="utf-8")


def count(fc: FakeCanvas, tail: str) -> int:
    return sum(path.endswith(tail) for _, path in fc.requests)


def test_the_grade_the_groups_comments_and_rubric_are_saved(fc, archive):
    weighted_course(fc)
    fc.sync(archive)

    data = saved(archive)
    assert data["version"] == 1 and "predicted" in data["note"] and "zero" in data["note"]
    assert data["overall"] == {"status": "shown", "text": "current 91.5% (A-), final 40.2% (F)",
                               "current_score": 91.5, "current_grade": "A-",
                               "final_score": 40.2, "final_grade": "F"}
    assert [(g["name"], g["weight"], g["drop_lowest"], g["drop_highest"]) for g in data["groups"]] == [
        ("Homework", 30, 1, 0), ("Exams", 70, 0, 2)]
    (row,) = data["assignments"]
    assert {k: row[k] for k in ("title", "group", "points_possible", "score", "percent", "status",
                                "graded_date", "due_date", "has_comments", "has_rubric")} == {
        "title": "Essay 1", "group": "Homework", "points_possible": 10, "score": 8.0,
        "percent": 80.0, "status": "graded", "graded_date": "2026-10-02T18:00:00+00:00",
        "due_date": None, "has_comments": True, "has_rubric": True}
    assert (archive / row["path"]).is_file()
    assert [(c["author_role"], c["author_name"], c["text"]) for c in row["comments"]] == [
        ("instructor", "Dr. Stone", "Watch your boundaries"), ("you", "you", "Thanks, resubmitting")]
    assert row["rubric"][0] == {"criterion": "Correctness", "details": "Loops end",
                                "points_possible": 6, "points": 4, "rating": "Mostly right",
                                "comment": "Off by one zebra"}
    md = essay(archive)
    assert "Score: 8.0\nGroup: Homework (30% of the course grade)\n" in md
    private = md.split(PRIVATE_HEADING)[1]
    assert "instructor Dr. Stone: Watch your boundaries" in private
    assert "marked.pdf" in private and "4 of 6. Rating: Mostly right. Comment: Off by one zebra" in private
    grades_md = text(archive)
    assert "Current: 91.5% (A-)" in grades_md and "drops the 1 lowest" in grades_md
    assert "| Essay 1 | Homework | 8.0 | 10 | graded |" in grades_md
    # searchable, and grades.md is not a coursework item of its own
    found = SearchIndex(archive / "index.db").search("zebra", mode="exact")
    assert [p.item.title for p in found] == ["Essay 1"]
    connector = AiConnector(archive)
    assert [a["title"] for a in connector.list_assignments()] == ["Essay 1"]
    assert "Grades: Fake Course 1" in connector.read_document("FAKE-101/grades.md")
    assert '"version": 1' in connector.read_document("FAKE-101/grades.json")
    assert kind_of_path("FAKE-101/grades.md") == "grades"


def test_two_more_requests_per_course_however_many_assignments(fc, archive):
    c = weighted_course(fc)
    for n in range(5):
        c.assignment(f"Quiz {n}")
    fc.sync(archive)

    assert count(fc, "/assignment_groups") == count(fc, "/students/submissions") == 1
    assert not any("grading_standards" in path for _, path in fc.requests)


@pytest.mark.parametrize("parts", [None, {"assignments", "submissions"}, {"submissions"}])
def test_a_sync_never_asks_for_one_assignment(fc, archive, parts):
    """Canvas marks an assignment viewed on that GET. The bulk read has the handed-in files too."""
    c = weighted_course(fc)
    c.assignments[0].submit("essay.docx", word_file("words"))
    c.assignment("Quiz 1")

    choices = SyncChoices(parts=parts) if parts else None
    SyncCoursework(fc.connection(), archive, choices=choices).sync()

    assert not any("/assignments/" in path for _, path in fc.requests)
    assert count(fc, "/students/submissions") == 1
    assert list((archive / "FAKE-101" / "submissions").glob("*.docx"))


def test_a_refused_bulk_read_still_gets_the_files_without_viewing_the_assignment(fc, archive):
    c = weighted_course(fc)
    a = c.assignments[0]
    a.submit("essay.docx", word_file("words"))
    fc.fail(403, path="/api/v1/courses/1001/students/submissions")
    fc.sync(archive)

    assert list((archive / "FAKE-101" / "submissions").glob("*.docx"))
    one = [p for _, p in fc.requests if "/assignments/" in p]
    assert one == [f"/api/v1/courses/1001/assignments/{a.assignment_id}/submissions/self"]


def test_a_grading_scheme_is_read_only_when_the_course_names_one(fc, archive):
    c = weighted_course(fc)
    c.standard = {"id": 9, "title": "Ten point", "grading_scheme": [{"name": "A", "value": 0.9}]}
    fc.sync(archive)

    assert "- A: 90% and up" in text(archive) and count(fc, "/grading_standards/9") == 1


def test_an_unweighted_course_says_so_and_shows_no_weight(fc, archive):
    c = weighted_course(fc)
    c.weighted = False
    fc.sync(archive)

    assert [g["weight"] for g in saved(archive)["groups"]] == [None, None]
    assert "does not use weights" in text(archive) and " 0%" not in text(archive)
    assert "Group: Homework (no weight: this course does not use weights)" in essay(archive)


@pytest.mark.parametrize(("hidden", "scores", "status", "words"), [
    (True, {"computed_current_score": 50}, "hidden", "hidden by the instructor"),
    (False, {"computed_current_score": None, "computed_final_score": None}, "none", "no grade yet"),
    (False, {}, "not_given", "Canvas did not say"),
])
def test_a_total_canvas_does_not_give_is_said_in_words(fc, archive, hidden, scores, status, words):
    c = weighted_course(fc)
    c.hide_final_grades, c.scores = hidden, scores
    fc.sync(archive)

    overall = saved(archive)["overall"]
    assert (overall["status"], overall["text"], overall["current_score"]) == (status, words, None)
    assert f"Course grade: {words}" in text(archive)


def test_no_comments_and_an_unscored_rubric(fc, archive):
    fc.course(1).assignment("Essay 1").extra = {"rubric": RUBRIC}
    fc.sync(archive)

    (row,) = saved(archive)["assignments"]
    assert (row["has_comments"], row["comments"], row["has_rubric"]) == (False, [], True)
    assert row["rubric"][0]["points"] is None and row["status"] == "not graded"
    assert "Rubric (not scored yet):\n- Correctness: 6 points" in essay(archive)


@pytest.mark.parametrize("shared", [{"peer_reviews": True}, {"group_category_id": 4}])
def test_classmates_comments_are_left_out(fc, archive, shared):
    c = weighted_course(fc)
    a = c.assignments[0]
    a.extra = {**a.extra, **shared}
    a.result["grader_id"] = GRADER
    a.comment(PEER, "Pat Classmate", "quokka remark")
    a.comment(GRADER, "Tam Grader", "from the grader")
    fc.sync(archive)

    (row,) = saved(archive)["assignments"]
    assert row["comments_left_out"] == 1 and len(row["comments"]) == 3
    everything = "".join(p.read_text(encoding="utf-8", errors="ignore")
                         for p in (archive / "FAKE-101").rglob("*.*"))
    assert "quokka" not in everything and "Pat Classmate" not in everything
    assert "1 group or peer comment(s) by others: not saved." in essay(archive)


def test_course_staff_who_are_not_listed_teachers_are_kept_on_individual_work(fc, archive):
    c = weighted_course(fc)
    c.assignments[0].comment(GRADER, "Tam Assistant", "see me")
    fc.sync(archive)

    assert saved(archive)["assignments"][0]["comments"][-1]["author_role"] == "course staff"


def test_a_changed_comment_and_a_changed_weight_arrive_on_the_next_sync(fc, archive):
    c = weighted_course(fc)
    fc.sync(archive)

    c.assignments[0].comments[0]["comment"] = "Revised wombat note"
    fc.sync(archive)
    assert "wombat" in essay(archive) and "boundaries" not in essay(archive)

    c.assignment_groups[0]["group_weight"] = 45
    fc.sync(archive)
    assert saved(archive)["groups"][0]["weight"] == 45 and "(45% of the course grade)" in essay(archive)


@pytest.mark.parametrize("status", [401, 403, 404, 500])
@pytest.mark.parametrize("tail", ["assignment_groups", "students/submissions", "grading_standards/9"])
def test_a_refused_grade_read_never_stops_the_sync_and_keeps_what_was_saved(fc, archive, tail, status):
    c = weighted_course(fc)
    c.standard = {"id": 9, "title": "Ten point", "grading_scheme": [{"name": "A", "value": 0.9}]}
    fc.sync(archive)
    c.page("After")

    fc.fail(status, path=f"/api/v1/courses/1001/{tail}")
    report = fc.sync(archive)

    assert not report.missed
    assert list((archive / "FAKE-101" / "pages").glob("After-*.md"))
    data = saved(archive)
    assert data["groups"][0]["name"] == "Homework" and data["grading_scheme"]["title"] == "Ten point"
    assert data["assignments"][0]["comments"] and "boundaries" in essay(archive)
    words = data["grading_scheme_note"] if tail.startswith("grading") else " ".join(data["notes"])
    assert "would not show" in words
    assert sum(fc.waits) <= 1


def test_a_refused_read_with_nothing_saved_says_so(fc, archive):
    weighted_course(fc)
    fc.fail(403, path="/api/v1/courses/1001/students/submissions")
    fc.fail(403, path="/api/v1/courses/1001/assignment_groups")
    fc.sync(archive)

    data = saved(archive)
    assert data["groups"] == [] and data["assignments"][0]["comments"] == []
    assert len(data["notes"]) == 2 and "forbidden" in text(archive)


def test_a_refused_assignment_list_does_not_empty_the_grades(fc, archive):
    c = weighted_course(fc)
    fc.sync(archive)
    c.block("assignments")
    fc.sync(archive)

    assert [r["title"] for r in saved(archive)["assignments"]] == ["Essay 1"]
    assert "would not list them" in text(archive)


@pytest.mark.parametrize("kind", ["on_paper", "none", "external_tool"])
def test_work_collected_outside_canvas_is_never_called_missing(fc, archive, kind):
    a = fc.course(1).assignment("Essay 1")
    a.extra, a.result = {"submission_types": [kind]}, {"missing": True}
    fc.sync(archive)

    (row,) = saved(archive)["assignments"]
    assert (row["status"], row["collected_elsewhere"]) == ("not graded", True)
    assert "missing" not in essay(archive) + text(archive)


@pytest.mark.parametrize(("result", "status"), [
    ({"missing": True}, "missing"),
    ({"excused": True}, "excused"),
    ({"workflow_state": "graded"}, "hidden"),
    ({}, "not graded"),
])
def test_status_words(fc, archive, result, status):
    fc.course(1).assignment("Essay 1").result = result
    fc.sync(archive)
    (row,) = saved(archive)["assignments"]
    assert (row["status"], row["score"], row["percent"]) == (status, None, None)


def test_exports_leave_out_scores_comments_and_rubric(fc, archive):
    weighted_course(fc)
    fc.sync(archive)

    made = ["\n".join(make(archive, "FAKE-101", set())) for make in (build_document, build_paste_parts)]
    made.append(str(course_parts(archive, "FAKE-101")))  # the file to upload to a chatbot
    for exported in made:
        assert "Do the problems" in exported and "Points:" in exported
        for private in ("Score:", "Group:", "boundaries", "zebra", "Mostly right", "Stone", "91.5"):
            assert private not in exported


def test_without_private_keeps_a_description_that_mentions_a_score():
    body = "# T\n\nDue: no due date\nScore: 1\n\n<p>x</p>\nScore: rules\n"
    assert without_private(body) == "# T\n\nDue: no due date\n\n<p>x</p>\nScore: rules\n"


def test_a_course_finished_before_this_version_gets_its_grades_once(fc, archive):
    c = weighted_course(fc, active=False)
    c.assignments[0].submit("essay.docx", word_file("words"))
    c.file("slides.pdf")

    def sync() -> None:
        SyncCoursework(fc.connection(), archive, choices=SyncChoices(past_terms=True)).sync()

    sync()
    shutil.rmtree(archive / "FAKE-101" / "assignments")
    (archive / "FAKE-101" / "grades.json").unlink()
    with closing(sqlite3.connect(archive / "index.db")) as db:
        db.execute("drop table done_grades")  # as an index.db made before this version
        db.commit()
    assert c.course_id in stored_courses(archive)  # setup still knows it
    fc.requests.clear()

    sync()
    assert saved(archive)["assignments"][0]["has_comments"] and "boundaries" in essay(archive)
    assert not any("download" in path or "/files" in path or "/pages" in path for _, path in fc.requests)

    fc.requests.clear()
    sync()
    assert count(fc, "/assignment_groups") == 0


def test_a_locked_description_is_kept_when_a_finished_course_gets_its_grades(fc, archive):
    c = weighted_course(fc, active=False)

    def sync() -> None:
        SyncCoursework(fc.connection(), archive, choices=SyncChoices(past_terms=True)).sync()

    sync()
    c.assignments[0].description = None
    with closing(sqlite3.connect(archive / "index.db")) as db:
        db.execute("delete from done_grades")
        db.commit()
    sync()
    assert essay(archive).count("Do the problems") == 1 and essay(archive).count("Score:") == 1


def test_no_grade_reads_when_assignments_were_not_chosen(fc, archive):
    weighted_course(fc)
    SyncCoursework(fc.connection(), archive, choices=SyncChoices(parts={"pages"})).sync()

    assert count(fc, "/assignment_groups") == count(fc, "/students/submissions") == 0
    assert not (archive / "FAKE-101" / "grades.json").exists()


def test_a_scheme_level_without_a_value_does_not_stop_the_sync(fc, archive):
    c = weighted_course(fc)
    c.standard = {"id": 9, "title": "Odd", "grading_scheme": [{"name": "A"}]}
    fc.sync(archive)

    assert "- A: not given" in text(archive)


def test_grade_data_in_an_unexpected_shape_is_reported_and_the_course_still_syncs(fc, archive):
    c = weighted_course(fc)
    c.assignments[0].comments.append("not a comment object")
    c.page("After")
    report = fc.sync(archive)

    assert any("grades" in what for what, _ in report.missed)
    assert essay(archive) and list((archive / "FAKE-101" / "pages").glob("After-*.md"))


def test_unknown_weighting_is_said_and_omitted_work_is_marked(fc, archive):
    c = weighted_course(fc)
    c.weighted = None
    c.assignments[0].extra["omit_from_final_grade"] = True
    fc.sync(archive)

    assert "did not say whether this course uses weights" in text(archive)
    assert "weight 0%" not in text(archive) and "30%" not in essay(archive)
    assert saved(archive)["assignments"][0]["omit_from_final_grade"] is True


def test_finished_courses_stop_being_asked_when_canvas_is_down(fc, archive):
    for n in (1, 2, 3, 4):
        fc.course(n, active=False).assignment("Quiz")

    def sync() -> None:
        SyncCoursework(fc.connection(), archive, choices=SyncChoices(past_terms=True)).sync()

    sync()
    with closing(sqlite3.connect(archive / "index.db")) as db:
        db.execute("delete from done_grades")
        db.commit()
    for c in fc.courses:
        fc.fail(500, path=f"/api/v1/courses/{c.course_id}")
    fc.requests.clear()
    sync()

    assert not any("1003" in path or "1004" in path for _, path in fc.requests)


def page(archive: Path, path: str) -> str:
    return _get(*_client(archive), path)


def test_the_course_page_shows_the_grade_and_links_to_all_scores(fc, archive):
    weighted_course(fc)
    fc.sync(archive)

    body = page(archive, "course/FAKE-101")
    assert "Canvas shows: current 91.5% (A-), final 40.2% (F)" in body
    assert "/item/FAKE-101/grades.md" in body
    assert "drops the 1 lowest" in page(archive, "item/FAKE-101/grades.md")

    (archive / "FAKE-101" / "grades.json").unlink()
    assert "Canvas shows:" not in page(archive, "course/FAKE-101")


def test_the_assignment_page_shows_feedback_as_plain_text(fc, archive):
    c = weighted_course(fc)
    c.assignments[0].comment(PROF, "Dr. Stone", "<b>use</b> <script>alert(1)</script>")
    fc.sync(archive)

    (path,) = (archive / "FAKE-101" / "assignments").glob("Essay 1-*.md")
    body = page(archive, "item/" + quote(path.relative_to(archive).as_posix()))
    assert "Score: 8.0" in body and "Watch your boundaries" in body and "Off by one zebra" in body
    assert "&lt;script&gt;alert(1)" in body and "<script>alert(1)" not in body
