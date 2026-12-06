# S3-13 notes (for the next session)

## Done

All six tasks of #80 on `feature/S3-13-semantic-search`: passages, the vector index in the sync,
hybrid search, the CLI, the web page, the MCP tool, the evaluation set and script, the CI job.
Every check in `validation.md` has a test; the full suite passes with and without the
`[semantic]` extra installed.

## Next

1. **Run the real model once** (it could not be downloaded where this was built):
   `pip install -e .[dev,semantic]`, `bard semantic download`, then
   `python scripts/eval_search.py` and `pytest -m real_model --no-cov`. Record the numbers in
   `docs/Reports/03_TestPlan.md` (TC-12).
2. **Check `MIN_SIMILARITY`** for `bge-small-en-v1.5` (0.62 in `semantic.py`). The script prints
   the highest score of a no-answer query and the lowest score of a right answer; the floor must
   sit between them. If it does not, change the number (a tuning number: the story owner's call).
3. **Try it on a real archive** (read-only, throwaway `BARD_HOME`, see AGENTS.md section 4): the
   first `bard sync` embeds everything, so note how long it takes.
4. **Redraw the diagrams**: `VectorIndex` and `Embedder` on the class diagram, `updateVectors()`
   after the course loop on the sequence diagram.

## Decisions made inside the story

- Vectors live in `index.db` (three plain tables), so erase and rebuild need nothing new.
- The vector index is built from the keyword index's `docs` table, not from the sync's items, so
  .md copies, OCR text and discussion replies are covered with no change to the per-item code.
- Items holding the query as typed come first in hybrid results, so an exact phrase is never
  outranked by fusion.
- The model lives in `~/.bard/models` (`BARD_MODEL_DIR`), not in the archive: it is not
  coursework. Erase does not remove it.
- Export (#74) builds a document from chosen items, not from search results, so it needed no
  change.

## Surprises

- The web page escapes snippets before Jinja2 escapes them again (#101). Meaning snippets follow
  the same path, so they show the same way until #101 is fixed.
- fastembed's `TextEmbedding` takes `local_files_only=True`; without it, a missing model is
  downloaded silently. A test checks the flag is passed.
