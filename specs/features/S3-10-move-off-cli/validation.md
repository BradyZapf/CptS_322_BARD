# S3-10 Move off the CLI: validation (slice c, sync)

Done means every check below passes without a real Canvas account, real token, real coursework
or the real `~/.bard` lock. The syncs in the tests are real syncs against the hand-written
FakeCanvas; the scheduler lock lives in a throwaway home.

- `test_s3_10_move_off_cli.py` passes, and so do the CLI tests that print a sync's report
  (`test_s1_00_sync.py`, `test_s1_01_connect.py`, `test_s2_04_coverage_report.py`,
  `test_s3_14_setup.py`) unchanged, and every existing web test.
- `pytest`, `ruff check .` and `python scripts/check_traceability.py` pass.
- By hand, once, on your own computer with a throwaway archive: press Sync, watch the progress
  fill in, see the report; Tab reaches the button and the progress box.

## Done-when checks mapped to tests

- R1 actions stay safe ->
  `test_a_sync_without_the_csrf_token_is_refused`, `test_a_sync_without_the_secret_is_refused`,
  `test_a_sync_from_another_site_is_refused`, `test_post_is_refused_everywhere_but_the_sync_action`,
  `test_the_csrf_token_is_fresh_each_run_and_is_not_the_secret`, `test_the_form_carries_the_csrf_token`,
  `test_no_sync_without_a_local_user`, `test_no_response_ever_contains_the_token`,
  `test_bard_web_on_this_computer_can_sync`, `test_the_public_demo_cannot_sync`, and in S2-09
  `test_post_to_the_sync_action_without_the_csrf_token_is_refused`
- R2 sync from the page (Gherkin "Sync from the page") ->
  `test_pressing_sync_runs_a_real_sync_and_shows_progress_then_the_report`,
  `test_the_page_shows_exactly_the_report_the_cli_builds`,
  `test_status_returns_only_the_lines_not_yet_shown`, `test_a_progress_line_with_markup_is_shown_as_text`,
  `test_the_script_writes_text_never_html`, `test_the_header_links_to_the_sync_page`,
  `test_the_status_since_value_is_forgiving`
- R2 when the sync cannot run ->
  `test_not_connected_disables_the_button_and_says_how_to_connect`,
  `test_a_rejected_token_says_how_to_replace_it_and_never_shows_it`,
  `test_a_second_press_while_syncing_does_not_start_another`,
  `test_a_scheduled_sync_holding_the_lock_blocks_a_web_sync`,
  `test_the_lock_is_held_during_the_sync_and_released_after`,
  `test_a_crash_ends_the_job_releases_the_lock_and_says_so`

- R3 setup from the page (slice f, `test_s3_10_web_setup.py`) ->
  scan: `test_scanning_lists_every_term_with_each_courses_file_count`,
  `test_courses_appear_while_the_scan_is_still_running`,
  `test_a_second_press_while_scanning_does_not_start_another`, `test_the_scan_never_downloads_a_file`;
  when it cannot run: `test_not_connected_disables_the_scan_and_says_how_to_connect`,
  `test_a_rejected_token_says_how_to_replace_it_and_never_shows_it`,
  `test_canvas_out_of_reach_says_so_plainly`,
  `test_a_crash_ends_the_scan_with_a_plain_message_and_no_details`;
  choose and save: `test_saving_chosen_courses_and_parts_writes_them_and_keeps_the_token`,
  `test_all_current_courses_saves_the_default_that_follows_new_terms`,
  `test_a_choice_that_cannot_be_saved_saves_nothing_and_says_why` (4 cases),
  `test_choosing_courses_before_any_scan_asks_for_a_scan_first`,
  `test_saving_without_a_connection_says_to_connect`, `test_saving_keeps_the_automatic_sync_setting`,
  `test_the_next_sync_uses_the_choices_saved_on_the_page`;
  running total: `test_the_running_total_is_s3_14s_total_for_the_ticked_courses`,
  `test_a_course_that_could_not_be_counted_makes_the_total_a_lower_bound`,
  `test_size_and_time_read_like_a_person_would_say_them`;
  automatic sync: `test_turning_automatic_sync_on_and_off_from_the_page`,
  `test_the_page_and_the_cli_say_the_same_about_the_schedule`,
  `test_a_scheduler_failure_is_shown_and_nothing_is_recorded`, `test_an_unknown_schedule_is_refused`,
  `test_the_schedule_message_shows_only_right_after_a_change`;
  safe: `test_a_setup_action_without_the_csrf_token_is_refused`,
  `test_a_setup_action_from_another_site_is_refused`, `test_a_setup_action_without_the_secret_is_refused`,
  `test_no_setup_without_a_local_user`, `test_a_setup_action_answers_only_post`,
  `test_no_setup_response_contains_the_token`, `test_a_course_name_with_markup_is_shown_as_text`,
  `test_the_setup_script_writes_text_never_html`, `test_the_header_and_the_sync_page_link_to_setup`

- R4 connect, disconnect and erase (slices b and e, #132, `test_s3_10_web_connect.py`) ->
  connect: `test_the_connect_page_explains_the_three_steps_and_links_to_canvas_token_page`,
  `test_connecting_with_a_good_token_saves_it_and_shows_who_is_connected`,
  `test_a_typed_address_without_https_is_accepted_and_saved_cleaned`,
  `test_a_rejected_token_saves_nothing_says_so_and_is_not_sent_back`,
  `test_canvas_out_of_reach_says_so_and_does_not_say_rejected`,
  `test_a_canvas_error_does_not_crash_the_page_and_saves_nothing`,
  `test_a_bad_address_is_refused_before_canvas_is_asked`, `test_a_failed_replace_keeps_the_old_token`,
  `test_the_page_says_the_same_as_the_cli`, `test_connecting_is_refused_while_a_sync_runs`,
  `test_the_token_is_never_logged`, `test_the_connect_script_builds_only_web_links_and_writes_no_html`;
  disconnect: `test_disconnecting_removes_the_token_keeps_the_archive_and_reminds_to_revoke`,
  `test_a_disconnect_that_cannot_remove_the_token_says_so`;
  erase (Gherkin "Erase from the page"): `test_the_erase_page_shows_what_will_be_deleted_before_asking`,
  `test_erase_without_typing_yes_erases_nothing`,
  `test_erase_with_yes_removes_the_archive_and_the_token_and_reminds_to_revoke`,
  `test_erase_refuses_an_unsafe_folder_and_removes_nothing`,
  `test_an_erase_that_cannot_finish_says_it_is_not_complete`, `test_nothing_to_erase_says_so`,
  `test_erase_waits_while_a_sync_runs`;
  safe: `test_an_account_action_without_the_csrf_token_is_refused`,
  `test_an_account_action_from_another_site_is_refused`,
  `test_an_account_action_without_the_secret_is_refused`, `test_the_public_demo_has_no_connect_or_erase`,
  `test_a_get_to_an_account_action_is_not_an_action`.
  The shared connect code's error handling (#17) is in `test_s1_01_connect.py`.

## Tests that would fail if the feature broke

Checked by opening each hole on purpose and running the tests, then restoring the code:

- no CSRF check -> 2 tests fail
- no Origin check -> 1 test fails
- POST allowed on every route -> 3 tests fail
- the public demo given a sync -> 1 test fails
- no scheduler lock -> 2 tests fail
- slice (f), each against `test_s3_10_web_setup.py`: no CSRF check -> 3 fail; no Origin check ->
  3 fail; the public demo given Setup -> 2 fail; forged course ids accepted -> 1 fails; the
  running total not from `total_for` -> 2 fail; saving drops the schedule setting -> 1 fails
