# S3-10 Move off the CLI: validation (slice c, sync)

Done means every check below passes without a real Canvas account, real token, real coursework
or the real `~/.canvas-getter` lock. The syncs in the tests are real syncs against the hand-written
FakeCanvas; the scheduler lock lives in a throwaway home.

- `test_s3_10_move_off_cli.py` passes, and so do the CLI tests that print a sync's report
  (`test_s1_00_sync.py`, `test_s1_01_connect.py`, `test_s2_04_coverage_report.py`,
  `test_s3_14_setup.py`) unchanged, and every existing web test.
- `pytest`, `ruff check .` and `python scripts/check_traceability.py` pass.
- By hand, once, on your own computer with a throwaway archive: press Sync, watch the progress
  fill in, see the report; Tab reaches the button and the progress box.

## Done-when checks mapped to tests

- R1 actions stay safe -> `test_a_sync_without_the_csrf_token_is_refused`,
  `test_a_sync_without_the_secret_is_refused`, `test_a_sync_from_another_site_is_refused`,
  `test_post_is_refused_everywhere_but_the_sync_action`,
  `test_the_csrf_token_is_fresh_each_run_and_is_not_the_secret`,
  `test_the_form_carries_the_csrf_token`, `test_no_sync_without_a_local_user`,
  `test_no_response_ever_contains_the_token`, `test_canvas_getter_web_on_this_computer_can_sync`,
  `test_the_public_demo_cannot_sync`, and in S2-09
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
- R5 the setup wizard (#132, `test_s3_10_web_wizard.py`) -> first visit:
  `test_the_first_visit_opens_the_wizard`, `test_a_connected_user_gets_the_course_list`,
  `test_someone_who_disconnected_keeps_their_course_list`,
  `test_the_public_demo_never_opens_the_wizard`; steps:
  `test_every_step_lists_all_steps_and_marks_where_you_are`,
  `test_the_welcome_step_says_what_canvas_getter_saves_and_that_it_stays_here`,
  `test_the_setup_tab_shows_each_step_and_what_is_set_now`; scan once:
  `test_connecting_starts_the_course_scan_and_lands_on_terms`,
  `test_the_scan_is_saved_and_a_restarted_page_shows_it_without_scanning_again`,
  `test_connecting_again_with_a_saved_scan_does_not_scan_again`,
  `test_rescan_replaces_the_saved_scan`,
  `test_the_saved_scan_is_private_has_no_token_and_is_not_a_course`,
  `test_erase_removes_the_saved_scan`, `test_a_damaged_saved_scan_is_as_if_there_was_none` (3
  cases); terms: `test_terms_are_listed_newest_first_with_their_course_count_and_size` (a "2026
  Winter" term), `test_term_order_reads_year_and_season`,
  `test_the_terms_script_ticks_a_whole_term_and_writes_no_html`; settings and first sync:
  `test_settings_saves_the_parts_and_keeps_the_courses_and_schedule`,
  `test_first_sync_shows_a_summary_then_syncs_and_leads_to_the_course_list`,
  `test_a_sync_from_the_sync_tab_still_goes_to_the_sync_tab`,
  `test_the_sync_script_opens_the_courses_only_where_asked`,
  `test_no_wizard_page_contains_the_token`; past-term courses:
  `test_a_chosen_course_from_a_past_term_is_synced` (test_s3_14_setup.py); past terms once (#115,
  #114, a past "2026 Winter" term):
  `test_the_terms_step_asks_once_about_past_terms_and_saves_the_answer`,
  `test_the_running_total_counts_past_terms_only_when_asked`,
  `test_past_terms_download_once_and_a_rescan_serves_them_from_the_archive`,
  `test_without_past_terms_the_wizard_never_downloads_a_past_course`.
- R6 settings (#132, `test_s3_10_web_settings.py`) -> OCR page:
  `test_ocr_is_off_by_default_and_labelled_not_for_laptops`,
  `test_the_ocr_section_explains_why_when_the_cost_and_that_it_is_experimental`,
  `test_the_ocr_section_links_to_its_readme_section_on_github` (the anchor must match a README
  heading), `test_each_download_shows_its_size_before_downloading`,
  `test_without_the_python_extra_the_page_explains_and_offers_no_download`,
  `test_the_installed_app_says_step_by_step_how_to_get_ocr`, `test_a_ready_ocr_model_says_so`;
  download: `test_downloading_runs_in_the_background_and_never_turns_ocr_on`,
  `test_a_failed_download_says_it_did_not_finish`, `test_a_crashing_download_ends_plainly`,
  `test_one_download_of_each_at_a_time`, `test_the_page_uses_the_commands_own_download_functions`,
  `test_the_meaning_download_without_the_extra_says_so`; search by meaning always on:
  `test_setup_downloads_the_meaning_model_by_itself_once_connected`,
  `test_connecting_starts_the_meaning_download`,
  `test_no_download_starts_when_the_model_is_there_or_cannot_run`,
  `test_there_is_no_search_by_meaning_setting`, `test_a_ready_model_shows_one_quiet_line`,
  `test_the_line_shows_the_download_running_with_its_progress`,
  `test_a_failed_meaning_download_says_syncs_still_work_and_offers_a_retry`,
  `test_the_real_meaning_download_reports_progress_and_a_failure_plainly`,
  `test_sync_uses_search_by_meaning_with_no_setting`,
  `test_an_old_meaning_off_setting_is_ignored`,
  `test_web_and_cli_search_use_meaning_with_no_setting`; on/off:
  `test_turning_ocr_on_and_off_saves_the_setting_and_keeps_the_rest`,
  `test_the_ocr_off_reason_points_to_the_setup_page_first`; safe:
  `test_settings_actions_need_the_csrf_token_and_this_site`, `test_an_unknown_kind_is_refused`,
  `test_the_public_demo_has_no_settings_actions`,
  `test_the_settings_script_writes_text_never_html`, `test_status_checks_look_on_disk_only`;
  `canvas-getter setup` keeping the schedule:
  `test_running_setup_again_keeps_the_saved_schedule_and_settings` (test_s3_14_setup.py).
- R7 launcher and idle shutdown (#132, `test_s3_10_launcher.py`) -> idle:
  `test_with_no_heartbeat_the_server_stops_by_itself`,
  `test_heartbeats_keep_it_running_and_it_stops_once_they_stop`,
  `test_it_never_stops_while_a_sync_a_scan_or_a_download_runs` (3 cases),
  `test_canvas_getter_web_and_the_public_demo_never_stop_by_themselves`,
  `test_pages_of_a_server_that_stops_when_idle_send_heartbeats`,
  `test_a_heartbeat_resets_the_clock_and_needs_the_secret`,
  `test_the_heartbeat_script_stops_after_the_idle_time_without_activity`; launcher:
  `test_the_launcher_starts_the_page_opens_the_browser_and_cleans_up`,
  `test_a_second_launch_only_opens_the_browser_to_the_running_page`,
  `test_a_stale_state_file_is_replaced`, `test_a_page_for_another_archive_is_not_reused`,
  `test_a_damaged_state_file_counts_as_not_running`,
  `test_canvas_getter_launch_is_an_installed_command`,
  `test_a_windowed_app_logs_to_a_file_instead_of_a_missing_console`,
  `test_main_uses_the_users_archive`.
- R8 installers (#132, `test_s3_10_installers.py`) -> scheduled command:
  `test_a_python_install_is_scheduled_as_python_dash_m_canvas_getter`,
  `test_the_installed_app_is_scheduled_as_the_program_itself`,
  `test_every_scheduler_uses_the_same_command` (2 cases); entry point:
  `test_the_app_runs_a_command_it_is_given`, `test_the_app_with_no_command_opens_the_page`,
  `test_the_app_opens_the_same_archive_as_python_dash_m_canvas_getter`,
  `test_the_app_honors_canvas_getter_home_and_canvas_getter_config`,
  `test_the_launcher_and_the_cli_use_the_same_defaults`; build files:
  `test_pyinstaller_is_a_build_only_extra`,
  `test_the_bundle_has_search_by_meaning_and_leaves_out_ocr`,
  `test_search_by_meaning_is_a_main_dependency`,
  `test_the_windows_installer_is_per_user_with_a_desktop_shortcut`,
  `test_the_workflow_builds_all_three_on_a_tag_or_by_hand`; Linux install script (temp folders):
  `test_install_puts_the_app_a_menu_entry_and_a_desktop_shortcut`,
  `test_installing_again_replaces_the_old_program_whole`,
  `test_without_a_desktop_folder_only_the_menu_entry_is_written`,
  `test_an_incomplete_download_is_refused_plainly`,
  `test_remove_deletes_the_app_and_shortcuts_but_keeps_the_archive`,
  `test_remove_refuses_a_folder_not_named_canvas_getter_app`,
  `test_remove_turns_automatic_sync_off_before_the_program_goes`,
  `test_remove_still_removes_when_sync_cannot_be_turned_off`,
  `test_nothing_changes_while_the_app_is_running` (2 cases); task files:
  `test_the_windows_task_file_is_real_utf16_xml_for_any_user_name` (2 cases),
  `test_the_windows_task_also_syncs_on_battery`, `test_the_mac_job_file_is_xml_for_any_user_name`;
  Windows installer and release:
  `test_the_windows_installer_closes_the_app_and_removes_automatic_sync`,
  `test_the_windows_smoke_test_turns_sync_on_and_off_and_updates_while_open`,
  `test_a_release_needs_windows_and_publishes_whatever_else_was_built`. SIGTERM:
  `test_main_uses_the_users_archive` (test_s3_10_launcher.py). Not-connected schedule text on the
  page: `test_not_connected_the_page_points_to_connect_and_the_cli_to_the_command`
  (test_s3_10_web_setup.py).
- R9 everything is expected (#132, `test_s3_10_setup_fixes.py`) -> Connect:
  `test_connect_is_written_for_someone_who_never_heard_of_a_token`,
  `test_the_connect_script_explains_an_empty_address_and_shows_the_address_it_will_use`,
  `test_a_rejected_key_says_the_likely_reasons`, `test_the_cli_connect_shares_the_reasons`,
  `test_connect_stays_on_connect_says_who_and_says_what_the_helper_download_is`; Terms:
  `test_terms_has_one_way_forward_and_it_saves`,
  `test_ticking_a_course_chooses_only_ticked_and_nothing_is_greyed_out`; Settings:
  `test_one_save_writes_the_whole_settings_page_and_stays`,
  `test_save_and_continue_saves_then_moves_on`,
  `test_a_settings_save_with_nothing_to_download_saves_nothing` (2 cases),
  `test_a_bad_schedule_is_refused`, `test_the_settings_save_needs_the_csrf_token`; OCR progress:
  `test_progress_text_gives_mb_and_the_time_left`,
  `test_the_ocr_download_reports_mb_and_a_web_retry`, `test_the_ocr_box_shows_the_progress_line`,
  `test_the_cli_still_says_its_own_command_when_the_download_fails`; OCR where it cannot run
  (test_s3_10_web_settings.py):
  `test_where_ocr_cannot_run_it_is_one_sentence_with_read_more_and_nothing_to_click` (2 cases),
  `test_ocr_cannot_be_turned_on_where_it_cannot_run`,
  `test_ocr_saved_as_on_where_it_cannot_run_can_still_be_turned_off`; First sync:
  `test_the_progress_bar_follows_a_real_sync`,
  `test_the_bar_counts_making_things_searchable_after_the_courses`,
  `test_the_finished_first_sync_stays_with_setup_complete`,
  `test_first_sync_shows_a_summary_then_syncs_and_stays_with_setup_complete` and
  `test_the_sync_script_never_opens_another_page_by_itself` (test_s3_10_web_wizard.py); Open
  folder: `test_open_folder_opens_only_the_archive_folder`, `test_a_failed_open_says_so`,
  `test_the_file_manager_is_started_with_the_folder_as_one_argument` (2 cases); course list:
  `test_the_course_list_shows_names_where_files_are_and_when_each_was_synced`; key banner:
  `test_a_key_that_stops_working_shows_a_banner_until_reconnecting`; closed tab and address:
  `test_a_tab_left_open_says_canvas_getter_closed_instead_of_a_browser_error`,
  `test_the_launcher_reuses_the_same_address_so_bookmarks_keep_working`,
  `test_a_taken_port_gets_a_new_one_but_keeps_the_secret`,
  `test_a_damaged_address_file_gets_a_fresh_secret` (2 cases); demo:
  `test_the_demo_slows_the_fake_canvas_only_during_a_sync`; installers:
  `test_the_installers_build_for_intel_macs_too_with_distinct_names`. Connect staying put:
  `test_connecting_starts_the_course_scan_and_stays_on_connect_until_next`
  (test_s3_10_web_wizard.py).
- R10 the rest of the walkthrough (#132, `test_s3_10_last_sync.py`) -> pages:
  `test_only_setup_is_offered_until_something_is_downloaded`, `test_the_public_demo_always_has_its_tabs`,
  `test_welcome_says_what_the_student_will_need`,
  `test_settings_says_when_automatic_sync_runs_as_the_scheduler_does`,
  `test_erase_is_in_plain_words_with_the_file_list_under_it`; the last sync:
  `test_a_sync_cut_off_or_failed_elsewhere_is_said_on_every_page` (2 cases),
  `test_a_good_running_or_unreadable_last_sync_shows_no_banner`,
  `test_syncing_again_from_the_page_clears_the_banner`,
  `test_a_failure_after_this_pages_own_sync_still_shows`,
  `test_this_pages_own_failed_sync_is_not_said_twice`,
  `test_a_key_rejected_in_a_scheduled_sync_shows_the_banner_until_reconnecting`,
  `test_every_sync_records_how_it_ended_and_nothing_private`,
  `test_a_sync_without_the_course_list_counts_as_failed`,
  `test_a_first_sync_without_the_course_list_is_not_setup_complete`,
  `test_a_record_that_cannot_be_written_never_stops_a_sync`,
  `test_erase_removes_the_last_sync_record`; demo:
  `test_the_demo_answers_a_wrong_address_like_the_real_app`.
- R11 the archive folder (#132, `test_s3_10_archive_folder.py`): every bullet, in the file's own
  sections: which folders may be used, the saved choice, a missing folder, erase, the page's step,
  the computer's folder window, the shortcut and the demo. The folder window itself (zenity,
  kdialog, osascript, PowerShell) is replaced in the tests and needs a try on each system.
- By hand on Linux: build, unpack and install into temp folders, launch with a temporary HOME:
  health answers for `$HOME/Canvas Getter`, the first page is the welcome step, SIGTERM removes
  the state file.
- Windows and macOS installers: only built in CI, not run by hand yet.
- Demo, by hand: `deploy/demo_first_setup.py` runs the page against the fake Canvas in a
  throwaway home that starts not connected. Its paced first sync (all current courses, 46
  requests) took 15.7 s in a scratch run; with past terms ticked (89 requests) 31.9 s.

## Tests that would fail if the feature broke

Checked by opening each hole on purpose and running the tests, then restoring the code:

- R9 and R10, against the last-sync, setup-fixes and web-settings tests: Connect jumps to Terms -> 1 fails;
  Settings' Save moves on -> 1; no "Setup complete" -> 2; OCR turned on where it cannot run -> 1;
  this page's key banner gone -> 1; a new address every launch -> 2; the bar does not move -> 2;
  Open folder opens another folder -> 1; every tab during setup -> 1; tabs hidden on the public
  demo -> 1; no banner for a bad sync -> 4; the banner repeats this page's own failure -> 1; a
  later failure hidden -> 1; a scheduled sync's rejected key ignored -> 1; a reconnect keeps the
  old rejection -> 1; a missing course list counts as done -> 1, and shows "Setup complete" -> 1; a
  cut-off sync looks running -> 1; a failed record write stops the sync -> 1; erase keeps the
  record -> 1; erase hides the file list -> 1
- no CSRF check -> 2 tests fail
- no Origin check -> 1 test fails
- POST allowed on every route -> 3 tests fail
- the public demo given a sync -> 1 test fails
- no scheduler lock -> 2 tests fail
- slice (f), each against `test_s3_10_web_setup.py`: no CSRF check -> 3 fail; no Origin check ->
  3 fail; the public demo given Setup -> 2 fail; forged course ids accepted -> 1 fails; the
  running total not from `total_for` -> 2 fail; saving drops the schedule setting -> 1 fails
