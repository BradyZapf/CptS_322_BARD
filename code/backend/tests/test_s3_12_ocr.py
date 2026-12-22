"""S3-12: OCR for scanned PDFs and images of text.

Most tests use the fakes in tests/fakes.py (FakeOcr, FakeEngine), so they need no OCR install.
The tests under "the real engine" load Xiaomi-OCR-0 and read a page drawn with Pillow. They need
the [ocr] extra and `canvas-getter ocr download`. On a computer without them they skip with a reason; in
CI (CANVAS_GETTER_REQUIRE_OCR=1) a missing model fails them instead, so they always run there.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from canvas_getter import cli, ocr
from canvas_getter.models import OCR_HEADER, OCR_NO_TEXT_REASON, OCR_REASON, CourseFile, FileStatus
from canvas_getter.ocr import (
    MODEL_HINT,
    OCR_HINT,
    LazyEngine,
    MissingOcr,
    OcrReader,
    PageTooLong,
    check_finished,
    count_words,
    plain_markdown,
    render_scale,
)
from canvas_getter.search_index import SearchIndex
from canvas_getter.sync import SyncCoursework
from canvas_getter.user import User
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

# Kept before conftest's no_real_ocr fixture replaces it, for the tests of find_engine itself.
REAL_FIND_ENGINE = ocr.find_engine

# The skip reason for the real-engine tests (allowed in conftest.py, never in CI).
NO_REAL_OCR = "real OCR model: not installed on this computer"


# ---------------------------------------------------------------- the model's text


def test_count_words_counts_real_words_and_numbers_but_not_stray_marks():
    assert count_words("Exam 1 is on October 12") == 6
    assert count_words("o . | - x ~ ' i") == 0  # what OCR makes of a diagram
    assert count_words("is-on 12.in") == 4  # punctuation splits words, as search does


def test_a_table_in_otsl_becomes_rows_of_cells():
    raw = "<otsl><fcel>Week<fcel>Topic<nl><fcel>1<fcel>Cells<nl></otsl>"
    assert plain_markdown(raw) == "Week | Topic\n1 | Cells"


def test_markdown_and_latex_are_kept_and_other_tags_are_dropped():
    raw = "# Lab 3\n<div>Due **Friday**</div>\n\\(\\sum_{n=0}^{\\infty} x^n\\)"
    assert plain_markdown(raw) == "# Lab 3\nDue **Friday**\n\\(\\sum_{n=0}^{\\infty} x^n\\)"


def test_a_big_page_is_scaled_down_for_the_model_and_a_small_one_is_left_alone():
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    from PIL import Image

    big = ocr.fit_to_pixels(Image.new("RGB", (4000, 3000)))
    assert big.size[0] * big.size[1] <= ocr.MODEL_PIXELS
    assert abs(big.size[0] / big.size[1] - 4 / 3) < 0.01  # same shape
    small = Image.new("RGB", (800, 600))
    assert ocr.fit_to_pixels(small) is small


# ---------------------------------------------------------------- drawing PDF pages


def test_a_letter_page_is_drawn_at_200_dpi():
    assert render_scale(612, 792) == pytest.approx(200 / 72)


def test_a_poster_page_is_drawn_no_bigger_than_3000_pixels():
    scale = render_scale(2592, 3456)  # 36 x 48 inches
    assert 3456 * scale == pytest.approx(ocr.MAX_RENDER_SIDE)


def _scan_with_pages(tmp_path, n: int, size: tuple[int, int] | None = None, dpi: int = 200):
    """A real n-page scanned PDF (drawn with Pillow), for the tests that render pages."""
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    from fakes import drawn_text_image

    path = tmp_path / "scan.pdf"
    pages = [drawn_text_image(f"Page {i + 1} of the handout") for i in range(n)]
    if size:
        pages = [p.resize(size) for p in pages]
    pages[0].save(path, format="PDF", save_all=True, append_images=pages[1:], resolution=dpi)
    return path


class Recorder(FakeEngine):
    """A fake engine that keeps the timeout and image size of every read."""

    def __init__(self):
        super().__init__("xiaomi-ocr", "text")
        self.timeouts: list[float | None] = []
        self.sizes: list[tuple[int, int]] = []

    def read_image(self, image, timeout=None):
        self.timeouts.append(timeout)
        self.sizes.append(image.size)
        return super().read_image(image, timeout)


def test_a_huge_scanned_page_reaches_the_engine_capped_at_3000_pixels(tmp_path):
    # 3000 x 4000 pixels saved at 72 dpi: a 42 x 56 inch page, 11,000 pixels tall at 200 dpi.
    path = _scan_with_pages(tmp_path, 1, size=(3000, 4000), dpi=72)
    engine = Recorder()
    OcrReader(engine).read_pdf(path, [0])
    assert max(engine.sizes[0]) <= ocr.MAX_RENDER_SIDE


# ---------------------------------------------------------------- limits


def test_the_page_limit_is_checked_before_anything_is_opened_or_drawn(tmp_path):
    engine = FakeEngine("xiaomi-ocr", "text")
    reader = OcrReader(engine, max_pages=3)
    text, reason = reader.read_pdf(tmp_path / "does-not-exist.pdf", [0, 1, 2, 3])
    assert text is None
    assert reason == "too many pages to read with OCR (4, the limit is 3)"
    assert engine.calls == 0


def test_the_time_limit_is_checked_before_the_batch_is_read(tmp_path):
    # S3-12 (#117): pages are read in one batched call, so the time left is checked once, after
    # the pages are drawn and before the batch runs, not between pages in a loop.
    path = _scan_with_pages(tmp_path, 3)
    times = iter([0.0, 1900.0])  # start, then after drawing (past the limit)
    engine = FakeEngine("xiaomi-ocr", "Page text")
    reader = OcrReader(engine, clock=lambda: next(times))
    text, reason = reader.read_pdf(path, [0, 1, 2])
    assert text is None
    assert reason == "OCR took longer than the 1800 s limit"
    assert engine.calls == 0  # the batch never ran


def test_the_batch_gets_the_time_that_is_left_after_drawing(tmp_path):
    # S3-12 (#117): the whole batch shares one timeout, the seconds left once the pages are drawn.
    path = _scan_with_pages(tmp_path, 2)
    times = iter([0.0, 250.0])  # start, then after drawing
    engine = Recorder()
    OcrReader(engine, max_seconds=600, clock=lambda: next(times)).read_pdf(path, [0, 1])
    assert engine.timeouts == [350.0, 350.0]  # both pages read in one call with the same timeout


def test_a_pdf_reads_one_text_per_page_in_order(tmp_path):
    path = _scan_with_pages(tmp_path, 2)
    texts, reason = OcrReader(FakeEngine("xiaomi-ocr", "page text")).read_pdf(path, [1, 0])
    assert (texts, reason) == (["page text", "page text"], "")


def test_an_engine_error_is_a_reason_not_a_crash(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    reader = OcrReader(FakeEngine("xiaomi-ocr", error=ValueError("broken")))
    assert reader.read_pdf(path, [0]) == (None, "OCR failed (ValueError)")


def test_a_page_the_engine_could_not_finish_in_time_says_so(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    reader = OcrReader(FakeEngine("xiaomi-ocr", error=TimeoutError("OCR timeout")), max_seconds=30)
    assert reader.read_pdf(path, [0]) == (None, "OCR took longer than the 30 s limit")


def test_a_page_that_ends_with_an_end_token_is_finished():
    check_finished([5, 6, 2], eos={2}, max_new_tokens=3)  # exactly at the cap, but it ended


def test_a_page_cut_off_at_exactly_the_token_cap_is_not_saved_as_whole():
    # Review of #103: 2048 tokens with no end token passed the old check and was saved cut off.
    with pytest.raises(PageTooLong):
        check_finished([5, 6, 7], eos={2}, max_new_tokens=3)


def test_a_page_cut_off_before_the_cap_ran_out_of_time():
    with pytest.raises(TimeoutError):
        check_finished([5, 6], eos={2}, max_new_tokens=3)
    with pytest.raises(TimeoutError):
        check_finished([], eos={2}, max_new_tokens=3)


def test_a_page_too_long_to_read_says_so(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    reader = OcrReader(FakeEngine("xiaomi-ocr", error=PageTooLong("2048 tokens")))
    assert reader.read_pdf(path, [0]) == (
        None, "OCR stopped: a page has more text than it can read in one go")


def test_a_pdf_ocr_cannot_open_is_a_reason(tmp_path):
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert OcrReader(FakeEngine("xiaomi-ocr", "x")).read_pdf(bad, [0]) == (None, "OCR could not open this PDF")


# ---------------------------------------------------------------- batched reading (S3-12, #117)


class BatchRecorder(FakeEngine):
    """A fake engine that reads a whole batch in one call (like XiaomiOcrEngine.read_images), so
    a test can tell the batched path from the serial fallback. Each page reads as a fixed text,
    or the page's own text from `pages`. `batches` records the size of every batched call."""

    def __init__(self, text: str = "page text", pages: dict[int, str] | None = None,
                 error: Exception | None = None):
        super().__init__("xiaomi-ocr", text, error)
        self.pages = pages or {}
        self.batches: list[int] = []
        self.timeouts: list[float | None] = []

    def read_images(self, images, timeout=None):
        self.batches.append(len(images))
        self.timeouts.append(timeout)
        if self.error:
            raise self.error
        return [self.pages.get(i, self.text) for i in range(len(images))]


def test_batched_read_uses_read_images_when_the_engine_has_it():
    engine = BatchRecorder(pages={0: "one", 1: "two", 2: "three"})
    texts = ocr.batched_read(engine, [object(), object(), object()], timeout=120.0)
    assert texts == ["one", "two", "three"]
    assert engine.batches == [3] and engine.calls == 0 and engine.timeouts == [120.0]


def test_batched_read_falls_back_to_read_image_for_an_engine_without_batching():
    engine = FakeEngine("xiaomi-ocr", "text")  # only read_image
    texts = ocr.batched_read(engine, [object(), object()], timeout=90.0)
    assert texts == ["text", "text"] and engine.calls == 2


def test_batched_read_of_an_empty_list_reads_nothing():
    engine = BatchRecorder()
    assert ocr.batched_read(engine, [], timeout=10.0) == []
    assert engine.batches == [0]  # the engine was asked for an empty batch and gave nothing back


def test_a_batched_read_of_n_pages_matches_n_serial_reads_in_the_same_order(tmp_path):
    # The accuracy promise of #117: one batched call returns the same texts, in the same order,
    # as reading each page on its own. The page->text mapping is fixed, so the only difference
    # between the two engines is serial vs batched; the texts must match.
    path = _scan_with_pages(tmp_path, 3)
    by_page = {0: "Page one text", 1: "Page two text", 2: "Page three text"}
    order = [2, 0, 1]

    class SerialEngine(FakeEngine):
        def __init__(self):
            super().__init__("xiaomi-ocr", "x")
            self.seen = 0

        def read_image(self, image, timeout=None):
            text = by_page[order[self.seen]]
            self.seen += 1
            return text

    serial_texts, _ = OcrReader(SerialEngine()).read_pdf(path, order)

    batched = OcrReader(BatchRecorder(pages={i: by_page[page] for i, page in enumerate(order)}))
    batched_texts, reason = batched.read_pdf(path, order)

    assert reason == ""
    assert batched_texts == serial_texts == ["Page three text", "Page one text", "Page two text"]
    assert batched.engine.batches == [3]  # read in one call, not three


def test_the_pages_of_a_pdf_are_read_in_one_batched_call(tmp_path):
    path = _scan_with_pages(tmp_path, 4)
    engine = BatchRecorder()
    texts, reason = OcrReader(engine).read_pdf(path, [0, 1, 2, 3])
    assert reason == "" and len(texts) == 4
    assert engine.batches == [4]  # one call for the whole file, not four


def test_a_long_pdf_is_read_in_chunks_of_ocr_batch_pages(tmp_path):
    # A 50-page scan must not hold 50 page images in memory or lose all its work to one time-out.
    path = _scan_with_pages(tmp_path, 6)
    engine = BatchRecorder()
    texts, reason = OcrReader(engine, batch_pages=4).read_pdf(path, list(range(6)))
    assert reason == "" and len(texts) == 6
    assert engine.batches == [4, 2]
    assert ocr.OCR_BATCH_PAGES == 4


def test_the_time_limit_is_checked_before_each_chunk(tmp_path):
    path = _scan_with_pages(tmp_path, 3)
    times = iter([0.0, 10.0, 1900.0])  # start, before chunk 1, before chunk 2 (past the limit)
    engine = BatchRecorder()
    reader = OcrReader(engine, batch_pages=2, clock=lambda: next(times))
    assert reader.read_pdf(path, [0, 1, 2]) == (None, "OCR took longer than the 1800 s limit")
    assert engine.batches == [2] and engine.timeouts == [1790.0]


def test_a_single_page_file_still_reads_in_one_call(tmp_path):
    path = _scan_with_pages(tmp_path, 1)
    engine = BatchRecorder(text="the only page")
    texts, reason = OcrReader(engine).read_pdf(path, [0])
    assert (texts, reason) == (["the only page"], "")
    assert engine.batches == [1]


def test_a_batch_that_times_out_is_a_time_limit_reason(tmp_path):
    path = _scan_with_pages(tmp_path, 3)
    engine = BatchRecorder(error=TimeoutError("OCR timeout"))
    reader = OcrReader(engine, max_seconds=30)
    assert reader.read_pdf(path, [0, 1, 2]) == (None, "OCR took longer than the 30 s limit")


def test_a_batch_with_a_page_too_long_is_a_page_too_long_reason(tmp_path):
    path = _scan_with_pages(tmp_path, 2)
    engine = BatchRecorder(error=PageTooLong("2048 tokens"))
    assert OcrReader(engine).read_pdf(path, [0, 1]) == (
        None, "OCR stopped: a page has more text than it can read in one go")


def test_a_batch_engine_error_is_a_reason_not_a_crash(tmp_path):
    path = _scan_with_pages(tmp_path, 2)
    engine = BatchRecorder(error=ValueError("broken"))
    assert OcrReader(engine).read_pdf(path, [0, 1]) == (None, "OCR failed (ValueError)")


def test_strip_pad_trims_trailing_padding_so_a_finished_page_stays_finished():
    # A batch left-pads shorter rows; a page that ended early is filled with the pad id after its
    # end token. _strip_pad must leave the end token last so check_finished sees it finished.
    from canvas_getter.ocr import _strip_pad

    assert _strip_pad([5, 6, 2, 9, 9], pad=9, eos={2}) == [5, 6, 2]  # 9 is a plain pad
    # When the pad id is also an end token, keep exactly one so the page reads as finished.
    assert _strip_pad([5, 6, 2, 2, 2], pad=2, eos={2}) == [5, 6, 2]
    # A row with no padding (ran to the cap or timed out) is returned whole.
    assert _strip_pad([5, 6, 7], pad=9, eos={2}) == [5, 6, 7]
    assert _strip_pad([5, 6, 7], pad=None, eos={2}) == [5, 6, 7]


def test_strip_pad_then_check_finished_reproduces_the_per_page_decision():
    from canvas_getter.ocr import _strip_pad

    eos = {2}
    # Finished page, padded out in a batch: no error.
    check_finished(_strip_pad([5, 6, 2, 2, 2], pad=2, eos=eos), eos, max_new_tokens=100)
    # Cut off at the token cap (no end token, no padding): PageTooLong.
    with pytest.raises(PageTooLong):
        check_finished(_strip_pad([5, 6, 7], pad=2, eos=eos), eos, max_new_tokens=3)


# ---------------------------------------------------------------- image files


def test_an_image_file_is_read_with_the_whole_time_limit(tmp_path):
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    from fakes import drawn_text_image

    path = tmp_path / "note.png"
    drawn_text_image("Lab notebook due Monday").save(path)
    engine = Recorder()
    assert OcrReader(engine, max_seconds=900).read_image_file(path) == ("text", "")
    assert engine.timeouts == [900]


def test_a_file_that_is_not_an_image_is_a_reason_not_a_crash(tmp_path):
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    path = tmp_path / "photo.png"
    path.write_bytes(b"not really a png")
    text, reason = OcrReader(FakeEngine("xiaomi-ocr", "x")).read_image_file(path)
    assert text is None and reason == "OCR failed (UnidentifiedImageError)"


def test_an_image_the_engine_could_not_finish_in_time_says_so(tmp_path):
    pytest.importorskip("PIL", reason="needs the [ocr] extra")
    from fakes import drawn_text_image

    path = tmp_path / "note.png"
    drawn_text_image("Lab notebook due Monday").save(path)
    reader = OcrReader(FakeEngine("xiaomi-ocr", error=TimeoutError("OCR timeout")), max_seconds=45)
    assert reader.read_image_file(path) == (None, "OCR took longer than the 45 s limit")


# ---------------------------------------------------------------- loading the model once


def test_the_model_is_not_loaded_until_a_page_needs_it_and_then_only_once():
    built = []

    def make():
        built.append(1)
        return FakeEngine("xiaomi-ocr", "text")

    lazy = LazyEngine(make, "xiaomi-ocr")
    assert built == []
    assert lazy.read_image(object()) == "text"
    assert lazy.read_image(object()) == "text"
    assert built == [1]


def test_a_model_that_fails_to_load_is_tried_once_per_sync_not_once_per_file():
    tries = []

    def make():
        tries.append(1)
        raise OSError("model files are damaged")

    lazy = LazyEngine(make, "xiaomi-ocr")
    for _ in range(3):
        with pytest.raises(OSError, match="damaged"):
            lazy.read_image(object())
    assert tries == [1]


# ---------------------------------------------------------------- finding the engine


def test_without_the_ocr_extra_find_engine_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: False)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, MissingOcr) and found.hint == OCR_HINT
    assert 'pip install ".[ocr]"' in found.hint and "canvas-getter ocr download" in found.hint


def test_without_the_model_find_engine_says_to_download_it(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "model_downloaded", lambda: False)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, MissingOcr) and found.hint == MODEL_HINT


def test_with_the_model_on_disk_find_engine_gives_a_reader_but_loads_nothing(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "model_downloaded", lambda: True)

    def must_not_load(*args, **kwargs):
        raise AssertionError("find_engine loaded the model")
    monkeypatch.setattr(ocr, "XiaomiOcrEngine", must_not_load)
    found = REAL_FIND_ENGINE()
    assert isinstance(found, OcrReader) and isinstance(found.engine, LazyEngine)


def test_model_downloaded_looks_only_on_disk_at_the_pinned_revision(monkeypatch):
    pytest.importorskip("huggingface_hub", reason="needs the [ocr] extra")
    import huggingface_hub

    seen = {}

    def fake_snapshot(repo, revision=None, local_files_only=False):
        seen.update(repo=repo, revision=revision, local=local_files_only)
        raise FileNotFoundError("not in the cache")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    assert ocr.model_downloaded() is False
    assert seen == {"repo": ocr.OCR_MODEL, "revision": ocr.OCR_MODEL_REVISION, "local": True}


def test_canvas_getter_imports_and_syncs_without_any_ocr_package():
    """OCR is optional: with the OCR packages blocked, Canvas Getter's modules still import."""
    blocked = ["torch", "torchvision", "transformers", "huggingface_hub", "pypdfium2", "PIL"]
    code = (
        "import sys\n"
        f"for name in {blocked!r}:\n"
        "    sys.modules[name] = None  # importing it now raises ImportError\n"
        "import canvas_getter.ocr, canvas_getter.models, canvas_getter.sync, canvas_getter.cli\n"
        "print(type(canvas_getter.ocr.find_engine()).__name__)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "MissingOcr"


# ---------------------------------------------------------------- canvas-getter ocr download


class FakeModel:
    """Stands in for XiaomiOcrEngine in the download tests: reads every image as `text`."""

    text = "Canvas Getter OCR check 2026"
    error: Exception | None = None

    def read_image(self, image, timeout=None):
        if self.error:
            raise self.error
        return self.text


@pytest.fixture
def download(monkeypatch):
    """Run download_and_check with the download and the model faked; returns (code, lines)."""
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    monkeypatch.setattr(ocr, "check_image", lambda: object())
    monkeypatch.setattr(ocr, "download_model", lambda: "/cache/xiaomi")

    def run(model: FakeModel | None = None):
        monkeypatch.setattr(ocr, "XiaomiOcrEngine", lambda: model or FakeModel())
        lines: list[str] = []
        return ocr.download_and_check(lines.append), lines
    return run


def test_download_gets_the_model_and_proves_it_reads(download):
    code, lines = download()
    assert code == 0
    assert "only this once" in lines[0]
    assert lines[-1] == "OCR is ready. It read the check image as: Canvas Getter OCR check 2026"


def test_download_without_the_ocr_extra_says_how_to_install_it(download, monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: False)
    code, lines = download()
    assert (code, lines) == (1, [OCR_HINT])


def test_a_failed_download_says_to_run_it_again(download, monkeypatch):
    def offline():
        raise ConnectionError("no internet")
    monkeypatch.setattr(ocr, "download_model", offline)
    code, lines = download()
    assert code == 1
    assert "The download failed (ConnectionError: no internet)" in lines[-1]
    assert "picks up where it stopped" in lines[-1]


def test_a_model_that_downloads_but_cannot_read_is_reported(download):
    broken = FakeModel()
    broken.error = RuntimeError("bad weights")
    code, lines = download(broken)
    assert code == 1 and "could not read the check image (RuntimeError)" in lines[-1]


def test_a_model_that_misreads_the_check_image_is_reported(download):
    wrong = FakeModel()
    wrong.text = "zzz"
    code, lines = download(wrong)
    assert code == 1 and "read the check image as 'zzz'" in lines[-1]


def test_canvas_getter_ocr_download_runs_the_download(monkeypatch):
    # The wiring check: drop the "ocr" command from cli.main and this fails.
    ran = []
    monkeypatch.setattr(ocr, "download_and_check", lambda: ran.append(1) or 0)
    assert cli.main(["ocr", "download"]) == 0
    assert ran == [1]


# ---------------------------------------------------------------- the real engine


def need_real_ocr() -> None:
    """Skip (fail in CI) unless the [ocr] extra and the downloaded model are here."""
    if ocr._extra_installed() and ocr.model_downloaded():
        return
    if os.environ.get("CANVAS_GETTER_REQUIRE_OCR"):
        pytest.fail("CANVAS_GETTER_REQUIRE_OCR is set but the OCR model is missing: run `canvas-getter ocr download`")
    pytest.skip(NO_REAL_OCR)


@pytest.fixture(scope="module")
def real_engine():
    """One real Xiaomi-OCR engine for the whole module: it takes about 4 GB to load."""
    need_real_ocr()
    return ocr.XiaomiOcrEngine()


def test_real_engine_loads_and_reads_without_the_network(monkeypatch):
    need_real_ocr()
    from fakes import drawn_text_image

    def no_network(*args, **kwargs):
        raise AssertionError("OCR tried to use the network during a read")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    engine = ocr.XiaomiOcrEngine()  # loaded here on purpose, with the network blocked
    text = engine.read_image(drawn_text_image("Greenhouse lab moved to Thursday"), timeout=600)
    assert "Greenhouse" in text and "Thursday" in text


def test_real_find_engine_reads_a_drawn_scan(tmp_path, monkeypatch, real_engine):
    monkeypatch.setattr(ocr, "XiaomiOcrEngine", lambda: real_engine)  # reuse the loaded model
    found = REAL_FIND_ENGINE()
    assert isinstance(found, OcrReader)
    from fakes import drawn_scan_pdf

    path = tmp_path / "scan.pdf"
    path.write_bytes(drawn_scan_pdf("Exam 1 is on October 12", "Bring a pencil"))
    texts, reason = found.read_pdf(path, [0])
    assert reason == ""
    assert "October" in texts[0] and "pencil" in texts[0]


def test_real_engine_reads_an_image_file(tmp_path, real_engine):
    from fakes import drawn_text_image

    path = tmp_path / "board-photo.png"
    drawn_text_image("Quiz 4 covers chapters 7 and 8").save(path)
    text, reason = OcrReader(real_engine).read_image_file(path)
    assert reason == "" and "Quiz" in text and "chapters" in text


def test_real_engine_stops_when_the_time_runs_out(real_engine):
    from fakes import drawn_text_image

    with pytest.raises(TimeoutError):
        real_engine.read_image(drawn_text_image("A page that cannot be read in 1 ms"), timeout=0.001)


def test_real_engine_refuses_a_page_cut_off_by_the_token_cap(real_engine, monkeypatch):
    from fakes import drawn_text_image

    monkeypatch.setattr(ocr, "MAX_NEW_TOKENS", 3)  # far fewer than this page needs
    with pytest.raises(PageTooLong):
        real_engine.read_image(drawn_text_image("Greenhouse lab moved to Thursday"), timeout=600)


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
    (locked_pdf("Answer key", password="secret"), "locked with a password Canvas Getter does not have"),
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
    assert 'pip install ".[ocr]"' in f.status_reason and "canvas-getter ocr download" in f.status_reason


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


# ---------------------------------------------------------------- OCR in the background (#117)


class WaitingOcr(FakeOcr):
    """A FakeOcr that will not finish a read until `go` is set, so a test can tell whether the
    sync kept going while a scan was being read."""

    def __init__(self, go, **kwargs):
        super().__init__(**kwargs)
        self.go = go
        self.waited: list[bool] = []

    def read_pdf(self, path, pages):
        self.waited.append(self.go.wait(timeout=10))
        return super().read_pdf(path, pages)


def test_the_sync_keeps_going_while_a_scan_is_read_with_ocr(fc, archive):
    # #117: OCR ran inline, so one long scan held up every file and course after it.
    import threading

    c = fc.course(1)
    c.file("handout.pdf", scanned_pdf())
    c.file("notes.pdf", text_pdf("Readable notes about osmosis"))
    go = threading.Event()
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        if "saved notes.pdf" in line:
            go.set()  # the typed file after the scan was saved while OCR was still waiting

    engine = WaitingOcr(go)
    report = SyncCoursework(fc.connection(), archive, progress=say, ocr=engine).sync()

    assert engine.waited == [True]
    md = md_beside(saved(archive, "handout*.pdf")).read_text(encoding="utf-8")
    assert md.startswith(OCR_HEADER) and SCAN_TEXT in md
    assert file_item(report, "handout.pdf").status_reason == OCR_REASON
    assert found(archive, "Sloan pencil") == ["FAKE-101 / handout.pdf"]
    assert "  handout.pdf: read from a scan with OCR" in lines


class CrashingOcr(FakeOcr):
    def read_pdf(self, path, pages):
        raise RuntimeError("the OCR worker fell over")


def test_an_ocr_crash_in_the_background_is_a_reason_not_a_crashed_sync(fc, archive):
    c = fc.course(1)
    c.file("scan.pdf", scanned_pdf())
    c.file("notes.pdf", text_pdf("Readable notes about osmosis"))

    report = ocr_sync(fc, archive, CrashingOcr())

    assert ("scan.pdf", "OCR failed (RuntimeError)") in report.missed
    assert md_beside(saved(archive, "notes*.pdf")).exists()
    assert ocr_sync(fc, archive, CrashingOcr()).missed  # remembered, and still reported


def test_ocr_finishes_before_search_by_meaning_is_updated(fc, archive, monkeypatch):
    # The meaning index embeds new .md files at the end of a sync, so OCR text must be there.
    fc.course(1).file("handout.pdf", scanned_pdf())
    seen = []
    monkeypatch.setattr(SyncCoursework, "_update_meaning_index",
                        lambda self, report: seen.append(
                            md_beside(saved(archive, "handout*.pdf")).exists()))

    ocr_sync(fc, archive, FakeOcr())

    assert seen == [True]


def test_turning_ocr_on_later_still_reads_an_unchanged_scan_in_the_background(fc, archive):
    import threading

    c = fc.course(1)
    c.file("handout.pdf", scanned_pdf())
    c.file("notes.pdf", text_pdf("Readable notes about osmosis"))
    ocr_sync(fc, archive, None)
    go = threading.Event()
    go.set()
    engine = WaitingOcr(go)

    report = ocr_sync(fc, archive, engine)

    assert engine.waited == [True] and not report.missed
    assert found(archive, "Sloan pencil") == ["FAKE-101 / handout.pdf"]


def test_the_ocr_worker_runs_reads_in_order_and_hands_back_errors():
    from canvas_getter.sync import OcrWorker

    worker = OcrWorker()
    try:
        done: list[int] = []
        first = worker.submit(done.append, 1)
        second = worker.submit(done.append, 2)
        broken = worker.submit(int, "not a number")
        assert first.result(timeout=5) is None and second.result(timeout=5) is None
        assert done == [1, 2]
        with pytest.raises(ValueError):
            broken.result(timeout=5)
    finally:
        worker.stop()


def test_stopping_the_ocr_worker_cancels_reads_not_started_and_never_blocks_exit():
    # Ctrl+C mid-sync must not wait for queued scans; the running page is a daemon thread's.
    import threading

    from canvas_getter.sync import OcrWorker

    release = threading.Event()
    worker = OcrWorker()
    running = worker.submit(release.wait, 5)
    queued = worker.submit(lambda: "should never run")
    while not running.running():
        pass
    worker.stop()
    release.set()

    assert queued.cancelled()
    assert running.result(timeout=5) is True
    assert all(t.daemon for t in threading.enumerate() if t.name == "canvas-getter-ocr")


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
    """A connected user whose `canvas-getter sync` reaches a FakeCanvas with one scanned PDF."""
    with FakeCanvas() as canvas:
        canvas.course(1).file("handout.pdf", scanned_pdf())
        user = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
        user.config_file.parent.mkdir()
        user.config_file.write_text(json.dumps({"url": URL, "token": TOKEN}))
        monkeypatch.setattr(cli, "User", lambda: user)
        yield user


def save_ocr_setting(user: User, on: bool) -> None:
    """#130. Save the OCR setting in the user's config, as `canvas-getter ocr on` / `off` would."""
    config = json.loads(user.config_file.read_text())
    config["choices"] = {"ocr": on}
    user.config_file.write_text(json.dumps(config))


def test_canvas_getter_sync_reads_scans_with_the_engine_find_engine_found(cli_user, monkeypatch, capsys):
    # The wiring check: drop `ocr=ocr.find_engine()` from the CLI and this fails.
    save_ocr_setting(cli_user, True)  # #130: OCR is off unless the user turns it on
    fake = FakeOcr()
    monkeypatch.setattr(ocr, "find_engine", lambda: fake)

    assert cli.main(["sync"]) == 0

    assert [(kind, pages) for kind, _, pages in fake.calls] == [("pdf", (0,))]
    assert "with OCR..." in capsys.readouterr().err
    (original,) = (cli_user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    assert md_beside(original).read_text(encoding="utf-8").startswith(OCR_HEADER)


def test_erase_removes_the_ocr_md_copies(cli_user, monkeypatch):
    save_ocr_setting(cli_user, True)
    monkeypatch.setattr(ocr, "find_engine", lambda: FakeOcr())
    cli.main(["sync"])
    (original,) = (cli_user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    assert md_beside(original).exists()
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert cli.main(["erase"]) == 0

    assert not md_beside(original).exists() and not cli_user.storage_path.exists()


# ---------------------------------------------------------------- #130: OCR is off unless turned on


def counting_engine(monkeypatch, fake) -> list[int]:
    """Make find_engine give `fake`, and count how often a sync looked for an engine at all."""
    looked: list[int] = []
    monkeypatch.setattr(ocr, "find_engine", lambda: looked.append(1) or fake)
    return looked


def handout_md(user: User) -> Path:
    (original,) = (user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    return md_beside(original)


def test_with_the_setting_off_the_engine_is_never_called_even_when_installed(cli_user, monkeypatch, capsys):
    fake = FakeOcr()
    looked = counting_engine(monkeypatch, fake)

    assert cli.main(["sync"]) == 0  # no OCR setting saved: the default, off

    assert fake.calls == [] and looked == []
    assert not handout_md(cli_user).exists()
    out = capsys.readouterr().out
    # the coverage report lists the scan, with a reason that names the fix
    (line,) = [line for line in out.splitlines() if "handout.pdf" in line]
    assert "no text found, probably a scan; OCR is turned off" in line
    assert "`canvas-getter ocr on`" in line and "`canvas-getter sync --ocr`" in line
    assert "not recommended on laptops" in line


def test_the_saved_setting_off_skips_ocr(cli_user, monkeypatch):
    save_ocr_setting(cli_user, False)
    fake = FakeOcr()
    counting_engine(monkeypatch, fake)

    assert cli.main(["sync"]) == 0

    assert fake.calls == []


def test_canvas_getter_sync_ocr_runs_ocr_for_one_sync_with_the_setting_off(cli_user, monkeypatch):
    fake = FakeOcr()
    counting_engine(monkeypatch, fake)

    assert cli.main(["sync", "--ocr"]) == 0

    assert [kind for kind, _, _ in fake.calls] == ["pdf"]
    assert handout_md(cli_user).read_text(encoding="utf-8").startswith(OCR_HEADER)
    assert cli_user.load_choices().ocr is False  # one sync only: the setting is not changed


def test_canvas_getter_sync_no_ocr_skips_ocr_for_one_sync_with_the_setting_on(cli_user, monkeypatch):
    save_ocr_setting(cli_user, True)
    fake = FakeOcr()
    looked = counting_engine(monkeypatch, fake)

    assert cli.main(["sync", "--no-ocr"]) == 0

    assert fake.calls == [] and looked == []
    assert cli_user.load_choices().ocr is True


def test_the_quiet_scheduled_sync_honours_the_flag_too(cli_user, monkeypatch, tmp_path):
    from canvas_getter import schedule

    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path)
    fake = FakeOcr()
    counting_engine(monkeypatch, fake)

    assert cli.main(["sync", "--quiet", "--ocr"]) == 0

    assert len(fake.calls) == 1


def test_turning_ocr_on_later_reads_the_scan_skipped_before_without_a_full_resync(cli_user, monkeypatch, capsys):
    fake = FakeOcr()
    counting_engine(monkeypatch, fake)
    cli.main(["sync"])  # off: the scan is saved, unread
    (original,) = (cli_user.storage_path / "FAKE-101" / "files").glob("handout*.pdf")
    downloaded_at = original.stat().st_mtime_ns
    assert fake.calls == []

    assert cli.main(["ocr", "on"]) == 0
    capsys.readouterr()
    assert cli.main(["sync"]) == 0

    assert len(fake.calls) == 1
    assert original.stat().st_mtime_ns == downloaded_at  # unchanged file, not downloaded again
    assert found(cli_user.storage_path, "Sloan pencil") == ["FAKE-101 / handout.pdf"]
    cli.main(["sync"])
    assert len(fake.calls) == 1  # and it is not read again after that


def test_turning_ocr_on_later_reads_a_skipped_image(fc, archive):
    fc.course(1).file("whiteboard.png", b"fake png bytes")
    ocr_sync(fc, archive, MissingOcr(ocr.OCR_OFF_HINT))
    fake = FakeOcr()

    ocr_sync(fc, archive, fake)

    assert len(fake.calls) == 1
    assert found(archive, "Sloan pencil") == ["FAKE-101 / whiteboard.png"]


def test_a_mixed_pdf_with_ocr_off_lists_its_unread_pages_and_how_to_turn_ocr_on(fc, archive):
    fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))

    report = ocr_sync(fc, archive, MissingOcr(ocr.OCR_OFF_HINT))

    ((what, reason),) = report.missed
    assert what == "mixed.pdf"
    assert reason == f"1 of 2 pages not read: no text found, probably a scan; {ocr.OCR_OFF_HINT}"


def test_canvas_getter_ocr_on_and_off_save_the_setting_and_keep_the_token(cli_user, capsys):
    assert cli_user.load_choices().ocr is False  # the default

    assert cli.main(["ocr", "on"]) == 0
    assert cli_user.load_choices().ocr is True
    assert json.loads(cli_user.config_file.read_text())["token"] == TOKEN
    assert cli.main(["ocr", "status"]) == 0
    assert "OCR on sync is on." in capsys.readouterr().out

    assert cli.main(["ocr", "off"]) == 0
    assert cli_user.load_choices().ocr is False
    capsys.readouterr()
    assert cli.main(["ocr", "status"]) == 0
    assert "OCR on sync is off" in capsys.readouterr().out


def test_canvas_getter_ocr_on_installs_and_downloads_nothing_and_says_what_is_missing(cli_user, monkeypatch, capsys):
    def no_download(*args, **kwargs):
        raise AssertionError("turning OCR on must never download or install")

    monkeypatch.setattr(ocr, "download_model", no_download)
    monkeypatch.setattr(ocr, "download_and_check", no_download)
    monkeypatch.setattr(ocr, "find_engine", lambda: MissingOcr())  # the [ocr] extra is not installed

    assert cli.main(["ocr", "on"]) == 0

    out = capsys.readouterr().out
    assert "OCR on sync is on" in out and OCR_HINT in out
    assert "not recommended on laptops" in out
    assert cli_user.load_choices().ocr is True


def test_a_sync_with_ocr_on_but_not_installed_says_how_to_install_it(cli_user, monkeypatch, capsys):
    save_ocr_setting(cli_user, True)
    monkeypatch.setattr(ocr, "find_engine", lambda: MissingOcr(MODEL_HINT))

    assert cli.main(["sync"]) == 0

    (line,) = [line for line in capsys.readouterr().out.splitlines() if "handout.pdf" in line]
    assert MODEL_HINT in line and "turned off" not in line


def test_canvas_getter_ocr_on_without_a_connection_saves_nothing_and_says_why(tmp_path, monkeypatch, capsys):
    user = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    monkeypatch.setattr(cli, "User", lambda: user)

    assert cli.main(["ocr", "on"]) == 1

    assert "Could not change the OCR setting: Connect to Canvas" in capsys.readouterr().out
    assert not user.config_file.exists()


@pytest.mark.parametrize("saved", ["yes", 1, None, "true"])
def test_an_ocr_setting_that_is_not_true_means_off(cli_user, saved):
    config = json.loads(cli_user.config_file.read_text())
    config["choices"] = {"ocr": saved}
    cli_user.config_file.write_text(json.dumps(config))

    assert cli_user.load_choices().ocr is False


def test_the_web_sync_button_follows_the_saved_ocr_setting(cli_user, monkeypatch, tmp_path):
    from canvas_getter import schedule
    from canvas_getter.web.server import WebServer

    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path)
    fake = FakeOcr()
    counting_engine(monkeypatch, fake)
    cli_user.storage_path.mkdir(parents=True, exist_ok=True)

    def press_sync() -> None:
        server = WebServer(cli_user.storage_path, secret="s" * 64, user=cli_user)
        client = server.app.test_client()
        client.post(f"/{server.secret}/sync", data={"csrf_token": server.csrf_token})
        assert server.sync_job.wait(30)

    press_sync()  # setting off
    assert fake.calls == []

    save_ocr_setting(cli_user, True)
    press_sync()
    assert len(fake.calls) == 1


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


def test_turning_ocr_on_later_reads_the_scanned_pages_of_an_unchanged_mixed_pdf(fc, archive):
    fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))
    assert ocr_sync(fc, archive, MissingOcr()).missed  # saved with the scanned page not read
    fake = FakeOcr()

    report = ocr_sync(fc, archive, fake)

    assert len(fake.calls) == 1 and not report.missed
    assert found(archive, "Sloan pencil") == ["FAKE-101 / mixed.pdf"]


@pytest.mark.parametrize("engine", [FakeOcr(), MissingOcr()], ids=["ocr", "no-ocr"])
def test_an_unchanged_typed_pdf_is_not_read_again_with_ocr_wired_in(fc, archive, monkeypatch, engine):
    # NFR-03 (#110): re-extracting every saved PDF was half of an unchanged sync's time. OCR
    # must not bring that back: only PDFs saved with pages not read are opened again.
    from canvas_getter import models

    fc.course(1).file("notes.pdf", text_pdf("Readable notes about osmosis"))
    ocr_sync(fc, archive, engine)
    opened = []
    real = models._pdf_pages
    monkeypatch.setattr(models, "_pdf_pages", lambda path: opened.append(path) or real(path))

    report = ocr_sync(fc, archive, engine)

    assert opened == []
    assert not report.missed
    assert file_item(report, "notes.pdf").status_reason == "unchanged since the last sync"


def test_with_no_ocr_given_a_mixed_pdf_is_not_listed_as_in_s2_11(fc, archive):
    fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))

    assert not ocr_sync(fc, archive, None).missed
    assert not ocr_sync(fc, archive, None).missed


# ---------------------------------------------------------------- blank pages in typed PDFs


def blank_page_pdf(*lines: str) -> bytes:
    """A two-page PDF: page 1 is text_pdf(*lines), page 2 is truly blank (no text, no image)."""
    import io

    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pdf(*lines))))
    writer.add_blank_page()
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_blank_page_in_a_typed_pdf_is_not_reported_as_not_read(tmp_path):
    path = tmp_path / "syllabus.pdf"
    path.write_bytes(blank_page_pdf("Office hours are Tuesdays"))
    f = CourseFile(item_id=1, title="syllabus.pdf", course_code="FAKE-101")

    assert f.extract_text(path, FakeOcr(text="")) is True

    assert f.status != FileStatus.UNREADABLE and "not read" not in f.status_reason
    assert "Office hours" in md_beside(path).read_text(encoding="utf-8")
    assert f.ocr_tried == OCR_NO_TEXT_REASON  # remembered, so the page is not OCR'd every sync


def test_a_typed_pdf_with_a_blank_page_is_not_listed_and_not_read_again(fc, archive):
    fc.course(1).file("syllabus.pdf", blank_page_pdf("Office hours are Tuesdays"))
    engine = FakeOcr(text="")

    first = ocr_sync(fc, archive, engine)
    second = ocr_sync(fc, archive, engine)

    assert not first.missed and not second.missed
    assert len(engine.calls) == 1  # the second sync does not OCR the blank page again
    assert found(archive, "office hours") == ["FAKE-101 / syllabus.pdf"]
