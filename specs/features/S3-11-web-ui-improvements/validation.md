# S3-11 Web page easier to read and get around: validation

Done means every check below passes without a real Canvas account or real coursework. The test
archives are written by a real sync against the hand-written FakeCanvas, so the page is tested on
the layout the sync really writes.

- `test_s3_11_web_ui.py` passes, and so do the existing web tests (`test_s2_b_web_page.py`,
  `test_s2_09_web_security.py`, `test_s2_e_export.py`, `test_deploy.py`) and the AI connector
  tests, unchanged.
- `pytest`, `ruff check .` and `python scripts/check_traceability.py` pass.
- A keyboard-only pass by hand: Tab reaches the skip link first, then every header link, the
  search box, every module summary and every item link, with a visible focus outline, in light
  and dark mode and at phone width.

## Done-when checks mapped to tests

- R1 shared layout, current section, local stylesheet, nothing from another site ->
  `test_every_page_has_the_shared_header_breadcrumb_and_landmarks`,
  `test_the_current_section_is_marked_in_the_header`,
  `test_the_stylesheet_is_served_locally_with_light_dark_and_phone_layouts`,
  `test_nothing_is_loaded_from_another_site`, `test_static_files_are_refused_without_the_secret`,
  `test_the_export_page_loads_its_script_from_the_static_folder`,
  `test_every_template_and_static_file_is_packaged`
- R1 loading indicator and background check ->
  `test_every_page_has_the_hidden_loading_indicator_and_its_script`,
  `test_the_loading_script_is_served_toggles_hidden_only_and_skips_file_links`,
  `test_after_the_warm_up_the_first_coverage_visit_reads_no_pdf`,
  `test_run_starts_the_warm_up_in_the_background`, `test_a_warm_up_that_fails_never_raises`,
  `test_the_warm_up_reads_the_pdfs_in_another_process`,
  `test_a_course_view_during_the_warm_up_waits_for_it_instead_of_reading`,
  `test_the_courses_and_due_pages_never_wait_for_the_warm_up`,
  `test_a_warm_up_that_fails_leaves_the_page_reading_for_itself`,
  `test_a_visit_during_the_warm_up_waits_for_a_file_instead_of_reading_it_again`,
  `test_if_the_reader_fails_a_waiting_visit_reads_the_file_itself`.
  The script's behaviour in a browser (the delay, Back, a file link, Ctrl-click) is checked by hand.
- R2 course list (Gherkin 1) -> `test_course_list_shows_code_item_count_and_last_sync`,
  `test_a_course_with_nothing_the_sync_rewrites_says_last_sync_unknown`,
  `test_hidden_folders_are_not_courses`,
  `test_new_since_last_sync_marks_only_the_items_the_last_sync_added`,
  `test_nothing_is_new_after_a_sync_that_added_nothing`,
  `test_empty_archive_still_says_nothing_downloaded`
- R3 course view (Gherkin 2) ->
  `test_each_item_shows_its_type_and_the_assignment_its_local_due_date`,
  `test_a_refused_file_shows_its_status_and_reason`,
  `test_an_unreadable_file_shows_the_reason_the_sync_gave`,
  `test_a_pdf_links_to_both_the_original_and_its_text_copy`,
  `test_the_text_copy_is_not_listed_as_a_second_item`,
  `test_a_discussion_shows_its_type_and_local_posted_date`,
  `test_a_corrupt_first_seen_value_is_skipped_not_fatal`,
  `test_modules_are_collapsible_and_long_courses_start_collapsed`,
  `test_a_title_with_markup_is_shown_once_escaped`
- R3 speed: a PDF is read for its status only where status is shown, once per page run ->
  `test_the_course_list_due_and_item_pages_never_read_a_pdf`,
  `test_a_file_is_read_once_then_remembered_until_it_changes`,
  `test_a_text_copy_that_appears_later_clears_the_status`
- R4 item view -> `test_an_assignment_shows_its_type_due_date_and_module_in_the_breadcrumb`,
  `test_a_text_copy_links_back_to_its_original`,
  `test_opening_an_original_as_an_item_sends_you_to_the_file`,
  `test_the_item_page_still_strips_script`
- R5 due next -> `test_due_next_lists_the_same_assignments_as_the_due_command`,
  `test_due_next_with_nothing_upcoming_says_so`
- R6 coverage -> `test_coverage_counts_saved_items_and_lists_what_is_missing_or_unreadable`
- R7 search (Gherkin 3) -> `test_search_highlights_the_word_and_counts_results`,
  `test_search_can_be_filtered_by_course`, `test_search_can_be_filtered_by_type`,
  `test_a_filter_that_removes_every_result_says_so`,
  `test_an_unknown_course_filter_is_ignored_not_trusted`,
  `test_highlighting_never_lets_html_through`,
  `test_a_query_word_inside_an_html_entity_is_not_highlighted`,
  `test_a_file_result_opens_its_text_copy_not_the_binary`
- R8 accessibility -> `test_every_form_control_has_a_label`, the landmark and skip-link checks in
  `test_every_page_has_the_shared_header_breadcrumb_and_landmarks`, and the keyboard pass above.
- Helpers -> `test_highlight_parts_matches_whole_words_case_insensitively`,
  `test_kind_of_path_reads_the_folder`, `test_first_seen_times_tolerates_a_missing_or_foreign_index`,
  `test_a_malformed_due_line_is_no_due_date`

## Tests that would fail if the feature broke

Checked by breaking the code on purpose and running the tests, then restoring it:

- highlighting without escaping -> 2 tests fail
- a coursework `<script>` kept by the sanitiser -> 5 tests fail (the page's own loading script
  is removed exactly once before those checks, so it cannot hide another script)
- the loading script tag removed -> 6 tests fail; the warm-up not started -> 1; a warm-up error
  not caught -> 1; the script writing markup -> 1; a visit reading a file the warm-up is
  already reading -> 1; the check run in the page's own process -> 2; a visit not waiting for
  the check -> 1; Courses waiting for the check -> 2; the check's answers dropped -> 1
- marking every item as new -> 2 tests fail
- ignoring the course filter -> 1 test fails
- linking a file result to the binary instead of its text copy -> 1 test fails
