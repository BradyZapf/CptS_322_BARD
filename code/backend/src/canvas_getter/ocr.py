"""OCR: text from scanned PDFs and images of text, read on the user's computer (S3-12).

One engine: Xiaomi-OCR-0, a small open vision model (0.9B parameters, Apache-2.0) run with
`transformers` on the CPU. Team decision, 2026-12-06: most scans students need read are
handwritten, and in the round-2 bake-off (specs/features/S3-12-ocr/bakeoff-2/notes.md) it read
87.5% of handwritten words, against 59% for RapidOCR and about 10% for Tesseract.

The model (about 1.7 GB) is downloaded once, by `canvas-getter ocr download`, and never during a
sync or a search (mission rules 2 and 6): a sync only loads it from the local cache, and a sync
on a computer without it says how to get it.

OCR is optional (`pip install .[ocr]`). Nothing here imports an OCR package at the top of the
file, so Canvas Getter imports and runs normally without them; find_engine() then returns MissingOcr.

The layers, top to bottom:
- OcrReader: what CourseFile talks to. Reads the pages of a PDF or an image file, renders
  PDF pages with pypdfium2, and enforces the page and time limits.
- LazyEngine: builds the real engine the first time a page needs it, so a sync with no scans
  never loads the model (it takes about 4 GB of memory and up to a minute to load).
- XiaomiOcrEngine: reads a page image, or a whole batch of them in one model call (S3-12, #117).
Tests replace OcrReader with a fake (tests/fakes.py), so most need no OCR install.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image

MAX_OCR_PAGES = 50  # per file: a file with more pages to OCR is unreadable, not half-read
# Per file. About 20-45 s a page on a laptop CPU, so this fits a long handwritten scan; the
# team chose accurate over fast (2026-12-06).
MAX_OCR_SECONDS = 1800
# #117: pages read in one model call. On a 24-core and a 4-thread CPU, 4 pages a call read
# 2.0 to 2.5 times as fast as one page a call, with the same text; a bigger batch costs more
# memory and loses more work to a time-out.
OCR_BATCH_PAGES = 4
MIN_OCR_LETTERS = 20  # fewer letters than this is "no real text": stray marks, a diagram
RENDER_DPI = 200  # the resolution PDF pages are drawn at before OCR (the bake-off used 200)
MAX_RENDER_SIDE = 3000  # pixels, the long side: a poster-sized page drawn at 200 dpi took 1.5 GB

OCR_MODEL = "xiaomi-research/Xiaomi-OCR-0"
ENGINE_NAME = "xiaomi-ocr"
# The exact model files tested in the bake-off. Pinned, so an upstream change can never alter
# what Canvas Getter runs. Keep the CI cache key in .github/workflows/ci.yml in step with it.
OCR_MODEL_REVISION = "bbd8cf8d21f256b3644b44cb860f3a7cecb93c30"
MODEL_PIXELS = 1_000_000  # each page is scaled down to about this many pixels, as in the bake-off
MAX_NEW_TOKENS = 2048  # enough for a dense typed page; the time limit stops a runaway page
OCR_PROMPT = (
    "Extract all information from the main body of the document image and represent it in "
    "markdown format, ignoring headers and footers. Tables should be expressed in OTSL format, "
    "formulas in the document should be represented using LATEX format, and the parsing should be "
    "organized according to the reading order.")

OCR_HINT = 'OCR is not installed, see `pip install ".[ocr]"`, then `canvas-getter ocr download`'
MODEL_HINT = "the OCR model is not downloaded yet, run `canvas-getter ocr download` once"
# #130: OCR is off unless the user turns it on (installing it never does), so a sync without it
# says how, and that it is not recommended on a laptop.
LAPTOP_WARNING = "not recommended on laptops: it is slow and keeps the CPU busy"
# #132: the page is how most people change settings, so it is named first; the commands stay
# for people who use the terminal.
OCR_OFF_HINT = ("OCR is turned off, turn it on in Canvas Getter's Setup page under Settings (or with "
                f"`canvas-getter ocr on`, or `canvas-getter sync --ocr` for one sync); {LAPTOP_WARNING}")
MODEL_DOWNLOAD_SIZE = "about 1.7 GB"  # what the Setup page and `canvas-getter ocr download` say first
MODEL_DOWNLOAD_MB = 1700  # the same, for the page's "640 of about 1700 MB" progress (#132)
RETRY_COMMAND = "Run `canvas-getter ocr download` again; it picks up where it stopped."

_WORD = re.compile(r"[^\W\d_]{2,}|\d+")  # runs of 2+ letters, or runs of digits
_OTSL_CELL = re.compile(r"<(?:fcel|ecel|lcel|ucel|xcel|ched|rhed|srow)>")
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9_]*>")


def count_words(text: str) -> int:
    """Real words in `text`: runs of 2 or more letters, plus runs of digits. Stray marks and
    single letters (what OCR makes of a diagram) do not count."""
    return len(_WORD.findall(text))


def count_letters(text: str) -> int:
    return sum(ch.isalpha() for ch in text)


def plain_markdown(text: str) -> str:
    """The model's answer as plain Markdown. Tables come back in OTSL (`<fcel>cell<fcel>cell<nl>`);
    they become rows of cells split by " | ". Any other tag is dropped. Markdown and LaTeX are
    kept: the text goes into a .md copy, and handwritten maths is most useful as LaTeX."""
    text = text.replace("<nl>", "\n")
    text = _OTSL_CELL.sub(" | ", text)
    text = _TAG.sub("", text)
    lines = [line.strip(" |").strip() if "|" in line else line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip()


class OcrEngine(Protocol):
    """Reads the text on page images. `timeout` is how many seconds a read may take, or None.

    `read_image` reads one page. `read_images` reads a list of pages in one go (S3-12, #117):
    a vision model runs a batch of pages far more cheaply on the CPU than one call per page, and
    the text of each page is identical to reading it on its own. An engine that does not define
    `read_images` is batched for free by `batched_read`, which loops `read_image`."""

    name: str

    def read_image(self, image: Image, timeout: float | None = None) -> str: ...


def batched_read(engine: OcrEngine, images: list[Image], timeout: float | None = None) -> list[str]:
    """Read every image in `images` with `engine`, in order: its `read_images` in one call if it
    has one, otherwise `read_image` page by page. The fallback lets a fake or an old engine with
    only `read_image` stand in for a batching one without changing a test."""
    batch = getattr(engine, "read_images", None)
    if callable(batch):
        return batch(images, timeout)
    return [engine.read_image(image, timeout) for image in images]


def fit_to_pixels(image: Image, max_pixels: int = MODEL_PIXELS) -> Image:
    """`image`, scaled down (never up) to at most `max_pixels`, keeping its shape."""
    width, height = image.size
    if width * height <= max_pixels:
        return image
    scale = (max_pixels / (width * height)) ** 0.5
    return image.resize((max(1, int(width * scale)), max(1, int(height * scale))))


def _quiet_libraries() -> None:
    """transformers and huggingface_hub print notes (slow fallback kernels, Windows symlinks) on
    stderr. They would flood the progress lines of `canvas-getter sync` and mean nothing to a
    student, so only real errors are shown."""
    import logging
    import os
    import warnings

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    warnings.filterwarnings("ignore", module="huggingface_hub")
    warnings.filterwarnings("ignore", module="transformers")
    for name in ("transformers", "huggingface_hub"):
        logging.getLogger(name).setLevel(logging.ERROR)


class XiaomiOcrEngine:
    """Xiaomi-OCR-0 through `transformers`, on the CPU, greedy (the same page always gives the
    same text). `local_only` (the default) loads the model from the local cache and never
    touches the network; only download_model() is allowed to download."""

    name = ENGINE_NAME

    def __init__(self, local_only: bool = True):
        _quiet_libraries()
        import torch  # only with the [ocr] extra
        from transformers import AutoModelForImageTextToText, AutoProcessor
        from transformers.utils import logging as transformers_logging

        transformers_logging.disable_progress_bar()  # no "Loading weights" bar in sync's output
        self._torch = torch
        self._processor = AutoProcessor.from_pretrained(
            OCR_MODEL, revision=OCR_MODEL_REVISION, local_files_only=local_only)
        # float32: on a laptop CPU it is the fastest choice for a model this small.
        self._model = AutoModelForImageTextToText.from_pretrained(
            OCR_MODEL, revision=OCR_MODEL_REVISION, local_files_only=local_only,
            dtype=torch.float32).eval()
        self._tokenizer = self._processor.tokenizer
        eos = self._model.generation_config.eos_token_id
        self._eos = {eos} if isinstance(eos, int) else set(eos or ())
        end = self._tokenizer.convert_tokens_to_ids("<|im_end|>")
        if isinstance(end, int) and end >= 0:
            self._eos.add(end)
        # The id generate uses to pad a finished row while longer rows keep generating, in a
        # batch. Used to trim a row back to the tokens the model really produced, before the
        # per-page check. Falls back to the smallest end token when the tokenizer has no pad id.
        pad = self._tokenizer.pad_token_id
        self._pad = pad if isinstance(pad, int) else (min(self._eos) if self._eos else None)

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        """The page's text as Markdown. Raises TimeoutError if `timeout` runs out before the
        model finished the page, and PageTooLong if it hit MAX_NEW_TOKENS first, so a half-read
        page is never saved as if it were whole. One page is read as a batch of one, so the
        per-page and batched paths are the same code."""
        return self.read_images([image], timeout)[0]

    def read_images(self, images: list[Image], timeout: float | None = None) -> list[str]:
        """Read several pages in one `model.generate` call (S3-12, #117), returning one text per
        page in the same order. Batching is far cheaper on the CPU than one call per page, and
        each page's text is identical to reading it on its own: same model, same prompt, same
        float32 greedy decode, only the padding differs.

        `timeout` bounds the whole call (the pages share one generation). The check per page is
        the same as the one-page path: a page that did not end with an end token raises
        PageTooLong if it used all MAX_NEW_TOKENS, else TimeoutError. The first page that failed
        raises, so a batch is never saved half-read, exactly as the serial loop stopped on the
        first bad page."""
        if not images:
            return []
        messages = [[{"role": "user", "content": [
            {"type": "image", "image": fit_to_pixels(image.convert("RGB"))},
            {"type": "text", "text": OCR_PROMPT}]}] for image in images]
        # Left-padding so every row's generated tokens line up at the end: the new tokens of row
        # i are out[i, prompt_len:], the same slice for every row.
        inputs = self._processor.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True, return_dict=True,
            return_tensors="pt", padding=True, padding_side="left")
        with self._torch.inference_mode():
            out = self._model.generate(
                **inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False,
                repetition_penalty=1.05, eos_token_id=sorted(self._eos) or None,
                max_time=timeout)
        prompt_len = inputs["input_ids"].shape[1]
        texts: list[str] = []
        for row in out[:, prompt_len:].tolist():
            new = _strip_pad(row, self._pad, self._eos)
            check_finished(new, self._eos, MAX_NEW_TOKENS)
            texts.append(plain_markdown(self._tokenizer.decode(new, skip_special_tokens=True)))
        return texts


class PageTooLong(Exception):
    """The model used all MAX_NEW_TOKENS on a page without finishing it."""


def check_finished(new: list[int], eos: set[int], max_new_tokens: int) -> None:
    """Raise unless the model ended the page itself, with an end token. Stopping without one
    means it was cut off: by the token cap (PageTooLong) or by the time limit (TimeoutError).
    Either way the text is incomplete and must not be saved."""
    if new and new[-1] in eos:
        return
    if len(new) >= max_new_tokens:
        raise PageTooLong(f"OCR stopped: the page needs more than {max_new_tokens} tokens")
    raise TimeoutError("OCR timeout: the page was not finished")


def _strip_pad(row: list[int], pad: int | None, eos: set[int]) -> list[int]:
    """One row of a batch's generated tokens, cut back to what the model really produced for that
    page. In a batch, a page that ends before the longest one is filled out to the same width
    with the pad id; dropping that trailing padding leaves the end token last, so check_finished
    sees the page finished, exactly as on the one-page path. A row with no padding (it ran to the
    token cap or the time limit) is returned whole."""
    if pad is None:
        return row
    end = len(row)
    while end > 0 and row[end - 1] == pad:
        end -= 1
    # When the pad id is also an end token (common: many models pad with EOS), the row looks
    # like [tokens, EOS, EOS, ...]. The first of those is the real stop; the rest are padding.
    # Keep one so check_finished still sees the page finished.
    if end < len(row) and pad in eos:
        return row[: end + 1]
    return row[:end]


class LazyEngine:
    """Builds the engine with `make` the first time a page needs it, then keeps it for the rest
    of the sync. If building fails, every later read raises the same error at once, so a broken
    install costs one try per sync, not one per file."""

    def __init__(self, make: Callable[[], OcrEngine], name: str):
        self._make = make
        self.name = name
        self._engine: OcrEngine | None = None
        self._error: Exception | None = None

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        if self._error is not None:
            raise self._error
        if self._engine is None:
            try:
                self._engine = self._make()
            except Exception as e:
                self._error = e
                raise
        return self._engine.read_image(image, timeout)


class OcrReader:
    """Reads a PDF's pages or an image file with `engine`, within the page and time limits.

    Every read returns (result, "") or (None, reason), the same shape as CourseFile's own
    readers, so the caller can put the reason straight into the file's status."""

    def __init__(self, engine: OcrEngine, max_pages: int = MAX_OCR_PAGES,
                 max_seconds: float = MAX_OCR_SECONDS, clock: Callable[[], float] = time.monotonic,
                 batch_pages: int = OCR_BATCH_PAGES):
        self.engine = engine
        self.name = engine.name
        self.max_pages = max_pages
        self.max_seconds = max_seconds
        self.batch_pages = max(1, batch_pages)
        self._clock = clock

    def _limit_reason(self) -> str:
        return f"OCR took longer than the {self.max_seconds:g} s limit"

    def _failed(self, error: Exception) -> str:
        if isinstance(error, TimeoutError):
            return self._limit_reason()
        if isinstance(error, PageTooLong):
            return "OCR stopped: a page has more text than it can read in one go"
        return f"OCR failed ({type(error).__name__})"

    def read_pdf(self, path: Path, pages: list[int]) -> tuple[list[str] | None, str]:
        """OCR the given pages of the PDF at `path` (0 is the first page): one text per page,
        in the same order. The page limit is checked before anything is drawn. Pages are drawn
        and read OCR_BATCH_PAGES at a time, each chunk in one batched call (S3-12, #117), so a
        long file never holds 50 page images in memory at once. Each chunk gets the time that is
        left and stops when it runs out, so the whole read stays inside the file's time limit."""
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
            for at in range(0, len(pages), self.batch_pages):
                images = []
                for number in pages[at:at + self.batch_pages]:
                    page = pdf[number]
                    images.append(page.render(scale=render_scale(*page.get_size())).to_pil())
                left = self.max_seconds - (self._clock() - start)
                if left <= 0:
                    return None, self._limit_reason()
                texts.extend(batched_read(self.engine, images, timeout=left))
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


def render_scale(width_pt: float, height_pt: float) -> float:
    """How much to scale a PDF page (its size in points, 72 to the inch) when drawing it: 200 dpi,
    but never more than MAX_RENDER_SIDE pixels on the long side."""
    scale = RENDER_DPI / 72
    longest = max(width_pt, height_pt) * scale
    if longest > MAX_RENDER_SIDE:
        scale *= MAX_RENDER_SIDE / longest
    return scale


class MissingOcr:
    """No working OCR on this computer. `hint` says how to turn OCR on."""

    name = "none"

    def __init__(self, hint: str = OCR_HINT):
        self.hint = hint


def _extra_installed() -> bool:
    try:
        import huggingface_hub  # noqa: F401  (comes with transformers)
        import PIL  # noqa: F401
        import pypdfium2  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except Exception:
        return False
    return True


def model_downloaded() -> bool:
    """True if the pinned model is in the local Hugging Face cache. Looks on disk only."""
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(OCR_MODEL, revision=OCR_MODEL_REVISION, local_files_only=True)
    except Exception:
        return False
    return True


def find_engine() -> OcrReader | MissingOcr:
    """What OCR this computer can do. Cheap: it checks that the [ocr] extra imports and the model
    is on disk, but loads nothing. The model is loaded when the first scan needs it."""
    if not _extra_installed():
        return MissingOcr()
    if not model_downloaded():
        return MissingOcr(MODEL_HINT)
    return OcrReader(LazyEngine(lambda: XiaomiOcrEngine(), ENGINE_NAME))


def download_model() -> str:
    """Download the pinned model into the local Hugging Face cache (about 1.7 GB, once), with a
    progress bar. Returns the folder it is in. The only function in Canvas Getter that downloads it."""
    _quiet_libraries()
    from huggingface_hub import snapshot_download

    return snapshot_download(OCR_MODEL, revision=OCR_MODEL_REVISION)


def check_image() -> Image:
    """A small drawn image of text, for checking that the engine really reads."""
    from PIL import Image as PILImage
    from PIL import ImageDraw, ImageFont

    image = PILImage.new("RGB", (900, 160), "white")
    ImageDraw.Draw(image).text((30, 50), "Canvas Getter OCR check 2026", fill="black",
                               font=ImageFont.load_default(size=56))
    return image


def download_and_check(say: Callable[[str], None] = print, again: str = RETRY_COMMAND) -> int:
    """`canvas-getter ocr download`: get the model once, then read a drawn image with it to prove it
    works on this computer. 0 if it works, 1 if not (with a plain-words reason). `again` is what
    a failed download tells the user to do (#132: the page says its own button, not a command)."""
    if not _extra_installed():
        say(OCR_HINT)
        return 1
    say(f"Downloading the OCR model ({OCR_MODEL}, about 1.7 GB, only this once)...")
    try:
        folder = download_model()
    except Exception as e:
        say(f"The download failed ({type(e).__name__}: {e}). {again}")
        return 1
    say(f"Saved in {folder}. Checking that it reads (up to a minute)...")
    try:
        text = XiaomiOcrEngine().read_image(check_image(), timeout=300)
    except Exception as e:
        say(f"The model was downloaded, but it could not read the check image ({type(e).__name__}).")
        return 1
    if "OCR" not in text.upper():
        say(f"The model was downloaded, but it read the check image as {text!r}.")
        return 1
    say(f"OCR is ready. It read the check image as: {text}")
    return 0


def _engine_info() -> dict[str, Any]:
    """For the demo build log: which engine and model revision this install uses."""
    return {"engine": ENGINE_NAME, "model": OCR_MODEL, "revision": OCR_MODEL_REVISION,
            "downloaded": model_downloaded()}
