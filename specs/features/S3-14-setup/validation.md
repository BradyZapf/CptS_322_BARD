# S3-14 First-run setup and automatic sync: validation

Done means all checks below pass without a real Canvas account, real token, downloaded
coursework, or installed scheduler entry. (The setup speed probe downloads at most one file in
real use, only after the user consents and only a file the user's choices would already sync;
the tests fake that download, so the checks download nothing real.)

- `test_s3_14_setup.py` proves all-term setup listing, a sync-style count/size estimate, blocked
  estimates as unknown, and that every course is scanned with per-course progress (no cap).
- It proves the speed probe downloads exactly one file, the smallest the user's choices would
  sync, never a file in an unchosen course, nothing when `files` is off, and that the estimate
  is marked measured only when a rate was supplied.
- It proves `total_for` sums the selected courses' files, bytes, and time and flags an unknown
  course as a lower bound.
- It proves choices round-trip atomically, config files stay owner-only where POSIX modes apply,
  and an old config still gives current sync defaults.
- It proves a selected sync requests only the selected course, reports a selected-but-missing
  course, and does not request an unselected content endpoint.
- It proves Linux systemd, macOS launchd, and Windows schtasks entries use the absolute
  interpreter and contain no token; Linux log files are owner-only; missing interpreter status
  and `off` work; and scheduler subprocesses are faked.
- It proves Windows writes an XML task containing `<StartWhenAvailable>true</StartWhenAvailable>`
  and invokes schtasks with `/XML` and `/F`, so a run missed while the machine was off or asleep
  catches up (macOS launchd and the Linux user systemd timer with `Persistent=true` already do;
  the Linux crontab fallback does not, a documented limitation).
- It proves `enable` cleans up its unit files and `disable` removes them even when the scheduler
  command fails, so a failed schedule change leaves no dangling entry.
- It proves the scheduler's lock rejects an overlap and quiet sync has no live progress output.
- `pytest`, `ruff check .`, and `python scripts/check_traceability.py` pass.
- `git diff origin/main` contains no token-like value, generated attribution, or hidden agent-configuration path.

## Done-when checks mapped to tests

- All-term setup, sync-style estimate, blocked estimate, and the full-scan progress pass ->
  `test_available_courses_reads_all_terms_and_estimate_uses_sync_discovery`,
  `test_blocked_file_list_is_unknown_not_zero`, `test_estimate_all_scans_every_course_and_reports_progress`
- Speed probe (one in-scope file, scope limits, measured flag) ->
  `test_measure_rate_downloads_one_in_scope_file_the_largest_under_the_cap`,
  `test_measure_rate_skips_a_course_the_user_did_not_choose`,
  `test_measure_rate_is_none_when_files_is_not_a_chosen_part`,
  `test_estimate_all_marks_times_measured_only_with_a_rate`,
  `test_cli_setup_probe_downloads_one_file_when_accepted`
- Running total across selected courses ->
  `test_total_for_sums_selected_courses_and_flags_unknowns`
- Choices, old config, and selected-sync wiring ->
  `test_choices_round_trip_without_changing_the_saved_token`,
  `test_an_old_config_without_choices_keeps_todays_sync_defaults`,
  `test_selected_sync_skips_unchosen_courses_and_reports_a_missing_choice`
- Part selection and submissions-only sync ->
  `test_a_part_that_is_not_chosen_is_never_requested_from_canvas`,
  `test_submissions_can_be_selected_without_saving_assignment_text`
- Scheduler entries, failure, status, off, lock, and quiet output ->
  `test_linux_schedule_writes_owner_only_files_without_a_token`,
  `test_scheduler_failure_does_not_report_an_enabled_entry`,
  `test_enable_cleans_up_unit_files_when_systemctl_fails`,
  `test_disable_removes_unit_files_even_when_systemctl_fails`,
  `test_mac_and_windows_schedulers_use_the_absolute_interpreter`,
  `test_schedule_status_reports_a_missing_interpreter_and_off_removes_entry`,
  `test_quiet_sync_lock_rejects_an_overlapping_run`,
  `test_cli_quiet_sync_reports_an_overlap_without_calling_canvas`,
  `test_cli_quiet_sync_omits_live_progress_but_writes_coverage`

## #125 estimate and input fixes

- Probe file: `test_the_probe_file_is_the_largest_up_to_the_cap_or_else_the_smallest`,
  `test_the_probe_from_a_cached_scan_uses_the_same_rule`,
  `test_measure_rate_downloads_one_in_scope_file_the_largest_under_the_cap`.
- Round trip per file: `test_the_estimate_counts_a_round_trip_per_file_as_well_as_the_bytes`,
  `test_the_parallel_downloads_match_what_sync_really_uses`,
  `test_the_real_run_from_125_is_estimated_in_minutes_not_thousands_of_hours`,
  `test_retime_recomputes_durations_from_a_cached_estimate_without_rescanning`.
- Chosen courses only: `test_setup_lists_only_the_chosen_courses_in_the_estimate`.
- Input: `test_course_numbers_can_be_separated_by_commas_or_spaces` (5 inputs),
  `test_setup_asks_again_after_a_bad_answer_instead_of_quitting` (3 cases, scan runs once),
  `test_an_unknown_part_asks_again`.
