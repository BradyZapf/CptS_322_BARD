"""S3-11: saved scans are a gray note, not a wall of red; web messages name no terminal commands."""

from __future__ import annotations

import pytest

from canvas_getter import cli, ocr, semantic
from canvas_getter.models import (
    OCR_HEADER,
    OCR_NO_TEXT_REASON,
    PLAIN_SCAN_REASON,
    SCANNED_REASON,
    CourseFile,
    FileStatus,
)
from canvas_getter.search_index import WEB_MEANING_OFF, SearchIndex
from canvas_getter.sync import SyncCoursework
from canvas_getter.web.server import WebServer
from fakes import FakeCanvas, mixed_pdf, scanned_pdf


def _archive(tmp_path, scans=2, broken=True):
    files = tmp_path / "FAKE-101" / "files"
    files.mkdir(parents=True)
    for n in range(scans):
        (files / f"scan-{n + 1}.pdf").write_bytes(scanned_pdf())
    if broken:
        (files / "broken-9.pdf").write_bytes(b"not a pdf")
    return files


def _get(archive, path):
    server = WebServer(archive)
    return server.app.test_client().get(f"/{server.secret}/{path}").data.decode()


def _partly(archive, files):
    path = files / "mixed-5.pdf"
    path.write_bytes(mixed_pdf("Typed page about photosynthesis"))
    path.with_name(path.name + ".md").write_text("Typed page about photosynthesis", encoding="utf-8")
    SearchIndex(archive / "index.db").record_pages_not_read(
        "FAKE-101/files/mixed-5.pdf", path.stat().st_mtime, "1 of 2 pages not read: x")
    return path


@pytest.mark.parametrize("scans, line", [
    (1, "1 file is a scan. You can open it, but search can't look inside."),
    (2, "2 files are scans. You can open them, but search can't look inside."),
])
def test_scans_are_one_gray_line_and_a_small_tag_and_only_broken_files_are_red(tmp_path, scans, line):
    _archive(tmp_path, scans)
    body = _get(tmp_path, "course/FAKE-101")
    assert body.count(line) == 1
    assert body.count('<span class="tag">scan</span>') == scans
    assert SCANNED_REASON not in body
    assert body.count('class="tag status"') == 1 and body.count("damaged file") == 1


def test_a_partly_scanned_file_gets_its_own_gray_tag_until_ocr_reads_it(tmp_path):
    path = _partly(tmp_path, _archive(tmp_path, scans=0, broken=False))
    body = _get(tmp_path, "course/FAKE-101")
    assert '<span class="tag">partly scanned</span>' in body
    assert 'class="tag status"' not in body and "are scans" not in body
    path.with_name(path.name + ".md").write_text(f"{OCR_HEADER}\n\nAll read.", encoding="utf-8")
    assert "partly scanned" not in _get(tmp_path, "course/FAKE-101")


def test_coverage_groups_scans_in_a_closed_box_apart_from_broken_files(tmp_path):
    files = _archive(tmp_path)
    _partly(tmp_path, files)
    body = _get(tmp_path, "coverage")
    broken, scans = body.split("<h2>Scans</h2>")
    assert "broken-9.pdf" in broken and "scan-1.pdf" not in broken.split("Not readable or not saved")[1]
    assert '<details class="scans">' in scans and "FAKE-101: 3 scanned files" in scans
    assert "scan-1.pdf" in scans and "mixed-5.pdf" in scans and "broken-9" not in scans
    assert SCANNED_REASON not in body


@pytest.mark.parametrize("use_ocr, frozen", [(False, False), (True, True), (False, True)])
def test_where_ocr_cannot_run_a_scan_does_not_say_to_turn_it_on(tmp_path, monkeypatch, use_ocr, frozen):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: False)
    if frozen:
        monkeypatch.setattr(cli.sys, "frozen", True, raising=False)
    path = tmp_path / "scan.pdf"
    path.write_bytes(scanned_pdf())
    f = CourseFile(item_id=1, title="scan.pdf", course_code="FAKE-101")
    f.extract_text(path, cli.sync_ocr(use_ocr))
    assert (f.status, f.status_reason) == (FileStatus.UNREADABLE, PLAIN_SCAN_REASON)


def test_where_ocr_can_run_the_reason_still_says_how_to_turn_it_on(monkeypatch):
    monkeypatch.setattr(ocr, "_extra_installed", lambda: True)
    assert cli.sync_ocr(False).hint == ocr.OCR_OFF_HINT


def test_a_partly_scanned_file_without_ocr_says_so_plainly(tmp_path):
    path = tmp_path / "mixed.pdf"
    path.write_bytes(mixed_pdf("Typed page about photosynthesis"))
    f = CourseFile(item_id=1, title="mixed.pdf", course_code="FAKE-101")
    f.extract_text(path, ocr.MissingOcr(""))
    assert f.status_reason == ("1 of 2 pages not read: those pages are scans. You can open the file, "
                               "but search cannot look inside them.")


def test_the_search_page_shows_no_commands_or_raw_errors(tmp_path, monkeypatch):
    raw = "Search by meaning failed on that search: onnx said no, run  canvas-getter sync"
    monkeypatch.setattr(SearchIndex, "meaning_off_reason", lambda self: raw)
    body = _get(tmp_path, "search?q=exam")
    assert WEB_MEANING_OFF in body
    assert "canvas-getter" not in body and "onnx" not in body


@pytest.mark.parametrize("hint", [semantic.INSTALL_HINT, semantic.DOWNLOAD_HINT])
def test_the_meaning_hints_the_web_shows_name_no_commands(hint):
    assert "canvas-getter" not in hint and "pip " not in hint


def test_a_real_sync_marks_a_mixed_pdf_partly_scanned_until_ocr_finds_the_rest_blank(tmp_path):
    archive = tmp_path / "Canvas Getter"
    archive.mkdir(mode=0o700)
    with FakeCanvas() as fc:
        fc.course(1).file("mixed.pdf", mixed_pdf("Typed page about photosynthesis"))
        SyncCoursework(fc.connection(), archive, ocr=ocr.MissingOcr("")).sync()
    assert '<span class="tag">partly scanned</span>' in _get(archive, "course/FAKE-101")
    (path,) = (archive / "FAKE-101" / "files").glob("mixed*.pdf")
    rel = path.relative_to(archive).as_posix()
    SearchIndex(archive / "index.db").record_ocr_tried(rel, path.stat().st_mtime, OCR_NO_TEXT_REASON)
    assert "partly scanned" not in _get(archive, "course/FAKE-101")
