# S2-E Export part of the archive: plan

Builds the exporter (`code/backend/src/canvas_getter/exporter.py`, a stub until now) and the web export UI,
to satisfy `features/exporting_part_of_the_archive.feature` and the agreed scope on issue #74.

## Stories

S2-E-1..3 -- the backend `Exporter`: render an item as a Markdown section, assemble one document
or numbered parts, report sizes, and pre-fill a selection from an assignment.

S2-E-4 -- the web page: an export builder per course, with a running size total and Copy/Download.

## Done when

See `validation.md`. Proved by `pytest code/backend/tests/test_s2_e_export.py`.

## Files changed in this pull request

| File | Change |
|---|---|
| `code/backend/src/canvas_getter/exporter.py` | Implemented (was a stub): `Exporter.render_item/item_size/selection/export/export_parts/whole_course/for_assignment`; `Selection`, `SelectionItem`; `SelectionTooLarge` carries size and limit; `include_classmate_replies` seam for #73 |
| `code/backend/src/canvas_getter/web/export.py` | New -- reads a course's `.md` files back into `CourseItem` objects and drives the `Exporter`: `course_items`, `selected_items`, `build_document` |
| `code/backend/src/canvas_getter/web/server.py` | Added routes `GET /<secret>/export/course/<code>`, `.../document` (`?download=1`), `GET /<secret>/export.js`; an export link on the course view; export CSS; the export page template and client script |
| `code/backend/tests/test_s2_e_export.py` | New -- 40 backend + 18 web tests |
| `docs/TraceabilityMatrix.md` | Filled the FR-08 row's Gherkin/Test/Spec columns and added an S2-E web-UI row |

## Design decisions made alone

- **No `models.py` change.** The exporter works entirely off the existing `CourseItem` contract
  (`to_text()`, `local_path`, the per-kind date). Nothing in the shared contract is touched.
- **The item's title comes from its own `to_text()`** (which already starts with `# Title`); the
  export header adds only type, date and link, so the title is not duplicated.
- **The link is the local path**, not a Canvas URL. Canvas Getter stores no Canvas URL on an item, and
  mission rule 8 (honest reporting) says not to invent one. The archive is local, so a local path
  is the truthful "link".
- **Files and modules are left out of the default document.** A file's readable text already lives
  in a `.md` the sync wrote (searched and shown elsewhere); a module is a table of contents, not
  content. The student adds a file from the browse view if they want its text.
- **Over-limit splits rather than refuses** in the web path (`export_parts`); `export()` keeps the
  strict single-document contract and raises, for a caller that wants one document or nothing.
- **The client script is a served file, not inline**, because the page's CSP is
  `default-src 'self'`: inline script is blocked, a same-origin `/export.js` is not. Copy uses
  `navigator.clipboard`; Download is a plain link to the document route, so it works with no script.
- **#73 (classmates' replies) is a constructor flag only.** It is off by default and, with no reply
  items in the archive yet, changes nothing. When #73 lands it supplies the items and flips the
  flag; this module's shape does not change.
- **The assignment shortcut guesses conservatively** (same-module pages + title-matching
  announcements), per the research note (`drafts/canvas-getter-elicit/74-research.md`): those are the layers
  past sessions actually used. Worksheets/handouts are files, whose role Canvas Getter cannot tell apart
  without reading, so they are added by hand rather than guessed.

## What I want the reviewer to decide

- Is the local path the right "link" in each item header, or should the export carry the Canvas
  web URL (which would mean storing it on `CourseItem` in a separate `models.py` change)?
- Should there be a `canvas-getter export` CLI subcommand reusing `Exporter`, or is the web page enough for
  this story?
- Should the assignment shortcut also pull in course files that the module lists (e.g. a worksheet
  explicitly placed in the module), rather than leaving all files to manual add?
