"""#136: decide which pages and pictures need OCR, without reading them.

Today a PDF page is read only when it has no text layer at all, so a scanned page with one typed
page number is skipped. This picks per page: blank, already read, has its text, or worth reading
(the whole page, or only its pictures). Nothing is wired yet, and nothing here reads words.

The line finder ("detector") is passed in: a function from a Pillow image to boxes (x0, y0, x1,
y1) in its pixels, one per line of writing. rapidocr_detector() makes the real one.

ocr.OcrReader uses it: it picks and reads one page at a time, keeps the picks with the pages
already read (so nothing is picked twice), and counts picking in the sync's time limit.

Needs Pillow and pypdfium2 (the OCR extras), imported inside the functions.
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Callable, Container, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image

Box = tuple[float, float, float, float]
Detector = Callable[["Image"], Sequence[Box]]

RENDER_SIDE = 1000  # pixels, the long side of the drawing used for ink, hash and line finding
DETECT_SIDE = 736  # pixels, the long side the line finder works at
INK_CONTRAST = 14  # grey levels away from the surrounding paper that count as ink
BLANK_INK = 0.0002  # less of the page than this is ink: blank
PICTURE_SHARE = 0.10  # pictures covering this much of a page: look for writing in them
LEFTOVER_INK = 0.01   # or this much ink outside the typed text (drawn handwriting, notes)
MIN_WORDS_LEFT = 8  # estimated words of writing, outside the typed text, worth reading
WHOLE_PAGE_SHARE = 0.8  # pictures this big: read the page, not the pieces
SMALL_PICTURE = 0.25  # without a detector: pictures this big are read
FEW_WORDS = 50  # without a detector: a full-page picture with fewer typed words is read

_WORD = re.compile(r"[^\W\d_]{2,}|\d+")


class Action(Enum):
    SKIP_TEXT = "skip_text"
    SKIP_BLANK = "skip_blank"
    SAME_AS = "same_as"
    READ_PAGE = "read_page"
    READ_PICTURES = "read_pictures"


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str
    hash: str = ""
    regions: tuple[Box, ...] = ()  # READ_PICTURES: fractions of the page, from its top left

    @property
    def reads(self) -> bool:
        return self.action in (Action.READ_PAGE, Action.READ_PICTURES)


@dataclass
class PageFacts:
    """What was measured on one page. judge() turns it into a Decision."""

    words: int
    garbled: bool
    ink: float
    hash: str
    pictures: tuple[Box, ...] = ()  # fractions of the page, from its top left
    share: float = 0.0  # of the page covered by pictures
    leftover: float = 0.0  # ink outside the typed text's own boxes, as a share of the page
    lines: tuple[Box, ...] | None = None  # writing outside the typed text, in pixels; None: no detector
    size: tuple[int, int] = (1, 1)  # of the drawing, in pixels


def rapidocr_detector(model_path: str | None = None, threads: int = 4,
                      side: int = DETECT_SIDE) -> Detector:
    """RapidOCR's line finder alone. `model_path`: the pinned detection model (the light
    engine's LIGHT_MODELS["Det"]); by default the one inside the rapidocr package. The drawing is shrunk to `side` pixels on its long side:
    RapidOCR's own setting (736 on the short side) takes about a second a page."""
    from pathlib import Path

    import numpy
    import rapidocr

    folder = Path(rapidocr.__file__).parent / "models"
    run = rapidocr.RapidOCR(params={
        "Global.log_level": "critical",
        "Global.use_cls": False,
        "Global.use_rec": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "Det.model_path": model_path or str(folder / "PP-OCRv6_det_small.onnx"),
        "Det.limit_type": "max",
        "Det.limit_side_len": side,
    })

    def detect(image: Image) -> list[Box]:
        found = run(numpy.asarray(image.convert("RGB")), use_det=True, use_cls=False, use_rec=False)
        boxes = getattr(found, "boxes", None)
        if boxes is None:
            return []
        return [(float(min(p[0] for p in q)), float(min(p[1] for p in q)),
                 float(max(p[0] for p in q)), float(max(p[1] for p in q))) for q in boxes]

    return detect


def estimated_words(lines: Sequence[Box]) -> int:
    """About how many words the boxes hold: a word is some 2.5 times as wide as its line is
    high. Boxes under 6 pixels high are specks."""
    return sum(max(1, round((x1 - x0) / (2.5 * (y1 - y0)))) for x0, y0, x1, y1 in lines
               if y1 - y0 >= 6 and x1 - x0 >= 6)


def is_garbled(text: str) -> bool:
    """A text layer that is no use: unmappable characters, or almost no real words."""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return False
    bad = sum(not c.isprintable() or c == "\ufffd" or "\ue000" <= c <= "\uf8ff" for c in chars)
    if bad / len(chars) > 0.2:
        return True
    return len(chars) >= 40 and sum(map(len, _WORD.findall(text))) / len(chars) < 0.3


def judge(facts: PageFacts, known: Container[str] = ()) -> Decision:
    """The rules, in order. `known` holds the hashes of pages and pictures already read."""
    has_text = facts.words > 0 and not facts.garbled
    if not has_text and facts.ink < BLANK_INK and not facts.garbled:
        return Decision(Action.SKIP_BLANK, "blank page", facts.hash)
    if facts.hash in known:
        return Decision(Action.SAME_AS, "the same picture as a page already read", facts.hash)
    if facts.garbled:
        return Decision(Action.READ_PAGE, "its text layer is garbled", facts.hash)
    if not facts.words:
        return Decision(Action.READ_PAGE, "no text layer", facts.hash)
    if facts.share < PICTURE_SHARE and facts.leftover < LEFTOVER_INK:
        return Decision(Action.SKIP_TEXT, "has its text", facts.hash)
    if facts.lines is None:
        return _judge_without_detector(facts)
    words = estimated_words(facts.lines)
    if words < MIN_WORDS_LEFT:
        return Decision(Action.SKIP_TEXT, "no writing outside the typed text", facts.hash)
    reason = f"about {words} words of writing outside the typed text"
    if facts.share < WHOLE_PAGE_SHARE:
        inside = [p for p in facts.pictures
                  if any(_centre_in(line, p, facts.size) for line in facts.lines)]
        held = [line for line in facts.lines
                if any(_centre_in(line, p, facts.size) for p in inside)]
        if inside and words - estimated_words(held) < MIN_WORDS_LEFT:
            return Decision(Action.READ_PICTURES, reason + ", in its pictures", facts.hash,
                            tuple(inside))
    return Decision(Action.READ_PAGE, reason, facts.hash)


def _judge_without_detector(facts: PageFacts) -> Decision:
    note = " (no line finder, so judged by size alone)"
    if facts.share >= WHOLE_PAGE_SHARE and facts.words < FEW_WORDS:
        return Decision(Action.READ_PAGE, "a full-page picture with few typed words" + note,
                        facts.hash)
    if facts.share >= SMALL_PICTURE:
        return Decision(Action.READ_PICTURES, "large pictures" + note, facts.hash, facts.pictures)
    if facts.leftover >= 3 * LEFTOVER_INK and facts.words < FEW_WORDS:
        return Decision(Action.READ_PAGE, "much drawn outside the few typed words" + note, facts.hash)
    return Decision(Action.SKIP_TEXT, "has its text" + note, facts.hash)


def _centre_in(line: Box, region: Box, size: tuple[int, int]) -> bool:
    """Is the middle of `line` (pixels) inside `region` (fractions of a drawing of `size`)?"""
    x, y = (line[0] + line[2]) / 2 / size[0], (line[1] + line[3]) / 2 / size[1]
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def _ink(grey: Image) -> Image:
    """A black-and-white mask of ink: what differs from the paper around it. Measured against
    the surroundings, so grey or shaded scanned paper is not ink and faint pencil still is."""
    from PIL import ImageChops, ImageFilter

    soft = grey.filter(ImageFilter.GaussianBlur(0.7))
    diff = ImageChops.difference(soft, soft.filter(ImageFilter.BoxBlur(12)))
    mask = diff.point(lambda v: 255 if v > INK_CONTRAST else 0)
    # the outer 2% is where scanners leave shadows and black edges
    w, h = mask.size
    edge_x, edge_y = w // 50, h // 50
    clean = mask.point(lambda _: 0)
    clean.paste(mask.crop((edge_x, edge_y, w - edge_x, h - edge_y)), (edge_x, edge_y))
    return clean


def _count(mask: Image) -> int:
    return mask.histogram()[255]


def _picture_boxes(page: Any, posconv: Any, width: int, height: int) -> list[Box]:
    """Where the pictures are, as fractions of the drawn page, also inside form objects."""
    import pypdfium2.raw as pdfium_c

    boxes = []
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        left, bottom, right, top = obj.get_bounds()
        form = obj.container
        while form is not None:
            left, bottom, right, top = form.get_matrix().on_rect(left, bottom, right, top)
            form = form.container
        (ax, ay), (bx, by) = posconv.to_bitmap(left, bottom), posconv.to_bitmap(right, top)
        box = (max(0.0, min(ax, bx) / width), max(0.0, min(ay, by) / height),
               min(1.0, max(ax, bx) / width), min(1.0, max(ay, by) / height))
        if box[2] > box[0] and box[3] > box[1]:
            boxes.append(box)
    return boxes


def _covered_share(boxes: Sequence[Box]) -> float:
    """The share of the page under any box (overlaps counted once), on a 100 x 100 grid."""
    cells: set[int] = set()
    for x0, y0, x1, y1 in boxes:
        for row in range(int(y0 * 100), round(y1 * 100)):
            cells.update(range(row * 100 + int(x0 * 100), row * 100 + round(x1 * 100)))
    return len(cells) / 10_000


def measure_page(page: Any, detect: Detector | None = None,
                 known: Container[str] = ()) -> PageFacts:
    """Measure one pypdfium2 page. The detector only runs where its answer can matter."""
    from PIL import Image as PILImage
    from PIL import ImageDraw

    textpage = page.get_textpage()
    text = textpage.get_text_bounded() or ""
    bitmap = page.render(scale=RENDER_SIDE / max(page.get_size()), grayscale=True)
    grey = bitmap.to_pil().convert("L")
    width, height = grey.size
    ink = _ink(grey)
    digest = hashlib.sha256(f"{width}x{height}\0{text}\0".encode("utf-8", "replace"))
    digest.update(grey.tobytes())
    facts = PageFacts(words=len(_WORD.findall(text)), garbled=is_garbled(text),
                      ink=_count(ink) / (width * height), hash=digest.hexdigest(),
                      size=(width, height))
    # a page with stray symbols and no word has text layer enough to be judged garbled or not
    if not facts.words and text.strip():
        facts.words = 1
    if not facts.words or facts.garbled or facts.hash in known:
        return facts
    posconv = bitmap.get_posconv(page)
    facts.pictures = tuple(_picture_boxes(page, posconv, width, height))
    facts.share = _covered_share(facts.pictures)
    typed = PILImage.new("L", grey.size, 0)
    draw = ImageDraw.Draw(typed)
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        (ax, ay), (bx, by) = posconv.to_bitmap(left, bottom), posconv.to_bitmap(right, top)
        pad = max(3, abs(by - ay) // 3)
        draw.rectangle((min(ax, bx) - pad, min(ay, by) - pad, max(ax, bx) + pad,
                        max(ay, by) + pad), fill=255)
    outside = ink.copy()
    outside.paste(0, mask=typed)
    facts.leftover = _count(outside) / (width * height)
    if detect is None or (facts.share < PICTURE_SHARE and facts.leftover < LEFTOVER_INK):
        return facts
    lines = []
    for x0, y0, x1, y1 in detect(grey):
        box = (max(0, int(x0)), max(0, int(y0)), min(width, int(x1) + 1), min(height, int(y1) + 1))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        total = _count(ink.crop(box))
        if total and _count(outside.crop(box)) > 0.4 * total:
            lines.append(box)
    facts.lines = tuple(lines)
    return facts


def decide_page(pdf: Any, number: int, detect: Detector | None = None,
                known: Container[str] = ()) -> Decision:
    """One page of an open pypdfium2 document. A page that cannot be measured is read."""
    try:
        return judge(measure_page(pdf[number], detect, known), known)
    except Exception as e:
        return Decision(Action.READ_PAGE, f"could not be checked ({type(e).__name__})")


def decide_pdf(path: str | Path, detect: Detector | None = None, known: Container[str] = (),
               pages: Sequence[int] | None = None) -> Iterator[tuple[int, Decision]]:
    """(page number from 0, Decision) for each page of the PDF, one at a time. A page that
    cannot be measured is read."""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(path))
    try:
        for number in range(len(pdf)) if pages is None else pages:
            yield number, decide_page(pdf, number, detect, known)
    finally:
        pdf.close()


def decide_picture(data: bytes, share: float, words: int = 0, detect: Detector | None = None,
                   known: Container[str] = ()) -> Decision:
    """A picture from a slide or a Word file: its bytes, the share of the slide it covers (1.0
    if unknown) and the typed words on that slide."""
    from PIL import Image as PILImage

    digest = hashlib.sha256(data).hexdigest()
    if digest in known:
        return Decision(Action.SAME_AS, "the same picture as one already read", digest)
    if share < PICTURE_SHARE:
        return Decision(Action.SKIP_TEXT, "a small picture", digest)
    try:
        with PILImage.open(io.BytesIO(data)) as image:
            return _judge_picture(image, digest, detect, share, words)
    except Exception as e:
        return Decision(Action.SKIP_BLANK, f"not a picture that opens ({type(e).__name__})", digest)


def decide_image(image: Image, detect: Detector | None = None,
                 known: Container[str] = ()) -> Decision:
    """An image file on its own."""
    digest = hashlib.sha256(f"{image.mode} {image.size}\0".encode() + image.tobytes()).hexdigest()
    if digest in known:
        return Decision(Action.SAME_AS, "the same picture as one already read", digest)
    return _judge_picture(image, digest, detect, 1.0, 0)


def _judge_picture(image: Image, digest: str, detect: Detector | None, share: float,
                   words: int) -> Decision:
    from PIL import Image as PILImage

    if image.mode in ("RGBA", "LA", "P", "PA"):  # see-through parts show as white paper
        image = image.convert("RGBA")
        image = PILImage.alpha_composite(PILImage.new("RGBA", image.size, "white"), image)
    grey = image.convert("L")
    grey.thumbnail((RENDER_SIDE, RENDER_SIDE))
    if _count(_ink(grey)) < BLANK_INK * grey.width * grey.height:
        return Decision(Action.SKIP_BLANK, "a blank picture", digest)
    if detect is None:
        if share >= SMALL_PICTURE or words < FEW_WORDS:
            return Decision(Action.READ_PAGE, "a picture (no line finder to check it)", digest)
        return Decision(Action.SKIP_TEXT, "a small picture beside typed text (no line finder)", digest)
    found = estimated_words(detect(grey))
    # with nothing typed beside it, any line of writing counts
    if found < (MIN_WORDS_LEFT if words else 1):
        return Decision(Action.SKIP_TEXT if words else Action.SKIP_BLANK,
                        "no writing found in the picture", digest)
    return Decision(Action.READ_PAGE, f"about {found} words of writing in the picture", digest)
