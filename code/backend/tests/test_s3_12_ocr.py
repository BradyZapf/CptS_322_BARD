"""S3-12: OCR for scanned PDFs and images of text.

Most tests use the fakes in tests/fakes.py (FakeOcr, FakeEngine), so they need no OCR install.
The tests marked "real engine" draw a scan with Pillow and run Tesseract and/or RapidOCR; they
skip with a reason when those are not installed (CI installs both on Ubuntu).
"""

from __future__ import annotations

import socket
import subprocess
import sys

import pytest

from bard import ocr
from bard.ocr import (
    BothEngines,
    MissingOcr,
    OcrReader,
    count_words,
    pick_better,
)
from fakes import FakeEngine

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
