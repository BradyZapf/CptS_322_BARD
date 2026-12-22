"""SearchIndex: fast search over the archive (FR-06, FR-11, NFR-04).

SearchIndex 1 <>-- 0..* CourseItem (aggregation): the index points at items but does not own
them. Deleting the index (index.db) never deletes coursework; it can always be rebuilt from
the .md files.

Keyword search uses SQLite FTS5. It is built into Python's sqlite3, so nothing to install.
Search by meaning (S3-13) uses the VectorIndex in the same index.db when the optional model is
installed; search() merges the two. Without the model, search is keyword only, as before.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .file_text import SHEET_SUFFIXES, SLIDE_SUFFIXES
from .models import Announcement, CourseItem, Page, Passage
from .semantic import Embedder, MeaningHit, VectorIndex, load_embedder

# body is column 3: snippet() below picks its passage from that column.
SCHEMA = ("create virtual table if not exists docs using fts5("
          "key UNINDEXED, course, title, body, item_id UNINDEXED, path UNINDEXED)")
# One row per item Canvas Getter has ever saved. Kept apart from docs, because add_item deletes and
# re-inserts a docs row on every sync, and first_seen must survive that.
FIRST_SEEN_SCHEMA = "create table if not exists first_seen (key text primary key, seen_at text not null)"
# S3-12. Files OCR could not read, by archive path and file time, so an unchanged file is not
# OCR'd again on every sync. A changed file has a new time, so it gets one new try.
OCR_TRIED_SCHEMA = ("create table if not exists ocr_tried "
                    "(path text primary key, mtime real not null, reason text not null)")
# S3-12. PDFs saved with some pages not read (scans with no OCR, or OCR failed), so a sync where
# they are unchanged re-opens only these, not every saved PDF (NFR-03, #110).
PAGES_NOT_READ_SCHEMA = ("create table if not exists pages_not_read "
                         "(path text primary key, mtime real not null, reason text not null)")
# S2-10. Files whose text could not be read, so an unchanged one is not opened again (NFR-03).
TEXT_UNREAD_SCHEMA = ("create table if not exists text_unread "
                      "(path text primary key, mtime real not null, reason text not null)")
# #136: PDFs, slide decks and Word files the page picker has been over, so it is done once.
OCR_PICKED_SCHEMA = ("create table if not exists ocr_picked "
                     "(path text primary key, mtime real not null, reason text not null)")
# S3-14: one row per past-term course that has been fully stored once. A finished course will
# not change again, so after its one-time download sync records it here and skips it on later
# runs, and setup shows its stored size instead of scanning Canvas again (#114). Only a course
# whose download had no transient failure is recorded ("fully stored"). `parts` is the content
# parts that download covered, so turning a part on later downloads the course once more. Kept
# in the archive's index.db, the store Canvas Getter already uses for its own per-item state.
DONE_COURSES_SCHEMA = ("create table if not exists done_courses (course_id integer primary key, "
                       "done_at text not null, file_count integer not null default 0, "
                       "total_bytes integer not null default 0, parts text not null default '')")
# #148: past-term courses whose grades were saved. A table of its own, so an index.db made before
# it still reads as before. A done course without a row gets its grades once more.
DONE_GRADES_SCHEMA = ("create table if not exists done_grades "
                      "(course_id integer primary key, version integer not null)")
# Columns added after the first version of done_courses, for an index.db made by that version.
_DONE_COURSES_ADDED = {"file_count": "integer not null default 0",
                       "total_bytes": "integer not null default 0",
                       "parts": "text not null default ''"}


# The web page's one line when search by meaning is off, whatever the reason: meaning_off_reason()
# can name terminal commands and raw errors, which are for the command line only.
WEB_MEANING_OFF = ("Showing exact-word matches only. Run a sync from the Sync page to also "
                   "search by meaning.")


@dataclass(frozen=True)
class DoneCourse:
    """S3-14. A past-term course that is fully stored: what its one-time download saved."""

    course_id: int
    file_count: int = 0
    total_bytes: int = 0
    parts: frozenset[str] = frozenset()


def _ensure_done_courses(db: sqlite3.Connection) -> None:
    db.execute(DONE_COURSES_SCHEMA)
    have = {row[1] for row in db.execute("pragma table_info(done_courses)")}
    for column, kind in _DONE_COURSES_ADDED.items():
        if column not in have:
            db.execute(f"alter table done_courses add column {column} {kind}")


def _done_rows(db: sqlite3.Connection) -> dict[int, DoneCourse]:
    rows = db.execute("select course_id, file_count, total_bytes, parts from done_courses")
    return {course_id: DoneCourse(course_id, file_count, total_bytes,
                                  frozenset(part for part in parts.split(",") if part))
            for course_id, file_count, total_bytes, parts in rows}


def read_done_courses(index_path: str | os.PathLike) -> dict[int, DoneCourse]:
    """S3-14 (#114). The fully stored past-term courses in the index.db at `index_path`, read
    without creating or changing anything: setup calls this before the first sync, when there
    may be no archive yet. A missing or unreadable index.db, or one from before S3-14, has none."""
    path = Path(index_path)
    if not path.is_file():
        return {}
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        return _done_rows(db)
    except sqlite3.Error:  # no done_courses table yet, or columns from the first version only
        return {}
    finally:
        db.close()


def item_key(item: CourseItem) -> str:
    """The kind is part of the key: an assignment and a page can share an id."""
    return f"{item.course_code}/{type(item).__name__}/{item.item_id}"


# Around each matched word in a raw snippet, to find where in the file the match is.
_HIT = "\x02"
_PLACE = re.compile(r"^\[(?:slide \d+|sheet [^\n]*)\]$", re.M)


def _placed(raw: str, body: str, path: str) -> str:
    """The snippet on one line, led by "[slide 12]" or "[sheet Grades]" for slides and sheets."""
    text = raw.replace(_HIT, "")
    snippet = " ".join(text.split())
    if not path.lower().endswith(SLIDE_SUFFIXES + SHEET_SUFFIXES):
        return snippet
    lead = 3 if raw.startswith("...") else 0
    at = body.find(text[lead:].removesuffix("..."))
    hit = raw.find(_HIT)
    if at < 0 or hit < 0:
        return snippet
    places = _PLACE.findall(body[:at + hit - lead])
    if not places or snippet.removeprefix("...").startswith(places[-1]):
        return snippet
    return f"{places[-1]} {snippet}"


def quote_query(query: str) -> str:
    """Quote every word, so FTS5 reads AND / OR / NOT / - as plain words, not operators."""
    return " ".join('"' + word.replace('"', '""') + '"' for word in query.split())


# S3-13d. How search() ranks: "hybrid" merges keyword and meaning, "exact" is keyword only (the
# search before S3-13), "meaning" is meaning only.
MODES = ("hybrid", "exact", "meaning")
MATCH_EXACT = "exact words"
MATCH_MEANING = "similar meaning"
MATCH_BOTH = "exact words + meaning"
RRF_K = 60  # reciprocal rank fusion: the usual constant; it needs no tuning per archive
CANDIDATES = 50  # how many results of each kind the fusion looks at
SNIPPET_CHARS = 300
_NOT_LOADED = object()


def _rrf(rank: int) -> float:
    """Reciprocal rank fusion: rank 1 is worth 1/61, rank 2 1/62, ... Summed over both lists."""
    return 1.0 / (RRF_K + rank)


def _short(text: str, limit: int = SNIPPET_CHARS) -> str:
    """A real passage, shortened at a word: the snippet of a match by meaning."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "..."


class SearchIndex:
    def __init__(self, index_path: str | os.PathLike, embedder: Embedder | None | object = _NOT_LOADED):
        """`embedder` is for tests (a fake) and callers that already loaded one. Left out, the
        real model is loaded on the first search by meaning, if it is installed."""
        self.index_path = Path(index_path)
        self._embedder = embedder
        self._embedder_reason = ""
        self._batch_db: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.index_path)
        db.execute(SCHEMA)
        db.execute(FIRST_SEEN_SCHEMA)
        db.execute(OCR_TRIED_SCHEMA)
        db.execute(PAGES_NOT_READ_SCHEMA)
        db.execute(TEXT_UNREAD_SCHEMA)
        db.execute(OCR_PICKED_SCHEMA)
        _ensure_done_courses(db)
        db.execute(DONE_GRADES_SCHEMA)
        return db

    def ocr_tried_reason(self, path: str, mtime: float) -> str:
        """S3-12. Why OCR failed on the file at archive path `path` with this file time, or ""
        if it was never tried (or the file has changed since)."""
        return self._file_note("ocr_tried", path, mtime)

    def record_ocr_tried(self, path: str, mtime: float, reason: str) -> None:
        """S3-12. Remember that OCR failed on this file, and why."""
        self._note_file("ocr_tried", path, mtime, reason)

    def pages_not_read_reason(self, path: str, mtime: float) -> str:
        """S3-12. The "N of M pages not read" reason the file at `path` was last saved with, or
        "" if every page was read (or the file has changed since)."""
        return self._file_note("pages_not_read", path, mtime)

    def record_pages_not_read(self, path: str, mtime: float, reason: str) -> None:
        """S3-12. Remember that this PDF was saved with some pages not read, so an unchanged
        sync re-checks only these PDFs, not every saved one (NFR-03)."""
        self._note_file("pages_not_read", path, mtime, reason)

    def text_unread_reason(self, path: str, mtime: float) -> str:
        """S2-10. Why the text of the file at `path` could not be read, or "" if it was never
        found unreadable (or the file has changed since)."""
        return self._file_note("text_unread", path, mtime)

    def record_text_unread(self, path: str, mtime: float, reason: str) -> None:
        self._note_file("text_unread", path, mtime, reason)

    def ocr_picked(self, path: str, mtime: float) -> bool:
        return bool(self._file_note("ocr_picked", path, mtime))

    def record_ocr_picked(self, path: str, mtime: float) -> None:
        self._note_file("ocr_picked", path, mtime, "picked")

    def _file_note(self, table: str, path: str, mtime: float) -> str:
        db, owned = self._open()
        try:
            row = db.execute(f"select mtime, reason from {table} where path = ?", (path,)).fetchone()
        finally:
            if owned:
                db.close()
        return row[1] if row and abs(row[0] - mtime) < 2 else ""

    def _note_file(self, table: str, path: str, mtime: float, reason: str) -> None:
        db, owned = self._open()
        try:
            db.execute(f"insert or replace into {table} (path, mtime, reason) values (?, ?, ?)",
                       (path, mtime, reason))
            if owned:
                db.commit()
        finally:
            if owned:
                db.close()

    def _open(self) -> tuple[sqlite3.Connection, bool]:
        if self._batch_db is not None:
            return self._batch_db, False
        return self._connect(), True

    @contextmanager
    def batch(self) -> Iterator[None]:
        """Group index writes so a sync does not commit once per saved item."""
        if self._batch_db is not None:
            yield
            return
        db = self._connect()
        self._batch_db = db
        try:
            yield
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            self._batch_db = None
            db.close()  # an open connection on Windows stops erase from deleting index.db

    def add_item(self, item: CourseItem) -> None:
        """Add (or replace) one item's text in the index."""
        key = item_key(item)
        text = item.to_text()
        if isinstance(item, Announcement):  # its date line is not for search or snippets
            text = f"# {item.title}\n\n{item.body}\n"
        db, owned = self._open()
        try:
            db.execute("delete from docs where key = ?", (key,))
            db.execute("insert into docs (key, course, title, body, item_id, path) "
                       "values (?, ?, ?, ?, ?, ?)",
                       (key, item.course_code, item.title, text,
                        item.item_id, item.local_path))
            if owned:
                db.commit()
        finally:
            if owned:
                db.close()

    def indexed_hashes(self) -> dict[str, int]:
        """A hash of the text the index holds for every item, by item key. Read in one pass:
        key is not indexed, so a query per item would scan the whole table each time."""
        db, owned = self._open()
        try:
            return {key: hash(body) for key, body in db.execute("select key, body from docs")}
        finally:
            if owned:
                db.close()

    def stamp_first_seen(self, item: CourseItem, now: datetime | None = None) -> None:
        """S2-01. Set item.first_seen. The first call for an item stores `now`; later calls, even
        in a new run, read it back and never change it ("insert or ignore")."""
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)  # always aware UTC
        db, owned = self._open()
        try:
            db.execute("insert or ignore into first_seen (key, seen_at) values (?, ?)",
                       (item_key(item), now.isoformat()))
            (seen_at,) = db.execute("select seen_at from first_seen where key = ?",
                                    (item_key(item),)).fetchone()
            if owned:
                db.commit()
        finally:
            if owned:
                db.close()
        item.first_seen = datetime.fromisoformat(seen_at)

    def graded_courses(self, version: int) -> set[int]:
        """#148. The past-term courses whose grades are already saved in this format."""
        db, owned = self._open()
        try:
            return {row[0] for row in db.execute(
                "select course_id from done_grades where version >= ?", (version,))}
        finally:
            if owned:
                db.close()

    def mark_course_graded(self, course_id: int, version: int) -> None:
        db, owned = self._open()
        try:
            db.execute("insert or replace into done_grades (course_id, version) values (?, ?)",
                       (course_id, version))
            if owned:
                db.commit()
        finally:
            if owned:
                db.close()

    def done_courses(self) -> dict[int, DoneCourse]:
        """S3-14. Every fully stored past-term course, by course id."""
        db, owned = self._open()
        try:
            return _done_rows(db)
        finally:
            if owned:
                db.close()

    def is_course_done(self, course_id: int) -> bool:
        """S3-14. True if a chosen past-term course has already had its one-time download, so a
        later sync skips it instead of fetching a course that will not change again."""
        return course_id in self.done_courses()

    def mark_course_done(self, course_id: int, file_count: int = 0, total_bytes: int = 0,
                         parts: set[str] | frozenset[str] = frozenset(),
                         now: datetime | None = None) -> None:
        """S3-14. Record that `course_id` is fully stored: how many files and bytes its one-time
        download saved, and which content parts it covered. A later call (the course downloaded
        again because a part was turned on) replaces the record."""
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        db, owned = self._open()
        try:
            db.execute("insert or replace into done_courses "
                       "(course_id, done_at, file_count, total_bytes, parts) values (?, ?, ?, ?, ?)",
                       (course_id, now.isoformat(), file_count, total_bytes, ",".join(sorted(parts))))
            if owned:
                db.commit()
        finally:
            if owned:
                db.close()

    def search(self, query: str, limit: int = 10, mode: str = "hybrid") -> list[Passage]:
        """FR-06, FR-11. Best matches first. Each Passage names its source and says how it
        matched. If nothing matches, return an empty list. Never pad it with unrelated passages.

        "hybrid" (the default) merges the keyword and meaning rankings; with no model or no
        vector index it is keyword search, and meaning_off_reason() says why. "exact" is
        keyword only. "meaning" is meaning only (empty when search by meaning is off)."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
        if mode == "exact":
            return self._keyword(query, limit)
        keyword = [] if mode == "meaning" else self._keyword(query, CANDIDATES)
        meaning = self._meaning(query)
        if mode == "meaning":
            return [self._meaning_passage(hit, MATCH_MEANING, hit.similarity) for hit in meaning[:limit]]
        if not meaning:
            return keyword[:limit]
        return self._fuse(query, keyword, meaning)[:limit]

    def _keyword(self, query: str, limit: int) -> list[Passage]:
        """The FTS5 search, exactly as before S3-13."""
        match = quote_query(query)
        if not match:
            return []
        db = self._connect()
        try:
            rows = db.execute(
                "select course, title, body, item_id, path, "
                "snippet(docs, 3, char(2), char(2), '...', 20), bm25(docs), key "
                "from docs where docs match ? order by bm25(docs) limit ?",
                (match, limit)).fetchall()
        finally:
            db.close()
        # CourseItem is abstract; a Page carries everything source() needs.
        return [Passage(item=Page(item_id=int(item_id), title=title, course_code=course,
                                  local_path=path, body=body),
                        snippet=_placed(snippet, body, path), score=-rank,  # bm25: lower is better, so flip it
                        match=MATCH_EXACT, key=key)
                for course, title, body, item_id, path, snippet, rank, key in rows]

    def embedder(self) -> Embedder | None:
        if self._embedder is _NOT_LOADED:
            self._embedder, self._embedder_reason = load_embedder()
        return self._embedder  # type: ignore[return-value]

    def meaning_off_reason(self) -> str | None:
        """None when search by meaning is on; otherwise one line saying why it is off and what
        turns it on. The CLI and the web page show it under keyword results."""
        embedder = self.embedder()
        if embedder is None:
            return self._embedder_reason or "Search by meaning is off."
        vectors = VectorIndex(self.index_path)
        if vectors.passage_count() == 0:
            return ("Search by meaning has no index yet: run  canvas-getter sync  "
                    "(or  canvas-getter semantic rebuild ) to build it")
        if vectors.model() != embedder.model_name:
            return ("Search by meaning was built with another model: run  canvas-getter semantic rebuild ")
        return None

    def _meaning(self, query: str) -> list[MeaningHit]:
        if not query.strip() or self.meaning_off_reason() is not None:
            return []
        try:
            return VectorIndex(self.index_path).search(self.embedder(), query, CANDIDATES)  # type: ignore[arg-type]
        except Exception as e:  # the model failed on this query: keyword results still show
            self._embedder_reason = f"Search by meaning failed on that search: {e}"
            self._embedder = None
            return []

    @staticmethod
    def _meaning_passage(hit: MeaningHit, match: str, score: float) -> Passage:
        c = hit.chunk
        return Passage(item=Page(item_id=int(c.key.rsplit("/", 1)[-1]), title=c.title,
                                 course_code=c.course, local_path=c.path),
                       snippet=_short(c.text), score=score, match=match, key=c.key)

    def _fuse(self, query: str, keyword: list[Passage], meaning: list[MeaningHit]) -> list[Passage]:
        """Reciprocal rank fusion of the two rankings, one result per item. An item that matched
        the keywords keeps its keyword snippet (it shows the words). Items whose text holds the
        whole query, as typed, come first, so an exact phrase is never outranked."""
        scores: dict[str, float] = {}
        for rank, p in enumerate(keyword, start=1):
            scores[p.key] = scores.get(p.key, 0.0) + _rrf(rank)
        for rank, hit in enumerate(meaning, start=1):
            scores[hit.chunk.key] = scores.get(hit.chunk.key, 0.0) + _rrf(rank)
        by_meaning = {hit.chunk.key: hit for hit in meaning}
        phrase = " ".join(query.lower().split())
        results: list[Passage] = []
        for p in keyword:
            p.score = scores[p.key]
            p.match = MATCH_BOTH if p.key in by_meaning else MATCH_EXACT
            results.append(p)
        seen = {p.key for p in keyword}
        results += [self._meaning_passage(hit, MATCH_MEANING, scores[key])
                    for key, hit in by_meaning.items() if key not in seen]

        def holds_phrase(p: Passage) -> bool:
            text = " ".join(f"{p.item.title} {getattr(p.item, 'body', '')}".lower().split())
            return bool(phrase) and phrase in text

        return sorted(results, key=lambda p: (not holds_phrase(p), -p.score))
