# S2-E Read-only stdio MCP connector: plan

## Files this story touches

- `code/backend/src/canvas_getter/ai_connector.py` — rewrite the placeholder into the real
  connector.
- `code/backend/src/canvas_getter/__main__.py` / `cli.py` — add nothing required; the entry point
  is a new `canvas-getter-mcp` console script, so no CLI subcommand is needed.
- `pyproject.toml` — add the `mcp` dependency and a `canvas-getter-mcp` console-script entry point.
- `code/backend/tests/test_s2_e_ai_connector.py` — new test file, one test per acceptance
  criterion.
- `features/my_own_ai_tool_reading_the_archive.feature` — reworded to the stdio-MCP design (the
  old note asked the team to do this before FR-09 was built).
- `docs/TraceabilityMatrix.md` — fill in the FR-09 row (Gherkin, Test, Spec).

Do not change other files except to wire your code in. `models.py` is unchanged.

## Design

`AiConnector(archive_dir)` holds the archive path. Each tool is a plain method returning plain
Python data (lists of dicts, strings), so every tool is testable without the MCP SDK. Reading the
archive reuses `canvas_getter.web.archive.read_course`, `canvas_getter.web.archive.course_folders`
and `canvas_getter.web.modules.parse_module_md`; search reuses
`canvas_getter.search_index.SearchIndex`.

Path safety: `_resolve(path)` rejects any `..` segment and any path that resolves outside the
archive (the same rule `canvas_getter.web.server._guard_path` uses), raising `ValueError`. Nothing
in the connector ever opens a file for writing or calls `CanvasConnection`.

`serve()` imports `mcp` lazily, builds an `mcp.server.Server` with its `on_list_tools` /
`on_call_tool` handlers (MCP SDK 2.x; 1.x's `@server.list_tools()` decorators are gone, issue
#129), and runs it over stdio (`mcp.server.stdio.stdio_server`). SDK 2.x no longer checks tool
arguments against the input schema, so `serve()` does it with `jsonschema` (a dependency of the
SDK) and returns errors as `is_error` results, as 1.x did. The import is inside `serve()` so importing the module, and
the whole test suite, does not need `mcp` installed.

## Steps

1. Rewrite `ai_connector.py`: the `_resolve` guard, then the read-only tool methods (eleven with `view_page` and `study_overview`), each
   reading the archive via the shared helpers.
2. Keep `search`, `read_document` and a renamed upcoming-work tool compatible with the old
   placeholder names where sensible; the eleven agreed tools are the contract.
3. Add `serve()` with the lazy MCP import and a `main()` for the `canvas-getter-mcp` entry point.
4. Add `mcp>=2,<3` to dependencies and the `canvas-getter-mcp` entry point in `pyproject.toml`.
5. Write `test_s2_e_ai_connector.py`: build a small archive on disk with a fake course, run
   every tool, assert results, assert the refusals, and assert the archive is unchanged after
   running all tools (hash the tree before and after).
   Then start the real server as a subprocess over stdio and drive it with JSON-RPC
   (`initialize`, `tools/list`, `tools/call`), so a broken `serve()` fails the suite (#129).
6. Fill the FR-09 row in the traceability matrix.

## Before you start

The story: turn the `AiConnector` placeholder into a real read-only stdio MCP server exposing
eleven tools that read the archive folder, refuse any path outside it, and never write. Proven by
`test_s2_e_ai_connector.py`.
