"""Build the shared test set: bench/pages/<id>/<n>.png plus bench/manifest.jsonl.

Screen set ("screen" in the manifest):
- 20 GNHK handwritten pages: 5 per writer region, evenly spaced through the sorted ids
- the 7 printed pages from the first bake-off (PDFs rendered at 200 dpi, like BARD does)
- a blank page and the diagram page: the right output is nothing (hallucination check)
Every other GNHK page is in the manifest too ("full"), for the finalists.

Run with the bard venv (needs pypdfium2 and Pillow).
"""
import json
import sys
from pathlib import Path

import pypdfium2
from PIL import Image, ImageOps

HW = Path(__file__).resolve().parents[1]
BENCH = HW / "bench"
SP = HW / "scanpilot"
PRINTED = HW.parent / "ocr-samples" / "samples"


def main() -> None:
    rows = [json.loads(line) for line in open(SP / "data" / "manifest.jsonl", encoding="utf-8")]
    gnhk = sorted((r for r in rows if r["source"] == "GNHK"), key=lambda r: r["id"])
    screen_ids = set()
    for region in ("AF", "AS", "EU", "NA"):
        pages = [r for r in gnhk if r["region"] == region]
        step = len(pages) / 5
        screen_ids |= {pages[int(i * step)]["id"] for i in range(5)}
    out = []
    for r in gnhk:
        d = BENCH / "pages" / r["id"]
        d.mkdir(parents=True, exist_ok=True)
        target = d / "0.png"
        if not target.exists():
            img = ImageOps.exif_transpose(Image.open(SP / r["image"])).convert("RGB")
            img.save(target)
        out.append({"id": r["id"], "kind": "handwritten", "region": r["region"],
                    "set": "screen" if r["id"] in screen_ids else "full",
                    "reference": r["reference"], "allowed_extra": r.get("allowed_extra", ""),
                    "math_tokens": r.get("math_tokens", 0), "images": 1})
    for src in sorted(PRINTED.iterdir()):
        if src.suffix not in (".pdf", ".png"):
            continue
        pid = "printed_" + src.stem
        d = BENCH / "pages" / pid
        d.mkdir(parents=True, exist_ok=True)
        if src.suffix == ".pdf":
            pdf = pypdfium2.PdfDocument(str(src))
            images = [pdf[i].render(scale=200 / 72).to_pil() for i in range(len(pdf))]
            pdf.close()
        else:
            images = [Image.open(src).convert("RGB")]
        for n, img in enumerate(images):
            img.convert("RGB").save(d / f"{n}.png")
        ref = src.with_suffix(".txt").read_text(encoding="utf-8")
        kind = "no_text" if "diagram" in src.stem else "printed"
        out.append({"id": pid, "kind": kind, "region": "", "set": "screen", "reference": ref,
                    "allowed_extra": "", "math_tokens": 0, "images": len(images)})
    blank = BENCH / "pages" / "blank_page"
    blank.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1700, 2200), (250, 250, 247)).save(blank / "0.png")
    out.append({"id": "blank_page", "kind": "no_text", "region": "", "set": "screen",
                "reference": "", "allowed_extra": "", "math_tokens": 0, "images": 1})
    with open(BENCH / "manifest.jsonl", "w", encoding="utf-8") as f:
        for row in out:
            f.write(json.dumps(row) + "\n")
    print(len(out), "pages,", sum(r["set"] == "screen" for r in out), "in the screen set")


if __name__ == "__main__":
    sys.exit(main())
