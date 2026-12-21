"""OCR and search by meaning on the Setup page's Settings step (#132).

Each is two separate things the page shows apart:
- **Downloaded or not.** The model is fetched once, on request, by the same functions the
  commands use (`ocr.download_and_check`, `semantic.download_model`), in the background, because
  it takes minutes (OCR is about 1.7 GB). The page can download a model, but it cannot install
  the Python extra that runs it (`pip install ".[ocr]"` / `".[semantic]"`): without the extra it
  says so in plain words and offers no download.
- **On or off.** A saved setting (`SyncChoices.ocr`, `SyncChoices.meaning`). Downloading never
  turns OCR on: it stays off until the user turns it on, and the page says it is not
  recommended on laptops (#130).
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from bard import ocr, semantic

KINDS = ("ocr", "meaning")
IDLE, RUNNING, DONE, FAILED = "idle", "running", "done", "failed"
NO_EXTRA, NO_MODEL, READY = "no-extra", "no-model", "ready"

# What the page says when this copy of BARD cannot run the part at all.
NO_EXTRA_TEXT = {
    "ocr": ("Reading scanned files needs an extra part that this copy of BARD does not include "
            "(it is large: PyTorch and its libraries, about 2.5 GB). The installer leaves it out. "
            "Someone comfortable with a terminal can add it to a Python install of BARD with "
            'pip install ".[ocr]"; then this page can download the model.'),
    "meaning": ("Search by meaning needs an extra part that this copy of BARD does not include. "
                "The installer leaves it out. Someone comfortable with a terminal can add it to a "
                'Python install of BARD with pip install ".[semantic]"; then this page can download '
                "the model."),
}
SIZES = {"ocr": ocr.MODEL_DOWNLOAD_SIZE, "meaning": semantic.MODEL_DOWNLOAD_SIZE}


def ocr_status() -> str:
    """NO_EXTRA, NO_MODEL or READY. Looks on disk only; loads nothing."""
    if not ocr._extra_installed():
        return NO_EXTRA
    return READY if ocr.model_downloaded() else NO_MODEL


def meaning_status() -> str:
    try:
        import fastembed  # noqa: F401  (only to know whether the extra is there)
    except ImportError:
        return NO_EXTRA
    embedder, _ = semantic.load_embedder()
    return READY if embedder is not None else NO_MODEL


def status(kind: str) -> str:
    return ocr_status() if kind == "ocr" else meaning_status()


def _download_ocr(say: Callable[[str], None]) -> bool:
    return ocr.download_and_check(say) == 0


def _download_meaning(say: Callable[[str], None]) -> bool:
    say(f"Downloading the search-by-meaning model ({semantic.MODEL_DOWNLOAD_SIZE}). This is the "
        "only time BARD downloads it; your coursework is not sent anywhere.")
    try:
        where = semantic.download_model()
    except ImportError:
        say(NO_EXTRA_TEXT["meaning"])
        return False
    except Exception as error:  # a broken network, a full disk: say it plainly, keep the page up
        say(f"The download failed ({type(error).__name__}). Try again; it picks up where it stopped.")
        return False
    say(f"Done: the model is in {where}. The next sync makes your archive searchable by meaning.")
    return True


DOWNLOADERS: dict[str, Callable[[Callable[[str], None]], bool]] = {
    "ocr": _download_ocr, "meaning": _download_meaning}


class DownloadJob:
    """At most one download of each model at a time, and what it has said so far."""

    def __init__(self, downloaders: dict[str, Callable[[Callable[[str], None]], bool]] | None = None):
        self._downloaders = downloaders if downloaders is not None else DOWNLOADERS
        self._guard = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self.state = {kind: IDLE for kind in KINDS}
        self.lines: dict[str, list[str]] = {kind: [] for kind in KINDS}

    def busy(self) -> bool:
        """True while any model is downloading (the page must not shut down then)."""
        with self._guard:
            return any(state == RUNNING for state in self.state.values())

    def start(self, kind: str) -> bool:
        """Start downloading `kind` unless it is already running. True if it started."""
        with self._guard:
            if self.state[kind] == RUNNING:
                return False
            self.state[kind], self.lines[kind] = RUNNING, []
            thread = threading.Thread(target=self._work, args=(kind,), name=f"bard-web-download-{kind}",
                                      daemon=True)
            self._threads[kind] = thread
            thread.start()
        return True

    def wait(self, kind: str, timeout: float | None = None) -> bool:
        thread = self._threads.get(kind)
        if thread is not None:
            thread.join(timeout)
        return self.state[kind] != RUNNING

    def snapshot(self, kind: str) -> dict[str, object]:
        with self._guard:
            return {"state": self.state[kind], "lines": list(self.lines[kind])}

    def _say(self, kind: str, line: str) -> None:
        with self._guard:
            self.lines[kind].append(line)

    def _work(self, kind: str) -> None:
        try:
            worked = self._downloaders[kind](lambda line: self._say(kind, line))
        except Exception as error:  # never leave it "running" forever
            self._say(kind, f"The download stopped because of an unexpected error ({type(error).__name__}).")
            worked = False
        if kind == "meaning" and worked:
            semantic.forget_loaded_embedder()  # so the page sees the new model at once
        with self._guard:
            self.state[kind] = DONE if worked else FAILED
