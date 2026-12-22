# S3-11 Web page easier to read and get around: requirements

**Covers:** NFR-05, FR-04, FR-05, FR-06

**User story.** As a student browsing my archive, I need the local page to be easier to read
and get around, so that I can find what I need quickly without knowing how the archive is laid
out on disk.

**Gherkin:** `features/browsing_the_archive_on_the_web_page.feature`.

**Scope chosen.** Everything the issue lists except "view in Canvas" links. The page reads only
what the archive already holds; the sync is not changed (see "Known limits").

## Acceptance criteria

### R1: Shared layout and look

- Every page has the same header: the app name (one constant, `APP_NAME`, so the rename in #76
  changes one line), links to Courses, Due next, Coverage and Search, and a search box.
- Every page below the course list has a breadcrumb: Courses > course > module > item, as far
  as it applies. The header marks the current section with `aria-current="page"`.
- The look comes from a stylesheet served by the page itself (`/<secret>/static/css/style.css`,
  behind the secret like every page): a spacing
  and type scale, one colour palette, light and dark mode from `prefers-color-scheme`, and a
  layout that works at phone width. No inline `<style>` (the CSP blocks it).
- Nothing is loaded from another site: no CDN fonts, stylesheets or scripts. The CSP stays
  `default-src 'self'`.
- A slow page change shows "Loading…": when a link to another page or a form is used and the
  next page takes more than a quarter of a second, a bar across the top says so, announced to
  screen readers (`role="status"`). It comes from the page's own `static/js/loading.js`, which
  only shows or hides an element in the layout, and it skips links that send a file (`/file/`,
  `/export/`), new tabs and modified clicks. Without JavaScript the pages work as before.
- When `canvas-getter-web` starts, it checks the archive's files in a background process, so the
  first course view or Coverage visit usually finds the answers ready, and no other page is slowed
  by the check. A failed check never stops the page.

### R2: Course list

- Each course shows its code, its number of items, and when it was last synced, in the
  computer's timezone. A course with nothing the sync rewrites says "unknown", not a made-up
  date.
- A course with items the last sync added shows "N new since last sync". Hidden folders (a name
  starting with ".") are not courses.

### R3: Course view

- Each item shows its type: Assignment, Page, Announcement, Discussion, File or Your submission.
- An assignment shows its due date in the computer's timezone, the way `due` shows it, or "No
  due date".
- A file a module lists but the archive does not have shows the status "not in the archive"
  and a reason. A PDF or Word file with no text copy shows "unreadable" and the reason the sync
  gave (checked again, read-only).
- A PDF or Word file links to both its original and its `.md` text copy, and the text copy is
  not listed as a second item.
- Modules are collapsible (`<details>`). A course with more than five modules starts with them
  collapsed.
- Items the last sync added carry a "New" tag.

### R4: Item view

- Shows the item's type, its due date (assignments), its posted date (discussions), and when
  Canvas Getter first saved it. Its breadcrumb names the module that lists it.
- A text copy links to its original. Opening an original through the item address sends the
  browser to the file address instead of showing binary as text.

### R5: Due next

- A page with the same list as the `due` command: assignments due after now, soonest first,
  with course and due date in the computer's timezone, each linking to the assignment.

### R6: Coverage

- A page with each course's saved items counted by type, its text copies and last sync, and a
  list of unreadable files and module files not in the archive, with reasons. It says plainly
  that files Canvas refused are not saved, so their reasons are only in the report printed after
  each sync.

### R7: Search

- The query's words are highlighted in each snippet (`<mark>`). Highlighting splits the plain
  snippet first and escapes every piece, so it never lets HTML through (S2-09).
- A snippet shows the words of the item, not its HTML: sync saves Canvas bodies as HTML, so the
  page takes out tags (and scripts, styles and comments, and a tag the snippet cut in half) and
  turns entities back into characters before highlighting (#101). Text that only looks like a
  tag, such as `x<y` or `List<String>`, stays. The archive is unchanged.
- Every title and snippet is escaped once: `Bob's notes` never shows as `Bob&#x27;s notes` (#101).
- Results can be filtered by course and by item type, and the page shows the number of results.
  An unknown filter value is ignored. A filter that removes every result says so.
- A file's result opens its text copy, or the original if it has none, never the binary as text.

### R8: Accessibility

- Real headings, landmarks (`header`, `nav`, `main`), a skip link, a visible focus outline, text
  contrast of at least 4.5:1 in both colour schemes, and a label on every form control. Checked
  by hand with a keyboard-only pass (Tab through every page).

## Send feedback

- Every page ends with a **Send feedback** link that opens an email to the address in `names.py`,
  with the version and the system filled in and nothing from the archive. The address is also
  shown as text, for a computer with no mail program set up. Canvas Getter sends nothing itself.

## Known limits (page only, by decision)

The sync does not save these, and this story does not change the sync:

- **Course name.** Only the code is on disk, so the page shows the code. The Gherkin's "name and
  code" is met for the code only.
- **Blocked, locked and failed files.** Canvas gave nothing, so nothing is on disk. The page can
  show such a file only when a module lists it ("not in the archive"), and it cannot say why;
  the reason is in the report printed after each sync.
- **The coverage report.** The page shows what the archive holds, not the report itself.
- **Last sync time and "new".** Worked out from the files: the sync rewrites every assignment,
  page, announcement, discussion and module file on each run, so the newest of them is when it
  last ran, and the oldest written within six hours of that is when it started. An item is new
  when its first-seen time (S2-01) is after that start.
- **View in Canvas.** No Canvas address is saved.

A later story can have the sync save a small summary per course; the page would then read it.

## Depends on / provides

- Depends on: the archive layout the sync writes (`sync.py`, `models.py` `to_text()` formats:
  the `Due:` and `Posted:` lines, `<name>.md` text copies), `index.db`'s `first_seen` table
  (S2-01, read-only), `CourseFile.check_still_readable` (S2-11) and `SearchIndex.search`.
- Provides: the shared header and layout for #77's page (connect, sync, erase) to build on.
  `archive.py` is unchanged, so the AI connector and the export read the archive as before.
