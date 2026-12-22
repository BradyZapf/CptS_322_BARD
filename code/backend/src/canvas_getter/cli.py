"""The command line. Plays the SyncCourseworkUI <<boundary>> role until the web page exists.

    python -m canvas_getter connect [--replace]  FR-01  (S1-01, S2-17)
    python -m canvas_getter disconnect       FR-01  (S2-17)
    python -m canvas_getter sync [--term T] [--ocr | --no-ocr]  FR-02  (S1-00 + S1-02a, S1-02b; #130)
    python -m canvas_getter due              FR-07  (S1-03)
    python -m canvas_getter search "late policy" [--exact | --meaning]   FR-06, FR-11  (S1-04, S3-13)
    python -m canvas_getter semantic download|rebuild|status           FR-11  (S3-13)
    python -m canvas_getter erase            FR-10  (S1-05)
    python -m canvas_getter ocr download     S3-12: get the OCR model once (about 1.7 GB)
    python -m canvas_getter ocr on|off|status   #130: OCR on sync is off unless turned on here
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import io
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from . import last_sync, ocr, schedule, setup
from .canvas_connection import CanvasUnreachable, NotAvailable
from .coverage_report import REFUSED_ENDINGS, build_coverage, render
from .models import CourseItem, FileStatus
from .names import SLUG
from .search_index import SearchIndex
from .semantic import (
    INSTALL_HINT,
    MODEL_DOWNLOAD_SIZE,
    MODEL_NAME,
    VectorIndex,
    download_model,
    load_embedder,
    model_dir,
)
from .sync import COULD_NOT_WRITE, TOKEN_REJECTED, SyncCoursework, describe_meaning_update
from .sync_report import SyncReport
from .user import User

REVOKE_HINT = ("Also delete the access key (token) in Canvas: Account > Settings > Approved "
               "Integrations.")
REJECTED_LINE = "Canvas did not accept that access key."
# #132: why Canvas usually turns a new token down, in words a first-time student follows
REJECTED_REASONS = ("Usually it was only partly copied: go back to Canvas, make a new one and copy "
                    "the whole thing. It may also have expired or been deleted in Canvas. If Canvas "
                    "has no + New Access Token button, your school has turned access tokens off and "
                    "Canvas Getter cannot connect; ask the Canvas help desk at your school.")
SAVED_TOKEN_REJECTED = ("Canvas did not accept your saved token: it expired or was removed in Canvas.\n"
                        "Put in a new one with: canvas-getter connect --replace")


def show_progress(line: str) -> None:
    """S2-03. Progress goes to stderr, so `canvas-getter sync > report.txt` keeps it out of the
    report (`2> progress.txt` saves only the progress)."""
    print(line, file=sys.stderr, flush=True)


@dataclass
class SyncOutcome:
    """What one sync produced, ready to show. The CLI prints it; the web page (S3-10) shows it."""

    connected: bool = True
    token_rejected: bool = False
    folder_problem: str = ""  # #132: the chosen archive folder is gone, so nothing was synced
    no_course_list: bool = False  # #132: Canvas did not give the course list, so nothing was synced
    saved: int = 0  # items saved by this sync
    summary: str = ""  # SyncReport.summarize()
    coverage: str = ""  # the rendered coverage report
    # #132: for the web page's "Setup complete" summary: (code, name, items saved this sync,
    # items Canvas listed) per course read, and every (what, reason) the sync could not get
    courses: list[tuple[str, str, int, int]] = field(default_factory=list)
    missed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def unreached(self) -> list[str]:
        """Chosen courses this sync did not read, so another sync is needed. A course Canvas
        refuses on purpose (403, 404) is not one, and neither is one that is gone from Canvas."""
        codes = {course[0] for course in self.courses}
        if any(what == "past-term course list" for what, _ in self.missed):
            codes |= {what for what, _ in self.missed if what.startswith("course ")}
        return [what for what, reason in self.missed
                if what in codes and not reason.endswith(REFUSED_ENDINGS)]

    @property
    def not_written(self) -> int:
        """How many items this computer could not save (usually a full disk)."""
        return sum(1 for _, reason in self.missed if COULD_NOT_WRITE in reason)

    @property
    def unfinished(self) -> bool:
        """True if a course or a file could not be reached, or not saved on this computer."""
        return bool(self.unreached) or bool(self.not_written) or any(
            what == "past-term course list" or reason.startswith("cannot reach Canvas")
            for what, reason in self.missed)


def sync_ocr(use_ocr: bool, saved: str = "") -> ocr.OcrReader | ocr.MissingOcr:
    """#130. The OCR a sync reads scans with. Off (the default): none, and a scan's reason says
    how to turn it on; the engine is not even looked for. On: what this computer has (S3-12),
    checked once per sync. Nothing is ever installed or downloaded here. `saved` is the engine
    picked in Settings (#136)."""
    light = ocr._light_installed()
    can_run = light or ocr._extra_installed()  # the same check the Setup page makes
    if not can_run and (not use_ocr or getattr(sys, "frozen", False)):
        return ocr.MissingOcr("")  # nothing to turn on here, so a scan's reason suggests nothing
    if not use_ocr:
        picked_light = light and ocr.chosen_engine(saved) == ocr.LIGHT
        return ocr.MissingOcr(ocr.OCR_OFF_HINT_LIGHT if picked_light else ocr.OCR_OFF_HINT)
    return ocr.find_engine(saved) if saved else ocr.find_engine()


def run_sync(user: User, progress: Callable[[str], None] | None = None,
             term: str | None = None, use_ocr: bool | None = None) -> SyncOutcome:
    """Run one sync with the saved connection and choices, and build its report texts. Shared by
    the CLI and the web page so neither copies the other's logic (S3-10). `use_ocr` overrides
    the saved OCR setting for this sync (#130: `canvas-getter sync --ocr` / `--no-ocr`); None
    follows it."""
    conn = user.load_connection()
    if conn is None:
        return SyncOutcome(connected=False)
    problem = user.folder_problem()
    if problem:  # before anything could make the folder again, empty
        return SyncOutcome(folder_problem=problem)
    choices = user.load_choices()
    # #132: how it ended is written down, so the page can say so for a scheduled sync too
    with last_sync.recording(user.config_file) as record:
        from .web.browse import first_seen_times
        synced_before = bool(first_seen_times(user.storage_path))  # asked before this sync adds any
        engine = sync_ocr(choices.ocr if use_ocr is None else use_ocr,
                          ocr.saved_engine(user.config_file))
        if isinstance(engine, ocr.OcrReader):  # #136: the time limit for this sync
            engine.budget = ocr.saved_limit(user.config_file) * 60 or None
        report = SyncCoursework(conn, user.storage_path, progress=progress,
                                choices=choices, ocr=engine).sync(term)
        rejected = any(reason == TOKEN_REJECTED for _, reason in report.missed)
        no_course_list = any(what == "course list" for what, _ in report.missed)
        courses = [(c.code, c.course_name, sum(1 for e in report.entries if e.startswith(c.code + "/")),
                    len(c.items)) for c in report.courses]
        outcome = SyncOutcome(saved=len(report.entries), courses=courses,
                              missed=list(report.missed), no_course_list=no_course_list)
        if rejected:
            record.state = last_sync.KEY_REJECTED
        elif not no_course_list and not outcome.unfinished:
            record.state = last_sync.DONE
    # kept for later only if something was read; otherwise the older result stays
    unreached = outcome.unreached
    if not no_course_list and (record.state == last_sync.DONE or report.entries
                               or any(c[0] not in unreached for c in courses)):
        last_sync.write_result(user.config_file, last_sync.SyncResult(
            folder=str(user.storage_path), saved=len(report.entries),
            unfinished=rejected or outcome.unfinished, unreached=len(unreached),
            not_written=outcome.not_written, courses=courses,
            missed=_by_course(report), missed_total=len(report.missed)))
    if rejected:
        return SyncOutcome(token_rejected=True, saved=len(report.entries))
    outcome.coverage = render(build_coverage(report.courses, report.missed, report.sync_date,
                                             report.part_outcomes, synced_before))
    outcome.summary = report.summarize()
    if isinstance(engine, ocr.OcrReader) and engine.pages_read >= 3:
        ocr.record_rate(ocr.LIGHT if engine.name == ocr.LIGHT_ENGINE_NAME else ocr.ACCURATE,
                        engine.spent / engine.pages_read)
    if line := ocr.waiting_line(*ocr.waiting_in(user.storage_path)):
        outcome.summary += "\n" + line
    return outcome


def _by_course(report: SyncReport) -> list[tuple[str, str, str, bool]]:
    """Each miss as (course code or "", what, why, saved anyway). The report names only the
    file, item or course, so the course is looked up among the items this sync read."""
    named: dict[str, list[tuple[str, CourseItem]]] = {}
    for course in report.courses:
        for item in course.items:
            for name in {item.title, getattr(item, "file_name", "")} - {""}:
                for suffix in ("", " (replies)", " (submission)"):
                    named.setdefault(name + suffix, []).append((course.code, item))
    codes = {course.code for course in report.courses}
    result = []
    for what, reason in report.missed:
        found = named.get(what, [])
        # two courses can each have a "syllabus.pdf": the one whose own reason matches is it
        exact = [f for f in found if getattr(f[1], "status_reason", "") == reason]
        found = exact or found
        owners = {code for code, _ in found}
        code = what if what in codes or what.startswith("course ") else \
            owners.pop() if len(owners) == 1 else ""
        status = getattr(exact[0][1], "status", None) if exact else None
        result.append((code, what, reason, status in (FileStatus.SAVED, FileStatus.UNREADABLE)))
    return result


class SyncCourseworkUI:
    """SyncCourseworkUI: starts a sync (startSync) and shows the report (displayReport)."""

    def __init__(self, user: User):
        self.user = user

    def start_sync(self, term: str | None, quiet: bool = False, use_ocr: bool | None = None) -> int:
        """Run one sync and show its report. 1 if Canvas rejected the saved token, else 0.
        `use_ocr` overrides the saved OCR setting for this sync only (#130)."""
        outcome = run_sync(self.user, None if quiet else show_progress, term, use_ocr)
        if not outcome.connected:
            print("Not connected yet. Run: python -m canvas_getter connect")
            return 0
        if outcome.folder_problem:
            print(outcome.folder_problem)
            return 1
        if outcome.token_rejected:
            # S2-17: one plain message with the one command that fixes it, not the usual report
            print(SAVED_TOKEN_REJECTED)
            if outcome.saved:
                print(f"The {outcome.saved} items saved before that are kept.")
            return 1
        if not quiet:
            self.display_report(outcome.summary)
        self.display_report(outcome.coverage)
        return 0

    def display_report(self, summary: str) -> None:
        print(summary)


def setup_choices(user: User) -> int:
    """List every Canvas term with file counts and sizes, take the user's course and part
    choices, optionally measure download speed from one in-scope file, then save the scope."""
    conn = user.load_connection()
    if conn is None:
        print("Not connected yet. Run: python -m canvas_getter connect")
        return 1
    try:
        courses = setup.available_courses(conn)
    except (CanvasUnreachable, NotAvailable) as error:
        print(f"Could not list courses: {getattr(error, 'reason', error)}")
        return 1
    print(f"Scanning {len(courses)} courses (this is the slow part; it runs once)...")
    state = {"term": None}

    def show(estimate, number, count):
        course = estimate.course
        assert course is not None
        if course.term != state["term"]:
            print(course.term or "No term")
            state["term"] = course.term
        if estimate.reason:
            details = f"unknown ({estimate.reason})"
        elif estimate.stored:
            details = f"{estimate.file_count} files, {estimate.total_bytes} bytes (already saved)"
        else:
            details = f"{estimate.file_count} files, {estimate.total_bytes} bytes"
        print(f"{number}. {course.code}: {details}")

    try:
        # #114: a past-term course already fully saved is shown from the archive, not rescanned
        estimates, files_by_course = setup.scan_courses(
            conn, courses, progress=show, stored=setup.stored_courses(user.storage_path))
    except (CanvasUnreachable, NotAvailable) as error:
        print(f"Could not scan courses: {getattr(error, 'reason', error)}")
        return 1
    course_ids = _ask_courses(courses)
    past_terms = False
    if course_ids is None:
        # #115: the one first-run question; each past-term course then downloads once
        answer = input("Also download all your past terms? It happens once [y/N]: ").strip().lower()
        past_terms = answer in {"y", "yes"}
    parts = _ask_parts()
    # #132: keep the saved automatic-sync and OCR settings
    saved = user.load_choices()
    choices = setup.SyncChoices(courses=course_ids, parts=parts, schedule=saved.schedule,
                                ocr=saved.ocr, past_terms=past_terms)
    _report_sync_times(conn, estimates, files_by_course, choices)
    user.save_choices(choices)
    print("Sync choices saved.")
    return 0


def _ask_courses(courses: list) -> list[int] | None:
    """#125. Ask which courses to sync until the answer makes sense: numbers separated by commas
    and/or spaces, or all (None: every current course). A bad answer says why and asks again,
    so the slow scan never has to run twice."""
    while True:
        answer = input("Course numbers to sync (all for all active courses): ").strip().lower()
        if answer in {"", "all"}:
            return None
        values = [value for value in re.split(r"[,\s]+", answer) if value]
        if not all(value.isdigit() for value in values):
            print("Use course numbers separated by commas or spaces, or all.")
            continue
        numbers = sorted({int(value) for value in values})
        outside = [n for n in numbers if not 1 <= n <= len(courses)]
        if outside:
            print(f"There is no course {', '.join(map(str, outside))}: pick numbers from 1 to "
                  f"{len(courses)}.")
            continue
        return [courses[number - 1].course_id for number in numbers]


def _ask_parts() -> set[str]:
    """#125. Ask which parts to sync until every name is known (commas and/or spaces)."""
    while True:
        answer = input("Parts to sync (assignments,pages,files,announcements,discussions,submissions; all): ")
        answer = answer.strip().lower()
        if answer in {"", "all"}:
            return set(setup.SYNC_PARTS)
        parts = {part for part in re.split(r"[,\s]+", answer) if part}
        unknown = parts - setup.SYNC_PARTS
        if not unknown:
            return parts
        print("Unknown parts: " + ", ".join(sorted(unknown)) + ". Try again.")


def _report_sync_times(conn, estimates: list[setup.CourseEstimate],
                       files_by_course: dict[int, list], choices: setup.SyncChoices) -> None:
    """Offer to measure download speed from one file the choices would sync, then print a
    rough sync time per course. Reuses the single setup scan: the optional probe picks its file
    from the already-scanned files, and the times are recomputed from the cached estimates, so
    no course is read again. Declining, or having no in-scope file, keeps the times rough."""
    answer = input(
        "Estimate sync time by downloading one file from your selected courses? [y/N]: "
    ).strip().lower()
    rate = None
    if answer in {"y", "yes"}:
        rate = setup.measure_rate_from(conn, files_by_course, choices)
        if rate is None:
            print("Could not measure a download; showing a rough estimate instead.")
    estimates = setup.retime(estimates, rate=rate)
    label = "measured" if rate is not None else "rough"
    chosen = set(choices.courses) if choices.courses is not None else None
    for number, estimate in enumerate(estimates, start=1):
        course = estimate.course
        assert course is not None
        # #125: only the courses that were chosen, keeping the numbers the list showed
        if estimate.estimated_seconds is None or (chosen is not None and course.course_id not in chosen):
            continue
        print(f"{number}. {course.code}: about {estimate.estimated_seconds:.1f}s ({label})")
    total = setup.total_for(estimates, selected=choices.courses)
    time_text = (f", about {total.estimated_seconds:.1f}s"
                 if total.estimated_seconds is not None else "")
    lower_bound = "" if total.complete else " (at least; some courses unknown)"
    print(f"Total for {total.course_count} selected course(s): "
          f"{total.file_count} files, {total.total_bytes} bytes{time_text}{lower_bound}")


def change_schedule(user: User, every: str) -> tuple[bool, str]:
    """Turn automatic sync off, daily or weekly, or read its status, and say what happened.

    Returns (worked, the one line to show). The `schedule` command prints the line; the web
    page's Setup page (S3-10) shows it, so the two cannot drift apart. Turning it on needs a
    saved token, because the scheduled sync reads it; turning it off never does."""
    if every == "status":
        return True, schedule.status()
    if every == "off":
        try:
            schedule.disable()
            if user.config_file.exists():
                choices = user.load_choices()
                choices.schedule = "off"
                user.save_choices(choices)
        except (OSError, ValueError) as error:
            return False, f"Could not change the sync schedule: {error}"
        return True, schedule.status()
    if user.load_connection() is None:
        return False, "Not connected yet. Run: python -m canvas_getter connect"
    choices = user.load_choices()
    try:
        schedule.enable(every)
        choices.schedule = every
        user.save_choices(choices)
    except (OSError, ValueError) as error:
        return False, f"Could not change the sync schedule: {error}"
    return True, schedule.status()


def set_schedule(user: User, every: str) -> int:
    """Set automatic sync after confirming a saved local token exists."""
    worked, line = change_schedule(user, every)
    print(line)
    return 0 if worked else 1


def ocr_setting(user: User, action: str) -> int:
    """#130. Turn OCR on sync on or off (saved with the other sync choices), or say whether it
    is on. Turning it on installs and downloads nothing: if the engine or model is missing, it
    says how to get them, and syncs report scans with that hint until they are there."""
    choices = user.load_choices()
    saved = ocr.saved_engine(user.config_file)
    light = ocr.chosen_engine(saved) == ocr.LIGHT
    if action == "status":
        state = "on" if choices.ocr else f"off ({ocr.OCR_OFF_HINT_LIGHT if light else ocr.OCR_OFF_HINT})"
        print(f"OCR on sync is {state}.")
        if choices.ocr:
            engine = ocr.find_engine(saved) if saved else ocr.find_engine()
            if isinstance(engine, ocr.MissingOcr):
                print(f"But it cannot run yet: {engine.hint}.")
        return 0
    choices.ocr = action == "on"
    try:
        user.save_choices(choices)
    except (OSError, ValueError) as error:
        print(f"Could not change the OCR setting: {error}")
        return 1
    if not choices.ocr:
        print("OCR on sync is off. Scans are listed as unreadable in the report.")
        return 0
    cost = ("It uses the light engine, a few seconds a page." if light
            else f"OCR is {ocr.LAPTOP_WARNING} (about 20 to 45 s a page).")
    print("OCR on sync is on. The next sync reads scans, including ones skipped before.\n"
          f"{cost} Turn it off with: canvas-getter ocr off")
    engine = ocr.find_engine(saved) if saved else ocr.find_engine()
    if isinstance(engine, ocr.MissingOcr):
        print(f"But it cannot run yet: {engine.hint}.")
    return 0


def _stop_automatic_sync() -> list[str]:
    """Turn automatic sync off with the access key it needs. Returns the line to show, or
    nothing when it was off already."""
    if schedule.status() == "off":
        return []
    try:
        schedule.disable()
    except OSError as error:
        return [f"Automatic sync could not be turned off: {error}. It cannot reach Canvas without "
                "the access key."]
    return ["Automatic sync was turned off too."]


def canvas_address(text: str) -> str | None:
    """#132. A Canvas address as typed or pasted ("wsu.instructure.com", a course link) cut down
    to "https://host", or None when it is not a web address. http:// is kept only for a
    computer's own name (a test server); a school's Canvas is always https, so a typed http://
    becomes https:// and the access key is never sent unprotected."""
    text = text.strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    host = parts.hostname or ""
    try:
        parts.port  # noqa: B018  (raises ValueError for "javascript:alert(1)" and the like)
    except ValueError:
        return None
    if parts.scheme not in ("https", "http") or not re.fullmatch(r"[a-z0-9.-]+", host) or " " in text:
        return None
    local = parts.scheme == "http" and host in ("localhost", "127.0.0.1")
    return f"{'http' if local else 'https'}://{parts.netloc}"


def check_and_save_token(user: User, url: str, token: str) -> tuple[bool, list[str]]:
    """FR-01, S2-17, #132. Check a token with Canvas and save it only if Canvas accepts it.
    Returns (connected, the lines to show). Shared by `canvas-getter connect` and the web page,
    so both say the same. A failed replace keeps the old token, and the token is never in a line."""
    had_token = user.config_file.exists()
    address = canvas_address(url)
    lines: list[str] = []
    accepted: bool | None = None
    if address is None:
        lines.append(f"{url.strip() or 'That'} is not a web address. Use your school's Canvas "
                     "address, like https://yourschool.instructure.com.")
    elif not token.strip():
        lines.append("Paste your access key first.")
    else:
        try:
            accepted = user.connect_canvas(address, token.strip())
        except (requests.ConnectionError, requests.Timeout):
            # #60: the token was never checked, so do not say Canvas rejected it
            lines.append(f"Could not reach Canvas at {address}. Check that it is your "
                         "school's Canvas address, and your internet connection.")
        except requests.RequestException:
            lines.append(f"{address} did not answer like Canvas does. Check the address.")
        except OSError as error:
            lines.append(f"Canvas accepted the key, but Canvas Getter could not save it: "
                         f"{error.strerror or error}.")
    if accepted:
        last_sync.forget_rejected_key(user.config_file)
        return True, ["Connected."]
    if accepted is False:
        lines.append(REJECTED_LINE)
        lines.append(REJECTED_REASONS)
    if had_token:
        lines.append("The new access key was not saved; your old one is still saved.")
    return False, lines


def connect(user: User, replace: bool) -> int:
    """FR-01, S2-17. With a saved token, say so and ask nothing (no call to Canvas) unless
    --replace. A new token is saved only after Canvas accepts it, so a failed replace keeps the
    old one."""
    saved = user.load_connection()
    if saved is not None and not replace:
        print(f"Already connected to {saved.canvas_url}.\n"
              "To put in a new token: canvas-getter connect --replace\n"
              "To remove the token and keep your archive: canvas-getter disconnect")
        return 0
    url = input("Canvas address (e.g. https://wsu.instructure.com): ")
    token = getpass.getpass("Access token: ")
    worked, lines = check_and_save_token(user, url, token)
    print("\n".join(lines))
    return 0 if worked else 1


def remove_token(user: User) -> tuple[bool, list[str]]:
    """S2-17, #132. Remove the saved token and nothing else. Returns (worked, the lines to
    show); shared by `canvas-getter disconnect` and the web page."""
    try:
        removed = user.disconnect()
    except OSError as e:
        return False, [f"Could not remove the saved token at {user.config_file}: {e.strerror or e}. "
                       "Nothing was changed."]
    if not removed:
        return True, ["Not connected: there is no saved token to remove."]
    return True, [f"Disconnected: the saved access key was removed. Your coursework in "
                  f"{user.storage_path} was not changed.", *_stop_automatic_sync(), REVOKE_HINT]


def disconnect(user: User) -> int:
    """S2-17. Remove the saved token and nothing else."""
    worked, lines = remove_token(user)
    print("\n".join(lines))
    return 0 if worked else 1


def erase_preview(user: User, max_entries: int = 20) -> str | None:
    """FR-10. What `erase` will delete, shown before the user types yes so a wrong folder is
    caught. Top-level entries only: walking a wrongly chosen huge folder would be slow.
    None if there is nothing to erase."""
    lines: list[str] = []
    archive = user.storage_path
    if archive.is_dir():
        entries = sorted(archive.iterdir())
        lines.append(f"  Archive: {archive}  ({len(entries)} item{'' if len(entries) == 1 else 's'})")
        for e in entries[:max_entries]:
            lines.append(f"    {e.name}{'/' if e.is_dir() else ''}")
        if len(entries) > max_entries:
            lines.append(f"    ...and {len(entries) - max_entries} more")
    if user.config_file.exists():
        lines.append(f"  Saved Canvas token: {user.config_file}")
    if user.choices_file.exists():
        lines.append(f"  Saved sync choices: {user.choices_file}")
    if not lines:
        return None
    return "This will permanently delete:\n" + "\n".join(lines)


def erase_confirmed(user: User) -> tuple[bool, list[str]]:
    """FR-10, S2-14, #132. Erase after the user confirmed: the refusal check again, then
    delete_all_data, with what it could not remove as lines. Every outcome ends with the revoke
    reminder, because removing the file never cancels the token in Canvas. Shared by
    `canvas-getter erase` and the web page."""
    refusal = user.erase_refusal()
    if refusal:
        return False, [refusal, REVOKE_HINT]
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        erased = user.delete_all_data()
    failures = [line for line in printed.getvalue().splitlines() if line.strip()]
    if erased:
        return True, ["Erased. " + REVOKE_HINT, *_stop_automatic_sync()]
    return False, failures + ["Some things could not be removed (see above). The erase is NOT "
                              "complete.", REVOKE_HINT]


def erase(user: User) -> int:
    """FR-10, S2-14. An unsafe folder is refused before asking anything. The revoke reminder
    is shown after every outcome but "nothing to erase" and "not confirmed", because removing
    the file never cancels the token in Canvas. 1 if refused or not complete, else 0."""
    refusal = user.erase_refusal()
    if refusal:
        print(refusal)
        print(REVOKE_HINT)
        return 1
    preview = erase_preview(user)
    if preview is None:
        print("Nothing to erase.")
        return 0
    if input(f"{preview}\nType yes to erase everything: ").strip().lower() != "yes":
        print("Nothing was erased.")
        return 0
    worked, lines = erase_confirmed(user)
    print("\n".join(lines))
    return 0 if worked else 1


def search(user: User, query: str, mode: str) -> int:
    """FR-06, FR-11. Hybrid by default; --exact is keyword only, --meaning meaning only."""
    index = SearchIndex(user.storage_path / "index.db")
    hits = index.search(query, mode=mode)
    # The "how it matched" label only means something when both kinds of search ran.
    reason = index.meaning_off_reason() if mode != "exact" and query.strip() else None
    if not hits:
        print("Nothing in your archive matches that.")
    for h in hits:
        how = f"  ({h.match})" if mode != "exact" and reason is None and h.match else ""
        print(f"[{h.source()}]{how}\n  {h.snippet}\n")
    if reason:
        print(reason)
        return 1 if mode == "meaning" else 0
    return 0


def semantic(user: User, action: str) -> int:
    """S3-13. `download` fetches the model (rules 2 and 6: once, never during a sync or a
    search; #132: first-time setup on the page does the same in the background). `rebuild` embeds the whole archive again.
    `status` says whether search by meaning is on."""
    if action == "download":
        try:
            import fastembed  # noqa: F401  (only to check the extra is there before saying anything)
        except ImportError:
            print(INSTALL_HINT)
            return 1
        print(f"Downloading the search-by-meaning model {MODEL_NAME} ({MODEL_DOWNLOAD_SIZE}) to {model_dir()}.\n"
              "This is the only time Canvas Getter downloads it; your coursework is not sent anywhere.")
        try:
            where = download_model()
        except ImportError:
            print(INSTALL_HINT)
            return 1
        except Exception as e:
            print(f"Could not download the model: {e}")
            return 1
        print(f"Done: the model is in {where}. Run  canvas-getter semantic rebuild  "
              "(or the next  canvas-getter sync ) to index your archive.")
        return 0
    embedder, reason = load_embedder()
    vectors = VectorIndex(user.storage_path / "index.db")
    if action == "status":
        if embedder is None:
            print(reason)
            return 0
        note = ""
        if vectors.model() not in (None, embedder.model_name):
            note = " (built with another model: run  canvas-getter semantic rebuild )"
        print(f"Search by meaning is on: model {embedder.model_name}, {vectors.passage_count()} passages "
              f"indexed{note}.")
        return 0
    # rebuild
    if embedder is None:
        print(reason)
        return 1
    if not (user.storage_path / "index.db").exists():
        print("Nothing to index yet: run  canvas-getter sync  first.")
        return 1
    result = vectors.update(embedder, force=True, progress=show_progress)
    print(describe_meaning_update(result))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=SLUG, description="Your Canvas coursework, on your computer.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("connect")
    c.add_argument("--replace", action="store_true", help="put in a new token instead of the saved one")
    sub.add_parser("disconnect", help="remove the saved token and keep the archive")
    s = sub.add_parser("sync")
    s.add_argument("--term")
    s.add_argument("--quiet", action="store_true", help="write only the final coverage report")
    use_ocr = s.add_mutually_exclusive_group()
    use_ocr.add_argument("--ocr", dest="use_ocr", action="store_const", const=True,
                         help="read scans with OCR this sync, whatever the saved setting "
                              f"({ocr.LAPTOP_WARNING})")
    use_ocr.add_argument("--no-ocr", dest="use_ocr", action="store_const", const=False,
                         help="do not read scans with OCR this sync")
    s.set_defaults(use_ocr=None)
    sub.add_parser("setup", help="choose courses and content for later syncs")
    scheduled = sub.add_parser("schedule", help="set automatic sync")
    scheduled.add_argument("every", choices=("daily", "weekly", "off", "status"))
    sub.add_parser("due")
    q = sub.add_parser("search")
    q.add_argument("query")
    how = q.add_mutually_exclusive_group()
    how.add_argument("--exact", dest="mode", action="store_const", const="exact",
                     help="exact words only (keyword search)")
    how.add_argument("--meaning", dest="mode", action="store_const", const="meaning",
                     help="by meaning only")
    q.set_defaults(mode="hybrid")
    m = sub.add_parser("semantic", help="search by meaning: download the model, rebuild, status")
    m.add_argument("action", choices=["download", "rebuild", "status"])
    sub.add_parser("erase")
    o = sub.add_parser("ocr", help="OCR for scanned PDFs and images")
    o.add_argument("action", choices=["download", "on", "off", "status"],
                   help="download: get the OCR model once (about 1.7 GB); a sync never downloads. "
                        "on/off: read scans on sync or not (off by default; "
                        f"{ocr.LAPTOP_WARNING}). status: which it is")
    a = p.parse_args(argv)

    if a.cmd == "ocr" and a.action == "download":  # needs no Canvas connection or archive
        return ocr.download_and_check()

    user = User()
    if a.cmd in ("setup", "due", "search", "semantic"):  # sync and erase check for themselves
        problem = user.folder_problem()
        if problem:
            print(problem)
            return 1
    try:
        if a.cmd == "connect":
            return connect(user, a.replace)
        elif a.cmd == "disconnect":
            return disconnect(user)
        elif a.cmd == "sync":
            if not a.quiet:
                return SyncCourseworkUI(user).start_sync(a.term, use_ocr=a.use_ocr)
            lock = schedule.acquire_lock()
            if lock is None:
                print("already running")
                return 0
            try:
                return SyncCourseworkUI(user).start_sync(a.term, quiet=True, use_ocr=a.use_ocr)
            finally:
                schedule.release_lock(lock)
        elif a.cmd == "setup":
            return setup_choices(user)
        elif a.cmd == "schedule":
            return set_schedule(user, a.every)
        elif a.cmd == "due":
            for asg in user.list_upcoming_work(datetime.now(timezone.utc)):
                due = asg.due_local()
                when = f"{due:%a %m-%d %H:%M}" if due else "no due date"
                print(f"{when}  {asg.course_code}  {asg.title}")
        elif a.cmd == "search":
            return search(user, a.query, a.mode)
        elif a.cmd == "semantic":
            return semantic(user, a.action)
        elif a.cmd == "erase":
            return erase(user)
        elif a.cmd == "ocr":
            return ocr_setting(user, a.action)
    except NotImplementedError as e:
        print(f"{e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
