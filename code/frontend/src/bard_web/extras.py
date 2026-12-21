"""OCR and search by meaning on the Setup page (#132).

**Search by meaning** is part of BARD: fastembed is a main dependency and the installer bundles
it, and there is no setting for it. Its model (about 67 MB) is downloaded once, in the
background, as soon as the user has connected to Canvas (the page starts it on connect and on
any setup step while it is missing), so it is ready for the first sync. If the download fails,
syncs and keyword search still work, and the Settings step says so with a retry.

**OCR** stays opt-in, because it needs PyTorch (gigabytes, never bundled):
- **Downloaded or not.** The model is fetched once, on request, by the same function
  `bard ocr download` uses (`ocr.download_and_check`), in the background. The page cannot
  install OCR's Python packages: without them it explains, step by step, what to do instead
  (different for the installed app and for a Python install).
- **On or off.** A saved setting (`SyncChoices.ocr`), off by default. Downloading never turns
  it on, and the page says it is not recommended on laptops (#130).
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable

from bard import ocr, semantic

KINDS = ("ocr", "meaning")  # what the page can download
SWITCHES = ("ocr",)  # what has an on/off setting (search by meaning has none: always on)
IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"
NO_EXTRA, NO_MODEL, READY = "no-extra", "no-model", "ready"

REPO_URL = "https://github.com/BradyZapf/CptS_322_BARD"
OCR_README_ANCHOR = "reading-scanned-files-ocr"  # GitHub's id for README "## Reading scanned files (OCR)"
OCR_READ_MORE = f"{REPO_URL}#{OCR_README_ANCHOR}"
OCR_TOTAL_SIZE = "about 2.5 GB"  # the model (about 1.7 GB) plus the PyTorch libraries it runs on

# What the page says when this copy of BARD cannot run search by meaning: only a broken install.
MEANING_MISSING_TEXT = semantic.INSTALL_HINT

Say = Callable[[str], None]
Downloader = Callable[[Say, Say], bool]  # (say a log line, set the progress line) -> worked


def installed_app() -> bool:
    """True when this is the installer's app (PyInstaller sets sys.frozen), not a Python install."""
    return bool(getattr(sys, "frozen", False))


def ocr_missing_help(app: bool) -> dict[str, object]:
    """What to do when OCR's Python packages are missing: honest steps, never a dead button.
    The installed app can never add them, so it explains how to run the Python version."""
    linux_torch = ("Linux only: pip install torch torchvision --index-url "
                   "https://download.pytorch.org/whl/cpu (this gets the smaller CPU build; the default "
                   "one is about 2.5 GB bigger).")
    if app:
        return {
            "intro": ("The installed BARD app cannot run OCR, and nothing can be added to it: the "
                      f"libraries OCR needs (PyTorch, {OCR_TOTAL_SIZE} with the model) are too big for "
                      "the installer. To use OCR, run the Python version of BARD instead. It uses the "
                      "same saved coursework and settings, so nothing is downloaded from Canvas again. "
                      "It takes about 15 minutes and needs a terminal:"),
            "steps": [
                "Install Python 3.11, 3.12 or 3.13 from python.org (on Windows, tick \"Add "
                "python.exe to PATH\"). OCR does not work with newer Python versions yet.",
                f"Download BARD's code: on {REPO_URL} click Code, then Download ZIP, and unzip it.",
                "Open a terminal in the unzipped folder and run: python -m venv .venv  then "
                "activate it: .venv\\Scripts\\activate (Windows) or source .venv/bin/activate "
                "(macOS and Linux).",
                linux_torch,
                'Run: pip install ".[ocr]"',
                "Close this BARD: close its browser tab and wait about 5 minutes until it stops "
                "by itself. Then start the Python version with: bard-launch",
                "In the Python version's Setup page, open Settings: OCR now has its Download "
                "button and on/off switch. If you use automatic sync, save the schedule there "
                "again, so automatic syncs use the Python version too.",
            ],
        }
    return {
        "intro": ("This Python install of BARD is missing OCR's packages (PyTorch and its "
                  f"libraries, {OCR_TOTAL_SIZE} with the model). The page cannot install them. In "
                  "a terminal, with BARD's Python environment activated:"),
        "steps": [linux_torch, 'Run: pip install -e ".[ocr]"  (Python 3.11 to 3.13)',
                  "Restart BARD: close its tab, wait until it stops, and start it again. Then "
                  "this step offers the download."],
    }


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


def _download_ocr(say: Say, progress: Say) -> bool:
    return ocr.download_and_check(say) == 0


def _download_meaning(say: Say, progress: Say, every: float = 1.0) -> bool:
    say(f"Downloading the search-by-meaning model ({semantic.MODEL_DOWNLOAD_SIZE}). This is the "
        "only time BARD downloads it; your coursework is not sent anywhere.")
    stop = threading.Event()

    def watch() -> None:  # the library says nothing while it downloads: count the bytes on disk
        while not stop.wait(every):
            mb = min(semantic.downloaded_mb(), semantic.MODEL_DOWNLOAD_MB)
            progress(f"{mb} of about {semantic.MODEL_DOWNLOAD_MB} MB")

    watcher = threading.Thread(target=watch, name="bard-web-download-progress", daemon=True)
    watcher.start()
    try:
        where = semantic.download_model()
    except ImportError:
        say(MEANING_MISSING_TEXT)
        return False
    except Exception as error:  # a broken network, a full disk: say it plainly, keep the page up
        say(f"The download failed ({type(error).__name__}). Check the internet connection and "
            "try again.")
        return False
    finally:
        stop.set()
        watcher.join(every + 1)
    progress("")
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
            thread = threading.Thread(target=self._work, args=(kind,), name=f"bard-web-download-{kind}",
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
