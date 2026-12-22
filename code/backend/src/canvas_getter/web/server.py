"""WebServer: local Flask web page for the Canvas Getter archive (S2-06, NFR-05; actions S3-10).

Security model
--------------
- Binds to 127.0.0.1 only -- not reachable from the network. The one exception is the
  public demo container (Dockerfile), which passes host="0.0.0.0" and serves fake demo data,
  never anyone's coursework.
- Every URL carries a secret; a request whose path does not start with /<secret>/ is refused
  with 403. By default the secret is generated at startup. The demo container passes a fixed
  one so its public link survives a redeploy.
- GET only, with one exception: POST to an action route (S3-10: /<secret>/sync, the three
  Setup actions, /<secret>/setup/scan, /setup/save and /setup/schedule, and the account
  actions /<secret>/connect, /disconnect and /erase, #132).
  PUT/DELETE/PATCH anywhere, and POST anywhere else -> 405. An action POST must also carry this
  run's CSRF token (a hidden form field, compared in constant time) and, when the browser sends
  an Origin header, come from this page's own origin; otherwise -> 403. Actions exist only when
  the page was given a User and listens on 127.0.0.1: the public demo has none.
- No response contains the Canvas token. The page never reads it: actions call backend
  functions (canvas_getter.cli.run_sync, the S3-14 setup functions) that load the connection themselves.
  The Connect form sends a new token in the POST body only; it is passed straight to
  canvas_getter.cli.check_and_save_token and never put in a page, an address, a redirect or a log.
- Content-Security-Policy: default-src 'self' blocks inline script on every page;
  form-action, base-uri and frame-ancestors limit forms, <base> and framing (#123).
- Canvas HTML in an item is cut down to an allowlist of formatting tags (#123).
- X-Content-Type-Options: nosniff on every response.
- Idle shutdown (#132, only when the launcher asks for it): every open page sends a heartbeat
  (GET /<secret>/heartbeat, which changes nothing else) while someone is using it; with no
  heartbeat for `idle_timeout` seconds and no sync, scan or download running, the server stops.
- Path traversal is blocked: any local_path containing ".." resolves outside the
  archive and is refused with 404.
- SVG and HTML files are served as attachments (Content-Disposition: attachment)
  so an uploaded SVG or HTML file with <script> cannot run in the browser.
"""

from __future__ import annotations

import hmac
import html
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import quote

from flask import Flask, Response, abort, jsonify, redirect, render_template, send_file, url_for
from markupsafe import Markup
from werkzeug.datastructures import MultiDict
from werkzeug.serving import ThreadedWSGIServer

from canvas_getter import __version__, archive_folder, grades, last_sync, ocr, schedule
from canvas_getter import setup as canvas_getter_setup
from canvas_getter.cli import (
    REVOKE_HINT,
    change_schedule,
    check_and_save_token,
    erase_confirmed,
    erase_preview,
    remove_token,
)
from canvas_getter.coverage_report import group_unread
from canvas_getter.exporter import Exporter
from canvas_getter.file_text import TEXT_SUFFIXES, is_read_here
from canvas_getter.models import PRIVATE_HEADING, split_posted_header
from canvas_getter.names import APP_NAME, FEEDBACK_EMAIL, RELEASES_URL, SLUG
from canvas_getter.ocr import LAPTOP_WARNING, LIGHT, chosen_engine, save_engine, saved_engine
from canvas_getter.search_index import WEB_MEANING_OFF, SearchIndex
from canvas_getter.semantic import Embedder
from canvas_getter.user import User
from canvas_getter.web import ai_files, extras, folder_dialog
from canvas_getter.web.archive import course_folders
from canvas_getter.web.browse import (
    KIND_LABELS,
    KINDS,
    all_course_views,
    format_local,
    highlight_parts,
    kind_of_path,
    read_course_view,
    snippet_text,
    start_warm_up,
    upcoming,
)
from canvas_getter.web.export import (
    body_from_md,
    build_document,
    build_paste_parts,
    course_items,
    split_assignment_header,
)
from canvas_getter.web.setup_job import DONE as SCAN_DONE
from canvas_getter.web.setup_job import NOT_CONNECTED as SETUP_NOT_CONNECTED
from canvas_getter.web.setup_job import RUNNING as SCAN_RUNNING
from canvas_getter.web.setup_job import TOKEN_REJECTED, SetupJob, size_text, term_order, time_text
from canvas_getter.web.sync_job import ALREADY_RUNNING, IDLE, RUNNING, SCHEDULED_RUNNING, STARTED, SyncJob
from canvas_getter.web.sync_job import DONE as SYNC_DONE

# MIME types that are safe to open inline in the browser.
_INLINE_TYPES: frozenset[str] = frozenset({
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
})

# ---------------------------------------------------------------------------
# HTML sanitiser
# ---------------------------------------------------------------------------


# The .md copies keep Canvas's HTML as it came. The item page shows it, next to buttons that
# change things (sync), so the cleaner is an allowlist (#123): only these formatting tags and
# attributes are kept; anything else is dropped, so nothing in a Canvas page can add a form, a
# button, a frame, a <base> or a redirect. A dropped tag keeps its text, except the tags in
# _DROPPED_WITH_CONTENT, whose contents are code or controls, not reading.
_ALLOWED_TAGS = frozenset({
    "a", "abbr", "b", "blockquote", "br", "caption", "cite", "code", "col", "colgroup", "dd",
    "del", "div", "dl", "dt", "em", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "img", "ins", "kbd", "li", "mark", "ol", "p", "pre", "q", "s", "samp", "small",
    "span", "strike", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "u", "ul", "var",
})
_VOID_TAGS = frozenset({"br", "col", "hr", "img"})  # no end tag
_DROPPED_WITH_CONTENT = frozenset({
    # Never a tag without an end tag (like <embed>), or everything after it would be dropped.
    "script", "style", "template", "iframe", "object", "svg", "math", "noscript",
    "textarea", "select", "title", "head", "frameset", "noembed", "noframes", "xmp",
    "plaintext",
})
_NUMBER = re.compile(r"\d{1,4}%?")
# Each allowed attribute and the values it may have (a pattern, or None for any text).
_ANY_TAG_ATTRS: dict[str, re.Pattern[str] | None] = {"title": None}
_TAG_ATTRS: dict[str, dict[str, re.Pattern[str] | None]] = {
    "a": {"href": None},
    "img": {"src": None, "alt": None, "width": _NUMBER, "height": _NUMBER},
    "td": {"colspan": _NUMBER, "rowspan": _NUMBER},
    "th": {"colspan": _NUMBER, "rowspan": _NUMBER,
           "scope": re.compile(r"row|col|rowgroup|colgroup")},
    "col": {"span": _NUMBER},
    "colgroup": {"span": _NUMBER},
    "ol": {"start": re.compile(r"-?\d{1,6}"), "type": re.compile(r"[1aAiI]")},
}
# default-src does not cover where forms may send, what <base> may set, or who may frame the
# page, so those are set too (#123).
CONTENT_SECURITY_POLICY = ("default-src 'self'; form-action 'self'; base-uri 'none'; "
                           "frame-ancestors 'none'")
_ERASE_DURING_SYNC = ("An automatic sync is running, so nothing was erased. Wait until it has "
                      "finished, then open Erase everything and try again.")
# status -> (title, what happened and what to do)
_ERROR_PAGES = {
    400: ("That did not work", "Canvas Getter could not use what this page sent. Your saved files "
                               "are safe. Go to the home page and try again."),
    403: ("This page cannot be opened", "Your saved files are safe. Use the page Canvas Getter "
                                        "opens for you."),
    404: ("Page not found", "There is nothing at this address. It may have been moved or removed."),
    409: ("That cannot be done right now", "Your saved files are safe. Go to the home page, wait "
                                           "a moment and try again."),
    500: ("Something went wrong", "Canvas Getter ran into a problem. Go to the home page, check "
                                  "your courses and try again."),
}
_URL_ATTRS = frozenset({"href", "src"})
_SAFE_SCHEMES = frozenset({"http", "https", "mailto"})


def _safe_url(value: str) -> bool:
    """True for a relative address or an http, https or mailto one.

    Browsers ignore spaces and control characters inside a scheme ("java\\tscript:"), so they
    are taken out before the scheme is read. HTMLParser has already decoded entities."""
    squeezed = re.sub(r"[\x00-\x20\x7f]", "", value).lower()
    scheme, colon, _ = squeezed.partition(":")
    if not colon or any(ch in scheme for ch in "/?#"):
        return True  # no scheme: a relative address on this page's own server
    return scheme in _SAFE_SCHEMES


class _Sanitiser(HTMLParser):
    """Keep only the allowlisted tags and attributes of an HTML string (#123).

    The output is rebuilt, never copied: every kept attribute is escaped, every piece of text
    is escaped, and end tags are written only for tags this body opened, so a stray "</div>"
    or "</main>" cannot close the page around it. Tags left open are closed at the end."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._open: list[str] = []  # allowed tags opened and not yet closed
        self._skip_depth = 0  # >0 while inside a tag dropped with its contents

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROPPED_WITH_CONTENT:
            self._skip_depth += 1
            return
        if self._skip_depth or tag not in _ALLOWED_TAGS:
            return
        kept = []
        allowed = {**_ANY_TAG_ATTRS, **_TAG_ATTRS.get(tag, {})}
        for name, value in attrs:
            if name not in allowed or value is None:
                continue
            pattern = allowed[name]
            if pattern is not None and not pattern.fullmatch(value.strip()):
                continue
            if name in _URL_ATTRS and not _safe_url(value):
                continue
            kept.append(f'{name}="{html.escape(value.strip() if pattern else value)}"')
        self._out.append(f"<{tag}{''.join(' ' + a for a in kept)}>")
        if tag not in _VOID_TAGS:
            self._open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # "<br/>" or "<p/>": a void tag needs nothing more; any other is opened and closed.
        if tag in _DROPPED_WITH_CONTENT:
            return
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROPPED_WITH_CONTENT:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth or tag not in self._open:
            return
        while self._open:
            last = self._open.pop()
            self._out.append(f"</{last}>")
            if last == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._out.append(html.escape(data, quote=False))

    def result(self) -> str:
        return "".join(self._out) + "".join(f"</{t}>" for t in reversed(self._open))


def _sanitise(raw_html: str) -> str:
    """Keep only known-safe HTML from a Canvas body (see _Sanitiser)."""
    p = _Sanitiser()
    p.feed(raw_html)
    p.close()
    return p.result()


# ---------------------------------------------------------------------------
# HTML rendering (S3-11)
# The pages are Jinja templates in templates/ (base.html is the shared layout: skip link,
# header, breadcrumb, <main>); the stylesheet and the export script are in static/, served
# under /<secret>/static/ because the CSP (default-src 'self') blocks inline style and script.
# Flask escapes every value in a template, so the views pass plain text, never pre-escaped
# text; only HTML this module builds (the sanitised item body, the highlighted snippet) is
# marked safe.
# ---------------------------------------------------------------------------

SEARCH_LIMIT = 100  # results read from the index before the course and type filters apply
# The main links in the header: (key for aria-current, label, path after the base).
_NAV = [("courses", "Courses", "/"), ("due", "Due next", "/due"),
        ("coverage", "Coverage", "/coverage"), ("search", "Search", "/search"),
        ("sync", "Sync", "/sync"), ("ai", "Use it with AI", "/ai"), ("setup", "Setup", "/setup")]
# The only routes that accept POST (S3-10), as paths after the base.
_ACTION_PATHS = ("/sync", "/setup/scan", "/setup/save", "/setup/parts", "/setup/schedule",
                 "/setup/download", "/setup/feature", "/setup/settings",
                 "/connect", "/disconnect", "/erase", "/open-folder",
                 "/setup/folder", "/setup/folder/choose")
# #132: what still answers while the chosen folder is missing (paths after the base). Every
# other page would show an empty archive, so it goes to the folder step instead.
_WITHOUT_FOLDER = ("/setup", "/sync", "/connect", "/disconnect", "/erase", "/static/",
                   "/heartbeat", "/health")
LOCAL_HOST = "127.0.0.1"
HEARTBEAT_SECONDS = 30.0  # how often an open, used page says it is there (#132)
# What the sync page says after the button, keyed by ?started=... (Post/Redirect/Get).
_START_MESSAGES = {
    STARTED: "Sync started.",
    ALREADY_RUNNING: "A sync is already running. Its progress is below.",
    SCHEDULED_RUNNING: "A scheduled sync is running now. Try again when it has finished.",
}
# The Setup page (S3-10 f): the parts a sync can download, in the order the page lists them.
_PART_LABELS = [("assignments", "Assignments"), ("pages", "Pages"), ("files", "Files"),
                ("announcements", "Announcements"), ("discussions", "Discussions (with classmates' names and replies)"),
                ("submissions", "Your submissions")]
# The times are the scheduler's own (canvas_getter.schedule: 8:00, and Monday for weekly).
_SCHEDULES = [("off", "Off"), ("daily", "Every day at 8 AM"), ("weekly", "Every Monday at 8 AM")]
# The wizard's steps (#132), in order: (path after /setup/, label).
_STEPS = [("welcome", "Welcome"), ("folder", "Folder"), ("connect", "Connect"), ("terms", "Terms"),
          ("settings", "Settings"), ("first-sync", "First sync")]
# What the Setup page says after an action, keyed by ?done=... or ?problem=... (Post/Redirect/Get).
_SETUP_NOTES = {
    "scan": "Scan started. Each course appears as Canvas Getter finishes looking at it.",
    "scanning": "A scan is already running. Its progress is below.",
    "saved": "Choices saved. The next sync, from this page or on its schedule, uses them.",
    "settings-saved": "Saved. Nothing on this page changes until you save again.",
    "download": "Download started. Its progress shows below; you can keep using the page meanwhile.",
    "ocr-on": "OCR is on. The next sync reads scanned files.",
    "ocr-off": "OCR is off. Scanned files are listed as unreadable in the sync report.",
}
_SETUP_PROBLEMS = {
    "scan-first": "Scan your courses first, to find out which courses there are. Nothing was saved.",
    "no-courses": "Tick at least one course, or choose all current courses. Nothing was saved.",
    "no-parts": "Tick at least one kind of coursework to download. Nothing was saved.",
    "not-connected": "Connect to Canvas before saving choices. Nothing was saved.",
    "ocr-unavailable": "OCR is not available in this version of Canvas Getter, so it stays off.",
}
# The Connect page (#132): what it says after an action, keyed by ?done=... (Post/Redirect/Get).
_CONNECT_NOTES = {
    "connected": ("Connected. Canvas accepted your access key, and it is saved on this computer. "
                  "Canvas Getter has started counting the files in your courses for the next step."),
}
# #132: what the page says after Open folder, keyed by ?folder=...
_FOLDER_NOTES = {
    "opened": "Your Canvas Getter folder is open in a new window.",
    "not-opened": "Canvas Getter could not open the folder by itself. Its address is shown on this page.",
}
# #132: what the folder step says after the computer's folder window, keyed by ?window=...
_WINDOW_NOTES = {
    folder_dialog.OPEN: "The folder window is already open. If you can't see it, look in the taskbar.",
    folder_dialog.CANCELLED: "No folder was chosen. Nothing changed.",
    folder_dialog.UNAVAILABLE: "Canvas Getter could not open a folder window on this computer. Paste "
                               "the folder's address below and press Use this folder.",
}
# Canvas's own page for making an access token, after the school's address.
TOKEN_PAGE = "/profile/settings"
_MODULES_OPEN_LIMIT = 5  # a course with more modules than this starts with them collapsed


def open_in_file_manager(folder: Path) -> bool:
    """#132: show the archive folder in the computer's own file manager (Explorer, Finder, the
    Linux desktop's). Only the page on this computer calls it, only for its own archive folder,
    never for a path from the request. True if the file manager was started."""
    # the installed app's own libraries must not reach the desktop's programs
    extra = {"env": folder_dialog.child_env()} if getattr(sys, "frozen", False) else {}
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)], **extra)  # noqa: S603, S607
        else:
            subprocess.Popen(["xdg-open", str(folder)], **extra)  # noqa: S603, S607
    except OSError:
        return False
    return True


def _path_url(path: str) -> str:
    """An archive path as a URL path: each part quoted, the slashes kept."""
    return quote(path, safe="/")


def _next_sync(now: datetime) -> datetime | None:
    """When the scheduler runs next (8:00, Mondays for weekly), or None if it is not on."""
    every = schedule.status()
    if every not in ("daily", "weekly"):
        return None
    when = now.replace(hour=8, minute=0, second=0, microsecond=0)
    while when <= now or (every == "weekly" and when.weekday() != 0):
        when += timedelta(days=1)
    return when.astimezone()


def _local_time(when: datetime | None) -> str:
    return format_local(when)


def _feedback_link() -> str:
    """The "Send feedback" address: a new email in the user's own mail program, with the version
    and the system filled in. Canvas Getter itself sends nothing."""
    system = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    subject = quote(f"{APP_NAME} feedback")
    body = quote("What were you trying to do?\r\n\r\n\r\nWhat happened, or what would you like?\r\n\r\n\r\n"
                 f"{APP_NAME} {__version__} on {system}")
    return f"mailto:{FEEDBACK_EMAIL}?subject={subject}&body={body}"


def connector_path() -> Path:
    """Where the MCP connector an AI app starts should be: in the installed app, beside the app's
    own program; otherwise the canvas-getter-mcp command beside the running Python. The path is
    not resolved: a virtual environment's python is a link to another folder."""
    name = "canvas-getter-mcp.exe" if sys.platform == "win32" else "canvas-getter-mcp"
    return Path(sys.executable).parent / name


def _ai_page_context(storage: Path) -> dict[str, object]:
    """What "Use it with AI" shows. json.dumps writes the path, so Windows backslashes are right."""
    path = connector_path()
    command = str(path)
    # macOS runs an app opened from the disk image from a place that does not last
    temporary = getattr(sys, "frozen", False) and sys.platform == "darwin" and (
        path.as_posix().startswith("/Volumes/") or "/AppTranslocation/" in path.as_posix())
    entry = f'"canvas-getter": {json.dumps({"command": command}, indent=2, ensure_ascii=False)}'
    config = json.dumps({"mcpServers": {"canvas-getter": {"command": command}}}, indent=2,
                        ensure_ascii=False)
    connector = path.is_file() and not temporary
    return {"connector": connector, "temporary": temporary,
            "installed": bool(getattr(sys, "frozen", False)), "command": command,
            "links": ai_files.install_links(command) if connector else {},
            "codex_line": f'codex mcp add canvas-getter -- "{command}"',
            "config": config, "entry": entry, "storage": str(storage),
            "add_line": f'claude mcp add --scope user canvas-getter -- "{command}"',
            "prompt": "Read README-for-AI.md first, then answer from these files and name the "
                      "file you used. Do not change anything."}


def _page(template: str, title: str, base: str, active: str = "",
          crumbs: list[tuple[str, str]] | None = None, search_query: str = "",
          **context: object) -> str:
    """Render one page of templates/ inside the shared layout (base.html)."""
    nav = [(key, label, f"{base}{path}") for key, label, path in _NAV]
    return render_template(template, title=title, app_name=APP_NAME, base=base, nav=nav,
                           active=active, crumbs=crumbs or [], query=search_query,
                           feedback_email=FEEDBACK_EMAIL, feedback_link=_feedback_link(),
                           version=__version__, releases=RELEASES_URL, **context)


_SPARE_BYTES = 10**9  # left free on the coursework folder's disk


def _space_warning(total: canvas_getter_setup.StorageTotal, folder: Path) -> str:
    """Why the chosen courses will not fit on the folder's disk, or "" when they do, or when
    the size or the free space is unknown. The total leaves out what the folder already
    holds, so a student who has synced before is not warned about files that are already there."""
    free = archive_folder.free_space(folder)
    if free is None or not total.total_bytes or total.total_bytes + _SPARE_BYTES <= free:
        return ""
    at_least = "" if total.complete else "at least "
    return (f"Not enough free space. These courses need {at_least}{size_text(total.total_bytes)} and "
            f"the disk with your coursework folder has {size_text(free)} free (1 GB is kept spare).")


def _total_line(total: canvas_getter_setup.StorageTotal, with_count: bool = True) -> str:
    """S3-14's running total in words: "2 courses: about 14 files, 3.1 MB, about 3 to 5 minutes".
    Without the count ("about 14 files, ...") where the words before it already say how many (#132:
    "3 chosen courses: 3 courses: ..." said it twice)."""
    if total.course_count == 0:
        return "No courses chosen."
    courses = f"{total.course_count} course{'' if total.course_count == 1 else 's'}"
    if total.saved_files:
        return _part_saved_line(total, courses if with_count else "")
    files = f"{total.file_count} file{'' if total.file_count == 1 else 's'}"
    files = f"about {files}" if total.file_count and total.complete else files
    line = f"{courses}: {files}, {size_text(total.total_bytes)}" if with_count else \
        f"{files}, {size_text(total.total_bytes)}"
    if total.estimated_seconds is not None:
        line += f", {time_text(total.estimated_seconds)}"
    elif not total.complete:
        line += ", time unknown"
    else:
        line += ", nothing new to download"
    if not total.complete:
        line = "At least " + line[0].lower() + line[1:] + ". Some courses could not be counted, so it may take longer."
    return line


def _part_saved_line(total: canvas_getter_setup.StorageTotal, courses: str) -> str:
    """The running total when the folder already holds some of it: what is left comes first."""
    have = f"{total.saved_files} file{'' if total.saved_files == 1 else 's'} ({size_text(total.saved_bytes)})"
    took = f", {time_text(total.estimated_seconds)}" if total.estimated_seconds is not None else ""
    if total.file_count:
        size = f", {size_text(total.total_bytes)}" if total.total_bytes else ""
        left = f"about {total.file_count} file{'' if total.file_count == 1 else 's'} left to download{size}{took}"
    else:
        left = f"no new files to download{took}"
    line = f"{courses}: {left}" if courses else left
    line += f". Already in your folder: {have}."
    if not total.complete:
        line += " Some courses could not be counted, so it may take longer."
    return line


def _by_term(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Scanned course rows grouped by term, newest term first (#132: "2026 Winter", "Fall 2025"
    and the like are read for their year and season; other names keep the scan's order), each
    with its course count, files and size for the term's own line."""
    groups: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        groups.setdefault(str(row["term"]), []).append(row)
    terms = []
    for name in sorted(groups, key=term_order):
        members = groups[name]
        known = [r for r in members if not r["reason"]]
        terms.append({
            "name": name, "rows": members, "count": len(members),
            "files": sum(int(r["file_count"]) for r in known),  # type: ignore[call-overload]
            "size": size_text(sum(int(r["total_bytes"]) for r in known)),  # type: ignore[call-overload]
            "unknown": len(members) - len(known),
            "current": any(r["current"] for r in members),
        })
    return terms


# The header lines an assignment's saved .md starts with (Assignment.to_text), as they read once
# the snippet is one line. The search can cut a snippet inside the header, at either end.
_SAVED_HEADER = re.compile(
    r"Due: (?:no due date|\d{4}-\d\d-\d\d[T ][\d:.+-]+) Points: (?:None\b|\d+(?:\.\d+)?)")
_HEADER_CUT_START = re.compile(r"^(\.\.\.)?(?:[\w:.+-]* )?Points: (?:None\b|\d+(?:\.\d+)?)")
_HEADER_CUT_END = re.compile(r"(?:Due: (?:no due date|\d{4}[\dT:.+-]*)(?: Points:)?)(?=\.\.\.$|$)")


def _without_saved_header(text: str, title: str) -> str:
    """A snippet without the "# Title", "Due:" and "Points:" lines the sync writes above the
    body. Only what is shown changes; the saved file and the index keep them."""
    lead = "..." if text.startswith("...") else ""
    text = text[len(lead):].lstrip()
    if text.startswith("#"):
        text = text[1:].lstrip().removeprefix(" ".join(title.split()))
    text = _SAVED_HEADER.sub("", text.strip())
    text = _HEADER_CUT_END.sub("", _HEADER_CUT_START.sub("", text))
    text = " ".join(text.split())
    return lead + text if text.strip(".") else ""


def _highlight(text: str, query: str, title: str | None = None, as_written: bool = False) -> Markup:
    """The snippet as plain text with each query word in <mark>. The HTML tags of a saved
    Canvas body are taken out first (#101), then every piece is escaped. With `title` (a
    saved .md) the header lines the sync wrote are not shown."""
    # as_written: code, slides and the like, where "<stdio.h>" is not a tag
    shown = " ".join(text.split()) if as_written else snippet_text(text)
    if title is not None:
        shown = _without_saved_header(shown, title)
    return Markup("".join(
        f"<mark>{html.escape(piece)}</mark>" if matched else html.escape(piece)
        for piece, matched in highlight_parts(shown, query)))


# ---------------------------------------------------------------------------
# WebServer
# ---------------------------------------------------------------------------


class LocalServer(ThreadedWSGIServer):
    """The threaded server, without Python's DNS lookup of its own address at start. Nothing here
    uses that name, and on a Mac the lookup can hang for many seconds (#132)."""

    def server_bind(self) -> None:
        TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]


class WebServer:
    """A local Flask server for the Canvas Getter archive: browsing, plus actions when given a User.

    Usage::

        server = WebServer(storage_path)
        print(server.url())
        server.run()          # blocks; use server.app for testing

    The Flask app is accessible as server.app for use with app.test_client().
    """

    def __init__(self, storage_path: Path, port: int = 5000, host: str = LOCAL_HOST,
                 secret: str | None = None, user: User | None = None,
                 embedder: Embedder | None = None, idle_timeout: float | None = None,
                 heartbeat_every: float = HEARTBEAT_SECONDS, idle_check_every: float = 5.0) -> None:
        """`embedder` is for tests (S3-13); left out, search loads the real model if installed.

        #132: `idle_timeout` (seconds) turns on idle shutdown, for the launcher: the pages send
        a heartbeat every `heartbeat_every` seconds while someone uses them (and stop after
        `idle_timeout` seconds without mouse, keyboard or scrolling), and the server stops
        when no heartbeat came for `idle_timeout` seconds, never while a sync, a scan or a
        download runs. None (canvas-getter-web, the public demo) never stops by itself."""
        self.storage_path = Path(storage_path)
        self.port = port
        self.host = host
        self.secret = secret or secrets.token_hex(32)
        # A fresh CSRF token each run, like the secret. It is not the secret: the secret is in
        # every address (and so in the browser history); this one is only inside forms.
        self.csrf_token = secrets.token_urlsafe(32)
        # Actions (S3-10) only for the user's own page on this computer, never the demo.
        self.sync_job = SyncJob(user) if user is not None and host == LOCAL_HOST else None
        self.setup_job = SetupJob(user) if user is not None and host == LOCAL_HOST else None
        # #132: model downloads from the Settings step, only on the user's own page
        self.download_job = extras.DownloadJob() if self.setup_job is not None else None
        self.schedule_result: tuple[bool, str] = (True, "")  # what the last schedule change said
        # #132: what the last disconnect or erase said, shown once on the page after it
        self.account_result: tuple[bool, list[str]] = (True, [])
        self.user = user if host == LOCAL_HOST else None
        self.embedder = embedder
        self.idle_timeout = idle_timeout
        self.heartbeat_every = heartbeat_every
        self.idle_check_every = idle_check_every
        self.last_seen = time.monotonic()  # the last heartbeat (or start, or busy moment)
        self.stopped_for_idle = False
        # #132: when this page last connected to Canvas, so an old "access key stopped working"
        # banner goes away after a reconnect; and the file-manager opener (tests replace it)
        self.connected_at: datetime | None = None
        self.open_folder: Callable[[Path], bool] = open_in_file_manager
        # #132, the folder step: may this folder be used (the demo narrows it), the computer's
        # folder window (tests replace it), and the launcher's files, which follow the folder
        self.check_folder: Callable[[str], archive_folder.Checked] = self._check_folder
        self.ask_folder: Callable[[], tuple[str, str]] = folder_dialog.ask
        self.on_folder_change: Callable[[], None] | None = None
        self._window = threading.Lock()  # held while the folder window is open
        self._window_folder = ""  # what was chosen in it, until the page shows it
        self._httpd: LocalServer | None = None
        self.app = self._build_app()

    def _search_index(self) -> SearchIndex:
        path = self.storage_path / "index.db"
        return SearchIndex(path) if self.embedder is None else SearchIndex(path, embedder=self.embedder)

    def url(self) -> str:
        """The base URL including the secret."""
        return f"http://{self.host}:{self.port}/{self.secret}/"

    def busy(self) -> bool:
        """True while a sync, a course scan or a model download runs, or the folder window is
        open: never stop then."""
        return (self._window.locked() or(self.sync_job is not None and self.sync_job.state == RUNNING)
                or (self.setup_job is not None and self.setup_job.state == SCAN_RUNNING)
                or (self.download_job is not None and self.download_job.busy()))

    def key_stopped(self) -> bool:
        """#132: True when this page's last sync or course scan found that Canvas no longer
        accepts the saved access key, and the user has not connected again since."""
        sync, scan = self.sync_job, self.setup_job
        if scan is not None and scan.state == "failed" and scan.message == TOKEN_REJECTED:
            return True
        # a scheduled sync, or one from an earlier launch, found it (cleared by connecting again)
        if self.user is not None and self.user.config_file.exists():
            last = last_sync.read(self.user.config_file)
            if last is not None and last.state == last_sync.KEY_REJECTED:
                return True
        if sync is None or sync.state != "failed" or not sync.message.startswith(TOKEN_REJECTED):
            return False
        return (self.connected_at is None or sync.finished_at is None
                or sync.finished_at > self.connected_at)

    def sync_trouble(self) -> tuple[str, datetime] | None:
        """#132: ("interrupted" or "failed", when) if the last sync, whoever ran it, was cut off
        or failed, so every page can say so. None when it went well, while one runs, and for
        this page's own last sync, whose step already shows how it ended."""
        job, user = self.sync_job, self.user
        if job is None or user is None or job.state == RUNNING or not user.config_file.exists():
            return None
        last = last_sync.read(user.config_file)
        if last is None or last.state not in (last_sync.INTERRUPTED, last_sync.FAILED):
            return None
        if job.finished_at is not None and last.when <= job.finished_at:
            return None
        return last.state, last.when

    def _ocr_estimate(self, user: User, choices: canvas_getter_setup.SyncChoices) -> str:
        """#136: "" when reading scans is off or cannot run."""
        name = chosen_engine(saved_engine(user.config_file)) if choices.ocr else ""
        if not name:
            return ""
        return extras.estimate(ocr.waiting_in(self.storage_path)[1], name,
                               ocr.saved_limit(user.config_file), choices.schedule)

    def saved_result(self) -> last_sync.SyncResult | None:
        """The saved result of the last finished sync, when it is newer than what this page
        itself holds (after a restart, or a scheduled sync). None while a sync runs, and on the
        demo."""
        job, user = self.sync_job, self.user
        if job is None or user is None or job.state == RUNNING:
            return None
        result = last_sync.read_result(user.config_file, self.storage_path)
        if result is None or (job.state != IDLE and job.finished_at is not None
                              and result.when <= job.finished_at):
            return None
        return result

    def _check_folder(self, text: str) -> archive_folder.Checked:
        assert self.user is not None
        return archive_folder.check(text, self.user.config_file)

    def folder_problem(self) -> str:
        """#132: why the user's chosen folder cannot be used now, or ""."""
        return self.user.folder_problem() if self.user is not None else ""

    def use_folder(self, folder: Path) -> None:
        """#132: switch this running page to `folder` (already checked). An OSError means it
        could not be used and nothing changed."""
        assert self.user is not None
        old = self.storage_path
        self.user.choose_folder(folder)
        if folder != old:
            self._folder_changed(old)

    def _folder_changed(self, old: Path, keep_scan: bool = True) -> None:
        """Everything here that belongs to one archive follows user.storage_path."""
        assert self.user is not None and self.setup_job is not None and self.sync_job is not None
        self.storage_path = self.user.storage_path
        self.setup_job.folder_changed(old, keep_scan)
        self.sync_job.forget()
        start_warm_up(self.storage_path)
        if self.on_folder_change is not None:
            self.on_folder_change()

    def setting_up(self) -> bool:
        """#132: True on the user's own page until something has been downloaded. The other tabs
        and the search box have nothing to show before that, so only Setup is offered."""
        return (self.setup_job is not None and not self.folder_problem()
                and not course_folders(self.storage_path))

    def idle_for(self) -> float:
        """Seconds since the last heartbeat. Running work counts as being used."""
        if self.busy():
            self.last_seen = time.monotonic()
        return time.monotonic() - self.last_seen

    def run(self, ready: Callable[[], None] | None = None, warm_up: bool = True) -> None:
        """Serve until stopped (blocks): Ctrl-C, stop(), or idle shutdown when it is on.

        First, check the archive's files in a background process, so the first course view or
        Coverage visit does not wait seconds for PDFs to be read, and no other page waits on
        that check (S3-11). Port 0 picks a free port; `self.port` is the real one by the time
        `ready` is called (#132: the launcher writes its state file and opens the browser then)."""
        if warm_up:
            start_warm_up(self.storage_path)
        if ready is None and self.idle_timeout is None:  # canvas-getter-web and the demo, as before
            self.app.run(host=self.host, port=self.port)
            return
        self._httpd = LocalServer(self.host, self.port, self.app)
        self.port = self._httpd.server_port
        self.last_seen = time.monotonic()
        if self.idle_timeout is not None:
            threading.Thread(target=self._watch_idle, name="canvas-getter-web-idle", daemon=True).start()
        if ready is not None:
            ready()
        try:
            self._httpd.serve_forever()
        finally:
            self._httpd.server_close()

    def stop(self) -> None:
        """Stop a running server (from another thread)."""
        if self._httpd is not None:
            self._httpd.shutdown()

    def _watch_idle(self) -> None:
        assert self.idle_timeout is not None
        while self._httpd is not None:
            time.sleep(self.idle_check_every)
            if self.idle_for() > self.idle_timeout:
                self.stopped_for_idle = True
                self.stop()
                return

    # ------------------------------------------------------------------
    # App factory
    # ------------------------------------------------------------------

    def _build_app(self) -> Flask:
        secret = self.secret
        # templates/ and static/ sit beside this file. Static files are served behind the
        # secret too, so the stylesheet and script are refused without it, like every page.
        app = Flask(__name__, static_url_path=f"/{secret}/static")
        app.jinja_env.filters["path_url"] = _path_url
        app.jinja_env.filters["local_time"] = _local_time

        @app.context_processor
        def _heartbeat() -> dict[str, object]:
            # #132: only pages of a server that stops when idle send heartbeats
            if self.idle_timeout is None:
                return {"heartbeat": None}
            return {"heartbeat": {"url": f"/{secret}/heartbeat",
                                  "every_ms": int(self.heartbeat_every * 1000),
                                  "idle_ms": int(self.idle_timeout * 1000)}}

        @app.context_processor
        def _key_banner() -> dict[str, object]:
            # #132: Canvas stopped accepting the saved access key during this page's sync or
            # scan: every page says so, with the way to fix it, until the user reconnects.
            return {"key_stopped": self.key_stopped()}

        @app.context_processor
        def _setup_and_sync_state() -> dict[str, object]:
            # #132: only the Setup tab during first-time setup, and a banner when the last sync
            # was cut off or failed
            return {"setting_up": self.setting_up(), "sync_trouble": self.sync_trouble(),
                    "folder_problem": self.folder_problem(),
                    # "Use it with AI" shows this computer's paths: never on the public demo
                    "ai_page": self.setup_job is not None}

        # ---- error pages ----

        def _error_page(status: int, title: str, message: str, setup: bool = False) -> Response:
            # The secret is in the home link and the stylesheet's address, so both are only for
            # a request that already had it. Rendered without base.html, whose context carries it.
            from flask import request
            known = request.path.startswith(f"/{secret}/")
            body = app.jinja_env.get_template("error.html").render(
                title=title, message=message, app_name=APP_NAME,
                home=f"/{secret}/" if known else "",
                setup=f"/{secret}/setup" if known and setup else "",
                css=f"/{secret}/static/css/style.css" if known else "")
            return Response(body, status=status, mimetype="text/html")

        for code, (title, message) in _ERROR_PAGES.items():
            app.register_error_handler(
                code, lambda _e, c=code, t=title, m=message: _error_page(c, t, m))

        # ---- security guards ----

        action_paths = {f"/{secret}{path}" for path in _ACTION_PATHS}

        @app.before_request
        def _check_secret() -> Response | None:
            from flask import request
            path = request.path
            # Reject write methods, except POST to an action route with the CSRF token.
            if request.method in ("PUT", "DELETE", "PATCH"):
                return Response("Method not allowed", status=405)
            if request.method == "POST":
                if path not in action_paths:
                    return Response("Method not allowed", status=405)
                sent = request.form.get("csrf_token", "")
                if not hmac.compare_digest(sent.encode(), self.csrf_token.encode()):
                    return _error_page(403, "This page is out of date",
                                       "Canvas Getter was restarted since you opened this page, so "
                                       "nothing was changed. Your saved files are safe. Open Setup "
                                       "and repeat the last step.", setup=True)
                origin = request.headers.get("Origin")
                if origin is not None and origin != request.host_url.rstrip("/"):
                    return _error_page(403, *_ERROR_PAGES[403])
                return _need_folder(path)
            # Require the path to start with /<secret>/ or be exactly /<secret>.
            if path == f"/{secret}":
                return redirect(f"/{secret}/", 301)
            if not path.startswith(f"/{secret}/"):
                return _error_page(403, *_ERROR_PAGES[403])
            return _need_folder(path)

        def _need_folder(path: str) -> Response | None:
            # #132: a chosen folder that is missing is said, never shown as an empty archive
            if path[len(secret) + 1:].startswith(_WITHOUT_FOLDER) or not self.folder_problem():
                return None
            return redirect(f"/{secret}/setup/folder", 303)

        @app.after_request
        def _security_headers(response: Response) -> Response:
            response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

        # ---- routes ----

        base = f"/{secret}"

        @app.route(f"{base}/")
        def course_list() -> Response | str:
            # #132: the first visit (this computer's own page, not connected, nothing downloaded
            # yet) goes to the setup wizard. Someone who disconnected keeps their course list.
            user = self.user
            if (user is not None and self.setup_job is not None and not user.config_file.exists()
                    and not course_folders(self.storage_path)):
                return redirect(f"{base}/setup/welcome", 302)
            courses = all_course_views(self.storage_path)
            names = _apply_sync_times(courses)
            from flask import request as flask_request
            return _page("courses.html", "Your courses", base, active="courses", courses=courses,
                         names=names, storage=str(self.storage_path),
                         can_open=self.setup_job is not None, csrf_token=self.csrf_token,
                         folder_note=_FOLDER_NOTES.get(flask_request.args.get("folder", ""), ""))

        def _names_and_sync_times() -> tuple[dict[str, str], dict[str, datetime]]:
            """#132: each course's name (the sync saves only its code: the saved course scan and
            this page's last sync know the names) and, for the courses this page's last sync
            read, when it finished (a course with only files rewrites nothing on disk when
            nothing changed, so the folder alone cannot say it was synced)."""
            names: dict[str, str] = {}
            if self.setup_job is not None:
                names.update({row.code: row.name for row in self.setup_job.rows if row.name})
            synced: dict[str, datetime] = {}
            sync = self.sync_job
            if sync is not None and sync.outcome is not None and sync.finished_at is not None:
                for code, name, _saved, _listed in sync.outcome.courses:
                    if name:
                        names[code] = name
                    if code not in sync.outcome.unreached:
                        synced[code] = sync.finished_at
            return names, synced

        def _apply_sync_times(views: list) -> dict[str, str]:
            """One "Last synced" for the course list, the course page and Coverage."""
            names, synced = _names_and_sync_times()
            for view in views:
                when = synced.get(view.code)
                if when is not None and (view.last_synced is None or when > view.last_synced):
                    view.last_synced = when
            return names

        @app.route(f"{base}/open-folder", methods=["POST"])
        def open_folder() -> Response:
            # #132: open the archive folder in the file manager. Only this computer's own page
            # (local mode, with a user) has it, and it opens only the archive folder itself.
            from flask import request as flask_request
            if self.setup_job is None:
                abort(404)
            self.storage_path.mkdir(parents=True, exist_ok=True)
            opened = self.open_folder(self.storage_path)
            then = flask_request.form.get("then")
            back = {"first-sync": "setup/first-sync", "ai": "ai"}.get(then, "")
            anchor = "#setup-complete" if then == "first-sync" else ""
            return redirect(f"{base}/{back}?folder={'opened' if opened else 'not-opened'}{anchor}", 303)

        def _ai_choices() -> dict[str, bool]:
            from flask import request as flask_request
            return {key: flask_request.args.get(key) == "1" for key in ("discussions", "mine")}

        def _saved_courses() -> list[str]:
            return [c for c in course_folders(self.storage_path) if not c.startswith(".")]

        @app.route(f"{base}/ai/download")
        def ai_course_file() -> Response:
            from flask import request as flask_request
            course = flask_request.args.get("course", "")
            if self.setup_job is None or course not in _saved_courses():
                abort(404)
            choices = _ai_choices()
            parts = ai_files.course_parts(self.storage_path, course, choices["discussions"],
                                          choices["mine"])
            number = flask_request.args.get("part", type=int)
            if number is None and len(parts) > 1:  # several: the page shows a button for each
                return redirect(url_for("use_with_ai", split=course,
                                        **{k: "1" for k, on in choices.items() if on})
                                + "#ai-parts", 303)
            number = 1 if number is None else number
            if not 1 <= number <= len(parts):
                abort(404)
            return send_file(io.BytesIO(parts[number - 1].encode("utf-8")),
                             mimetype="text/plain; charset=utf-8", as_attachment=True,
                             download_name=ai_files.file_name(course, number, len(parts)))

        @app.route(f"{base}/ai/canvas-getter.mcpb")
        def ai_extension() -> Response:
            context = _ai_page_context(self.storage_path)
            if self.setup_job is None or not context["connector"]:
                abort(404)
            return send_file(io.BytesIO(ai_files.extension(str(context["command"]), sys.platform)),
                             mimetype="application/octet-stream", as_attachment=True,
                             download_name="canvas-getter.mcpb")

        @app.route(f"{base}/ai")
        def use_with_ai() -> str:
            from flask import request as flask_request
            if self.setup_job is None:
                abort(404)  # the public demo: its paths are not the visitor's
            courses = _saved_courses()
            split = flask_request.args.get("split", "")
            choices = _ai_choices()
            parts = len(ai_files.course_parts(self.storage_path, split, choices["discussions"],
                                              choices["mine"])) if split in courses else 0
            names = _names_and_sync_times()[0]
            return _page("ai.html", "Use it with AI", base, active="ai", csrf_token=self.csrf_token,
                         courses=[(code, names.get(code, "")) for code in courses],
                         split=split, parts=parts, choices=choices,
                         folder_note=_FOLDER_NOTES.get(flask_request.args.get("folder", ""), ""),
                         **_ai_page_context(self.storage_path))

        @app.route(f"{base}/course/<course_code>")
        def course_view(course_code: str) -> str:
            if course_code.startswith(".") or not (self.storage_path / course_code).is_dir():
                abort(404)
            view = read_course_view(self.storage_path, course_code)
            names = _apply_sync_times([view])
            placed = {entry["item"].local_path for mod in view.modules for entry in mod.entries
                      if entry.get("item") is not None}
            unorganised = [item for item in view.items if item.local_path not in placed]
            crumbs = [("Courses", f"{base}/"), (course_code, "")]
            name = names.get(course_code, "")
            name = "" if name == course_code else name
            title = f"{name} ({course_code})" if name else course_code
            return _page("course.html", title, base, active="courses", crumbs=crumbs, name=name,
                         c=view, unorganised=unorganised, open_limit=_MODULES_OPEN_LIMIT,
                         grades=grades.load(self.storage_path / course_code))

        @app.route(f"{base}/item/<path:local_path>")
        def item_view(local_path: str) -> Response | str:
            _guard_path(self.storage_path, local_path)
            full = self.storage_path / local_path
            if not full.is_file():
                abort(404)
            try:
                raw = full.read_text(encoding="utf-8")
            except UnicodeDecodeError:  # an original (a PDF, an image): open it as a file
                return redirect(f"{base}/file/{_path_url(local_path)}")

            # Title: first "# " line, or filename stem.
            title = full.stem
            for line in raw.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break

            parts = local_path.split("/")
            code = parts[0] if len(parts) >= 2 else ""
            crumbs = [("Courses", f"{base}/")]
            meta: dict[str, object] = {"label": KIND_LABELS.get(kind_of_path(local_path), "Page"),
                                       "due": "", "posted": "", "first_seen": "",
                                       "original": "", "original_name": "", "points": None}
            if code and (self.storage_path / code).is_dir() and not code.startswith("."):
                view = read_course_view(self.storage_path, code, check_files=False)
                crumbs.append((code, f"{base}/course/{_path_url(code)}"))
                item = next((i for i in view.items
                             if local_path in (i.local_path, i.text_path)), None)
                if item is not None:
                    module = view.module_of(item.local_path)
                    if module:
                        number = next(n for n, m in enumerate(view.modules, start=1)
                                      if m.title == module)
                        crumbs.append((module, f"{base}/course/{_path_url(code)}#module-{number}"))
                    meta.update(label=item.label, due=format_local(item.due_date),
                                posted=item.posted, first_seen=format_local(item.first_seen))
                    if item.text_path == local_path:  # the .md text copy of a PDF or Word file
                        meta.update(original=item.local_path, original_name=item.title)
            # S2-10: the text copy of code, slides or a sheet is plain text, not a Canvas body:
            # show all of it as written, under the file's own name.
            plain = str(meta["original"]).lower().endswith(TEXT_SUFFIXES)
            if plain:
                title = str(meta["original_name"])
            crumbs.append((title, ""))

            # The page shows the title, due date and points itself, in the user's own timezone, so
            # the saved header (its due date is in UTC) is not shown a second time.
            header: list[str] = []  # the Score and Group lines of an assignment
            private = ""  # comments and rubric are plain text, so they are not read as HTML
            if kind_of_path(local_path) == "grades":
                private, raw = body_from_md(raw), ""
            elif kind_of_path(local_path) == "assignment":
                raw, _, private = raw.partition(f"\n{PRIVATE_HEADING}\n")
                _, points, raw = split_assignment_header(body_from_md(raw))
                lines = raw.split("\n")
                while lines and lines[0].startswith(("Score: ", "Group: ")):
                    header.append(lines.pop(0))
                raw = "\n".join(lines)
                meta["points"] = None if points is None else f"{points:g}"
            elif kind_of_path(local_path) == "announcement":
                raw = split_posted_header(body_from_md(raw))[1]
            elif kind_of_path(local_path) == "page":
                raw = body_from_md(raw)

            # The .md files store HTML (from Canvas).  Sanitise before display.
            content = Markup("").join(Markup("<p>{}</p>").format(line) for line in header)
            content += Markup(f"<pre>{html.escape(raw)}</pre>" if plain else _sanitise(raw))
            if private:
                content += Markup('<div class="private-grade">{}</div>').format(private.strip())
            return _page("item.html", title, base, crumbs=crumbs, content=content, **meta)

        @app.route(f"{base}/search")
        def search() -> str:
            from flask import request as flask_request
            q = flask_request.args.get("q", "").strip()
            courses = [c for c in course_folders(self.storage_path) if not c.startswith(".")]
            course = flask_request.args.get("course", "")
            course = course if course in courses else ""
            kinds = [(kind, KIND_LABELS[kind]) for _, kind, _ in KINDS]
            kind = flask_request.args.get("type", "")
            kind = kind if kind in KIND_LABELS else ""
            exact = flask_request.args.get("exact", "") == "1"
            message = ""
            note = ""
            results: list[dict] = []
            capped = False

            if not q:
                message = "Enter a search term."
            else:
                index = self._search_index()
                broken = False
                try:
                    passages = index.search(q, limit=SEARCH_LIMIT,
                                            mode="exact" if exact else "hybrid")
                except Exception:
                    passages, broken = [], True
                if not exact:
                    # S3-13: one line when search by meaning is off, so keyword-only results
                    # are not mistaken for it
                    note = WEB_MEANING_OFF if index.meaning_off_reason() else ""
                capped = len(passages) == SEARCH_LIMIT
                for p in passages:
                    path = p.item.local_path
                    p_kind = kind_of_path(path)
                    if course and p.item.course_code != course:
                        continue
                    if kind and p_kind != kind:
                        continue
                    results.append({
                        "title": p.item.title,
                        "label": KIND_LABELS.get(p_kind, "Page"),
                        "source": p.source(),
                        "snippet": _highlight(
                            p.snippet, q,
                            p.item.title if path.endswith(".md") and not is_read_here(path)
                            else None, as_written=is_read_here(path)),
                        "href": _result_href(base, self.storage_path, path, p_kind),
                        # S3-13: a label only when both kinds of search ran
                        "match": "" if exact or note else p.match,
                    })
                if broken:
                    message = ("Search is not working right now. Your saved files are safe: "
                               "open them from Courses.")
                elif not passages:
                    message = "Nothing in your archive matches that."
                elif not results:
                    message = "Nothing matches with these filters. Try all courses or all types."

            crumbs = [("Courses", f"{base}/"), ("Search", "")]
            return _page("search.html", "Search", base, active="search", crumbs=crumbs,
                         search_query=q, message=message, results=results, q=q,
                         courses=courses, course=course, kinds=kinds, kind=kind,
                         capped=capped, limit=SEARCH_LIMIT, exact=exact, note=note)

        @app.route(f"{base}/due")
        def due() -> str:
            now = datetime.now(timezone.utc)
            rows = [(view.code, item) for view, item in upcoming(self.storage_path, now)]
            crumbs = [("Courses", f"{base}/"), ("Due next", "")]
            as_of = None
            if self.user is not None:
                result = last_sync.read_result(self.user.config_file, self.storage_path)
                last = last_sync.read(self.user.config_file)
                as_of = (result.when if result is not None
                         else last.when if last is not None and last.state == last_sync.DONE
                         else None)
            return _page("due.html", "Due next", base, active="due", crumbs=crumbs, rows=rows,
                         tz=now.astimezone().tzname() or "local time", as_of=as_of,
                         can_sync=self.sync_job is not None)

        @app.route(f"{base}/coverage")
        def coverage() -> str:
            views = all_course_views(self.storage_path, check_files=True)
            _apply_sync_times(views)
            kinds = [(kind, KIND_LABELS[kind]) for _, kind, _ in KINDS]
            rows = []
            problems = []
            for view in views:
                counts = {k: 0 for k, _ in kinds}
                for item in view.items:
                    counts[item.kind] += 1
                    if item.status:
                        problems.append((view.code, item))
                problems += [(view.code, item) for item in view.missing]
                rows.append({"code": view.code, "counts": counts, "last_synced": view.last_synced,
                             "text_copies": sum(1 for i in view.items if i.text_path)})
            crumbs = [("Courses", f"{base}/"), ("Coverage", "")]
            result = (last_sync.read_result(self.user.config_file, self.storage_path)
                      if self.user is not None else None)
            reasons: dict[str, list[tuple[str, str]]] = {}
            dropped = 0
            if result is not None:
                for code, what, why, kept in result.missed:
                    if not kept:  # a saved file that cannot be read is in the list above
                        reasons.setdefault(code or "Other", []).append((what, why))
                dropped = result.missed_total - len(result.missed)
            unread = group_unread(
                (view.code, Path(item.local_path).name) for view in views for item in view.items
                if item.kind in ("file", "submission"))
            return _page("coverage.html", "Coverage", base, active="coverage", crumbs=crumbs,
                         unread=unread, courses=views, rows=rows, kinds=kinds, problems=problems,
                         result=result, reasons=reasons, dropped=dropped,
                         scans_waiting=ocr.waiting_line(*ocr.waiting_in(self.storage_path)))

        @app.route(f"{base}/sync", methods=["GET"])
        def sync_page() -> str:
            from flask import request as flask_request
            job = self.sync_job
            crumbs = [("Courses", f"{base}/"), ("Sync", "")]
            if job is None:
                return _page("sync.html", "Sync", base, active="sync", crumbs=crumbs,
                             available=False, connected=False, snapshot=None, note="")
            note = _START_MESSAGES.get(flask_request.args.get("started", ""), "")
            return _page("sync.html", "Sync", base, active="sync", crumbs=crumbs,
                         available=True, connected=job.user.config_file.exists(),
                         snapshot=job.snapshot(), running=job.state == RUNNING,
                         csrf_token=self.csrf_token, note=note,
                         last=self.saved_result(), next_sync=_next_sync(datetime.now()),
                         key_rejected=self.key_stopped())

        @app.route(f"{base}/sync", methods=["POST"])
        def sync_start() -> Response:
            # The CSRF and origin checks ran in _check_secret.
            if self.sync_job is None:
                abort(404)
            from flask import request as flask_request
            result = self.sync_job.start()
            if flask_request.form.get("then") == "first-sync":  # the wizard's last step
                return redirect(f"{base}/setup/first-sync?started={quote(result)}", 303)
            return redirect(f"{base}/sync?started={quote(result)}", 303)

        @app.route(f"{base}/sync/status")
        def sync_status() -> Response:
            from flask import request as flask_request
            if self.sync_job is None:
                abort(404)
            try:
                since = int(flask_request.args.get("since", "0"))
            except ValueError:
                since = 0
            response = jsonify(self.sync_job.snapshot(since))
            response.headers["Cache-Control"] = "no-store"
            return response

        # ---- Setup: a step-by-step wizard (S3-10 slice f, on S3-14's backend; #132) ----

        def _setup_job() -> SetupJob:
            if self.setup_job is None:
                abort(404)  # the public demo: no user, no actions
            return self.setup_job

        def _meaning_state() -> dict[str, object]:
            """#132: search by meaning's quiet line. Once the user has connected, every setup
            step makes sure its model is on disk, downloading it in the background the first
            time (a failed download waits for Retry)."""
            job, downloads = self.setup_job, self.download_job
            if job is None or downloads is None:
                return {}
            if job.user.config_file.exists():
                downloads.start_meaning_if_missing()
            snapshot = downloads.snapshot("meaning")
            state = extras.meaning_status() if snapshot["state"] != extras.RUNNING else "downloading"
            return {"state": state, "download": snapshot, "size": extras.SIZES["meaning"],
                    "missing": extras.MEANING_MISSING_TEXT,
                    "connected": job.user.config_file.exists()}

        def _step_page(template: str, step: str, title: str, **context: object) -> str:
            """One wizard step (or the Setup hub when step is ""), with the steps listed on top.
            The public demo has no Setup: every step says so."""
            from flask import request as flask_request
            crumbs = [("Courses", f"{base}/"), ("Setup", f"{base}/setup" if step else "")]
            if step:
                crumbs.append((title, ""))
            steps = [(key, label, f"{base}/setup/{key}") for key, label in _STEPS]
            if self.setup_job is None:
                return _page("setup.html", "Setup", base, active="setup", crumbs=crumbs,
                             available=False, steps=steps, step=step)
            args = flask_request.args
            return _page(template, title, base, active="setup", crumbs=crumbs, available=True,
                         meaning=_meaning_state(),
                         steps=steps, step=step, csrf_token=self.csrf_token,
                         account=self.setup_job.user.connected_as(),
                         note=_SETUP_NOTES.get(args.get("done", ""), ""),
                         problem=_SETUP_PROBLEMS.get(args.get("problem", ""), ""), **context)

        def _chosen_summary(job: SetupJob, choices: canvas_getter_setup.SyncChoices) -> str:
            if choices.courses is None:
                text = "All your current courses (new terms are picked up by themselves)"
            else:
                n = len(choices.courses)
                text = f"{n} chosen course{'' if n == 1 else 's'}"
            if choices.past_terms:  # #115
                text += ", plus all your past terms (downloaded once)"
            return text

        @app.route(f"{base}/setup", methods=["GET"])
        def setup_page() -> str:
            # The Setup tab: every step of the wizard, each with what is set now, to re-run any.
            job = self.setup_job
            if job is None:
                return _step_page("setup.html", "", "Setup")
            choices = job.user.load_choices()
            connected = job.user.config_file.exists()
            return _step_page(
                "setup.html", "", "Setup", connected=connected,
                scanned=job.state == SCAN_DONE, scanned_at=job.scanned_at,
                chosen=_chosen_summary(job, choices) if connected else "",
                parts_text=", ".join(label for value, label in _PART_LABELS if value in choices.parts),
                schedule_now=change_schedule(job.user, "status")[1],
                synced=bool(course_folders(self.storage_path)), storage=str(self.storage_path))

        @app.route(f"{base}/setup/welcome", methods=["GET"])
        def setup_welcome() -> str:
            return _step_page("setup_welcome.html", "welcome", "Welcome", parts=_PART_LABELS,
                              storage=str(self.storage_path))

        def _folder_page(text: str = "", problem: str = "", tip: str = "",
                         status: int = 200) -> tuple[str, int]:
            """The folder step. `text` fills the box; `problem` is why it cannot be used and
            `tip` what the box offers instead."""
            from flask import request as flask_request
            job = self.setup_job
            if job is None:
                return _step_page("setup.html", "folder", "Folder"), 200
            user, folder = job.user, self.storage_path
            missing = user.folder_problem()
            free = archive_folder.free_space(folder)
            courses = len([c for c in course_folders(folder) if not c.startswith(".")])
            window = flask_request.args.get("window", "")
            return _step_page(
                "setup_folder.html", "folder", "Folder", storage=str(folder),
                text=text or ("" if missing else str(folder)),
                folder_error=problem, tip=tip, missing=bool(missing), locked=user.folder_locked,
                picked=user.folder_picked and not missing, course_count=courses,
                saved=flask_request.args.get("done") == "folder" and user.folder_picked,
                free=size_text(free) if free is not None else "",
                private=not folder.is_dir() or archive_folder.is_private(folder),
                connected=user.config_file.exists(),
                window_note=_WINDOW_NOTES.get(window, "")), status

        def _checked_page(checked: archive_folder.Checked, text: str, status: int) -> tuple[str, int]:
            """The folder step for a folder that was refused: why, and one that would work."""
            if checked.suggestion is None:
                return _folder_page(text, checked.problem, status=status)
            return _folder_page(str(checked.suggestion), checked.problem,
                                "The box below now has a folder inside it that works.", status)

        @app.route(f"{base}/setup/folder", methods=["GET"])
        def setup_folder() -> tuple[str, int]:
            from flask import request as flask_request
            chosen, self._window_folder = self._window_folder, ""
            window = flask_request.args.get("window")
            if self.setup_job is None or not chosen or window not in (folder_dialog.PICKED, *_WINDOW_NOTES):
                return _folder_page()
            if window != folder_dialog.PICKED:
                return _folder_page(chosen)  # what was typed or pasted before pressing Choose folder
            checked = self.check_folder(chosen)
            if checked.problem:
                return _checked_page(checked, chosen, 200)
            return _folder_page(str(checked.path), tip="Press Use this folder to save it.")

        @app.route(f"{base}/setup/folder/choose", methods=["POST"])
        def setup_folder_choose() -> Response:
            # The computer's own folder window. It saves nothing: it only fills in the box.
            from flask import request as flask_request
            if _setup_job().user.folder_locked:
                return redirect(f"{base}/setup/folder", 303)
            text = flask_request.form.get("folder", "")
            if not self._window.acquire(blocking=False):  # already open, maybe behind the browser
                self._window_folder = text
                return redirect(f"{base}/setup/folder?window={folder_dialog.OPEN}", 303)
            try:
                result, folder = self.ask_folder()
                self._window_folder = folder or text
            finally:
                self._window.release()
            return redirect(f"{base}/setup/folder?window={result}", 303)

        @app.route(f"{base}/setup/folder", methods=["POST"])
        def setup_folder_save() -> Response | tuple[str, int]:
            from flask import request as flask_request
            user = _setup_job().user
            if user.folder_locked:
                return _folder_page(status=409)
            text = flask_request.form.get("folder", "")
            busy = _busy()
            if busy:
                return _folder_page(text, busy, status=409)
            checked = self.check_folder(text)
            if checked.problem or checked.path is None:
                return _checked_page(checked, text, 400)
            if checked.kind == archive_folder.NEW and checked.path == self.storage_path \
                    and self.folder_problem():
                # never make the missing folder again, empty: the coursework would look lost
                return _folder_page(text, "That folder is still not there. Choose where it is "
                                    "now, or a new folder to start over.", status=400)
            # the scheduler's sync, in another process, must not be writing while we switch
            lock = schedule.acquire_lock()
            if lock is None:
                return _folder_page(text, _START_MESSAGES[SCHEDULED_RUNNING], status=409)
            try:
                self.use_folder(checked.path)
            except OSError:
                return _folder_page(text, "Canvas Getter could not save files in that folder. Choose "
                                    "another one.", status=400)
            finally:
                schedule.release_lock(lock)
            return redirect(f"{base}/setup/folder?done=folder", 303)

        @app.route(f"{base}/setup/terms", methods=["GET"])
        def setup_terms() -> str:
            job = self.setup_job
            if job is None:
                return _step_page("setup.html", "terms", "Terms")
            choices = job.user.load_choices()
            snapshot = job.snapshot()
            done = snapshot["state"] == SCAN_DONE
            size = job.total(choices.courses, choices.past_terms) if done else None
            return _step_page(
                "setup_terms.html", "terms", "Terms",
                connected=job.user.config_file.exists(), snapshot=snapshot,
                scanning=snapshot["state"] == SCAN_RUNNING, done=done, scanned_at=job.scanned_at,
                terms=_by_term(job.rows_now() if done else snapshot["courses"]),
                scope="chosen" if choices.courses is not None else "everything" if choices.past_terms else "all",
                # picked courses plus every past term (an older choice): the same as ticking them all
                ticked=set(choices.courses or []) | ({row["course_id"] for row in snapshot["courses"]
                                                      if not row["current"]} if choices.past_terms else set()),
                total=_total_line(size) if size else "",
                space=_space_warning(size, self.storage_path) if size else "")

        @app.route(f"{base}/setup/settings", methods=["GET"])
        def setup_settings() -> str:
            from flask import request as flask_request
            job = self.setup_job
            if job is None:
                return _step_page("setup.html", "settings", "Settings")
            choices = job.user.load_choices()
            schedule_worked, schedule_line = self.schedule_result
            if flask_request.args.get("done") not in ("schedule", "settings-saved"):
                schedule_worked, schedule_line = True, ""
            assert self.download_job is not None
            saved = saved_engine(job.user.config_file)
            ocr_status = extras.ocr_status(saved)
            offers = extras.engine_offers()
            ocr_part = {"status": ocr_status, "size": extras.SIZES["ocr"], "on": choices.ocr,
                        "engines": [{"name": name, "label": extras.ENGINE_LABELS[name],
                                     "state": extras.engine_state(name)} for name in offers],
                        "picked": saved if saved in offers else (offers[0] if offers else ""),
                        "running": self.download_job.engine,
                        "accurate_later": extras.installed_app() and "accurate" not in offers,
                        "limit": ocr.saved_limit(job.user.config_file), "limits": ocr.TIME_LIMITS,
                        "estimate": self._ocr_estimate(job.user, choices),
                        "available": ocr_status != extras.NO_EXTRA and bool(offers),
                        "unavailable": extras.ocr_unavailable_text(extras.installed_app()),
                        "read_more": extras.OCR_READ_MORE,
                        "download": self.download_job.snapshot("ocr")}
            return _step_page(
                "setup_settings.html", "settings", "Settings", ocr=ocr_part,
                laptop_warning=LAPTOP_WARNING,
                connected=job.user.config_file.exists(), parts=_PART_LABELS,
                chosen_parts=choices.parts, schedules=_SCHEDULES,
                schedule_now=change_schedule(job.user, "status")[1],
                schedule_saved=choices.schedule, schedule_line=schedule_line,
                schedule_worked=schedule_worked, storage=str(self.storage_path))

        @app.route(f"{base}/setup/first-sync", methods=["GET"])
        def setup_first_sync() -> str:
            from flask import request as flask_request
            job, sync = self.setup_job, self.sync_job
            if job is None or sync is None:
                return _step_page("setup.html", "first-sync", "First sync")
            choices = job.user.load_choices()
            connected = job.user.config_file.exists()
            total = ""
            if job.state == SCAN_DONE:
                total = _total_line(job.total(choices.courses, choices.past_terms),
                                    with_count=False)  # the choices above already count the courses
                total = total[:1].upper() + total[1:]
            saved = saved_engine(job.user.config_file)
            ocr_status = extras.ocr_status(saved)
            assert self.download_job is not None
            download = self.download_job.snapshot("ocr")
            ocr_waiting = download if choices.ocr and download["state"] == "running" else None
            ocr_engine = (chosen_engine(saved) if ocr_status == extras.READY else "") or saved
            ocr_now = ("on" if choices.ocr and ocr_status == extras.READY
                       else "on, but it cannot run until it is downloaded (Settings)" if choices.ocr
                       else "off")
            complete = None
            last = self.saved_result()
            if last is not None:
                complete = {
                    "saved": last.saved, "when": last.when, "unfinished": last.unfinished,
                    "unreached": last.unreached, "not_written": last.not_written,
                    "courses": [{"code": code, "name": name, "saved": saved, "listed": listed}
                                for code, name, saved, listed in last.courses],
                    "missed": [(what, why) for _, what, why, _ in last.missed[:20]],
                    "more_missed": max(0, last.missed_total - 20),
                }
            elif sync.state == SYNC_DONE and sync.outcome is not None:
                names, _ = _names_and_sync_times()
                complete = {
                    "saved": sync.outcome.saved, "when": None,
                    "unfinished": sync.outcome.unfinished,
                    "unreached": len(sync.outcome.unreached),
                    "not_written": sync.outcome.not_written,
                    "courses": [{"code": code, "name": names.get(code, name), "saved": saved,
                                 "listed": listed}
                                for code, name, saved, listed in sync.outcome.courses],
                    "missed": sync.outcome.missed[:20], "more_missed": max(0, len(sync.outcome.missed) - 20),
                }
            folder = flask_request.args.get("folder", "")
            return _step_page(
                "setup_sync.html", "first-sync", "First sync", connected=connected,
                chosen=_chosen_summary(job, choices), total=total,
                parts_text=", ".join(label for value, label in _PART_LABELS if value in choices.parts),
                schedule_now=change_schedule(job.user, "status")[1], ocr_now=ocr_now,
                ocr_engine=ocr_engine, ocr_waiting=ocr_waiting,
                ocr_estimate=self._ocr_estimate(job.user, choices),
                storage=str(self.storage_path), complete=complete,
                key_rejected=self.key_stopped(),
                folder_note=_FOLDER_NOTES.get(folder, ""),
                snapshot=sync.snapshot(), running=sync.state == RUNNING,
                started=_START_MESSAGES.get(flask_request.args.get("started", ""), ""))

        @app.route(f"{base}/setup/scan", methods=["POST"])
        def setup_scan() -> Response:
            # The CSRF and origin checks ran in _check_secret.
            result = _setup_job().start()
            return redirect(f"{base}/setup/terms?done={'scan' if result == STARTED else 'scanning'}", 303)

        @app.route(f"{base}/setup/status")
        def setup_status() -> Response:
            from flask import request as flask_request
            job = _setup_job()
            try:
                since = int(flask_request.args.get("since", "0"))
            except ValueError:
                since = 0
            response = jsonify(job.snapshot(since))
            response.headers["Cache-Control"] = "no-store"
            return response

        def _chosen_courses(job: SetupJob, form: MultiDict[str, str]) -> list[int] | None | str:
            """The course ids a Setup form chose: None for all current courses, or a problem key.
            Only ids the last scan listed count, so a forged form cannot save anything else."""
            if form.get("scope", "all") != "chosen":
                return None
            known = job.known_ids()
            if not known:
                return "scan-first"
            ids = []
            for value in form.getlist("course"):
                if value.isdigit() and int(value) in known and int(value) not in ids:
                    ids.append(int(value))
            return ids or "no-courses"

        def _past_terms(form: MultiDict[str, str]) -> bool:
            """#115: the Terms step's one question, "download all your past terms too?"."""
            return form.get("scope") == "everything"

        @app.route(f"{base}/setup/total")
        def setup_total() -> Response:
            # The running total as the user ticks courses: S3-14's total_for, never a copy of it.
            from flask import request as flask_request
            job = _setup_job()
            chosen = _chosen_courses(job, flask_request.args)
            space = ""
            if isinstance(chosen, str):
                text = _SETUP_PROBLEMS[chosen].split(".")[0] + "."
            else:
                size = job.total(chosen, _past_terms(flask_request.args))
                text, space = _total_line(size), _space_warning(size, self.storage_path)
            response = jsonify({"total": text, "space": space})
            response.headers["Cache-Control"] = "no-store"
            return response

        def _save(job: SetupJob, courses: list[int] | None | str | bool,
                  parts: set[str] | bool, back: str, past_terms: bool | None = None) -> Response:
            """Save the courses (Terms step) or the parts (Settings step), keeping everything
            else saved: the other half, the automatic-sync setting and OCR. False: keep it.
            `past_terms` is the Terms step's past-terms answer (#115); None keeps it."""
            problem = courses if isinstance(courses, str) else ""
            if parts is not False and not parts:
                problem = "no-parts"
            if not problem:
                saved = job.user.load_choices()
                try:
                    job.user.save_choices(canvas_getter_setup.SyncChoices(
                        courses=saved.courses if courses is False else courses,
                        parts=saved.parts if parts is False else parts,
                        schedule=saved.schedule, ocr=saved.ocr,
                        past_terms=saved.past_terms if past_terms is None else past_terms))
                except ValueError:
                    problem = "not-connected"
            if problem:
                return redirect(f"{base}/setup/{back}?problem={problem}", 303)
            # #132: Terms' one button is "Next", so it moves on; Settings stays (only Next moves)
            if back == "terms":
                return redirect(f"{base}/setup/settings?done=saved", 303)
            return redirect(f"{base}/setup/settings?done=settings-saved", 303)

        @app.route(f"{base}/setup/save", methods=["POST"])
        def setup_save() -> Response:
            # The Terms step: which courses. The parts are the Settings step's (/setup/parts).
            from flask import request as flask_request
            job = _setup_job()
            return _save(job, _chosen_courses(job, flask_request.form), False, "terms",
                         past_terms=_past_terms(flask_request.form))

        @app.route(f"{base}/setup/parts", methods=["POST"])
        def setup_parts() -> Response:
            from flask import request as flask_request
            job = _setup_job()
            parts = set(flask_request.form.getlist("part")) & canvas_getter_setup.SYNC_PARTS
            return _save(job, False, parts, "settings")

        def _kind(value: str, allowed: tuple[str, ...] = extras.KINDS) -> str:
            if value not in allowed:
                abort(400)
            return value

        @app.route(f"{base}/setup/download", methods=["POST"])
        def setup_download() -> Response:
            # Download a model: OCR's on request, search by meaning's as a retry (#132: setup
            # starts that one by itself). Never installs Python packages: the page cannot.
            # Downloading never turns OCR on.
            from flask import request as flask_request
            job = _setup_job()
            assert self.download_job is not None
            kind = _kind(flask_request.form.get("kind", ""))
            if extras.status(kind) == extras.NO_EXTRA:
                abort(409)
            if kind == "ocr":
                offers = extras.engine_offers()
                engine = flask_request.form.get("engine", "") or (offers[-1] if offers else "")
                if engine not in offers:
                    abort(409)
                # #136: this click is the opt-in: the pick is saved and OCR turned on
                choices = job.user.load_choices()
                choices.ocr = True
                try:
                    job.user.save_choices(choices)
                except ValueError:
                    return redirect(f"{base}/setup/settings?problem=not-connected", 303)
                save_engine(job.user.config_file, engine)
                self.download_job.start(kind, extras.setup_light if engine == LIGHT else None, engine)
            else:
                self.download_job.start(kind)
            return redirect(f"{base}/setup/settings?done=download#{kind}", 303)

        @app.route(f"{base}/setup/download/status")
        def setup_download_status() -> Response:
            from flask import request as flask_request
            _setup_job()
            assert self.download_job is not None
            kind = _kind(flask_request.args.get("kind", ""))
            snapshot = self.download_job.snapshot(kind)
            snapshot["ready"] = (snapshot["state"] == "done" if kind == "ocr" else
                                 snapshot["state"] != "running" and extras.status(kind) == extras.READY)
            response = jsonify(snapshot)
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.route(f"{base}/setup/feature", methods=["POST"])
        def setup_feature() -> Response:
            # Turn OCR on or off: a saved choice, kept with the others. Search by meaning has
            # no setting (#132: always on), so it is refused here like any unknown kind.
            from flask import request as flask_request
            job = _setup_job()
            kind = _kind(flask_request.form.get("kind", ""), extras.SWITCHES)
            turn_on = flask_request.form.get("on", "") == "1"
            if turn_on and extras.ocr_status() == extras.NO_EXTRA:
                abort(409)  # #132: it could never run here; turning it off always works
            choices = job.user.load_choices()
            choices.ocr = turn_on
            try:
                job.user.save_choices(choices)
            except ValueError:
                return redirect(f"{base}/setup/settings?problem=not-connected", 303)
            return redirect(f"{base}/setup/settings?done={kind}-{'on' if turn_on else 'off'}#{kind}", 303)

        @app.route(f"{base}/setup/settings", methods=["POST"])
        def setup_settings_save() -> Response:
            # #132: the Settings step's one Save: what to download, automatic sync and OCR's
            # on/off together. It stays on Settings and says "Saved"; only Next moves on.
            from flask import request as flask_request
            job = _setup_job()
            form = flask_request.form
            parts = set(form.getlist("part")) & canvas_getter_setup.SYNC_PARTS
            every = form.get("every", "")
            if every not in {value for value, _ in _SCHEDULES}:
                abort(400)
            if not parts:
                return redirect(f"{base}/setup/settings?problem=no-parts", 303)
            saved = job.user.load_choices()
            pick = form.get("ocr", "")  # "off", an engine, or "on" (keep the pick)
            want_ocr = pick not in ("", "off")
            problem = ""
            if want_ocr and not saved.ocr and extras.ocr_status() == extras.NO_EXTRA:
                want_ocr, problem = False, "ocr-unavailable"
            try:
                job.user.save_choices(canvas_getter_setup.SyncChoices(
                    courses=saved.courses, parts=parts, schedule=saved.schedule, ocr=want_ocr,
                    past_terms=saved.past_terms))
            except ValueError:
                return redirect(f"{base}/setup/settings?problem=not-connected", 303)
            if form.get("ocr_limit", "").isdigit():
                ocr.save_limit(job.user.config_file, int(form["ocr_limit"]))
            if want_ocr:
                save_engine(job.user.config_file, pick)  # "on" is not an engine: nothing saved
            # Only a changed schedule goes to the computer's scheduler (it rewrites an entry).
            self.schedule_result = (True, "")
            if every != saved.schedule:
                if every != "off" and job.user.load_connection() is None:
                    self.schedule_result = (False, SETUP_NOT_CONNECTED)
                else:
                    self.schedule_result = change_schedule(job.user, every)
            if form.get("then") == "next" and self.schedule_result[0] and not problem:
                return redirect(f"{base}/setup/first-sync", 303)
            query = f"done=settings-saved{'&problem=' + problem if problem else ''}"
            return redirect(f"{base}/setup/settings?{query}", 303)

        @app.route(f"{base}/setup/schedule", methods=["POST"])
        def setup_schedule() -> Response:
            from flask import request as flask_request
            job = _setup_job()
            every = flask_request.form.get("every", "")
            if every not in {value for value, _ in _SCHEDULES}:
                abort(400)
            if every != "off" and job.user.load_connection() is None:
                # the page's own words: connect on the Setup page, not a terminal command
                self.schedule_result = (False, SETUP_NOT_CONNECTED)
            else:
                self.schedule_result = change_schedule(job.user, every)
            return redirect(f"{base}/setup/settings?done=schedule", 303)

        # ---- Connect, disconnect, erase (#132, S3-10 slices b and e) ----

        def _local_user() -> User:
            if self.user is None or self.setup_job is None:
                abort(404)  # the public demo: no user, no actions
            return self.user

        def _busy() -> str:
            """Why the account cannot be changed now, or "": never under a running sync or scan."""
            if self.sync_job is not None and self.sync_job.state == RUNNING:
                return "A sync is running. Wait until it has finished."
            if self.setup_job is not None and self.setup_job.state == SCAN_RUNNING:
                return "A course scan is running. Wait until it has finished."
            return ""

        def _connect_page(url: str = "", problem: list[str] | None = None,
                          status: int = 200) -> tuple[str, int]:
            from flask import request as flask_request
            user = _local_user()
            account = user.connected_as()
            worked, lines = self.account_result
            if flask_request.args.get("done") not in ("disconnected", "not-disconnected"):
                worked, lines = True, []
            crumbs = [("Courses", f"{base}/"), ("Setup", f"{base}/setup"), ("Connect", "")]
            steps = [(key, label, f"{base}/setup/{key}") for key, label in _STEPS]
            return _page(
                "connect.html", "Connect to Canvas", base, active="setup", crumbs=crumbs,
                csrf_token=self.csrf_token, account=account, steps=steps, step="connect",
                url=url or (account[0] if account else ""), token_page=TOKEN_PAGE,
                meaning=_meaning_state(),
                note=_CONNECT_NOTES.get(flask_request.args.get("done", ""), ""),
                problem=problem or [], result_lines=lines, result_worked=worked), status

        @app.route(f"{base}/setup/connect", methods=["GET"])
        def connect_page() -> tuple[str, int]:
            return _connect_page()

        @app.route(f"{base}/connect", methods=["POST"])
        def connect_save() -> Response | tuple[str, int]:
            # The CSRF and origin checks ran in _check_secret. The token is only ever in this
            # POST body: never in an address, a redirect, a log line or the page sent back.
            from flask import request as flask_request
            user = _local_user()
            url = flask_request.form.get("url", "")
            busy = _busy()
            if busy:
                return _connect_page(url, [busy], 409)
            worked, lines = check_and_save_token(user, url, flask_request.form.get("token", ""))
            if not worked:
                return _connect_page(url, lines, 400)
            # The next step is choosing terms, which needs the course scan: start it now (only
            # if no scan is saved yet: the user scans once), so it runs while they read.
            assert self.setup_job is not None
            if self.setup_job.state != SCAN_DONE:
                self.setup_job.start()
            # #132: and the search-by-meaning model, so it is ready for the first sync (the
            # Connect page shows it downloading, with what it is for)
            assert self.download_job is not None
            self.download_job.start_meaning_if_missing()
            self.connected_at = datetime.now(timezone.utc)
            # #132: stay here, saying who is connected; only Next moves on
            return redirect(f"{base}/setup/connect?done=connected", 303)

        @app.route(f"{base}/disconnect", methods=["POST"])
        def disconnect_now() -> Response | tuple[str, int]:
            user = _local_user()
            busy = _busy()
            if busy:
                return _connect_page(problem=[busy], status=409)
            self.account_result = remove_token(user)
            done = "disconnected" if self.account_result[0] else "not-disconnected"
            return redirect(f"{base}/setup/connect?done={done}", 303)

        @app.route(f"{base}/setup/erase", methods=["GET"])
        def erase_page() -> str:
            from flask import request as flask_request
            user = _local_user()
            worked, lines = self.account_result
            if flask_request.args.get("done") not in ("erased", "not-erased"):
                worked, lines = True, []
            crumbs = [("Courses", f"{base}/"), ("Setup", f"{base}/setup"), ("Erase", "")]
            return _page("erase.html", "Erase everything", base, active="setup", crumbs=crumbs,
                         csrf_token=self.csrf_token, refusal=user.erase_refusal() or "",
                         preview=erase_preview(user) or "", storage=str(self.storage_path),
                         has_archive=self.storage_path.is_dir(),
                         course_count=len(course_folders(self.storage_path)),
                         has_key=user.config_file.exists(), result_lines=lines,
                         result_worked=worked, busy=_busy(), revoke_hint=REVOKE_HINT,
                         problem=flask_request.args.get("problem", "") == "not-confirmed")

        @app.route(f"{base}/erase", methods=["POST"])
        def erase_now() -> Response:
            # The same checks as `canvas-getter erase`: the refusal first (inside erase_confirmed), and
            # nothing happens unless the user typed yes.
            from flask import request as flask_request
            user = _local_user()
            if flask_request.form.get("confirm", "").strip().lower() != "yes":
                return redirect(f"{base}/setup/erase?problem=not-confirmed", 303)
            if _busy():
                return redirect(f"{base}/setup/erase", 303)
            assert self.setup_job is not None
            old = self.storage_path
            # the scheduler's sync, in another process, must not be writing while we erase
            lock = schedule.acquire_lock()
            if lock is None:
                self.account_result = (False, [_ERASE_DURING_SYNC])
                return redirect(f"{base}/setup/erase?done=not-erased", 303)
            try:
                self.account_result = erase_confirmed(user)
            finally:
                schedule.release_lock(lock)
            if user.storage_path != old:  # #132: a chosen folder was erased: back to the default
                self._folder_changed(old, keep_scan=False)
            else:
                self.setup_job.forget()
            return redirect(f"{base}/setup/erase?done={'erased' if self.account_result[0] else 'not-erased'}",
                            303)

        @app.route(f"{base}/heartbeat")
        def heartbeat() -> Response:
            # #132: a page is open and someone used it lately. Changes nothing but the clock.
            self.last_seen = time.monotonic()
            return Response(status=204, headers={"Cache-Control": "no-store"})

        @app.route(f"{base}/health")
        def health() -> Response:
            # #132: the launcher asks whether this is Canvas Getter's page for this archive before
            # opening the browser to it instead of starting another one.
            response = jsonify({"app": SLUG, "home": str(self.storage_path.resolve())})
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.route(f"{base}/export.js")
        def export_js() -> Response:
            # S2-E's address for the export script, kept working. The file is
            # static/js/export.js; the export page now links to it under /static/.
            return app.send_static_file("js/export.js")

        @app.route(f"{base}/export/course/<course_code>")
        def export_view(course_code: str) -> str:
            if not (self.storage_path / course_code).is_dir():
                abort(404)
            exporter = Exporter()
            rows = course_items(self.storage_path, course_code, exporter)
            total = sum(row["size"] for row in rows)  # whole course is the default
            limit = exporter.size_limit
            parts = len(exporter.paste_parts([r["item"] for r in rows]))
            view_rows = [
                {"local_path": r["local_path"], "title": r["title"],
                 "type": r["type"], "size": r["size"]}
                for r in rows
            ]
            crumbs = [("Courses", f"{base}/"), (course_code, f"{base}/course/{_path_url(course_code)}"),
                      ("Export", "")]
            return _page("export.html", f"Export {course_code}", base, active="courses",
                         crumbs=crumbs, course_code=course_code, rows=view_rows, total=total,
                         limit=limit, size_limit=limit, parts=parts)

        @app.route(f"{base}/export/course/<course_code>/document")
        def export_document(course_code: str) -> Response:
            from flask import request as flask_request
            if not (self.storage_path / course_code).is_dir():
                abort(404)
            chosen = {p for p in flask_request.args.getlist("item") if ".." not in p.split("/")}
            if flask_request.args.get("as") == "parts":  # what the Copy buttons copy
                return jsonify({"parts": build_paste_parts(self.storage_path, course_code, chosen)})
            parts = build_document(self.storage_path, course_code, chosen)
            # One document when it fits; numbered parts joined by a clear divider when it does not.
            document = parts[0] if len(parts) == 1 else "\n\n---\n\n".join(parts)

            download = flask_request.args.get("download")
            response = Response(document, mimetype="text/markdown; charset=utf-8")
            safe_code = re.sub(r'[\\/"\'<>]', "_", course_code)
            if download:
                response.headers["Content-Disposition"] = (
                    f'attachment; filename="{safe_code}-export.md"'
                )
            return response

        @app.route(f"{base}/file/<path:local_path>")
        def file_view(local_path: str) -> Response:
            _guard_path(self.storage_path, local_path)
            full = self.storage_path / local_path
            if not full.is_file():
                abort(404)

            mime, _ = mimetypes.guess_type(full.name)
            if not mime:
                mime = "application/octet-stream"

            if mime in _INLINE_TYPES:
                disposition = "inline"
            else:
                safe_name = re.sub(r'[\\/"\'<>]', "_", full.name)
                disposition = f'attachment; filename="{safe_name}"'

            response = send_file(full, mimetype=mime)
            response.headers["Content-Disposition"] = disposition
            return response

        return app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _guard_path(storage: Path, local_path: str) -> None:
    """Abort with 404 if local_path tries to escape the storage folder."""
    # Reject ".." at the string level (catches encoded variants after Flask decodes them).
    if ".." in local_path.replace("\\", "/").split("/"):
        abort(404)
    try:
        resolved = (storage / local_path).resolve()
        if not resolved.is_relative_to(storage.resolve()):
            abort(404)
    except (ValueError, OSError):
        abort(404)


def _result_href(base: str, storage: Path, local_path: str, kind: str) -> str:
    """Where a search result links. A file's text is indexed under the original's path, so open
    its .md text copy when there is one, else the original itself; never an original as text."""
    if kind in ("file", "submission"):
        if (storage / (local_path + ".md")).is_file():
            return f"{base}/item/{_path_url(local_path + '.md')}"
        return f"{base}/file/{_path_url(local_path)}"
    return f"{base}/item/{_path_url(local_path)}"
