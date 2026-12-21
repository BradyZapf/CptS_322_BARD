# S3-13 Semantic search: search by meaning: plan

All paths are under `code/backend/` unless they start with `code/frontend/`, `docs/`, `specs/`,
`features/`, `scripts/` or `.github/`.

## Files

| File | Change |
|---|---|
| `src/canvas_getter/semantic.py` (new) | passages (`split_text`, `split_item`, `Chunk`), the `Embedder` protocol, `FastEmbedder`, `load_embedder()` (never downloads), `download_model()`, `VectorIndex` (`update`, `search`) |
| `src/canvas_getter/search_index.py` | `search(query, limit, mode)`: `hybrid` / `exact` / `meaning`, reciprocal rank fusion, exact phrase first, `meaning_off_reason()`. The keyword search is unchanged (`_keyword`) |
| `src/canvas_getter/models.py` | `Passage.match` and `Passage.key`, both with defaults (allowed, AGENTS.md section 3) |
| `src/canvas_getter/sync.py` | one new last step, `_update_meaning_index()`, after the courses loop; `embedder` parameter for tests |
| `src/canvas_getter/sync_report.py` | `meaning_note`, printed as the summary's last line |
| `src/canvas_getter/cli.py` | `canvas-getter search --exact / --meaning`, `canvas-getter semantic download / rebuild / status` |
| `src/canvas_getter/ai_connector.py` | MCP `search` is hybrid, takes `exact`, returns `match`; `embedder` parameter for tests |
| `code/backend/src/canvas_getter/web/server.py` | "Exact words only" checkbox, match label, the off note; `embedder` parameter for tests |
| `tests/test_s3_13_semantic_search.py` (new) | every check in `validation.md` |
| `tests/fakes.py` | `FakeEmbedder`: hand-written concepts, counts what it embeds, can be told to fail |
| `tests/search_eval_set.py` (new) | the evaluation archive and queries, and the metrics |
| `tests/conftest.py` | every test but `real_model` ones sees an empty model folder |
| `scripts/eval_search.py` (new) | prints recall@5 and MRR for keyword, meaning and hybrid |
| `pyproject.toml` | `fastembed` (a main dependency since #132; was the `[semantic]` extra), `real_model` marker left out of a plain run |
| `.github/workflows/ci.yml` | `semantic` job: install Canvas Getter, `canvas-getter semantic download`, `pytest -m real_model`, the script |
| `features/searching_by_meaning.feature` (new) | the behaviour, FR-11 |
| `docs/TraceabilityMatrix.md`, `docs/Reports/02_Design.md`, `docs/Reports/03_TestPlan.md` | FR-11 row, design decision, TC-12 |
| `specs/constitution/mission.md`, `roadmap.md`, `tech-stack.md` | rule 4 reading, out of the Icebox, the stack row |

## How the pieces fit

```
sync()  ... courses saved, keyword index updated (add_item), as before
        -> _update_meaning_index()          S3-13c, new last step
             load_embedder()                from disk only; None -> report says how to turn it on
             VectorIndex.update(embedder)   reads the docs table, embeds new/changed items,
                                            removes gone ones, rebuilds on a model change

SearchIndex.search(q, mode="hybrid")
        -> _keyword(q)                      FTS5, unchanged
        -> VectorIndex.search(embedder, q)  closest passage per item, above min_similarity
        -> _fuse()                          RRF k=60; items holding the query as typed first
```

The vector index reads the keyword index's own `docs` table, so the passages are built from
exactly the text search already has (the .md copies, OCR text, discussion replies), and nothing
in the sync's per-item code changes.

## Diagrams

`docs/design/class.png` gains `VectorIndex` (in `index.db`, beside `SearchIndex`, which uses it)
and the `Embedder` interface. `docs/design/sequence.png` gains one step after the course loop,
`updateVectors()`. The PNGs are drawn outside the repo, so they are redrawn in the same PR by
whoever holds the source.
