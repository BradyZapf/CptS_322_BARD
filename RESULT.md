# Result

## Benchmark

Offline benchmark: six fake courses, 300 files, 300 pages or assignments, and 150 ms per request.

- One worker: 232.92 seconds
- Four workers: 65.76 seconds, 167.16 seconds faster, 71.8 percent lower wall time
- Eight workers: 39.76 seconds, 193.16 seconds faster, 82.9 percent lower wall time
- Listing calls: 788, about 119 seconds measured per run
- Downloads: 300, 61.48 seconds transfer time and about 45 seconds request latency
- Saved entries: 600, missed: 0

The fake HTTP adapter serializes some callback work, so real concurrent network requests may differ.
The benchmark is consistent for comparing worker counts.

## Changes

- Added a bounded file download pool with four workers by default and a `max_workers` setting.
- Kept writes, extraction, indexing, progress, and report updates in Canvas order.
- Made the quota tracker thread-safe and shared by all Canvas clients from one connection.
- Treated rate-limit 403 responses without a quota header as zero remaining.
- Set Canvas list requests to `per_page=100`.
- Added tests for parallel downloads, deterministic report order, shared quota waits, and 403 backoff.
- Added `scripts/bench_sync.py` for repeatable offline measurements.

## Verification

- `ruff check .`: passed
- `python scripts/check_traceability.py`: passed
- `pytest -q`: 363 passed in 199.88 seconds
- Benchmarks at 1, 4, and 8 workers: passed

## Draft PR description

### Summary

Speed up `bard sync` without weakening Canvas rate-limit handling. Changed files download through a
bounded four-worker pool while local writes, extraction, indexing, progress, and report entries stay
deterministic. Canvas list requests now use `per_page=100`, and a shared thread-safe quota tracker
coordinates low-quota and rate-limit 403 backoff. Added offline latency measurements and regression tests.

### Checks

- [x] 363 tests pass
- [x] Ruff passes
- [x] Traceability check passes
- [x] Benchmark passes with 1, 4, and 8 workers

### Decision

The default remains four download workers. Eight workers was faster in the fake benchmark, but four
keeps the default bounded and limits concurrent Canvas requests.
