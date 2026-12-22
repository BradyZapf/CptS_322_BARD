"""Per-user automatic sync entries. Entries contain an interpreter path, never a token."""

from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from xml.sax.saxutils import escape

from .names import (
    APP_NAME,
    CONFIG_FOLDER,
    CRON_TAG,
    LAUNCHD_LABEL,
    SLUG,
    SYSTEMD_SERVICE,
    SYSTEMD_TIMER,
    WINDOWS_TASK,
)

_TAG = CRON_TAG
_PLIST = f"{LAUNCHD_LABEL}.plist"


def home_dir() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def interpreter_path() -> Path:
    # Do not resolve(): on a venv, sys.executable is a symlink into the venv's bin, and
    # following it reaches the base interpreter, which cannot import canvas_getter. The scheduled
    # "python -m canvas_getter sync" then fails with "No module named canvas_getter".
    return Path(sys.executable)


def sync_arguments() -> list[str]:
    """What follows the interpreter in the scheduled command. #132: the installed app is one
    program (PyInstaller), not a Python with a `canvas_getter` module, so it is run as
    `CanvasGetter sync --quiet` (canvas_getter.web.launcher hands `sync` to the CLI)."""
    if getattr(sys, "frozen", False):
        return ["sync", "--quiet"]
    return ["-m", "canvas_getter", "sync", "--quiet"]


def system_name() -> str:
    return platform.system()


def _state_dir() -> Path:
    configured = os.environ.get("CANVAS_GETTER_CONFIG")
    return Path(configured).parent if configured else home_dir() / CONFIG_FOLDER


def _ensure_state_dir() -> Path:
    folder = _state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    return folder


def _log_path() -> Path:
    log = _ensure_state_dir() / "sync.log"
    log.touch(exist_ok=True)
    try:
        os.chmod(log, 0o600)
    except OSError:
        pass
    return log


def _state_path() -> Path:
    return _ensure_state_dir() / "schedule.json"


def _write_state(every: str) -> None:
    _state_path().write_text(json.dumps({"every": every, "interpreter": str(interpreter_path())}),
                             encoding="utf-8")


def _read_state() -> dict[str, str] | None:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if state.get("every") not in {"daily", "weekly"} or not isinstance(state.get("interpreter"), str):
        return None
    return state


def _run(args: list[str]) -> None:
    result = subprocess.run(args, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise OSError(f"scheduler command failed: {args[0]}")


def _task_scheduler_has(task: str) -> bool:
    result = subprocess.run(["schtasks", "/Query", "/TN", task], check=False,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0


def _windows_task_exists() -> bool:
    """True when our scheduled task is present. schtasks /Query exits non-zero when the task does
    not exist, so disable can skip the delete and still record 'off' rather than treating a
    missing task as a failure."""
    return _task_scheduler_has(WINDOWS_TASK)


def _has_user_systemd() -> bool:
    if not shutil.which("systemctl"):
        return False
    result = subprocess.run(["systemctl", "--user", "is-system-running"], check=False,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode in {0, 1}


def _linux_paths() -> tuple[Path, Path]:
    folder = home_dir() / ".config" / "systemd" / "user"
    return folder / SYSTEMD_SERVICE, folder / SYSTEMD_TIMER


def _command(quote: Callable[[str], str]) -> str:
    """The scheduled command line, with the interpreter path quoted by `quote` so a path
    containing a space stays one argument. systemd wants double quotes; cron wants shlex.quote."""
    return " ".join([quote(str(interpreter_path())), *sync_arguments()])


def _systemd_quote(value: str) -> str:
    """Double-quote a value for a systemd unit so a path with a space is one argument. systemd
    unquotes C-style escapes, so backslashes and embedded quotes are escaped."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _linux_service() -> str:
    log = _log_path()
    return f"""[Unit]
Description={APP_NAME} automatic Canvas sync

[Service]
Type=oneshot
ExecStart={_command(_systemd_quote)}
StandardOutput=append:{log}
StandardError=append:{log}
"""


def _linux_timer(every: str) -> str:
    calendar = "*-*-* 08:00:00" if every == "daily" else "Mon *-*-* 08:00:00"
    return f"""[Unit]
Description={APP_NAME} automatic Canvas sync

[Timer]
OnCalendar={calendar}
Persistent=true

[Install]
WantedBy=timers.target
"""


def _cron_line(every: str) -> str:
    expression = "0 8 * * *" if every == "daily" else "0 8 * * 1"
    return f"{expression} {_command(shlex.quote)} >> {shlex.quote(str(_log_path()))} 2>&1 {_TAG}"


def _read_crontab() -> str:
    result = subprocess.run(["crontab", "-l"], check=False, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else ""


def _write_crontab(content: str) -> None:
    result = subprocess.run(["crontab", "-"], check=False, input=content, text=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise OSError("scheduler command failed: crontab")


def _set_crontab(every: str | None) -> None:
    lines = [line for line in _read_crontab().splitlines() if _TAG not in line]
    if every:
        lines.append(_cron_line(every))
    _write_crontab("\n".join(lines) + ("\n" if lines else ""))


def _enable_linux(every: str) -> None:
    service, timer = _linux_paths()
    service.parent.mkdir(parents=True, exist_ok=True)
    service.write_text(_linux_service(), encoding="utf-8")
    timer.write_text(_linux_timer(every), encoding="utf-8")
    if _has_user_systemd():
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", "--now", SYSTEMD_TIMER])
    else:
        _set_crontab(every)


def _enable_macos(every: str) -> None:
    path = home_dir() / "Library" / "LaunchAgents" / _PLIST
    path.parent.mkdir(parents=True, exist_ok=True)
    day = "<key>Weekday</key><integer>1</integer>" if every == "weekly" else ""
    path.write_text(f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">
<plist version=\"1.0\"><dict>
<key>Label</key><string>{LAUNCHD_LABEL}</string>
<key>ProgramArguments</key><array><string>{escape(str(interpreter_path()))}</string>{"".join(f"<string>{escape(a)}</string>" for a in sync_arguments())}</array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>8</integer>{day}</dict>
<key>StandardOutPath</key><string>{escape(str(_log_path()))}</string>
<key>StandardErrorPath</key><string>{escape(str(_log_path()))}</string>
</dict></plist>
""", encoding="utf-8")
    _run(["launchctl", "load", "-w", str(path)])


def _windows_task_xml(every: str) -> str:
    # schtasks /Create flags cannot set "start when available"; only /XML can. StartWhenAvailable
    # makes a run missed while the machine was off or asleep fire when it is next available.
    if every == "daily":
        schedule_xml = ("<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>")
    else:
        schedule_xml = ("<ScheduleByWeek><WeeksInterval>1</WeeksInterval>"
                        "<DaysOfWeek><Monday/></DaysOfWeek></ScheduleByWeek>")
    interpreter = interpreter_path()
    log = _log_path()
    arguments = f'/d /c ""{interpreter}" {" ".join(sync_arguments())} >> "{log}" 2>&1"'
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <Triggers>\n"
        "    <CalendarTrigger>\n"
        "      <StartBoundary>2024-01-01T08:00:00</StartBoundary>\n"
        "      <Enabled>true</Enabled>\n"
        f"      {schedule_xml}\n"
        "    </CalendarTrigger>\n"
        "  </Triggers>\n"
        "  <Settings>\n"
        # both default to true, which would skip the sync on a laptop that is not plugged in
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        "    <Enabled>true</Enabled>\n"
        "  </Settings>\n"
        "  <Actions>\n"
        "    <Exec>\n"
        "      <Command>cmd.exe</Command>\n"
        f"      <Arguments>{escape(arguments)}</Arguments>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def _enable_windows(every: str) -> None:
    xml_file = _ensure_state_dir() / f"{SLUG}-sync.xml"
    # real UTF-16 with its byte order mark, as the XML declaration says
    xml_file.write_text(_windows_task_xml(every), encoding="utf-16")
    _run(["schtasks", "/Create", "/TN", WINDOWS_TASK, "/XML", str(xml_file), "/F"])


def _remove_old_bard_sync() -> None:
    """Remove the automatic sync an older version set up, when this program was called BARD (#76).
    Left alone, that job would keep running unseen. This is the only code that knows the old name.

    It looks first and changes nothing when there is nothing old. Every step runs even if one
    before it failed; the first failure is raised at the end, as in disable()."""
    failures: list[OSError] = []

    def attempt(step: Callable[[], None]) -> None:
        try:
            step()
        except OSError as error:
            failures.append(error)

    name = system_name()
    if name == "Linux":
        # Checked even where systemd runs now: BARD used cron if it did not at the time.
        try:
            lines = _read_crontab().splitlines()
        except OSError:  # no crontab program, so no old line either
            lines = []
        kept = [line for line in lines if "# bard-sync" not in line]
        if kept != lines:
            attempt(lambda: _write_crontab("\n".join(kept) + ("\n" if kept else "")))
        folder = home_dir() / ".config" / "systemd" / "user"
        units = [folder / "bard-sync.timer", folder / "bard-sync.service"]
        if any(unit.exists() for unit in units):
            systemd = _has_user_systemd()
            if systemd:
                attempt(lambda: _run(["systemctl", "--user", "disable", "--now", "bard-sync.timer"]))
            for unit in units:
                attempt(partial(unit.unlink, missing_ok=True))
            if systemd:
                attempt(lambda: _run(["systemctl", "--user", "daemon-reload"]))
    elif name == "Darwin":
        plist = home_dir() / "Library" / "LaunchAgents" / "com.bard.sync.plist"
        if plist.exists():
            attempt(lambda: _run(["launchctl", "unload", str(plist)]))
            attempt(partial(plist.unlink, missing_ok=True))
    elif name == "Windows":
        try:
            found = _task_scheduler_has("BARD Sync")
        except OSError:  # no schtasks program, so no old task either
            found = False
        if found:
            attempt(lambda: _run(["schtasks", "/Delete", "/TN", "BARD Sync", "/F"]))
    if failures:
        raise failures[0]


def enable(every: str) -> None:
    """Enable daily or weekly automatic sync for the current user only.

    If the scheduler command fails, any files written for this attempt are removed first (via
    disable) so a failed enable cannot leave a half-installed timer behind, then the error is
    re-raised."""
    if every not in {"daily", "weekly"}:
        raise ValueError("schedule must be daily or weekly")
    name = system_name()
    try:
        _remove_old_bard_sync()
        if name == "Linux":
            _enable_linux(every)
        elif name == "Darwin":
            _enable_macos(every)
        elif name == "Windows":
            _enable_windows(every)
        else:
            raise OSError(f"automatic sync is not supported on {name}")
    except OSError:
        with suppress(OSError):
            disable()
        raise
    _write_state(every)


def disable() -> None:
    """Remove this user's scheduler entry without touching the archive or token.

    The unit or entry files are always removed, even if the scheduler command (systemctl,
    launchctl, schtasks) fails, so a failed command cannot leave a dangling timer or plist
    behind. The last such failure is re-raised after cleanup so the caller still learns of it."""
    name = system_name()
    failure: OSError | None = None
    try:
        _remove_old_bard_sync()
    except OSError as error:
        failure = error
    if name == "Linux":
        service, timer = _linux_paths()
        try:
            if _has_user_systemd():
                # Without our unit files sync is already off, and systemctl would fail on the
                # unknown timer: that is the case when only an old BARD entry was there.
                if service.exists() or timer.exists():
                    _run(["systemctl", "--user", "disable", "--now", SYSTEMD_TIMER])
                    _run(["systemctl", "--user", "daemon-reload"])
            else:
                _set_crontab(None)
        except OSError as error:
            failure = error
        service.unlink(missing_ok=True)
        timer.unlink(missing_ok=True)
    elif name == "Darwin":
        path = home_dir() / "Library" / "LaunchAgents" / _PLIST
        try:
            if path.exists():
                _run(["launchctl", "unload", str(path)])
        except OSError as error:
            failure = error
        path.unlink(missing_ok=True)
    elif name == "Windows":
        try:
            # A missing task is already off, not a failure: schtasks /Delete exits non-zero when
            # the task does not exist, which would wrongly block 'off' from being recorded. Skip
            # the delete when the task is absent; a real delete failure still surfaces.
            if _windows_task_exists():
                _run(["schtasks", "/Delete", "/TN", WINDOWS_TASK, "/F"])
        except OSError as error:
            failure = error
    _state_path().unlink(missing_ok=True)
    if failure is not None:
        raise failure


def status() -> str:
    """A short human-readable status, including a moved or removed interpreter."""
    state = _read_state()
    if state is None:
        return "off"
    interpreter = Path(state["interpreter"])
    missing = " (interpreter missing: " + str(interpreter) + ")" if not interpreter.exists() else ""
    return state["every"] + missing


def _windows_pid_alive(pid: int) -> bool:
    """True if a process with this pid exists, using a Win32 query that never signals or kills.

    os.kill(pid, 0) must not be used on Windows: CPython maps signal 0 to CTRL_C_EVENT and, when
    that fails, to TerminateProcess, so the "liveness probe" would terminate the very process it
    is checking (for a live lock holding our own pid, that aborts the test or the sync run).
    OpenProcess with SYNCHRONIZE only opens a handle; it cannot affect the target."""
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    SYNCHRONIZE = 0x00100000
    ERROR_INVALID_PARAMETER = 87  # no process with this pid
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        kernel32.CloseHandle(handle)
        return True
    # No handle: a missing process gives ERROR_INVALID_PARAMETER; any other error (e.g. access
    # denied on a live process we do not own) means the process exists, so assume alive.
    return kernel32.GetLastError() != ERROR_INVALID_PARAMETER


def _process_alive(pid: int) -> bool:
    """True if a process with this pid exists.

    On POSIX, os.kill(pid, 0) sends no signal; it only checks. ESRCH means no such process;
    EPERM means it exists but is owned by someone else (alive). On Windows, signal 0 is not a
    query (see _windows_pid_alive), so we use a handle-only probe there instead."""
    if system_name() == "Windows":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        # Unexpected errno: assume alive and do not steal a lock we cannot prove is stale.
        return True
    return True


def _lock_is_stale(path: Path) -> bool:
    """True when the lock file names a process that is no longer alive. A missing, empty or
    non-integer lock file is treated as stale so a corrupt lock cannot disable sync forever."""
    try:
        contents = path.read_text(encoding="utf-8").strip()
    except OSError:
        return True
    try:
        pid = int(contents)
    except ValueError:
        return True
    return not _process_alive(pid)


def acquire_lock() -> Path | None:
    """Create the unattended-sync lock, or return None when another live run owns it.

    A crashed quiet sync can leave the lock behind; left unchecked it would disable every future
    automatic sync. On a clash we read the stored pid: if that process is gone (or the lock is
    corrupt), the lock is stale, so we remove it and retake it. A lock held by a live process is
    still respected and returns None."""
    path = _ensure_state_dir() / "sync.lock"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if not _lock_is_stale(path):
            return None
        # Reclaim a stale lock. Another process could race us here; O_EXCL below still guards
        # against two runs taking it at once, so a lost race just returns None.
        with suppress(OSError):
            path.unlink()
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return None
    with os.fdopen(fd, "w", encoding="utf-8") as lock:
        lock.write(str(os.getpid()))
    return path


def release_lock(path: Path) -> None:
    path.unlink(missing_ok=True)
