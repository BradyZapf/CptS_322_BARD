"""S3-12: OCR for scanned PDFs and images of text.

Most tests use the fakes in tests/fakes.py (FakeOcr, FakeEngine), so they need no OCR install.
The tests marked "real engine" draw a scan with Pillow and run Tesseract and/or RapidOCR; they
skip with a reason when those are not installed (CI installs both on Ubuntu).
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from bard import cli, ocr
from bard.models import OCR_HEADER, OCR_NO_TEXT_REASON, OCR_REASON, CourseFile, FileStatus
from bard.ocr import (
    BothEngines,
    MissingOcr,
    OcrReader,
    count_words,
    pick_better,
)
from bard.search_index import SearchIndex
from bard.sync import SyncCoursework
from bard.user import User
from fakes import (
    SCAN_TEXT,
    TOKEN,
    URL,
    FakeCanvas,
    FakeEngine,
    FakeOcr,
    locked_pdf,
    mixed_pdf,
    scanned_pdf,
    text_pdf,
)

# Kept before conftest's no_real_ocr fixture replaces it, for the real-engine tests.
REAL_FIND_ENGINE = ocr.find_engine

WORDS_40 = " ".join(f"word{chr(97 + i % 26)}x" for i in range(40))  # 40 real words


# ---------------------------------------------------------------- picking the better page


def test_count_words_counts_real_words_and_numbers_but_not_stray_marks():
    assert count_words("Exam 1 is on October 12") == 6
    assert count_words("o . | - x ~ ' i") == 0  # what OCR makes of a diagram
    assert count_words("is-on 12.in") == 4  # punctuation splits words, as search does


def test_the_text_with_more_words_wins():
    assert pick_better("a few words here", WORDS_40) == WORDS_40
    assert pick_better(WORDS_40, "a few words here") == WORDS_40


def test_a_tie_goes_to_the_first_engine_tesseract():
    tesseract, rapid = "same number of words", "same count of words"
    assert pick_better(tesseract, rapid) == tesseract


def test_a_difference_of_up_to_three_words_is_still_a_tie():
    # The bake-off's two-column page: Tesseract 43 words in the right order, RapidOCR 44.
    tesseract = " ".join(["left"] * 43)
    rapid = " ".join(["right"] * 46)
    assert pick_better(tesseract, rapid) == tesseract
    assert pick_better(tesseract, rapid + " extra") == rapid + " extra"  # 4 more words wins


def test_on_a_long_page_the_tie_is_two_percent():
    tesseract = " ".join(["word"] * 400)
    assert pick_better(tesseract, " ".join(["word"] * 408)) == tesseract  # 8 = 2% of 408: a tie
    assert pick_better(tesseract, " ".join(["word"] * 420)) != tesseract  # 20 more: RapidOCR


def test_both_engines_read_every_page_and_keep_the_better_text():
    tesseract = FakeEngine("tesseract", "short text")
    rapid = FakeEngine("rapidocr", WORDS_40)
    both = BothEngines(tesseract, rapid)
    assert both.read_image(object()) == WORDS_40
    assert (tesseract.calls, rapid.calls) == (1, 1)
    assert both.name == "tesseract+rapidocr"


def test_when_one_engine_fails_on_a_page_the_other_engines_text_is_used():
    both = BothEngines(FakeEngine("tesseract", error=RuntimeError("Tesseract crashed")),
                       FakeEngine("rapidocr", "Exam 1 is on October 12"))
    assert both.read_image(object()) == "Exam 1 is on October 12"
    both = BothEngines(FakeEngine("tesseract", "Exam 1 is on October 12"),
                       FakeEngine("rapidocr", error=ValueError("bad image")))
    assert both.read_image(object()) == "Exam 1 is on October 12"


def test_when_both_engines_fail_the_page_fails():
    both = BothEngines(FakeEngine("tesseract", error=RuntimeError("one")),
                       FakeEngine("rapidocr", error=ValueError("two")))
    with pytest.raises(RuntimeError):
        both.read_image(object())


# ---------------------------------------------------------------- limits


def test_the_page_limit_is_checked_before_anything_is_opened_or_drawn(tmp_path):
    engine = FakeEngine("tesseract", "text")
    reader = OcrReader(engine, max_pages=3)
    text, reason = reader.read_pdf(tmp_path / "does-not-exist.pdf", [0, 1, 2, 3])
    assert text is None
    assert reason == "too many pages to read with OCR (4, the limit is 3)"
    assert engine.calls == 0


def _scan_with_pages(tmp_path, n: int):
    """A real n-page scanned PDF (drawn with Pillow), for the tests that render pages."""
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    from fakes import drawn_text_image

    path = tmp_path / "scan.pdf"
    pages = [drawn_text_image(f"Page {i + 1} of the handout") for i in range(n)]
    pages[0].save(path, format="PDF", save_all=True, append_images=pages[1:], resolution=200)
    return path


def test_the_time_limit_stops_between_pages(tmp_path):
    path = _scan_with_pages(tmp_path, 3)
    times = iter([0.0, 0.0, 700.0])  # start, before page 1, before page 2 (past the limit)
    engine = FakeEngine("tesseract", "Page text")
    reader = OcrReader(engine, max_seconds=600, clock=lambda: next(times))
    text, reason = reader.read_pdf(path, [0, 1, 2])
    assert text is None
    assert reason == "OCR took longer than the 600 s limit"
    assert engine.calls == 1


def test_each_page_gets_the_time_that_is_left(tmp_path):
    path = _scan_with_pages(tmp_path, 2)
    times = iter([0.0, 0.0, 250.0])
    seen = []

    class Recorder(FakeEngine):
        def read_image(self, image, timeout=None):
            seen.append(timeout)
            return "text"

    OcrReader(Recorder("tesseract"), max_seconds=600, clock=lambda: next(times)).read_pdf(path, [0, 1])
    assert seen == [600.0, 350.0]


def test_a_pdf_reads_one_text_per_page_in_order(tmp_path):
    path = _scan_with_pages(tmp_path, 2)
    texts, reason = OcrReader(FakeEngine("tesseract", "page text")).read_pdf(path, [1, 0])
    assert (texts, reason) == (["page text", "page text"], "")


def test_an_engine_error_is_a_reason_not_a_crash(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    reader = OcrReader(FakeEngine("tesseract", error=ValueError("broken")))
    assert reader.read_pdf(path, [0]) == (None, "OCR failed (ValueError)")


def test_tesseract_running_out_of_time_says_so(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    reader = OcrReader(FakeEngine("tesseract", error=RuntimeError("Tesseract process timeout")),
                       max_seconds=30)
    assert reader.read_pdf(path, [0]) == (None, "OCR took longer than the 30 s limit")


def test_a_pdf_ocr_cannot_open_is_a_reason(tmp_path):
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert OcrReader(FakeEngine("tesseract", "x")).read_pdf(bad, [0]) == (None, "OCR could not open this PDF")


# ---------------------------------------------------------------- finding the engines


@pytest.fixture
def pretend(monkeypatch):
    """Make find_engine see the engines a test chooses, without running any."""
    def setup(tesseract: bool, rapid: bool):
        monkeypatch.setattr(ocr, "_test_image", lambda: object())
        monkeypatch.setattr(ocr, "_tesseract_command", lambda: "tesseract" if tesseract else None)

        def working(make, image):
            name = "rapidocr" if make is ocr.RapidOcrEngine else "tesseract"
            return FakeEngine(name, "text") if (rapid if name == "rapidocr" else tesseract) else None
        monkeypatch.setattr(ocr, "_working", working)
    return setup


def test_with_both_engines_working_find_engine_runs_them_side_by_side(pretend):
    pretend(tesseract=True, rapid=True)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, OcrReader) and isinstance(found.engine, BothEngines)
    assert found.name == "tesseract+rapidocr"


@pytest.mark.parametrize("tesseract, rapid, name", [(True, False, "tesseract"), (False, True, "rapidocr")])
def test_with_one_engine_working_find_engine_uses_that_one(pretend, tesseract, rapid, name):
    pretend(tesseract=tesseract, rapid=rapid)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, OcrReader) and found.name == name


def test_with_no_engine_working_find_engine_says_how_to_turn_ocr_on(pretend):
    pretend(tesseract=False, rapid=False)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, MissingOcr)
    assert 'pip install ".[ocr]"' in found.hint and "Tesseract" in found.hint


def test_without_the_ocr_extra_find_engine_says_ocr_is_missing(monkeypatch):
    def no_pillow():
        raise ImportError("No module named 'PIL'")
    monkeypatch.setattr(ocr, "_test_image", no_pillow)
    assert isinstance(REAL_FIND_ENGINE(), MissingOcr)


def test_an_engine_that_builds_but_reads_nothing_counts_as_not_working():
    assert ocr._working(lambda: FakeEngine("tesseract", "   "), object()) is None
    assert ocr._working(lambda: FakeEngine("tesseract", error=OSError("no eng data")), object()) is None

    def missing_program():
        raise FileNotFoundError("tesseract is not installed")
    assert ocr._working(missing_program, object()) is None


def test_on_windows_tesseract_is_found_in_the_installer_folder_when_not_on_path(monkeypatch, tmp_path):
    installed = tmp_path / "tesseract.exe"
    installed.write_bytes(b"")
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    monkeypatch.setattr(ocr.sys, "platform", "win32")
    monkeypatch.setattr(ocr, "WINDOWS_TESSERACT", installed)
    assert ocr._tesseract_command() == str(installed)
    monkeypatch.setattr(ocr.sys, "platform", "linux")
    assert ocr._tesseract_command() is None


def test_bard_imports_and_syncs_without_any_ocr_package():
    """OCR is optional: with the OCR packages blocked, BARD's modules still import."""
    blocked = ["pytesseract", "rapidocr", "pypdfium2", "PIL", "numpy", "onnxruntime"]
    code = (
        "import sys\n"
        f"for name in {blocked!r}:\n"
        "    sys.modules[name] = None  # importing it now raises ImportError\n"
        "import bard.ocr, bard.models, bard.sync, bard.cli\n"
        "print(type(bard.ocr.find_engine()).__name__)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "MissingOcr"


# ---------------------------------------------------------------- the real engines


def test_real_rapidocr_is_built_from_its_bundled_models_without_the_network(monkeypatch):
    pytest.importorskip("rapidocr", reason="real engine: needs the [ocr] extra")
    from fakes import drawn_text_image

    def no_network(*args, **kwargs):
        raise AssertionError("RapidOCR tried to use the network")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    engine = ocr.RapidOcrEngine()
    text = engine.read_image(drawn_text_image("Greenhouse lab moved to Thursday"))
    assert "Greenhouse" in text


def test_real_tesseract_reads_a_drawn_page():
    pytest.importorskip("pytesseract", reason="real engine: needs the [ocr] extra")
    pytest.importorskip("PIL", reason="real engine: needs the [ocr] extra")
    command = ocr._tesseract_command()
    if command is None:
        pytest.skip("real engine: the Tesseract program is not installed")
    from fakes import drawn_text_image

    text = ocr.TesseractEngine(command).read_image(drawn_text_image("Greenhouse lab moved to Thursday"))
    assert "Greenhouse" in text


def test_real_find_engine_reads_a_drawn_scan(tmp_path):
    found = REAL_FIND_ENGINE()
    if isinstance(found, MissingOcr):
        pytest.skip("real engine: no OCR engine installed")
    from fakes import drawn_scan_pdf

    path = tmp_path / "scan.pdf"
    path.write_bytes(drawn_scan_pdf("Exam 1 is on October 12", "Bring a pencil"))
    texts, reason = found.read_pdf(path, [0])
    assert reason == ""
    assert "October" in texts[0]


# ---------------------------------------------------------------- CourseFile with OCR


def md_beside(path: Path) -> Path:
    return path.with_name(path.name + ".md")


def scan_file(tmp_path, name: str = "scan.pdf", data: bytes | None = None) -> tuple[Path, CourseFile]:
    path = tmp_path / name
    path.write_bytes(scanned_pdf() if data is None else data)
    return path, CourseFile(item_id=1, title=name, course_code="FAKE-101")


def test_a_scanned_pdf_read_with_ocr_gets_a_md_that_starts_with_the_ocr_line(tmp_path):
    path, f = scan_file(tmp_path)
    fake = FakeOcr()

    assert f.extract_text(path, fake) is True

    md = md_beside(path).read_text(encoding="utf-8")
    assert md.startswith(OCR_HEADER + "\n\n") and SCAN_TEXT in md
    assert f.text == SCAN_TEXT  # what search indexes: the text, not the header
    assert (f.status, f.status_reason) == (FileStatus.SAVED, OCR_REASON)
    assert path.exists()  # the original is always kept
    assert fake.calls == [("pdf", "scan.pdf", (0,))]


def test_only_the_pages_with_no_text_are_read_with_ocr(tmp_path):
    path, f = scan_file(tmp_path, "mixed.pdf", mixed_pdf("Typed page about photosynthesis"))
    fake = FakeOcr()

    assert f.extract_text(path, fake) is True

    assert fake.calls == [("pdf", "mixed.pdf", (1,))]  # page 2 only
    md = md_beside(path).read_text(encoding="utf-8")
    assert md.startswith(OCR_HEADER)
    assert md.index("photosynthesis") < md.index(SCAN_TEXT)  # pages stay in order


@pytest.mark.parametrize("data, reason", [
    (locked_pdf("Answer key", password="secret"), "locked with a password BARD does not have"),
    (b"%PDF-1.4 damaged", "damaged file: could not be read"),
])
def test_a_locked_or_damaged_pdf_stays_unreadable_and_is_not_read_with_ocr(tmp_path, data, reason):
    path, f = scan_file(tmp_path, "exam.pdf", data)
    fake = FakeOcr()

    assert f.extract_text(path, fake) is False

    assert (f.status, f.status_reason) == (FileStatus.UNREADABLE, reason)
    assert fake.calls == []


def test_a_scan_with_no_real_text_even_with_ocr_stays_unreadable(tmp_path):
    path, f = scan_file(tmp_path)

    assert f.extract_text(path, FakeOcr(text="| . ~ - o")) is False  # what OCR makes of a diagram

    assert (f.status, f.status_reason) == (FileStatus.UNREADABLE, OCR_NO_TEXT_REASON)
    assert f.ocr_tried == OCR_NO_TEXT_REASON
    assert not md_beside(path).exists()


@pytest.mark.parametrize("reason", ["too many pages to read with OCR (60, the limit is 50)",
                                    "OCR took longer than the 600 s limit", "OCR failed (ValueError)"])
def test_an_ocr_failure_or_a_limit_is_the_unreadable_reason(tmp_path, reason):
    path, f = scan_file(tmp_path)

    assert f.extract_text(path, FakeOcr(fail=reason)) is False

    assert (f.status, f.status_reason) == (FileStatus.UNREADABLE, reason)
    assert f.ocr_tried == reason
    assert not md_beside(path).exists()


def test_a_mixed_pdf_whose_scanned_page_fails_still_saves_its_typed_pages(tmp_path):
    path, f = scan_file(tmp_path, "mixed.pdf", mixed_pdf("Typed page about photosynthesis"))

    assert f.extract_text(path, FakeOcr(fail="OCR failed (ValueError)")) is True

    md = md_beside(path).read_text(encoding="utf-8")
    assert "photosynthesis" in md and not md.startswith(OCR_HEADER)
    assert f.status is None and f.ocr_tried == "OCR failed (ValueError)"
    assert f.status_reason == "1 of 2 pages not read: OCR failed (ValueError)"


def test_without_ocr_installed_a_scan_says_how_to_turn_ocr_on(tmp_path):
    path, f = scan_file(tmp_path)

    assert f.extract_text(path, MissingOcr()) is False

    assert f.status == FileStatus.UNREADABLE
    assert f.status_reason.startswith("no text found, probably a scan; ")
    assert 'pip install ".[ocr]"' in f.status_reason and "Tesseract" in f.status_reason


def test_with_no_ocr_given_a_scan_is_exactly_as_in_s2_11(tmp_path):
    path, f = scan_file(tmp_path)

    assert f.extract_text(path) is False

    assert (f.status, f.status_reason) == (FileStatus.UNREADABLE, "no text found, probably a scan")


def test_an_image_of_text_gets_a_md_with_the_ocr_line(tmp_path):
    path, f = scan_file(tmp_path, "whiteboard.png", b"fake png bytes")

    assert f.extract_text(path, FakeOcr()) is True

    assert md_beside(path).read_text(encoding="utf-8") == f"{OCR_HEADER}\n\n{SCAN_TEXT}"
    assert (f.status, f.status_reason) == (FileStatus.SAVED, OCR_REASON)


@pytest.mark.parametrize("name", ["photo.jpg", "diagram.png", "slide.JPEG"])
def test_an_image_with_no_text_gets_no_md_and_keeps_its_status(tmp_path, name):
    path, f = scan_file(tmp_path, name, b"fake image bytes")
    f.status, f.status_reason = FileStatus.SAVED, "downloaded"

    assert f.extract_text(path, FakeOcr(text="~ . o")) is False

    assert (f.status, f.status_reason) == (FileStatus.SAVED, "downloaded")
    assert not md_beside(path).exists()


def test_without_ocr_an_image_is_left_alone(tmp_path):
    path, f = scan_file(tmp_path, "whiteboard.png", b"fake png bytes")

    assert f.extract_text(path, MissingOcr()) is False

    assert f.status is None and f.ocr_tried == ""
    assert not md_beside(path).exists()


# ---------------------------------------------------------------- wired into a sync


@pytest.fixture
def fc():
    with FakeCanvas() as canvas:
        yield canvas


def ocr_sync(fc, archive, engine, lines: list[str] | None = None):
    say = lines.append if lines is not None else None
    return SyncCoursework(fc.connection(), archive, progress=say, ocr=engine).sync()


def saved(archive, pattern: str) -> Path:
    (path,) = (archive / "FAKE-101" / "files").glob(pattern)
    return path


def file_item(report, name: str) -> CourseFile:
    (f,) = (i for c in report.courses for i in c.items if isinstance(i, CourseFile) and i.file_name == name)
    return f


def found(archive, words: str) -> list[str]:
    return [p.source() for p in SearchIndex(archive / "index.db").search(words)]


def test_a_scan_in_a_sync_is_read_with_ocr_and_search_finds_a_phrase_only_in_the_scan(fc, archive):
    fc.course(1).file("handout.pdf", scanned_pdf())
    lines: list[str] = []

    report = ocr_sync(fc, archive, FakeOcr(), lines)

    md = md_beside(saved(archive, "handout*.pdf")).read_text(encoding="utf-8")
    assert md.startswith(OCR_HEADER) and SCAN_TEXT in md
    assert file_item(report, "handout.pdf").status_reason == OCR_REASON
    assert not report.missed
    assert found(archive, "Sloan pencil") == ["FAKE-101 / handout.pdf"]
    assert "  reading handout.pdf with OCR..." in lines


def test_a_second_sync_over_an_ocrd_scan_does_not_run_ocr_again_and_keeps_it_saved(fc, archive):
    fc.course(1).file("handout.pdf", scanned_pdf())
    fake = FakeOcr()
    ocr_sync(fc, archive, fake)
    md = md_beside(saved(archive, "handout*.pdf"))
    first = md.read_text(encoding="utf-8")

    report = ocr_sync(fc, archive, fake)

    assert len(fake.calls) == 1
    assert md.read_text(encoding="utf-8") == first
    f = file_item(report, "handout.pdf")
    assert (f.status, f.status_reason) == (FileStatus.SAVED, OCR_REASON)
    assert not report.missed


def test_a_second_sync_over_a_scan_ocr_could_not_read_does_not_try_again(fc, archive):
    fc.course(1).file("scan.pdf", scanned_pdf())
    fake = FakeOcr(fail="OCR failed (ValueError)")
    ocr_sync(fc, archive, fake)

    report = ocr_sync(fc, archive, fake)

    assert len(fake.calls) == 1
    assert ("scan.pdf", "OCR failed (ValueError)") in report.missed  # still reported, with why


def test_turning_ocr_on_later_reads_an_unchanged_scan_once_and_indexes_it(fc, archive):
    fc.course(1).file("handout.pdf", scanned_pdf())
    report = ocr_sync(fc, archive, None)
    assert ("handout.pdf", "no text found, probably a scan") in report.missed
    fake = FakeOcr()

    report = ocr_sync(fc, archive, fake)

    assert len(fake.calls) == 1
    assert not report.missed
    assert found(archive, "Sloan pencil") == ["FAKE-101 / handout.pdf"]
    ocr_sync(fc, archive, fake)
    assert len(fake.calls) == 1


def test_an_ocr_error_on_one_file_does_not_stop_the_sync(fc, archive):
    c = fc.course(1)
    c.file("scan.pdf", scanned_pdf())
    c.file("notes.pdf", text_pdf("Readable notes about osmosis"))

    report = ocr_sync(fc, archive, FakeOcr(fail="OCR failed (RuntimeError)"))

    assert ("scan.pdf", "OCR failed (RuntimeError)") in report.missed
    assert md_beside(saved(archive, "notes*.pdf")).exists()


def test_a_sync_without_ocr_finishes_and_says_how_to_turn_it_on(fc, archive):
    fc.course(1).file("scan.pdf", scanned_pdf())

    report = ocr_sync(fc, archive, MissingOcr())

    ((what, reason),) = report.missed
    assert what == "scan.pdf"
    assert reason.startswith("no text found, probably a scan") and 'pip install ".[ocr]"' in reason
    assert saved(archive, "scan*.pdf").exists()


def test_an_image_of_text_in_a_sync_is_searchable_and_not_read_again(fc, archive):
    fc.course(1).file("whiteboard.png", b"fake png bytes")
    fake = FakeOcr()

    ocr_sync(fc, archive, fake)
    ocr_sync(fc, archive, fake)

    assert md_beside(saved(archive, "whiteboard*.png")).exists()
    assert found(archive, "Sloan pencil") == ["FAKE-101 / whiteboard.png"]
    assert len(fake.calls) == 1


def test_an_image_with_no_text_in_a_sync_gets_no_md_is_not_a_problem_and_is_not_read_again(fc, archive):
    fc.course(1).file("photo.jpg", b"fake jpg bytes")
    fake = FakeOcr(text="~ . o")

    report = ocr_sync(fc, archive, fake)
    report2 = ocr_sync(fc, archive, fake)

    assert not md_beside(saved(archive, "photo*.jpg")).exists()
    assert not report.missed and not report2.missed
    assert file_item(report, "photo.jpg").status == FileStatus.SAVED
    assert len(fake.calls) == 1


# ---------------------------------------------------------------- the command line


@pytest.fixture
def cli_user(tmp_path, monkeypatch):
    """A connected user whose `bard sync` reaches a FakeCanvas with one scanned PDF."""
    with FakeCanvas() as canvas:
        canvas.course(1).file("handout.pdf", scanned_pdf())
        user = User(tmp_path / "BARD", tmp_path / "cfg" / "config.json")
        user.config_file.parent.mkdir()
        user.config_file.write_text(json.dumps({"url": URL, "token": TOKEN}))
        monkeypatch.setattr(cli, "User", lambda: user)
        yield user


def test_bard_sync_reads_scans_with_the_engine_find_engine_found(cli_user, monkeypatch, capsys):
    # The wiring check: drop `ocr=ocr.find_engine()` from the CLI and this fails.
    fake = FakeOcr()
    monkeypatch.setattr(ocr, "find_engine", lambda: fake)

    assert cli.main(["sync"]) == 0

    assert [(kind, pages) for kind, _, pages in fake.calls] == [("pdf", (0,))]
    assert "with OCR..." in capsys.readouterr().err
    (original,) = (cli_user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    assert md_beside(original).read_text(encoding="utf-8").startswith(OCR_HEADER)


def test_erase_removes_the_ocr_md_copies(cli_user, monkeypatch):
    monkeypatch.setattr(ocr, "find_engine", lambda: FakeOcr())
    cli.main(["sync"])
    (original,) = (cli_user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    assert md_beside(original).exists()
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert cli.main(["erase"]) == 0

    assert not md_beside(original).exists() and not cli_user.storage_path.exists()


@pytest.mark.parametrize("engine, why", [
    (FakeOcr(fail="OCR failed (ValueError)"), "OCR failed (ValueError)"),
    (MissingOcr(), "no text found, probably a scan; OCR is not installed"),
])
def test_a_mixed_pdf_with_scanned_pages_not_read_is_listed_on_every_sync(fc, archive, engine, why):
    fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))

    first = ocr_sync(fc, archive, engine)
    second = ocr_sync(fc, archive, engine)

    for report in (first, second):
        ((what, reason),) = report.missed
        assert what == "mixed.pdf" and reason.startswith(f"1 of 2 pages not read: {why}")
    assert found(archive, "photosynthesis") == ["FAKE-101 / mixed.pdf"]  # the typed page is kept


def test_with_no_ocr_given_a_mixed_pdf_is_not_listed_as_in_s2_11(fc, archive):
    fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))

    assert not ocr_sync(fc, archive, None).missed
    assert not ocr_sync(fc, archive, None).missed
