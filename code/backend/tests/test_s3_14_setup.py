"""S3-14 setup choices, bounded estimates, selected sync, and unattended scheduling."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from canvas_getter import cli, schedule, setup
from canvas_getter.canvas_connection import NotAvailable
from canvas_getter.models import CourseEstimate, Discussion
from canvas_getter.search_index import SearchIndex, read_done_courses
from canvas_getter.sync import SyncCoursework
from canvas_getter.user import User
from fakes import TOKEN, UNREACHABLE, URL, FakeCanvas, SetupConnection


def test_available_courses_reads_all_terms_and_estimate_uses_sync_discovery():
    # S3-14 setup: old and current terms are shown; the estimate finds files the way sync does
    # (get_course_items), not the Files list alone, so a modules-only course is counted.
    conn = SetupConnection()

    courses = setup.available_courses(conn)
    estimate = setup.estimate(conn, courses[0])

    assert [course.term for course in courses] == ["2026 Fall", "2026 Spring"]
    assert conn.item_calls == [(1, None)]
    assert conn.file_calls == []  # not the Files-list-only path
    assert estimate.file_count == 2
    assert estimate.total_bytes == 1000
    assert estimate.estimated_seconds is not None


def test_course_estimate_has_defaults_for_existing_model_consumers():
    assert CourseEstimate().course is None


def test_total_for_sums_selected_courses_and_flags_unknowns():
    conn = SetupConnection()
    estimates = setup.estimate_all(conn, conn.courses)  # course 1 ok, course 2 unknown (403)

    both = setup.total_for(estimates)
    only_known = setup.total_for(estimates, selected=[1])
    only_unknown = setup.total_for(estimates, selected=[2])

    assert (both.course_count, both.file_count, both.total_bytes) == (2, 2, 1000)
    assert both.complete is False  # course 2 is unknown
    assert (only_known.course_count, only_known.file_count, only_known.total_bytes) == (1, 2, 1000)
    assert only_known.complete is True and only_known.estimated_seconds is not None
    assert only_unknown.file_count == 0 and only_unknown.complete is False
    assert only_unknown.estimated_seconds is None


def test_setup_groups_courses_by_term_and_saves_selected_choices(tmp_path, monkeypatch, capsys):
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    # course numbers, parts, then "n" to decline the one-file speed probe.
    answers = iter(["1", "files,pages", "n"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    output = capsys.readouterr().out.splitlines()
    assert output[0] == "Scanning 2 courses (this is the slow part; it runs once)..."
    assert output[1] == "2026 Fall"
    assert output[2] == "1. CURRENT: 2 files, 1000 bytes"
    assert output[3] == "2026 Spring"
    assert output[4] == "2. ENDED: unknown (forbidden by the instructor (403))"
    assert "Sync choices saved." in output
    assert conn.fetched == []  # declined: no download
    assert saved == [setup.SyncChoices(courses=[1], parts={"files", "pages"})]


def test_measure_rate_downloads_one_in_scope_file_the_largest_under_the_cap(monkeypatch):
    # #125: the probe downloads one file, the largest the choices would sync up to the cap, so
    # it times the transfer and not only the round trip, and works out bytes per second.
    conn = SetupConnection()
    ticks = iter([0.0, 0.5])  # 900 bytes in 0.5 s -> 1800 bytes/s
    monkeypatch.setattr(setup, "_clock", lambda: next(ticks))
    choices = setup.SyncChoices(courses=[1], parts={"files"})

    rate = setup.measure_rate(conn, [conn.courses[0]], choices)

    assert conn.fetched == [11]  # only the 900-byte file, never also the 100-byte one
    assert rate == pytest.approx(1800.0)


def test_measure_rate_skips_a_course_the_user_did_not_choose():
    # The probe never downloads from a course outside the user's selection.
    conn = SetupConnection()
    choices = setup.SyncChoices(courses=[2], parts={"files"})  # course 2's list is forbidden

    rate = setup.measure_rate(conn, conn.courses, choices)

    assert rate is None
    assert conn.fetched == []  # nothing in scope was downloadable


def test_measure_rate_is_none_when_files_is_not_a_chosen_part():
    # With files turned off there is nothing to probe, so no download happens.
    conn = SetupConnection()
    choices = setup.SyncChoices(courses=[1], parts={"pages"})

    rate = setup.measure_rate(conn, [conn.courses[0]], choices)

    assert rate is None
    assert conn.fetched == []


def test_estimate_all_marks_times_measured_only_with_a_rate():
    conn = SetupConnection()

    rough = setup.estimate_all(conn, conn.courses[:1])
    measured = setup.estimate_all(conn, conn.courses[:1], rate=500.0)

    assert rough[0].rate_measured is False
    assert measured[0].rate_measured is True


def test_cli_setup_probe_downloads_one_file_when_accepted(tmp_path, monkeypatch, capsys):
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    # all courses, "n" to past terms, all parts, then "y" to allow the one-file speed probe.
    answers = iter(["all", "n", "all", "y"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    assert conn.fetched == [11]  # exactly one file, the largest in scope under the cap (#125)
    output = capsys.readouterr().out
    assert "(measured)" in output
    assert saved == [setup.SyncChoices(courses=None, parts=set(setup.SYNC_PARTS))]


def test_blocked_file_list_is_unknown_not_zero():
    # S3-14 setup: a forbidden list cannot be reported as an empty course.
    conn = SetupConnection()

    estimate = setup.estimate(conn, conn.courses[1])

    assert estimate.file_count == 0
    assert estimate.total_bytes == 0
    assert estimate.estimated_seconds is None
    assert "forbidden" in estimate.reason


def test_estimate_all_scans_every_course_and_reports_progress():
    # No time cap: every course is scanned (one full discovery pass), and progress fires per
    # course so a caller can show live "Scanning <course>... N files".
    conn = SetupConnection()
    seen: list[tuple[str, int, int]] = []

    estimates = setup.estimate_all(
        conn, conn.courses,
        progress=lambda est, n, total: seen.append((est.course.code, n, total)))

    assert [e.course.code for e in estimates] == ["CURRENT", "ENDED"]
    assert estimates[0].file_count == 2  # scanned, not skipped by a cap
    assert estimates[1].reason  # course 2 is unknown (403), still reported, not a timeout
    assert seen == [("CURRENT", 1, 2), ("ENDED", 2, 2)]
    assert conn.item_calls == [(1, None), (2, None)]


def test_setup_keeps_the_saved_ocr_setting(tmp_path, monkeypatch):
    # #130: running setup again must not turn OCR back off.
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    answers = iter(["1", "files", "n"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "load_choices", lambda: setup.SyncChoices(ocr=True))
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    assert saved == [setup.SyncChoices(courses=[1], parts={"files"}, ocr=True)]


def test_choices_round_trip_without_changing_the_saved_token(tmp_path):
    user = User(tmp_path / "archive", tmp_path / "config.json")
    user.config_file.write_text(json.dumps({"url": "https://canvas.example", "token": TOKEN}))
    choices = setup.SyncChoices(courses=[1], parts={"pages", "files"}, schedule="weekly")

    user.save_choices(choices)

    saved = json.loads(user.config_file.read_text())
    assert saved["token"] == TOKEN
    assert saved["choices"] == {
        "courses": [1], "parts": ["files", "pages"], "schedule": "weekly", "ocr": False,
        "past_terms": False,  # #115
    }
    assert user.load_choices() == choices


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="file modes differ on Windows")
def test_choices_keep_the_config_owner_only(tmp_path):
    user = User(tmp_path / "archive", tmp_path / "config.json")
    user.config_file.write_text(json.dumps({"url": "https://canvas.example", "token": TOKEN}))
    user.save_choices(setup.SyncChoices())

    assert stat.S_IMODE(user.config_file.stat().st_mode) == 0o600


def test_an_old_config_without_choices_keeps_todays_sync_defaults(tmp_path):
    user = User(tmp_path / "archive", tmp_path / "config.json")
    user.config_file.write_text(json.dumps({"url": "https://canvas.example", "token": TOKEN}))

    assert user.load_choices() == setup.SyncChoices()


def test_selected_sync_skips_unchosen_courses_and_reports_a_missing_choice(archive):
    conn = SetupConnection()
    choices = setup.SyncChoices(courses=[1, 99], parts=set())

    report = SyncCoursework(conn, archive, choices=choices).sync()

    assert conn.item_calls == [(1, set())]
    assert [course.course_id for course in report.courses] == [1]
    # course 99 is in no term at all, so it stays missed; course 1 is active and still syncs.
    assert report.missed == [("course 99", "chosen course is no longer available in Canvas")]


def test_a_chosen_course_from_a_past_term_is_synced(archive):
    # #132: setup lists every term, so a course ticked from last term must really be synced,
    # not reported as "not active". All-current-courses (None) still means only current ones.
    with FakeCanvas() as fc:
        old = fc.course(1, term="2025 Fall", active=False)
        old.page("Old syllabus")
        fc.course(2, term="2026 Spring").page("Welcome")
        chosen = SyncCoursework(fc.connection(), archive / "chosen",
                                choices=setup.SyncChoices(courses=[1001])).sync()
        current = SyncCoursework(fc.connection(), archive / "current",
                                 choices=setup.SyncChoices(courses=None)).sync()
    assert [c.code for c in chosen.courses] == ["FAKE-101"] and chosen.missed == []
    assert (archive / "chosen" / "FAKE-101" / "pages").is_dir()
    assert [c.code for c in current.courses] == ["FAKE-202"]


def test_inactive_chosen_course_downloads_once_then_is_skipped(archive):
    # S3-14: a picked past-term course is not in the active term, so it is resolved against all
    # terms, downloaded once on the first sync, then skipped on later syncs (it will not change
    # again) without being re-fetched or reported missed.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        active.file("current.pdf", listed=True)
        past = fc.course(2, term="2026 Spring", active=False)
        past_file = past.file("old.pdf", listed=True)
        choices = setup.SyncChoices(courses=[active.course_id, past.course_id])

        first = SyncCoursework(fc.connection(), archive, choices=choices).sync()

        # both courses synced on the first run; the past course's file was downloaded
        assert {c.course_id for c in first.courses} == {active.course_id, past.course_id}
        first_downloads = [p for _, p in fc.requests if p == f"/files/{past_file.file_id}/download"]
        assert first_downloads == [f"/files/{past_file.file_id}/download"]
        assert first.missed == []

        fc.requests.clear()
        second = SyncCoursework(fc.connection(), archive, choices=choices).sync()

        # the active course still syncs; the past course is skipped, not re-fetched, not missed
        assert [c.course_id for c in second.courses] == [active.course_id]
        assert all(p != f"/files/{past_file.file_id}/download" for _, p in fc.requests)
        assert f"/api/v1/courses/{past.course_id}/files" not in [p for _, p in fc.requests]
        assert second.missed == []


def test_active_chosen_course_syncs_every_run(archive):
    # S3-14: an active chosen course keeps syncing on every run, unchanged by the one-time rule.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        a_file = active.file("week1.pdf", listed=True)
        choices = setup.SyncChoices(courses=[active.course_id])

        SyncCoursework(fc.connection(), archive, choices=choices).sync()
        fc.requests.clear()
        second = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    assert [c.course_id for c in second.courses] == [active.course_id]
    # the active course is read again on the second run (its items list is fetched)
    assert f"/api/v1/courses/{active.course_id}/files" in [p for _, p in fc.requests]
    # a_file is unchanged, so it is not downloaded again, but the course itself is still synced
    assert all(path != f"/files/{a_file.file_id}/download" for _, path in fc.requests)
    assert not SearchIndex(archive / "index.db").is_course_done(active.course_id)  # never "done"


def test_nonexistent_chosen_course_is_still_reported_missed(archive):
    # S3-14: a chosen id in no term at all (never active, never past) is still reported missed.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        active.file("week1.pdf", listed=True)
        choices = setup.SyncChoices(courses=[active.course_id, 9999])

        report = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    assert [c.course_id for c in report.courses] == [active.course_id]
    assert report.missed == [
        ("course 9999", "chosen course is no longer available in Canvas")]


def _downloads(fc: FakeCanvas, *files) -> list[str]:
    wanted = {f"/files/{f.file_id}/download" for f in files}
    return [path for _, path in fc.requests if path in wanted]


def test_past_terms_choice_downloads_every_past_course_once(archive):
    # #115: setup's "download all your past terms too? (one time)" is SyncChoices(past_terms=True).
    # With courses=None every active course still syncs each run, and every past-term course
    # (here "2026 Winter" and "2026 Spring") is downloaded on the first sync, then skipped.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        active.file("now.pdf", listed=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        winter_file = winter.file("winter.txt", data=b"w" * 300, listed=True)
        spring = fc.course(3, term="2026 Spring", active=False)
        spring_file = spring.file("spring.pdf", listed=True)
        choices = setup.SyncChoices(past_terms=True)

        first = SyncCoursework(fc.connection(), archive, choices=choices).sync()

        assert [c.course_id for c in first.courses] == [
            active.course_id, winter.course_id, spring.course_id]
        assert _downloads(fc, winter_file, spring_file) == [
            f"/files/{winter_file.file_id}/download", f"/files/{spring_file.file_id}/download"]
        assert first.missed == []

        fc.requests.clear()
        second = SyncCoursework(fc.connection(), archive, choices=choices).sync()

        assert [c.course_id for c in second.courses] == [active.course_id]
        touched = {path for _, path in fc.requests}
        assert not any(f"/courses/{course.course_id}/" in path
                       for path in touched for course in (winter, spring))
        assert second.missed == []
    # what the one-time download saved is recorded for setup (#114)
    stored = setup.stored_courses(archive)
    assert set(stored) == {winter.course_id, spring.course_id}
    assert (stored[winter.course_id].file_count, stored[winter.course_id].total_bytes) == (1, 300)
    assert stored[winter.course_id].parts == frozenset(setup.SYNC_PARTS)


def test_without_past_terms_a_past_course_is_never_synced(archive):
    # The default (past_terms False, courses None) is the sync from before: active courses only.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        winter_file = winter.file("winter.pdf", listed=True)

        report = SyncCoursework(fc.connection(), archive, choices=setup.SyncChoices()).sync()

    assert [c.course_id for c in report.courses] == [active.course_id]
    assert _downloads(fc, winter_file) == []
    assert setup.stored_courses(archive) == {}


def test_a_past_course_with_a_failed_download_is_tried_again(archive):
    # Failure path: Canvas could not be reached for one file of the past course, so the course is
    # not "fully stored". The next sync fetches it again; only then is it marked done and skipped.
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        winter_file = winter.file("winter.pdf", listed=True)
        fc.fail(UNREACHABLE, path=f"/files/{winter_file.file_id}/download")
        choices = setup.SyncChoices(past_terms=True)

        first = SyncCoursework(fc.connection(), archive, choices=choices).sync()
        assert [name for name, _ in first.missed] == ["winter.pdf"]
        assert setup.stored_courses(archive) == {}

        fc._faults.clear()  # Canvas is reachable again
        fc.requests.clear()
        second = SyncCoursework(fc.connection(), archive, choices=choices).sync()
        assert winter.course_id in [c.course_id for c in second.courses]
        assert _downloads(fc, winter_file) == [f"/files/{winter_file.file_id}/download"]
        assert set(setup.stored_courses(archive)) == {winter.course_id}

        third = SyncCoursework(fc.connection(), archive, choices=choices).sync()
        assert winter.course_id not in [c.course_id for c in third.courses]


def _tried_again_after(fc: FakeCanvas, archive, winter) -> None:
    """The first sync left `winter` not fully stored; once Canvas answers, it is fetched again."""
    choices = setup.SyncChoices(past_terms=True)
    assert setup.stored_courses(archive) == {}
    fc._faults.clear()
    again = SyncCoursework(fc.connection(), archive, choices=choices).sync()
    assert winter.course_id in [c.course_id for c in again.courses]
    assert set(setup.stored_courses(archive)) == {winter.course_id}


def test_a_past_course_whose_submission_could_not_be_read_is_tried_again(archive):
    # Failure path: Canvas could not be reached for a submission of the "2026 Winter" course.
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        homework = winter.assignment("Homework 1")
        # #149: the bulk read, and the one-at-a-time read the sync falls back to
        fc.fail(UNREACHABLE, path=f"/api/v1/courses/{winter.course_id}/students/submissions")
        fc.fail(UNREACHABLE,
                path=f"/api/v1/courses/{winter.course_id}/assignments/{homework.assignment_id}/submissions/self")

        first = SyncCoursework(fc.connection(), archive, choices=setup.SyncChoices(past_terms=True)).sync()
        assert [name for name, _ in first.missed] == ["Homework 1 (submission)"]
        _tried_again_after(fc, archive, winter)


def test_a_past_course_with_a_part_that_kept_failing_is_tried_again(archive):
    # Failure path: the "2026 Winter" course's pages could not be listed after every retry.
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        winter.page("Welcome")
        fc.fail(UNREACHABLE, path=f"/api/v1/courses/{winter.course_id}/pages")

        first = SyncCoursework(fc.connection(), archive, choices=setup.SyncChoices(past_terms=True)).sync()
        assert first.part_outcomes[(winter.code, "pages")][0] == "error"
        _tried_again_after(fc, archive, winter)


def test_a_blocked_file_does_not_stop_a_past_course_counting_as_stored(archive):
    # A 403 file will never download, so it must not make the course be fetched every run.
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        blocked = winter.file("secret.pdf", listed=True)
        fc.fail(403, path=f"/files/{blocked.file_id}/download")

        SyncCoursework(fc.connection(), archive, choices=setup.SyncChoices(past_terms=True)).sync()

    assert setup.stored_courses(archive)[winter.course_id].file_count == 0


def test_turning_a_part_on_later_downloads_a_stored_past_course_once_more(archive):
    # A past course stored with files only has no pages yet; adding pages fetches it once more.
    with FakeCanvas() as fc:
        fc.course(1, term="2026 Fall", active=True)
        winter = fc.course(2, term="2026 Winter", active=False)
        winter.page("Welcome")
        only_files = setup.SyncChoices(parts={"files"}, past_terms=True)
        with_pages = setup.SyncChoices(parts={"files", "pages"}, past_terms=True)

        SyncCoursework(fc.connection(), archive, choices=only_files).sync()
        again = SyncCoursework(fc.connection(), archive, choices=only_files).sync()
        widened = SyncCoursework(fc.connection(), archive, choices=with_pages).sync()
        after = SyncCoursework(fc.connection(), archive, choices=with_pages).sync()

    assert winter.course_id not in [c.course_id for c in again.courses]
    assert winter.course_id in [c.course_id for c in widened.courses]
    assert winter.course_id not in [c.course_id for c in after.courses]
    assert setup.stored_courses(archive)[winter.course_id].parts == frozenset({"files", "pages"})


def test_a_failed_all_terms_listing_is_reported_and_active_courses_still_sync(archive):
    # Failure path: the all-terms list cannot be read, so past courses cannot be found this run.
    # It is reported plainly; the active course still syncs, and nothing is marked done.
    with FakeCanvas() as fc:
        active = fc.course(1, term="2026 Fall", active=True)
        fc.course(2, term="2026 Winter", active=False)
        conn = fc.connection()
        real_get_courses = conn.get_courses

        def no_all_terms(term=None, all_terms=False):
            if all_terms:
                raise NotAvailable("forbidden by the instructor (403)")
            return real_get_courses(term)

        conn.get_courses = no_all_terms
        report = SyncCoursework(conn, archive, choices=setup.SyncChoices(past_terms=True)).sync()

    assert [c.course_id for c in report.courses] == [active.course_id]
    assert report.missed == [("past-term course list", "forbidden by the instructor (403)")]
    assert setup.stored_courses(archive) == {}


def test_past_terms_choice_round_trips_and_a_bad_value_is_off(tmp_path):
    user = User(tmp_path / "archive", tmp_path / "config.json")
    user.config_file.write_text(json.dumps({"url": "https://canvas.example", "token": TOKEN}))

    user.save_choices(setup.SyncChoices(past_terms=True))
    assert json.loads(user.config_file.read_text())["choices"]["past_terms"] is True
    assert user.load_choices().past_terms is True

    config = json.loads(user.config_file.read_text())
    config["choices"]["past_terms"] = "yes"  # hand-edited or damaged: not a real True
    user.config_file.write_text(json.dumps(config))
    assert user.load_choices().past_terms is False
    assert setup.SyncChoices(past_terms="yes").past_terms is False  # type: ignore[arg-type]


def test_setup_scan_serves_a_stored_past_course_from_the_archive(tmp_path):
    # #114: a past course already fully stored is not scanned in Canvas again. Its estimate is
    # the stored count and bytes, marked stored, with no time, and the probe never sees it.
    archive = tmp_path / "Canvas Getter"
    SearchIndex(archive / "index.db").mark_course_done(2, file_count=3, total_bytes=4500,
                                                       parts=setup.SYNC_PARTS)
    conn = SetupConnection()  # course 2's content is forbidden: a Canvas scan would be "unknown"

    estimates, files_by_course = setup.scan_courses(
        conn, conn.courses, stored=setup.stored_courses(archive))

    assert conn.item_calls == [(1, None)]  # course 2 was not asked for
    ended = estimates[1]
    assert (ended.file_count, ended.total_bytes, ended.stored) == (3, 4500, True)
    assert ended.estimated_seconds is None and ended.reason == ""
    assert estimates[0].stored is False
    assert 2 not in files_by_course
    retimed = setup.retime(estimates, rate=500.0)
    assert retimed[1].stored is True and retimed[1].estimated_seconds is None
    total = setup.total_for(estimates, selected=[2])
    assert (total.file_count, total.total_bytes, total.estimated_seconds, total.complete) == (
        3, 4500, None, True)


def test_stored_courses_is_empty_before_any_sync_and_creates_nothing(tmp_path):
    # Failure path: first-run setup has no archive yet. Nothing is stored, nothing is created.
    archive = tmp_path / "Canvas Getter"

    assert setup.stored_courses(archive) == {}
    assert not archive.exists()
    archive.mkdir()
    (archive / "index.db").write_bytes(b"not a database")
    assert setup.stored_courses(archive) == {}


def test_stored_courses_leaves_out_an_active_course_and_an_unfinished_one(tmp_path):
    archive = tmp_path / "Canvas Getter"
    index = SearchIndex(archive / "index.db")
    index.mark_course_done(2, file_count=1, total_bytes=10, parts={"files"})
    index.mark_course_done(5, file_count=1, total_bytes=10, parts={"files"})

    assert set(setup.stored_courses(archive, active_ids={5})) == {2}
    assert setup.estimate_all(SetupConnection(), SetupConnection().courses[1:],
                              stored={})[0].reason  # not stored: scanned (and forbidden)


def test_an_index_from_the_first_done_courses_version_is_upgraded(tmp_path):
    # An index.db made by the first done_courses (no counts or parts): setup reads it as nothing
    # stored, and the sync's index adds the new columns, so that course is fetched once more.
    import sqlite3

    index_path = tmp_path / "index.db"
    db = sqlite3.connect(index_path)
    db.execute("create table done_courses (course_id integer primary key, done_at text not null)")
    db.execute("insert into done_courses values (7, '2026-12-01T00:00:00+00:00')")
    db.commit()
    db.close()

    assert read_done_courses(index_path) == {}
    assert SearchIndex(index_path).done_courses()[7].parts == frozenset()
    assert read_done_courses(index_path)[7].file_count == 0


def test_cli_setup_shows_a_stored_course_as_already_saved_without_scanning_it(
        tmp_path, monkeypatch, capsys):
    # #114 wiring: `canvas-getter setup` passes the archive's stored courses to the scan.
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    SearchIndex(user.storage_path / "index.db").mark_course_done(
        2, file_count=3, total_bytes=4500, parts=setup.SYNC_PARTS)
    saved = []
    answers = iter(["all", "n", "all", "n"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    assert "2. ENDED: 3 files, 4500 bytes (already saved)" in capsys.readouterr().out.splitlines()
    assert conn.item_calls == [(1, None)]
    assert saved[0].past_terms is False


def test_cli_setup_saves_yes_to_past_terms(tmp_path, monkeypatch):
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    answers = iter(["all", "y", "all", "n"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    assert saved == [setup.SyncChoices(courses=None, parts=set(setup.SYNC_PARTS), past_terms=True)]


def test_a_part_that_is_not_chosen_is_never_requested_from_canvas():
    # This exercises the Canvas boundary, so deleting its parts filter makes the test fail.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.assignment("Homework")
        course.page("Welcome")
        course.file("week1.pdf")
        items = fc.connection().get_course_items(course.as_course(), parts={"assignments"})

    paths = [path for _, path in fc.requests]
    assert [item.title for item in items] == ["Homework"]
    assert "/api/v1/courses/1001/assignments" in paths
    assert "/api/v1/courses/1001/pages" not in paths
    assert "/api/v1/courses/1001/files" not in paths


def test_a_chosen_part_filter_still_applies_when_sync_shares_its_worker_pool(archive):
    # The sync hands the connection its worker pool. The pool path reads every part, so a
    # partial choice must still take the filtered path: removing that guard fails this test.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.assignment("Homework")
        course.page("Welcome")
        course.file("week1.pdf")
        choices = setup.SyncChoices(courses=[course.course_id], parts={"assignments"})

        report = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    paths = [path for _, path in fc.requests]
    assert "/api/v1/courses/1001/assignments" in paths
    assert "/api/v1/courses/1001/pages" not in paths
    assert "/api/v1/courses/1001/files" not in paths
    assert [item.title for item in report.courses[0].items] == ["Homework"]


def test_list_course_files_reads_the_files_list_without_downloading():
    # S3-14 setup's Files-list GET: names and sizes for the estimate, never a file's bytes.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.file("week1.pdf", b"x" * 300)
        course.file("week2.pdf", b"y" * 700)
        files = fc.connection().list_course_files(course.as_course())

    paths = [path for _, path in fc.requests]
    assert [(f.file_name, f.size) for f in files] == [("week1.pdf", 300), ("week2.pdf", 700)]
    assert "/api/v1/courses/1001/files" in paths
    assert not [path for path in paths if path.endswith("/download")]


def test_list_course_files_on_a_switched_off_files_tab_is_empty_and_marked_blocked():
    # A hidden Files tab answers 403: no files, and the connection says why, so the estimate
    # can call the course unknown rather than empty.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.file("week1.pdf")
        course.block("files")
        connection = fc.connection()
        files = connection.list_course_files(course.as_course())

    assert files == []
    assert connection.part_results["files"].startswith("blocked: ")


def test_submissions_can_be_selected_without_saving_assignment_text(archive):
    # S3-14 treats submissions as a selectable part, not as an assignments-only sub-option.
    with FakeCanvas() as fc:
        course = fc.course(1)
        assignment = course.assignment("Homework")
        attachment = assignment.submit("answer.pdf", b"my answer")
        choices = setup.SyncChoices(courses=[course.course_id], parts={"submissions"})

        report = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    assert f"FAKE-101/submissions/Homework-answer-{attachment.file_id}.pdf" in report.entries
    assert not (archive / "FAKE-101" / "assignments").exists()


def test_discussions_are_not_fetched_when_the_part_is_not_chosen():
    # #73 + S3-14: discussions must be deselectable. With discussions out of the chosen parts,
    # get_course_items never calls the discussion_topics route and returns no discussion items.
    # Deleting the "discussions" guard in get_course_items makes this test fail.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.page("Welcome")
        course.discussion("Week 1 intro")
        items = fc.connection().get_course_items(course.as_course(), parts={"pages"})

    paths = [path for _, path in fc.requests]
    assert not any(isinstance(item, Discussion) for item in items)
    assert "/api/v1/courses/1001/discussion_topics" not in paths


def test_a_deselected_discussions_sync_saves_no_discussion(archive):
    # The Canvas boundary filters discussions out, so sync's else-branch never receives a
    # Discussion and saves none. Removing the filter would save the topic here and fail.
    with FakeCanvas() as fc:
        course = fc.course(1)
        course.page("Welcome")
        course.discussion("Week 1 intro")
        choices = setup.SyncChoices(courses=[course.course_id], parts={"pages"})

        report = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    paths = [path for _, path in fc.requests]
    assert "/api/v1/courses/1001/discussion_topics" not in paths
    assert not any(isinstance(item, Discussion) for item in report.courses[0].items)
    assert not any("discussion" in entry.lower() for entry in report.entries)


def test_interpreter_path_does_not_resolve_a_venv_symlink(tmp_path, monkeypatch):
    # A venv's bin/python is a symlink to the base interpreter. interpreter_path must return
    # sys.executable as-is: resolving it would follow the symlink out of the venv, and the
    # scheduled "python -m canvas_getter sync" would fail with "No module named canvas_getter".
    base = tmp_path / "python-real"
    base.write_text("")
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    venv_python = venv_bin / "python"
    try:
        venv_python.symlink_to(base)
    except (OSError, NotImplementedError):
        pytest.skip("this OS account cannot make symbolic links")
    monkeypatch.setattr(schedule.sys, "executable", str(venv_python))

    result = schedule.interpreter_path()

    assert result == Path(str(venv_python))
    assert result != base  # not resolved to the symlink target


@pytest.fixture
def scheduled_home(tmp_path, monkeypatch):
    commands: list[list[str]] = []
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path)
    monkeypatch.setattr(schedule, "interpreter_path", lambda: Path("/opt/canvas-getter/bin/python"))
    monkeypatch.setattr(schedule, "_run", lambda args: commands.append(args))
    # never the crontab of whoever runs the tests: enable and disable look in it for an old BARD line
    monkeypatch.setattr(schedule, "_read_crontab", lambda: "")
    monkeypatch.setattr(schedule, "_write_crontab", lambda content: None)
    return tmp_path, commands


def test_quiet_sync_lock_rejects_an_overlapping_run(tmp_path, monkeypatch):
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(tmp_path / ".canvas-getter" / "config.json"))

    first = schedule.acquire_lock()
    assert first is not None
    assert schedule.acquire_lock() is None
    schedule.release_lock(first)
    second = schedule.acquire_lock()
    assert second is not None
    schedule.release_lock(second)


def test_cli_quiet_sync_reports_an_overlap_without_calling_canvas(tmp_path, monkeypatch, capsys):
    config = tmp_path / ".canvas-getter" / "config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"url": URL, "token": TOKEN}))
    user = User(tmp_path / "archive", config)
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(config))
    monkeypatch.setattr(cli, "User", lambda: user)
    lock = schedule.acquire_lock()
    assert lock is not None

    with FakeCanvas() as fc:
        assert cli.main(["sync", "--quiet"]) == 0

    assert capsys.readouterr().out == "already running\n"
    assert fc.requests == []
    schedule.release_lock(lock)


def test_cli_quiet_sync_omits_live_progress_but_writes_coverage(tmp_path, monkeypatch, capsys):
    config = tmp_path / ".canvas-getter" / "config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"url": URL, "token": TOKEN}))
    user = User(tmp_path / "archive", config)
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(config))
    monkeypatch.setattr(cli, "User", lambda: user)

    with FakeCanvas() as fc:
        fc.course(1).page("Welcome")
        assert cli.main(["sync", "--quiet"]) == 0

    output = capsys.readouterr().out
    assert "Course 1 of 1" not in output
    assert "reading pages" not in output
    assert "Coverage" in output
    assert TOKEN not in output


def test_schedule_off_removes_an_entry_even_after_disconnect(tmp_path, monkeypatch, capsys):
    user = User(tmp_path / "archive", tmp_path / ".canvas-getter" / "config.json")
    monkeypatch.setattr(cli, "User", lambda: user)
    removed: list[bool] = []
    monkeypatch.setattr(schedule, "disable", lambda: removed.append(True))
    monkeypatch.setattr(schedule, "status", lambda: "off")

    assert cli.main(["schedule", "off"]) == 0

    assert removed == [True]
    assert capsys.readouterr().out == "off\n"


def test_linux_schedule_writes_owner_only_files_without_a_token(scheduled_home, monkeypatch):
    home, commands = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: True)

    schedule.enable("daily")

    service = home / ".config/systemd/user/canvas-getter-sync.service"
    timer = home / ".config/systemd/user/canvas-getter-sync.timer"
    log = home / ".canvas-getter/sync.log"
    text = service.read_text() + timer.read_text()
    interpreter = str(schedule.interpreter_path())
    assert f'{schedule._systemd_quote(interpreter)} -m canvas_getter sync --quiet' in text
    assert TOKEN not in text and TOKEN not in log.read_text()
    if sys.platform != "win32":  # POSIX file modes do not apply on Windows
        assert stat.S_IMODE(log.stat().st_mode) == 0o600
    assert commands == [["systemctl", "--user", "daemon-reload"],
                        ["systemctl", "--user", "enable", "--now", "canvas-getter-sync.timer"]]


def test_scheduler_failure_does_not_report_an_enabled_entry(scheduled_home, monkeypatch):
    _, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: True)

    def rejected(_args):
        raise OSError("scheduler command failed")
    monkeypatch.setattr(schedule, "_run", rejected)

    with pytest.raises(OSError, match="scheduler command failed"):
        schedule.enable("daily")

    assert schedule.status() == "off"


def test_enable_cleans_up_unit_files_when_systemctl_fails(scheduled_home, monkeypatch):
    # A failed enable must not leave a half-installed timer or service behind.
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: True)

    def rejected(_args):
        raise OSError("scheduler command failed")
    monkeypatch.setattr(schedule, "_run", rejected)

    with pytest.raises(OSError, match="scheduler command failed"):
        schedule.enable("daily")

    assert not (home / ".config/systemd/user/canvas-getter-sync.service").exists()
    assert not (home / ".config/systemd/user/canvas-getter-sync.timer").exists()


def test_disable_removes_unit_files_even_when_systemctl_fails(scheduled_home, monkeypatch):
    # off must remove the files and still surface the command failure to the caller.
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: True)
    service = home / ".config/systemd/user/canvas-getter-sync.service"
    timer = home / ".config/systemd/user/canvas-getter-sync.timer"
    service.parent.mkdir(parents=True)
    service.write_text("stale")
    timer.write_text("stale")

    def rejected(_args):
        raise OSError("scheduler command failed")
    monkeypatch.setattr(schedule, "_run", rejected)

    with pytest.raises(OSError, match="scheduler command failed"):
        schedule.disable()

    assert not service.exists() and not timer.exists()


def test_mac_and_windows_schedulers_use_the_absolute_interpreter(scheduled_home, monkeypatch):
    home, commands = scheduled_home
    interpreter = str(schedule.interpreter_path())
    monkeypatch.setattr(schedule, "system_name", lambda: "Darwin")
    schedule.enable("weekly")
    assert interpreter in (home / "Library/LaunchAgents/com.canvas-getter.sync.plist").read_text()

    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")
    schedule.enable("daily")
    assert any(command[:2] == ["schtasks", "/Create"] for command in commands)
    assert all(TOKEN not in " ".join(command) for command in commands)

    create = next(command for command in commands if command[:2] == ["schtasks", "/Create"])
    assert "/XML" in create and "/F" in create
    xml_file = home / ".canvas-getter/canvas-getter-sync.xml"
    assert Path(create[create.index("/XML") + 1]) == xml_file
    xml = xml_file.read_text(encoding="utf-16")
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
    assert interpreter in xml
    assert TOKEN not in xml


def test_schedule_status_reports_a_missing_interpreter_and_off_removes_entry(scheduled_home, monkeypatch):
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: False)
    monkeypatch.setattr(schedule, "_read_crontab", lambda: "")
    written: list[str] = []
    monkeypatch.setattr(schedule, "_write_crontab", written.append)

    schedule.enable("weekly")
    assert "interpreter missing" in schedule.status()
    schedule.disable()

    assert schedule.status() == "off"
    assert written[-1] == ""


def test_weekly_windows_task_uses_a_weekly_trigger(scheduled_home, monkeypatch):
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")

    schedule.enable("weekly")

    xml = (home / ".canvas-getter/canvas-getter-sync.xml").read_text(encoding="utf-16")
    assert "<ScheduleByWeek>" in xml and "<Monday/>" in xml
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml


def test_disable_removes_the_macos_and_windows_entries(scheduled_home, monkeypatch):
    home, commands = scheduled_home
    plist = home / "Library/LaunchAgents/com.canvas-getter.sync.plist"

    monkeypatch.setattr(schedule, "system_name", lambda: "Darwin")
    schedule.enable("daily")
    assert plist.exists()
    schedule.disable()
    assert not plist.exists()
    assert ["launchctl", "unload", str(plist)] in commands

    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")
    monkeypatch.setattr(schedule, "_windows_task_exists", lambda: True)
    schedule.disable()
    assert ["schtasks", "/Delete", "/TN", "Canvas Getter Sync", "/F"] in commands


def test_enable_rejects_a_bad_interval_and_an_unsupported_os(scheduled_home, monkeypatch):
    with pytest.raises(ValueError, match="daily or weekly"):
        schedule.enable("hourly")

    monkeypatch.setattr(schedule, "system_name", lambda: "Plan9")
    with pytest.raises(OSError, match="not supported on Plan9"):
        schedule.enable("daily")


def test_crontab_fallback_writes_and_clears_a_tagged_line(scheduled_home, monkeypatch):
    # No user systemd: enable writes a tagged crontab line through the real _set_crontab, and
    # disable removes exactly that line, leaving any other crontab entries alone.
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: False)
    crontab = {"text": "0 9 * * * other-job\n"}
    monkeypatch.setattr(schedule, "_read_crontab", lambda: crontab["text"])
    monkeypatch.setattr(schedule, "_write_crontab", lambda content: crontab.update(text=content))

    schedule.enable("daily")
    assert "# canvas-getter-sync" in crontab["text"]
    assert "0 8 * * *" in crontab["text"]
    assert "other-job" in crontab["text"]  # untouched

    schedule.disable()
    assert "# canvas-getter-sync" not in crontab["text"]
    assert "other-job" in crontab["text"]


def test_small_helpers_read_the_environment(monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    assert schedule.home_dir() == Path("/home/someone")
    assert schedule.interpreter_path().is_absolute()
    assert isinstance(schedule.system_name(), str) and schedule.system_name()


def test_run_helper_raises_on_a_failing_command(monkeypatch):
    class Result:
        def __init__(self, code): self.returncode = code
    calls = []
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: calls.append(a) or Result(0))
    schedule._run(["true"])  # returncode 0: no raise
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(1))
    with pytest.raises(OSError, match="scheduler command failed"):
        schedule._run(["false"])


def test_has_user_systemd_checks_systemctl(monkeypatch):
    class Result:
        def __init__(self, code): self.returncode = code
    monkeypatch.setattr(schedule.shutil, "which", lambda _: None)
    assert schedule._has_user_systemd() is False
    monkeypatch.setattr(schedule.shutil, "which", lambda _: "/usr/bin/systemctl")
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(0))
    assert schedule._has_user_systemd() is True
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(4))
    assert schedule._has_user_systemd() is False


def test_crontab_read_and_write_go_through_subprocess(monkeypatch):
    class Result:
        def __init__(self, code, out=""): self.returncode, self.stdout = code, out
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(0, "0 9 * * * job\n"))
    assert "job" in schedule._read_crontab()
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(1))
    assert schedule._read_crontab() == ""  # no crontab yet
    captured = {}
    def fake_write(*a, **k):
        captured["input"] = k.get("input")
        return Result(0)
    monkeypatch.setattr(schedule.subprocess, "run", fake_write)
    schedule._write_crontab("line\n")
    assert captured["input"] == "line\n"
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **k: Result(1))
    with pytest.raises(OSError, match="crontab"):
        schedule._write_crontab("line\n")


def test_macos_enable_cleans_up_plist_on_failure(scheduled_home, monkeypatch):
    home, _ = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Darwin")
    monkeypatch.setattr(schedule, "_run", lambda _args: (_ for _ in ()).throw(OSError("launchctl failed")))

    with pytest.raises(OSError, match="launchctl failed"):
        schedule.enable("daily")

    assert not (home / "Library/LaunchAgents/com.canvas-getter.sync.plist").exists()


def test_disable_runs_the_systemd_teardown_when_it_succeeds(scheduled_home, monkeypatch):
    home, commands = scheduled_home
    monkeypatch.setattr(schedule, "system_name", lambda: "Linux")
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: True)
    schedule.enable("daily")

    schedule.disable()

    assert ["systemctl", "--user", "disable", "--now", "canvas-getter-sync.timer"] in commands
    assert ["systemctl", "--user", "daemon-reload"] in commands
    assert not (home / ".config/systemd/user/canvas-getter-sync.timer").exists()


def test_windows_disable_surfaces_a_failure(scheduled_home, monkeypatch):
    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")
    monkeypatch.setattr(schedule, "_windows_task_exists", lambda: True)
    monkeypatch.setattr(schedule, "_run", lambda _args: (_ for _ in ()).throw(OSError("schtasks failed")))

    with pytest.raises(OSError, match="schtasks failed"):
        schedule.disable()


def test_read_state_rejects_a_bad_value(scheduled_home, monkeypatch):
    # A schedule.json with an invalid interval reads as off, not as a broken schedule.
    schedule._state_path().parent.mkdir(parents=True, exist_ok=True)
    schedule._state_path().write_text('{"every": "hourly", "interpreter": "/x"}')
    assert schedule.status() == "off"


def test_state_dir_tolerates_a_filesystem_without_chmod(scheduled_home, monkeypatch):
    # On a filesystem that cannot set POSIX modes, chmod raises OSError; the state dir and log
    # are still created rather than the call failing.
    monkeypatch.setattr(schedule.os, "chmod", lambda *a, **k: (_ for _ in ()).throw(OSError("no chmod")))
    log = schedule._log_path()  # exercises _ensure_state_dir and _log_path chmod fallbacks
    assert log.exists()


def test_stale_lock_with_a_dead_pid_is_reclaimed(tmp_path, monkeypatch):
    # #111/#4: a crashed quiet sync leaves sync.lock behind. The next run must notice the stored
    # pid is gone, drop the stale lock and take it, so one crash does not disable auto-sync
    # forever. Without the staleness check, acquire_lock returns None here and the test fails.
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(tmp_path / ".canvas-getter" / "config.json"))
    lock_file = schedule._ensure_state_dir() / "sync.lock"
    lock_file.write_text("999999")  # a pid that is not running

    monkeypatch.setattr(schedule, "_process_alive", lambda pid: False)  # pid 999999 is gone

    lock = schedule.acquire_lock()

    assert lock is not None
    assert lock_file.read_text() == str(os.getpid())  # retaken by this process
    schedule.release_lock(lock)


def test_live_pid_lock_is_still_respected(tmp_path, monkeypatch):
    # The fix must not steal a lock a live process holds: a lock whose pid is alive still blocks
    # an overlapping run, exactly as before.
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(tmp_path / ".canvas-getter" / "config.json"))
    lock_file = schedule._ensure_state_dir() / "sync.lock"
    lock_file.write_text("4242")

    monkeypatch.setattr(schedule, "_process_alive", lambda pid: True)  # pid 4242 is alive

    assert schedule.acquire_lock() is None
    assert lock_file.read_text() == "4242"  # untouched


def test_corrupt_lock_file_is_treated_as_stale(tmp_path, monkeypatch):
    # An empty or non-integer lock file cannot name a live process, so it must not disable sync
    # forever: it is reclaimed like a dead-pid lock.
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(tmp_path / ".canvas-getter" / "config.json"))
    lock_file = schedule._ensure_state_dir() / "sync.lock"
    lock_file.write_text("")

    lock = schedule.acquire_lock()

    assert lock is not None
    assert lock_file.read_text() == str(os.getpid())
    schedule.release_lock(lock)


def test_windows_schedule_off_succeeds_when_no_task_exists(tmp_path, monkeypatch):
    # #111/#5: on Windows, schtasks /Delete exits non-zero when the task is absent, which used
    # to make disable() re-raise and never record 'off'. A missing task must count as already
    # off: disable succeeds and runs no /Delete. Without the fix, disable raises here.
    deletes: list[list[str]] = []
    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")
    monkeypatch.setattr(schedule, "_windows_task_exists", lambda: False)  # no task present
    monkeypatch.setattr(schedule, "_run", lambda args: deletes.append(args))
    monkeypatch.setattr(schedule, "_state_path", lambda: tmp_path / "schedule.json")

    schedule.disable()  # must not raise

    assert deletes == []  # no delete attempted for a missing task


def test_cli_schedule_off_records_off_when_no_windows_task_exists(tmp_path, monkeypatch, capsys):
    # The end-to-end path: `canvas-getter schedule off` on Windows with no task saves choices.schedule
    # = 'off' and reports it, instead of failing with the schtasks exit code.
    config = tmp_path / ".canvas-getter" / "config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"url": URL, "token": TOKEN,
                                  "choices": {"courses": None, "parts": None, "schedule": "daily"}}))
    user = User(tmp_path / "archive", config)
    monkeypatch.setattr(cli, "User", lambda: user)
    monkeypatch.setattr(schedule, "system_name", lambda: "Windows")
    monkeypatch.setattr(schedule, "_windows_task_exists", lambda: False)
    monkeypatch.setattr(schedule, "_state_path", lambda: tmp_path / ".canvas-getter" / "schedule.json")

    assert cli.main(["schedule", "off"]) == 0

    assert user.load_choices().schedule == "off"
    assert capsys.readouterr().out == "off\n"


def test_systemd_and_cron_are_correct_for_a_path_with_a_space(scheduled_home, monkeypatch):
    # #111/#6: an interpreter or log path with a space must stay one argument. systemd ExecStart
    # takes double-quoted args; cron takes shlex.quote. Without quoting, "Program Files" splits
    # into two tokens and the scheduled sync runs the wrong command.
    import shlex
    home, _ = scheduled_home
    spaced_home = home / "User Name"  # a home dir with a space, so the log path has one too
    interpreter = Path("/opt/Program Files/canvas-getter/python")
    monkeypatch.setattr(schedule, "interpreter_path", lambda: interpreter)
    monkeypatch.setattr(schedule, "home_dir", lambda: spaced_home)

    service = schedule._linux_service()
    cron = schedule._cron_line("daily")
    log = schedule._log_path()

    assert " " in str(log)  # the log path really does contain a space

    # systemd: the interpreter is one double-quoted token on ExecStart; the log in append:
    # directives is read to end of line, so a space there is fine unquoted.
    assert f'{schedule._systemd_quote(str(interpreter))} -m canvas_getter sync --quiet' in service
    assert f"append:{log}" in service

    # cron: the whole command parses back to the exact argv, with the log as one redirect target.
    command, _, redirect = cron.partition(">>")
    assert shlex.split(command)[-5:] == [
        str(interpreter), "-m", "canvas_getter", "sync", "--quiet",
    ]
    assert shlex.split(redirect.replace("2>&1", "").replace(schedule._TAG, ""))[0] == str(log)


def test_cron_line_quoting_round_trips_through_the_shell():
    # The quoted cron command must parse back to the exact argv a shell would run.
    import shlex
    line = ("'/opt/Program Files/canvas-getter/python' -m canvas_getter sync --quiet "
            ">> '/home/a b/.canvas-getter/sync.log' 2>&1")
    assert shlex.split(line)[:5] == [
        "/opt/Program Files/canvas-getter/python", "-m", "canvas_getter", "sync", "--quiet",
    ]


def test_setup_scans_each_course_exactly_once_across_setup_and_report(tmp_path, monkeypatch, capsys):
    # #111/#7: setup used to scan each course two-to-three times (estimate_all in the listing,
    # estimate_all again in the time report, plus measure_rate). The single scan must be reused:
    # _course_files runs once per course across the whole setup+report flow, even with the speed
    # probe accepted. Without the fix, item_calls has repeated entries and this fails.
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    # all courses, "n" to past terms, all parts, then "y" to accept the one-file speed probe.
    answers = iter(["all", "n", "all", "y"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    # Each course's file list is fetched once, not two or three times.
    assert conn.item_calls == [(1, None), (2, None)]
    assert conn.fetched == [11]  # the probe still downloads exactly one in-scope file
    assert "(measured)" in capsys.readouterr().out


def test_retime_recomputes_durations_from_a_cached_estimate_without_rescanning():
    # retime turns the cached rough estimate into a measured one using only arithmetic: same
    # bytes, new rate, no call back to Canvas.
    conn = SetupConnection()
    estimates, _ = setup.scan_courses(conn, conn.courses[:1])  # one scan
    conn.item_calls.clear()

    measured = setup.retime(estimates, rate=500.0)

    assert conn.item_calls == []  # no rescan
    assert measured[0].rate_measured is True
    assert measured[0].estimated_seconds == pytest.approx(
        2 * setup.REQUEST_SECONDS / setup.PARALLEL_DOWNLOADS + estimates[0].total_bytes / 500.0)


# ------------------------------------------------------------------ #125 estimate and input fixes


def _file(i: int, size: int):
    from canvas_getter.models import CourseFile
    return CourseFile(i, f"f{i}.pdf", "C", file_name=f"f{i}.pdf", size=size)


def test_the_probe_file_is_the_largest_up_to_the_cap_or_else_the_smallest():
    cap = setup.PROBE_MAX_BYTES
    assert setup.probe_file([_file(1, 10), _file(2, cap), _file(3, cap + 1)]).item_id == 2
    assert setup.probe_file([_file(1, cap + 5), _file(2, cap + 1)]).item_id == 2  # all too big
    assert setup.probe_file([_file(1, 0)]) is None  # no known size: nothing to time
    assert setup.probe_file([]) is None


def test_the_probe_from_a_cached_scan_uses_the_same_rule(monkeypatch):
    conn = SetupConnection()
    _, files = setup.scan_courses(conn, conn.courses)
    monkeypatch.setattr(setup, "_clock", iter([0.0, 1.0]).__next__)
    rate = setup.measure_rate_from(conn, files, setup.SyncChoices(courses=None, parts={"files"}))
    assert conn.fetched == [11] and rate == pytest.approx(900.0)


def test_the_estimate_counts_a_round_trip_per_file_as_well_as_the_bytes():
    seconds = setup.duration(8, 4_000_000, rate=1_000_000)
    assert seconds == pytest.approx(8 * setup.REQUEST_SECONDS / setup.PARALLEL_DOWNLOADS + 4.0)
    assert setup.duration(0, 0, rate=1_000_000) is None
    conn = SetupConnection()
    one = setup.estimate(conn, conn.courses[0], rate=1000.0)
    assert one.estimated_seconds == pytest.approx(2 * 0.5 / 4 + 1.0)


def test_the_parallel_downloads_match_what_sync_really_uses():
    from canvas_getter import sync
    assert setup.PARALLEL_DOWNLOADS == sync.DEFAULT_MAX_WORKERS


def test_the_real_run_from_125_is_estimated_in_minutes_not_thousands_of_hours():
    # 1,848 files, about 2.1 GB, probed at 5 MB/s: minutes, where the old probe said 17,800 h.
    seconds = setup.duration(1848, 2_114_638_028, rate=5_000_000)
    assert 5 * 60 < seconds < 20 * 60


def _setup_run(tmp_path, monkeypatch, answers: list[str]):
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    replies = iter(answers)
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    return conn, user, saved


def test_setup_lists_only_the_chosen_courses_in_the_estimate(tmp_path, monkeypatch, capsys):
    # Courses 1 and 3 both have files; only 3 is chosen, so only 3 gets a time line, under the
    # number the course list showed.
    conn, user, _ = _setup_run(tmp_path, monkeypatch, ["3", "all", "n"])
    conn.courses.append(conn.courses[0].__class__(3, "Third", "THIRD", "2026 Fall"))
    assert cli.setup_choices(user) == 0
    times = [line for line in capsys.readouterr().out.splitlines() if "(rough)" in line]
    assert len(times) == 1 and times[0].startswith("3. THIRD:")


@pytest.mark.parametrize("answer", ["1 3", "1,3", "1, 3", " 3  1 ", "1,,3"])
def test_course_numbers_can_be_separated_by_commas_or_spaces(tmp_path, monkeypatch, answer):
    conn, user, saved = _setup_run(tmp_path, monkeypatch, [answer, "all", "n"])
    conn.courses.append(conn.courses[0].__class__(3, "Third", "THIRD", "2026 Fall"))
    assert cli.setup_choices(user) == 0
    assert saved[0].courses == [1, 3]


@pytest.mark.parametrize("bad, why", [("1 x", "separated by commas or spaces"),
                                      ("7", "There is no course 7"), ("0 1", "There is no course 0")])
def test_setup_asks_again_after_a_bad_answer_instead_of_quitting(tmp_path, monkeypatch, capsys, bad, why):
    conn, user, saved = _setup_run(tmp_path, monkeypatch, [bad, "1", "files pages", "n"])
    assert cli.setup_choices(user) == 0
    assert why in capsys.readouterr().out
    assert saved == [setup.SyncChoices(courses=[1], parts={"files", "pages"})]
    assert conn.item_calls == [(1, None), (2, None)]  # the scan ran once


def test_an_unknown_part_asks_again(tmp_path, monkeypatch, capsys):
    conn, user, saved = _setup_run(tmp_path, monkeypatch, ["all", "n", "files, homework", "files", "n"])
    assert cli.setup_choices(user) == 0
    assert "Unknown parts: homework. Try again." in capsys.readouterr().out
    assert saved[0].parts == {"files"}


def test_running_setup_again_keeps_the_saved_schedule_and_settings(tmp_path, monkeypatch):
    # #132: `canvas-getter setup` used to save choices without the saved automatic-sync setting, so the
    # config said "off" while the computer's scheduler still ran. It is carried through now.
    conn = SetupConnection()
    user = User(tmp_path / "archive", tmp_path / "config.json")
    saved = []
    answers = iter(["1", "files", "n"])
    monkeypatch.setattr(user, "load_connection", lambda: conn)
    monkeypatch.setattr(user, "load_choices",
                        lambda: setup.SyncChoices(schedule="weekly", ocr=True))
    monkeypatch.setattr(user, "save_choices", saved.append)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    assert cli.setup_choices(user) == 0

    assert saved == [setup.SyncChoices(courses=[1], parts={"files"}, schedule="weekly", ocr=True)]
