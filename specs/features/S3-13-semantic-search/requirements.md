# S3-13 Semantic search: search by meaning: requirements

**Covers:** FR-11 (new: search by meaning), FR-06, FR-09, NFR-02, NFR-04, NFR-07

**User story.** As a student, I need to search my archive by meaning, not only by exact words,
so that a search like "when is the midterm" finds "Exam 1 is on Oct 12" even though no word
matches.

**Issue:** #80 (absorbs #81 to #86). **Gherkin:** `features/searching_by_meaning.feature` (new).

**Depends on:** S1-04 / S2-08 (the FTS5 index in `index.db`, `item_key()`), S2-10 and S3-12 (the
.md copies and OCR text, which reach the index through `SearchIndex.add_item()`), S2-09 (escaping
on the web page), #75 (MCP `search` tool), S1-05 / S2-14 (erase). **Provides:** a vector index
inside `index.db`, hybrid search behind the existing `SearchIndex.search()`, and
`Passage.match` (new field with a default) saying how each result matched.

## Team decisions (approved, AGENTS.md sections 3 and 4)

1. **Model and runtime:** `BAAI/bge-small-en-v1.5` (384 numbers per passage, about 67 MB),
   run with `fastembed` on ONNX Runtime. No PyTorch.
2. **Store:** the vectors live in `index.db`, in three plain tables next to the FTS5 table. No
   vector database, no `sqlite-vec`: one student's archive is small enough to compare against
   every passage (NumPy when it is installed, plain Python otherwise).
3. **Dependencies:** ~~an optional extra, `pip install .[semantic]`~~. **#132 (Ryan, 2026-12-20,
   approved the dependency):** `fastembed` (which brings ONNX Runtime and NumPy) is a main
   dependency and the installer bundles it: search by meaning is always included and always
   on, with no setting. Without fastembed or its model (a broken install, or before the model
   is downloaded), Canvas Getter still works, keyword only, and says why.
4. **Mission rule 4:** an embedding model turns text into numbers; it does not generate text,
   and search still returns real passages. `mission.md` rule 4 says so.
5. **Rules 2 and 6:** the model runs on the user's computer. It is downloaded once into
   `~/.canvas-getter/models` (`CANVAS_GETTER_MODEL_DIR` to change it), never during a sync or a
   search: by the web page's first-time setup, in the background, right after connecting (#132,
   S3-10 R6), or by `canvas-getter semantic download`. Embedding never calls a network service.
6. **Roadmap:** search by meaning moves out of the Icebox.

## S3-13a Choose the model and store (spike)

- The model, runtime, store, install size and how the model is downloaded are written in
  `docs/Reports/02_Design.md` and `notes.md`
- `pyproject.toml` has `fastembed` as a main dependency (#132; it was the `[semantic]` extra)
- `mission.md` rule 4 and `roadmap.md` are updated

## S3-13b Split the archive into passages

- Input: the text of every item in the index (assignments, pages, announcements, discussions,
  modules, the .md copies of PDF and Word files, OCR text), exactly as `SearchIndex.add_item()`
  stored it
- Split on headings and blank lines, with a size limit (`MAX_PASSAGE_CHARS`), and never in the
  middle of a sentence unless one sentence alone is longer than the limit
- Neighbouring passages of one block overlap by one sentence
- A heading stays with the text under it: every passage of a section starts with its heading,
  and a heading is never a passage on its own
- A short item is one passage; no passage is empty or only spaces
- Running the splitter twice on the same text gives the same passages
- Each passage keeps its course, item key (`item_key()`), item type, title, file path and
  position, so a result links straight to its source

## S3-13c Build and update the vector index during sync

- After the courses are saved, the sync embeds the passages of every new or changed item. An
  item whose text has not changed is not embedded again
- A changed item is re-embedded and its old vectors are removed
- Vectors of an item that is no longer in the keyword index are removed (no orphan vectors)
- The index records which model built it. A different model rebuilds the whole index
  instead of mixing vectors
- `canvas-getter semantic rebuild` rebuilds the vector index from the archive
- Without fastembed or the model, the sync works as before, and its report ends with one line
  saying search by meaning is off and how to fix it (#132: the model comes from the Setup page,
  which downloads it after connecting and retries on request, or
  `canvas-getter semantic download`)
- #132: there is no setting to turn search by meaning off; a sync embeds whenever the model is
  there
- With the model, the report says how many items were embedded
- The live sync progress shows the embedding step
- If embedding fails partway, the sync still finishes, keeps what it already saved, and the
  report says search by meaning was not updated and why
- Erase removes the vector index (it is inside `index.db`, inside the archive)

## S3-13d Hybrid search: keyword plus meaning

- `SearchIndex.search(query, limit, mode)`: `mode` is `"hybrid"` (the default), `"exact"`
  (keyword only, today's results) or `"meaning"` (meaning only)
- Hybrid search merges the keyword ranking and the meaning ranking with reciprocal rank fusion
  (k = 60). Items whose text contains the whole query, as typed, are placed first
- Search by meaning returns only passages at least `min_similarity` close to the query, so a
  question the archive cannot answer still gets no results, never unrelated padding
- Results keep the `Passage` shape (course, item, snippet, link). A meaning-only match's
  snippet is the real passage text, shortened at a word. Nothing is generated (rule 4)
- `Passage.match` says how a result matched: `exact words`, `similar meaning`, or
  `exact words + meaning`
- The query is embedded on the user's computer. Canvas Getter sends it nowhere
- With no model or no vector index, hybrid search falls back to keyword search, and
  `SearchIndex.meaning_off_reason()` gives the one-line reason the CLI and web page show
- Odd queries (empty, a lone quote, `AND`, SQL-injection text) behave as S2-08 and S2-09
  require, in every mode
- `canvas-getter search` is hybrid by default, with `--exact` and `--meaning`
- NFR-04: a hybrid search over 5,000 passages answers in under one second

## S3-13e The web page and the MCP connector

- The web page's search box uses hybrid search, with an "Exact words only" checkbox
- Each result shows how it matched (exact words / similar meaning); snippets stay escaped
- When search by meaning is off, the page says so in one line under the results
- The MCP `search` tool uses hybrid search and takes an optional `exact` flag; each result
  has a `match` field. Still read-only, still real passages
- Export (#74) builds documents from selected items, not from search results, so it needs no
  change (noted in `notes.md`)

## S3-13f Evaluation set

- A hand-written evaluation archive (no real coursework): 30 items across three made-up
  courses and 30 queries with the items they should find, including paraphrases, exact-term
  queries and queries that should find nothing
- `scripts/eval_search.py` prints recall@5 and MRR for keyword, meaning and hybrid search,
  and the highest similarity any "should find nothing" query reached
- With the real model: hybrid beats keyword-only on the paraphrase queries and is at least as
  good on the exact-term queries; a test fails if hybrid recall@5 drops below the floor
  (`HYBRID_RECALL_FLOOR`)
- The results for the chosen model are recorded in `docs/Reports/03_TestPlan.md`

## Rules (from the mission)

- No AI generation: search returns real passages only (rule 4)
- Canvas Getter sends nothing anywhere; no network call during a sync or a search, except the sync's own calls to Canvas (rules 2 and 6)
- Tests use a hand-written fake embedder; no test downloads a model unless it is marked
  `real_model` (rule 7, and fast CI)
