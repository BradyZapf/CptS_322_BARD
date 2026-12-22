# Traceability Matrix

Each requirement, traced to its user story, use case, design classes, acceptance scenarios
and test. An empty Test column means the requirement has not been verified yet. Whether a
test is built or still skipped shows in the `pytest -rs` output, so it is not repeated here.

`scripts/check_traceability.py` (run by CI) fails if a `.feature` file or a test file is missing
from this table, so add a row when you add either.

| Req | User story | Use case | Classes | Gherkin (`features/`) | Test | Spec |
|---|---|---|---|---|---|---|
| FR-01 | Connecting a Canvas account | Connect Canvas account, Verify token | User, CanvasConnection | connecting_a_canvas_account | test_s1_01_connect | S1-01, S2-17 |
| FR-02 | Complete download of a course | Sync coursework | SyncCoursework, CanvasConnection, Course, CourseItem | complete_download_of_a_course | test_s1_00_sync, test_s1_02b_course_contents, test_s2_01_shared_format, test_s2_02_modules_files_fallback, test_s2_03_retries_progress | S1-00, S1-02a, S1-02b, S2-01, S2-02 |
| FR-02, FR-04, NFR-06, NFR-07 | First-run setup and automatic sync | Configure sync | SyncChoices, CourseEstimate, SyncCoursework, CanvasConnection, User | first_run_setup_and_automatic_sync | test_s3_14_setup | S3-14 |
| FR-03 | Files linked inside a course | Collect linked files | CanvasConnection, CourseFile, Discussion | files_linked_inside_a_course, discussions_sync | test_s1_02a_canvas_plumbing, test_s1_02b_course_contents, test_s2_c_file_types, test_s2_c_file_work, test_s2_c_grades, test_s73_discussions | S1-02a, S1-02b, S2-10, S2-11, S2-12, S73, #146, #148, #149 |
| FR-04 | Coverage report | Report coverage | SyncReport, coverage_report | coverage_report | test_s1_00_sync (part), test_s2_04_coverage_report, test_s2_c_file_types, test_s2_c_file_work (part), test_s73_discussions (part) | S1-00, S2-03, S2-04, S2-11, S73 |
| FR-05 | Deadlines in my own timezone | View upcoming work | Assignment | deadlines_in_my_own_timezone | test_s1_03_upcoming | S1-03 |
| -- | Load courses from archive (helper, no FR) | View upcoming work | User, Course, Assignment | loading_courses_from_archive | test_s1_03a_load_courses | S1-03a |
| -- | Test harness: one fake Canvas (tests only, no FR) | -- | CanvasConnection | -- | test_s2_d_fakes | S2-16 |
| FR-06 | Searching in plain language | Search coursework | SearchIndex, Passage, CourseItem | searching_in_plain_language | test_s1_04_search, test_s2_c_file_types, test_s2_c_file_work | S1-04, S2-10, S2-11 |
| FR-06, FR-04 | Reading scanned files (OCR) | Sync coursework, Search coursework | CourseFile, OcrReader, SyncCoursework, SearchIndex | reading_scanned_files | test_s3_12_ocr | S3-12, #130 |
| FR-06, FR-04 | Light OCR, one-click setup, page numbers and the time limit per sync | Sync coursework, Search coursework | RapidOcrEngine, OcrReader, CourseFile, WebServer | reading_scanned_files | test_s3_12_light_ocr | S3-12, #136 |
| FR-06, FR-04 | Picking which pages and pictures need OCR | Sync coursework, Search coursework | OcrReader, CourseFile, SyncCoursework, SearchIndex | reading_scanned_files | test_s3_12_page_picker, test_s3_12_picking | S3-12, #136 |
| FR-11 | Searching by meaning (keyword plus meaning, hybrid) | Search coursework | SearchIndex, VectorIndex, Embedder, Passage | searching_by_meaning | test_s3_13_semantic_search | S3-13 |
| FR-07 | What is due next | View upcoming work | User, Course, Assignment | what_is_due_next | test_s1_03_upcoming | S1-03 |
| FR-08 | Exporting part of the archive | Export coursework | Exporter, CourseItem | exporting_part_of_the_archive | test_s2_e_export | S2-E |
| FR-09 | My own AI tool reading the archive | Answer AI tool requests | AiConnector, SearchIndex | my_own_ai_tool_reading_the_archive | test_s2_e_ai_connector, test_s2_e_study_overview | S2-E |
| FR-09 | Guide file in the archive for the user's own AI tool (README-for-AI.md) | Answer AI tool requests | SyncCoursework, ai_guide | (none) | test_s2_d_guide_file | S2-15 |
| FR-10 | Erasing everything | Delete all data | User | erasing_everything | test_s1_05_erase | S1-05, S2-14 |
| FR-06, NFR-05 | Local web page: course list and item view | Browse/view archive | WebServer, archive, modules | (none) | test_s2_b_web_page | S2-06 |
| FR-08, NFR-05 | Export UI on the web page | Export coursework | WebServer, export, Exporter | exporting_part_of_the_archive | test_s2_e_export | S2-E |
| NFR-05, FR-04, FR-05, FR-06 | Web page easier to read and get around: shared header, stylesheet, course details, due next, coverage, search filters | Browse/view archive, View upcoming work, Search coursework | WebServer, browse, archive, modules | browsing_the_archive_on_the_web_page | test_s3_11_web_ui, test_s3_11_page_polish, test_s3_11_scan_notes | S3-11 |
| NFR-05, FR-01, FR-02, FR-05, FR-06, FR-10 | Move off the CLI: everything from the web page (slice c: sync with live progress and the coverage report; slice f: setup with S3-14's estimates and automatic sync; slices b and e (#132): connect, disconnect and erase; #132: the first-time setup wizard; Settings: OCR explained with Read more, search by meaning always on with its model downloaded at setup; installers bundling search by meaning; #132 R9: no step moves on by itself, a progress bar and "Setup complete", the Connect page for first-time students, OCR offered only where it runs, a stable address; #132 R11: the user chooses the archive folder) | Sync coursework, Configure sync | WebServer, SyncJob, SetupJob, SyncCourseworkUI, SyncCoursework, User | using_canvas_getter_without_a_terminal | test_s3_10_move_off_cli, test_s3_10_web_setup, test_s3_10_web_connect, test_s3_10_web_wizard, test_s3_10_web_settings, test_s3_10_launcher, test_s3_10_installers, test_s3_10_setup_fixes, test_s3_10_last_sync, test_s3_10_archive_folder, test_s3_10_announcement_dates, test_s3_10_export_parts, test_s3_10_last_result, test_s3_10_release_fixes, test_s3_10_release_polish, test_s3_10_safe_sync, test_s3_10_time_estimate, test_s3_10_ai_page | S3-10 |
| NFR-05 | Basic web security tests for the page | Browse/view archive | WebServer | (none) | test_s2_09_web_security | S2-09 |
| NFR-01, NFR-05 | Public demo deployment: Docker image with made-up data only (course assignment, no FR) | Browse/view archive | WebServer | (none) | test_deploy | -- |
| NFR-01, NFR-06 | Archive and config folders are private to the user (#59) | Sync coursework, Connect Canvas account | User, SyncCoursework | the_archive_is_private | test_s2_e_archive_private | S2-E |
| -- | Rename BARD to Canvas Getter: one name everywhere, and automatic sync entries of an older BARD removed (#76, no FR) | Configure sync | names, schedule | (none) | test_s3_09_rename | S3-09 |

| NFR | Checked by |
|---|---|
| NFR-01 Privacy | code review against mission.md rule 2; only `CanvasConnection` and the model downloads (asked for by the user or setup) make network calls; archive and config folders are owner-only (test_s2_e_archive_private) |
| NFR-02 Offline | search and upcoming work read only local files; the embedding model loads only from disk (test_s3_13_semantic_search::test_loading_the_model_never_downloads_and_says_how_to_get_it) and is fetched once, by first-time setup after connecting or by `canvas-getter semantic download`, never by a sync or a search (#132, test_s3_10_web_settings::test_setup_downloads_the_meaning_model_by_itself_once_connected); `load_courses()` rebuilds from disk so `canvas-getter due` works without re-syncing (test_s1_03a_load_courses) |
| NFR-03 No re-download | test_s1_00_sync::test_unchanged_file_is_not_downloaded_twice; test_s2_c_file_work::test_a_second_sync_does_not_rewrite_the_md_of_a_file_that_has_not_changed |
| NFR-04 Search < 1 s | test_s1_04_search::test_search_is_fast; with search by meaning on, test_s3_13_semantic_search::test_hybrid_search_over_five_thousand_passages_is_under_one_second |
| NFR-05 Local interface token | applies to the web page only (stdio MCP has no port) |
| NFR-06 Token file owner-only | test_s1_01_connect::test_token_file_is_owner_only; the folder around it is owner-only too (test_s2_e_archive_private) |
| NFR-07 Three systems | CI runs on Ubuntu, Windows and macOS; test_s1_00_sync::test_file_names_are_safe_on_windows; test_s3_14_setup schedules each OS through fakes |
| NFR-05 (web) | test_s2_b_web_page: secret in every URL, localhost only, CSP header, nosniff header, write methods refused |
