"""OCR and search by meaning on the Setup page (#132).

**Search by meaning** is always included: fastembed is a main dependency and the installer
bundles it, and there is no setting for it. Its model (about 67 MB) is downloaded once, in the
background, as soon as the user has connected to Canvas (the page starts it on connect and on
any setup step while it is missing), so it is ready for the first sync. If the download fails,
syncs and keyword search still work, and the Settings step says so with a retry.

**OCR** is off until the student picks an engine (#136), and one click then sets it up:
- **Light** comes with Canvas Getter (`ocr.RapidOcrEngine`): nothing to download, only the check.
- **Accurate** needs a Python install with `.[ocr]`: its model downloads in the background
  (`ocr.download_and_check`), with progress in MB and the time left. The installed app does not
  have it yet and says it comes in a later update.
- The click saves the pick and turns OCR on. "Ready" only once the check on a drawn image passed.
- With neither engine, one sentence says OCR is not available, with a Read more link, and never
  terminal steps.
"""

from __future__ import annotations

import shutil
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
OCR_READ_MORE = f"{REPO_URL}/blob/main/docs/guide/ocr.md"

# What the page says when search by meaning cannot run here: only a broken install.
MEANING_MISSING_TEXT = semantic.INSTALL_HINT

Say = Callable[[str], None]
Downloader = Callable[[Say, Say], bool]  # (say a log line, set the progress line) -> worked


def installed_app() -> bool:
    """True when this is the installer's app (PyInstaller sets sys.frozen), not a Python install."""
    return bool(getattr(sys, "frozen", False))


def ocr_unavailable_text(app: bool) -> str:
    """#132: one plain sentence for a copy that cannot run OCR (its Python packages are
    missing: always so in the installed app). Never terminal steps: Read more (the OCR guide) has
    them for people who want to set it up from the code."""
    if app:
        return ("Reading scanned files is not available in this version of Canvas Getter yet. "
                "Everything else works; scanned files are kept and listed on the Coverage page.")
    return ("Reading scanned files is not available in this copy of Canvas Getter: its OCR parts "
            "are not installed. Everything else works; Read more says how to add them.")


SIZES = {"ocr": ocr.MODEL_DOWNLOAD_SIZE, "meaning": semantic.MODEL_DOWNLOAD_SIZE}


ENGINE_LABELS = {ocr.LIGHT: "Light", ocr.ACCURATE: "Accurate"}


def ocr_status(saved: str = "") -> str:
    """NO_EXTRA, NO_MODEL or READY, for whether a sync can read scans now with the engine
    `saved` names. Looks on disk only; loads nothing."""
    if ocr.chosen_engine(saved):
        return READY
    if ocr._extra_installed() or ocr._light_installed():
        return NO_MODEL
    return NO_EXTRA


def engine_offers() -> list[str]:
    """The engines this copy can use or download, the light one first."""
    return [name for name, there in ((ocr.LIGHT, ocr._light_installed()),
                                     (ocr.ACCURATE, ocr._extra_installed())) if there]


def engine_state(engine: str) -> str:
    """"ready" (its check passed and its parts are here), "failed" (the last setup did not
    finish) or "needed"."""
    passed = ocr.checked(engine)
    if passed is False:
        return "failed"
    here = ocr._light_installed() if engine == ocr.LIGHT else ocr.accurate_ready()
    return "ready" if passed and here else "needed"


def _hours(seconds: float) -> str:
    if seconds < 3600:
        minutes = max(1, round(seconds / 60))
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours = round(seconds / 3600)
    return f"{hours} hour{'' if hours == 1 else 's'}"


def estimate(pages: int, engine: str, limit_minutes: int, schedule: str) -> str:
    """#136: how long the scans will take on this computer, apart from the sync's own estimate."""
    rate = ocr.page_seconds(engine)
    if not pages:
        return (f"No scanned pages are known to be waiting yet; the number shows after a sync that reads "
                f"scans. This computer reads 100 pages in about {_hours(100 * rate)}.")
    total = pages * rate
    text = f"About {pages:,} page{'' if pages == 1 else 's'} waiting, about {_hours(total)} of reading"
    if limit_minutes:
        syncs = -(-int(total) // (limit_minutes * 60)) or 1
        unit = "week" if schedule == "weekly" else "day"
        each = ocr.TIME_LIMITS[limit_minutes]
        if schedule == "off":
            text += f": about {syncs:,} sync{'' if syncs == 1 else 's'} of {each} each"
        else:
            text += f": about {syncs:,} {unit}{'' if syncs == 1 else 's'} at {each} a {unit}"
        too_long = syncs * (7 if schedule == "weekly" else 1) > 7
    else:
        too_long = total > 24 * 3600
    text += "."
    if too_long:
        other = "" if engine == ocr.LIGHT else "Light, "
        text += (f" This computer is probably not a good fit for this. Think about {other}fewer courses, "
                 "a desktop or server left on, or leaving reading scans off.")
    return text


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


def setup_light(say: Say, progress: Say) -> bool:
    """The light engine has nothing to download: only its check."""
    return ocr.check_light(say) == 0


def _check_space(needed_bytes: int, where: Path) -> None:
    """Raise OSError, in plain words, if `where`'s disk cannot take `needed_bytes`."""
    while not where.exists():
        where = where.parent
    free = shutil.disk_usage(where).free
    if free < needed_bytes:
        raise OSError(f"not enough free disk space: this needs about {needed_bytes / 1e9:.1f} GB and "
                      f"there is {free / 1e9:.1f} GB. Free some space")


def _download_ocr(say: Say, progress: Say, every: float = 1.0) -> bool:
    """The accurate engine (Python installs): its model, then the check, as one progress line."""
    ocr.record_check(ocr.ACCURATE, False)  # a closed app must not leave it looking set up
    try:
        if not ocr.model_downloaded():
            from huggingface_hub import constants

            _check_space(ocr.MODEL_DOWNLOAD_MB * 1_000_000, Path(constants.HF_HUB_CACHE))
    except (ImportError, OSError) as error:
        say(f"The download stopped: {error}. Your saved files are safe. {RETRY_BUTTON}")
        return False
    done = _watch(progress, ocr_downloaded_mb, ocr.MODEL_DOWNLOAD_MB, every)
    try:
        return ocr.download_and_check(say, again=RETRY_BUTTON) == 0
    finally:
        done()


def _download_meaning(say: Say, progress: Say, every: float = 1.0) -> bool:
    say(f"Downloading the search-by-meaning model ({semantic.MODEL_DOWNLOAD_SIZE}). This is the "
        "only time it is downloaded; your coursework is not sent anywhere.")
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
        self.engine = ""  # which OCR engine the last "ocr" download was for

    def busy(self) -> bool:
        """True while any model is downloading (the page must not shut down then)."""
        with self._guard:
            return any(state == RUNNING for state in self.state.values())

    def start(self, kind: str, run: Downloader | None = None, engine: str = "") -> bool:
        """Start downloading `kind` unless it is already running. True if it started. `run`
        replaces the usual downloader (the light engine's check)."""
        with self._guard:
            if self.state[kind] == RUNNING:
                return False
            self.state[kind], self.lines[kind], self.progress[kind] = RUNNING, [], ""
            if kind == "ocr":
                self.engine = engine
            thread = threading.Thread(target=self._work, args=(kind, run or self._downloaders[kind]),
                                      name=f"canvas-getter-web-download-{kind}", daemon=True)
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

    def _work(self, kind: str, run: Downloader) -> None:
        try:
            worked = run(lambda line: self._say(kind, line),
                         lambda line: self._set_progress(kind, line))
        except Exception as error:  # never leave it "running" forever
            self._say(kind, f"The download stopped because of an unexpected error ({type(error).__name__}).")
            worked = False
        if kind == "meaning" and worked:
            semantic.forget_loaded_embedder()  # so the page and the next sync see the new model
        with self._guard:
            self.state[kind] = DONE if worked else FAILED
