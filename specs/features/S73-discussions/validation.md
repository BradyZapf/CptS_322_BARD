# S73 Discussions sync: validation

Done means all of these are true.

- `pytest code/backend/tests/test_s73_discussions.py` passes
- `pytest` (everything) still passes
- `ruff check .` is clean
- `python scripts/check_traceability.py` passes (rows added for the new feature and test files)
- Every acceptance criterion in `requirements.md` is covered by a test:
  - course topic saved with message and replies -> `test_a_course_topic_is_saved_with_its_message_and_replies`
  - a classmate's phrase is searchable -> `test_a_phrase_only_a_classmate_wrote_is_found_by_search`
  - nested replies keep their thread -> `test_nested_replies_keep_their_thread_in_the_saved_file`,
    `test_to_text_holds_the_topic_message_and_its_replies_in_thread_order`
  - anonymous reply, no guessed name -> `test_an_anonymous_reply_is_saved_without_inventing_a_name`
  - group topic saved, says which group -> `test_a_group_topic_is_saved_and_says_which_group_it_came_from`,
    `test_to_text_names_the_group_for_a_group_topic`
  - empty group is not an error -> `test_a_group_with_no_discussions_adds_nothing_and_is_not_an_error`
  - hidden-reply topic kept and reported -> `test_a_topic_that_hides_replies_keeps_its_message_and_is_reported`,
    `test_to_text_of_a_blocked_topic_keeps_the_message_and_says_replies_are_unavailable`
  - a blocked topic never requests its replies -> `test_a_blocked_topic_never_requests_its_replies`
  - switched-off tab does not stop the course -> `test_a_switched_off_discussions_tab_does_not_stop_the_rest_of_the_course`
  - announcements not synced twice -> `test_an_announcement_is_not_saved_again_as_a_discussion`
  - attachments download like any file -> `test_a_file_linked_inside_a_reply_downloads_like_any_other_file`,
    `test_a_word_file_linked_inside_a_topic_message_is_downloaded`
  - GET only -> `test_syncing_discussions_sends_only_get_requests`
- No test file or fixture holds a real Canvas discussion; all fake data is built in the test code
  (`tests/fakes.py`).
- Export anonymisation (#74) is out of scope and only noted in the plan.
- Pull request reviewed by one teammate, linked to issue #73, then merged.
