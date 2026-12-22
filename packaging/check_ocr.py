"""Prove that reading scans works in a built app, end to end (#136; CI and by hand).

    python packaging/check_ocr.py PROGRAM [--timeout SECONDS]

Everything is made up and temporary: a home folder, a config, and a fake Canvas on
https://127.0.0.1 (its own throwaway certificate, trusted through REQUESTS_CA_BUNDLE) whose course
holds a scanned PDF drawn here. The script starts PROGRAM as a double-click would, connects,
presses Light's set-up button through the page's own route, runs the first sync from the
page, checks the scan's words are saved and found by search, then runs `PROGRAM sync --quiet`
(what automatic sync runs) after a second scan appears. Needs Pillow and openssl. Exit 0: it works.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WHEN = "2026-09-01T12:00:00Z"
FIRST, SECOND = "PHOTOSYNTHESIS", "MITOCHONDRIA"


def scan(word: str) -> bytes:
    """A PDF that is only a picture of `word`."""
    image = Image.new("RGB", (1100, 260), "white")
    # over ocr.MIN_OCR_LETTERS: a few stray letters do not count as a page of text
    ImageDraw.Draw(image).multiline_text((30, 50), f"{word} lecture notes\nfor made up biology 4821",
                                         fill="black", font=ImageFont.load_default(size=56))
    out = io.BytesIO()
    image.save(out, "PDF", resolution=100)
    return out.getvalue()


class Canvas(BaseHTTPRequestHandler):
    files: dict[int, tuple[str, bytes]] = {}
    base = ""

    def log_message(self, *args) -> None:
        pass

    def send(self, body, status: int = 200, kind: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def file(self, number: int) -> dict:
        name, data = self.files[number]
        return {"id": number, "display_name": name, "filename": name, "size": len(data),
                "content-type": "application/pdf", "url": f"{self.base}/download/{number}",
                "created_at": WHEN, "updated_at": WHEN, "modified_at": WHEN, "folder_id": 1,
                "locked_for_user": False}

    def do_GET(self) -> None:  # noqa: N802  (http.server's name)
        path = urllib.parse.urlparse(self.path).path.rstrip("/")
        course = {"id": 1, "name": "Made-up Biology", "course_code": "DEMO-101",
                  "workflow_state": "available", "enrollments": [{"type": "student"}],
                  "term": {"id": 1, "name": "2026 Fall"}}
        if path == "/api/v1/users/self":
            self.send({"id": 7, "name": "Demo Student"})
        elif path == "/api/v1/courses":
            self.send([course])
        elif path == "/api/v1/courses/1":
            self.send(course)
        elif path == "/api/v1/courses/1/files":
            self.send([self.file(number) for number in self.files])
        elif match := re.fullmatch(r"/api/v1/(?:courses/1/)?files/(\d+)", path):
            self.send(self.file(int(match[1])))
        elif match := re.fullmatch(r"/download/(\d+)", path):
            self.send(self.files[int(match[1])][1], kind="application/pdf")
        elif path.endswith(("front_page", "activity_stream/summary")) or re.search(r"/\d+$", path):
            self.send({"errors": [{"message": "not found"}]}, 404)
        else:
            self.send([])


def certificate(folder: Path) -> tuple[Path, Path]:
    """A throwaway certificate for the fake Canvas, gone with the temporary folder."""
    cert, private = folder / "cert.pem", folder / "private.pem"
    openssl = shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"
    config = folder / "openssl.cnf"
    config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=127.0.0.1\n"
                      "[ext]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=CA:TRUE\n", encoding="ascii")
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-config",
                    str(config), "-keyout", str(private), "-out", str(cert)],
                   check=True, capture_output=True)
    return cert, private


class Page:
    """The app's own page, as a browser would use it."""

    def __init__(self, url: str):
        self.url = url
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(CookieJar()))

    def get(self, path: str) -> str:
        with self.opener.open(self.url + path, timeout=60) as answer:
            return answer.read().decode()

    def post(self, path: str, **form: str) -> str:
        token = re.search(r'name="csrf_token" value="([^"]+)"', self.get("setup/connect"))[1]
        data = urllib.parse.urlencode({"csrf_token": token, **form}).encode()
        with self.opener.open(self.url + path, data=data, timeout=120) as answer:
            return answer.read().decode()

    def wait(self, path: str, timeout: float) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            state = json.loads(self.get(path))
            if state["state"] != "running":
                return state
            time.sleep(1)
        raise AssertionError(f"{path} was still running after {timeout:.0f} s")


def saved_text(home: Path) -> str:
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in home.rglob("*.md")).upper()


def check(program: str, timeout: float, work: Path) -> None:
    cert, private = certificate(work)
    canvas = ThreadingHTTPServer(("127.0.0.1", 0), Canvas)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, private)
    canvas.socket = context.wrap_socket(canvas.socket, server_side=True)
    Canvas.base = f"https://127.0.0.1:{canvas.server_address[1]}"
    Canvas.files = {11: ("notes.pdf", scan(FIRST))}
    threading.Thread(target=canvas.serve_forever, daemon=True).start()

    home, config = work / "home", work / "cfg" / "config.json"
    env = dict(os.environ, HOME=str(work), USERPROFILE=str(work), CANVAS_GETTER_HOME=str(home),
               CANVAS_GETTER_CONFIG=str(config), CANVAS_GETTER_MODEL_DIR=str(work / "models"),
               REQUESTS_CA_BUNDLE=str(cert), NO_PROXY="127.0.0.1", BROWSER="true")
    app = subprocess.Popen([program], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        state = None
        for _ in range(120):
            found = [p for p in config.parent.glob("web-*.json") if "address" not in p.name]
            if found:
                try:
                    state = json.loads(found[0].read_text(encoding="utf-8"))
                    if state["port"]:
                        break
                except (ValueError, KeyError):
                    pass
            time.sleep(0.5)
        assert state and state["port"], "the app did not start its page"
        page = Page(f"http://127.0.0.1:{state['port']}/{state['secret']}/")
        time.sleep(1)
        page.post("connect", url=Canvas.base, token="made-up-access-key")
        assert config.is_file(), "the app did not connect to the fake Canvas"
        page.post("setup/download", kind="ocr", engine="light")
        done = page.wait("setup/download/status?kind=ocr", timeout)
        assert done["state"] == "done", f"setting up Light failed: {done['lines']}"
        assert ">Ready.</p>" in page.get("setup/settings"), "the Settings step does not say Ready"
        assert "Light" in page.get("setup/first-sync"), "the First sync step does not name the engine"
        print("Light is set up.")

        page.post("sync")
        sync = page.wait("sync/status", timeout)
        assert sync["state"] == "done", f"the first sync failed: {sync}"
        assert FIRST in saved_text(home), f"the scan's words were not saved: {sync.get('summary')}"
        assert "notes" in page.get("search?q=" + FIRST.lower()).lower(), "search does not find the scan"
        print("The first sync read the scan, and search finds it.")

        Canvas.files[12] = ("later.pdf", scan(SECOND))
        run = subprocess.run([program, "sync", "--quiet"], env=env, capture_output=True, timeout=timeout)
        assert run.returncode == 0, f"the scheduled sync ended with {run.returncode}: {run.stderr[-2000:]}"
        assert SECOND in saved_text(home), "the scheduled sync did not read the new scan"
        print("The scheduled sync used the same engine.")
    finally:
        app.terminate()
        try:
            app.wait(timeout=30)
        except subprocess.TimeoutExpired:
            app.kill()
        canvas.shutdown()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        try:
            check(str(Path(args.program).resolve()), args.timeout, Path(work))
        except (AssertionError, OSError, subprocess.SubprocessError) as error:
            print(f"The OCR check failed: {error}", file=sys.stderr)
            log = Path(work) / "cfg" / "web.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
