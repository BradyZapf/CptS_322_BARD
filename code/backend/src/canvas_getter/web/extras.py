"""OCR and search by meaning on the Setup page (#132).

**Search by meaning** is part of Canvas Getter: fastembed is a main dependency and the installer bundles
it, and there is no setting for it. Its model (about 67 MB) is downloaded once, in the
background, as soon as the user has connected to Canvas (the page starts it on connect and on
any setup step while it is missing), so it is ready for the first sync. If the download fails,
syncs and keyword search still work, and the Settings step says so with a retry.

**OCR** stays opt-in, because it needs PyTorch (gigabytes, never bundled):
- **Downloaded or not.** The model is fetched once, on request, by the same function
  `canvas-getter ocr download` uses (`ocr.download_and_check`), in the background, with its progress in
  MB and the time left. The page cannot install OCR's Python packages: without them (always in
  the installed app) it says in one sentence that OCR is not available in this version, with a
  Read more link, and never shows terminal steps; it cannot be downloaded or turned on there.
- **On or off.** A saved setting (`SyncChoices.ocr`), off by default. Downloading never turns
  it on, and the page says it is not recommended on laptops (#130).
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from canvas_getter import ocr, semantic

KINDS = ("ocr", "meaning")  # what the page can download
SWITCHES = ("ocr",)  # what has an on/off setting (search by meaning has none: always on)
IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"
NO_EXTRA, NO_MODEL, READY = "no-extra", "no-model", "ready"

REPO_URL = "https://github.com/BradyZapf/CptS_322_BARD"
OCR_README_ANCHOR = "reading-scanned-files-ocr"  # GitHub's id for README "## Reading scanned files (OCR)"
OCR_READ_MORE = f"{REPO_URL}#{OCR_README_ANCHOR}"

# What the page says when this copy of Canvas Getter cannot run search by meaning: only a broken install.
MEANING_MISSING_TEXT = semantic.INSTALL_HINT

Say = Callable[[str], None]
Downloader = Callable[[Say, Say], bool]  # (say a log line, set the progress line) -> worked


def installed_app() -> bool:
    """True when this is the installer's app (PyInstaller sets sys.frozen), not a Python install."""
    return bool(getattr(sys, "frozen", False))


def ocr_unavailable_text(app: bool) -> str:
    """#132: one plain sentence for a copy of Canvas Getter that cannot run OCR (its Python packages are
    missing: always so in the installed app). Never terminal steps: Read more (the README) has
    them for people who want to set it up from the code."""
    if app:
        return ("Reading scanned files is not available in this version of Canvas Getter yet. Everything "
                "else works; scanned files are kept and listed on the Coverage page.")
    return ("Reading scanned files is not available in this copy of Canvas Getter: its OCR parts are not "
            "installed. Everything else works; Read more says how to add them.")


SIZES = {"ocr": ocr.MODEL_DOWNLOAD_SIZE, "meaning": semantic.MODEL_DOWNLOAD_SIZE}


def ocr_status() -> str:
    """NO_EXTRA, NO_MODEL or READY. Looks on disk only; loads nothing."""
    if not ocr._extra_installed():
        return NO_EXTRA
    return READY if ocr.model_downloaded() else NO_MODEL


def meaning_status() -> str:
    try:
        import fastembed  # noqa: F401  (only to know whether it is there)
    except ImportError:
        return NO_EXTRA
    embedder, _ = semantic.load_embedder()
    return READY if embedder is not None else NO_MODEL


def status(kind: str) -> str:
    return ocr_status() if kind == "ocr" else meaning_status()


def progress_text(mb: int, total_mb: int, started: float, start_mb: int,
                  now: float | None = None) -> str:
    """#132: "640 of about 1700 MB, about 12 min left". The time left comes from the speed so
    far, once there is enough to tell."""
    mb = min(mb, total_mb)
    line = f"{mb} of about {total_mb} MB"
    elapsed = (time.monotonic() if now is None else now) - started
    got = mb - start_mb
    if elapsed >= 3 and got > 0 and mb < total_mb:
        seconds = (total_mb - mb) * elapsed / got
        line += (f", about {max(1, round(seconds / 60))} min left" if seconds >= 60
                 else ", less than a minute left")
    return line


def _folder_mb(folder: Path) -> int:
    """Whole MB of every file under `folder` (0 if it is not there yet)."""
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue  # renamed or removed while counting (a finished part file)
    return total // 1_000_000


def ocr_downloaded_mb() -> int:
    """How much of the OCR model is in the Hugging Face cache so far, counting the parts still
    downloading. 0 when the library is missing."""
    try:
        from huggingface_hub import constants
    except ImportError:
        return 0
    return _folder_mb(Path(constants.HF_HUB_CACHE) / ("models--" + ocr.OCR_MODEL.replace("/", "--")))


RETRY_BUTTON = "Click Download again; it picks up where it stopped."


def _watch(progress: Say, count_mb: Callable[[], int], total_mb: int,
           every: float) -> Callable[[], None]:
    """Count the bytes on disk every `every` seconds while a library downloads in silence, and
    say "N of about M MB, about K min left". Returns the function that stops it."""
    stop = threading.Event()
    started, start_mb = time.monotonic(), count_mb()

    def watch() -> None:
        while not stop.wait(every):
            progress(progress_text(count_mb(), total_mb, started, start_mb))

    watcher = threading.Thread(target=watch, name="canvas-getter-web-download-progress", daemon=True)
    watcher.start()

    def done() -> None:
        stop.set()
        watcher.join(every + 1)
        progress("")
    return done


def _download_ocr(say: Say, progress: Say, every: float = 1.0) -> bool:
    done = _watch(progress, ocr_downloaded_mb, ocr.MODEL_DOWNLOAD_MB, every)
    try:
        return ocr.download_and_check(say, again=RETRY_BUTTON) == 0
    finally:
        done()


def _download_meaning(say: Say, progress: Say, every: float = 1.0) -> bool:
    say(f"Downloading the search-by-meaning model ({semantic.MODEL_DOWNLOAD_SIZE}). This is the "
        "only time Canvas Getter downloads it; your coursework is not sent anywhere.")
    # the library says nothing while it downloads: count the bytes on disk
    done = _watch(progress, semantic.downloaded_mb, semantic.MODEL_DOWNLOAD_MB, every)
    try:
        where = semantic.download_model()
    except ImportError:
        say(MEANING_MISSING_TEXT)
        return False
    except Exception:  # a broken network, a full disk: say it plainly, keep the page up
        say("The download stopped. Check the internet connection, then click Retry download; "
            "syncs and search for your exact words work meanwhile.")
        return False
    finally:
        done()
    say(f"Done: the model is in {where}. The next sync makes your archive searchable by meaning.")
    return True


DOWNLOADERS: dict[str, Downloader] = {"ocr": _download_ocr, "meaning": _download_meaning}


class DownloadJob:
    """At most one download of each model at a time, and what it has said so far."""

    def __init__(self, downloaders: dict[str, Downloader] | None = None):
        self._downloaders = downloaders if downloaders is not None else DOWNLOADERS
        self._guard = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self.state = {kind: IDLE for kind in KINDS}
        self.lines: dict[str, list[str]] = {kind: [] for kind in KINDS}
        self.progress: dict[str, str] = {kind: "" for kind in KINDS}

    def busy(self) -> bool:
        """True while any model is downloading (the page must not shut down then)."""
        with self._guard:
            return any(state == RUNNING for state in self.state.values())

    def start(self, kind: str) -> bool:
        """Start downloading `kind` unless it is already running. True if it started."""
        with self._guard:
            if self.state[kind] == RUNNING:
                return False
            self.state[kind], self.lines[kind], self.progress[kind] = RUNNING, [], ""
            thread = threading.Thread(target=self._work, args=(kind,), name=f"canvas-getter-web-download-{kind}",
                                      daemon=True)
            self._threads[kind] = thread
            thread.start()
        return True

    def start_meaning_if_missing(self) -> bool:
        """#132: first-time setup gets the search-by-meaning model without asking, once: only
        when it is not on disk and no download of it ran yet (a failed one waits for Retry).
        True if a download started."""
        with self._guard:
            if self.state["meaning"] != IDLE:
                return False
        if meaning_status() != NO_MODEL:
            return False
        return self.start("meaning")

    def wait(self, kind: str, timeout: float | None = None) -> bool:
        thread = self._threads.get(kind)
        if thread is not None:
            thread.join(timeout)
        return self.state[kind] != RUNNING

    def snapshot(self, kind: str) -> dict[str, object]:
        with self._guard:
            return {"state": self.state[kind], "lines": list(self.lines[kind]),
                    "progress": self.progress[kind]}

    def _say(self, kind: str, line: str) -> None:
        with self._guard:
            self.lines[kind].append(line)

    def _set_progress(self, kind: str, line: str) -> None:
        with self._guard:
            self.progress[kind] = line

    def _work(self, kind: str) -> None:
        try:
            worked = self._downloaders[kind](lambda line: self._say(kind, line),
                                             lambda line: self._set_progress(kind, line))
        except Exception as error:  # never leave it "running" forever
            self._say(kind, f"The download stopped because of an unexpected error ({type(error).__name__}).")
            worked = False
        if kind == "meaning" and worked:
            semantic.forget_loaded_embedder()  # so the page and the next sync see the new model
        with self._guard:
            self.state[kind] = DONE if worked else FAILED
