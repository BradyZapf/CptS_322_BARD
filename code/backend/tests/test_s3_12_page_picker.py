"""#136: picking which pages and pictures need OCR. Every page here is drawn by the test."""

from __future__ import annotations

import io
import random

import pytest

PIL = pytest.importorskip("PIL")
pytest.importorskip("pypdfium2")

from PIL import Image, ImageDraw  # noqa: E402

from canvas_getter import page_picker as pp  # noqa: E402
from canvas_getter.page_picker import Action  # noqa: E402

WIDTH, HEIGHT = 612, 792  # a Letter page, in points
TYPED = "The quick brown fox jumps over the lazy dog"


def scribble(seed: int = 1, size=(1000, 1294), paper=255, pen=30, lines=10, ruled=False) -> Image.Image:
    """Grey strokes like lines of handwriting."""
    rng = random.Random(seed)
    image = Image.new("L", size, paper)
    draw = ImageDraw.Draw(image)
    if ruled:
        for y in range(100, size[1], 60):
            draw.line((0, y + 25, size[0], y + 25), fill=170, width=1)
    for row in range(lines):
        y = 150 + row * 90
        for x in range(120, size[0] - 120, 22):
            draw.line([(x, y + rng.randint(-14, 14)), (x + 9, y + rng.randint(-14, 14)),
                       (x + 18, y + rng.randint(-14, 14))], fill=pen, width=2)
    return image


def pdf(tmp_path, *pages: tuple) -> str:
    """A PDF from (picture or None, place (x, y, w, h) in points, typed text, drawn strokes)."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as c

    doc = pdfium.PdfDocument.new()
    for picture, place, text, strokes in pages:
        page = doc.new_page(WIDTH, HEIGHT)
        if picture is not None:
            obj = pdfium.PdfImage.new(doc)
            obj.set_bitmap(pdfium.PdfBitmap.from_pil(picture.convert("RGB")))
            x, y, w, h = place
            obj.set_matrix(pdfium.PdfMatrix().scale(w, h).translate(x, y))
            page.insert_obj(obj)
        if text:
            font = c.FPDFText_LoadStandardFont(doc.raw, b"Helvetica")
            line = c.FPDFPageObj_CreateTextObj(doc.raw, font, 12)
            wide = (text + "\0").encode("utf-16-le")
            c.FPDFText_SetText(line, (c.FPDF_WCHAR * (len(text) + 1)).from_buffer_copy(wide))
            c.FPDFPageObj_Transform(line, 1, 0, 0, 1, 40, 750)
            c.FPDFPage_InsertObject(page.raw, line)
        if strokes:
            rng = random.Random(strokes)
            for row in range(10):
                path = c.FPDFPageObj_CreateNewPath(60, 650 - row * 50)
                for x in range(60, 540, 8):
                    c.FPDFPath_LineTo(path, x, 650 - row * 50 + rng.randint(-8, 8))
                c.FPDFPageObj_SetStrokeColor(path, 0, 0, 0, 255)
                c.FPDFPageObj_SetStrokeWidth(path, 1.5)
                c.FPDFPath_SetDrawMode(path, 0, 1)
                c.FPDFPage_InsertObject(page.raw, path)
        page.gen_content()
    out = str(tmp_path / "made.pdf")
    doc.save(out)
    return out


FULL = (0, 0, WIDTH, HEIGHT)


class FakeDetector:
    """Says the writing is at these places (fractions of the drawing it is given)."""

    def __init__(self, *boxes):
        self.boxes = boxes
        self.calls = 0

    def __call__(self, image):
        self.calls += 1
        w, h = image.size
        return [(a * w, b * h, c * w, d * h) for a, b, c, d in self.boxes]


BODY = tuple((0.1, 0.1 + i * 0.07, 0.9, 0.135 + i * 0.07) for i in range(10))  # over the strokes
TYPED_LINE = (0.06, 0.035, 0.5, 0.065)  # where pdf() puts its typed text


def one(path, detect=None, known=()):
    [(_, decision)] = pp.decide_pdf(path, detect, known)
    return decision


@pytest.mark.parametrize("paper", [255, 190])
def test_empty_white_and_grey_scanned_paper_is_blank(tmp_path, paper):
    noise = Image.effect_noise((1000, 1294), 4).point(lambda v: v - 128 + min(paper, 243))
    picture = noise if paper < 255 else Image.new("L", (1000, 1294), paper)
    assert one(pdf(tmp_path, (picture, FULL, "", 0))).action is Action.SKIP_BLANK


@pytest.mark.parametrize("paper,pen", [(255, 215), (190, 150)])
def test_faint_pencil_and_grey_paper_are_not_blank(tmp_path, paper, pen):
    page = scribble(paper=paper, pen=pen, lines=2)
    assert one(pdf(tmp_path, (page, FULL, "", 0))).action is Action.READ_PAGE


def test_typed_page_is_skipped_without_looking_for_lines(tmp_path):
    detect = FakeDetector()
    assert one(pdf(tmp_path, (None, None, TYPED, 0)), detect).action is Action.SKIP_TEXT
    assert detect.calls == 0


def test_scan_with_a_typed_page_number_is_read(tmp_path):
    path = pdf(tmp_path, (scribble(), (0, 0, WIDTH, 700), "page 12", 0))
    decision = one(path, FakeDetector(*BODY))
    assert decision.action is Action.READ_PAGE
    assert "words of writing" in decision.reason


def test_writing_already_in_the_text_layer_is_not_counted(tmp_path):
    photo = Image.new("L", (400, 300), 120)  # a picture with no writing
    path = pdf(tmp_path, (photo, (150, 200, 300, 250), TYPED, 0))
    detect = FakeDetector(*[TYPED_LINE] * 5)
    assert one(path, detect).action is Action.SKIP_TEXT
    assert detect.calls == 1


def test_writing_in_a_picture_reads_only_that_picture(tmp_path):
    path = pdf(tmp_path, (scribble(size=(800, 500)), (60, 150, 480, 300), TYPED, 0))
    boxes = [(0.15, y, 0.8, y + 0.03) for y in (0.50, 0.55, 0.60, 0.65)]
    decision = one(path, FakeDetector(*boxes))
    assert decision.action is Action.READ_PICTURES
    [(x0, y0, x1, y1)] = decision.regions
    assert (x0, x1) == pytest.approx((60 / WIDTH, 540 / WIDTH), abs=0.01)
    assert (y0, y1) == pytest.approx((1 - 450 / HEIGHT, 1 - 150 / HEIGHT), abs=0.01)


def test_drawn_handwriting_under_a_typed_header_is_caught(tmp_path):
    path = pdf(tmp_path, (None, None, TYPED, 7))
    detect = FakeDetector(*[(0.1, 0.17 + i * 0.063, 0.88, 0.19 + i * 0.063) for i in range(10)])
    assert one(path, detect).action is Action.READ_PAGE
    assert detect.calls == 1
    without = one(path)
    assert without.action is Action.READ_PAGE and "no line finder" in without.reason


def test_without_a_detector_size_decides_and_says_so(tmp_path):
    photo = Image.new("L", (400, 500), 120)
    for place, action in ((FULL, Action.READ_PAGE), ((0, 0, WIDTH, 300), Action.READ_PICTURES),
                          ((0, 0, 260, 250), Action.SKIP_TEXT)):
        decision = one(pdf(tmp_path, (photo, place, "page 3", 0)))
        assert decision.action is action
        assert "no line finder" in decision.reason


def test_the_same_page_again_is_not_read_twice(tmp_path):
    first = scribble(1, ruled=True)
    path = pdf(tmp_path, (first, FULL, "", 0), (first, FULL, "", 0),
               (scribble(2, ruled=True), FULL, "", 0))
    known: set[str] = set()
    actions = []
    for _, decision in pp.decide_pdf(path, known=known):
        actions.append(decision.action)
        known.add(decision.hash)
    assert actions == [Action.READ_PAGE, Action.SAME_AS, Action.READ_PAGE]


def test_one_short_stroke_more_is_a_different_page(tmp_path):
    first = scribble(ruled=True)
    second = first.copy()
    ImageDraw.Draw(second).line((500, 1200, 530, 1215), fill=30, width=2)
    a = one(pdf(tmp_path, (first, FULL, "", 0)))
    b = one(pdf(tmp_path, (second, FULL, "", 0)))
    assert a.hash != b.hash


@pytest.mark.parametrize("text,garbled", [
    ("\ue001\ue002\ue003 ab", True), ("!#$%&()*+,-./:;<=>?@[]^_{|}~" * 2, True),
    (TYPED, False), ("x = 3 + 4", False), ("", False)])
def test_garbled_text_layers(text, garbled):
    assert pp.is_garbled(text) is garbled
    if garbled:
        facts = pp.PageFacts(words=1, garbled=True, ink=0.05, hash="h")
        assert pp.judge(facts).action is Action.READ_PAGE


def test_a_page_that_cannot_be_checked_is_read(tmp_path):
    def broken(image):
        raise RuntimeError("secret page text")

    decision = one(pdf(tmp_path, (scribble(), FULL, TYPED, 0)), broken)
    assert decision.action is Action.READ_PAGE
    assert decision.reason == "could not be checked (RuntimeError)"


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_slide_pictures():
    writing, detect = png(scribble()), FakeDetector(*BODY)
    read = pp.decide_picture(writing, 0.5, 30, detect)
    assert read.action is Action.READ_PAGE
    assert pp.decide_picture(writing, 0.5, 30, detect, {read.hash}).action is Action.SAME_AS
    assert pp.decide_picture(writing, 0.05, 0, detect).action is Action.SKIP_TEXT
    assert pp.decide_picture(writing, 0.5, 30, FakeDetector()).action is Action.SKIP_TEXT
    assert pp.decide_picture(png(Image.new("L", (300, 300), 255)), 0.5, 0,
                             detect).action is Action.SKIP_BLANK
    assert pp.decide_picture(b"not a picture", 0.5).action is Action.SKIP_BLANK
    assert "no line finder" in pp.decide_picture(writing, 0.5).reason


def test_image_files_and_see_through_pictures():
    ink = Image.new("RGBA", (600, 400), (0, 0, 0, 0))  # black writing on a see-through ground
    ImageDraw.Draw(ink).line((50, 200, 550, 210), fill=(0, 0, 0, 255), width=4)
    assert pp.decide_image(ink, FakeDetector((0.1, 0.45, 0.9, 0.55))).action is Action.READ_PAGE
    assert pp.decide_image(ink, FakeDetector()).action is Action.SKIP_BLANK
