"""The text of files that are not PDF or Word: PowerPoint, Excel, HTML, notebooks, plain text
and code (S2-10). Standard library only, no OCR.

Every file here came from the internet, so: zip members are read into memory with a size limit and
never written to disk, XML with a DTD (so with entities) is refused, the text is capped, and a
damaged or locked file gives a plain reason, never an error.

read_text() returns (text, "") or (None, reason). pptx_pictures(), docx_pictures() and
read_picture() list and read embedded pictures, for reading them with OCR later.
"""

from __future__ import annotations

import codecs
import json
import posixpath
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

SLIDE_SUFFIXES = (".pptx", ".pptm", ".ppsx")
SHEET_SUFFIXES = (".xlsx", ".xlsm")
HTML_SUFFIXES = (".html", ".htm")
NOTEBOOK_SUFFIXES = (".ipynb",)
PLAIN_SUFFIXES = tuple(
    ".txt .md .csv .tsv .log .c .h .cc .cpp .cxx .hpp .hh .cs .java .kt .js .jsx .ts .tsx .py .rb "
    ".go .rs .swift .php .pl .lua .sql .r .m .sh .bash .ps1 .bat .asm .s .v .sv .vhd .hs .ml .mli "
    ".rkt .scm .lisp .clj .scala .json .xml .yaml .yml .toml .ini .cfg .css .tex .bib .rst".split())
# Every type read here. PDF, Word and images are read in models.py.
TEXT_SUFFIXES = (SLIDE_SUFFIXES + SHEET_SUFFIXES + HTML_SUFFIXES + NOTEBOOK_SUFFIXES
                 + PLAIN_SUFFIXES)
_READ_ELSEWHERE = (".pdf", ".docx", ".png", ".jpg", ".jpeg")

LOCKED_REASON = "locked with a password Canvas Getter does not have"  # same words as for a PDF
DAMAGED_REASON = "damaged file: could not be read"
NO_TEXT_REASON = "no text found"
PICTURES_REASON = "no text found: its slides are pictures"
NO_SLIDES_REASON = "no text found: the presentation has no slides"
BINARY_REASON = "not a text file, so it was not read"
UNSAFE_REASON = "not read: it holds XML that is not safe to open"
TOO_BIG_REASON = "too big to read safely"
# Not remembered: the file may be fine (open in another program, or memory ran short).
NOT_OPENED_REASON = "could not be opened just now; the next sync tries again"

_OLD_OFFICE = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}
_PACKED = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".jar")
_MEDIA = (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac", ".mp4", ".m4v", ".mov", ".avi",
          ".mkv", ".webm", ".wmv")

MAX_MEMBERS = 10_000  # files inside one zip
MAX_MEMBER_BYTES = 30_000_000  # one unpacked part
MAX_UNPACKED_BYTES = 150_000_000  # all the parts read from one file
MAX_PLAIN_BYTES = 4_000_000  # read from one text or code file
# HTML and notebooks are mostly pictures written as text, which are left out.
MAX_DOCUMENT_BYTES = 30_000_000
MAX_CHARS = 2_000_000  # text kept from one file
MAX_ROWS = 5_000  # per sheet
MAX_ROW_PARTS = 100_000  # XML elements in one row (Excel stops at 16,384 cells)
CUT_NOTE = "(cut: the rest of this file was too long to search)"


class _Unreadable(Exception):
    """The message is the reason shown to the user."""


def unread_reason(name: str) -> str:
    """Why a file of this type is never read, in plain words, or "" if its type is read."""
    suffix = Path(name).suffix.lower()
    if suffix in TEXT_SUFFIXES or suffix in _READ_ELSEWHERE:
        return ""
    if suffix in _OLD_OFFICE:
        return f"the old Office format is not read (the newer {_OLD_OFFICE[suffix]} is)"
    if suffix in _PACKED:
        return "zip and other packed files are not opened"
    if suffix in _MEDIA:
        return "audio and video are not read"
    return "this type of file is not read"


def is_read_here(local_path: str) -> bool:
    """True for a saved course file (not a Canvas page's .md) whose text this module reads."""
    parts = local_path.split("/")
    return (len(parts) > 2 and parts[-2] in ("files", "submissions")
            and local_path.lower().endswith(TEXT_SUFFIXES))


def read_text(path: Path) -> tuple[str | None, str]:
    """(the file's text, "") or (None, why it could not be read)."""
    suffix = path.suffix.lower()
    try:
        if suffix in SLIDE_SUFFIXES:
            text = _slides_text(path)
        elif suffix in SHEET_SUFFIXES:
            text = _sheets_text(path)
        elif suffix in HTML_SUFFIXES:
            source, cut = _decode(path, MAX_DOCUMENT_BYTES)
            text = _html_text(source)
            text = f"{text}\n{CUT_NOTE}" if cut and text.strip() else text
        elif suffix in NOTEBOOK_SUFFIXES:
            text = _notebook_text(path)
        elif suffix in PLAIN_SUFFIXES:
            text, cut = _decode(path, MAX_PLAIN_BYTES)
            text = f"{text}\n{CUT_NOTE}" if cut and text.strip() else text
        else:
            return None, unread_reason(path.name) or "this type of file is not read"
    except _Unreadable as e:
        return None, str(e)
    except (OSError, MemoryError):
        return None, NOT_OPENED_REASON
    except Exception:  # anything a broken file can raise
        return None, DAMAGED_REASON
    if len(text) > MAX_CHARS:
        text = f"{text[:MAX_CHARS]}\n{CUT_NOTE}"
    # One kind of line end (the text copy is read back that way), no NUL, nothing UTF-8 refuses.
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "")
    text = text.encode("utf-8", "replace").decode("utf-8")
    return (text, "") if text.strip() else (None, NO_TEXT_REASON)


# ---- plain text, HTML, notebooks ----


def _decode(path: Path, limit: int) -> tuple[str, bool]:
    """UTF-8, then UTF-16 with a byte order mark, then cp1252. (text, True if it was cut)."""
    with path.open("rb") as f:
        data = f.read(limit + 1)
    cut = len(data) > limit
    data = data[:limit]
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        # an incremental decoder keeps a character the cut split in half
        return codecs.getincrementaldecoder("utf-16")().decode(data, not cut), cut
    if b"\0" in data:
        raise _Unreadable(BINARY_REASON)
    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, not cut)
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise _Unreadable(BINARY_REASON) from None
    head = text[:8192]
    if sum(c < " " and c not in "\t\n\r\f\x1b" for c in head) > len(head) // 20:
        raise _Unreadable(BINARY_REASON)
    return text, cut


class _Visible(HTMLParser):
    _HIDDEN = ("script", "style", "template", "noscript", "title")
    _BLOCKS = ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "pre")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._HIDDEN:
            self.hidden += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _html_text(source: str) -> str:
    parser = _Visible()
    parser.feed(source)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _joined(value: object) -> str:
    """A notebook's text is one string or a list of lines."""
    if isinstance(value, list):
        return "".join(v for v in value if isinstance(v, str))
    return value if isinstance(value, str) else ""


def _notebook_text(path: Path) -> str:
    source, cut = _decode(path, MAX_DOCUMENT_BYTES)
    if cut:  # half a JSON document cannot be read
        raise _Unreadable(TOO_BIG_REASON)
    book = json.loads(source)
    # the oldest format keeps its cells in worksheets
    cells = book.get("cells") or [c for w in book.get("worksheets", []) for c in w.get("cells", [])]
    out: list[str] = []
    for cell in cells:
        out.append(_joined(cell.get("source", cell.get("input"))))
        for output in cell.get("outputs", []):
            data = output.get("data") or {}
            out.append(_joined(output.get("text")) or _joined(data.get("text/plain")))
            if output.get("ename"):
                out.append(f"{output['ename']}: {output.get('evalue', '')}")
    return "\n".join(piece.rstrip("\n") for piece in out if piece.strip())


# ---- zip and XML, shared by PowerPoint, Excel and Word ----


class _Package:
    """An Office file: parts are read into memory, within the limits, and never written out."""

    def __init__(self, path: Path):
        try:
            self.zip = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise _Unreadable(_not_a_zip_reason(path)) from None
        if len(self.zip.infolist()) > MAX_MEMBERS:
            self.zip.close()
            raise _Unreadable(TOO_BIG_REASON)
        self.names = set(self.zip.namelist())
        self.unpacked = 0

    def __enter__(self) -> _Package:
        return self

    def __exit__(self, *_: object) -> None:
        self.zip.close()

    def read(self, name: str) -> bytes:
        if self.zip.getinfo(name).flag_bits & 0x1:
            raise _Unreadable(LOCKED_REASON)
        with self.zip.open(name) as f:  # the declared size can lie, so count what comes out
            data = f.read(MAX_MEMBER_BYTES + 1)
        self.unpacked += len(data)
        if len(data) > MAX_MEMBER_BYTES or self.unpacked > MAX_UNPACKED_BYTES:
            raise _Unreadable(TOO_BIG_REASON)
        return data

    def xml(self, name: str) -> ElementTree.Element:
        data = self.read(name)
        check = expat.ParserCreate()
        check.StartDoctypeDeclHandler = _refuse_dtd
        check.Parse(data, True)
        return ElementTree.fromstring(data)

    def rows(self, name: str) -> Iterator[ElementTree.Element]:
        """The rows of a sheet one at a time, so a huge sheet is cut and not held in memory."""
        if self.zip.getinfo(name).flag_bits & 0x1:
            raise _Unreadable(LOCKED_REASON)
        check = expat.ParserCreate()
        check.StartDoctypeDeclHandler = _refuse_dtd
        parser = ElementTree.XMLPullParser(("start", "end"))
        open_elements: list[ElementTree.Element] = []
        in_row, parts = False, 0
        with self.zip.open(name) as f:
            while chunk := f.read(65_536):
                self.unpacked += len(chunk)
                if self.unpacked > MAX_UNPACKED_BYTES:
                    raise _Unreadable(TOO_BIG_REASON)
                check.Parse(chunk, False)
                parser.feed(chunk)
                for event, element in parser.read_events():
                    row = _name(element) == "row"
                    if event == "start":
                        open_elements.append(element)
                        in_row = in_row or row
                        parts = 0 if row else parts + 1
                        if in_row and parts > MAX_ROW_PARTS:
                            raise _Unreadable(TOO_BIG_REASON)
                        continue
                    open_elements.pop()
                    if row:
                        yield element
                        in_row = False
                    if not in_row and open_elements:  # done with it: let the memory go
                        open_elements[-1].remove(element)
        check.Parse(b"", True)
        parser.close()

    def rels(self, part: str) -> dict[str, tuple[str, str]]:
        """relationship id -> (type's last word, the part it points at)."""
        folder, name = posixpath.split(part)
        rels = posixpath.join(folder, "_rels", name + ".rels")
        out: dict[str, tuple[str, str]] = {}
        if rels not in self.names:
            return out
        for r in self.xml(rels):
            target = r.get("Target", "")
            if r.get("TargetMode") != "External":
                target = (target.lstrip("/") if target.startswith("/")
                          else posixpath.normpath(posixpath.join(folder, target)))
                out[r.get("Id", "")] = (r.get("Type", "").rsplit("/", 1)[-1], target)
        return out


def _refuse_dtd(*_: object) -> None:
    raise _Unreadable(UNSAFE_REASON)


def _not_a_zip_reason(path: Path) -> str:
    """A password-protected Office file is not a zip but the old container format."""
    with path.open("rb") as f:
        data = f.read(MAX_UNPACKED_BYTES)
    if data.startswith(b"\xd0\xcf\x11\xe0") and "EncryptedPackage".encode("utf-16-le") in data:
        return LOCKED_REASON
    return DAMAGED_REASON


def _name(element: ElementTree.Element) -> str:
    """The tag without its namespace (the "strict" file formats use other namespaces)."""
    return element.tag.rsplit("}", 1)[-1]


def _attr(element: ElementTree.Element, name: str) -> str:
    """A relationship attribute such as r:id, whatever its namespace."""
    for key, value in element.attrib.items():
        if key.startswith("{") and key.endswith("}" + name) and "relationships" in key:
            return value
    return ""


def _find(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    return next((e for e in element.iter() if _name(e) == name), None)


def _walk(element: ElementTree.Element, stop: tuple[str, ...]):
    """Elements in document order. Those named in `stop` are yielded but not entered. Of an
    AlternateContent only the first choice is read, so nothing is counted twice."""
    todo = list(reversed(element))
    while todo:
        child = todo.pop()
        kind = _name(child)
        if kind == "Fallback":
            continue
        yield child
        if kind not in stop:
            todo.extend(reversed(child))


def _paragraphs(element: ElementTree.Element) -> list[str]:
    lines = []
    for paragraph in (e for e in element.iter() if _name(e) == "p"):
        pieces = []
        for e in paragraph.iter():
            if _name(e) == "t":
                pieces.append(e.text or "")
            elif _name(e) in ("br", "tab"):
                pieces.append(" ")
        if line := "".join(pieces).strip():
            lines.append(line)
    return lines


# ---- PowerPoint ----


def _slide_parts(package: _Package) -> list[str]:
    """The slides in presentation order, which the file names need not follow."""
    rels = package.rels("ppt/presentation.xml")
    listed = [e for e in package.xml("ppt/presentation.xml").iter() if _name(e) == "sldId"]
    return [rels[_attr(e, "id")][1] for e in listed]


def _placeholder(shape: ElementTree.Element) -> ElementTree.Element | None:
    holder = _find(shape, "nvPr")
    return None if holder is None else _find(holder, "ph")


_SHAPES = ("sp", "graphicFrame", "pic")


def _shape_lines(package: _Package, part: str, skip: tuple[str, ...]) -> list[str]:
    """The text on one slide or notes page, without the placeholders in `skip`."""
    rels = package.rels(part)
    lines: list[str] = []
    for shape in _walk(package.xml(part), stop=_SHAPES):
        kind = _name(shape)
        if kind == "sp":
            holder = _placeholder(shape)
            if holder is None or holder.get("type", "") not in skip:
                lines += _paragraphs(shape)
        elif kind == "graphicFrame":
            for e in shape.iter():
                if _name(e) == "tr":  # one table row per line
                    cells = [" ".join(_paragraphs(c)) for c in e if _name(c) == "tc"]
                    if any(cells):
                        lines.append(" | ".join(cells))
                elif _name(e) == "relIds":  # SmartArt keeps its text in a data part
                    data = rels.get(_attr(e, "dm"), ("", ""))[1]
                    if data in package.names:
                        lines += _paragraphs(package.xml(data))
    return lines


def _slide(package: _Package, part: str) -> tuple[list[str], list[str]]:
    """(the slide's text, its speaker notes)."""
    notes: list[str] = []
    for kind, target in package.rels(part).values():
        if kind == "notesSlide" and target in package.names:
            notes = _shape_lines(package, target, ("sldImg", "sldNum", "dt", "hdr", "ftr"))
    return _shape_lines(package, part, ("sldNum", "dt")), notes


def _slides_text(path: Path) -> str:
    with _Package(path) as package:
        parts = _slide_parts(package)
        if not parts:
            raise _Unreadable(NO_SLIDES_REASON)
        out: list[str] = []
        total, words = 0, False
        for number, part in enumerate(parts, start=1):
            lines, notes = _slide(package, part)
            words = words or bool(lines or notes)
            block = [f"[slide {number}]", *lines, *(["Notes:", *notes] if notes else [])]
            out.append("\n".join(block))
            total += len(out[-1])
            if total > MAX_CHARS:
                break
        if not words:
            pictured = any(kind == "image" for part in parts
                           for kind, _ in package.rels(part).values())
            raise _Unreadable(PICTURES_REASON if pictured else NO_TEXT_REASON)
    return "\n\n".join(out)


# ---- Excel ----


def _cell_value(cell: ElementTree.Element, shared: list[str]) -> str:
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return "".join(e.text or "" for e in _walk(cell, stop=("rPh",)) if _name(e) == "t")
    value = next((e.text or "" for e in cell if _name(e) == "v"), "")  # a formula's cached result
    if kind == "s" and value:
        return shared[int(value)]
    if kind == "b" and value:
        return "TRUE" if value == "1" else "FALSE"
    return value


def _sheets_text(path: Path) -> str:
    with _Package(path) as package:
        rels = package.rels("xl/workbook.xml")
        shared: list[str] = []
        for kind, target in rels.values():
            if kind == "sharedStrings" and target in package.names:
                shared = ["".join(e.text or "" for e in _walk(item, stop=("rPh",))
                                  if _name(e) == "t")
                          for item in package.xml(target) if _name(item) == "si"]
        out: list[str] = []
        total, values = 0, False
        for sheet in (e for e in package.xml("xl/workbook.xml").iter() if _name(e) == "sheet"):
            target = rels[_attr(sheet, "id")][1]
            out.append(f"[sheet {sheet.get('name', '')}]")
            rows = 0
            for row in package.rows(target):
                cells = []
                for cell in row:
                    value = " ".join(_cell_value(cell, shared).split())
                    if value:
                        cells.append(value)
                        total += len(value) + 3
                        if total > MAX_CHARS:  # one long string can be in thousands of cells
                            break
                if not cells:
                    continue
                if rows == MAX_ROWS:
                    out.append(f"(cut: only the first {MAX_ROWS} rows of this sheet can be "
                               "searched)")
                    break
                out.append(" | ".join(cells))
                rows += 1
                values = True
                if total > MAX_CHARS:
                    break
            if total > MAX_CHARS:
                out.append(CUT_NOTE)
                break
        if not values:
            raise _Unreadable(NO_TEXT_REASON)
    return "\n".join(out)


# ---- embedded pictures ----


@dataclass(frozen=True)
class Picture:
    slide: int  # 1-based; 0 in a Word file
    member: str  # the picture's name inside the file, for read_picture()
    share: float  # how much of the slide or page it covers, 0 to 1
    words: int  # words of real text on that slide (in a Word file: in the whole document)


def _size(element: ElementTree.Element | None) -> tuple[float, float]:
    """The width and height of the first size box in `element`."""
    if element is not None:
        for e in element.iter():
            if _name(e) in ("ext", "extent") and e.get("cx") and e.get("cy"):
                return float(e.get("cx", 0)), float(e.get("cy", 0))
    return 0.0, 0.0


def _layout_size(package: _Package, part: str, holder: ElementTree.Element) -> tuple[float, float]:
    """A picture in a placeholder often has no size of its own: it takes the layout's."""
    for kind, target in package.rels(part).values():
        if kind == "slideLayout" and target in package.names:
            for shape in package.xml(target).iter():
                if _name(shape) == "sp":
                    other = _placeholder(shape)
                    if other is not None and other.get("idx") == holder.get("idx"):
                        return _size(shape)
    return 0.0, 0.0


def _share(width: float, height: float, page: tuple[float, float]) -> float:
    area = page[0] * page[1]
    return min(1.0, width * height / area) if area else 0.0


def _on_slide(package: _Package, part: str, page: tuple[float, float]):
    """(picture's part, share) for each picture on a slide, its background included."""
    rels = package.rels(part)
    root = package.xml(part)

    def target(element: ElementTree.Element) -> str:
        blip = _find(element, "blip")
        found = "" if blip is None else rels.get(_attr(blip, "embed"), ("", ""))[1]
        return found if found in package.names else ""

    background = _find(root, "bg")
    if background is not None and target(background):
        yield target(background), 1.0
    todo = [(child, 1.0, 1.0) for child in reversed(root)]
    while todo:
        shape, sx, sy = todo.pop()
        kind = _name(shape)
        if kind in ("Fallback", "bg"):
            continue
        if kind == "grpSp":  # a group scales what is inside it
            properties = next((e for e in shape if _name(e) == "grpSpPr"), None)
            outer = _size(properties)
            inner = None if properties is None else _find(properties, "chExt")
            if inner is not None and float(inner.get("cx", 0)) and float(inner.get("cy", 0)):
                sx *= outer[0] / float(inner.get("cx", 1))
                sy *= outer[1] / float(inner.get("cy", 1))
        if kind in ("pic", "sp"):
            if found := target(shape):
                properties = next((e for e in shape if _name(e) == "spPr"), None)
                width, height = _size(properties)
                if not width and (holder := _placeholder(shape)) is not None:
                    width, height = _layout_size(package, part, holder)
                yield found, _share(width * sx, height * sy, page)
            continue
        todo.extend((child, sx, sy) for child in reversed(shape))


def pptx_pictures(path: Path) -> list[Picture]:
    """Every embedded picture, slide by slide in presentation order. [] if the file cannot be
    read."""
    try:
        with _Package(path) as package:
            size = _find(package.xml("ppt/presentation.xml"), "sldSz")
            page = (0.0, 0.0) if size is None else (float(size.get("cx", 0)),
                                                    float(size.get("cy", 0)))
            found: list[Picture] = []
            for number, part in enumerate(_slide_parts(package), start=1):
                lines, _notes = _slide(package, part)
                words = sum(len(line.split()) for line in lines)
                found += [Picture(number, member, share, words)
                          for member, share in _on_slide(package, part, page)]
            return found
    except Exception:
        return []


def docx_pictures(path: Path) -> list[Picture]:
    """Every picture in a Word file's body, in order. [] if the file cannot be read."""
    try:
        with _Package(path) as package:
            part = "word/document.xml"
            root = package.xml(part)
            rels = package.rels(part)
            paper = _find(root, "pgSz")
            page = (0.0, 0.0)
            if paper is not None:  # in twentieths of a point; pictures are in EMU (635 each)
                sizes = {key.rsplit("}", 1)[-1]: value for key, value in paper.attrib.items()}
                page = (float(sizes.get("w", 0)) * 635, float(sizes.get("h", 0)) * 635)
            words = sum(len(line.split()) for line in _paragraphs(root))
            found: list[Picture] = []
            for drawing in _walk(root, stop=("drawing",)):
                if _name(drawing) != "drawing":
                    continue
                blip = _find(drawing, "blip")
                member = "" if blip is None else rels.get(_attr(blip, "embed"), ("", ""))[1]
                if member in package.names:
                    found.append(Picture(0, member, _share(*_size(drawing), page), words))
            return found
    except Exception:
        return []


def read_picture(path: Path, member: str) -> bytes | None:
    """The bytes of one picture named by pptx_pictures() or docx_pictures(), or None."""
    if not re.match(r"(ppt|word)/", member):
        return None
    try:
        with _Package(path) as package:
            return package.read(member)
    except Exception:
        return None
