"""How the last sync ended, whoever ran it: the page, `canvas-getter sync` or the computer's
scheduler (#132).

A scheduled sync runs in another process, so without this the page could not say that it failed,
that Canvas stopped accepting the access key, or that a sync was cut off (the computer went to
sleep for good, Canvas Getter was closed). `canvas_getter.cli.run_sync` writes one small
owner-only file beside the config; the page reads it. It holds a state, a process id and two
times: never a token, a course name or an error text. Failing to write it never stops a sync.

A second owner-only file, `last-result.json`, keeps what the last finished sync got (counts per
course, and what could not be saved and why), so the page can still show it after a restart or
after a scheduled sync. It is size-limited and never holds the access key.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import schedule

RUNNING, DONE, FAILED, KEY_REJECTED = "running", "done", "failed", "key rejected"
INTERRUPTED = "interrupted"  # never written: a "running" sync whose process is gone
_WRITTEN = {RUNNING, DONE, FAILED, KEY_REJECTED}


MAX_BYTES = 512 * 1024
MAX_COURSES, MAX_MISSED, MAX_TEXT = 200, 500, 300
# never expected in a reason, removed anyway: a Canvas access key, or a link's query
_SECRET = re.compile(r"\d+~\w{10,}|Bearer\s+\S+|(?<=\?)\S+")


@dataclass
class SyncResult:
    """What one finished sync got, as saved for later."""

    folder: str  # the archive folder it synced into
    saved: int
    unfinished: bool
    unreached: int
    not_written: int
    courses: list[tuple[str, str, int, int]]  # code, name, saved, listed in Canvas
    # course code ("" if unknown), what, why, True if the file was saved anyway (not searchable)
    missed: list[tuple[str, str, str, bool]]
    missed_total: int = 0  # before the list was cut to size
    when: datetime | None = None


@dataclass
class LastSync:
    state: str
    when: datetime  # when it ended, or when it started if it never did


def record_path(config_file: Path) -> Path:
    return config_file.parent / "last-sync.json"


def _write(config_file: Path, state: str, started: datetime, finished: datetime | None) -> None:
    payload = json.dumps({"state": state, "pid": os.getpid(), "started": started.isoformat(),
                          "finished": finished.isoformat() if finished else None})
    _replace(record_path(config_file), payload.encode("utf-8"))


def _replace(path: Path, data: bytes) -> None:
    with suppress(OSError):
        # mkstemp makes the file owner-only; os.replace swaps it in whole
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".last-sync-", suffix=".tmp")
        try:
            with open(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)


class Recorder:
    """What the sync inside `recording` says about its end. Anything else counts as failed."""

    def __init__(self) -> None:
        self.state = FAILED


@contextmanager
def recording(config_file: Path) -> Iterator[Recorder]:
    """Write "running" now and how it ended afterwards, also when the sync raises."""
    started = datetime.now(timezone.utc)
    _write(config_file, RUNNING, started, None)
    recorder = Recorder()
    try:
        yield recorder
    except BaseException:
        recorder.state = FAILED
        raise
    finally:
        _write(config_file, recorder.state, started, datetime.now(timezone.utc))


def read(config_file: Path) -> LastSync | None:
    """The last sync, or None when none was recorded or the file is damaged."""
    try:
        saved = json.loads(record_path(config_file).read_text(encoding="utf-8"))
        state, pid = saved["state"], saved["pid"]
        when = datetime.fromisoformat(saved["finished"] or saved["started"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if state not in _WRITTEN or not isinstance(pid, int) or when.tzinfo is None:
        return None
    if state == RUNNING and not schedule._process_alive(pid):
        state = INTERRUPTED
    return LastSync(state, when)


def result_path(config_file: Path) -> Path:
    return config_file.parent / "last-result.json"


def _short(text: str) -> str:
    return _SECRET.sub("...", str(text))[:MAX_TEXT]


def write_result(config_file: Path, result: SyncResult) -> None:
    """Save `result` as of now, cut to size. Failing to write it never stops a sync."""
    payload = asdict(result)
    payload["when"] = datetime.now(timezone.utc).isoformat()
    payload["courses"] = [(_short(c), _short(n), s, t) for c, n, s, t in result.courses[:MAX_COURSES]]
    missed = [(_short(c), _short(w), _short(r), k) for c, w, r, k in
              sorted(result.missed, key=lambda m: m[3])[:MAX_MISSED]]  # not saved first
    while True:
        payload["missed"] = missed
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace")
        if len(data) <= MAX_BYTES or not missed:
            break
        missed = missed[:len(missed) // 2]
    _replace(result_path(config_file), data)


def read_result(config_file: Path, folder: Path) -> SyncResult | None:
    """The saved result of a sync into `folder`, or None: none, another folder's, or damaged."""
    try:
        with open(result_path(config_file), "rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None
        saved = json.loads(data)
        when = datetime.fromisoformat(saved["when"])
        result = SyncResult(
            folder=saved["folder"], saved=int(saved["saved"]), unfinished=bool(saved["unfinished"]),
            unreached=int(saved["unreached"]), not_written=int(saved["not_written"]),
            courses=[(str(c), str(n), int(s), int(t)) for c, n, s, t in saved["courses"]],
            missed=[(str(c), str(w), str(r), bool(k)) for c, w, r, k in saved["missed"]],
            missed_total=int(saved["missed_total"]), when=when)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None
    return result if when.tzinfo is not None and result.folder == str(folder) else None


def forget_rejected_key(config_file: Path) -> None:
    """After a new key was accepted, the old key's rejection is no longer news."""
    last = read(config_file)
    if last is not None and last.state == KEY_REJECTED:
        with suppress(OSError):
            record_path(config_file).unlink(missing_ok=True)
