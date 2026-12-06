"""Score every model in outputs/ and print one comparison table (also saved as results.json).

    python score.py [--set screen|full] [--models a,b,c]

- Handwritten pages: ScanPilot's word F1 / recall / precision and CER (score_scanpilot.py,
  copied unchanged from their repo, MIT), so numbers line up with their published table.
- Printed pages: share of words found (multiset), and order similarity (difflib on the word
  sequence), as in the first bake-off.
- No-text pages (blank, diagram): how many words the model invented. 0 is right.
- Speed: median and 90th-percentile seconds per page on the handwritten pages; peak memory.
"""
import argparse
import difflib
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))

import adapters  # noqa: E402
import score_scanpilot as sp  # noqa: E402


def clean(text: str) -> str:
    return adapters._strip_markup(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="screen")
    ap.add_argument("--models", default="")
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(BENCH / "manifest.jsonl", encoding="utf-8")]
    if a.set == "test":
        keep = set((BENCH / "test_ids.txt").read_text().strip().split(","))
        rows = [r for r in rows if r["id"] in keep]
    elif a.set == "screen":
        rows = [r for r in rows if r["set"] == "screen"]
    models = a.models.split(",") if a.models else sorted(
        p.name for p in (BENCH / "outputs").iterdir() if p.is_dir())
    table = []
    for m in models:
        out = BENCH / "outputs" / m
        hw, pr_found, pr_total, orders, invented, secs, peaks, errors = [], 0, 0, [], 0, [], [], 0
        missing = 0
        limited = 0
        for r in rows:
            txt, meta = out / f"{r['id']}.txt", out / f"{r['id']}.json"
            if not txt.exists():
                missing += 1
                continue
            text = clean(txt.read_text(encoding="utf-8"))
            info = json.loads(meta.read_text())
            errors += bool(info.get("error"))
            limited += bool(info.get("hit_time_limit"))
            peaks.append(info.get("peak_rss_mb", 0))
            if r["kind"] == "handwritten":
                hw.append(sp.score_page(r, text))
                secs.append(info["seconds"])
            elif r["kind"] == "printed":
                ref, hyp = sp.words(r["reference"]), sp.words(text)
                pr_found += sum((Counter(ref) & Counter(hyp)).values())
                pr_total += len(ref)
                orders.append(difflib.SequenceMatcher(None, ref, hyp, autojunk=False).ratio())
            else:
                invented += len(sp.words(text))
        status = out / "_status.json"
        state = json.loads(status.read_text())["state"] if status.exists() else "running"
        s = sp.summarise(hw) if hw else {}
        table.append({
            "model": m, "state": state, "missing": missing, "errors": errors, "time_limited": limited,
            "hw_pages": len(hw), "hw_f1": s.get("f1"), "hw_recall": s.get("recall"),
            "hw_precision": s.get("precision"), "hw_cer": s.get("cer"),
            "printed_words": round(pr_found / pr_total, 3) if pr_total else None,
            "printed_order": round(statistics.mean(orders), 3) if orders else None,
            "no_text_invented_words": invented,
            "sec_median": round(statistics.median(secs), 1) if secs else None,
            "sec_p90": round(sorted(secs)[int(0.9 * (len(secs) - 1))], 1) if secs else None,
            "peak_mb": max(peaks) if peaks else None,
        })
    table.sort(key=lambda t: -(t["hw_f1"] or 0))
    (BENCH / f"results-{a.set}.json").write_text(json.dumps(table, indent=2))
    cols = ["model", "state", "hw_f1", "hw_recall", "hw_precision", "hw_cer", "printed_words",
            "printed_order", "no_text_invented_words", "sec_median", "sec_p90", "peak_mb", "time_limited", "errors", "missing"]
    print(" | ".join(cols))
    for t in table:
        print(" | ".join(str(t[c]) for c in cols))


if __name__ == "__main__":
    main()
