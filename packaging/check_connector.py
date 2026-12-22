"""Start the MCP connector and talk to it over stdio, as an AI app would (CI and by hand).

    python packaging/check_connector.py PROGRAM [ARGS...] [--expect COURSE]

Runs initialize, tools/list and the read-only tool list_courses. Every line on the program's
stdout must be MCP. COURSE (default DEMO-101) must be in the answer. Then starts it again on a
temporary folder of its own holding a made-up one-page PDF, and view_page must answer with a
picture, so a build without the drawing libraries fails here. Exit 0: it works.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

TIMEOUT = 120  # seconds for one answer; a first start on a CI machine can be slow


class Failed(Exception):
    pass


def _reader(stream, lines: queue.Queue) -> None:
    for line in stream:
        lines.put(line)
    lines.put(b"")  # the program closed its output


def small_pdf() -> bytes:
    """A one-page PDF with a black box, made by hand so this script needs no library."""
    box = b"10 10 80 80 re f"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(box), box)]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, table)
    return bytes(out)


def check(command: list[str], expect: str, timeout: float = TIMEOUT) -> None:
    def courses(ask) -> None:  # type: ignore[no-untyped-def]
        result = ask("list_courses", {})
        text = "".join(part.get("text", "") for part in result["content"])
        if result.get("isError") or expect not in text:
            raise Failed(f"list_courses did not list {expect}: {text}")

    def picture(ask) -> None:  # type: ignore[no-untyped-def]
        result = ask("view_page", {"path": "CHECK-1/files/check.pdf", "page": 1})
        if result.get("isError") or not any(part.get("type") == "image" and part.get("data")
                                            for part in result["content"]):
            raise Failed(f"view_page did not answer with a picture: {result['content']}")

    _session(command, None, courses, timeout)
    # A folder of its own, so nothing is ever written into the user's coursework.
    with tempfile.TemporaryDirectory() as tmp:
        files = Path(tmp) / "archive" / "CHECK-1" / "files"
        files.mkdir(parents=True)
        (files / "check.pdf").write_bytes(small_pdf())
        env = os.environ | {"CANVAS_GETTER_HOME": str(Path(tmp) / "archive"),
                            "CANVAS_GETTER_CONFIG": str(Path(tmp) / "config.json")}
        _session(command, env, picture, timeout)


def _session(command: list[str], env: dict | None, call, timeout: float) -> None:  # type: ignore[no-untyped-def]
    """One run of the program: initialize, tools/list, `call`, then close its input."""
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
    lines: queue.Queue = queue.Queue()
    errors: list[bytes] = []
    threading.Thread(target=_reader, args=(proc.stdout, lines), daemon=True).start()
    drain = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
    drain.start()

    def send(message: dict) -> None:
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def ask(number: int, method: str, params: dict) -> dict:
        send({"id": number, "method": method, "params": params})
        while True:
            try:
                line = lines.get(timeout=timeout)
            except queue.Empty:
                raise Failed(f"no answer to {method} within {timeout} seconds") from None
            if not line:
                raise Failed(f"the program stopped before answering {method}")
            try:
                message = json.loads(line.decode("utf-8"))
                assert message["jsonrpc"] == "2.0"
            except (ValueError, KeyError, TypeError, AssertionError):
                raise Failed(f"printed something that is not MCP on stdout: {line!r}") from None
            if message.get("id") == number:
                if "error" in message:
                    raise Failed(f"{method} failed: {message['error']}")
                return message["result"]

    try:
        ask(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "check_connector", "version": "1"}})
        send({"method": "notifications/initialized"})
        names = [tool["name"] for tool in ask(2, "tools/list", {})["tools"]]
        if "list_courses" not in names:
            raise Failed(f"list_courses is not among the tools: {names}")
        call(lambda tool, arguments: ask(3, "tools/call", {"name": tool, "arguments": arguments}))
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            raise Failed("did not stop when its input closed") from None
        while (line := lines.get(timeout=30)):
            raise Failed(f"printed something extra on stdout: {line!r}")
    except (Failed, OSError) as error:
        proc.kill()
        proc.wait()
        drain.join(timeout=5)
        said = b"".join(errors).decode("utf-8", "replace")[-4000:]
        raise Failed(f"{error}\nIts error output:\n{said}") from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def main(argv: list[str]) -> int:
    expect = "DEMO-101"
    if len(argv) >= 2 and argv[-2] == "--expect":
        argv, expect = argv[:-2], argv[-1]
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        check(argv, expect)
    except (Failed, OSError) as error:
        print(f"The connector check failed: {error}", file=sys.stderr)
        return 1
    print(f"The connector answered and listed {expect} and showed a page.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
