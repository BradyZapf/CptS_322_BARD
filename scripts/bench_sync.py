"""Benchmark a full fake-course sync with measured Canvas-like latency.

This never contacts Canvas. It uses the hand-written FakeCanvas and reports wall time plus
request, download, extraction, OCR, and quota-wait buckets. Run with the repository venv:

    .venv/bin/python scripts/bench_sync.py --workers 1
    .venv/bin/python scripts/bench_sync.py --workers 4
    .venv/bin/python scripts/bench_sync.py --workers 8
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).parents[1] / "code" / "backend" / "tests"))

from canvas_getter.models import CourseFile  # noqa: E402
from canvas_getter.sync import SyncCoursework  # noqa: E402
from fakes import FakeCanvas, text_pdf  # noqa: E402

REQUEST_LATENCY = 0.150
DOWNLOAD_RATE = 1_000_000
COURSE_COUNT = 6
PAGES_PER_COURSE = 25
ASSIGNMENTS_PER_COURSE = 25
FILES_PER_COURSE = 50


class LatencyCanvas(FakeCanvas):
    """FakeCanvas with request latency and timing buckets."""

    def __init__(self) -> None:
        super().__init__()
        self.buckets: Counter[str] = Counter()
        self.bucket_seconds: Counter[str] = Counter()

    def _answer(self, request):  # type: ignore[no-untyped-def]
        path = urlparse(request.url or "").path
        started = time.perf_counter()
        time.sleep(REQUEST_LATENCY)
        response = super()._answer(request)
        elapsed = time.perf_counter() - started
        if path.endswith("/download"):
            self.buckets["downloads"] += 1
            data = response[2]
            self.bucket_seconds["request latency"] += elapsed
            if isinstance(data, bytes):
                transfer = len(data) / DOWNLOAD_RATE
                time.sleep(transfer)
                self.bucket_seconds["downloads"] += transfer
        elif "/api/" in path:
            self.buckets["listing calls"] += 1
            self.bucket_seconds["listing calls"] += elapsed
        return response


def build_canvas() -> LatencyCanvas:
    canvas = LatencyCanvas()
    for course_number in range(1, COURSE_COUNT + 1):
        course = canvas.course(course_number)
        for page_number in range(PAGES_PER_COURSE):
            course.page(f"Page {course_number}-{page_number}")
        for assignment_number in range(ASSIGNMENTS_PER_COURSE):
            course.assignment(f"Assignment {course_number}-{assignment_number}")
        for file_number in range(FILES_PER_COURSE):
            if file_number < 10:
                data = text_pdf(f"Course {course_number} file {file_number}")
                name = f"file-{course_number}-{file_number}.pdf"
            else:
                data = b"x" * 256_000
                name = f"file-{course_number}-{file_number}.bin"
            course.file(name, data)
    return canvas


def run(workers: int) -> None:
    canvas = build_canvas()
    original_extract = CourseFile.extract_text
    extraction_seconds = 0.0

    def timed_extract(file: CourseFile, path: Path) -> bool:
        nonlocal extraction_seconds
        started = time.perf_counter()
        try:
            return original_extract(file, path)
        finally:
            extraction_seconds += time.perf_counter() - started

    CourseFile.extract_text = timed_extract  # type: ignore[method-assign]
    try:
        with tempfile.TemporaryDirectory(prefix="canvas-getter-bench-") as directory:
            started = time.perf_counter()
            with canvas:
                connection = canvas.connection()
                sync = SyncCoursework(connection, directory, max_workers=workers)
                report = sync.sync()
            wall = time.perf_counter() - started
    finally:
        CourseFile.extract_text = original_extract  # type: ignore[method-assign]

    sleeps = sum(canvas.waits)
    print(f"workers: {workers}")
    print(f"courses: {COURSE_COUNT}, files: {COURSE_COUNT * FILES_PER_COURSE}, "
          f"pages/assignments: {COURSE_COUNT * (PAGES_PER_COURSE + ASSIGNMENTS_PER_COURSE)}")
    print(f"wall time: {wall:.2f}s")
    print(f"listing calls: {canvas.buckets['listing calls']} "
          f"({canvas.bucket_seconds['listing calls']:.2f}s measured)")
    print("pagination calls: 0 (FakeCanvas returns each list in one page)")
    print(f"downloads: {canvas.buckets['downloads']} "
          f"({canvas.bucket_seconds['downloads']:.2f}s transfer, "
          f"{canvas.bucket_seconds['request latency']:.2f}s request latency)")
    print(f"extraction: {extraction_seconds:.2f}s")
    print("OCR: 0.00s (not installed or requested by this benchmark)")
    print(f"quota/retry sleeps: {sleeps:.2f}s")
    print(f"saved entries: {len(report.entries)}, missed: {len(report.missed)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=1)
    run(parser.parse_args().workers)
