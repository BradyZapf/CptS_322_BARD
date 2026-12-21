# S3-13 Semantic search: search by meaning: validation

Done means all of these are true. The pull request template has the checklist to tick.

- `pytest code/backend/tests/test_s3_13_semantic_search.py` passes with no skips
- `pytest` (everything) still passes, including every S1-04, S2-08 and S2-09 search test unchanged
- `ruff check .` is clean
- `python scripts/check_traceability.py` passes (rows for `test_s3_13_semantic_search` and
  `searching_by_meaning`)
- CI's `semantic` job passes: the real model is downloaded with `canvas-getter semantic download` and
  `pytest -m real_model` passes on Ubuntu
- `python scripts/eval_search.py` results for the real model are recorded in
  `docs/Reports/03_TestPlan.md` (TC-12)
- Tried by hand: `pip install .[semantic]` (now plain `pip install .`, #132), `canvas-getter semantic
  download`, `canvas-getter sync`, then `canvas-getter search` with a paraphrase, `--exact`, and the web page with
  and without the checkbox
- Without fastembed or the model: `canvas-getter sync` and `canvas-getter search` work as before and say how to
  fix it
- #132: the installed app loads fastembed and the model (`Canvas Getter semantic download`, then
  `Canvas Getter semantic status` says "Search by meaning is on"), checked with the Linux bundle in a
  temporary home folder; the setup page's automatic download and its failure line are tested in
  `test_s3_10_web_settings.py` (S3-10 R6)

## Done-when checks mapped to tests

All in `code/backend/tests/test_s3_13_semantic_search.py`.

### S3-13b passages
- Long page -> several passages under the limit -> `test_a_long_page_splits_into_several_passages_under_the_limit`
- Short item -> one passage -> `test_a_short_item_is_one_passage`, `test_an_item_with_only_a_heading_is_still_one_passage`
- No empty passages -> `test_no_passage_is_empty_even_with_blank_lines_and_empty_headings`
- Headings stay with their text -> `test_headings_stay_with_their_text_and_are_never_a_passage_alone`
- Never mid-sentence, one sentence of overlap -> `test_passages_end_at_a_sentence_and_overlap_by_one_sentence`, `test_a_single_sentence_longer_than_the_limit_is_cut_at_a_space`
- Same passages twice -> `test_splitting_twice_gives_the_same_passages`
- HTML bodies become words -> `test_html_from_canvas_is_turned_into_words_and_headings`
- Each passage points to its item and file -> `test_each_passage_points_to_its_item_and_file`

### S3-13c vector index
- First sync embeds every passage (the sync wiring) -> `test_the_first_sync_embeds_every_passage`
- Unchanged sync embeds nothing -> `test_a_second_sync_with_no_changes_embeds_nothing`
- Changed item re-embedded, old vectors gone -> `test_a_changed_item_is_embedded_again_and_its_old_vectors_are_gone`, `test_a_replaced_file_leaves_no_vectors_of_its_old_text`
- No orphan vectors -> `test_vectors_of_an_item_gone_from_the_keyword_index_are_removed`
- Model change rebuilds -> `test_another_model_rebuilds_the_whole_index_instead_of_mixing_vectors`, `test_a_vector_index_built_by_another_model_is_reported_until_rebuilt`
- Rebuild command -> `test_canvas_getter_semantic_rebuild_embeds_the_whole_archive_again`, `test_canvas_getter_semantic_rebuild_without_an_archive_or_model_says_why`
- Model missing, sync still passes and says how -> `test_without_the_model_the_sync_works_and_says_how_to_turn_it_on`, `test_a_default_sync_with_no_model_downloaded_says_search_by_meaning_is_off`
- Progress shows the step -> `test_the_sync_progress_shows_the_embedding_step`
- Failure partway -> `test_embedding_that_fails_partway_keeps_the_sync_and_what_was_embedded`
- Erase removes it -> `test_erase_removes_the_vector_index`
- Downloaded only on request -> `test_loading_the_model_never_downloads_and_says_how_to_get_it`, `test_canvas_getter_semantic_download_is_the_one_command_that_downloads`, `test_canvas_getter_semantic_download_without_the_extra_says_how_to_install`, `test_canvas_getter_semantic_download_that_fails_says_why`, `test_without_the_extra_search_by_meaning_is_off_with_the_install_hint`, `test_a_downloaded_model_is_loaded_from_the_model_folder`, `test_canvas_getter_semantic_status_says_whether_it_is_on`

### S3-13d hybrid search
- No shared words, found by meaning -> `test_a_query_with_no_shared_words_finds_the_passage_by_meaning`
- Exact phrase first -> `test_an_exact_phrase_still_ranks_first`
- Keyword-only gives today's results -> `test_exact_mode_gives_the_keyword_results_unchanged`, `test_canvas_getter_search_exact_is_keyword_only`
- Real passages, labelled -> `test_a_meaning_match_shows_the_real_passage_text`, `test_a_long_meaning_snippet_is_shortened_at_a_word`, `test_a_result_found_both_ways_says_so_and_keeps_its_keyword_snippet`, `test_canvas_getter_search_is_hybrid_and_labels_how_each_result_matched`
- No padding -> `test_a_question_the_archive_cannot_answer_still_gets_nothing`
- Odd queries -> `test_odd_queries_never_crash_and_leave_the_index_intact`, `test_an_unknown_mode_is_refused`, `test_search_flags_cannot_be_combined`
- Fallback with one line -> `test_with_no_vector_index_hybrid_falls_back_to_keyword_search_and_says_why`, `test_without_the_model_search_is_keyword_only_and_says_why`, `test_canvas_getter_search_without_the_model_shows_keyword_results_and_one_line`, `test_canvas_getter_search_meaning_with_the_model_off_says_why_and_fails`, `test_a_model_that_fails_on_a_query_still_gives_the_keyword_results`
- Query embedded locally -> `test_the_query_is_embedded_by_the_local_embedder_only`
- NFR-04 -> `test_hybrid_search_over_five_thousand_passages_is_under_one_second`, `test_similarities_are_cosines_with_numpy_or_plain_python`

### S3-13e web page and MCP
- Web: by meaning, with link and label -> `test_the_web_page_finds_a_result_by_meaning_with_a_link_and_its_match_kind`
- Web: exact toggle -> `test_the_web_exact_words_toggle_gives_keyword_only_results`
- Web: off note -> `test_the_web_page_says_when_search_by_meaning_is_off`
- Web: escaping (plus every S2-09 test) -> `test_a_meaning_snippet_with_html_is_shown_as_text_on_the_web_page`
- MCP -> `test_the_mcp_search_tool_returns_the_passage_found_by_meaning_with_its_source`, `test_the_mcp_search_tool_offers_the_exact_flag`

### S3-13f evaluation
- The set -> `test_the_evaluation_set_is_hand_written_and_complete`
- Hybrid beats keyword on paraphrases, as good on exact terms, no padding (fake) -> `test_with_the_fake_model_hybrid_beats_keyword_on_paraphrases`, `test_with_the_fake_model_hybrid_is_as_good_as_keyword_on_exact_terms`, `test_with_the_fake_model_no_answer_queries_get_nothing`
- The script -> `test_the_evaluation_script_prints_the_numbers`
- The floor, real model (CI `semantic` job) -> `test_with_the_real_model_hybrid_beats_keyword_and_keeps_the_floor`
