# S2-E Keep the archive and config private: validation

Done means all of these are true. The pull request template has the checklist to tick.

- `pytest code/backend/tests/test_s2_e_archive_private.py` passes: no skips left for S2-E
- `pytest` (everything) still passes
- `ruff check .` is clean
- `python scripts/check_traceability.py` passes (the feature and test files are in the matrix)
- Every acceptance criterion in requirements.md is ticked
- Pull request reviewed by one teammate, linked to the issue (`Closes #59`), then merged
- AI use, if any, written in the pull request

## Done-when checks mapped to tests

- New archive is `0700` -> `test_sync_makes_a_new_archive_owner_only`
- Loose archive tightened, said once -> `test_sync_tightens_a_loose_archive_and_says_so_once`
- No notice for a new archive -> `test_sync_does_not_announce_tightening_for_a_new_archive`
- Config folder `0700`, and loose one tightened -> `test_saving_config_makes_the_folder_owner_only`,
  `test_saving_config_tightens_a_loose_existing_folder`
- Already-private folder left alone -> `test_secure_dir_leaves_an_already_private_folder_alone`
- Windows only creates the folder -> `test_secure_dir_on_windows_only_creates_the_folder`
- The sync wiring is load-bearing -> `test_wiring_secure_dir_into_sync_is_load_bearing`
