# S3-09 Rename BARD to Canvas Getter: validation

- `pytest code/backend/tests/test_s3_09_rename.py` passes
- `pytest` (everything), `ruff check .` and `python scripts/check_traceability.py` pass
- `git grep -i bard` finds only: `schedule.py`'s clean-up of old entries and its test, this spec,
  CONTRIBUTING and the README's history line, the ignore files, the repository and Docker image
  names, and the history documents
- The four installers build on GitHub
