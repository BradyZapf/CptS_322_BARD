"""OCR: text from scanned PDFs and images of text, read on the user's computer (S3-12).

Two engines run side by side on every page, and the page keeps whichever read has more real
words (team decision, 2026-11-30, specs/features/S3-12-ocr/notes.md):

- Tesseract, through `pytesseract`. A separate program; the UB Mannheim installer on Windows
  does not put it on PATH, so find_engine() also looks in its default folder.
- RapidOCR, through `rapidocr` and `onnxruntime`. It is given the models that come inside its
  package by their exact paths, so it never downloads one (mission rules 2 and 6).

OCR is optional (`pip install .[ocr]`). Nothing here imports an OCR package at the top of the
file, so BARD imports and runs normally without them; find_engine() then returns MissingOcr.

The layers, top to bottom:
- OcrReader: what CourseFile talks to. Reads the pages of a PDF or an image file, renders
  PDF pages with pypdfium2, and enforces the page and time limits.
- BothEngines / TesseractEngine / RapidOcrEngine: read one page image and return its text.
Tests replace OcrReader with a fake (tests/fakes.py), so they need no OCR install.
"""

from __future__ import annotations

import re
import shutil
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from PIL.Image import Image

MAX_OCR_PAGES = 50  # per file: a file with more pages to OCR is unreadable, not half-read
MAX_OCR_SECONDS = 600  # per file, both engines together (they run at the same time)
MIN_OCR_LETTERS = 20  # fewer letters than this is "no real text": stray marks, a diagram
RENDER_DPI = 200  # the resolution PDF pages are drawn at before OCR (the bake-off used 200)
# Word counts this close are a tie, and a tie goes to Tesseract (it keeps two-column pages in
# order). 2% alone is under one word on a normal page, so one stray word flipped the pick on the
# bake-off's two-column page (Tesseract 43, RapidOCR 44); hence "2% or 3 words, the larger".
TIE_SHARE = 0.02
TIE_WORDS = 3

# Where `winget install UB-Mannheim.TesseractOCR` puts Tesseract (checked 2026-11-30). The
# installer does not add it to PATH.
WINDOWS_TESSERACT = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")

OCR_HINT = 'OCR is not installed, see `pip install ".[ocr]"` and the Tesseract install steps'

_WORD = re.compile(r"[^\W\d_]{2,}|\d+")  # runs of 2+ letters, or runs of digits


def count_words(text: str) -> int:
    """Real words in `text`: runs of 2 or more letters, plus runs of digits. Stray marks and
    single letters (what OCR makes of a diagram) do not count."""
    return len(_WORD.findall(text))


def count_letters(text: str) -> int:
    return sum(ch.isalpha() for ch in text)


class OcrEngine(Protocol):
    """Reads the text on one page image. `timeout` is how many seconds it may take, or None."""

    name: str

    def read_image(self, image: Image, timeout: float | None = None) -> str: ...


class TesseractEngine:
    name = "tesseract"

    def __init__(self, command: str | None = None):
        import pytesseract  # only with the [ocr] extra

        if command:
            pytesseract.pytesseract.tesseract_cmd = command
        self._pytesseract = pytesseract

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        # Default page layout (--psm 3): it kept two-column pages in order in the bake-off.
        # pytesseract kills Tesseract and raises RuntimeError when `timeout` runs out.
        return self._pytesseract.image_to_string(image, timeout=timeout or 0)


class RapidOcrEngine:
    name = "rapidocr"

    def __init__(self) -> None:
        import rapidocr  # only with the [ocr] extra
        from rapidocr import RapidOCR

        models = Path(rapidocr.__file__).parent / "models"
        # Exact paths to the bundled models. With a path given, RapidOCR skips its download
        # code entirely, so building this engine never touches the network (rule 6).
        # RapidOCR logs every model it loads at INFO level, in colour, on stderr. That would
        # flood `bard sync`'s progress lines, so only its warnings and errors are shown. (It
        # sets its logger's level from this setting when it starts, so setting the logger
        # level directly beforehand does not stick.)
        self._engine = RapidOCR(params={
            "Global.log_level": "warning",
            "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
            "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
            "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
        })

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        # RapidOCR cannot be stopped partway through a page, so `timeout` is not used here;
        # OcrReader checks the time left between pages instead.
        import numpy as np

        result = self._engine(np.array(image.convert("RGB")))
        return "\n".join(result.txts or ())


class BothEngines:
    """Runs two engines on the same page at the same time and keeps the better text: the one
    with more real words. Close counts (pick_better) are a tie, and a tie goes to
    `first` (Tesseract, which keeps two-column pages in order). If one engine fails on a page,
    the other's text is used; only if both fail does the page fail."""

    def __init__(self, first: OcrEngine, second: OcrEngine):
        self.first, self.second = first, second
        self.name = f"{first.name}+{second.name}"

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(engine.read_image, image, timeout) for engine in (self.first, self.second)]
        texts: list[str] = []
        errors: list[BaseException] = []
        for job in jobs:
            error = job.exception()
            if error is None:
                texts.append(job.result())
            else:
                errors.append(error)
        if not texts:
            raise errors[0]
        if len(texts) == 1:
            return texts[0]
        return pick_better(texts[0], texts[1])


def pick_better(first: str, second: str) -> str:
    """The text with more real words; `first` on a tie (counts within TIE_SHARE or TIE_WORDS,
    whichever is larger)."""
    a, b = count_words(first), count_words(second)
    if b - a > max(TIE_SHARE * max(a, b), TIE_WORDS):
        return second
    return first


class OcrReader:
    """Reads a PDF's pages or an image file with `engine`, within the page and time limits.

    Every read returns (result, "") or (None, reason), the same shape as CourseFile's own
    readers, so the caller can put the reason straight into the file's status."""

    def __init__(self, engine: OcrEngine, max_pages: int = MAX_OCR_PAGES,
                 max_seconds: float = MAX_OCR_SECONDS, clock: Callable[[], float] = time.monotonic):
        self.engine = engine
        self.name = engine.name
        self.max_pages = max_pages
        self.max_seconds = max_seconds
        self._clock = clock

    def _limit_reason(self) -> str:
        return f"OCR took longer than the {self.max_seconds:g} s limit"

    def _failed(self, error: Exception) -> str:
        if isinstance(error, RuntimeError) and "timeout" in str(error).lower():
            return self._limit_reason()  # pytesseract's way of saying `timeout` ran out
        return f"OCR failed ({type(error).__name__})"

    def read_pdf(self, path: Path, pages: list[int]) -> tuple[list[str] | None, str]:
        """OCR the given pages of the PDF at `path` (0 is the first page): one text per page,
        in the same order. The page limit is checked before anything is drawn. The time limit
        is checked between pages: RapidOCR cannot be stopped partway through a page, so a file
        can run over the limit by up to one page."""
        if len(pages) > self.max_pages:
            return None, f"too many pages to read with OCR ({len(pages)}, the limit is {self.max_pages})"
        try:
            import pypdfium2  # only with the [ocr] extra

            pdf = pypdfium2.PdfDocument(str(path))
        except Exception:
            return None, "OCR could not open this PDF"
        start = self._clock()
        texts: list[str] = []
        try:
            for number in pages:
                left = self.max_seconds - (self._clock() - start)
                if left <= 0:
                    return None, self._limit_reason()
                image = pdf[number].render(scale=RENDER_DPI / 72).to_pil()
                texts.append(self.engine.read_image(image, timeout=left))
        except Exception as e:
            return None, self._failed(e)
        finally:
            pdf.close()
        return texts, ""

    def read_image_file(self, path: Path) -> tuple[str | None, str]:
        try:
            from PIL import Image as PILImage  # only with the [ocr] extra

            with PILImage.open(path) as image:
                image.load()
                return self.engine.read_image(image, timeout=self.max_seconds), ""
        except Exception as e:
            return None, self._failed(e)


class MissingOcr:
    """No working OCR engine on this computer. `hint` says how to turn OCR on."""

    name = "none"

    def __init__(self, hint: str = OCR_HINT):
        self.hint = hint


def _tesseract_command() -> str | None:
    """Where Tesseract is: on PATH, or the Windows installer's default folder."""
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    if sys.platform == "win32" and WINDOWS_TESSERACT.exists():
        return str(WINDOWS_TESSERACT)
    return None


def _test_image() -> Image:
    """A small drawn image of text, for checking that an engine really runs."""
    from PIL import Image as PILImage
    from PIL import ImageDraw, ImageFont

    image = PILImage.new("RGB", (640, 120), "white")
    ImageDraw.Draw(image).text((20, 30), "BARD OCR check 2026", fill="black",
                               font=ImageFont.load_default(size=48))
    return image


def _working(make: Callable[[], Any], image: Image) -> OcrEngine | None:
    """The engine `make` builds, if it builds and reads some text from `image`. Missing
    packages, a missing program or missing language data all count as not working."""
    try:
        engine = make()
        return engine if engine.read_image(image, timeout=60).strip() else None
    except Exception:
        return None


def find_engine() -> OcrReader | MissingOcr:
    """What OCR this computer can do: both engines side by side, one of them, or none. Each
    engine is checked by really reading a small image, not just by importing it."""
    try:
        image = _test_image()
    except Exception:  # no Pillow: the [ocr] extra is not installed
        return MissingOcr()
    command = _tesseract_command()
    tesseract = _working(lambda: TesseractEngine(command), image) if command else None
    rapid = _working(RapidOcrEngine, image)
    if tesseract and rapid:
        return OcrReader(BothEngines(tesseract, rapid))
    if tesseract or rapid:
        return OcrReader(tesseract or rapid)
    return MissingOcr()
