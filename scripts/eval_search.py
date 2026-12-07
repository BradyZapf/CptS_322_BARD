"""S3-13f. How well does search find the right item? Keyword vs meaning vs hybrid, in numbers.

Runs the hand-written evaluation set (code/backend/tests/search_eval_set.py: made-up courses,
no real coursework) through each kind of search and prints recall@5 and MRR for the paraphrase
queries and the exact-term queries, how many "should find nothing" queries got results, and
the similarity scores that min_similarity must sit between.

Run from the repo root:
    python scripts/eval_search.py           the real model (pip install .[semantic],
                                            then bard semantic download)
    python scripts/eval_search.py --fake    the hand-written FakeEmbedder the tests use

Nothing leaves the computer: the model runs locally, and the index is a temporary file.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "code" / "backend" / "src"), str(ROOT / "code" / "backend" / "tests")]

import search_eval_set as evalset  # noqa: E402
from bard.semantic import load_embedder  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake", action="store_true", help="use the tests' FakeEmbedder, not the model")
    args = parser.parse_args(argv)

    if args.fake:
        from fakes import FakeEmbedder
        embedder = FakeEmbedder()
    else:
        embedder, reason = load_embedder()
        if embedder is None:
            print(reason)
            return 1

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "index.db"
        index = evalset.build(path, embedder)
        print(f"Model: {embedder.model_name}   min_similarity: {embedder.min_similarity}")
        print(f"{len(evalset.ITEMS)} items, {len(evalset.QUERIES)} queries, top {evalset.TOP_K}\n")
        print(f"{'search':<8} {'queries':<11} {'recall@5':>8} {'MRR':>6}   no-answer queries with results")
        for mode in ("exact", "meaning", "hybrid"):
            label = "keyword" if mode == "exact" else mode
            for kind in ("paraphrase", "exact"):
                r = evalset.evaluate(index, mode, (kind,))
                extra = f"   {r['none_with_results']} of 4" if kind == "paraphrase" else ""
                print(f"{label:<8} {kind:<11} {r['recall@5']:>8.2f} {r['mrr']:>6.2f}{extra}")
        high = evalset.highest_none_similarity(path, embedder)
        low = evalset.lowest_answer_similarity(path, embedder)
        print(f"\nhighest score of a no-answer query: {high:.3f}")
        print(f"lowest score of a paraphrase's right item: {low:.3f}")
        if high < low:
            print(f"min_similarity should sit between them, e.g. {(high + low) / 2:.2f}")
        else:
            print("The two overlap: no single min_similarity separates them on this set.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
