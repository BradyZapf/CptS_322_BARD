"""A full disk or a kill never damages a saved copy, and a file a sync was interrupted on is
still made searchable by the next sync, without downloading it again."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from canvas_getter import sync
from canvas_getter.canvas_connection import TokenRejected
from canvas_getter.models import Course, CourseFile, FileStatus, Page
from canvas_getter.search_index import SearchIndex
from canvas_getter.setup import SyncChoices
from fakes import scanned_pdf, text_pdf, word_file

DAY_1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY_2 = datetime(2026, 1, 2, tzinfo=timezone.utc)


class Canvas:
    def __init__(self, files, updated=DAY_1):
        self.files, self.updated = dict(enumerate(files.items(), start=1)), updated
        self.fetched, self.reject = [], None

    def verify_token(self):
        return True

    def get_courses(self, term=None):
        return [Course(course_id=1, course_name="C", code="C", term="t")]

    def get_course_items(self, course):
        files = [CourseFile(i, name, "C", file_name=name, size=len(data), updated_at=self.updated)
                 for i, (name, data) in self.files.items()]
        return [Page(item_id=9, title="Welcome", course_code="C", body="hello"), *files]

    def get_own_submission(self, course, assignment_id):
        return None

    def fetch_file(self, file_id):
        if file_id == self.reject:
            raise TokenRejected("401")
        self.fetched.append(file_id)
        return self.files[file_id][1]


def run(canvas, archive, **kwargs):
    return sync.SyncCoursework(canvas, archive, embedder=None, **kwargs).sync()


def hits(archive, word):
    return len(SearchIndex(archive / "index.db", embedder=None).search(word, mode="exact"))


def disk_full(monkeypatch, method, name):
    """Writing the file called `name` stops halfway with "no space left"."""
    real = getattr(Path, method)

    def write(self, data, *args, **kwargs):
        if self.name == name:
            real(self, data[:3], *args, **kwargs)
            raise OSError(28, "No space left on device")
        return real(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, method, write)


def leftovers(archive):
    return list(archive.rglob(".saving-*"))


def test_a_full_disk_keeps_the_good_old_copy_and_the_rest_of_the_course(tmp_path, monkeypatch):
    old = text_pdf("mitosis")
    run(Canvas({"a.pdf": old, "b.pdf": text_pdf("osmosis")}), tmp_path)
    disk_full(monkeypatch, "write_bytes", "a-1.pdf")

    report = run(Canvas({"a.pdf": text_pdf("meiosis two"), "b.pdf": text_pdf("enzyme")}, DAY_2),
                 tmp_path)

    files = tmp_path / "C" / "files"
    assert (files / "a-1.pdf").read_bytes() == old
    assert "mitosis" in (files / "a-1.pdf.md").read_text(encoding="utf-8")
    assert [name for name, _ in report.missed] == ["a.pdf"]
    assert report.courses[0].items[1].status == FileStatus.FAILED
    assert hits(tmp_path, "enzyme") == 1
    assert not leftovers(tmp_path)


def test_a_page_that_cannot_be_written_is_recorded_and_the_old_one_kept(tmp_path, monkeypatch):
    canvas = Canvas({"a.pdf": text_pdf("mitosis")})
    run(canvas, tmp_path)
    page = tmp_path / "C" / "pages" / "Welcome-9.md"
    before = page.read_bytes()
    disk_full(monkeypatch, "write_text", page.name)

    report = run(canvas, tmp_path)

    assert page.read_bytes() == before
    assert [name for name, _ in report.missed] == ["Welcome"]
    assert not leftovers(tmp_path)


@pytest.mark.parametrize("name,data", [("a.pdf", text_pdf("mitosis")),
                                       ("a.docx", word_file("mitosis"))])
def test_a_text_copy_that_failed_is_rebuilt_without_a_download(tmp_path, monkeypatch, name, data):
    canvas = Canvas({name: data})
    saved = f"a-1{Path(name).suffix}"
    with monkeypatch.context() as patch:
        disk_full(patch, "write_text", saved + ".md")
        report = run(canvas, tmp_path)
    assert [missed for missed, _ in report.missed] == [name]
    assert not (tmp_path / "C" / "files" / (saved + ".md")).exists()
    canvas.fetched.clear()

    run(canvas, tmp_path)

    assert hits(tmp_path, "mitosis") == 1
    assert canvas.fetched == []


def test_a_sync_stopped_midway_leaves_nothing_unsearchable(tmp_path):
    canvas = Canvas({"a.pdf": text_pdf("mitosis"), "b.pdf": text_pdf("osmosis")})
    canvas.reject = 2
    run(canvas, tmp_path)
    canvas.reject, canvas.fetched = None, []

    run(canvas, tmp_path)

    assert hits(tmp_path, "mitosis") == 1
    assert canvas.fetched == [2]


def test_an_index_left_on_the_old_version_is_brought_up_to_date(tmp_path):
    canvas = Canvas({"a.pdf": text_pdf("mitosis")})
    run(canvas, tmp_path)
    (tmp_path / "C" / "files" / "a-1.pdf.md").write_text("meiosis", encoding="utf-8")

    run(canvas, tmp_path)

    assert (hits(tmp_path, "meiosis"), hits(tmp_path, "mitosis")) == (1, 0)


def test_a_scan_with_no_text_is_not_read_with_ocr_again(tmp_path):
    class Blank:
        name, reads = "fake", 0

        def read_pdf(self, path, pages):
            self.reads += 1
            return [""] * len(pages), ""

    reader = Blank()
    canvas = Canvas({"a.pdf": scanned_pdf()})
    for _ in range(3):
        run(canvas, tmp_path, ocr=reader)

    assert reader.reads == 1


def test_what_a_killed_sync_left_behind_is_removed(tmp_path):
    canvas = Canvas({"a.pdf": text_pdf("mitosis")})
    run(canvas, tmp_path)
    leftover = tmp_path / "C" / "files" / ".saving-abc"
    leftover.mkdir()
    (leftover / "a-1.pdf").write_bytes(b"%PDF half")

    run(canvas, tmp_path)

    assert not leftover.exists()


def test_a_past_term_course_whose_scan_text_failed_is_visited_again(tmp_path, monkeypatch):
    class PastTerm(Canvas):
        def get_courses(self, term=None, all_terms=False):
            return super().get_courses() if all_terms else []

    class Reader:
        name = "fake"

        def read_pdf(self, path, pages):
            return ["mitosis lecture notes " * 5] * len(pages), ""

    canvas = PastTerm({"a.pdf": scanned_pdf()})
    choices = SyncChoices(courses=[1])
    with monkeypatch.context() as patch:
        disk_full(patch, "write_text", "a-1.pdf.md")
        run(canvas, tmp_path, ocr=Reader(), choices=choices)

    run(canvas, tmp_path, ocr=Reader(), choices=choices)

    assert hits(tmp_path, "mitosis") == 1
