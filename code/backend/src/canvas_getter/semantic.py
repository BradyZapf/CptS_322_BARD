"""Search by meaning (S3-13, FR-11): passages, the embedder, and the vector index.

VectorIndex 1 <>-- 0..* Chunk (composition), next to SearchIndex in the same index.db. Like the
keyword index, it is built from the archive and can always be rebuilt from it; deleting it never
deletes coursework.

An embedding model turns a passage into a list of numbers so that passages with similar meaning
get similar numbers. It writes no text (mission rule 4): search still returns real passages.
The model runs on the user's computer. It is downloaded once (#132: by first-time setup on the web
page, in the background, or by `canvas-getter semantic download`), never during a sync or a search
(rules 2 and 6). fastembed is part of Canvas Getter (#132: always included, always on, no setting),
but everything here still works without it or without the model: load_embedder() returns None and
search stays keyword only, saying why.
"""

from __future__ import annotations

import hashlib
import html
import math
import os
import re
import sqlite3
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .file_text import is_read_here
from .names import CONFIG_FOLDER

# --------------------------------------------------------------------------- passages (S3-13b)

MAX_PASSAGE_CHARS = 1000  # well under the model's 512-token limit, and precise enough to rank
SPLITTER_VERSION = "1"  # change it when splitting changes, so every item is embedded again

_HEADING = re.compile(r"^#{1,6}\s+\S")
_PAGE_LINE = re.compile(r"^\[page \d+\]$")  # #136: every passage keeps its page's number
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")


@dataclass(frozen=True)
class Chunk:
    """One passage of one item, small enough to embed, and where it came from."""

    key: str  # item_key(): "<course>/<Type>/<id>", the same key as the keyword index
    course: str
    item_type: str  # "Page", "Assignment", ... (the middle part of the key)
    title: str
    path: str  # the item's .md, relative to the archive folder
    position: int  # 0, 1, 2 ... in the order the passages appear in the item
    text: str


def _sentences(block: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(block) if s.strip()]


def _cut_long_sentence(sentence: str, limit: int) -> list[str]:
    """Only a sentence longer than the limit is cut, at a space where there is one."""
    pieces: list[str] = []
    rest = sentence
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def _pack(sentences: list[str], heading: str, limit: int) -> list[str]:
    """Group sentences into passages of at most `limit` characters, each starting with the
    section's heading. Neighbours overlap by one sentence, so an answer split across a boundary
    is still found whole in one of them."""
    prefix = f"{heading}\n" if heading else ""
    room = max(limit - len(prefix), limit // 2)  # a very long heading still leaves room for text
    units: list[str] = []
    for s in sentences:
        units += _cut_long_sentence(s, room) if len(s) > room else [s]
    passages: list[str] = []
    current: list[str] = []
    for unit in units:
        if current and len(" ".join([*current, unit])) > room:
            passages.append(prefix + " ".join(current))
            last = current[-1]
            # one sentence of overlap, if it fits beside the next one
            current = [last] if len(last) + 1 + len(unit) <= room else []
        current.append(unit)
    if current:
        passages.append(prefix + " ".join(current))
    return passages


_HTML_HEADING = re.compile(r"<h([1-6])[^>]*>(.*?)</h\1\s*>", re.IGNORECASE | re.DOTALL)
_HTML_BREAK = re.compile(r"<\s*(br|/p|/div|/li|/tr|/ul|/ol|/table|/blockquote|/pre)\b[^>]*>",
                         re.IGNORECASE)
_HTML_LIST_ITEM = re.compile(r"<\s*li\b[^>]*>", re.IGNORECASE)
_HTML_DROP = re.compile(r"<(script|style)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TAG = re.compile(r"<[^>]+>")


def plain_text(text: str) -> str:
    """Canvas sends pages, announcements and discussions as HTML, and the index keeps them as
    sent. Embedding works on the words, so tags go: an <h2> becomes a "## " heading, a block tag
    a line break, anything else nothing. Text with no tags comes back as it was."""
    if "<" not in text:
        return text
    text = _HTML_DROP.sub(" ", text)
    text = _HTML_HEADING.sub(lambda m: f"\n\n{'#' * int(m.group(1))} {_HTML_TAG.sub('', m.group(2))}\n\n",
                             text)
    text = _HTML_LIST_ITEM.sub("\n", text)
    text = _HTML_BREAK.sub("\n", text)
    text = re.sub(r"<\s*p\b[^>]*>", "\n\n", text, flags=re.IGNORECASE)
    return html.unescape(_HTML_TAG.sub("", text))


def split_text(text: str, limit: int = MAX_PASSAGE_CHARS, markup: bool = True) -> list[str]:
    """The passages of one item's text. Headings ("# Title") start a section and stay with its
    text; blank lines separate blocks; a block is split at sentence ends. Plain and
    deterministic: the same text always gives the same passages."""
    if markup:  # False for code and the like, where "<stdio.h>" is not a tag
        text = plain_text(text)
    sections: list[tuple[str, list[str]]] = [("", [])]
    block: list[str] = []

    def end_block() -> None:
        if block:
            sections[-1][1].append(" ".join(line.strip() for line in block))
            block.clear()

    page = ""
    for line in text.splitlines():
        if _PAGE_LINE.match(line.strip()):
            end_block()
            page = line.strip()
            sections.append((page, []))
        elif _HEADING.match(line.strip()):
            end_block()
            sections.append((f"{page} {line.strip().lstrip('#').strip()}".strip(), []))
        elif not line.strip():
            end_block()
        else:
            block.append(line)
    end_block()

    passages: list[str] = []
    for heading, blocks in sections:
        if not blocks:
            continue  # a heading with nothing under it is not a passage of its own
        # Short blocks of one section are joined, so a page of one-line paragraphs is not
        # twenty tiny passages; the packing still keeps each passage under the limit.
        sentences = [s for b in blocks for s in _sentences(b)]
        passages += _pack(sentences, heading, limit)
    if not passages and text.strip():  # only headings: keep them, so the item is findable
        passages = [" ".join(text.split())[:limit]]
    return [p for p in passages if p.strip()]


def split_item(key: str, course: str, title: str, path: str, text: str,
               limit: int = MAX_PASSAGE_CHARS) -> list[Chunk]:
    item_type = key.split("/")[-2] if key.count("/") >= 2 else ""
    return [Chunk(key=key, course=course, item_type=item_type, title=title, path=path,
                  position=i, text=p)
            for i, p in enumerate(split_text(text, limit, markup=not is_read_here(path)))]


# --------------------------------------------------------------------------- the embedder

MODEL_NAME = "BAAI/bge-small-en-v1.5"
# The lowest cosine similarity that counts as "similar meaning" for this model. Below it, a
# passage is not shown, so a question the archive cannot answer still gets nothing. Checked
# with scripts/eval_search.py (the highest score any "should find nothing" query reaches).
MIN_SIMILARITY = {MODEL_NAME: 0.62}
# #132: fastembed is a main dependency now, so this means a broken or partial install.
# Both are also shown on the web page, so they name no terminal commands.
INSTALL_HINT = ("Search by meaning is off: a part of it is missing from this copy of Canvas Getter. "
                "Your saved files are safe and word search still works. Reinstall Canvas Getter to fix it.")
# #132: the page's Settings step downloads it during first-time setup; the command is the other way.
DOWNLOAD_HINT = ("Search by meaning is off until its model is downloaded: open Canvas Getter's Setup "
                 "page, where Settings retries the download.")
MODEL_DOWNLOAD_SIZE = "about 67 MB"
MODEL_DOWNLOAD_MB = 67  # for the download progress line ("23 of about 67 MB")


class Embedder(Protocol):
    """Turns text into vectors. The real one is FastEmbedder; tests use a hand-written fake."""

    model_name: str
    min_similarity: float

    def embed_passages(self, texts: Sequence[str]) -> list[Sequence[float]]: ...

    def embed_query(self, text: str) -> Sequence[float]: ...


def model_dir() -> Path:
    """Where the model lives: ~/.canvas-getter/models, beside the config. Not in the archive: it is
    not coursework, and erasing the archive does not need to download it again."""
    return Path(os.environ.get("CANVAS_GETTER_MODEL_DIR", Path.home() / CONFIG_FOLDER / "models"))


class FastEmbedder:
    """The real embedder: fastembed running the model with ONNX Runtime on this computer."""

    def __init__(self, model, model_name: str = MODEL_NAME):  # type: ignore[no-untyped-def]
        self._model = model
        self.model_name = model_name
        self.min_similarity = MIN_SIMILARITY.get(model_name, 0.6)

    def embed_passages(self, texts: Sequence[str]) -> list[Sequence[float]]:
        return [list(map(float, v)) for v in self._model.embed(list(texts))]

    def embed_query(self, text: str) -> Sequence[float]:
        return [float(x) for x in next(iter(self._model.query_embed(text)))]


_loaded: dict[str, tuple[Embedder | None, str]] = {}


def _quiet_fastembed() -> None:
    """#132: fastembed logs an ERROR line when the model is not downloaded yet, which is normal
    before setup finishes; Canvas Getter says that itself, in plain words (DOWNLOAD_HINT)."""
    try:
        from loguru import logger
    except ImportError:
        return
    logger.disable("fastembed")


def load_embedder() -> tuple[Embedder | None, str]:
    """(the embedder, "") or (None, why search by meaning is off). Never downloads anything:
    the model must already be in model_dir(). Loaded once per process and kept, because loading
    takes about a second and the web page searches many times."""
    where = str(model_dir())
    if where in _loaded:
        return _loaded[where]
    try:
        from fastembed import TextEmbedding
    except ImportError:
        result: tuple[Embedder | None, str] = (None, INSTALL_HINT)
    else:
        try:
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            _quiet_fastembed()
            model = TextEmbedding(MODEL_NAME, cache_dir=where, local_files_only=True)
            result = (FastEmbedder(model), "")
        except Exception:  # not downloaded yet (or a broken download)
            result = (None, DOWNLOAD_HINT)
    _loaded[where] = result
    return result


def forget_loaded_embedder() -> None:
    """After `canvas-getter semantic download`, so the next load_embedder() sees the new model."""
    _loaded.clear()


def downloaded_mb() -> int:
    """How much of the model is on disk so far, in whole MB (for the progress line)."""
    total = 0
    for path in model_dir().rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue  # a file renamed or removed while counting
    return total // 1_000_000


def download_model() -> Path:
    """The only place Canvas Getter fetches the model (rules 2 and 6: once, never during a sync or a
    search): first-time setup on the page (#132) and `canvas-getter semantic download` call it.
    Raises ImportError if fastembed is missing."""
    from fastembed import TextEmbedding

    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    where = model_dir()
    where.mkdir(parents=True, exist_ok=True)
    TextEmbedding(MODEL_NAME, cache_dir=str(where))  # downloads into `where`
    forget_loaded_embedder()
    return where


# --------------------------------------------------------------------------- vectors


def _normalized(vector: Sequence[float]) -> array:
    """float32, length 1, so the cosine similarity of two vectors is their dot product."""
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return array("f", (x / norm for x in vector))


def _similarities(query: array, blobs: list[bytes]) -> list[float]:
    """Cosine similarity of the query with every stored vector. NumPy when it is installed (it
    comes with fastembed), plain Python otherwise; both give the same numbers."""
    try:
        import numpy as np
    except ImportError:
        out = []
        for blob in blobs:
            v = array("f")
            v.frombytes(blob)
            out.append(sum(a * b for a, b in zip(query, v, strict=True)))
        return out
    if not blobs:
        return []
    matrix = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(blobs), len(query))
    return [float(s) for s in matrix @ np.frombuffer(query.tobytes(), dtype=np.float32)]


# --------------------------------------------------------------------------- the vector index (S3-13c)

VECTOR_SCHEMA = (
    "create table if not exists vec_info (name text primary key, value text not null)",
    # One row per embedded item: the fingerprint of the text it was embedded from.
    "create table if not exists vec_items (key text primary key, fingerprint text not null)",
    "create table if not exists vec_passages (key text not null, position integer not null, "
    "course text, item_type text, title text, path text, text text not null, vector blob not null, "
    "primary key (key, position))",
)
EMBED_BATCH = 32
COMMIT_EVERY = 25  # items per commit: progress is saved in steps, not one disk write per item


@dataclass
class UpdateResult:
    """What one update of the vector index did, for the sync report."""

    items_embedded: int = 0
    passages_embedded: int = 0
    items_unchanged: int = 0
    items_removed: int = 0
    rebuilt: bool = False  # True when everything was embedded again (new model or rebuild)


@dataclass
class MeaningHit:
    """The closest passage of one item to a query."""

    chunk: Chunk
    similarity: float


def _fingerprint(title: str, body: str) -> str:
    return hashlib.sha256(f"{SPLITTER_VERSION}\0{title}\0{body}".encode()).hexdigest()


class VectorIndex:
    """The vectors of every passage in the archive, in index.db beside the keyword index."""

    def __init__(self, index_path: str | os.PathLike):
        self.index_path = Path(index_path)

    def _connect(self) -> sqlite3.Connection:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.index_path)
        for statement in VECTOR_SCHEMA:
            db.execute(statement)
        return db

    def model(self) -> str | None:
        """The model that built the index, or None if nothing was ever embedded."""
        if not self.index_path.exists():
            return None
        db = self._connect()
        try:
            row = db.execute("select value from vec_info where name = 'model'").fetchone()
        finally:
            db.close()
        return row[0] if row else None

    def passage_count(self) -> int:
        if not self.index_path.exists():
            return 0
        db = self._connect()
        try:
            (n,) = db.execute("select count(*) from vec_passages").fetchone()
        finally:
            db.close()
        return n

    def _keyword_items(self, db: sqlite3.Connection) -> list[tuple[str, str, str, str, str]]:
        """(key, course, title, body, path) of every item in the keyword index: the passages are
        built from exactly the text search already has, so the two never disagree."""
        try:
            return db.execute("select key, course, title, body, path from docs order by key").fetchall()
        except sqlite3.OperationalError:  # no keyword index yet: nothing to embed
            return []

    def update(self, embedder: Embedder, force: bool = False,
               progress: Callable[[str], None] | None = None) -> UpdateResult:
        """Embed every new or changed item and remove the vectors of items that are gone.
        `force` (canvas-getter semantic rebuild), or a different model than the one that built the
        index, embeds everything again. An error from the embedder is raised after the items
        already done are saved, so a later sync carries on from there."""
        say = progress or (lambda line: None)
        result = UpdateResult()
        db = self._connect()
        try:
            stored_model = db.execute("select value from vec_info where name = 'model'").fetchone()
            if force or (stored_model and stored_model[0] != embedder.model_name):
                with db:
                    db.execute("delete from vec_passages")
                    db.execute("delete from vec_items")
                result.rebuilt = True
            with db:
                db.execute("insert or replace into vec_info (name, value) values ('model', ?)",
                           (embedder.model_name,))

            items = self._keyword_items(db)
            known = dict(db.execute("select key, fingerprint from vec_items").fetchall())
            current = {key for key, *_ in items}
            gone = [key for key in known if key not in current]
            with db:
                for key in gone:
                    db.execute("delete from vec_passages where key = ?", (key,))
                    db.execute("delete from vec_items where key = ?", (key,))
            result.items_removed = len(gone)

            todo = [(key, course, title, body, path) for key, course, title, body, path in items
                    if known.get(key) != _fingerprint(title, body)]
            result.items_unchanged = len(items) - len(todo)
            if todo:
                say(f"Search by meaning: embedding {len(todo)} new or changed "
                    f"item{'' if len(todo) == 1 else 's'}...")
            try:
                for number, (key, course, title, body, path) in enumerate(todo, start=1):
                    chunks = split_item(key, course, title, path or "", body)
                    vectors: list[Sequence[float]] = []
                    for start in range(0, len(chunks), EMBED_BATCH):
                        vectors += embedder.embed_passages(
                            [c.text for c in chunks[start:start + EMBED_BATCH]])
                    # An item's rows are written only after all its passages are embedded, so a
                    # failure never leaves half an item behind.
                    db.execute("delete from vec_passages where key = ?", (key,))
                    db.executemany(
                        "insert into vec_passages (key, position, course, item_type, title, path, "
                        "text, vector) values (?, ?, ?, ?, ?, ?, ?, ?)",
                        [(c.key, c.position, c.course, c.item_type, c.title, c.path, c.text,
                          _normalized(v).tobytes()) for c, v in zip(chunks, vectors, strict=True)])
                    db.execute("insert or replace into vec_items (key, fingerprint) values (?, ?)",
                               (key, _fingerprint(title, body)))
                    result.items_embedded += 1
                    result.passages_embedded += len(chunks)
                    if number % COMMIT_EVERY == 0 or number == len(todo):
                        db.commit()
                        say(f"  embedded {number} of {len(todo)}")
            finally:
                db.commit()  # what is done stays done, even when a later item fails
        finally:
            db.close()  # an open connection on Windows stops erase from deleting index.db
        return result

    def search(self, embedder: Embedder, query: str, limit: int = 50) -> list[MeaningHit]:
        """The items closest in meaning to `query`, best first, one hit per item (its closest
        passage). Only passages at least embedder.min_similarity close count: no padding."""
        if not query.strip() or not self.index_path.exists():
            return []
        db = self._connect()
        try:
            rows = db.execute("select key, position, course, item_type, title, path, text, vector "
                              "from vec_passages").fetchall()
        finally:
            db.close()
        if not rows:
            return []
        q = _normalized(embedder.embed_query(query))
        scores = _similarities(q, [row[7] for row in rows])
        best: dict[str, MeaningHit] = {}
        for (key, position, course, item_type, title, path, text, _), score in zip(rows, scores, strict=True):
            if score < embedder.min_similarity:
                continue
            if key not in best or score > best[key].similarity:
                best[key] = MeaningHit(Chunk(key=key, course=course, item_type=item_type, title=title,
                                             path=path, position=position, text=text), score)
        return sorted(best.values(), key=lambda h: -h.similarity)[:limit]
