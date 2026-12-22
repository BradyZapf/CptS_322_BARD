"""SyncReport: what a sync downloaded and what it missed, and why (FR-04).

Implemented so the sync can run end to end.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from .coverage_report import group_unread, saved_files
from .models import Course


class SyncReport:
    def __init__(self):
        self.sync_date = datetime.now(timezone.utc)
        self.entries: list[str] = []  # one line per thing saved
        self.missed: list[tuple[str, str]] = []  # (what, reason)
        self.courses: list[Course] = []  # the courses this sync read, for the coverage report
        # What a tab really answered, {(course code, part): ("blocked" | "empty", reason)}; only
        # what the items cannot show. Filled by the sync, read by the coverage report.
        self.part_outcomes: dict[tuple[str, str], tuple[str, str]] = {}
        # S3-13c: one line about search by meaning (updated, or off and how to turn it on).
        self.meaning_note = ""

    def record_saved(self, what: str) -> None:
        self.entries.append(what)

    def record_missed(self, file: str, reason: str) -> None:
        """Sequence diagram: recordMissed(file, reason)."""
        self.missed.append((file, reason))

    def summarize(self) -> str:
        """Missed files are grouped by reason ("3 files: forbidden"), not listed one by one,
        so a big course does not flood the user."""
        lines = [f"Saved {len(self.entries)} items."]
        if self.missed:
            lines.append(f"Could not get {len(self.missed)}:")
            for reason, n in Counter(r for _, r in self.missed).most_common():
                lines.append(f"  {n} x {reason}")
        for kind, reason, files in group_unread(saved_files(self.courses)):
            lines.append(f"Saved but not searched: {len(files)} {kind} ({reason}).")
        if self.meaning_note:
            lines.append(self.meaning_note)
        return "\n".join(lines)
