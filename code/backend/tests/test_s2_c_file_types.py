"""S2-10, S2-11 for the types beyond PDF and Word: PowerPoint, Excel, HTML, notebooks, plain text
and code get a .md text copy and are searchable, without OCR. Types that are not read are listed as
information. Every file here is built in the test.
Spec: specs/features/S2-C-file-work/
"""

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from canvas_getter import file_text, setup
from canvas_getter.ai_connector import AiConnector
from canvas_getter.coverage_report import build_coverage, render
from canvas_getter.models import CourseFile, FileStatus
from canvas_getter.search_index import SearchIndex
from canvas_getter.semantic import split_item
from canvas_getter.sync import SyncCoursework
from fakes import FakeCanvas, word_file

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = f'xmlns:a="{A}" xmlns:r="{R}" xmlns:p="{P}"'


@pytest.fixture
def fc():
    with FakeCanvas() as canvas:
        yield canvas


def zipped(parts: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def rels(*targets: tuple[str, str, str]) -> str:
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="{i}" Type="{R}/{kind}" Target="{target}"/>'
                      for i, kind, target in targets) + "</Relationships>")


def box(text: str, holder: str = "") -> str:
    ph = f'<p:ph type="{holder}"/>' if holder else ""
    return (f"<p:sp><p:nvSpPr><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}"
            "</a:t></a:r></a:p></p:txBody></p:sp>")


def picture(rid: str, width: int, height: int) -> str:
    return (f'<p:pic><p:blipFill><a:blip r:embed="{rid}"/></p:blipFill><p:spPr><a:xfrm>'
            f'<a:ext cx="{width}" cy="{height}"/></a:xfrm></p:spPr></p:pic>')


def slide_xml(shapes: str) -> str:
    return f"<p:sld {NS}><p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>"


def deck(*slides: str, notes: dict[int, str] | None = None, images: dict[int, str] | None = None,
         extra: dict[str, str] | None = None) -> bytes:
    """A .pptx whose slides are given in presentation order. The file names run backwards, so
    reading by name would get the order wrong."""
    total = len(slides)
    parts: dict[str, str | bytes] = {}
    listed, links = "", []
    for number, shapes in enumerate(slides, start=1):
        name = f"slide{total - number + 1}.xml"
        listed += f'<p:sldId id="{255 + number}" r:id="rId{number}"/>'
        links.append((f"rId{number}", "slide", f"slides/{name}"))
        parts[f"ppt/slides/{name}"] = slide_xml(shapes)
        own = []
        if notes and number in notes:
            own.append(("rId90", "notesSlide", f"../notesSlides/notes{number}.xml"))
            parts[f"ppt/notesSlides/notes{number}.xml"] = (
                f"<p:notes {NS}><p:cSld><p:spTree>{box(notes[number], 'body')}"
                f"{box('7', 'sldNum')}</p:spTree></p:cSld></p:notes>")
        if images and number in images:
            own.append(("rId91", "image", f"/ppt/media/{images[number]}"))
            parts[f"ppt/media/{images[number]}"] = b"\x89PNG fake " + images[number].encode()
        if own:
            parts[f"ppt/slides/_rels/{name}.rels"] = rels(*own)
    parts["ppt/presentation.xml"] = (
        f'<p:presentation {NS}><p:sldIdLst>{listed}</p:sldIdLst>'
        '<p:sldSz cx="1000" cy="1000"/></p:presentation>')
    parts["ppt/_rels/presentation.xml.rels"] = rels(*links)
    return zipped({**parts, **(extra or {})})


def workbook(sheets: dict[str, str], shared: list[str]) -> bytes:
    parts: dict[str, str | bytes] = {}
    listed, links = "", [("rIdS", "sharedStrings", "sharedStrings.xml")]
    for number, (name, rows) in enumerate(sheets.items(), start=1):
        listed += f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>'
        links.append((f"rId{number}", "worksheet", f"worksheets/sheet{number}.xml"))
        parts[f"xl/worksheets/sheet{number}.xml"] = (
            f'<worksheet xmlns="{S}"><sheetData>{rows}</sheetData></worksheet>')
    parts["xl/workbook.xml"] = (f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>{listed}'
                                "</sheets></workbook>")
    parts["xl/_rels/workbook.xml.rels"] = rels(*links)
    parts["xl/sharedStrings.xml"] = f'<sst xmlns="{S}">' + "".join(
        f"<si><t>{s}</t></si>" for s in shared) + "</sst>"
    return zipped(parts)


def saved(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def read(tmp_path: Path, name: str, data: bytes) -> tuple[str | None, str]:
    return file_text.read_text(saved(tmp_path, name, data))


# ---------------------------------------------------------------- PowerPoint


def test_slides_are_read_in_presentation_order_with_groups_tables_and_notes(tmp_path):
    table = ("<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>"
             "<a:tc><a:txBody><a:p><a:r><a:t>Week</a:t></a:r></a:p></a:txBody></a:tc>"
             "<a:tc><a:txBody><a:p><a:r><a:t>Topic</a:t></a:r></a:p></a:txBody></a:tc>"
             "</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>")
    group = f"<p:grpSp><p:grpSp>{box('Deep inside a group')}</p:grpSp></p:grpSp>"
    data = deck(box("Opening") + box("3", "sldNum") + box("May 1", "dt"), group + table,
                notes={2: "Say this aloud"})

    text, reason = read(tmp_path, "talk.pptx", data)

    assert reason == ""
    assert text == ("[slide 1]\nOpening\n\n[slide 2]\nDeep inside a group\nWeek | Topic\n"
                    "Notes:\nSay this aloud")


def test_smartart_text_is_read_from_its_data_part(tmp_path):
    frame = ('<p:graphicFrame><a:graphic><a:graphicData><d:relIds xmlns:d="urn:dgm" r:dm="rId5"/>'
             "</a:graphicData></a:graphic></p:graphicFrame>")
    data = deck(frame, extra={
        "ppt/slides/_rels/slide1.xml.rels": rels(("rId5", "diagramData", "../diagrams/data1.xml")),
        "ppt/diagrams/data1.xml": f"<a:dataModel {NS}><a:p><a:r><a:t>Plan then build</a:t>"
                                  "</a:r></a:p></a:dataModel>"})

    assert "Plan then build" in read(tmp_path, "art.pptx", data)[0]


def test_an_empty_deck_and_a_picture_only_deck_say_why(tmp_path):
    assert read(tmp_path, "none.pptx", deck()) == (None, file_text.NO_SLIDES_REASON)
    pictures = deck(picture("rId91", 900, 900), images={1: "page.png"})
    assert read(tmp_path, "scan.pptx", pictures) == (None, file_text.PICTURES_REASON)
    assert "pictures" in file_text.PICTURES_REASON
    assert read(tmp_path, "blank.pptx", deck("")) == (None, file_text.NO_TEXT_REASON)


def test_pictures_are_listed_per_slide_with_share_and_words_and_can_be_read(tmp_path):
    data = deck(box("Three real words"),
                f"{box('one')}<p:grpSp><p:grpSpPr><a:xfrm><a:ext cx='500' cy='500'/>"
                f"<a:chExt cx='1000' cy='1000'/></a:xfrm></p:grpSpPr>"
                f"{picture('rId91', 1000, 1000)}</p:grpSp>",
                images={2: "chart.png"})
    path = saved(tmp_path, "p.pptx", data)

    (found,) = file_text.pptx_pictures(path)

    assert (found.slide, found.member, found.words) == (2, "ppt/media/chart.png", 1)
    assert found.share == pytest.approx(0.25)
    assert file_text.read_picture(path, found.member) == b"\x89PNG fake chart.png"
    assert file_text.read_picture(path, "ppt/media/missing.png") is None
    assert file_text.read_picture(path, "../etc/passwd") is None
    assert file_text.pptx_pictures(saved(tmp_path, "bad.pptx", b"junk")) == []


def test_word_pictures_are_listed_and_the_word_text_is_read_as_before(tmp_path):
    body = (f'<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:a="{A}" xmlns:wp="urn:wp"><w:body>'
            "<w:p><w:r><w:t>Two words</w:t></w:r></w:p><w:p><w:r><w:drawing><wp:inline>"
            '<wp:extent cx="3175000" cy="3175000"/><a:blip r:embed="rId1"/></wp:inline>'
            '</w:drawing></w:r></w:p><w:sectPr><w:pgSz w:w="10000" w:h="10000"/></w:sectPr>'
            "</w:body></w:document>")
    path = saved(tmp_path, "w.docx", zipped({
        "word/document.xml": body, "word/media/a.png": b"png",
        "word/_rels/document.xml.rels": rels(("rId1", "image", "media/a.png"))}))

    (found,) = file_text.docx_pictures(path)

    assert (found.slide, found.member, found.words) == (0, "word/media/a.png", 2)
    assert found.share == pytest.approx(0.25)
    assert file_text.read_picture(path, found.member) == b"png"
    f = CourseFile(item_id=1, title="r.docx", course_code="FAKE-101")
    assert f.extract_text(saved(tmp_path, "r.docx", word_file("Still python-docx")))
    assert "Still python-docx" in f.text


# ---------------------------------------------------------------- Excel, HTML, notebooks, text


def test_a_workbook_gives_each_sheet_its_name_and_cell_values(tmp_path):
    rows = ('<row><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>inline</t></is></c>'
            '</row><row><c r="A2"><f>1+1</f><v>2</v></c><c r="B2" t="b"><v>1</v></c></row>')
    data = workbook({"Grades": rows, "Empty": ""}, ["Student name"])

    text, reason = read(tmp_path, "g.xlsx", data)

    assert (text, reason) == ("[sheet Grades]\nStudent name | inline\n2 | TRUE\n[sheet Empty]", "")


def test_a_long_sheet_is_cut_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(file_text, "MAX_ROWS", 3)
    rows = "".join(f"<row><c><v>{n}</v></c></row>" for n in range(10))

    text, _ = read(tmp_path, "long.xlsx", workbook({"Data": rows}, []))

    assert text.splitlines()[:4] == ["[sheet Data]", "0", "1", "2"]
    assert "only the first 3 rows" in text and "\n3\n" not in text


def test_html_gives_only_visible_text(tmp_path):
    page = (b"<html><head><title>tab</title><style>p{color:red}</style></head><body>"
            b"<h1>Lab one</h1><script>alert('secret')</script><p>Measure &amp; report</p></body>")

    assert read(tmp_path, "lab.html", page) == ("Lab one\nMeasure & report", "")


def test_a_notebook_gives_its_markdown_code_and_text_outputs_but_no_images(tmp_path):
    book = {"cells": [
        {"cell_type": "markdown", "source": ["# Sorting\n", "Notes"]},
        {"cell_type": "code", "source": "print(total)", "outputs": [
            {"output_type": "stream", "text": ["42\n"]},
            {"output_type": "display_data", "data": {"image/png": "iVBORw0KGgoAAAA",
                                                     "text/plain": "<Figure>"}}]}]}

    text, _ = read(tmp_path, "n.ipynb", json.dumps(book).encode())

    assert text == "# Sorting\nNotes\nprint(total)\n42\n<Figure>"


@pytest.mark.parametrize("data", [
    "café £5\r\nsecond".encode(), "café £5\r\nsecond".encode("utf-8-sig"),
    "café £5\r\nsecond".encode("utf-16"), "café £5\r\nsecond".encode("cp1252")])
def test_text_and_code_are_decoded_whatever_the_encoding(tmp_path, data):
    assert read(tmp_path, "notes.txt", data) == ("café £5\nsecond", "")


def test_binary_and_empty_text_files_are_refused(tmp_path):
    assert read(tmp_path, "a.c", b"MZ\x00\x01\x02") == (None, file_text.BINARY_REASON)
    assert read(tmp_path, "b.py", bytes(range(1, 9)) * 50) == (None, file_text.BINARY_REASON)
    assert read(tmp_path, "c.txt", b"  \n") == (None, file_text.NO_TEXT_REASON)


def test_a_long_text_file_is_cut_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(file_text, "MAX_PLAIN_BYTES", 11)
    text, reason = read(tmp_path, "big.log", "é".encode() * 40)  # the cut splits a character
    assert reason == "" and text == f"ééééé\n{file_text.CUT_NOTE}"


# ---------------------------------------------------------------- files from the internet


@pytest.mark.parametrize("name, data", [
    ("a.pptx", b"PK\x03\x04 cut off"), ("a.xlsx", zipped({"xl/workbook.xml": "<workbook>"})),
    ("a.ipynb", b'{"cells": [')])
def test_a_damaged_file_gives_a_reason_not_a_crash(tmp_path, name, data):
    assert read(tmp_path, name, data) == (None, file_text.DAMAGED_REASON)


def test_a_password_protected_office_file_says_it_is_locked(tmp_path):
    data = b"\xd0\xcf\x11\xe0" + b"\0" * 100 + "EncryptedPackage".encode("utf-16-le")
    assert read(tmp_path, "locked.pptx", data) == (None, file_text.LOCKED_REASON)
    assert read(tmp_path, "locked.xlsx", data) == (None, file_text.LOCKED_REASON)


def test_a_zip_bomb_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(file_text, "MAX_MEMBER_BYTES", 10_000)
    bomb = deck(box("x" * 100_000))
    assert len(bomb) < 5_000
    assert read(tmp_path, "bomb.pptx", bomb) == (None, file_text.TOO_BIG_REASON)
    monkeypatch.setattr(file_text, "MAX_MEMBERS", 2)
    assert read(tmp_path, "many.pptx", deck(box("a"))) == (None, file_text.TOO_BIG_REASON)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_xml_with_entities_is_refused(tmp_path, encoding):
    attack = (f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE p [<!ENTITY a "aaaaaaaaaa">'
              '<!ENTITY b "&a;&a;&a;&a;">]><p>&b;</p>').encode(encoding)
    data = deck(box("fine"), extra={"ppt/presentation.xml": attack})

    assert read(tmp_path, "evil.pptx", data) == (None, file_text.UNSAFE_REASON)


def test_reading_never_writes_zip_members_to_disk(tmp_path):
    data = deck(box("hello"), extra={"../outside.txt": "nope"})
    folder = tmp_path / "in"
    folder.mkdir()

    read(folder, "s.pptx", data)

    assert sorted(p.name for p in tmp_path.rglob("*")) == ["in", "s.pptx"]


@pytest.mark.parametrize("name", ["a.doc", "a.ppt", "a.xls", "a.zip", "a.mp4", "a.mp3", "a.exe"])
def test_types_that_are_not_read_have_a_plain_reason(tmp_path, name):
    assert file_text.unread_reason(name)
    f = CourseFile(item_id=1, title=name, course_code="FAKE-101")
    assert f.extract_text(saved(tmp_path, name, b"data")) is False
    assert f.status is None and not (tmp_path / f"{name}.md").exists()


# ---------------------------------------------------------------- sync, search, connector


def files_in(archive: Path) -> Path:
    return archive / "FAKE-101" / "files"


def one(archive: Path, pattern: str) -> Path:
    (found,) = files_in(archive).glob(pattern)
    return found


def test_sync_makes_each_type_searchable_and_search_names_the_slide_and_sheet(fc, archive):
    c = fc.course(1)
    rows = '<row><c t="inlineStr"><is><t>zanzibar total</t></is></c></row>'
    c.file("talk.pptx", deck(box("intro " * 30), box("filler " * 30), box("the quokka lives here")))
    c.file("g.xlsx", workbook({"Marks": rows}, []))
    c.file("main.c", b"#include <stdio.h>\nint aardvark(void);\n")
    c.file("notes.md", b"# My own notes\nplatypus\n")

    fc.sync(archive)

    index = SearchIndex(archive / "index.db")
    (slide,) = index.search("quokka")
    assert slide.snippet.startswith("[slide 3] ")
    (sheet,) = index.search("zanzibar")
    assert sheet.snippet.startswith("[sheet Marks] ")
    assert index.search("aardvark") and index.search("platypus")
    original = one(archive, "notes-*[0-9].md")  # a student's own .md is never overwritten
    assert original.read_bytes() == b"# My own notes\nplatypus\n"
    assert original.with_name(original.name + ".md").is_file()
    connector = AiConnector(archive)
    listed = {f["name"]: f["status"] for f in connector.list_files()}
    assert original.name in listed and set(listed.values()) == {"saved"} and len(listed) == 4
    talk = one(archive, "talk-*.pptx")
    assert "quokka" in connector.read_document(talk.relative_to(archive).as_posix())


def test_files_an_older_version_saved_get_their_text_once_without_a_download(
        fc, archive, monkeypatch):
    c = fc.course(1)
    c.file("talk.pptx", deck(box("quokka")))
    c.file("broken.xlsx", b"not a workbook")
    fc.sync(archive)
    copy = one(archive, "talk-*.pptx.md")
    copy.unlink()  # as an older version left it: the original, no copy, nothing remembered
    db = sqlite3.connect(archive / "index.db")  # an index.db from before has no such table
    db.execute("drop table text_unread")
    db.close()
    fc.requests.clear()

    report = fc.sync(archive)

    assert copy.is_file() and SearchIndex(archive / "index.db").search("quokka")
    assert not [p for _, p in fc.requests if p.endswith("/download")]
    assert file_text.DAMAGED_REASON in [reason for _, reason in report.missed]

    def never(path):
        raise AssertionError(f"read {path} again")

    monkeypatch.setattr(file_text, "read_text", never)
    again = fc.sync(archive)  # nothing changed: nothing is opened, the reason is still reported
    assert [reason for _, reason in again.missed] == [file_text.DAMAGED_REASON]


def test_a_stored_past_course_also_gets_its_text_once(fc, archive):
    fc.course(1)
    past = fc.course(2, term="2025 Fall", active=False)
    past.file("old.txt", b"quokka from last year")
    choices = setup.SyncChoices(past_terms=True)
    SyncCoursework(fc.connection(), archive, choices=choices).sync()
    (copy,) = archive.glob("FAKE-202/files/old-*.txt.md")
    copy.unlink()
    assert past.course_id in setup.stored_courses(archive)  # never visited again

    report = SyncCoursework(fc.connection(), archive, choices=choices).sync()

    assert past.course_id not in [c.course_id for c in report.courses]
    assert copy.read_text(encoding="utf-8") == "quokka from last year"


def test_a_picture_only_deck_in_a_sync_is_unreadable_and_says_pictures(fc, archive):
    fc.course(1).file("scan.pptx", deck(picture("rId91", 900, 900), images={1: "a.png"}))

    report = fc.sync(archive)

    assert [reason for _, reason in report.missed] == [file_text.PICTURES_REASON]
    assert report.courses[0].items[0].status is FileStatus.UNREADABLE


def test_coverage_and_the_sync_report_list_unread_types_as_information(fc, archive, tmp_path):
    c = fc.course(1)
    c.file("a.zip", b"PK zip")
    c.file("b.zip", b"PK zip 2")
    c.file("old.ppt", b"old deck")
    c.file("photo.png", b"png")

    report = fc.sync(archive)

    assert report.missed == []
    cov = build_coverage(report.courses, report.missed, report.sync_date)
    assert cov.problems == []
    assert [(kind, len(files)) for kind, _, files in cov.unread] == [(".ppt", 1), (".zip", 2)]
    text = render(cov)
    assert "nothing is wrong" in text and ".zip: zip and other packed files" in text
    assert "photo" not in text.split("nothing is wrong")[1]
    assert "Saved but not searched: 2 .zip" in report.summarize()


def test_the_web_pages_list_unread_types_and_show_a_text_copy_as_written(fc, archive):
    from canvas_getter.web.server import WebServer
    c = fc.course(1)
    c.file("a.zip", b"PK zip")
    c.file("main.c", b"#include <stdio.h>\n# not a title\n")
    fc.sync(archive)
    server = WebServer(archive)
    client = server.app.test_client()

    coverage = client.get(f"/{server.secret}/coverage").get_data(as_text=True)
    copy = one(archive, "main-*.c.md").relative_to(archive).as_posix()
    page = client.get(f"/{server.secret}/item/{copy}").get_data(as_text=True)

    assert "Files search does not look inside" in coverage and "zip and other packed" in coverage
    assert "<pre>#include &lt;stdio.h&gt;\n# not a title\n</pre>" in page
    assert "<h1>main-" in page


def test_a_plain_text_file_with_no_text_copy_is_still_read_by_the_connector(archive):
    """An archive from before this version, not synced since: the original is the text."""
    path = archive / "FAKE-101" / "files" / "notes-5.txt"
    path.parent.mkdir(parents=True)
    path.write_text("quokka", encoding="utf-8")

    assert AiConnector(archive).read_document("FAKE-101/files/notes-5.txt") == "quokka"


def test_a_huge_sheet_is_cut_not_refused_and_still_refuses_entities(tmp_path, monkeypatch):
    monkeypatch.setattr(file_text, "MAX_ROWS", 2)
    monkeypatch.setattr(file_text, "MAX_MEMBER_BYTES", 2_000)
    rows = "".join(f"<row><c><v>{n}</v></c></row>" for n in range(20_000))

    text, reason = read(tmp_path, "huge.xlsx", workbook({"Data": rows}, []))

    assert reason == "" and "only the first 2 rows" in text
    attack = '<!DOCTYPE w [<!ENTITY a "aaaa">]><worksheet/>'
    parts = zipfile.ZipFile(io.BytesIO(workbook({"Data": ""}, [])))
    evil = {n: parts.read(n) for n in parts.namelist()} | {"xl/worksheets/sheet1.xml": attack}
    assert read(tmp_path, "evil.xlsx", zipped(evil)) == (None, file_text.UNSAFE_REASON)


def test_a_notebook_or_page_bigger_than_a_text_file_is_still_read(tmp_path, monkeypatch):
    monkeypatch.setattr(file_text, "MAX_PLAIN_BYTES", 100)
    book = {"cells": [{"source": "quokka", "outputs": [{"data": {"image/png": "A" * 5_000}}]}]}
    assert read(tmp_path, "n.ipynb", json.dumps(book).encode()) == ("quokka", "")
    monkeypatch.setattr(file_text, "MAX_DOCUMENT_BYTES", 40)
    text, _ = read(tmp_path, "p.html", b"<p>first</p>" + b"<p>more words</p>" * 20)
    assert text.startswith("first") and text.endswith(file_text.CUT_NOTE)


def test_a_file_that_could_not_be_opened_is_tried_again(fc, archive, monkeypatch):
    fc.course(1).file("g.txt", b"quokka")
    real = file_text._decode

    def busy(*_):
        raise PermissionError("open in another program")

    monkeypatch.setattr(file_text, "_decode", busy)
    report = fc.sync(archive)
    assert [why for _, why in report.missed] == [file_text.NOT_OPENED_REASON]

    monkeypatch.setattr(file_text, "_decode", real)
    assert fc.sync(archive).missed == []
    assert SearchIndex(archive / "index.db").search("quokka")


def test_an_unreadable_file_in_a_stored_past_course_is_not_called_unsaved(fc, archive):
    fc.course(1)
    fc.course(2, term="2025 Fall", active=False).file("bad.xlsx", b"not a workbook")
    choices = setup.SyncChoices(past_terms=True)
    SyncCoursework(fc.connection(), archive, choices=choices).sync()
    db = sqlite3.connect(archive / "index.db")
    db.execute("drop table text_unread")
    db.close()

    assert SyncCoursework(fc.connection(), archive, choices=choices).sync().missed == []


def test_search_shows_code_as_written_and_pages_are_still_read_by_the_connector(fc, archive):
    from canvas_getter.web.server import WebServer
    c = fc.course(1)
    c.file("main.c", b"#include <stdio.h>\nint aardvark;\n")
    c.page("Welcome", "<p>Hello platypus</p>")
    fc.sync(archive)
    server = WebServer(archive)

    found = server.app.test_client().get(f"/{server.secret}/search?q=aardvark")

    assert "&lt;stdio.h&gt;" in found.get_data(as_text=True)
    (page,) = archive.glob("FAKE-101/pages/*.md")
    assert "platypus" in AiConnector(archive).read_document(page.relative_to(archive).as_posix())
    chunks = split_item("FAKE-101/CourseFile/1", "FAKE-101", "main.c",
                        "FAKE-101/files/main-1.c", "#include <stdio.h>")
    assert "<stdio.h>" in chunks[0].text
