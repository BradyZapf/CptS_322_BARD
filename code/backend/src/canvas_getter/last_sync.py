"""How the last sync ended, whoever ran it: the page, `canvas-getter sync` or the computer's scheduler (#132).

A scheduled sync runs in another process, so without this the page could not say that it failed,
that Canvas stopped accepting the access key, or that a sync was cut off (the computer went to
sleep for good, Canvas Getter was closed). `canvas_getter.cli.run_sync` writes one small owner-only file beside the
config; the page reads it. It holds a state, a process id and two times: never a token, a course
name or an error text. Failing to write it never stops a sync.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import schedule

RUNNING, DONE, FAILED, KEY_REJECTED = "running", "done", "failed", "key rejected"
INTERRUPTED = "interrupted"  # never written: a "running" sync whose process is gone
_WRITTEN = {RUNNING, DONE, FAILED, KEY_REJECTED}


@dataclass
class LastSync:
    state: str
    when: datetime  # when it ended, or when it started if it never did


def record_path(config_file: Path) -> Path:
    return config_file.parent / "last-sync.json"


def _write(config_file: Path, state: str, started: datetime, finished: datetime | None) -> None:
    payload = json.dumps({"state": state, "pid": os.getpid(), "started": started.isoformat(),
                          "finished": finished.isoformat() if finished else None})
    with suppress(OSError):
        # mkstemp makes the file owner-only; os.replace swaps it in whole
        fd, tmp = tempfile.mkstemp(dir=config_file.parent, prefix=".last-sync-", suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp, record_path(config_file))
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


def forget_rejected_key(config_file: Path) -> None:
    """After a new key was accepted, the old key's rejection is no longer news."""
    last = read(config_file)
    if last is not None and last.state == KEY_REJECTED:
        with suppress(OSError):
            record_path(config_file).unlink(missing_ok=True)
