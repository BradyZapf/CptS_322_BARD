"""S2-15 (#45): the guide file README-for-AI.md at the archive root, for the user's own AI tool.

Each test runs a real sync through the real CanvasConnection against FakeCanvas (S2-16), so the
token is really in play and the call in sync.py is really exercised: remove it and these fail.
"""

import os

from canvas_getter import ai_guide
from canvas_getter.ai_connector import AiConnector
from canvas_getter.models import OCR_HEADER, FileStatus
from canvas_getter.search_index import SearchIndex
from canvas_getter.sync import SyncCoursework
from canvas_getter.web.archive import course_folders
from fakes import TOKEN, FakeCanvas, text_pdf

GUIDE = ai_guide.GUIDE_NAME

# Made-up coursework with words that appear nowhere in the guide's own text.
SECRET_TITLE = "Zymurgy Lab Quokka"
SECRET_BODY = "Xylophone marmalade thermocline paradigm"
SECRET_FILE_TEXT = "Kumquat isotope lighthouse"


def _sync(archive):
    with FakeCanvas() as fc:
        c = fc.course(1)
        c.page(SECRET_TITLE, f"<p>{SECRET_BODY}</p>")
        c.file("notes.pdf", text_pdf(SECRET_FILE_TEXT))
        c.assignment(SECRET_TITLE + " assignment")
        return fc.sync(archive)


def _guide(archive) -> str:
    return (archive / GUIDE).read_text(encoding="utf-8")


def test_the_guide_is_at_the_archive_root_after_a_sync(archive):
    _sync(archive)
    assert (archive / GUIDE).is_file()
    assert GUIDE == "README-for-AI.md"


def test_no_guide_when_canvas_rejects_the_token(archive):
    with FakeCanvas() as fc:
        fc.course(1).page("Welcome")
        SyncCoursework(fc.connection(token="wrong-token"), archive).sync()
    assert not (archive / GUIDE).exists()


def test_the_guide_holds_no_token_and_no_coursework(archive):
    _sync(archive)
    # the sync really saved the coursework, so its absence from the guide means something
    saved = "\n".join(p.read_text(encoding="utf-8", errors="ignore")
                      for p in archive.rglob("*.md") if p.name != GUIDE)
    assert SECRET_BODY in saved and SECRET_FILE_TEXT in saved
    text = _guide(archive)
    assert TOKEN not in text
    for words in (SECRET_TITLE, SECRET_BODY, SECRET_FILE_TEXT, "FAKE-101", "Fake Course 1"):
        assert words not in text, words


def test_every_file_status_is_named_and_explained(archive):
    _sync(archive)
    text = _guide(archive)
    # a new FileStatus with no explanation fails here
    assert set(ai_guide.STATUS_MEANINGS) == set(FileStatus)
    for status in FileStatus:
        assert f"`{status.value}`" in text, status
        assert ai_guide.STATUS_MEANINGS[status] in text
    # and the guide names no status FileStatus does not have
    assert len(ai_guide.STATUS_MEANINGS) == len(list(FileStatus))


def test_the_guide_explains_layout_naming_and_search(archive):
    _sync(archive)
    text = _guide(archive)
    for words in ("<course code>/", "assignments/", "pages/", "announcements/", "discussions/",
                  "files/", "submissions/", "modules/", "index.db", "-<id>", ".pdf.md",
                  f"{ai_guide.CLI} search", "--exact", "--meaning"):
        assert words in text, words
    # the text-copy example matches what the sync really wrote (a name, its id, then .md)
    saved = sorted(p.name for p in (archive / "FAKE-101" / "files").iterdir())
    assert len(saved) == 2 and saved[1] == saved[0] + ".md"
    assert "slides-102.pdf` ->\n   `slides-102.pdf.md`" in text


def test_the_guide_says_ocr_text_may_have_mistakes_and_pdfs_can_be_partly_read(archive):
    _sync(archive)
    text = _guide(archive)
    assert OCR_HEADER in text
    assert "partly read" in text and "pages not read" in text


def test_the_guide_says_the_coverage_report_is_not_in_the_folder(archive):
    _sync(archive)
    text = _guide(archive)
    assert "not saved in this folder" in text
    assert "n/a" in text  # every coverage state is named, including "not recorded yet"
    # the first_seen example uses the real key: course code, item type (class name), id
    assert "/Assignment/" in text and "/CourseFile/" in text


def test_the_guide_explains_modules_first_seen_earlier_copies_and_coverage(archive):
    _sync(archive)
    text = _guide(archive)
    assert "modules/" in text and "(File 123)" in text and "by id" in text
    assert "first seen" in text.lower() and "first_seen" in text
    assert "(earlier <date>)" in text
    assert "coverage report" in text.lower()
    assert "Blocked is normal" in text
    assert "does not mean the course has no files" in text


def test_the_guide_says_how_the_archive_got_there(archive):
    _sync(archive)
    text = _guide(archive).lower()
    for words in ("read-only", "own canvas", "text copy", "ocr", "search index",
                  "search by meaning"):
        assert words in text, words


def test_the_guide_names_every_connector_tool_and_how_to_connect(archive):
    _sync(archive)
    text = _guide(archive)
    assert ai_guide.MCP_COMMAND in text and '"command"' in text
    served = set(AiConnector(archive)._dispatch_table())
    # every served tool is named, and no tool is named that the connector does not serve
    assert set(ai_guide.CONNECTOR_TOOLS) == served
    for tool in served:
        assert f"`{tool}`" in text, tool
    assert f"which {ai_guide.MCP_COMMAND}" in text  # a venv install needs the full path


def test_the_guide_says_what_is_shared_honestly(archive):
    _sync(archive)
    text = _guide(archive)
    assert "nothing leaves" not in text.lower()
    assert "provider" in text and "only network requests" in text


def test_the_guide_says_how_to_set_it_up_yourself(archive):
    _sync(archive)
    text = _guide(archive)
    for command in ("connect", "setup", "sync", "schedule"):
        assert f"{ai_guide.CLI} {command}" in text, command
    assert ai_guide.WEB_COMMAND in text
    assert ai_guide.PROJECT_URL in text  # where the install steps are


def test_the_product_name_comes_from_one_constant(monkeypatch):
    monkeypatch.setattr(ai_guide, "PRODUCT_NAME", "Some Other Name")
    text = ai_guide.guide_text()
    assert "Some Other Name" in text
    # CANVAS_GETTER_HOME, ~/Canvas Getter and the repo URL are the folder setting, default folder and repo name
    rest = text.replace("CANVAS_GETTER_HOME", "").replace("~/Canvas Getter", "").replace(ai_guide.PROJECT_URL, "")
    assert "Canvas Getter" not in rest


def test_an_unchanged_guide_is_not_rewritten(archive):
    _sync(archive)
    path = archive / GUIDE
    os.utime(path, (1_000_000_000, 1_000_000_000))
    _sync(archive)
    assert path.stat().st_mtime == 1_000_000_000


def test_a_changed_guide_is_put_back(archive):
    _sync(archive)
    path = archive / GUIDE
    path.write_text("someone edited this", encoding="utf-8")
    _sync(archive)
    assert _guide(archive) == ai_guide.guide_text()


def test_write_guide_says_whether_it_wrote(archive):
    assert ai_guide.write_guide(archive) is True
    assert ai_guide.write_guide(archive) is False
    assert not list(archive.glob("*.tmp"))


def test_a_failed_write_keeps_the_old_guide_and_leaves_no_temp_file(archive, monkeypatch):
    path = archive / GUIDE
    path.write_text("old guide", encoding="utf-8")

    def broken_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(ai_guide.os, "replace", broken_replace)
    try:
        ai_guide.write_guide(archive)
    except OSError:
        pass
    assert path.read_text(encoding="utf-8") == "old guide"
    assert [p.name for p in archive.iterdir()] == [GUIDE]


def test_the_guide_is_not_a_course_or_a_search_result(archive):
    _sync(archive)
    assert course_folders(archive) == ["FAKE-101"]
    assert [c["code"] for c in AiConnector(archive).list_courses()] == ["FAKE-101"]
    for words in ("connector", "status", "archive"):
        for hit in SearchIndex(archive / "index.db").search(words, mode="exact"):
            assert hit.item.local_path != GUIDE


def test_a_guide_that_cannot_be_written_does_not_undo_the_sync(archive, monkeypatch):
    from canvas_getter import sync as sync_module

    def broken(archive_dir):
        raise OSError("read-only folder")

    monkeypatch.setattr(sync_module, "write_guide", broken)
    lines: list[str] = []
    with FakeCanvas() as fc:
        fc.course(1).page(SECRET_TITLE, f"<p>{SECRET_BODY}</p>")
        report = SyncCoursework(fc.connection(), archive, progress=lines.append).sync()
    assert report.entries  # the coursework is saved and reported as usual
    assert not (archive / GUIDE).exists()
    assert any(f"Could not write {GUIDE}: read-only folder" in line
               and "Your coursework is saved" in line for line in lines)


def test_user_facing_docs_do_not_promise_that_nothing_leaves_the_computer():
    # mission rule 2: the app only talks to the user's Canvas (and model downloads), but what an
    # AI reads goes to that AI's provider, so "nothing leaves" would be untrue (AGENTS.md says so)
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    pages = [root / "README.md", root / "GETTING_STARTED.md",
             *(root / "code/backend/src/canvas_getter/web/templates").glob("*.html")]
    for page in pages:
        text = " ".join(page.read_text(encoding="utf-8").lower().split())
        for claim in ("nothing leaves", "everything stays on", "never leaves your"):
            assert claim not in text, (page.name, claim)
