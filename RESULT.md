# Result

## Benchmark

The benchmark uses six hand-written fake courses, 300 files, and 300 pages or assignments.
Each request adds 150 ms. Binary downloads add 1 MB/s transfer time.

- Before, serial sync: 576.01 seconds
- After, four download workers: 490.15 seconds
- Change: 85.86 seconds faster, 14.9 percent lower wall time
- Canvas API and listing calls: 788, measured request time about 118.84 seconds
- Pagination calls: 0 because this fake returns each list in one page
- Downloads: 300, simulated transfer time 61.48 seconds
- Text extraction: 0.10 seconds
- OCR: 0 seconds, not requested by this benchmark
- Quota and retry sleeps: 0 seconds

The fake HTTP adapter serializes some callback work, so the benchmark understates the gain from
real concurrent network requests. The report is still useful for comparing this fake consistently.

## Changes

- Added a bounded file download pool with four workers by default and a `max_workers` setting.
- Kept writes, extraction, indexing, progress, and report updates in Canvas order.
- Made the quota tracker thread-safe and shared by all Canvas clients from one connection.
- Treat rate-limit 403 responses without a quota header as zero remaining, so the next request backs off.
- Set Canvas list requests to `per_page=100`.
- Added tests for parallel downloads, deterministic report order, shared quota waits, and rate-limit 403 backoff.
- Added `scripts/bench_sync.py` for repeatable offline measurements.

## Quota math and risks

Canvas's documented bucket values were not verified against a live account here. The existing code
recalls about 700 units, a leak near 10 units per second, and request costs that vary by endpoint.
The implementation keeps `LOW_QUOTA=100`, waits `(100 - remaining) / 10 + 0.5` seconds, and caps
the wait at 10 seconds. A rate-limit 403 is recorded as zero remaining. The pool shares one tracker,
so workers do not each maintain an independent quota estimate.

The main remaining risk is endpoint cost variation. The pool is limited to four workers, and all
local work stays serial. No Canvas writes or model contract changes were made.

## Verification

- `pip install -e ".[dev]"`: passed
- Baseline suite: 360 passed
- Final `pytest -q`: 363 passed in 352.35 seconds
- `ruff check .`: passed
- `python scripts/check_traceability.py`: passed

## Draft PR description

Speed up `bard sync` without weakening Canvas rate-limit handling. Changed files download through a
bounded four-worker pool while local writes, extraction, indexing, progress, and report entries stay
deterministic. Canvas list requests now use `per_page=100`, and a shared thread-safe quota tracker
coordinates low-quota and rate-limit 403 backoff. Added offline latency benchmark and regression tests.
All 363 tests, Ruff, and traceability checks pass.
