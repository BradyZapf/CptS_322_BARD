"""WebServer: read-only local Flask web page for the BARD archive (S2-06, NFR-05).

Security model
--------------
- Binds to 127.0.0.1 only -- not reachable from the network. The one exception is the
  public demo container (Dockerfile), which passes host="0.0.0.0" and serves fake demo data,
  never anyone's coursework.
- Every URL carries a secret; a request whose path does not start with /<secret>/ is refused
  with 403. By default the secret is generated at startup. The demo container passes a fixed
  one so its public link survives a redeploy.
- Only GET requests are accepted; POST/PUT/DELETE -> 405.
- Content-Security-Policy: default-src 'self' blocks inline script on every page.
- X-Content-Type-Options: nosniff on every response.
- Path traversal is blocked: any local_path containing ".." resolves outside the
  archive and is refused with 404.
- SVG and HTML files are served as attachments (Content-Disposition: attachment)
  so an uploaded SVG or HTML file with <script> cannot run in the browser.
"""

from __future__ import annotations

import html
import mimetypes
import re
import secrets
from html.parser import HTMLParser
from pathlib import Path

from flask import Flask, Response, abort, redirect, render_template_string, send_file

from bard.exporter import Exporter
from bard.search_index import SearchIndex
from bard.semantic import Embedder
from bard_web.archive import course_folders, read_course
from bard_web.export import build_document, course_items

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


class _Sanitiser(HTMLParser):
    """Strip <script> tags (and their content) and on* event attributes from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._out: list[str] = []
        self._skip_depth: int = 0  # >0 while inside a <script> element

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        safe_attrs = " ".join(
            f'{k}="{html.escape(v or "")}"'
            for k, v in attrs
            if not k.lower().startswith("on")
        )
        self._out.append(f"<{tag}{' ' + safe_attrs if safe_attrs else ''}>")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        self._out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._out.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self._skip_depth:
            self._out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self._skip_depth:
            self._out.append(f"&#{name};")

    def result(self) -> str:
        return "".join(self._out)


def _sanitise(raw_html: str) -> str:
    """Remove <script> blocks and on* attributes from an HTML string."""
    p = _Sanitiser()
    p.feed(raw_html)
    return p.result()


# ---------------------------------------------------------------------------
# HTML rendering helpers
# Note: the CSS shell is built with plain str.format() to avoid Jinja2
# treating CSS curly-braces as template expressions.  Per-page content is
# rendered with render_template_string (no CSS there, so no conflict).
# ---------------------------------------------------------------------------

_CSS = (
    "body { font-family: sans-serif; max-width: 860px;"
    " margin: 2rem auto; padding: 0 1rem; }\n"
    "    h1   { border-bottom: 1px solid #ccc; padding-bottom: .3rem; }\n"
    "    ul   { list-style: disc; padding-left: 1.5rem; }\n"
    "    .back { font-size: .9rem; }\n"
    "    .heading { color: #555; font-style: italic; }\n"
    "    .external { color: #555; }\n"
    "    .external::after { content: ' \u2197'; font-size: .8em; color: #999; }\n"
    "    .unorganised { margin-top: 2rem; }\n"
    "    .search-form { margin: 1rem 0 1.5rem; }\n"
    "    .search-results ol { padding-left: 1.5rem; }\n"
    "    .search-results .source { font-size: .85rem; color: #555; }\n"
    "    .search-message { color: #555; font-style: italic; }\n"
    "    .search-results .match { font-size: .8rem; color: #555; border: 1px solid #ccc;"
    " border-radius: 3px; padding: 0 .3rem; margin-left: .3rem; }\n"
    "    .exact-toggle { margin-left: .5rem; font-size: .9rem; }\n"
    "    .meaning-note { color: #555; font-size: .85rem; }\n"
    "    .export-link { font-size: .9rem; }\n"
    "    .export-list { list-style: none; padding-left: 0; }\n"
    "    .export-list li { margin: .2rem 0; }\n"
    "    .export-list .size { color: #555; font-size: .85rem; }\n"
    "    .export-total { margin: 1rem 0; font-weight: bold; }\n"
    "    .export-total.over { color: #a00; }\n"
    "    .export-buttons button { margin-right: .5rem; }\n"
    "    .export-note { color: #555; font-size: .9rem; }\n"
    "    #export-status { margin-left: .5rem; color: #070; }\n"
)


def _page(title: str, body: str, base: str = "", search_query: str = "", exact: bool = False) -> str:
    """Wrap body HTML in a minimal HTML5 shell with an optional search form."""
    safe_title = html.escape(title)
    safe_query = html.escape(search_query)
    checked = " checked" if exact else ""
    search_form = (
        f'<form class="search-form" action="{base}/search" method="get">\n'
        f'  <input type="search" name="q" value="{safe_query}"'
        '   placeholder="Search your archive..." aria-label="Search">\n'
        '  <button type="submit">Search</button>\n'
        f'  <label class="exact-toggle"><input type="checkbox" name="exact" value="1"{checked}>'
        ' Exact words only</label>\n'
        '</form>\n'
    ) if base else ""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{safe_title}</title>\n"
        "  <style>\n"
        f"    {_CSS}"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        f"{search_form}"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


# Jinja2 sub-templates (no CSS, so {{ }} are safe as Jinja2 expressions).
_COURSE_LIST_TMPL = """\
<h1>BARD &#8212; Your Courses</h1>
{% if courses %}
<ul>
{% for code in courses %}
  <li><a href="{{ base }}/course/{{ code }}">{{ code }}</a></li>
{% endfor %}
</ul>
{% else %}
<p>nothing downloaded yet</p>
{% endif %}
"""

_COURSE_VIEW_TMPL = """\
<p class="back"><a href="{{ base }}/">&#8592; All courses</a></p>
<h1>{{ course_code }}</h1>
<p class="export-link"><a href="{{ base }}/export/course/{{ course_code }}">Export this course &#8594;</a></p>
{% for mod in modules %}
  <h2>{{ mod.title }}</h2>
  <ul>
  {% for entry in mod.entries %}
    {% if entry.href %}
      <li><a href="{{ entry.href }}">{{ entry.title }}</a></li>
    {% elif entry.is_external %}
      <li><span class="external">{{ entry.title }}</span></li>
    {% else %}
      <li><span class="heading">{{ entry.title }}</span></li>
    {% endif %}
  {% endfor %}
  </ul>
{% endfor %}
{% if unorganised %}
  <div class="unorganised">
    <h2>Unorganised items</h2>
    <ul>
    {% for item in unorganised %}
      <li><a href="{{ item.href }}">{{ item.title }}</a></li>
    {% endfor %}
    </ul>
  </div>
{% endif %}
{% if not modules and not unorganised %}
  <p>No items in this course yet.</p>
{% endif %}
"""

_ITEM_VIEW_TMPL = """\
<p class="back"><a href="{{ back }}">&#8592; Back</a></p>
<h1>{{ title }}</h1>
<hr>
<div class="content">
{{ content|safe }}
</div>
"""

_SEARCH_RESULTS_TMPL = """\
<p class="back"><a href="{{ base }}/">&#8592; All courses</a></p>
<h1>Search</h1>
{% if message %}
  <p class="search-message">{{ message }}</p>
{% endif %}
{% if results %}
  <ol class="search-results">
  {% for r in results %}
    <li>
      <a href="{{ r.href }}">{{ r.title }}</a>
      <span class="source"> &mdash; {{ r.source }}</span>
      {% if r.match %}<span class="match">{{ r.match }}</span>{% endif %}
      {% if r.snippet %}<br><small>{{ r.snippet }}</small>{% endif %}
    </li>
  {% endfor %}
  </ol>
{% endif %}
{% if note %}
  <p class="meaning-note">{{ note }}</p>
{% endif %}
"""

# Export builder (S2-E / FR-08). The form carries the ticked items and the document route reads
# them back, so Copy/Download work without inline script (CSP blocks inline JS). The buttons call
# export.js, served from the same origin.
_EXPORT_TMPL = """\
<p class="back"><a href="{{ base }}/course/{{ course_code }}">&#8592; {{ course_code }}</a></p>
<h1>Export {{ course_code }}</h1>
{% if rows %}
<p class="export-note">Tick the items to include. Nothing ticked exports the whole course.
Each item becomes a section with its title, type, Canvas date and link.</p>
<form id="export-form" action="{{ base }}/export/course/{{ course_code }}/document" method="get"
      data-base="{{ base }}" data-code="{{ course_code }}">
  <ul class="export-list">
  {% for row in rows %}
    <li>
      <label>
        <input type="checkbox" name="item" value="{{ row.local_path }}" data-size="{{ row.size }}">
        {{ row.title }}
        <span class="size">({{ row.type }}, {{ row.size }} chars)</span>
      </label>
    </li>
  {% endfor %}
  </ul>
  <p class="export-total" id="export-total" data-limit="{{ size_limit }}">
    Selected: {{ total }} of {{ limit }} characters{% if parts > 1 %} ({{ parts }} parts){% endif %}
  </p>
  <div class="export-buttons">
    <button type="button" id="copy-btn">Copy</button>
    <button type="submit" id="download-btn" formaction="{{ base }}/export/course/{{ course_code }}/document?download=1">Download .md</button>
    <span id="export-status" role="status" aria-live="polite"></span>
  </div>
</form>
<script src="{{ base }}/export.js"></script>
{% else %}
<p>Nothing in this course can be exported yet.</p>
{% endif %}
"""


# The export page's script, served from /<secret>/export.js so the CSP (default-src 'self')
# allows it: inline script is blocked, a same-origin file is not. It keeps the running total in
# step with the ticked boxes and copies the assembled document to the clipboard.
_EXPORT_JS = """\
(function () {
  var form = document.getElementById('export-form');
  if (!form) { return; }
  var totalEl = document.getElementById('export-total');
  var limit = parseInt(totalEl.getAttribute('data-limit'), 10);
  var base = form.getAttribute('data-base');
  var code = form.getAttribute('data-code');
  var status = document.getElementById('export-status');

  function checked() {
    return Array.prototype.slice
      .call(form.querySelectorAll('input[name="item"]:checked'));
  }

  function updateTotal() {
    var boxes = checked();
    var rows = boxes.length
      ? boxes
      : Array.prototype.slice.call(form.querySelectorAll('input[name="item"]'));
    var total = 0;
    rows.forEach(function (b) { total += parseInt(b.getAttribute('data-size'), 10) || 0; });
    var parts = Math.max(1, Math.ceil(total / limit));
    var text = 'Selected: ' + total + ' of ' + limit + ' characters';
    if (total > limit) { text += ' (' + parts + ' parts)'; }
    totalEl.textContent = text;
    if (total > limit) { totalEl.classList.add('over'); }
    else { totalEl.classList.remove('over'); }
  }

  function query() {
    return checked()
      .map(function (b) { return 'item=' + encodeURIComponent(b.value); })
      .join('&');
  }

  form.addEventListener('change', updateTotal);

  var copyBtn = document.getElementById('copy-btn');
  if (copyBtn) {
    copyBtn.addEventListener('click', function () {
      var url = base + '/export/course/' + encodeURIComponent(code) + '/document?' + query();
      status.textContent = 'Preparing...';
      fetch(url)
        .then(function (r) { return r.text(); })
        .then(function (text) {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text).then(function () {
              status.textContent = 'Copied ' + text.length + ' characters.';
            });
          }
          status.textContent = 'Clipboard not available; use Download.';
        })
        .catch(function () { status.textContent = 'Could not copy; use Download.'; });
    });
  }

  updateTotal();
})();
"""


# ---------------------------------------------------------------------------
# WebServer
# ---------------------------------------------------------------------------


class WebServer:
    """A read-only local Flask server for the BARD archive.

    Usage::

        server = WebServer(storage_path)
        print(server.url())
        server.run()          # blocks; use server.app for testing

    The Flask app is accessible as server.app for use with app.test_client().
    """

    def __init__(self, storage_path: Path, port: int = 5000, host: str = "127.0.0.1",
                 secret: str | None = None, embedder: Embedder | None = None) -> None:
        """`embedder` is for tests (S3-13); left out, search loads the real model if installed."""
        self.storage_path = Path(storage_path)
        self.port = port
        self.host = host
        self.secret = secret or secrets.token_hex(32)
        self.embedder = embedder
        self.app = self._build_app()

    def _search_index(self) -> SearchIndex:
        path = self.storage_path / "index.db"
        return SearchIndex(path) if self.embedder is None else SearchIndex(path, embedder=self.embedder)

    def url(self) -> str:
        """The base URL including the secret."""
        return f"http://{self.host}:{self.port}/{self.secret}/"

    def run(self) -> None:
        """Start the development server (blocks)."""
        self.app.run(host=self.host, port=self.port)

    # ------------------------------------------------------------------
    # App factory
    # ------------------------------------------------------------------

    def _build_app(self) -> Flask:
        app = Flask(__name__)
        secret = self.secret
        storage = self.storage_path

        # ---- security guards ----

        @app.before_request
        def _check_secret() -> Response | None:
            from flask import request
            # Reject write methods.
            if request.method in ("POST", "PUT", "DELETE", "PATCH"):
                return Response("Method not allowed", status=405)
            path = request.path
            # Require the path to start with /<secret>/ or be exactly /<secret>.
            if path == f"/{secret}":
                return redirect(f"/{secret}/", 301)
            if not path.startswith(f"/{secret}/"):
                return Response("Forbidden", status=403)
            return None

        @app.after_request
        def _security_headers(response: Response) -> Response:
            response.headers["Content-Security-Policy"] = "default-src 'self'"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

        # ---- routes ----

        base = f"/{secret}"

        @app.route(f"{base}/")
        def course_list() -> str:
            courses = course_folders(storage)
            body = render_template_string(_COURSE_LIST_TMPL, courses=courses, base=base)
            return _page("BARD - Your Courses", body, base=base)

        @app.route(f"{base}/course/<course_code>")
        def course_view(course_code: str) -> str:
            if not (storage / course_code).is_dir():
                abort(404)
            data = read_course(storage, course_code)

            # Build a lookup: item_id -> item.  For items with the same id across
            # different types (page vs assignment), first-write wins -- the module
            # entry's item_type distinguishes them if needed, but ids are unique
            # within a course in practice.
            by_id: dict[int, dict] = {}
            for item in data["items"]:
                iid = item["item_id"]
                if iid is not None and iid not in by_id:
                    by_id[iid] = item

            placed: set[str] = set()  # local_paths already placed under a module

            rendered_modules: list[dict] = []
            for mod in data["modules"]:
                entries: list[dict] = []
                for entry in mod["items"]:
                    iid = entry["item_id"]
                    if iid is None:
                        # SubHeader = section heading; ExternalUrl = external link not stored
                        is_external = entry["item_type"] == "ExternalUrl"
                        entries.append({
                            "title": html.escape(entry["title"]),
                            "href": None,
                            "is_external": is_external,
                        })
                    else:
                        item = by_id.get(iid)
                        if item:
                            placed.add(item["local_path"])
                            entries.append({
                                "title": html.escape(item["title"]),
                                "href": _item_href(base, item),
                                "is_external": False,
                            })
                        else:
                            # Module references an item not yet on disk
                            entries.append({"title": html.escape(entry["title"]), "href": None, "is_external": False})
                rendered_modules.append({"title": html.escape(mod["title"]), "entries": entries})

            unorganised = [
                {"title": html.escape(item["title"]), "href": _item_href(base, item)}
                for item in data["items"]
                if item["local_path"] not in placed
            ]

            body = render_template_string(
                _COURSE_VIEW_TMPL,
                course_code=html.escape(course_code),
                modules=rendered_modules,
                unorganised=unorganised,
                base=base,
            )
            return _page(course_code, body, base=base)

        @app.route(f"{base}/item/<path:local_path>")
        def item_view(local_path: str) -> str:
            _guard_path(storage, local_path)
            full = storage / local_path
            if not full.is_file():
                abort(404)
            raw = full.read_text(encoding="utf-8")

            # Title: first "# " line, or filename stem.
            title = full.stem
            for line in raw.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break

            # The .md files store HTML (from Canvas).  Sanitise before display.
            safe_content = _sanitise(raw)

            # Back link: derive course_code from local_path ("CODE/kind/file.md").
            parts = local_path.split("/")
            back = f"{base}/course/{parts[0]}" if len(parts) >= 2 else f"{base}/"

            body = render_template_string(
                _ITEM_VIEW_TMPL,
                title=html.escape(title),
                content=safe_content,
                back=back,
            )
            return _page(title, body, base=base)

        @app.route(f"{base}/search")
        def search() -> str:
            from flask import request as flask_request
            q = flask_request.args.get("q", "").strip()
            exact = flask_request.args.get("exact", "") == "1"
            message = ""
            note = ""
            results: list[dict] = []

            if not q:
                message = "Enter a search term."
            else:
                index = self._search_index()
                try:
                    passages = index.search(q, mode="exact" if exact else "hybrid")
                except Exception:
                    passages = []
                if not exact:
                    # S3-13: one line when search by meaning is off, so keyword-only results
                    # are not mistaken for it
                    note = index.meaning_off_reason() or ""

                if not passages:
                    message = "Nothing in your archive matches that."
                else:
                    for p in passages:
                        results.append({
                            "title": html.escape(p.item.title),
                            "source": html.escape(p.source()),
                            "snippet": html.escape(p.snippet),
                            "href": f"{base}/item/{p.item.local_path}",
                            # a label only when both kinds of search ran
                            "match": "" if exact or note else html.escape(p.match),
                        })

            body = render_template_string(
                _SEARCH_RESULTS_TMPL,
                base=base,
                message=message,
                results=results,
                note=html.escape(note),
            )
            return _page("Search", body, base=base, search_query=q, exact=exact)

        @app.route(f"{base}/export.js")
        def export_js() -> Response:
            # Served from the same origin so the CSP (default-src 'self') allows it.
            return Response(_EXPORT_JS, mimetype="application/javascript")

        @app.route(f"{base}/export/course/<course_code>")
        def export_view(course_code: str) -> str:
            if not (storage / course_code).is_dir():
                abort(404)
            exporter = Exporter()
            rows = course_items(storage, course_code, exporter)
            total = sum(row["size"] for row in rows)  # whole course is the default
            limit = exporter.size_limit
            parts = max(1, -(-total // limit)) if total else 1  # ceil division
            view_rows = [
                {"local_path": r["local_path"], "title": html.escape(r["title"]),
                 "type": html.escape(r["type"]), "size": r["size"]}
                for r in rows
            ]
            body = render_template_string(
                _EXPORT_TMPL,
                base=base,
                course_code=html.escape(course_code),
                rows=view_rows,
                total=total,
                limit=limit,
                size_limit=limit,
                parts=parts,
            )
            return _page(f"Export {course_code}", body, base=base)

        @app.route(f"{base}/export/course/<course_code>/document")
        def export_document(course_code: str) -> Response:
            from flask import request as flask_request
            if not (storage / course_code).is_dir():
                abort(404)
            chosen = {p for p in flask_request.args.getlist("item") if ".." not in p.split("/")}
            parts = build_document(storage, course_code, chosen)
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
            _guard_path(storage, local_path)
            full = storage / local_path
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


def _item_href(base: str, item: dict) -> str:
    """The URL for an item link in the course view."""
    if item["item_type"] == "file":
        return f"{base}/file/{item['local_path']}"
    return f"{base}/item/{item['local_path']}"
