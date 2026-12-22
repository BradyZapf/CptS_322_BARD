"""#136: the page picker wired into reading. The real OcrReader with a fake engine and a fake line
finder; every page and picture is drawn by the test."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

pytest.importorskip("PIL")
pytest.importorskip("pypdfium2")

from PIL import Image  # noqa: E402

from canvas_getter import models, ocr  # noqa: E402
from canvas_getter.models import OCR_REASON, CourseFile, FileStatus  # noqa: E402
from canvas_getter.sync import SyncCoursework  # noqa: E402
from fakes import FakeCanvas  # noqa: E402
from test_s2_c_file_types import box, deck, picture  # noqa: E402
from test_s3_12_page_picker import BODY, FULL, TYPED, FakeDetector, pdf, scribble  # noqa: E402

READ = "handwritten mitochondria lecture about cellular respiration"


class Engine:
    """Reads any picture as `text`; `fail` makes every read an error."""

    name = "rapidocr"

    def __init__(self, text: str = READ):
        self.text, self.sizes, self.fail = text, [], False

    def read_image(self, image, timeout=None) -> str:
        if self.fail:
            raise ValueError("secret page text")
        self.sizes.append(image.size)
        return self.text


def reader(engine, detect=None, budget=None, clock=None):
    more = {"clock": clock} if clock else {}
    return ocr.OcrReader(engine, budget=budget, find_lines=lambda: detect, **more)


def ticking():
    return iter(range(0, 10_000_000, 60)).__next__  # every look at the clock is a minute later


def item(path) -> CourseFile:
    return CourseFile(item_id=1, title=Path(path).name, file_name=Path(path).name,
                      course_code="FAKE-101")


def md(path) -> str:
    return Path(f"{path}.md").read_text(encoding="utf-8")


def extract(path, ocr_reader) -> CourseFile:
    f = item(path)
    f.extract_text(Path(path), ocr_reader)
    return f


FIND_ENGINE = ocr.find_engine  # the real one: conftest says "no OCR" in each test


def test_the_readers_canvas_getter_makes_pick_pages(monkeypatch):
    for name in (ocr.LIGHT, ocr.ACCURATE):
        monkeypatch.setattr(ocr, "chosen_engine", lambda saved, n=name: n)
        assert FIND_ENGINE().picks
    assert not ocr.OcrReader(Engine()).picks


def test_a_scan_with_a_typed_page_number_is_read_and_keeps_the_number(tmp_path):
    path = pdf(tmp_path, (scribble(), (0, 0, 612, 700), "page 12", 0))
    f = extract(path, reader(Engine(), FakeDetector(*BODY)))
    assert f.status_reason == OCR_REASON and f.picked
    assert md(path).endswith(f"[page 1]\npage 12\n{READ}")


def test_typed_blank_and_repeated_pages_are_not_read(tmp_path):
    engine = Engine()
    path = pdf(tmp_path, (None, None, TYPED, 0), (Image.new("L", (100, 100), 255), FULL, "", 0),
               (scribble(), FULL, "", 0), (scribble(), FULL, "", 0))
    f = extract(path, reader(engine))
    assert len(engine.sizes) == 1
    assert md(path).count(READ) == 2  # the repeat reuses the text already read
    assert f.status_reason == OCR_REASON and not models.is_partly_read(f) and f.ocr_tried == ""


def test_a_typed_pdf_and_ocr_off_are_byte_for_byte_as_before(tmp_path):
    path = pdf(tmp_path, (None, None, TYPED, 0))
    extract(path, None)
    before = Path(f"{path}.md").read_bytes()
    for other in (ocr.MissingOcr(), reader(Engine())):
        Path(f"{path}.md").unlink()
        f = extract(path, other)
        assert Path(f"{path}.md").read_bytes() == before and f.status is None


def test_the_same_page_in_another_file_is_not_read_again(tmp_path):
    engine = Engine()
    shared = reader(engine)
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        path = pdf(tmp_path / name, (scribble(), FULL, "", 0))
        extract(path, shared)
        assert READ in md(path)
    assert len(engine.sizes) == 1


def test_only_the_picture_is_read_and_only_new_lines_are_added(tmp_path):
    engine = Engine(f"{TYPED}\n{READ}")
    path = pdf(tmp_path, (scribble(size=(800, 500)), (60, 150, 480, 300), TYPED, 0))
    boxes = [(0.15, y, 0.8, y + 0.03) for y in (0.50, 0.55, 0.60, 0.65)]
    extract(path, reader(engine, FakeDetector(*boxes)))
    [(width, height)] = engine.sizes
    assert width > height  # a crop: the whole page is taller than wide
    assert md(path).endswith(f"[page 1]\n{TYPED}\n{READ}")


def test_a_garbled_text_layer_is_replaced(tmp_path):
    path = pdf(tmp_path, (scribble(), FULL, "!#$%&()*+,-./:;<=>?@[]^_{|}~" * 2, 0))
    extract(path, reader(Engine()))
    assert md(path).endswith(f"[page 1]\n{READ}")


def test_typed_text_survives_an_ocr_failure(tmp_path):
    engine = Engine()
    engine.fail = True
    path = pdf(tmp_path, (None, None, TYPED, 0), (scribble(), FULL, "", 0))
    f = extract(path, reader(engine))
    assert TYPED in md(path) and "secret" not in f.status_reason
    assert f.status != FileStatus.UNREADABLE and models.is_partly_read(f)
    assert f.ocr_tried == "OCR failed (ValueError)" and not (tmp_path / ocr.PAGES_DIR).exists()


@pytest.mark.parametrize("budget", [30, 90, 150])  # in picking, and in reading
def test_the_time_limit_stops_and_the_next_sync_finishes(tmp_path, budget):
    engine, detect = Engine(), FakeDetector(*BODY)
    path = pdf(tmp_path, *[(scribble(seed), (0, 0, 612, 700), f"page {seed}", 0)
                           for seed in (1, 2, 3)])
    f = extract(path, reader(engine, detect, budget, ticking()))
    assert "waiting for the next sync" in f.status_reason and not f.picked
    assert all(f"page {n}" in md(path) for n in (1, 2, 3))  # typed text is there already
    assert len(engine.sizes) < 3 and ocr.pages_left(Path(path)) >= 1

    f = item(path)
    f.check_still_readable(Path(path), reader(engine, detect))
    assert f.status_reason == OCR_REASON and f.picked
    assert md(path).count(READ) == 3 and len(engine.sizes) == 3
    assert detect.calls == 3  # each page was picked once
    assert not (tmp_path / ocr.PAGES_DIR).exists()


class Batches(Engine):
    """An engine that reads several pictures in one call, like the accurate one."""

    def __init__(self):
        super().__init__()
        self.calls = []

    def read_images(self, images, timeout=None):
        self.calls.append(len(images))
        return [self.read_image(image) for image in images]


def test_the_accurate_engine_still_gets_several_pages_in_one_call(tmp_path):
    engine = Batches()
    path = pdf(tmp_path, *[(scribble(seed), FULL, "", 0) for seed in (1, 2, 2, 3, 4, 5, 6)])
    extract(path, reader(engine))
    assert engine.calls == [2, 4] and md(path).count(READ) == 7  # the repeat is read once


def test_pictures_that_failed_on_typed_pages_stay_reported(fc, tmp_path):
    made = pdf(tmp_path, (scribble(), (0, 0, 612, 700), "page 12", 0))
    fc.course(1).file("notes.pdf", Path(made).read_bytes())
    engine = Engine()
    engine.fail = True
    for _ in range(3):
        report = sync(fc, tmp_path / "archive", reader(engine, FakeDetector(*BODY)))
        assert any("notes.pdf" in what and "pages not read" in why for what, why in report.missed)


def test_the_count_of_waiting_pages_uses_the_picks(tmp_path):
    path = tmp_path / "f.pdf"
    path.write_bytes(b"x")
    picks = {0: {"read": False, "same": False, "hash": "", "regions": []},
             1: {"read": True, "same": False, "hash": "h", "regions": []}}
    ocr.save_pages(path, [0, 1, 2, 3], {0: ""}, picks=picks, untyped=[3])
    assert ocr.pages_left(path) == 2  # page 1 is picked to read, page 3 has no text layer
    ocr.save_pages(path, [0, 1, 2, 3], {}, picks={}, untyped=[])
    assert ocr.pages_left(path) == 1  # all typed, none picked: not four pages of reading


def sync(fc, archive, ocr_reader):
    return SyncCoursework(fc.connection(), archive, ocr=ocr_reader).sync()


@pytest.fixture
def fc():
    with FakeCanvas() as canvas:
        yield canvas


def test_an_archive_saved_without_ocr_is_picked_once_after_ocr_is_on(fc, tmp_path):
    made = pdf(tmp_path, (scribble(), (0, 0, 612, 700), "page 12", 0),
               (None, None, TYPED, 0))
    fc.course(1).file("notes.pdf", Path(made).read_bytes())
    archive = tmp_path / "archive"
    sync(fc, archive, None)
    (copy,) = (archive / "FAKE-101" / "files").glob("notes*.pdf.md")
    assert READ not in copy.read_text(encoding="utf-8")

    engine, detect = Engine(), FakeDetector(*BODY)
    sync(fc, archive, reader(engine, detect))
    assert READ in copy.read_text(encoding="utf-8") and len(engine.sizes) == 1
    calls = detect.calls
    sync(fc, archive, reader(engine, detect))
    assert len(engine.sizes) == 1 and detect.calls == calls


def test_a_typed_pdf_is_picked_once(fc, tmp_path, monkeypatch):
    fc.course(1).file("typed.pdf", Path(pdf(tmp_path, (None, None, TYPED, 0))).read_bytes())
    archive = tmp_path / "archive"
    sync(fc, archive, reader(Engine()))
    picked = []
    monkeypatch.setattr(ocr.OcrReader, "_read_picked", lambda *a: picked.append(a))
    sync(fc, archive, reader(Engine()))
    assert picked == []


def png(image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def pictured_deck(*typed: str) -> bytes:
    """Slides with `typed` text ("" for none), each with a full-slide picture of writing."""
    slides = [(box(text) if text else "") + picture("rId91", 1000, 1000) for text in typed]
    images = {n: f"p{n}.png" for n in range(1, len(typed) + 1)}
    media = {f"ppt/media/p{n}.png": png(scribble(n)) for n in images}
    data = deck(*slides, images=images)
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            new.writestr(name, media.get(name) or old.read(name))
    return out.getvalue()


def test_slide_pictures_are_added_under_their_slide(tmp_path):
    path = tmp_path / "talk.pptx"
    path.write_bytes(pictured_deck("Cells", "Energy"))
    f = extract(path, reader(Engine(), FakeDetector(*BODY)))
    assert f.status_reason == OCR_REASON and f.picked
    assert md(path).endswith(f"[slide 1]\nCells\n{READ}\n\n[slide 2]\nEnergy\n{READ}")


def test_slide_text_survives_a_picture_that_cannot_be_read(tmp_path):
    engine = Engine()
    engine.fail = True
    path = tmp_path / "talk.pptx"
    path.write_bytes(pictured_deck("Cells"))
    f = extract(path, reader(engine))
    assert md(path) == "[slide 1]\nCells" and f.status is None and f.ocr_tried


def test_slide_pictures_stop_at_the_time_limit_and_go_on(tmp_path):
    engine, detect = Engine(), FakeDetector(*BODY)
    path = tmp_path / "talk.pptx"
    path.write_bytes(pictured_deck("Cells", "Energy"))
    f = extract(path, reader(engine, detect, 90, ticking()))
    assert "waiting for the next sync" in f.status_reason and not f.picked
    assert "Cells" in md(path) and "Energy" in md(path) and len(engine.sizes) < 2

    f = item(path)
    f.check_still_readable(path, reader(engine, detect))
    assert md(path).count(READ) == 2 and len(engine.sizes) == 2 and detect.calls == 2


def test_a_word_files_pictures_are_added_at_the_end(tmp_path):
    import docx

    document = docx.Document()
    document.add_paragraph("Lab report")
    document.add_picture(io.BytesIO(png(scribble())), width=docx.shared.Inches(5))
    path = tmp_path / "lab.docx"
    document.save(path)
    extract(path, reader(Engine()))
    assert md(path).endswith(f"Lab report\n{READ}")


def test_a_picture_only_deck_saved_without_ocr_gets_its_one_read(fc, tmp_path):
    fc.course(1).file("photos.pptx", pictured_deck(""))
    archive = tmp_path / "archive"
    sync(fc, archive, None)
    sync(fc, archive, None)
    assert not list((archive / "FAKE-101" / "files").glob("*.md"))

    engine = Engine()
    sync(fc, archive, reader(engine))
    (copy,) = (archive / "FAKE-101" / "files").glob("*.md")
    assert READ in copy.read_text(encoding="utf-8")
    sync(fc, archive, reader(engine))
    assert len(engine.sizes) == 1


def test_no_line_finder_without_rapidocr(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "rapidocr", None)
    assert ocr.line_finder() is None


def test_no_line_finder_with_another_model_file(monkeypatch):
    pytest.importorskip("rapidocr", reason="RapidOCR is not installed on this computer")
    monkeypatch.setitem(ocr.LIGHT_MODELS, "Det", (ocr.LIGHT_MODELS["Det"][0], "0" * 64))
    assert ocr.line_finder() is None


def test_the_real_line_finder_finds_drawn_lines(tmp_path):
    pytest.importorskip("rapidocr", reason="RapidOCR is not installed on this computer")
    from fakes import drawn_text_image

    detect = ocr.line_finder()
    assert len(detect(drawn_text_image("the powerhouse of the cell", "is the mitochondria"))) == 2
