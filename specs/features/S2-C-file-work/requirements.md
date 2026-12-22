# S2-C File work: requirements

**Covers:** FR-03, FR-04, FR-06

**User story.** As a student, I want to search inside my downloaded PDFs and Word files and to keep my own handed-in work, so that my archive is complete.

**Gherkin:** `features/files_linked_inside_a_course.feature`, `features/searching_in_plain_language.feature`, `features/coverage_report.feature`

Items: S2-10 to S2-12, see `docs/ProjectManagement/SprintBacklog.md`. This part uses the shared format from S2-A (a status and a reason on every file).

## S2-10 Text from PDF and Word files

### Acceptance criteria

- A PDF with text and a Word (.docx) file each get a .md copy in the same folder as the original
- The .md copy is named after the whole original name plus `.md`, so `report.pdf` and `report.docx` cannot collide
- The original is kept
- The text is stored on the `CourseFile` and added to the search index, so a phrase that exists only inside the file is found by search
- `CourseFile.extract_text()` no longer raises `NotImplementedError`, and uses `pypdf` and `python-docx`; its signature is already in `models.py`, so only the body is written and `models.py` needs no other change
- A second sync does not rewrite the .md of a file that has not changed (NFR-03)
- Files that are not PDF or Word are left alone and get no .md
- When a re-upload keeps an earlier copy (`(earlier <date>)`, from the re-upload work), its .md copy is kept too, under the earlier copy's name, so search still finds what the old version said; a test syncs, changes the file, syncs again and finds a phrase that is only in the old version

## S2-11 Mark scanned and locked PDFs as unreadable

### Acceptance criteria

- A PDF with no text, such as a scan, gets the status unreadable and a reason such as "no text found, probably a scan"
- A PDF locked with a password Canvas Getter does not have gets the status unreadable and a reason that says it is locked; a PDF that opens with an empty password is read normally
- A damaged file gets the status unreadable and does not stop the sync
- For every unreadable file the original is kept and no .md is written
- Unreadable files are listed in the report with their reason (S2-A)
- On a later sync, an unchanged file keeps its status: a file that was unreadable is still reported as unreadable with its reason. Canvas Getter re-checks the saved original on disk and does not download it again. Only PDF and Word files are re-checked, so an image is never marked unreadable; a test runs two syncs and includes an image

## S2-12 Download the user's own submission files

### Acceptance criteria

- Canvas is asked through `CanvasConnection`, the only class that talks to Canvas
- The files attached to the user's own submission are saved in the course folder, named so it is clear which assignment they belong to, and listed in `Submission.attachments` (added to `models.py` in #34, so this item does not change `models.py`)
- Only the user's own submission is requested, never another student's, and a test fails if any other request is made
- An assignment with no submission saves nothing and is not an error
- A file that cannot be saved gets a status and a reason
- The test fake (`tests/fakes.py`) covers a submission with a file and one without

## #146 Save the student's scores with each assignment

### Acceptance criteria

- A graded assignment's .md has a `Score:` line under `Points:`, including work with no Canvas submission (an in-person exam)
- A letter or complete/incomplete grade is kept as well as the number
- Not graded yet, or graded with the score still hidden, is said in words and never written as 0; no line is written when Canvas says nothing about a submission
- Excused, missing and late are kept when Canvas says so
- A score posted or changed after the assignment was saved arrives on the next sync, even if nothing else changed, and unchanged files are not downloaded again (NFR-03)
- The scores come with the assignment list BARD already reads: no extra requests, and only the user's own submission
- `bard due`, the export and archives synced before this change still work

**Known limit.** A finished past-term course is downloaded once (S3-14), so a score posted after that download is not picked up.
