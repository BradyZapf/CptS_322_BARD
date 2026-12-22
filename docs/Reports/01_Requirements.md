# Requirements

## 1. Overview

Canvas Getter downloads a student's Canvas coursework to a folder on their own computer. The student can then browse it, search it, see what is due, export part of it, or let their own AI tool read it.

It only reads from Canvas. It is an archive and search tool, not an AI or a chatbot. The [mission](../../specs/constitution/mission.md) has the full rules.

The wording below comes from the behaviour specs in [`features/`](../../features), the story specs and the mission. The [traceability matrix](../TraceabilityMatrix.md) links every requirement to its tests.

## 2. Who it is for

Students. Instructors are out of scope for now.

| User | How they use Canvas Getter |
|------|----------------------------|
| Student with no AI tool | The local web page: browse and search |
| Student with a coding agent | The agent reads the archive folder, or runs `canvas-getter search` |
| Student with a desktop AI app | The AI connector (stdio MCP) |
| Student with only a browser chatbot | Exports a selection as one document and pastes it |

## 3. Functional Requirements

| ID | Name | What the student wants | Met in |
|----|------|------------------------|--------|
| FR-01 | [Connecting a Canvas account](../../features/connecting_a_canvas_account.feature) | To connect my Canvas account once, so that I do not have to configure it again | [S1-01](../../specs/features/S1-01-connect/requirements.md), [S2-13, S2-17](../../specs/features/S2-D-errors-erase-guide-fake/requirements.md), [S3-10](../../specs/features/S3-10-move-off-cli/requirements.md) |
| FR-02 | [Complete download of a course](../../features/complete_download_of_a_course.feature) | Everything from my courses downloaded in one pass, so that my local copy is the whole course and not just the parts that were easy to get | [S1-00](../../specs/features/S1-00-skeleton/requirements.md), [S1-02a](../../specs/features/S1-02a-canvas-plumbing/requirements.md), [S1-02b](../../specs/features/S1-02b-course-contents/requirements.md), [S2-01, S2-02](../../specs/features/S2-A-sync-and-coverage/requirements.md), [S3-14](../../specs/features/S3-14-setup/requirements.md) |
| FR-03 | [Files linked inside a course](../../features/files_linked_inside_a_course.feature) | The files linked inside my course collected as well, so that my archive is not limited to whatever a single list happens to show | [S1-02a](../../specs/features/S1-02a-canvas-plumbing/requirements.md), [S1-02b](../../specs/features/S1-02b-course-contents/requirements.md), [S2-12](../../specs/features/S2-C-file-work/requirements.md), [S73](../../specs/features/S73-discussions/requirements.md) |
| FR-04 | [Coverage report](../../features/coverage_report.feature) | To be told what could not be downloaded and why, so that I know when to go and look in Canvas myself | [S1-00](../../specs/features/S1-00-skeleton/requirements.md), [S2-03, S2-04](../../specs/features/S2-A-sync-and-coverage/requirements.md), [S2-11](../../specs/features/S2-C-file-work/requirements.md) |
| FR-05 | [Deadlines in my own timezone](../../features/deadlines_in_my_own_timezone.feature) | Deadlines shown in my own timezone, so that I do not miss work that appears to be due the following day | [S1-03](../../specs/features/S1-03-upcoming-work/requirements.md) |
| FR-06 | [Searching in plain language](../../features/searching_in_plain_language.feature) | To search my coursework in plain language and see the passage that answers me, so that I do not have to remember which file it was in | [S1-04](../../specs/features/S1-04-search/requirements.md), [S2-10](../../specs/features/S2-C-file-work/requirements.md), [S3-12](../../specs/features/S3-12-ocr/requirements.md) |
| FR-07 | [What is due next](../../features/what_is_due_next.feature) | One list of upcoming graded work across all my courses, so that I can see what is next without opening each course | [S1-03](../../specs/features/S1-03-upcoming-work/requirements.md) |
| FR-08 | [Exporting part of the archive](../../features/exporting_part_of_the_archive.feature) | To export part of my coursework as one document, so that I can paste it into a conversation | [S2-E export](../../specs/features/S2-E-export/requirements.md) |
| FR-09 | [My own AI tool reading the archive](../../features/my_own_ai_tool_reading_the_archive.feature) | My own AI tool to read my archive directly over a pipe, so that I do not have to paste anything myself | [S2-E connector](../../specs/features/S2-E-ai-connector/requirements.md), [S2-15](../../specs/features/S2-D-errors-erase-guide-fake/requirements.md) |
| FR-10 | [Erasing everything](../../features/erasing_everything.feature) | To erase everything Canvas Getter has stored, so that nothing of mine is left on the machine | [S1-05](../../specs/features/S1-05-erase/requirements.md), [S2-14](../../specs/features/S2-D-errors-erase-guide-fake/requirements.md) |
| FR-11 | [Searching by meaning](../../features/searching_by_meaning.feature) | To search my archive by meaning, not only by exact words, so that a question finds the passage that answers it even when no word matches | [S3-13](../../specs/features/S3-13-semantic-search/requirements.md) |

Known limits:

- **FR-03:** when an instructor replaces a file, the next sync overwrites the old copy. Earlier versions are not kept.
- **FR-06:** reading scanned files (OCR) is optional and off by default. The installed app does not include it.
- **FR-08:** export works from the web page only. It covers assignments, pages and announcements, not files, modules or discussions.
- **FR-09:** the connector and the `canvas-getter` command come with the Python version, not the installed app. An AI tool can still read the folder directly.
- **FR-10:** erase removes the archive folder, the saved token and settings, the last-sync record and the saved folder choice. It does not remove the downloaded models or the web page's saved address. It does not cancel the token in Canvas, so it reminds the student to do that.

## 4. Non-Functional Requirements

| ID | Requirement | Met in | How it is checked |
|----|-------------|--------|-------------------|
| NFR-01 Data-local | Canvas Getter itself sends coursework and the token nowhere except the user's own computer and their own school's Canvas | [S2-E private archive](../../specs/features/S2-E-archive-private/requirements.md) | Code review; `test_s2_e_archive_private` |
| NFR-02 Offline | Works offline after a sync | [S1-03a](../../specs/features/S1-03a-load-courses/requirements.md), [S3-13](../../specs/features/S3-13-semantic-search/requirements.md) | `test_s1_03a_load_courses`, `test_s3_13_semantic_search` |
| NFR-03 No re-download | A file that has not changed is not downloaded again | [S1-00](../../specs/features/S1-00-skeleton/requirements.md), [S2-10](../../specs/features/S2-C-file-work/requirements.md) | `test_s1_00_sync`, `test_s2_c_file_work` |
| NFR-04 Search speed | A search takes under one second | [S1-04](../../specs/features/S1-04-search/requirements.md), [S3-13](../../specs/features/S3-13-semantic-search/requirements.md) | `test_s1_04_search`, and `test_s3_13_semantic_search` with 5,000 passages |
| NFR-05 Local interface token | The web page answers only requests from the user's own computer, and its address carries a secret | [S2-06, S2-09](../../specs/features/S2-B-web-page-and-search-tests/requirements.md), [S3-10](../../specs/features/S3-10-move-off-cli/requirements.md) | `test_s2_b_web_page`, `test_s2_09_web_security` |
| NFR-06 Token safety | The token lives in one file readable only by the user. It is never printed, logged or committed | [S1-01](../../specs/features/S1-01-connect/requirements.md), [S2-E private archive](../../specs/features/S2-E-archive-private/requirements.md) | `test_s1_01_connect`, `test_s2_e_archive_private` |
| NFR-07 Three systems | Works on Windows, macOS and Linux | [S1-00](../../specs/features/S1-00-skeleton/requirements.md), [S3-14](../../specs/features/S3-14-setup/requirements.md) | CI runs the tests on all three |

The public demo is the one exception to NFR-05. It listens on the network, holds only made-up data, and has no connect, sync or erase actions.

## 5. Constraints

- **Read-only.** Only GET requests go to Canvas. Nothing in the code may create, change or delete anything there.
- **Few network requests.** Besides Canvas, Canvas Getter only downloads the search-by-meaning model and, if the user asks for it, the OCR model.
- **No AI writing.** Canvas Getter does not answer questions or write text. Search returns real passages from the archive.
- **The folder is the interface.** Downloaded files are kept in their original format, and readable items get a plain-text `.md` copy.
- **Honest reporting.** If something was not downloaded, the report says what and why.
- **Made-up test data.** Tests never use a real Canvas account or real Canvas data.
- **Python 3.11 or newer** to run from the code. The installers bundle Python.

## 6. Assumptions

- The student's school uses Canvas and lets students create access tokens. Without a token, Canvas Getter cannot connect.
- The student is online for setup and for each sync.
- What the student shares is their choice. An AI tool that reads the archive sends what it reads to that AI's provider.
