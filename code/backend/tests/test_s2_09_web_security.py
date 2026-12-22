"""S2-09 Basic web security tests for the page (NFR-05).
Spec: specs/features/S2-B-web-page-and-search-tests/

Each test maps to one acceptance criterion:

  AC-1  SQL injection text in a search returns normal results or none,
        and every item is still findable afterwards.
  AC-2  An item address containing "../", plain or URL-encoded, is refused
        and nothing outside the archive is served.
  AC-3  A title such as <script>alert(1)</script> is shown as plain text
        and does not run.
  AC-4  An uploaded .svg or .html file that contains <script> is downloaded,
        not shown, and the response has nosniff and the Content-Security-Policy.
  AC-5  A request without the right secret in the address is refused.
  AC-6  A POST, PUT or DELETE is refused. Updated on purpose by S3-10: the one exception is a
        POST to an action route (/<secret>/sync), and only with this run's CSRF token. The
        action itself is tested in test_s3_10_move_off_cli.py.
  AC-7  An item body keeps only allowlisted HTML, and the policy limits forms,
        <base> and framing (#123).

All tests use Flask's test client; no real network or browser is needed.
"""

from __future__ import annotations

import html
from pathlib import Path

import pytest

from canvas_getter.models import Page
from canvas_getter.search_index import SearchIndex
from canvas_getter.web.server import WebServer, _feedback_link

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_server(tmp_path: Path) -> tuple[WebServer, object]:
    """A WebServer pointed at tmp_path/Canvas Getter, with its test client."""
    storage = tmp_path / "Canvas Getter"
    storage.mkdir()
    server = WebServer(storage)
    return server, server.app.test_client()


def _get(client: object, server: WebServer, path_suffix: str):
    """GET /<secret>/<path_suffix> through the test client."""
    return client.get(f"/{server.secret}/{path_suffix}")


def _seed(storage: Path, course_code: str, item_id: int,
          title: str, body_text: str, local_path: str) -> None:
    """Write one .md file and index it."""
    full = storage / local_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(f"# {title}\n\n{body_text}\n", encoding="utf-8")
    item = Page(item_id=item_id, title=title, course_code=course_code,
                local_path=local_path, body=body_text)
    SearchIndex(storage / "index.db").add_item(item)


def _write_file(storage: Path, relative: str, data: bytes) -> None:
    """Write a raw file into the archive."""
    p = storage / relative
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


# ---------------------------------------------------------------------------
# AC-1  SQL injection in search
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("injection", [
    "' OR 1=1 --",
    '"; DROP TABLE docs; --',
])
def test_sql_injection_query_does_not_crash(tmp_path: Path, injection: str) -> None:
    """Injection text in the query returns a normal page, not a 500."""
    server, client = _make_server(tmp_path)
    _seed(server.storage_path, "CSCI-101", 1, "Syllabus",
          "Late work policy: ten percent per day.",
          "CSCI-101/pages/Syllabus-1.md")
    resp = _get(client, server, f"search?q={injection}")
    assert resp.status_code == 200


@pytest.mark.parametrize("injection", [
    "' OR 1=1 --",
    '"; DROP TABLE docs; --',
])
def test_item_still_findable_after_sql_injection_search(
        tmp_path: Path, injection: str) -> None:
    """After an injection query the real item is still retrievable."""
    server, client = _make_server(tmp_path)
    _seed(server.storage_path, "CSCI-101", 1, "Syllabus",
          "Late work policy: ten percent per day.",
          "CSCI-101/pages/Syllabus-1.md")
    # Fire the injection query first.
    _get(client, server, f"search?q={injection}")
    # The real item must still be findable via the web route.
    resp = _get(client, server, "search?q=syllabus")
    assert resp.status_code == 200
    assert b"Syllabus" in resp.data


# ---------------------------------------------------------------------------
# AC-2  Path traversal is refused
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("traversal", [
    "CSCI-101/../../etc/passwd",             # plain ../
    "CSCI-101/%2F..%2F..%2Fetc%2Fpasswd",   # URL-encoded / and .
    "CSCI-101/%2e%2e/%2e%2e/etc/passwd",     # URL-encoded dots
    "../etc/passwd",                          # leading ../
])
def test_path_traversal_in_item_route_is_refused(
        tmp_path: Path, traversal: str) -> None:
    """item/<traversal> never returns content outside the archive."""
    server, client = _make_server(tmp_path)
    resp = _get(client, server, f"item/{traversal}")
    assert resp.status_code == 404


@pytest.mark.parametrize("traversal", [
    "CSCI-101/../../etc/passwd",
    "CSCI-101/%2F..%2F..%2Fetc%2Fpasswd",
    "CSCI-101/%2e%2e/%2e%2e/etc/passwd",
    "../etc/passwd",
])
def test_path_traversal_in_file_route_is_refused(
        tmp_path: Path, traversal: str) -> None:
    """file/<traversal> never serves content outside the archive."""
    server, client = _make_server(tmp_path)
    resp = _get(client, server, f"file/{traversal}")
    assert resp.status_code == 404


def test_path_traversal_does_not_serve_outside_content(tmp_path: Path) -> None:
    """Even if a file named 'passwd' exists outside the archive, it is not served."""
    server, client = _make_server(tmp_path)
    # Write a sentinel file one level above the archive.
    sentinel = tmp_path / "secret.txt"
    sentinel.write_text("top secret", encoding="utf-8")
    resp = _get(client, server, "file/../secret.txt")
    assert resp.status_code == 404
    assert b"top secret" not in resp.data


# ---------------------------------------------------------------------------
# AC-3  Titles with script tags are shown as plain text, not executed
# ---------------------------------------------------------------------------

def test_script_title_is_escaped_not_executed(tmp_path: Path) -> None:
    """A title of '<script>alert(1)</script>' renders as escaped text."""
    server, client = _make_server(tmp_path)
    _seed(server.storage_path, "CSCI-101", 3,
          "<script>alert(1)</script>",
          "Safe body text.",
          "CSCI-101/pages/XSS-3.md")
    resp = _get(client, server, "item/CSCI-101/pages/XSS-3.md")
    assert resp.status_code == 200
    # The literal tag must not appear unescaped.
    assert b"<script>alert" not in resp.data
    # The escaped version (or the text without the tag) must be present.
    assert b"&lt;script&gt;" in resp.data or b"alert(1)" not in resp.data


def test_script_in_body_is_stripped_not_executed(tmp_path: Path) -> None:
    """A <script> block in the item body is removed before display."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/pages/Inject-4.md",
                b"# Safe title\n\n<p>Text.</p><script>evil()</script>\n")
    resp = _get(client, server, "item/CSCI-101/pages/Inject-4.md")
    assert resp.status_code == 200
    # S3-11: the page's one script is its own loading indicator; remove exactly that tag, so
    # any other <script> (from the coursework) still fails this check.
    own = f'<script src="/{server.secret}/static/js/loading.js" defer></script>'.encode()
    assert resp.data.count(own) == 1
    assert b"<script" not in resp.data.replace(own, b"")
    assert b"Text." in resp.data


def test_onclick_in_body_is_stripped(tmp_path: Path) -> None:
    """on* event attributes are stripped before the body is rendered."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/pages/Click-5.md",
                b'# Safe\n\n<p onclick="evil()">Click me.</p>\n')
    resp = _get(client, server, "item/CSCI-101/pages/Click-5.md")
    assert b"onclick" not in resp.data
    assert b"Click me." in resp.data


# ---------------------------------------------------------------------------
# AC-4  SVG and HTML files with <script> are downloaded, not shown
# ---------------------------------------------------------------------------

def test_svg_with_script_is_served_as_attachment(tmp_path: Path) -> None:
    """An SVG file containing <script> is served as attachment, never inline."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/files/evil-8.svg",
                b"<svg><script>alert(1)</script></svg>")
    resp = _get(client, server, "file/CSCI-101/files/evil-8.svg")
    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert "Content-Security-Policy" in resp.headers


def test_html_file_with_script_is_served_as_attachment(tmp_path: Path) -> None:
    """An HTML file containing <script> is served as attachment, never inline."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/files/evil-9.html",
                b"<html><script>alert(1)</script></html>")
    resp = _get(client, server, "file/CSCI-101/files/evil-9.html")
    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert "Content-Security-Policy" in resp.headers


def test_svg_content_is_not_rendered_inline(tmp_path: Path) -> None:
    """The SVG script payload must not appear in the browser as an inline response."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/files/tricky-10.svg",
                b"<svg><script>SENTINEL_EVIL</script></svg>")
    resp = _get(client, server, "file/CSCI-101/files/tricky-10.svg")
    # Content-Disposition must force a download; inline would let it run.
    disposition = resp.headers.get("Content-Disposition", "")
    assert disposition.startswith("attachment")


# ---------------------------------------------------------------------------
# AC-5  Requests without the right secret are refused
# ---------------------------------------------------------------------------

def test_request_with_no_secret_is_forbidden(tmp_path: Path) -> None:
    """GET / (no secret) → 403."""
    _, client = _make_server(tmp_path)
    assert client.get("/").status_code == 403


def test_request_with_wrong_secret_is_forbidden(tmp_path: Path) -> None:
    """GET /wrongsecret/ → 403."""
    _, client = _make_server(tmp_path)
    assert client.get("/wrongsecret/").status_code == 403


def test_request_with_almost_right_secret_is_forbidden(tmp_path: Path) -> None:
    """One character off the secret must still be refused."""
    server, client = _make_server(tmp_path)
    # Flip the last character of the real secret.
    wrong = server.secret[:-1] + ("a" if server.secret[-1] != "a" else "b")
    assert client.get(f"/{wrong}/").status_code == 403


def test_request_with_correct_secret_is_accepted(tmp_path: Path) -> None:
    """GET /<correct-secret>/ must not return 403."""
    server, client = _make_server(tmp_path)
    resp = client.get(f"/{server.secret}/")
    assert resp.status_code != 403


def test_secret_is_present_in_every_page_link(tmp_path: Path) -> None:
    """All href values on the course list page contain the secret, except the two links that leave
    the page and so must never carry it: the "Send feedback" email and the releases page."""
    server, client = _make_server(tmp_path)
    (server.storage_path / "CSCI-101").mkdir()
    resp = client.get(f"/{server.secret}/")
    body = resp.data.decode()
    # Every href that isn't an anchor (#) must contain the secret.
    import re
    hrefs = re.findall(r'href="([^"#][^"]*)"', body)
    feedback = html.escape(_feedback_link())
    assert hrefs.count(feedback) == 1 and server.secret not in feedback
    hrefs.remove(feedback)
    releases = "https://github.com/BradyZapf/CptS_322_BARD/releases"
    assert hrefs.count(releases) == 1
    hrefs.remove(releases)
    for href in hrefs:
        assert server.secret in href, (
            f"Link {href!r} does not contain the per-session secret"
        )


# ---------------------------------------------------------------------------
# AC-6  Write methods are refused
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method,call", [
    ("POST",   lambda c, url: c.post(url)),
    ("PUT",    lambda c, url: c.put(url)),
    ("DELETE", lambda c, url: c.delete(url)),
])
def test_write_method_is_refused(tmp_path: Path, method: str, call) -> None:
    """POST, PUT and DELETE must all be refused with 405."""
    server, client = _make_server(tmp_path)
    url = f"/{server.secret}/"
    resp = call(client, url)
    assert resp.status_code == 405, (
        f"{method} {url} returned {resp.status_code}, expected 405"
    )


def test_write_method_on_item_route_is_refused(tmp_path: Path) -> None:
    """POST to an item path is refused even when the file exists."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path,
                "CSCI-101/pages/Note-1.md",
                b"# Note\n\n<p>Content.</p>\n")
    resp = client.post(f"/{server.secret}/item/CSCI-101/pages/Note-1.md")
    assert resp.status_code == 405


def test_post_to_the_sync_action_without_the_csrf_token_is_refused(tmp_path: Path) -> None:
    """S3-10: the action route accepts POST, but never without the form's CSRF token."""
    server, client = _make_server(tmp_path)
    assert client.post(f"/{server.secret}/sync").status_code == 403
    assert client.post(f"/{server.secret}/sync", data={"csrf_token": "x"}).status_code == 403


# ---------------------------------------------------------------------------
# AC-7  The item body keeps only known-safe HTML (#123)
# Canvas HTML is saved as it comes. Before the page has buttons that change things, only
# formatting tags and a few attributes are kept, so nothing in a Canvas page can add a form,
# a button, a frame or a redirect next to them.
# ---------------------------------------------------------------------------

def _item_content(tmp_path: Path, body: str) -> str:
    """The <div class="content"> of the item page for a .md file holding `body`."""
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path, "CSCI-101/pages/Body-1.md",
                f"# Body\n\n{body}\n".encode())
    resp = _get(client, server, "item/CSCI-101/pages/Body-1.md")
    assert resp.status_code == 200
    page = resp.data.decode()
    start = page.index('<div class="content">') + len('<div class="content">')
    return page[start:page.rindex("</div>", start, page.index("</main>"))]


def test_ordinary_canvas_html_is_kept(tmp_path: Path) -> None:
    body = ('<h2>Week 3</h2><p>Read <strong>chapter 4</strong> and <em>skim</em> 5.</p>'
            '<ul><li>One</li><li>Two</li></ul>'
            '<table><tr><th scope="col">Day</th><td colspan="2">Lab</td></tr></table>'
            '<p><a href="https://example.edu/syllabus">Syllabus</a> '
            '<a href="mailto:ta@example.edu">Email the TA</a> '
            '<a href="../files/notes-3.pdf">Notes</a></p>'
            '<img src="../files/diagram-4.png" alt="A diagram" width="300"><br>'
            '<pre><code>x &lt; y &amp;&amp; y &gt; z</code></pre>')
    content = _item_content(tmp_path, body)
    for kept in ['<h2>Week 3</h2>', '<strong>chapter 4</strong>', '<em>skim</em>',
                 '<ul><li>One</li><li>Two</li></ul>',
                 '<th scope="col">Day</th><td colspan="2">Lab</td>',
                 '<a href="https://example.edu/syllabus">Syllabus</a>',
                 '<a href="mailto:ta@example.edu">Email the TA</a>',
                 '<a href="../files/notes-3.pdf">Notes</a>',
                 '<img src="../files/diagram-4.png" alt="A diagram" width="300">', '<br>',
                 '<pre><code>x &lt; y &amp;&amp; y &gt; z</code></pre>']:
        assert kept in content, kept


@pytest.mark.parametrize("body, gone, kept", [
    ('<form action="https://evil.example/x" method="post"><input name="q" value="1">'
     '<button formaction="/x" type="submit">Go</button><select><option>A</option></select>'
     '<textarea>typed</textarea></form>',
     ["<form", "<input", "<button", "<select", "<option", "<textarea", "formaction",
      "evil.example", "typed"], ["Go"]),
    ('<base href="https://evil.example/"><p>After base</p>',
     ["<base", "evil.example"], ["<p>After base</p>"]),
    ('<meta http-equiv="refresh" content="0;url=https://evil.example/"><p>Stay</p>',
     ["<meta", "refresh", "evil.example"], ["<p>Stay</p>"]),
    ('<link rel="stylesheet" href="/x.css"><style>body{display:none}</style><p>Styled</p>',
     ["<link", "<style", "display:none"], ["<p>Styled</p>"]),
    ('<iframe src="/somewhere">framed text</iframe><object data="x.swf">obj</object>'
     '<embed src="x.swf"><p>Next</p>',
     ["<iframe", "<object", "<embed", "framed text", "obj"], ["<p>Next</p>"]),
    ('<svg onload="evil()"><circle r="5"/><text>svg text</text></svg>'
     '<math><mi>x</mi></math><p>Plain</p>',
     ["<svg", "<circle", "onload", "svg text", "<math", "<mi"], ["<p>Plain</p>"]),
    ('<template><p>hidden</p></template><noscript>ns</noscript><p>Shown</p>',
     ["<template", "hidden", "<noscript", "ns<"], ["<p>Shown</p>"]),
    ('<p id="module-1" class="btn" style="color:red" data-x="1" onmouseover="evil()" '
     'title="Tip">Attrs</p>',
     ["id=", "class=", "style=", "data-x", "onmouseover"], ['<p title="Tip">Attrs</p>']),
    ('<custom-widget>widget words</custom-widget><blink>old</blink>',
     ["<custom-widget", "<blink"], ["widget words", "old"]),
])
def test_unsafe_html_is_removed(tmp_path: Path, body: str, gone: list[str],
                                kept: list[str]) -> None:
    content = _item_content(tmp_path, body)
    for text in gone:
        assert text not in content, text
    for text in kept:
        assert text in content, text


@pytest.mark.parametrize("link", [
    "javascript:evil()", "JaVaScRiPt:evil()", " javascript:evil()", "java\tscript:evil()",
    "&#106;avascript:evil()", "jav&#x09;ascript:evil()", "vbscript:evil()",
    "data:text/html;base64,PHNjcmlwdD4=", "file:///etc/passwd",
])
def test_a_link_or_image_with_an_unsafe_address_loses_the_address(tmp_path: Path,
                                                                  link: str) -> None:
    content = _item_content(tmp_path, f'<a href="{link}">Click</a><img src="{link}" alt="Pic">')
    assert "<a>Click</a>" in content
    assert '<img alt="Pic">' in content
    assert "evil" not in content and "data:" not in content and "file:" not in content


def test_stray_end_tags_cannot_close_the_page_around_the_body(tmp_path: Path) -> None:
    server, client = _make_server(tmp_path)
    _write_file(server.storage_path, "CSCI-101/pages/Break-1.md",
                b"# Break\n\n</p></div></div></main></body><p>after</p>\n")
    page = _get(client, server, "item/CSCI-101/pages/Break-1.md").data.decode()
    assert page.count("</main>") == 1 and page.count("</body>") == 1
    content = page[page.index('<div class="content">'):page.index("</main>")]
    assert content.count("</div>") == 1  # only the page's own end of the content box
    assert "<p>after</p>" in content


def test_tags_left_open_in_the_body_are_closed_inside_it(tmp_path: Path) -> None:
    content = _item_content(tmp_path, "<div><p><strong>open<em>still")
    assert "<div><p><strong>open<em>still</em></strong></p></div>" in content


@pytest.mark.parametrize("body", ["<", "<p <a href='x'", "<a href=\"unterminated",
                                  "<!-- never closed", "<![CDATA[x]]>", "&#xD800; &bogus;"])
def test_broken_html_does_not_crash_the_item_page(tmp_path: Path, body: str) -> None:
    content = _item_content(tmp_path, body)
    assert "<a href=\"unterminated" not in content


def test_text_that_looks_like_markup_is_shown_escaped(tmp_path: Path) -> None:
    content = _item_content(tmp_path, "<p>Write &lt;form&gt; and &lt;script&gt; as text.</p>")
    assert "<p>Write &lt;form&gt; and &lt;script&gt; as text.</p>" in content


def test_the_policy_also_limits_forms_base_and_framing(tmp_path: Path) -> None:
    # default-src does not cover these three, so they are set on every response.
    server, client = _make_server(tmp_path)
    policy = _get(client, server, "").headers["Content-Security-Policy"]
    directives = {d.strip() for d in policy.split(";")}
    assert {"default-src 'self'", "form-action 'self'", "base-uri 'none'",
            "frame-ancestors 'none'"} <= directives
