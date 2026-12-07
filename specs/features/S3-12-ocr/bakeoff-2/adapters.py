"""One adapter per model: make(name) -> (read(image) -> text, info).

Every import is inside its adapter, because the models live in different venvs (PyTorch,
Paddle, llama.cpp) whose packages conflict. `info` records what was run: model id, revision,
precision or quantization, and the prompt, so the results can be repeated.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

THREADS = os.cpu_count() or 8
WINDOWS_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# The same instruction for every general vision model, so they are compared fairly. Models with
# their own documented OCR prompt use that instead (noted in info).
PLAIN_PROMPT = ("Transcribe all the text in this image exactly as written, line by line. "
                "Output only the text. If there is no text, output nothing.")


def _strip_markup(text: str) -> str:
    """Vision models often answer in markdown, HTML or LaTeX; keep only the words."""
    text = re.sub(r"<[^>]{1,80}>", " ", text)          # html / layout tags
    text = re.sub(r"```[a-z]*", " ", text)
    text = re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", r"\1", text)  # \textbf{x} -> x
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"[*_|`]+", " ", text)
    return text


# ---------------------------------------------------------------- the current engines


def tesseract():
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = WINDOWS_TESSERACT
    version = str(pytesseract.get_tesseract_version())
    return (lambda img: pytesseract.image_to_string(img, lang="eng")), {
        "model": "Tesseract", "version": version, "settings": "--oem 1 --psm 3 (default)"}


def rapidocr():
    import numpy as np
    import rapidocr as pkg
    from rapidocr import RapidOCR

    models = Path(pkg.__file__).parent / "models"
    engine = RapidOCR(params={
        "Global.log_level": "warning",
        "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
        "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
        "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
    })

    def read(img):
        result = engine(np.array(img))
        return "\n".join(result.txts or ())
    return read, {"model": "RapidOCR", "version": pkg.__version__ if hasattr(pkg, "__version__") else "",
                  "settings": "bundled PP-OCRv6 small det/rec, as in BARD"}


# ---------------------------------------------------------------- classic engines (PyTorch)


def easyocr():
    import easyocr as pkg
    import numpy as np

    reader = pkg.Reader(["en"], gpu=False)
    return (lambda img: "\n".join(reader.readtext(np.array(img), detail=0, paragraph=False))), {
        "model": "EasyOCR", "version": pkg.__version__, "settings": "defaults, English"}


def doctr():
    import doctr as pkg
    import numpy as np
    from doctr.models import ocr_predictor

    predictor = ocr_predictor(pretrained=True)

    def read(img):
        return predictor([np.array(img)]).render()
    return read, {"model": "docTR", "version": pkg.__version__, "settings": "ocr_predictor defaults"}


def _rapid_lines(img):
    """Line boxes from RapidOCR's PP-OCRv6 detector, top to bottom, left to right."""
    import numpy as np
    import rapidocr as pkg
    from rapidocr import RapidOCR

    global _DET
    if "_DET" not in globals():
        models = Path(pkg.__file__).parent / "models"
        _DET = RapidOCR(params={"Global.log_level": "warning", "Global.use_cls": False,
                                "Global.use_rec": False,
                                "Det.model_path": str(models / "PP-OCRv6_det_small.onnx")})
    res = _DET(np.array(img), use_rec=False, use_cls=False)
    boxes = [] if res.boxes is None else [b for b in res.boxes]
    rects = []
    for b in boxes:
        xs, ys = [p[0] for p in b], [p[1] for p in b]
        rects.append((max(0, min(xs) - 4), max(0, min(ys) - 4), max(xs) + 4, max(ys) + 4))
    rects.sort(key=lambda r: (round(r[1] / 30), r[0]))
    return rects


def trocr(size="large"):
    import torch
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel

    repo = f"microsoft/trocr-{size}-handwritten"
    processor = TrOCRProcessor.from_pretrained(repo)
    model = VisionEncoderDecoderModel.from_pretrained(repo).eval()

    def read(img):
        crops = [img.crop(r) for r in _rapid_lines(img)]
        out = []
        for i in range(0, len(crops), 8):
            pix = processor(images=crops[i:i + 8], return_tensors="pt").pixel_values
            with torch.inference_mode():
                ids = model.generate(pix, max_new_tokens=64, max_time=60)
            out += processor.batch_decode(ids, skip_special_tokens=True)
        return "\n".join(out)
    return read, {"model": repo, "precision": "fp32",
                  "settings": "lines from RapidOCR PP-OCRv6 det (4 px pad), batches of 8"}


# ---------------------------------------------------------------- vision-language models


MAX_PIXELS = 1_000_000  # every VLM gets the same downscaled page (photos are ~12 MP)
# Per-page time limit inside generate(): the text so far is kept and the page is flagged.
MAX_TIME = float(os.environ.get("BENCH_MAX_TIME", "240"))


def _fit(img, max_pixels=MAX_PIXELS):
    w, h = img.size
    if w * h <= max_pixels:
        return img
    s = (max_pixels / (w * h)) ** 0.5
    return img.resize((int(w * s), int(h * s)))


def _revision(repo):
    try:
        from huggingface_hub import model_info
        return model_info(repo).sha
    except Exception:
        return ""


def hf_vlm(repo, prompt, system="", big=False, model_cls=None, max_new_tokens=768,
           extra_eos=("<|im_end|>",), prompt_note="", trust=False, processor_kwargs=None):
    """Any image-text-to-text model in transformers: one image + one instruction, greedy."""
    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    torch.set_num_threads(THREADS)
    dtype = torch.bfloat16 if big else torch.float32  # fp32 is fastest on CPU; bf16 to fit 4B+
    processor = AutoProcessor.from_pretrained(repo, trust_remote_code=trust, **(processor_kwargs or {}))
    cls = model_cls or AutoModelForImageTextToText
    model = cls.from_pretrained(repo, dtype=dtype, trust_remote_code=trust).eval()
    tok = getattr(processor, "tokenizer", processor)
    eos = model.generation_config.eos_token_id
    eos = [eos] if isinstance(eos, int) else list(eos or [])
    for t in extra_eos:
        tid = tok.convert_tokens_to_ids(t)
        if isinstance(tid, int) and tid >= 0 and tid != tok.unk_token_id and tid not in eos:
            eos.append(tid)

    def read(img):
        content = [{"type": "image", "image": _fit(img)}]
        if prompt:
            content.append({"type": "text", "text": prompt})
        messages = [{"role": "user", "content": content}]
        if system:
            messages.insert(0, {"role": "system", "content": [{"type": "text", "text": system}]})
        inputs = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                               return_dict=True, return_tensors="pt")
        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False,
                                 eos_token_id=eos or None, repetition_penalty=1.05, max_time=MAX_TIME)
        return tok.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
    return read, {"model": repo, "revision": _revision(repo), "precision": str(dtype),
                  "transformers": transformers.__version__, "max_pixels": MAX_PIXELS,
                  "prompt": (system + " || " if system else "") + prompt, "note": prompt_note}


OLMOCR_PROMPT = (
    "Attached is one page of a document that you must process. "
    "Just return the plain text representation of this document as if you were reading it naturally. "
    "Convert equations to LateX and tables to HTML.\n"
    "If there are any figures or charts, label them with the following markdown syntax "
    "![Alt text describing the contents of the figure](page_startx_starty_width_height.png)\n"
    "Return your output as markdown, with a front matter section on top specifying values for the "
    "primary_language, is_rotation_valid, rotation_correction, is_table, and is_diagram parameters.")
NANONETS_PROMPT = (
    "Extract the text from the above document as if you were reading it naturally. Return the "
    "tables in html format. Return the equations in LaTeX representation. If there is an image in "
    "the document and image caption is not present, add a small description of the image inside "
    "the <img></img> tag; otherwise, add the image caption inside <img></img>. Watermarks should "
    "be wrapped in brackets. Ex: <watermark>OFFICIAL COPY</watermark>. Page numbers should be "
    "wrapped in brackets. Ex: <page_number>14</page_number> or <page_number>9/22</page_number>. "
    "Prefer using ☐ and ☑ for check boxes.")
XIAOMI_PROMPT = (
    "Extract all information from the main body of the document image and represent it in "
    "markdown format, ignoring headers and footers. Tables should be expressed in OTSL format, "
    "formulas in the document should be represented using LATEX format, and the parsing should "
    "be organized according to the reading order.")
CHANDRA_ENDING_NOTE = "chandra OCR_PROMPT (chandra/prompts.py), image capped like the others"


def _chandra_prompt():
    tags = ["math", "br", "i", "b", "u", "del", "sup", "sub", "table", "tr", "td", "p", "th", "div",
            "pre", "h1", "h2", "h3", "h4", "h5", "ul", "ol", "li", "input", "a", "span", "img", "hr",
            "tbody", "small", "caption", "strong", "thead", "big", "code", "chem"]
    attrs = ["class", "colspan", "rowspan", "display", "checked", "type", "border", "value",
             "style", "href", "alt", "align", "data-bbox", "data-label"]
    ending = (f"Only use these tags {tags}, and these attributes {attrs}.\n\nGuidelines:\n"
              "* Inline math: Surround math with <math>...</math> tags. Math expressions should be rendered in KaTeX-compatible LaTeX. Use display for block math.\n"
              "* Tables: Use colspan and rowspan attributes to match table structure.\n"
              "* Formatting: Maintain consistent formatting with the image, including spacing, indentation, subscripts/superscripts, and special characters.\n"
              "* Images: Include a description of any images in the alt attribute of an <img> tag. Do not fill out the src property. Describe in detail inside the div tag. Also convert charts to high fidelity data, and convert diagrams to mermaid.\n"
              "* Forms: Mark checkboxes and radio buttons properly.\n"
              "* Text: join lines together properly into paragraphs using <p>...</p> tags.  Use <br> tags for line breaks within paragraphs, but only when absolutely necessary to maintain meaning.\n"
              "* Chemistry: Use <chem>...</chem> tags for chemical formulas with reactive SMILES.\n"
              "* Lists: Preserve indents and proper list markers.\n"
              "* Use the simplest possible HTML structure that accurately represents the content of the block.\n"
              "* Make sure the text is accurate and easy for a human to read and interpret.  Reading order should be correct and natural.")
    return f"OCR this image to HTML.\n\n{ending}"


def _qwen35():
    from transformers import Qwen3_5ForConditionalGeneration
    return Qwen3_5ForConditionalGeneration


def got_ocr2():
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    repo = "stepfun-ai/GOT-OCR-2.0-hf"
    processor = AutoProcessor.from_pretrained(repo)
    model = AutoModelForImageTextToText.from_pretrained(repo, dtype=torch.float32).eval()

    def read(img):
        inputs = processor(_fit(img), return_tensors="pt")
        with torch.inference_mode():
            out = model.generate(**inputs, do_sample=False, tokenizer=processor.tokenizer,
                                 stop_strings="<|im_end|>", max_new_tokens=768, max_time=MAX_TIME)
        return processor.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
    return read, {"model": repo, "revision": _revision(repo), "precision": "fp32",
                  "prompt": "plain-text OCR (processor default)"}


VLMS = {
    # name: (repo, prompt, kwargs)
    "glm-ocr": ("zai-org/GLM-OCR", "Text Recognition:", {}),
    "paddleocr-vl-1.6": ("PaddlePaddle/PaddleOCR-VL-1.6", "OCR:", {}),
    "lighton-3-0.8b": ("lightonai/LightOnOCR-3-0.8B", "", {"model_cls": "qwen35",
                       "prompt_note": "empty prompt = transcription-only (model card)"}),
    "lighton-3-4b": ("lightonai/LightOnOCR-3-4B", "", {"model_cls": "qwen35", "big": True,
                     "prompt_note": "empty prompt = transcription-only (model card)"}),
    "xiaomi-ocr-0": ("xiaomi-research/Xiaomi-OCR-0", XIAOMI_PROMPT, {}),
    "qwen3-vl-2b": ("Qwen/Qwen3-VL-2B-Instruct", PLAIN_PROMPT, {}),
    "qwen3-vl-4b": ("Qwen/Qwen3-VL-4B-Instruct", PLAIN_PROMPT, {"big": True}),
    "qwen3-vl-8b": ("Qwen/Qwen3-VL-8B-Instruct", PLAIN_PROMPT, {"big": True}),
    "nanonets-ocr2-3b": ("nanonets/Nanonets-OCR2-3B", NANONETS_PROMPT, {}),
    "qianfan-ocr": ("baidu/Qianfan-OCR", "Parse this document to Markdown.", {"big": True}),
    "chandra-ocr-2": ("datalab-to/chandra-ocr-2", "chandra", {"big": True,
                      "prompt_note": CHANDRA_ENDING_NOTE}),
    "olmocr-2-7b": ("allenai/olmOCR-2-7B-1025", OLMOCR_PROMPT, {"big": True}),
    "ocria-1": ("llamaindex/OCRia-1", "", {"big": True, "system": "ocria"}),
    "granite-docling": ("ibm-granite/granite-docling-258M", "Convert this page to docling.", {}),
}


def _vlm_factory(name):
    def make_one():
        repo, prompt, kw = VLMS[name]
        kw = dict(kw)
        if kw.get("model_cls") == "qwen35":
            kw["model_cls"] = _qwen35()
        if prompt == "chandra":
            prompt = _chandra_prompt()
        if kw.get("system") == "ocria":
            from huggingface_hub import hf_hub_download
            kw["system"] = open(hf_hub_download(repo, "prompt.txt"), encoding="utf-8").read()
        return hf_vlm(repo, prompt, **kw)
    return make_one


REGISTRY = {
    "tesseract": tesseract,
    "rapidocr": rapidocr,
    "easyocr": easyocr,
    "doctr": doctr,
    "trocr-large": trocr,
    "trocr-base": lambda: trocr("base"),
    "got-ocr2": got_ocr2,
    **{name: _vlm_factory(name) for name in VLMS},
}


def make(name: str):
    return REGISTRY[name]()
