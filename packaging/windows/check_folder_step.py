"""Windows CI check of setup's Folder step in the installed app, which must be open already.

Presses "Choose folder", waits for the computer's folder window, presses its OK, and checks the page
shows what was picked. Then pastes an address the way Windows copies it, and checks it is saved.
"""

import ctypes
import html
import http.cookiejar
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes
from pathlib import Path

from canvas_getter.user import User
from canvas_getter.web.launcher import page_url, read_state, state_file

user32 = ctypes.windll.user32
WM_COMMAND, IDOK = 0x0111, 1
WAIT = 60


def dialogs() -> dict[int, str]:
    """Every visible dialog window now: handle and title."""
    found: dict[int, str] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        name, title = ctypes.create_unicode_buffer(100), ctypes.create_unicode_buffer(200)
        user32.GetClassNameW(hwnd, name, 100)
        user32.GetWindowTextW(hwnd, title, 200)
        if name.value == "#32770" and user32.IsWindowVisible(hwnd):
            found[hwnd] = title.value
        return True

    user32.EnumWindows(each, 0)
    return found


def main() -> int:
    user = User()
    state = read_state(state_file(user))
    if state is None:
        print("FAIL: the app's page is not running")
        return 1
    base = page_url(state)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def box(page: str) -> str:
        return html.unescape(re.search(r'<input id="folder"[^>]* value="([^"]*)"', page)[1])

    def post(path: str, **fields: str) -> tuple[str, str]:
        page = opener.open(base + "setup/folder").read().decode()
        fields["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
        request = urllib.request.Request(base + path, urllib.parse.urlencode(fields).encode(),
                                         {"Origin": base.split("/", 3)[0] + "//" + base.split("/")[2]})
        try:
            with opener.open(request, timeout=WAIT + 30) as answer:
                return answer.url, answer.read().decode()
        except urllib.error.HTTPError as e:
            return e.url, e.read().decode()

    failed = []
    before, answer = dialogs(), []
    click = threading.Thread(target=lambda: answer.append(post("setup/folder/choose", folder="")), daemon=True)
    click.start()
    window, end = None, time.monotonic() + WAIT
    while window is None and click.is_alive() and time.monotonic() < end:
        window = next((h for h in dialogs() if h not in before), None)
        time.sleep(0.2)
    if window is None:
        failed.append("Choose folder did not open a window")
    else:
        time.sleep(1)
        print("window:", dialogs().get(window), "| in front:", user32.GetForegroundWindow() == window)
        user32.PostMessageW(window, WM_COMMAND, IDOK, 0)
    click.join(30)
    if answer:
        url, page = answer[0]
        note = re.findall(r'role="(?:status|alert)"[^>]*>([^<]+)', page)
        print("result:", urllib.parse.urlsplit(url).query, "| box:", box(page), "| page says:", note)
        if "window=picked" not in url:
            failed.append("the picked folder did not reach the page")
    else:
        failed.append("the page never answered")

    mine = Path.home() / "Documents" / "Pasted coursework"
    url, page = post("setup/folder", folder=f'"{mine}"')
    print("pasted:", urllib.parse.urlsplit(url).query, "| box:", box(page))
    if "done=folder" not in url or Path(box(page)) != mine or User().storage_path != mine:
        failed.append("a pasted folder was not saved")

    log = user.config_file.parent / "web.log"
    if failed and log.exists():
        print("web.log:", *[line for line in log.read_text(encoding="utf-8").splitlines() if "folder window" in line],
              sep="\n  ")
    print(*(f"FAIL: {f}" for f in failed), sep="\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
