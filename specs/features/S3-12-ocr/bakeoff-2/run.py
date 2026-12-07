"""Run one OCR model over the test set and save what it reads.

    <venv python> run.py <model> [--set screen|full|all] [--cap 300]

Writes outputs/<model>/<page id>.txt (the text) and .json (seconds, peak memory). Pages that
already have an output are skipped, so a stopped run picks up where it left off. A page that
takes longer than --cap seconds stops the whole model ("too slow"): on this CPU every page
costs about the same, so the rest would too.
"""
import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

import psutil
from PIL import Image

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))

import adapters  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--set", default="screen")
    ap.add_argument("--cap", type=float, default=300)
    ap.add_argument("--only", default="", help="comma-separated page ids")
    a = ap.parse_args()
    rows = [json.loads(line) for line in open(BENCH / "manifest.jsonl", encoding="utf-8")]
    if a.only:
        rows = [r for r in rows if r["id"] in a.only.split(",")]
    elif a.set != "all":
        rows = [r for r in rows if r["set"] == a.set or (a.set == "full" and r["set"] == "screen")]
    out = BENCH / "outputs" / a.model
    out.mkdir(parents=True, exist_ok=True)
    status = out / "_status.json"
    if status.exists() and json.loads(status.read_text())["state"] == "too_slow":
        print(a.model, "was too slow before; delete", status, "to retry")
        return 0
    todo = [r for r in rows if not (out / f"{r['id']}.txt").exists()]
    if not todo:
        print(a.model, "nothing to do")
        return 0
    proc = psutil.Process()
    t0 = time.perf_counter()
    read, info = adapters.make(a.model)
    load_s = time.perf_counter() - t0
    # One untimed read first: the first call pays one-off costs (kernel setup, caches) that a
    # long-running sync pays once, not per page. GLM-OCR: 285 s cold vs 65 s warm.
    t1 = time.perf_counter()
    try:
        read(Image.open(BENCH / "pages" / "printed_3_slide" / "0.png").convert("RGB"))
    except Exception:
        pass
    warm_s = time.perf_counter() - t1
    info = dict(info, load_seconds=round(load_s, 1), warmup_seconds=round(warm_s, 1),
                rss_after_load_mb=proc.memory_info().rss >> 20)
    (out / "_info.json").write_text(json.dumps(info, indent=2))
    print(a.model, "loaded in", round(load_s, 1), "s", flush=True)

    current = {"id": None, "start": 0.0}
    peak = [proc.memory_info().rss]

    def watchdog():
        while True:
            time.sleep(1)
            peak[0] = max(peak[0], proc.memory_info().rss)
            if current["id"] and time.perf_counter() - current["start"] > a.cap:
                status.write_text(json.dumps({"state": "too_slow", "page": current["id"],
                                              "cap": a.cap}))
                print(a.model, "too slow on", current["id"], flush=True)
                os._exit(3)

    threading.Thread(target=watchdog, daemon=True).start()
    for r in todo:
        d = BENCH / "pages" / r["id"]
        images = [Image.open(d / f"{n}.png").convert("RGB") for n in range(r["images"])]
        current.update(id=r["id"], start=time.perf_counter())
        try:
            text = "\n".join(read(img) for img in images)
            error = ""
        except Exception as e:  # one bad page must not stop the run
            text, error = "", f"{type(e).__name__}: {e}"[:500]
        secs = time.perf_counter() - current["start"]
        current["id"] = None
        (out / f"{r['id']}.txt").write_text(text, encoding="utf-8")
        (out / f"{r['id']}.json").write_text(json.dumps({
            "seconds": round(secs, 2), "images": len(images), "error": error,
            "hit_time_limit": secs >= float(os.environ.get("BENCH_MAX_TIME", "240")) * len(images) - 2,
            "peak_rss_mb": peak[0] >> 20}))
        print(f"{a.model} {r['id']} {secs:.1f}s {len(text)} chars {error[:80]}", flush=True)
    status.write_text(json.dumps({"state": "done"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
