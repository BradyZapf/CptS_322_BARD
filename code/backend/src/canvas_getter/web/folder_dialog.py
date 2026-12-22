"""The computer's own "choose a folder" window, for the setup page's folder step (#132).

A web page cannot see where a folder is on the computer, so the local page server opens the
window itself, as a separate program with fixed arguments: nothing from the request goes into
the command. The page only fills in the chosen address; the folder is checked and saved when the
user presses "Use this folder". Without such a program the user types the address.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from canvas_getter.names import APP_NAME

PICKED, CANCELLED, UNAVAILABLE = "picked", "cancelled", "unavailable"
TIMEOUT = 600.0  # seconds the window may stay open; then it counts as cancelled
_PROMPT = f"Where should {APP_NAME} keep your coursework?"
_MAC = f'POSIX path of (choose folder with prompt "{_PROMPT}")'
# TopMost, or the window opens behind the browser
_WINDOWS = ("Add-Type -AssemblyName System.Windows.Forms;"
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;"
            "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true};"
            "$window = New-Object System.Windows.Forms.FolderBrowserDialog;"
            f"$window.Description = '{_PROMPT}';"
            "$window.ShowNewFolderButton = $true;"
            "if ($window.ShowDialog($owner) -eq 'OK') { [Console]::Write($window.SelectedPath) }"
            " else { exit 1 }")


def command() -> list[str] | None:
    """The program that shows the window on this computer, or None if there is none."""
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-STA", "-Command", _WINDOWS]
    if sys.platform == "darwin":
        return ["osascript", "-e", _MAC]
    if shutil.which("zenity"):
        return ["zenity", "--file-selection", "--directory", f"--title={_PROMPT}"]
    if shutil.which("kdialog"):
        return ["kdialog", "--title", _PROMPT, "--getexistingdirectory", os.path.expanduser("~")]
    return None


def child_env() -> dict[str, str]:
    """The installed Linux app points LD_LIBRARY_PATH at its own libraries, which break the
    desktop's programs; PyInstaller keeps the user's value beside it."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
    return env


def ask() -> tuple[str, str]:
    """Show the window and wait. (PICKED, folder), (CANCELLED, "") or (UNAVAILABLE, "")."""
    args = command()
    if args is None:
        return UNAVAILABLE, ""
    try:
        done = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT, env=child_env(), check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return CANCELLED, ""
    except OSError as e:
        _log(e)
        return UNAVAILABLE, ""
    folder = done.stdout.strip("\r\n")
    if done.returncode == 0 and folder:
        return PICKED, folder
    # 1 is Cancel in all of them (osascript says so in words); anything else did not open
    cancelled = done.returncode == 1 and ("execution error" not in done.stderr or "-128" in done.stderr)
    if not cancelled:
        _log(f"exit code {done.returncode}: {done.stderr.strip()[:500]}")
    return (CANCELLED if cancelled else UNAVAILABLE), ""


def _log(why: object) -> None:
    """Into the terminal, or web.log beside the settings in the installed app."""
    if sys.stderr is not None:
        print(f"The folder window did not open: {why}", file=sys.stderr, flush=True)
