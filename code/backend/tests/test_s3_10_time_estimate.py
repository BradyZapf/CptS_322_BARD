"""#125: the First sync screen says how long the sync will take, and how long is left."""

import pytest

from canvas_getter import setup
from canvas_getter.models import Course, StorageTotal
from canvas_getter.web import sync_job
from canvas_getter.web.server import _total_line
from canvas_getter.web.setup_job import SetupJob, time_text
from canvas_getter.web.sync_job import SyncJob, left_text
from fakes import FakeCanvas
from test_s3_10_web_setup import TOKEN, URL, WAIT, _canvas, _page, _post, _server, user  # noqa: F401


def _course(n, **numbers):
    return setup.ScannedEstimate(course=Course(course_id=n, course_name="A", code=f"FAKE-{n}", term="T"), **numbers)


def test_the_time_counts_the_course_the_files_and_the_requests_of_the_chosen_parts():
    item = _course(1, file_count=8, total_bytes=4_000_000, items={"assignments": 4, "discussions": 2})
    every = setup.for_parts(item, setup.SYNC_PARTS)
    assert every.estimated_seconds == pytest.approx(5 + (8 * 0.5 / 4 + 4) + 8 * 0.3 + 6 * 0.5 / 4)
    pages = setup.for_parts(item, {"pages"})
    assert (pages.file_count, pages.total_bytes, pages.estimated_seconds) == (0, 0, 5.0)


def test_saved_courses_add_nothing_and_unknown_ones_stay_unknown():
    saved = setup.for_parts(_course(1, file_count=9, total_bytes=9, stored=True), setup.SYNC_PARTS)
    unknown = setup.for_parts(_course(2, reason="switched off"), setup.SYNC_PARTS)
    total = setup.total_for([saved, unknown])
    assert (total.file_count, total.total_bytes, total.estimated_seconds) == (0, 0, None)
    assert _total_line(total).endswith("0 files, 0 B, time unknown. Some courses could not be counted, "
                                       "so it may take longer.")
    assert _total_line(setup.total_for([saved])) == "1 course: 0 files, 0 B, nothing new to download"


def test_many_courses_add_up():
    items = [setup.for_parts(_course(n), setup.SYNC_PARTS) for n in range(25)]
    assert setup.total_for(items).estimated_seconds == pytest.approx(125.0)
    assert _total_line(StorageTotal(25, 1, 5, 125.0)) == "25 courses: about 1 file, 5 B, about 1 to 3 minutes"


@pytest.mark.parametrize("seconds, words", [
    (39, "less than a minute"), (40, "about 1 minute"), (300, "about 4 to 8 minutes"),
    (480, "about 6 to 10 minutes"), (2399, "about 30 to 60 minutes"),
    (2400, "about 30 minutes to over an hour"), (5000, "over an hour")])
def test_the_range_wording_at_each_boundary(seconds, words):
    assert time_text(seconds) == words


@pytest.mark.parametrize("seconds, words", [
    (59, "less than a minute left"), (60, "about 1 minute left"), (570, "about 10 minutes left"),
    (1000, "about 15 minutes left"), (3600, "over an hour left")])
def test_the_time_left_wording(seconds, words):
    assert left_text(seconds) == words


def test_time_left_waits_for_enough_progress_and_does_not_jump(user, monkeypatch):  # noqa: F811
    now = [1000.0]
    monkeypatch.setattr(sync_job.time, "monotonic", lambda: now[0])
    job = SyncJob(user)
    job.state = sync_job.RUNNING
    text = lambda: job.snapshot()["progress"]["text"]  # noqa: E731
    job._progress("Course 1 of 2: X")
    now[0] += 100
    assert "left" not in text()  # 0 percent
    job._progress("done: all")
    now[0] = 1019
    assert "left" not in text()  # 45 percent, but only 19 seconds
    seen = []
    for second in range(1180, 1184):  # the page asks once a second
        now[0] = second
        seen.append(text())
    assert seen == ["Course 1 of 2: X, about 4 minutes left"] * 4
    job._progress("Course 2 of 2: Y")
    job._progress("done: all")  # a jump from 45 to 90 percent: the raw guess is now under a minute
    for second in range(1184, 1187):
        now[0] = second
        assert text() == "Course 2 of 2: Y, about 3 minutes left"
    for second in range(1187, 1300):
        now[0] = second
        last = text()
    assert last == "Course 2 of 2: Y, less than a minute left"


def test_first_sync_shows_the_estimate_by_start_and_asks_for_a_scan_without_one(user):  # noqa: F811
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        before = _page(server, client, step="first-sync")
        assert "Time unknown" in before and "/setup/terms\">Scan my courses</a>" in before
        server.setup_job = SetupJob(user)
        _post(server, client, "scan")
        assert server.setup_job.wait(WAIT)
    page = _page(server, client, step="first-sync")
    estimate = page.split('id="sync-estimate"')[1].split("</p>")[0]
    assert "About 3 files, " in estimate and "Keep the computer on." in estimate
    assert page.index('id="sync-estimate"') < page.index('id="sync-button"')
    total = client.get(f"/{server.secret}/setup/total?scope=all").get_json()["total"]
    assert total.split(": ", 1)[1][1:] in estimate  # the same words as the Terms step


def test_a_past_course_saved_after_the_scan_is_left_out(user, monkeypatch):  # noqa: F811
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = job = SetupJob(user)
        _post(server, client, "scan")
        assert job.wait(WAIT)
    old = next(row for row in job.rows if not row.current)
    with_it = job.total(None, past_terms=True)
    monkeypatch.setattr(setup, "stored_courses", lambda *a, **k: {old.course_id: None})
    without = job.total(None, past_terms=True)
    assert without.course_count == with_it.course_count
    assert without.estimated_seconds == pytest.approx(with_it.estimated_seconds - setup.COURSE_SECONDS)


def _save(folder, code, *sizes, text=0):
    files = folder / code / "files"
    files.mkdir(parents=True)
    for n, size in enumerate(sizes):
        (files / f"f{n}.pdf").write_bytes(b"x" * size)
        if n < text:
            (files / f"f{n}.pdf.md").write_text("the text Canvas Getter wrote")


def test_files_already_in_the_folder_are_not_counted_as_downloads(tmp_path):
    _save(tmp_path, "FAKE-1", 100, 200, text=2)
    items = [_course(1, file_count=5, total_bytes=1000), _course(2, file_count=1, total_bytes=50)]
    now = [setup.for_parts(e, setup.SYNC_PARTS) for e in setup.with_saved(items, tmp_path)]
    total = setup.total_for(now)
    assert (total.file_count, total.total_bytes) == (4, 750)
    assert (total.saved_files, total.saved_bytes) == (2, 300)
    assert _total_line(total) == ("2 courses: about 4 files left to download, 750 B, less than a minute. "
                                  "Already in your folder: 2 files (300 B).")
    assert setup.for_parts(items[0], setup.SYNC_PARTS).estimated_seconds > now[0].estimated_seconds


def test_a_course_with_every_file_saved_has_nothing_left_to_download(tmp_path):
    _save(tmp_path, "FAKE-1", 100, 200)
    [item] = setup.with_saved([_course(1, file_count=2, total_bytes=999)], tmp_path)
    line = _total_line(setup.total_for([setup.for_parts(item, setup.SYNC_PARTS)]))
    assert line == ("1 course: no new files to download, less than a minute. "
                    "Already in your folder: 2 files (999 B).")


def test_two_courses_with_one_code_never_count_a_saved_file_twice(tmp_path):
    _save(tmp_path, "SAME", 10, 10, 10)
    old, now = (setup.ScannedEstimate(course=Course(course_id=n, course_name="A", code="SAME", term="T"),
                                      file_count=2, total_bytes=20) for n in (1, 2))
    old, now = setup.with_saved([old, now], tmp_path, first={2})
    assert (old.saved_files, now.saved_files) == (1, 2)


def test_the_terms_page_says_what_is_already_saved_without_a_rescan(user):  # noqa: F811
    with FakeCanvas() as fc:
        _canvas(fc)
        assert user.connect_canvas(URL, TOKEN)
        server, client = _server(user)
        server.setup_job = job = SetupJob(user)
        _post(server, client, "scan")
        assert job.wait(WAIT)
    row = next(row for row in job.rows if row.current and row.file_count)
    assert "already saved" not in _page(server, client, step="terms")
    _save(user.storage_path, row.code, *[1] * row.file_count)
    page = _page(server, client, step="terms")
    assert "Already in your folder: " in page and "<td>Already saved</td>" in page
