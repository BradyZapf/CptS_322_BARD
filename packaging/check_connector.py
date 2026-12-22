"""Start the MCP connector and talk to it over stdio, as an AI app would (CI and by hand).

    python packaging/check_connector.py PROGRAM [ARGS...] [--expect COURSE]

Runs initialize, tools/list and the read-only tool list_courses. Every line on the program's
stdout must be MCP. COURSE (default DEMO-101) must be in the answer. Exit 0: it works.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading

TIMEOUT = 120  # seconds for one answer; a first start on a CI machine can be slow


class Failed(Exception):
    pass


def _reader(stream, lines: queue.Queue) -> None:
    for line in stream:
        lines.put(line)
    lines.put(b"")  # the program closed its output


def check(command: list[str], expect: str, timeout: float = TIMEOUT) -> None:
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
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
        result = ask(3, "tools/call", {"name": "list_courses", "arguments": {}})
        text = "".join(part.get("text", "") for part in result["content"])
        if result.get("isError") or expect not in text:
            raise Failed(f"list_courses did not list {expect}: {text}")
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
    print(f"The connector answered and listed {expect}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
