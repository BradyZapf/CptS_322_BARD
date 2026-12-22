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
- Files that are not PDF, Word or one of the types below (images are S3-12) are left alone and get no .md
- PowerPoint (.pptx, .pptm, .ppsx), Excel (.xlsx, .xlsm), HTML, notebooks (.ipynb), plain text and code files get the same .md copy, without OCR and with the standard library only (`canvas_getter.file_text`). Slides are in presentation order, each under `[slide N]`, with tables and speaker notes ("Notes:"); each sheet is under `[sheet Name]`; HTML gives visible text only; notebooks give no images. A very long file or sheet is cut and the copy says so
- #136: with OCR on, the writing in PowerPoint and Word pictures is added to that copy (S3-12, "picking what to read"), including a picture-only deck remembered as unreadable. With OCR off the copy is as above
- A student's own `.md` or `.txt` file is never overwritten: its copy is `<name>.md` like any other
- Files are from the internet: unpacked size and member count are limited, XML with a DTD or entities is refused, and zip members are never written to disk. A damaged or password-protected file gets a plain reason
- Files of these types saved by an older version get their text on the next sync without being downloaded again, also in a past-term course that is already stored
- A file of a type that is not read (old .doc, .ppt and .xls, zip, audio, video and others) is not a problem: the sync report and the Coverage page list it by type with the reason, as information
- A search hit in slides or a sheet names the slide or sheet when it can
- When a re-upload keeps an earlier copy (`(earlier <date>)`, from the re-upload work), its .md copy is kept too, under the earlier copy's name, so search still finds what the old version said; a test syncs, changes the file, syncs again and finds a phrase that is only in the old version

## S2-11 Mark scanned and locked PDFs as unreadable

### Acceptance criteria

- A PDF with no text, such as a scan, gets the status unreadable and a reason such as "no text found, probably a scan"
- A PDF locked with a password Canvas Getter does not have gets the status unreadable and a reason that says it is locked; a PDF that opens with an empty password is read normally
- A damaged file gets the status unreadable and does not stop the sync
- For every unreadable file the original is kept and no .md is written
- Unreadable files are listed in the report with their reason (S2-A)
- On a later sync, an unchanged file keeps its status: a file that was unreadable is still reported as unreadable with its reason. Canvas Getter re-checks the saved original on disk and does not download it again. PDF, Word and the types above are re-checked, so an image is never marked unreadable (for the types above, a file found unreadable is remembered and not opened again until it changes); a test runs two syncs and includes an image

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

## #148 and #149 Course grade, comments and rubric scores

### Acceptance criteria

- Each course has `grades.md` and `grades.json`: the current and final grade Canvas shows, the assignment groups with weights and drop rules, the grading scheme if readable, and every assignment. Nothing is calculated or predicted, and the file says that final counts ungraded work as zero
- A total the instructor hides is "hidden by the instructor", never 0; a course without weights says so
- Each assignment's .md names its group and has its comments and rubric under `## Grade and feedback (private)`, so search finds them
- The student's own and the course staff's comments are saved with date and role. On group and peer-review work only the student, a listed teacher or the grader; others are counted, not saved. Comment files are listed by name
- Work not handed in through Canvas (`none`, `on_paper`, `external_tool`, `not_graded`) is never "missing"
- GET only, the student's own data only, and no request per assignment. A sync never asks for a single assignment (Canvas would mark it viewed) and never asks for `read_status`
- A refused or failed grade read is said in words, keeps what was saved before, and never stops or noticeably slows a sync
- A past course finished before this version gets its grades once, without downloading files again
- Exports leave out scores, groups, comments and rubrics. `grades.md` is not a coursework item

### grades.json, version 1

Top level: `version`, `saved_at`, `note`, `course` {`id`, `code`, `name`, `term`}, `overall` {`status`, `text`, `current_score`, `current_grade`, `final_score`, `final_grade`}, `weighted` (true, false, or null when Canvas did not say), `grading_scheme` ({`title`, `levels`: [{`name`, `value`}]} or null), `grading_scheme_note`, `groups`, `assignments`, `notes` (sentences).

- `overall.status`: `shown`, `hidden`, `none` (no grade yet), `not_given`, `not_student`
- `groups[]`: `id`, `name`, `weight` (null in an unweighted course), `drop_lowest`, `drop_highest`, `never_drop` (assignment ids)
- `assignments[]`: `id`, `title`, `path` (its .md, from the archive root), `group`, `group_id`, `points_possible`, `score`, `grade`, `percent` (null without a score or with 0 points), `due_date`, `graded_date`, `status` (`graded`, `not graded`, `missing`, `excused`, `hidden`), `late`, `omit_from_final_grade`, `collected_elsewhere`, `submission_types`, `has_comments`, `has_rubric`, `comments`, `comments_left_out`, `rubric`
- `comments[]`: `author_role` (`you`, `instructor`, `course staff`), `author_name`, `date`, `text`, `attachments` (names), `audio_or_video`
- `rubric[]`: `criterion`, `details`, `points_possible`, `points` (null when not scored), `rating`, `comment`

A field that changes meaning or goes away raises `version`.

**Known limits.** Not tried against a real course. A past course gets its grades once. A TA who is neither listed as a teacher nor the grader is left out on group and peer work.
