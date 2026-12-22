"""OCR: text from scanned PDFs and images of text, read on the user's computer (S3-12).

Two engines, and the student picks one (#136). OCR stays off until they pick.
- **Light** (recommended for laptops): RapidOCR on ONNX Runtime. Its three small models come
  inside the `rapidocr` package (`pip install .[ocr-light]`, always in the installer), so there is
  nothing to download. A few seconds a page; weaker on handwriting.
- **Accurate** (for a desktop or server): Xiaomi-OCR-0, a small open vision model (0.9B
  parameters, Apache-2.0) run with `transformers` on the CPU. In a Python install it needs
  `.[ocr]`; the installed app does not have it yet (a later update). Team decision, 2026-12-06: most scans students need read are
handwritten, and in the round-2 bake-off (specs/features/S3-12-ocr/bakeoff-2/notes.md) it read
87.5% of handwritten words, against 59% for RapidOCR and about 10% for Tesseract.

The model (about 1.7 GB) is downloaded once, by `canvas-getter ocr download`, and never during a
sync or a search (mission rules 2 and 6): a sync only loads it from the local cache, and a sync
on a computer without it says how to get it.

OCR is optional. Nothing here imports an OCR package at the top of the
file, so Canvas Getter imports and runs normally without them; find_engine() then returns MissingOcr.

The layers, top to bottom:
- OcrReader: what CourseFile talks to. Reads the pages of a PDF or an image file, renders
  PDF pages with pypdfium2, and enforces the page and time limits.
- LazyEngine: builds the real engine the first time a page needs it, so a sync with no scans
  never loads the model (it takes about 4 GB of memory and up to a minute to load).
- RapidOcrEngine: reads a page image with the light engine.
- XiaomiOcrEngine: reads a page image, or a whole batch of them in one model call (S3-12, #117).
Tests replace OcrReader with a fake (tests/fakes.py), so most need no OCR install.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from canvas_getter import semantic

from . import file_text, page_picker

if TYPE_CHECKING:
    from PIL.Image import Image

    from .file_text import Picture
    from .page_picker import Detector

# One call of the engine may take this long at most (a page that never ends). How long a whole
# sync spends reading is the student's time limit below; what is left is read by the next one.
MAX_OCR_SECONDS = 1800
TIME_LIMITS = {60: "1 hour", 180: "3 hours", 0: "No limit"}  # minutes, as saved
DEFAULT_LIMIT = 60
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

# #136: the light engine. The exact files that ship inside rapidocr 3.10.1 (pinned in
# pyproject.toml) and their SHA-256, checked before they are loaded. Passing each path keeps
# RapidOCR from ever downloading anything itself.
LIGHT, ACCURATE = "light", "accurate"  # the two picks, as saved
ENGINE_CHOICES = (LIGHT, ACCURATE)
LIGHT_ENGINE_NAME = "rapidocr"
LIGHT_MODELS = {
    "Det": ("PP-OCRv6_det_small.onnx", "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
    "Cls": ("ch_ppocr_mobile_v2.0_cls_mobile.onnx",
            "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c"),
    "Rec": ("PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}
LIGHT_THREADS = 4  # the trial's 2.4 s a page was with 4 threads
NOT_SET_UP_HINT = ("reading scanned files is not set up yet: open Canvas Getter's Setup page, "
                   "Settings, and click Download")

OCR_HINT = 'OCR is not installed, see `pip install ".[ocr]"`, then `canvas-getter ocr download`'
MODEL_HINT = "the OCR model is not downloaded yet, run `canvas-getter ocr download` once"
# #130: OCR is off unless the user turns it on (installing it never does), so a sync without it
# says how, and that it is not recommended on a laptop.
LAPTOP_WARNING = "not recommended on laptops: it is slow and keeps the CPU busy"
# #132: the page is how most people change settings, so it is named first; the commands stay
# for people who use the terminal.
OCR_OFF_HINT_LIGHT = ("OCR is turned off, turn it on in Canvas Getter's Setup page under Settings (or with "
                      "`canvas-getter ocr on`, or `canvas-getter sync --ocr` for one sync)")
OCR_OFF_HINT = f"{OCR_OFF_HINT_LIGHT}; {LAPTOP_WARNING}"  # when only the accurate engine is here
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


class RapidOcrEngine:
    """The light engine (#136): RapidOCR with ONNX Runtime, on this computer. One page is one
    call of a few seconds, so there is no time limit inside it: OcrReader checks the file's."""

    name = LIGHT_ENGINE_NAME

    def __init__(self) -> None:
        import rapidocr  # only with the [ocr-light] extra

        folder = Path(rapidocr.__file__).parent / "models"
        params: dict[str, Any] = {
            "Global.log_level": "critical",  # no chatter in a sync's output
            "EngineConfig.onnxruntime.intra_op_num_threads": min(LIGHT_THREADS, os.cpu_count() or 1),
        }
        for part, (name, digest) in LIGHT_MODELS.items():
            path = folder / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"{name} is not the file Canvas Getter was tested with")
            params[f"{part}.model_path"] = str(path)
        self._run = rapidocr.RapidOCR(params=params)

    def read_image(self, image: Image, timeout: float | None = None) -> str:
        return "\n".join(self._run(image.convert("RGB")).txts or ())


class OcrReader:
    """Reads a PDF's pages or an image file with `engine`, within the page and time limits.

    Every read returns (result, "") or (None, reason), the same shape as CourseFile's own
    readers, so the caller can put the reason straight into the file's status."""

    def __init__(self, engine: OcrEngine, max_seconds: float = MAX_OCR_SECONDS,
                 clock: Callable[[], float] = time.monotonic, batch_pages: int = OCR_BATCH_PAGES,
                 budget: float | None = None,
                 find_lines: Callable[[], Detector | None] | None = None):
        """`find_lines` (#136) turns on picking: it makes the page picker's line finder, or
        None to judge by size alone. Without it, the pages asked for are all read."""
        self.engine = engine
        self.picks = find_lines is not None
        self._find_lines = find_lines
        self._detector: list[Detector | None] = []  # made on the first pick
        self.known: dict[str, str] = {}  # picture hash: its text, to read nothing twice
        self.name = engine.name
        self.max_seconds = max_seconds
        # an engine that reads one page at a time is asked for one, so each is kept at once
        self.batch_pages = max(1, batch_pages) if hasattr(engine, "read_images") else 1
        self.budget = budget  # seconds of reading this sync may spend; None: no limit
        self.spent = 0.0
        self.pages_read = 0
        self._clock = clock

    def _time_is_up(self) -> bool:
        return self.budget is not None and self.spent >= self.budget

    def _limit_reason(self) -> str:
        return f"OCR took longer than the {self.max_seconds:g} s limit"

    def _failed(self, error: Exception) -> str:
        if isinstance(error, TimeoutError):
            return self._limit_reason()
        if isinstance(error, PageTooLong):
            return "OCR stopped: a page has more text than it can read in one go"
        return f"OCR failed ({type(error).__name__})"

    def read_pdf(self, path: Path, pages: list[int]) -> tuple[list[str | None] | None, str]:
        """OCR the given pages of the PDF at `path` (0 is the first page): one text per page, in
        the same order, or None for a page with no text yet: left for the next sync because the
        time limit ran out, or one the engine failed on (then the second value says why). Each
        finished or failed page is noted beside the file (`pages_file`), so none is read twice,
        also after a kill. (None, why) if no page could be read at all. The caller calls
        clear_pages() once the text is saved."""
        if self.picks:
            return self._read_picked(path, pages)
        record = _record(path) or {}
        done: dict[int, str] = record.get("done", {})
        failed: set[int] = set(record.get("failed", []))
        why: str = record.get("why", "")
        todo = [number for number in pages if number not in done and number not in failed]
        if todo:
            try:
                import pypdfium2  # only with an OCR extra

                pdf = pypdfium2.PdfDocument(str(path))
            except Exception:
                return None, "OCR could not open this PDF"
            try:
                save_pages(path, pages, done, failed, why)
                for at in range(0, len(todo), self.batch_pages):
                    if self._time_is_up():
                        break
                    chunk = todo[at:at + self.batch_pages]
                    start = self._clock()
                    try:
                        images = []
                        for number in chunk:
                            page = pdf[number]
                            images.append(page.render(scale=render_scale(*page.get_size())).to_pil())
                        texts = batched_read(self.engine, images, timeout=self.max_seconds)
                        done.update(zip(chunk, texts, strict=True))
                        self.pages_read += len(chunk)
                    except Exception as e:  # these pages only; the others are still read
                        failed.update(chunk)
                        why = self._failed(e)
                    finally:
                        self.spent += self._clock() - start  # a time-out costs its time too
                    save_pages(path, pages, done, failed, why)
            finally:
                pdf.close()
        if why and not done and all(number in failed for number in pages):
            clear_pages(path)  # nothing to keep: the file is not tried again until it changes
            return None, why
        return [done.get(number) for number in pages], why

    def read_pictures(self, path: Path, pictures: list[Picture]) -> tuple[list[str | None] | None, str]:
        """#136: the writing in the pictures of a slide deck or Word file, one text per picture
        ("" for one not worth reading), with read_pdf()'s limits, record and return shape."""
        return self._read_picked(path, list(range(len(pictures))), pictures)

    def _line_finder(self) -> Detector | None:
        if not self._detector:
            self._detector.append(self._find_lines() if self._find_lines else None)
        return self._detector[0]

    def _read_picked(self, path: Path, items: list[int], pictures: list[Picture] | None = None
                     ) -> tuple[list[str | None] | None, str]:
        """#136: pick, then read, one PDF page (or one of `pictures`) at a time. A pick is kept
        in the record, so it is made once; "" is the text of one that needs no reading."""
        record = _record(path) or {}
        done: dict[int, str] = record.get("done", {})
        failed: set[int] = set(record.get("failed", []))
        picks: dict[int, dict[str, Any]] = record.get("picks", {})
        untyped: list[int] = record.get("untyped", [])  # pages with no text layer, for the count
        why: str = record.get("why", "")
        self.known.update({pick["hash"]: done[n] for n, pick in picks.items()
                           if n in done and pick["hash"] and pick["read"]})
        todo = [number for number in items if number not in done and number not in failed]
        pdf = None
        if todo and pictures is None:
            try:
                import pypdfium2  # only with an OCR extra

                pdf = pypdfium2.PdfDocument(str(path))
                if not record:
                    untyped = [n for n in items if not _has_text_layer(pdf, n)]
            except Exception:
                return None, "OCR could not open this PDF"

        def keep() -> None:
            save_pages(path, items, done, failed, why, picks, untyped)

        # picked and not read yet: (number, pick, its images). #117: the accurate engine reads
        # several pages in one call, so they are gathered; the light one takes each at once
        waiting: list[tuple[int, dict[str, Any], list[Image]]] = []

        def read_waiting() -> None:
            nonlocal why
            if not waiting:
                return
            start = self._clock()
            try:
                texts = iter(batched_read(self.engine, [i for *_, images in waiting for i in images],
                                          timeout=self.max_seconds))
                for number, pick, images in waiting:
                    done[number] = "\n".join(next(texts) for _ in images).strip()
                    self.pages_read += 1
                    if pick["hash"]:
                        self.known[pick["hash"]] = done[number]
            except Exception as e:  # these pages only; the others are still read
                failed.update(number for number, *_ in waiting)
                why = self._failed(e)
            finally:
                self.spent += self._clock() - start  # a time-out costs its time too
            waiting.clear()
            keep()

        try:
            if todo:
                keep()
            for number in todo:
                if self._time_is_up():
                    break
                start = self._clock()
                try:
                    pick = picks.get(number)
                    if pick and pick["hash"] in [other["hash"] for _, other, _ in waiting]:
                        read_waiting()
                    if pick is None:
                        picks[number] = pick = self._pick(path, number, pdf, pictures)
                    if pick["hash"] and pick["hash"] in [other["hash"] for _, other, _ in waiting]:
                        read_waiting()  # the same page twice running: read it once
                    if pick["read"] and pick["hash"] in self.known:
                        pick |= {"read": False, "same": True}
                    if not pick["read"]:
                        done[number] = self.known.get(pick["hash"], "") if pick["same"] else ""
                    else:
                        waiting.append((number, pick, self._images(path, number, pick, pdf, pictures)))
                except Exception as e:
                    failed.add(number)
                    why = self._failed(e)
                finally:
                    self.spent += self._clock() - start
                keep()
                if len(waiting) >= self.batch_pages and not self._time_is_up():
                    read_waiting()
            if not self._time_is_up():
                read_waiting()
        finally:
            if pdf is not None:
                pdf.close()
        if why and not any(done.values()) and all(number in failed for number in items):
            clear_pages(path)
            return None, why
        return [done.get(number) for number in items], why

    def _pick(self, path: Path, number: int, pdf: Any, pictures: list[Picture] | None) -> dict[str, Any]:
        detect = self._line_finder()
        if pictures is None:
            found = page_picker.decide_page(pdf, number, detect, self.known)
        else:
            picture = pictures[number]
            data = file_text.read_picture(path, picture.member)
            if data is None:
                raise ValueError("a picture could not be opened")
            found = page_picker.decide_picture(data, picture.share or 1.0, picture.words, detect,
                                               self.known)
        return {"read": found.reads, "same": found.action is page_picker.Action.SAME_AS,
                "hash": found.hash,
                "regions": [list(r) for r in found.regions] if pictures is None else []}

    def _images(self, path: Path, number: int, pick: dict[str, Any], pdf: Any,
                pictures: list[Picture] | None) -> list[Image]:
        """What the engine is to read for one pick: the page, its pictures, or one picture."""
        if pictures is None:
            page = pdf[number]
            image = page.render(scale=render_scale(*page.get_size())).to_pil()
            w, h = image.size
            return [image.crop((round(a * w), round(b * h), round(c * w), round(d * h)))
                    for a, b, c, d in pick["regions"]] or [image]
        from PIL import Image as PILImage  # only with an OCR extra

        data = file_text.read_picture(path, pictures[number].member)
        with PILImage.open(io.BytesIO(data or b"")) as opened:
            image = opened.convert("RGBA")  # see-through parts show as white paper
        return [PILImage.alpha_composite(PILImage.new("RGBA", image.size, "white"),
                                         image).convert("RGB")]

    def read_image_file(self, path: Path) -> tuple[str | None, str]:
        if self._time_is_up():
            save_pages(path, [0], {})  # counted as one page waiting
            return None, WAITING
        try:
            from PIL import Image as PILImage  # only with an OCR extra

            start = self._clock()
            with PILImage.open(path) as image:
                image.load()
                text = self.engine.read_image(image, timeout=self.max_seconds)
            self.spent += self._clock() - start
            self.pages_read += 1
        except Exception as e:
            clear_pages(path)
            return None, self._failed(e)
        clear_pages(path)
        return text, ""


# ---------------------------------------------------------- pages read so far, and waiting

WAITING = "waiting for the next sync"
PAGES_DIR = ".ocr-pages"  # hidden, beside the files; only there while a file is unfinished


def pages_file(path: Path) -> Path:
    return path.parent / PAGES_DIR / f"{path.name}.json"


def _stamp(path: Path) -> list[int]:
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _record(path: Path) -> dict[str, Any] | None:
    """The unfinished-pages record of `path`, if it is for the file as it is now."""
    try:
        record = json.loads(pages_file(path).read_text(encoding="utf-8"))
        if record["file"] != _stamp(path):
            return None
        record["done"] = {int(number): str(text) for number, text in record["done"].items()}
        record["pages"] = [int(number) for number in record["pages"]]
        record["failed"] = [int(number) for number in record.get("failed", [])]
        record["why"] = str(record.get("why", ""))
        record["picking"] = "picks" in record
        record["untyped"] = [int(number) for number in record.get("untyped", [])]
        record["picks"] = {int(number): {"read": bool(p["read"]), "same": bool(p["same"]),
                                         "hash": str(p["hash"]), "regions": list(p["regions"])}
                           for number, p in record.get("picks", {}).items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return record


def _has_text_layer(pdf: Any, number: int) -> bool:
    try:
        return bool((pdf[number].get_textpage().get_text_bounded() or "").strip())
    except Exception:
        return False


def line_finder() -> Detector | None:
    """#136: the page picker's line finder: the light engine's pinned detection model, or None
    (judge by size alone) where RapidOCR is missing or its file is not the tested one."""
    try:
        import rapidocr  # only with the [ocr-light] extra

        name, digest = LIGHT_MODELS["Det"]
        path = Path(rapidocr.__file__).parent / "models" / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return None
        return page_picker.rapidocr_detector(str(path), min(LIGHT_THREADS, os.cpu_count() or 1))
    except Exception:
        return None


def load_pages(path: Path) -> dict[int, str]:
    record = _record(path)
    return record["done"] if record else {}


def pages_left(path: Path) -> int:
    """Pages of `path` still to try. #136: of those not picked yet, only the ones with no text
    layer are counted (as before picking), but never 0 while any is left to pick."""
    record = _record(path)
    if record is None:
        return 0
    left = set(record["pages"]) - set(record["done"]) - set(record["failed"])
    if not record["picking"]:
        return len(left)
    likely = [n for n in left if (record["picks"][n]["read"] if n in record["picks"]
                                  else n in record["untyped"])]
    return max(len(likely), 1) if left else 0


def unfinished(path: Path) -> int:
    """pages_left(), but at least 1 while the record is there: a file whose last page was tried
    and whose text is not saved yet still has to be finished."""
    return 0 if _record(path) is None else max(1, pages_left(path))


def save_pages(path: Path, pages: list[int], done: dict[int, str], failed: set[int] = frozenset(),
               why: str = "", picks: dict[int, dict[str, Any]] | None = None,
               untyped: list[int] | None = None) -> None:
    where = pages_file(path)
    where.parent.mkdir(exist_ok=True)
    part = where.with_name(where.name + ".part")
    record = {"file": _stamp(path), "pages": pages, "done": done, "failed": sorted(failed),
              "why": why}
    if picks is not None:
        record |= {"picks": picks, "untyped": untyped or []}
    part.write_text(json.dumps(record), encoding="utf-8")
    os.replace(part, where)


def clear_pages(path: Path) -> None:
    where = pages_file(path)
    where.unlink(missing_ok=True)
    try:
        where.parent.rmdir()
    except OSError:
        pass  # other files are still unfinished, or it was never there


def waiting_in(archive: Path) -> tuple[int, int]:
    """(files, pages) still to read anywhere in the coursework folder."""
    files = pages = 0
    for record in Path(archive).rglob(f"{PAGES_DIR}/*.json"):
        left = pages_left(record.parent.parent / record.name.removesuffix(".json"))
        files += 1 if left else 0
        pages += left
    return files, pages


def waiting_line(files: int, pages: int) -> str:
    if not pages:
        return ""
    return (f"Reading scans: {pages:,} page{'' if pages == 1 else 's'} in {files:,} "
            f"file{'' if files == 1 else 's'} still to read. Your files are saved; the next sync "
            "continues where this one stopped.")


def saved_limit(config_file: str | os.PathLike) -> int:
    """The minutes each sync may spend reading scans (0: no limit)."""
    try:
        minutes = int(Path(config_file).with_name("ocr-limit").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_LIMIT
    return minutes if minutes in TIME_LIMITS else DEFAULT_LIMIT


def save_limit(config_file: str | os.PathLike, minutes: int) -> None:
    if minutes in TIME_LIMITS:
        Path(config_file).with_name("ocr-limit").write_text(f"{minutes}\n", encoding="utf-8")


# Seconds a page on this computer: timed by the self-check, then by the pages a sync reads.
DEFAULT_RATES = {LIGHT: 2.4, ACCURATE: 30.0}


def page_seconds(engine: str) -> float:
    try:
        rate = float((semantic.model_dir() / f"ocr-rate-{engine}").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_RATES[engine]
    return rate if 0 < rate < 3600 else DEFAULT_RATES[engine]


def record_rate(engine: str, seconds: float) -> None:
    if seconds >= 0.05:
        path = semantic.model_dir() / f"ocr-rate-{engine}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{seconds:.2f}\n", encoding="utf-8")


def full_page() -> Image:
    """A drawn page full of text, to time the engine on something like a real scan."""
    from PIL import Image as PILImage
    from PIL import ImageDraw, ImageFont

    image = PILImage.new("RGB", (1700, 2200), "white")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=34)
    for line in range(36):
        draw.text((120, 120 + line * 54), f"{line + 1}. Cells divide, then each new cell grows and copies "
                  "its parts again.", fill="black", font=font)
    return image


def _time_page(engine: OcrEngine, name: str) -> None:
    """Never fails the check: without a timing, the usual speed is assumed."""
    try:
        start = time.monotonic()
        engine.read_image(full_page(), timeout=600)
        record_rate(name, time.monotonic() - start)
    except Exception:
        pass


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


def _light_installed() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import PIL  # noqa: F401
        import pypdfium2  # noqa: F401
        import rapidocr  # noqa: F401
    except Exception:
        return False
    return True


# The self-check's result, per engine, kept beside the models: True passed, False failed or
# not finished (written before a download starts, so a closed app leaves it), None never run.
def _check_file(engine: str) -> Path:
    return semantic.model_dir() / f"ocr-check-{engine}"


def checked(engine: str) -> bool | None:
    try:
        return _check_file(engine).read_text(encoding="utf-8").strip() == "passed"
    except (OSError, UnicodeError):
        return None


def record_check(engine: str, passed: bool) -> None:
    path = _check_file(engine)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("passed\n" if passed else "not passed\n", encoding="utf-8")


def light_usable() -> bool:
    return _light_installed() and checked(LIGHT) is not False


def accurate_ready() -> bool:
    return _extra_installed() and model_downloaded() and checked(ACCURATE) is not False


def chosen_engine(saved: str = "") -> str:
    """The engine a sync reads with: LIGHT, ACCURATE or "" (none can now). `saved` is what the
    student picked, and a pick that exists here is kept to: scans wait while it is not set up,
    rather than being read by the other one. With no pick, or a pick this copy cannot have, the
    one that works (accurate first, what a Python install used before)."""
    if saved == LIGHT and _light_installed():
        return LIGHT if light_usable() else ""
    if saved == ACCURATE and _extra_installed():
        return ACCURATE if accurate_ready() else ""
    if accurate_ready():
        return ACCURATE
    return LIGHT if light_usable() else ""


def _choice_file(config_file: str | os.PathLike) -> Path:
    # its own small file, so it outlives a new access key and older versions ignore it
    return Path(config_file).with_name("ocr-engine")


def saved_engine(config_file: str | os.PathLike) -> str:
    """The engine picked in Settings, or "" (none picked, or a damaged file)."""
    try:
        choice = _choice_file(config_file).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""
    return choice if choice in ENGINE_CHOICES else ""


def save_engine(config_file: str | os.PathLike, choice: str) -> None:
    if choice in ENGINE_CHOICES:
        _choice_file(config_file).write_text(choice + "\n", encoding="utf-8")


def find_engine(saved: str = "") -> OcrReader | MissingOcr:
    """What OCR this computer can do, with the engine `saved` names. Cheap: it checks imports and
    files, but loads nothing. The model is loaded when the first scan needs it."""
    name = chosen_engine(saved)
    if name == LIGHT:
        return OcrReader(LazyEngine(lambda: RapidOcrEngine(), LIGHT_ENGINE_NAME),
                         find_lines=line_finder)
    if name == ACCURATE:
        return OcrReader(LazyEngine(lambda: XiaomiOcrEngine(), ENGINE_NAME),
                         find_lines=line_finder)
    if saved:
        return MissingOcr(NOT_SET_UP_HINT)
    return MissingOcr(MODEL_HINT) if _extra_installed() else MissingOcr()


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
        if _light_installed():
            return check_light(say)  # its models came with it: nothing to download
        say(OCR_HINT)
        return 1
    record_check(ACCURATE, False)  # until the check below passes
    say(f"Downloading the OCR model ({OCR_MODEL}, about 1.7 GB, only this once)...")
    try:
        folder = download_model()
    except Exception as e:
        say(f"The download failed ({type(e).__name__}: {e}). {again}")
        return 1
    say(f"Saved in {folder}. Checking that it reads (up to a minute)...")
    try:
        engine = XiaomiOcrEngine()
        text = engine.read_image(check_image(), timeout=300)
    except Exception as e:
        say(f"The model was downloaded, but it could not read the check image ({type(e).__name__}).")
        return 1
    if "OCR" not in text.upper():
        say(f"The model was downloaded, but it read the check image as {text!r}.")
        return 1
    _time_page(engine, ACCURATE)
    record_check(ACCURATE, True)
    say(f"OCR is ready. It read the check image as: {text}")
    return 0


def check_light(say: Callable[[str], None] = print) -> int:
    """Set up the light engine: prove it reads here, a drawn image and then the same drawing as a
    scanned PDF (so a build without the PDF renderer fails too). 0 if both work, 1 if not."""
    try:
        engine = RapidOcrEngine()
        reader = OcrReader(engine)
        with tempfile.TemporaryDirectory() as folder:
            image_file, pdf_file = Path(folder) / "check.png", Path(folder) / "check.pdf"
            check_image().save(image_file)
            check_image().save(pdf_file, "PDF", resolution=100)
            text, why = reader.read_image_file(image_file)
            pages, why_pdf = reader.read_pdf(pdf_file, [0])
    except Exception as e:
        record_check(LIGHT, False)
        say(f"OCR could not be checked ({type(e).__name__}: {e}).")
        return 1
    worked = "OCR" in (text or "").upper() and "OCR" in "".join(p or "" for p in pages or []).upper()
    if worked:
        _time_page(engine, LIGHT)
    record_check(LIGHT, worked)
    if not worked:
        say(f"OCR did not read the check page. {why or why_pdf or repr(text)}")
        return 1
    say(f"OCR is ready, with nothing to download. It read the check image as: {text}")
    return 0


def _engine_info() -> dict[str, Any]:
    """For the demo build log: which engine and model revision this install uses."""
    return {"engine": ENGINE_NAME, "model": OCR_MODEL, "revision": OCR_MODEL_REVISION,
            "downloaded": model_downloaded()}
