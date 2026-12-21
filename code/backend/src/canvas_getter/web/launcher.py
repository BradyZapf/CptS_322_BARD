"""`canvas-getter-launch`: what the desktop shortcut runs (#132).

If Canvas Getter's page is already running for this archive, open the browser to it. If not, start it on
127.0.0.1 (a free port), wait until it answers, and open the browser. The page then stops by
itself when no Canvas Getter tab has been open, or used, for IDLE_SECONDS (see WebServer), never while a
sync, a scan or a download runs.

A small state file beside the config (owner-only, it holds the page's secret address) says
where a running page is: its port, process id, secret and archive. It is trusted only after an
HTTP check (`/<secret>/health`) answers with this archive, so a stale file (a crash, a reboot) is
simply replaced.

#132: the address stays the same from one launch to the next, so a bookmark keeps working. A
second owner-only file (`web-address-<hash>.json`, kept when the page stops) remembers the port
and the secret; the next launch reuses both, unless that port is taken by another program, when
it picks a free port and keeps the secret.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

from canvas_getter.user import User, secure_dir
from canvas_getter.web.server import LOCAL_HOST, WebServer

IDLE_SECONDS = 300.0  # 5 minutes without a used Canvas Getter tab
HEALTH_TIMEOUT = 2.0  # seconds for one health check
START_TIMEOUT = 30.0  # seconds to wait for a new page to answer


def state_file(user: User) -> Path:
    """Where the running page for this archive is written down: beside the config, one file
    per archive folder."""
    key = hashlib.sha256(str(user.storage_path.resolve()).encode()).hexdigest()[:12]
    return user.config_file.parent / f"web-{key}.json"


def address_file(user: User) -> Path:
    """#132: the remembered port and secret for this archive's page (kept between launches)."""
    return state_file(user).with_name(state_file(user).name.replace("web-", "web-address-", 1))


def port_free(port: int) -> bool:
    """True if nothing listens on 127.0.0.1:`port` now (so the page can take it)."""
    if not 0 < port < 65536:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((LOCAL_HOST, port))
        except OSError:
            return False
    return True


def stable_address(user: User) -> tuple[int, str]:
    """#132: (port, secret) for a new page: the remembered ones when the port is free, else a
    free port (0) with the remembered secret; a fresh secret only the first time or when the
    file is missing or damaged."""
    saved = read_state(address_file(user))
    secret = saved["secret"] if saved and len(saved["secret"]) >= 32 else secrets.token_hex(32)
    port = saved["port"] if saved and port_free(saved["port"]) else 0
    return port, secret


def read_state(path: Path) -> dict | None:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or not isinstance(state.get("port"), int) \
            or not isinstance(state.get("secret"), str):
        return None
    return state


def write_state(path: Path, state: dict) -> None:
    """Owner-only, swapped in whole (the secret must never be readable by anyone else)."""
    secure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".web-", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(state))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def page_url(state: dict) -> str:
    return f"http://{LOCAL_HOST}:{state['port']}/{state['secret']}/"


def is_running(state: dict, home: Path) -> bool:
    """True if Canvas Getter's page for `home` answers at the address in `state`."""
    try:
        with urllib.request.urlopen(page_url(state) + "health", timeout=HEALTH_TIMEOUT) as response:
            answer = json.loads(response.read().decode())
    except (OSError, ValueError, urllib.error.URLError):
        return False
    return answer.get("app") == "canvas-getter" and answer.get("home") == str(home.resolve())


def wait_until_running(state: dict, home: Path, timeout: float = START_TIMEOUT) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if is_running(state, home):
            return True
        time.sleep(0.1)
    return False


def launch(user: User, open_browser: Callable[[str], object] = webbrowser.open,
           idle_timeout: float = IDLE_SECONDS, heartbeat_every: float | None = None,
           idle_check_every: float = 5.0, warm_up: bool = True,
           on_server: Callable[[WebServer], None] | None = None) -> str:
    """Open Canvas Getter's page, starting it first if it is not running. Returns "opened" when a page
    was already running (returns at once), or "stopped" after a page this call started has
    stopped (idle, or Ctrl-C). The keyword arguments are for tests (short timings)."""
    path = state_file(user)
    state = read_state(path)
    if state is not None and is_running(state, user.storage_path):
        open_browser(page_url(state))
        return "opened"

    extra = {} if heartbeat_every is None else {"heartbeat_every": heartbeat_every}
    port, secret = stable_address(user)
    server = WebServer(user.storage_path, port=port, secret=secret, user=user,
                       idle_timeout=idle_timeout, idle_check_every=idle_check_every, **extra)
    if on_server is not None:
        on_server(server)
    mine = {"port": 0, "pid": os.getpid(), "secret": server.secret,
            "home": str(user.storage_path.resolve())}
    address = address_file(user)

    def write_files() -> None:
        write_state(path, mine)
        write_state(address, {"port": mine["port"], "secret": server.secret})

    def folder_changed() -> None:
        """#132: both files are named after the archive folder. After it changed on the page,
        the next click on the shortcut must find this same page, at the same address."""
        nonlocal path, address
        if read_state(path) == mine:
            path.unlink(missing_ok=True)
        address.unlink(missing_ok=True)
        path, address = state_file(user), address_file(user)
        mine["home"] = str(user.storage_path.resolve())
        write_files()
    server.on_folder_change = folder_changed

    def ready() -> None:
        mine["port"] = server.port
        write_files()

        def open_when_up() -> None:
            if wait_until_running(mine, user.storage_path):
                open_browser(page_url(mine))
        threading.Thread(target=open_when_up, name="canvas-getter-launch-open", daemon=True).start()

    try:
        try:
            server.run(ready=ready, warm_up=warm_up)
        except (OSError, SystemExit):  # the server library exits when a port is taken
            if server.port == 0 or server._httpd is not None:
                raise
            server.port = 0  # the remembered port was taken just now: any free one will do
            server.run(ready=ready, warm_up=False)
    except KeyboardInterrupt:
        pass
    finally:
        if read_state(path) == mine:  # another page may have replaced it since
            path.unlink(missing_ok=True)
    return "stopped"


def quiet_output(log_dir: Path) -> None:
    """A windowed app (the installer's shortcut) has no console: Flask's log has nowhere to go
    and writing to it would fail. Send it to a log file beside the config instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    secure_dir(log_dir)
    log = open(log_dir / "web.log", "a", encoding="utf-8")  # noqa: SIM115  (open for the run)
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


def main(argv: list[str] | None = None) -> int:
    """Open Canvas Getter's page. With a command after it (`Canvas Getter sync --quiet`, what the computer's
    scheduler runs for automatic sync in the installed app), run that command instead."""
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        from canvas_getter import cli
        return cli.main(argv)
    # logging out or a kill sends SIGTERM: stop like Ctrl-C, so the state file is removed
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    user = User()
    quiet_output(user.config_file.parent)
    print("Opening Canvas Getter in your browser. This window can stay in the background; Canvas Getter stops by "
          "itself a few minutes after you close its tab.")
    launch(user)
    return 0


if __name__ == "__main__":
    sys.exit(main())
