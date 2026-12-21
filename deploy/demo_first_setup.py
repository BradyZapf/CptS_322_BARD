"""Try Canvas Getter's first-time setup as a brand-new student, with made-up data only (#132).

    .venv/bin/python deploy/demo_first_setup.py            # opens the page in your browser
    .venv/bin/python deploy/demo_first_setup.py --no-browser --port 5055

Runs the real web page (canvas-getter-web) in a throwaway Canvas Getter home that starts NOT connected, against
the hand-written fake Canvas from code/backend/tests/fakes.py. Nothing here talks to a real
Canvas or touches ~/Canvas Getter or ~/.canvas-getter: the fake answers every Canvas request in this process, the
computer's scheduler is never changed (automatic sync is only recorded), no model is downloaded
(the Settings step's downloads are pretend),
and the throwaway folder is deleted when you stop it with Ctrl-C.

The fake Canvas answers a little slowly while a sync runs (DEMO_DELAY a request), so the first
sync takes about 15 to 20 seconds and its progress bar visibly fills in, as a real one would;
the real app and the tests have no delay. --delay 0 turns it off.

On the Connect step, use the Canvas address and demo token this script prints. The "Get my
token" link points at the fake address, so it does not open a real page.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import sys
import tempfile
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_TOKEN = "demo-token-not-real-1234"
DEMO_DELAY = 0.6  # seconds per fake Canvas answer while a sync runs (#132: progress you can see)
# What the pretend downloads count up to, so their progress looks like the real ones
DEMO_SIZES_MB = {"ocr": 1700, "meaning": 67}


def _throwaway_home() -> Path:
    """A fresh folder for the demo's archive, config, models and scheduler files. Set before
    canvas-getter is imported, because canvas-getter reads CANVAS_GETTER_HOME and CANVAS_GETTER_CONFIG when it is imported."""
    tmp = Path(tempfile.mkdtemp(prefix="canvas-getter-demo-"))
    os.environ["CANVAS_GETTER_HOME"] = str(tmp / "Canvas Getter")
    os.environ["CANVAS_GETTER_CONFIG"] = str(tmp / ".canvas-getter" / "config.json")
    os.environ["CANVAS_GETTER_MODEL_DIR"] = str(tmp / ".canvas-getter" / "models")
    os.environ["HF_HOME"] = str(tmp / ".cache" / "huggingface")
    os.environ["HF_HUB_OFFLINE"] = "1"  # nothing is downloaded from Hugging Face in the demo
    return tmp


def build_courses(fc) -> None:  # noqa: ANN001  (FakeCanvas, imported late)
    """Made-up courses over five terms, including a Winter term. Every name here is invented."""
    from fakes import text_pdf

    soon = datetime.now(timezone.utc).replace(microsecond=0)

    def course(n: int, code: str, name: str, term: str, active: bool):  # noqa: ANN202
        c = fc.course(n, term=term, active=active)
        c.code, c.name = code, name
        return c

    bio = course(1, "DEMO-BIO-106", "Introductory Biology", "2026 Spring", True)
    for week in range(1, 7):
        bio.file(f"lecture-{week:02d}.pdf", text_pdf(f"Biology lecture {week}: cells and energy") * 30)
    bio.assignment("Lab report 3", due=soon + timedelta(days=3))
    bio.announcement("Greenhouse lab moved", "<p>The greenhouse lab moves to Thursday.</p>")

    cs = course(2, "DEMO-CPTS-322", "Software Engineering", "2026 Spring", True)
    cs.page("Syllabus", "<p>Weekly sprints, a team project and a final demo.</p>")
    slides = [cs.file(f"sprint-{n}.pdf", text_pdf(f"Sprint {n} planning slides") * 50, listed=False)
              for n in range(1, 4)]
    cs.module("Sprint slides", slides)
    cs.assignment("Sprint 2 retrospective", due=soon + timedelta(days=6))

    winter = course(3, "DEMO-HIST-105", "World History (winter session)", "2026 Winter", False)
    winter.file("reading-packet.pdf", text_pdf("Readings for the winter session") * 80)
    winter.page("Final essay", "<p>Due on the last day of the session.</p>")

    fall = course(4, "DEMO-MATH-171", "Calculus I", "2025 Fall", False)
    for n in range(1, 4):
        fall.file(f"worksheet-{n}.pdf", text_pdf(f"Calculus worksheet {n}") * 20)
    course(5, "DEMO-ENGL-101", "College Composition", "2025 Fall", False).page(
        "Essay guide", "<p>Thesis, evidence, analysis.</p>")

    summer = course(6, "DEMO-STAT-212", "Statistics", "2025 Summer", False)
    summer.file("formula-sheet.pdf", text_pdf("Mean, variance and standard deviation") * 10)


def paced(answer, syncing, delay: float, sleep=None):  # noqa: ANN001, ANN201
    """#132: the fake Canvas's answer function, slowed by `delay` seconds while `syncing()` is
    true (the demo's first sync), and as fast as ever otherwise (connecting, the course scan)."""
    import time
    sleep = sleep or time.sleep

    def answer_slowly(request):  # noqa: ANN001, ANN202
        if delay > 0 and syncing():
            sleep(delay)
        return answer(request)
    return answer_slowly


def only_the_demo_canvas(answer, url: str):  # noqa: ANN001, ANN201
    """Any address but the demo's is "could not reach", as a mistyped one is in the real app;
    the fake itself raises an error meant for tests."""
    import requests

    def answer_or_unreachable(request):  # noqa: ANN001, ANN202
        if not (request.url or "").startswith(url + "/"):
            raise requests.ConnectionError("the demo only has its own made-up Canvas")
        return answer(request)
    return answer_or_unreachable


def only_inside(home: Path, check):  # noqa: ANN001, ANN201
    """The folder step accepts only folders in the throwaway home. Otherwise someone trying the
    demo could pick their real archive, and its pretend sync or Erase would run on it."""
    from canvas_getter.archive_folder import Checked

    def check_inside(text: str):  # noqa: ANN202
        checked = check(text)
        if checked.path is not None and not checked.path.is_relative_to(home.resolve()):
            return Checked(checked.path, problem=f"This demo only saves inside {home}, so it can "
                                                 "never touch your real files.",
                           suggestion=home / "My coursework")
        return checked
    return check_inside


def _no_real_scheduler() -> None:
    """Automatic sync on the demo page is recorded, never put in the computer's scheduler."""
    from canvas_getter import schedule

    state = {"every": "off"}
    schedule.enable = lambda every: state.update(every=every)  # type: ignore[assignment]
    schedule.disable = lambda: state.update(every="off")  # type: ignore[assignment]
    schedule.status = lambda: f"{state['every']} (demo: not really scheduled)"  # type: ignore[assignment]


def _fake_models(server) -> None:  # noqa: ANN001  (WebServer, imported late)
    """The downloads are pretend in the demo: a few progress lines, no network, and afterwards
    the part shows as downloaded (a made-up engine stands in for the model). Search by meaning's
    starts by itself after connecting, as in the real app (#132)."""
    import time

    from canvas_getter import ocr, search_index, sync
    from canvas_getter.web import extras
    from fakes import FakeEmbedder, FakeOcr

    have = {"ocr": False, "meaning": False}

    def pretend(kind):  # noqa: ANN001, ANN202
        total = DEMO_SIZES_MB[kind]

        def download(say, progress):  # noqa: ANN001, ANN202
            say(f"Downloading (demo: nothing is really downloaded, about {total} MB pretended)...")
            steps = 8
            started = time.monotonic()
            for n in range(1, steps + 1):
                time.sleep(1)
                progress(extras.progress_text(total * n // steps, total, started - 3, 0)
                         + " (demo)")
            say("Checking that it works... (demo)")
            time.sleep(1)
            progress("")
            have[kind] = True
            return True
        return download

    server.download_job = extras.DownloadJob({kind: pretend(kind) for kind in extras.KINDS})
    extras.ocr_status = lambda: extras.READY if have["ocr"] else extras.NO_MODEL
    extras.meaning_status = lambda: extras.READY if have["meaning"] else extras.NO_MODEL

    def embedder():  # noqa: ANN202
        return (FakeEmbedder(), "") if have["meaning"] else (None, "Search by meaning: not downloaded yet")
    search_index.load_embedder = embedder
    sync.load_embedder = embedder
    ocr.find_engine = lambda: FakeOcr() if have["ocr"] else ocr.MissingOcr(ocr.MODEL_HINT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=5055)
    parser.add_argument("--no-browser", action="store_true", help="only print the address")
    parser.add_argument("--delay", type=float, default=DEMO_DELAY,
                        help="seconds per fake Canvas answer during a sync (0: as fast as possible)")
    args = parser.parse_args(argv)

    tmp = _throwaway_home()
    # Closing the terminal or `kill` stops it the same way as Ctrl-C, so the folder is deleted.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.path[:0] = [str(ROOT / "code" / "backend" / "src"),
                    str(ROOT / "code" / "backend" / "tests")]
    from canvas_getter import schedule
    from canvas_getter.user import User
    from canvas_getter.web.server import WebServer
    from fakes import URL, FakeCanvas

    schedule.home_dir = lambda: tmp  # the sync lock and schedule state stay in the throwaway home
    _no_real_scheduler()
    try:
        fc = FakeCanvas(token=DEMO_TOKEN)
        server = None
        # set before the fake starts: it registers its answer function when it is entered
        fc._answer = paced(only_the_demo_canvas(fc._answer, URL), lambda: server is not None and server.sync_job is not None
                           and server.sync_job.state == "running", args.delay)
        with fc:
            build_courses(fc)
            user = User(tmp / "Canvas Getter", tmp / ".canvas-getter" / "config.json")
            server = WebServer(user.storage_path, port=args.port, user=user)
            server.check_folder = only_inside(tmp, server.check_folder)
            _fake_models(server)
            url = server.url()
            print("Canvas Getter first-time setup demo (made-up courses, nothing real)\n")
            print(f"  Open:            {url}")
            print(f"  Canvas address:  {URL}")
            print(f"  Demo token:      {DEMO_TOKEN}")
            print(f"  Throwaway home:  {tmp}  (deleted when you stop)\n")
            print("Press Ctrl-C to stop.")
            if not args.no_browser:
                threading.Timer(1.0, webbrowser.open, args=(url,)).start()
            try:
                server.run()
            except KeyboardInterrupt:
                pass
    finally:
        # a second Ctrl-C or kill while cleaning up must not leave the folder behind
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        shutil.rmtree(tmp, ignore_errors=True)
        print("\nStopped; the throwaway home was deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
