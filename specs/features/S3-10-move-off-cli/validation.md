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

The Gherkin scenarios "Connect from the page" and "Erase from the page" belong to slices (b)
and (e) and are not tested yet.

## Tests that would fail if the feature broke

Checked by opening each hole on purpose and running the tests, then restoring the code:

- no CSRF check -> 2 tests fail
- no Origin check -> 1 test fails
- POST allowed on every route -> 3 tests fail
- the public demo given a sync -> 1 test fails
- no scheduler lock -> 2 tests fail
