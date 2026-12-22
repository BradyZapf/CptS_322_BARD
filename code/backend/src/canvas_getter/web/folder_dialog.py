"""The computer's own "choose a folder" window, for the setup page's folder step (#132).

A web page cannot see where a folder is on the computer, so the local page server opens the
window itself: on Windows by calling Windows directly, elsewhere as a separate program with fixed
arguments. Nothing from the request goes into either. The page only fills in the chosen address; the folder is checked and saved when the
user presses "Use this folder". Without such a program the user types the address.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading

from canvas_getter.names import APP_NAME

PICKED, CANCELLED, UNAVAILABLE = "picked", "cancelled", "unavailable"
OPEN = "open"  # asked again while the window is still up
TIMEOUT = 600.0  # seconds the window may stay open; then it counts as cancelled
_PROMPT = f"Where should {APP_NAME} keep your coursework?"
_MAC = f'POSIX path of (choose folder with prompt "{_PROMPT}")'


def command() -> list[str] | None:
    """The program that shows the window on a Mac or Linux, or None if there is none."""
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
    if sys.platform == "win32":
        return _ask_windows()
    args = command()
    if args is None:
        return UNAVAILABLE, ""
    try:
        done = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT, env=child_env(), check=False)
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


def _ask_windows() -> tuple[str, str]:
    """In a thread of its own: the window needs COM set up its way for the whole thread."""
    answer: list[tuple[str, str]] = []

    def run() -> None:
        try:
            folder = _windows_window()
            answer.append((PICKED, folder) if folder else (CANCELLED, ""))
        except (OSError, AttributeError, ValueError) as e:
            _log(e)
    thread = threading.Thread(target=run, name="canvas-getter-folder-window", daemon=True)
    thread.start()
    thread.join()
    return answer[0] if answer else (UNAVAILABLE, "")


def _windows_window() -> str:
    """Windows' own folder window: the folder, or "" for Cancel. Called directly, because the first
    version started PowerShell for it, and no window opened on the first real user's laptop."""
    import ctypes
    from ctypes import wintypes

    notify = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.LPARAM)

    class BrowseInfo(ctypes.Structure):
        _fields_ = [("owner", wintypes.HWND), ("root", ctypes.c_void_p), ("name", wintypes.LPWSTR),
                    ("title", wintypes.LPCWSTR), ("flags", wintypes.UINT), ("notify", notify),
                    ("data", wintypes.LPARAM), ("image", ctypes.c_int)]

    shell32, ole32, user32 = (ctypes.WinDLL(name) for name in ("shell32", "ole32", "user32"))
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BrowseInfo)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    ole32.OleInitialize.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    opened: list[int] = []

    @notify
    def changed(window: int, message: int, _value: int, _data: int) -> int:
        if message == 1:  # BFFM_INITIALIZED: keep it above the browser (HWND_TOPMOST, same place and size)
            opened.append(window)
            user32.SetWindowPos(window, -1, 0, 0, 0, 0, 0x0001 | 0x0002)
            user32.SetForegroundWindow(window)
        return 0

    def give_up() -> None:
        for window in opened:
            user32.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE, the same as Cancel

    if ole32.OleInitialize(None) < 0:
        raise OSError("Windows could not prepare the folder window")
    timer = threading.Timer(TIMEOUT, give_up)
    timer.daemon = True
    timer.start()
    try:
        path = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        # real folders only (0x1), in the resizable window with a New Folder button (0x40)
        info = BrowseInfo(title=_PROMPT, name=ctypes.cast(path, wintypes.LPWSTR), flags=0x1 | 0x40, notify=changed)
        picked = shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not picked:
            if not opened:
                raise OSError("Windows did not open the folder window")
            return ""
        try:
            if not shell32.SHGetPathFromIDListW(picked, path):
                raise OSError("Windows gave no address for that folder")
            return path.value
        finally:
            ole32.CoTaskMemFree(picked)
    finally:
        timer.cancel()
        ole32.OleUninitialize()


def _log(why: object) -> None:
    """Into the terminal, or web.log beside the settings in the installed app."""
    if sys.stderr is not None:
        print(f"The folder window did not open: {why}", file=sys.stderr, flush=True)
