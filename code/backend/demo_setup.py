"""Fast, offline demo of the S3-14 first-run setup flow (no real Canvas, no waiting).

Runs the real `canvas-getter setup` code against an in-memory FakeCanvas, so the scan, course picking,
running total, speed probe and saved choices all behave exactly as they would live, but return
instantly. For showing the feature; not a test and not part of the package.

    cd code/backend && ../../.venv/bin/python demo_setup.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "tests")

from canvas_getter import cli  # noqa: E402
from canvas_getter.user import User  # noqa: E402
from fakes import FakeCanvas, text_pdf  # noqa: E402


def build_fake_canvas(fc: FakeCanvas) -> None:
    """A few believable courses. Some keep files in the Files tab, one hides the tab and posts
    through modules (so the demo shows the sync-style discovery finding them anyway), one has
    no files at all."""
    # A normal course: files in the Files tab.
    cs322 = fc.course(1, term="2026 Fall")
    for week in range(1, 6):
        cs322.file(f"lecture-week{week}.pdf", text_pdf(f"CS322 week {week} notes") * 40)
    cs322.assignment("Project milestone 1")

    # A course that HIDES its Files tab but posts slides through modules. The Files list alone
    # would read zero here; the estimate finds them because it scans like sync.
    math = fc.course(2, term="2026 Fall").block("files")
    slides = [math.file(f"slides{n}.pdf", text_pdf(f"Math 220 slides {n}") * 80, listed=False)
              for n in range(1, 4)]
    math.module("Week 1", slides)

    # A big course (bytes make the running total interesting).
    phys = fc.course(3, term="2026 Fall")
    for lab in range(1, 9):
        phys.file(f"lab{lab}-manual.pdf", text_pdf(f"Physics lab {lab}") * 200)

    # A completed term and a files-free course, to show the term grouping and the "no files" case.
    fc.course(4, term="2026 Spring", active=False).page("Syllabus")


def main() -> int:
    with FakeCanvas() as fc:
        build_fake_canvas(fc)
        conn = fc.connection()
        with tempfile.TemporaryDirectory() as tmp:
            user = User(Path(tmp) / "Canvas Getter", Path(tmp) / ".canvas-getter" / "config.json")
            # A fake saved connection so save_choices' "connect first" guard passes. No real
            # token: this is the fake Canvas's address and a placeholder.
            user.config_file.parent.mkdir(parents=True, exist_ok=True)
            user.config_file.write_text('{"url": "https://canvas.fake", "token": "demo-not-real"}')
            # setup reads the token through load_connection(); point it at the fake connection.
            user.load_connection = lambda: conn  # type: ignore[method-assign]
            print("=== Canvas Getter first-run setup demo (fake Canvas, offline) ===\n")
            return cli.setup_choices(user)


if __name__ == "__main__":
    raise SystemExit(main())
