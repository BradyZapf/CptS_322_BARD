# S1-01 Connect a Canvas account: validation

Done means all of these are true. The pull request template has the checklist to tick.

- `pytest code/backend/tests/test_s1_01_connect.py` passes: no skips left for S1-01
- `pytest` (everything) still passes
- `ruff check .` is clean
- Every acceptance criterion in requirements.md is ticked
- Tried by hand with the CLI where the story has a command
- Pull request reviewed by one teammate, linked to the issue (`Closes #N`), then merged
- AI use, if any, written in the pull request

## #17 connect error handling

- A rejected token prints "Canvas rejected that token." and saves nothing:
  `test_a_rejected_token_prints_the_rejection_and_saves_nothing`.
- Canvas out of reach (ConnectionError, Timeout) returns 1, says so, never says "rejected", and
  saves nothing: `test_unreachable_canvas_on_first_connect_saves_nothing`,
  `test_a_timeout_says_canvas_could_not_be_reached_and_saves_nothing`.
- A 403 or 500 does not crash and saves nothing: `test_a_403_or_500_does_not_crash_and_saves_nothing`.
- The address is cut down to the Canvas site, and anything that is not a web address (or an
  empty token) is refused before Canvas is asked:
  `test_the_address_is_cut_down_to_the_canvas_site`,
  `test_an_address_that_is_not_a_canvas_site_is_refused_before_asking_canvas`,
  `test_an_empty_token_is_refused_before_asking_canvas`.
