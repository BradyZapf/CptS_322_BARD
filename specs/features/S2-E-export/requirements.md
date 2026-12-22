# S2-E Export part of the archive: requirements

**Covers:** FR-08
**Issue:** #74. Backlog card PB-01 (`docs/ProjectManagement/SprintBacklog.md`).
**Gherkin:** `features/exporting_part_of_the_archive.feature`.

**User story.** As a student whose only AI tool is a browser chatbot, I want to export part of my
coursework as one Markdown document, so that I can paste it into a conversation.

## Depends on / provides

- **Reads** the archive on disk written by the sync (S2-01, S2-02): the per-course `assignments/`,
  `pages/`, `announcements/` and `modules/` `.md` files, through
  `canvas_getter.web.archive.read_course`.
- **Reads** the shared `CourseItem` contract (`models.py`): `to_text()`, `local_path`, the per-kind
  Canvas date (`due_date`, `posted_at`, `updated_at`), and `Module.items` for the assignment
  shortcut. No change to `models.py`.
- **Provides** `canvas_getter.exporter.Exporter` (used by the web page today; a CLI
  `canvas-getter export` can reuse it later) and the web export routes under `/<secret>/export/`.
- **Seam for #73** (classmates' anonymised discussion replies): `Exporter.include_classmate_replies`,
  off by default. #73 wires its reply items in without changing this module's shape.

## S2-E-1 Backend: one document from a selection

### Acceptance criteria

- `Exporter.export(items)` returns one Markdown document holding every item's text.
- Each item is a section: a metadata header (type, the Canvas date Canvas Getter recorded, and a
  link to the local copy) followed by the item's own `to_text()` (which leads with its `# Title`).
- An item with no Canvas date (a module) omits the date rather than inventing one.
- The size is known before copying: `Exporter.item_size(item)` and `Selection.total_size`.
- `Exporter.whole_course(course)` returns every archived item, in order (the "whole course"
  option).
- Exporting nothing returns an empty document, not an error.

## S2-E-2 Backend: a selection larger than the limit

### Acceptance criteria

- `export()` raises `SelectionTooLarge` when the document is over the limit; the message names the
  size and the limit and offers to narrow or split.
- `export_parts(items)` splits an over-limit selection into numbered parts (`# Part N of M`), each
  within the limit, keeping items whole and in order.
- A single item larger than the limit is still returned as its own part, not dropped.
- `export_parts()` returns one part when the selection fits.

## S2-E-3 Backend: the assignment shortcut

### Acceptance criteria

- `Exporter.for_assignment(course, assignment)` pre-fills a selection: the assignment first, then
  pages in the same module (nearest the due date first), then announcements whose body mentions the
  assignment title.
- A module entry is matched to the assignment by id, never by title.
- Pages outside the assignment's module are not included.

## S2-E-4 Web page: the export UI

### Acceptance criteria

- The course page links to an export page for that course.
- The export page lists the course's exportable items, each with its size, and shows a running
  total against the paste limit.
- Copy and Download .md buttons. Download returns the document as an attachment
  (`Content-Disposition: attachment`); Copy fetches the document for the clipboard.
- Nothing ticked exports the whole course.
- The page obeys the same security model as the rest of the web page: the per-session secret, a
  Content-Security-Policy, `nosniff`, and write methods refused. The client script is served from
  the same origin (so the CSP allows it), never inline.
- A `../` in a selected item is ignored; the document route never serves anything outside the
  course.
- The page reads only the archive folder; no Canvas, no network.
