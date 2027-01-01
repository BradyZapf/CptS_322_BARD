# S2-E Read-only stdio MCP connector: validation

Done means all of these are true. The pull request template has the checklist to tick.

- `pytest code/backend/tests/test_s2_e_ai_connector.py` passes: no skips left for S2-E
- `pytest` (everything) still passes
- `ruff check .` is clean
- `python scripts/check_traceability.py` passes (FR-09 row filled in)
- Every acceptance criterion in requirements.md has a test:
  - each of the nine tools returns correct data
  - `read_document` refuses a path outside the archive (plain `..`, encoded `..`, absolute,
    symlink) and returns no content
  - every tool run leaves the archive byte-for-byte unchanged, and no file is opened for writing
  - the connector never imports or calls `CanvasConnection`
  - `search` matches `SearchIndex.search`, empty when nothing matches
  - `list_assignments` with `due_within_days` returns only assignments due within the window,
    soonest first
  - `archive_status` says "unknown" rather than "zero" for what disk cannot prove
  - the tool methods run with `mcp` not installed; `serve()` imports it lazily
  - the real server, started over stdio, lists all nine tools and returns real data from a
    tool call (end to end, #129)
- Pull request reviewed by one teammate, linked to the issue (`Closes #75`), then merged
- AI use, if any, written in the pull request
