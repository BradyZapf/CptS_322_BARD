# S3-13 notes (for the next session)

## Done

All six tasks of #80 on `feature/S3-13-semantic-search`: passages, the vector index in the sync,
hybrid search, the CLI, the web page, the MCP tool, the evaluation set and script, the CI job.
Every check in `validation.md` has a test; the full suite passes with and without the
`[semantic]` extra installed.

## Next

1. **Real model results** (CI `semantic` job on PR #113): hybrid recall@5 0.89 on paraphrases
   (keyword 0.00), 1.00 on exact terms, no results for any no-answer query. Recorded in
   `docs/Reports/03_TestPlan.md` (TC-12).
2. **Choose `MIN_SIMILARITY`** for `bge-small-en-v1.5`. It is 0.62 now. On the evaluation set,
   no-answer queries reach 0.574 and the weakest right answer is 0.601. 0.59 would find those
   last two paraphrases but leaves a thin margin against unrelated passages on a real archive.
   This is a tuning number and the story owner's call.
3. **Try it on a real archive** (read-only, throwaway `CANVAS_GETTER_HOME`, see AGENTS.md section
   4): the first `canvas-getter sync` embeds everything, so note how long it takes.
4. **Redraw the diagrams**: `VectorIndex` and `Embedder` on the class diagram, `updateVectors()`
   after the course loop on the sequence diagram.

## Decisions made inside the story

- Vectors live in `index.db` (three plain tables), so erase and rebuild need nothing new.
- The vector index is built from the keyword index's `docs` table, not from the sync's items, so
  .md copies, OCR text and discussion replies are covered with no change to the per-item code.
- Items holding the query as typed come first in hybrid results, so an exact phrase is never
  outranked by fusion.
- The model lives in `~/.canvas-getter/models` (`CANVAS_GETTER_MODEL_DIR`), not in the archive: it
  is not coursework. Erase does not remove it.
- Export (#74) builds a document from chosen items, not from search results, so it needed no
  change.

## Surprises

- The web page escapes snippets before Jinja2 escapes them again (#101). Meaning snippets follow
  the same path, so they show the same way until #101 is fixed.
- fastembed's `TextEmbedding` takes `local_files_only=True`; without it, a missing model is
  downloaded silently. A test checks the flag is passed.
