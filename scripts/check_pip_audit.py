#!/usr/bin/env python3
"""Run pip-audit and decide whether CI should fail (issue #97).

Policy: a vulnerability fails the job only when a fixed version exists. A
vulnerability with no fix yet (nothing we can do but wait upstream) is a warning
and does not break the build, so an unfixable CVE in a transitive dependency
cannot block every pull request.

Usage:
    python scripts/check_pip_audit.py            # audit the current environment
    python scripts/check_pip_audit.py some.json  # grade a pip-audit JSON report

With no argument it shells out to `pip-audit -f json` itself, so CI runs this one
script. pip-audit's own exit code is ignored on purpose; this script owns the
pass/fail decision.
"""

from __future__ import annotations

import json
import subprocess
import sys


def load_report(argv: list[str]) -> dict:
    if len(argv) > 1:
        with open(argv[1], encoding="utf-8") as fh:
            return json.load(fh)
    proc = subprocess.run(
        [sys.executable, "-m", "pip_audit", "-f", "json"],
        capture_output=True,
        text=True,
    )
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="")
    if not proc.stdout.strip():
        # pip-audit produced no JSON at all: a real tool error, fail loudly.
        print("pip-audit produced no JSON output", file=sys.stderr)
        sys.exit(2)
    return json.loads(proc.stdout)


def grade(report: dict) -> int:
    fixable: list[str] = []
    unfixable: list[str] = []
    for dep in report.get("dependencies", []):
        name = dep.get("name", "?")
        version = dep.get("version", "?")
        for vuln in dep.get("vulns", []) or []:
            vid = vuln.get("id", "?")
            fixes = vuln.get("fix_versions") or []
            line = f"{name} {version}: {vid}"
            if fixes:
                fixable.append(f"{line} -> fixed in {', '.join(fixes)}")
            else:
                unfixable.append(f"{line} -> no fix available yet")

    if unfixable:
        print("::warning::pip-audit found vulnerabilities with no fix yet "
              "(not failing the build):")
        for line in unfixable:
            print(f"  WARN {line}")

    if fixable:
        print("::error::pip-audit found vulnerabilities that have a fix "
              "available (failing the build):")
        for line in fixable:
            print(f"  FAIL {line}")
        print(f"\n{len(fixable)} fixable vulnerability(ies). "
              "Bump the pinned version(s) above.")
        return 1

    if unfixable:
        print(f"\n{len(unfixable)} vulnerability(ies), none fixable yet. Passing.")
    else:
        print("pip-audit: no known vulnerabilities.")
    return 0


def main() -> int:
    return grade(load_report(sys.argv))


if __name__ == "__main__":
    raise SystemExit(main())
