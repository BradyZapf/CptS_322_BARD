"""S3-13 Semantic search: search by meaning (FR-11, FR-06, FR-09, NFR-04).
Spec: specs/features/S3-13-semantic-search/

Every test uses FakeEmbedder (tests/fakes.py), a hand-written stand-in for the model, except
the ones marked `real_model`: those need `canvas-getter semantic download` (fastembed is part of Canvas Getter),
are left out of a plain `pytest` run, and run in CI's semantic job (`pytest -m real_model`).
"""

from __future__ import annotations

import builtins
import sqlite3
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import search_eval_set as evalset
from canvas_getter import cli, semantic
from canvas_getter.ai_connector import AiConnector
from canvas_getter.models import Announcement, Page
from canvas_getter.search_index import MATCH_BOTH, MATCH_EXACT, MATCH_MEANING, SearchIndex, item_key
from canvas_getter.semantic import (
    DOWNLOAD_HINT,
    INSTALL_HINT,
    MAX_PASSAGE_CHARS,
    VectorIndex,
    plain_text,
    split_item,
    split_text,
)
from canvas_getter.sync import SyncCoursework
from canvas_getter.user import User
from fakes import FakeCanvas, FakeEmbedder, text_pdf

ROOT = Path(__file__).resolve().parents[3]
# S3-13f: the lowest hybrid recall@5 the evaluation set may reach. The fake floor guards the
# plumbing (fusion, threshold, snippets); the real floor guards the chosen model.
HYBRID_RECALL_FLOOR_FAKE = 0.95
HYBRID_RECALL_FLOOR = 0.8

EXAM = "Exam 1 is on Oct 12 in the usual lecture hall."
LONG_BODY = " ".join(f"Sentence number {i} talks about cells and energy." for i in range(80))


@pytest.fixture
def fc():
    with FakeCanvas() as canvas:
        yield canvas


def index_with(tmp_path: Path, *items, embedder: FakeEmbedder | None = None) -> SearchIndex:
    """A keyword index holding `items` and, with an embedder, their vectors."""
    path = tmp_path / "index.db"
    index = SearchIndex(path, embedder=embedder)
    for item in items:
        index.add_item(item)
    if embedder is not None:
        VectorIndex(path).update(embedder)
    return index


def page(i: int, body: str, title: str = "Notes", course: str = "FAKE-101") -> Page:
    return Page(item_id=i, title=title, course_code=course, body=body,
                local_path=f"{course}/pages/{title}-{i}.md")


def vector_rows(index_path: Path) -> list[tuple]:
    db = sqlite3.connect(index_path)
    try:
        return db.execute("select key, position, course, item_type, title, path, text "
                          "from vec_passages order by key, position").fetchall()
    finally:
        db.close()


def sync_with(fc: FakeCanvas, archive: Path, embedder, progress=None):
    return SyncCoursework(fc.connection(), archive, progress=progress, embedder=embedder).sync()


# ================================================================ S3-13b passages


def test_a_long_page_splits_into_several_passages_under_the_limit():
    passages = split_text(f"# Biology\n\n{LONG_BODY}")
    assert len(passages) > 1
    assert all(len(p) <= MAX_PASSAGE_CHARS for p in passages)


def test_a_short_item_is_one_passage():
    assert split_text("# Exam 1 date\n\nExam 1 is on Oct 12.") == ["Exam 1 date\nExam 1 is on Oct 12."]


def test_no_passage_is_empty_even_with_blank_lines_and_empty_headings():
    text = "\n\n# Empty section\n\n\n# Real section\n\n   \nSome text here.\n\n\n"
    passages = split_text(text)
    assert passages == ["Real section\nSome text here."]
    assert split_text("") == [] and split_text("   \n\n ") == []


def test_an_item_with_only_a_heading_is_still_one_passage():
    assert split_text("# Week 5") == ["# Week 5"]


def test_headings_stay_with_their_text_and_are_never_a_passage_alone():
    text = "# Grading\n\nLabs count 30 percent.\n\n# Late work\n\n" + LONG_BODY
    passages = split_text(text)
    assert passages[0] == "Grading\nLabs count 30 percent."
    late = passages[1:]
    assert len(late) > 1 and all(p.startswith("Late work\n") for p in late)
    assert all(p.split("\n", 1)[1].strip() for p in passages)  # text under every heading


def test_passages_end_at_a_sentence_and_overlap_by_one_sentence():
    passages = split_text(LONG_BODY)
    assert all(p.rstrip().endswith(".") for p in passages)  # never cut mid-sentence
    for first, second in zip(passages, passages[1:], strict=False):
        last_sentence = first.rsplit(". ", 1)[-1]
        assert second.startswith(last_sentence.rstrip(".")), "neighbours share one sentence"


def test_a_single_sentence_longer_than_the_limit_is_cut_at_a_space():
    sentence = " ".join(["word"] * 400) + "."
    passages = split_text(sentence, limit=200)
    assert len(passages) > 1
    assert all(len(p) <= 200 for p in passages)
    assert all(not p.startswith(" ") and "wor d" not in p for p in passages)


def test_splitting_twice_gives_the_same_passages():
    text = "# A\n\n" + LONG_BODY + "\n\n# B\n\nShort one."
    assert split_text(text) == split_text(text)


def test_html_from_canvas_is_turned_into_words_and_headings():
    html_body = ("<h2>Late work</h2><p>Lab reports lose ten points &amp; more per day.</p>"
                 "<ul><li>One</li><li>Two</li></ul><script>alert(1)</script>")
    text = plain_text(html_body)
    assert "## Late work" in text and "ten points & more" in text
    assert "<" not in text and "alert" not in text
    assert split_text(html_body)[0].startswith("Late work\nLab reports lose ten points & more")


def test_each_passage_points_to_its_item_and_file():
    item = page(7, LONG_BODY, title="Cells")
    chunks = split_item(item_key(item), "FAKE-101", "Cells", item.local_path, item.to_text())
    assert len(chunks) > 1
    assert [c.position for c in chunks] == list(range(len(chunks)))
    assert {(c.key, c.course, c.item_type, c.title, c.path) for c in chunks} == {
        ("FAKE-101/Page/7", "FAKE-101", "Page", "Cells", "FAKE-101/pages/Cells-7.md")}


# ================================================================ S3-13c the vector index in a sync


def test_the_first_sync_embeds_every_passage(fc, archive):
    c = fc.course(1)
    c.page("Syllabus", f"<p>{LONG_BODY}</p>")
    c.announcement("Exam 1 date", f"<p>{EXAM}</p>")
    c.file("notes.pdf", text_pdf("Mitochondria make ATP for the cell"))
    embedder = FakeEmbedder()

    report = sync_with(fc, archive, embedder)

    rows = vector_rows(archive / "index.db")
    keys = {r[0] for r in rows}
    assert len(keys) == 3  # the page, the announcement and the PDF's text
    assert len(rows) == len(embedder.embedded) > 3  # every passage embedded, once
    assert "Search by meaning: embedded 3 new or changed items" in report.summarize()


def test_a_second_sync_with_no_changes_embeds_nothing(fc, archive):
    c = fc.course(1)
    c.page("Syllabus", f"<p>{LONG_BODY}</p>")
    c.file("notes.pdf", text_pdf("Mitochondria make ATP for the cell"))
    sync_with(fc, archive, FakeEmbedder())
    before = vector_rows(archive / "index.db")

    second = FakeEmbedder()
    report = sync_with(fc, archive, second)

    assert second.embedded == []
    assert vector_rows(archive / "index.db") == before
    assert "Search by meaning: up to date (2 items)." in report.summarize()


def test_a_changed_item_is_embedded_again_and_its_old_vectors_are_gone(fc, archive):
    c = fc.course(1)
    syllabus = c.page("Syllabus", f"<p>{LONG_BODY}</p>")
    c.announcement("Exam 1 date", f"<p>{EXAM}</p>")
    sync_with(fc, archive, FakeEmbedder())

    syllabus.body = "<p>The lab moved to Dana 3.</p>"
    second = FakeEmbedder()
    sync_with(fc, archive, second)

    assert second.embedded == ["Syllabus\nThe lab moved to Dana 3."]
    texts = [r[6] for r in vector_rows(archive / "index.db") if r[0].endswith(f"/{syllabus.page_id}")]
    assert texts == ["Syllabus\nThe lab moved to Dana 3."]  # no old passage left


def test_a_replaced_file_leaves_no_vectors_of_its_old_text(fc, archive):
    c = fc.course(1)
    notes = c.file("notes.pdf", text_pdf("Old notes about osmosis"))
    sync_with(fc, archive, FakeEmbedder())

    notes.replace(text_pdf("New notes about photosynthesis"))
    sync_with(fc, archive, FakeEmbedder())

    texts = " ".join(r[6] for r in vector_rows(archive / "index.db"))
    assert "photosynthesis" in texts and "osmosis" not in texts


def test_vectors_of_an_item_gone_from_the_keyword_index_are_removed(tmp_path):
    index = index_with(tmp_path, page(1, EXAM), page(2, "Lab safety rules."), embedder=FakeEmbedder())
    db = sqlite3.connect(tmp_path / "index.db")
    with db:
        db.execute("delete from docs where key = 'FAKE-101/Page/2'")
    db.close()

    result = VectorIndex(index.index_path).update(FakeEmbedder())

    assert result.items_removed == 1
    assert {r[0] for r in vector_rows(tmp_path / "index.db")} == {"FAKE-101/Page/1"}


def test_another_model_rebuilds_the_whole_index_instead_of_mixing_vectors(tmp_path):
    index = index_with(tmp_path, page(1, EXAM), page(2, LONG_BODY), embedder=FakeEmbedder("fake-1"))
    vectors = VectorIndex(index.index_path)
    count = vectors.passage_count()

    other = FakeEmbedder("fake-2")
    result = vectors.update(other)

    assert result.rebuilt and result.items_embedded == 2
    assert len(other.embedded) == count == vectors.passage_count()
    assert vectors.model() == "fake-2"


def test_a_vector_index_built_by_another_model_is_reported_until_rebuilt(tmp_path):
    index_with(tmp_path, page(1, EXAM), embedder=FakeEmbedder("fake-1"))
    index = SearchIndex(tmp_path / "index.db", embedder=FakeEmbedder("fake-2"))
    assert "another model" in index.meaning_off_reason()
    assert [p.match for p in index.search("exam")] == [MATCH_EXACT]  # keyword results still show


def test_without_the_model_the_sync_works_and_says_how_to_turn_it_on(fc, archive):
    c = fc.course(1)
    c.page("Syllabus", f"<p>{EXAM}</p>")

    report = sync_with(fc, archive, None)

    assert report.entries  # saved as usual
    assert SearchIndex(archive / "index.db", embedder=None).search("Oct 12")  # keyword search works
    assert report.summarize().splitlines()[-1] == INSTALL_HINT
    assert VectorIndex(archive / "index.db").passage_count() == 0


def test_a_default_sync_with_no_model_downloaded_says_search_by_meaning_is_off(fc, archive):
    fc.course(1).page("Syllabus", f"<p>{EXAM}</p>")
    report = fc.sync(archive)  # the real load_embedder(); conftest points it at an empty folder
    assert report.summarize().splitlines()[-1] in (INSTALL_HINT, DOWNLOAD_HINT)


def test_the_sync_progress_shows_the_embedding_step(fc, archive):
    fc.course(1).page("Syllabus", f"<p>{EXAM}</p>")
    lines: list[str] = []
    sync_with(fc, archive, FakeEmbedder(), progress=lines.append)
    assert "Search by meaning: embedding 1 new or changed item..." in lines
    assert "  embedded 1 of 1" in lines


def test_embedding_that_fails_partway_keeps_the_sync_and_what_was_embedded(fc, archive):
    c = fc.course(1)
    c.page("Alpha", "<p>Exam 1 is on Oct 12.</p>")
    c.page("Broken", "<p>BREAK this one.</p>")

    report = sync_with(fc, archive, FakeEmbedder(fail_on="BREAK"))

    assert len(report.entries) == 2  # the coursework is saved
    assert "Search by meaning was not updated: the fake model broke" in report.summarize()
    assert {r[4] for r in vector_rows(archive / "index.db")} == {"Alpha"}  # done stays done
    retry = FakeEmbedder()
    sync_with(fc, archive, retry)
    assert retry.embedded == ["Broken\nBREAK this one."]  # the next sync carries on


def test_erase_removes_the_vector_index(fc, archive, tmp_path):
    fc.course(1).page("Syllabus", f"<p>{EXAM}</p>")
    sync_with(fc, archive, FakeEmbedder())
    assert VectorIndex(archive / "index.db").passage_count() == 1
    user = User(archive, tmp_path / "cfg" / "config.json")

    assert user.delete_all_data()

    assert not (archive / "index.db").exists()
    assert VectorIndex(archive / "index.db").passage_count() == 0


# ================================================================ S3-13a/c the model is only downloaded on request


def fake_fastembed(monkeypatch, fails: bool) -> list[dict]:
    """A stand-in `fastembed` module that records how TextEmbedding was created."""
    calls: list[dict] = []

    class TextEmbedding:
        def __init__(self, name, **kwargs):
            calls.append({"name": name, **kwargs})
            if fails:
                raise ValueError("Could not find the model and local_files_only=True")

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

        def query_embed(self, text):
            yield [1.0, 0.0]

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=TextEmbedding))
    semantic.forget_loaded_embedder()
    return calls


def test_loading_the_model_never_downloads_and_says_how_to_get_it(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(tmp_path / "models"))
    calls = fake_fastembed(monkeypatch, fails=True)

    embedder, reason = semantic.load_embedder()

    assert embedder is None and reason == DOWNLOAD_HINT
    assert calls == [{"name": semantic.MODEL_NAME, "cache_dir": str(tmp_path / "models"),
                      "local_files_only": True}]


def test_a_downloaded_model_is_loaded_from_the_model_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(tmp_path / "models"))
    fake_fastembed(monkeypatch, fails=False)
    embedder, reason = semantic.load_embedder()
    assert reason == "" and embedder.model_name == semantic.MODEL_NAME
    assert embedder.embed_passages(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]
    assert embedder.embed_query("a") == [1.0, 0.0]
    assert embedder.min_similarity == semantic.MIN_SIMILARITY[semantic.MODEL_NAME]


def test_without_the_extra_search_by_meaning_is_off_with_the_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)  # "import fastembed" fails
    semantic.forget_loaded_embedder()
    assert semantic.load_embedder() == (None, INSTALL_HINT)


def test_canvas_getter_semantic_download_is_the_one_command_that_downloads(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(tmp_path / "models"))
    calls = fake_fastembed(monkeypatch, fails=False)
    monkeypatch.setattr(cli, "User", lambda: User(tmp_path / "Canvas Getter", tmp_path / "cfg.json"))

    assert cli.main(["semantic", "download"]) == 0

    assert calls == [{"name": semantic.MODEL_NAME, "cache_dir": str(tmp_path / "models")}]
    out = capsys.readouterr().out
    assert "only time Canvas Getter downloads it" in out and "canvas-getter semantic rebuild" in out


def test_canvas_getter_semantic_download_without_fastembed_says_to_reinstall(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    monkeypatch.setattr(cli, "User", lambda: User(tmp_path / "Canvas Getter", tmp_path / "cfg.json"))
    assert cli.main(["semantic", "download"]) == 1
    out = capsys.readouterr().out
    assert out.strip() == INSTALL_HINT and "Reinstall Canvas Getter" in out


def test_canvas_getter_semantic_download_that_fails_says_why(monkeypatch, tmp_path, capsys):
    fake_fastembed(monkeypatch, fails=False)
    monkeypatch.setattr(cli, "download_model", lambda: (_ for _ in ()).throw(OSError("no network")))
    monkeypatch.setattr(cli, "User", lambda: User(tmp_path / "Canvas Getter", tmp_path / "cfg.json"))
    assert cli.main(["semantic", "download"]) == 1
    assert "Could not download the model: no network" in capsys.readouterr().out


def cli_user(monkeypatch, tmp_path, embedder) -> User:
    user = User(tmp_path / "Canvas Getter", tmp_path / "cfg.json")
    monkeypatch.setattr(cli, "User", lambda: user)
    monkeypatch.setattr(cli, "load_embedder", lambda: (embedder, "" if embedder else INSTALL_HINT))
    monkeypatch.setattr("canvas_getter.search_index.load_embedder",
                        lambda: (embedder, "" if embedder else INSTALL_HINT))
    return user


def test_canvas_getter_semantic_rebuild_embeds_the_whole_archive_again(monkeypatch, tmp_path, capsys):
    embedder = FakeEmbedder()
    user = cli_user(monkeypatch, tmp_path, embedder)
    index_with(user.storage_path, page(1, EXAM), page(2, "Lab safety rules."), embedder=FakeEmbedder())

    assert cli.main(["semantic", "rebuild"]) == 0

    assert len(embedder.embedded) == 2
    assert "Search by meaning: rebuilt, 2 items (2 passages) embedded." in capsys.readouterr().out


def test_canvas_getter_semantic_rebuild_without_an_archive_or_model_says_why(monkeypatch, tmp_path, capsys):
    cli_user(monkeypatch, tmp_path, FakeEmbedder())
    assert cli.main(["semantic", "rebuild"]) == 1
    assert "run  canvas-getter sync  first" in capsys.readouterr().out
    cli_user(monkeypatch, tmp_path, None)
    assert cli.main(["semantic", "rebuild"]) == 1
    assert INSTALL_HINT in capsys.readouterr().out


def test_canvas_getter_semantic_status_says_whether_it_is_on(monkeypatch, tmp_path, capsys):
    user = cli_user(monkeypatch, tmp_path, None)
    assert cli.main(["semantic", "status"]) == 0
    assert capsys.readouterr().out.strip() == INSTALL_HINT

    cli_user(monkeypatch, tmp_path, FakeEmbedder("fake-1"))
    index_with(user.storage_path, page(1, EXAM), embedder=FakeEmbedder("fake-1"))
    assert cli.main(["semantic", "status"]) == 0
    assert "Search by meaning is on: model fake-1, 1 passages indexed." in capsys.readouterr().out

    cli_user(monkeypatch, tmp_path, FakeEmbedder("fake-2"))
    cli.main(["semantic", "status"])
    assert "built with another model" in capsys.readouterr().out


# ================================================================ S3-13d hybrid search


def test_a_query_with_no_shared_words_finds_the_passage_by_meaning(tmp_path):
    index = index_with(tmp_path, page(1, EXAM, title="Exam 1 date"),
                       page(2, "Goggles are required in the lab.", title="Lab safety"),
                       embedder=FakeEmbedder())
    assert index.search("when is the midterm", mode="exact") == []  # keyword search misses it

    hits = index.search("when is the midterm")

    assert [h.key for h in hits] == ["FAKE-101/Page/1"]
    assert hits[0].match == MATCH_MEANING
    assert hits[0].source() == "FAKE-101 / Exam 1 date"
    assert hits[0].item.local_path == "FAKE-101/pages/Exam 1 date-1.md"  # links to its source


def test_a_meaning_match_shows_the_real_passage_text(tmp_path):
    index = index_with(tmp_path, page(1, EXAM, title="Exam 1 date"), embedder=FakeEmbedder())
    (hit,) = index.search("when is the midterm")
    assert hit.snippet == f"Exam 1 date {EXAM}"  # the passage: heading and text, as saved


def test_a_long_meaning_snippet_is_shortened_at_a_word(tmp_path):
    body = " and ".join(["the midterm exam date is Oct 12"] * 12) + "."
    index = index_with(tmp_path, page(1, body), embedder=FakeEmbedder())
    (hit,) = index.search("when is the midterm", mode="meaning")
    assert len(hit.snippet) <= 303 and hit.snippet.endswith("...")
    assert hit.snippet.startswith("Notes the midterm exam date is Oct 12 and the midterm")
    assert not hit.snippet.endswith(" ...")  # cut at a word, not after a space


def test_an_exact_phrase_still_ranks_first(tmp_path):
    """Page 2 wins both rankings (more of the words, closer in meaning), so rank fusion alone
    would put it first. Page 1 holds the query as typed, so it comes first."""
    filler = " ".join(f"word{i}" for i in range(60))
    index = index_with(
        tmp_path,
        page(1, f"Remember the exam date. {filler}.", title="Reminders"),
        page(2, "The exam is on this date: Oct 12. Quiz date Oct 19. Exam schedule posted.",
             title="Schedule"),
        embedder=FakeEmbedder())
    assert [p.key for p in index.search("exam date", mode="exact")] == ["FAKE-101/Page/2", "FAKE-101/Page/1"]
    assert [p.key for p in index.search("exam date", mode="meaning")][0] == "FAKE-101/Page/2"

    hits = index.search("exam date")

    assert [p.key for p in hits] == ["FAKE-101/Page/1", "FAKE-101/Page/2"]
    assert hits[1].score > hits[0].score  # it really is the phrase rule that put page 1 first


def test_a_result_found_both_ways_says_so_and_keeps_its_keyword_snippet(tmp_path):
    index = index_with(tmp_path, page(1, EXAM, title="Exam 1 date"), embedder=FakeEmbedder())
    (hit,) = index.search("exam date")
    assert hit.match == MATCH_BOTH
    assert hit.snippet == index.search("exam date", mode="exact")[0].snippet


def test_exact_mode_gives_the_keyword_results_unchanged(tmp_path):
    items = [page(i, f"Exam {i} is on Oct {i}. Bring a pencil.") for i in range(1, 6)]
    with_model = index_with(tmp_path / "a", *items, embedder=FakeEmbedder())
    without = index_with(tmp_path / "b", *items)
    exact = with_model.search("exam pencil", mode="exact")
    assert [(p.key, p.snippet, p.score) for p in exact] == \
        [(p.key, p.snippet, p.score) for p in without.search("exam pencil", mode="exact")]
    assert all(p.match == MATCH_EXACT for p in exact)


def test_a_question_the_archive_cannot_answer_still_gets_nothing(tmp_path):
    index = index_with(tmp_path, page(1, EXAM), page(2, LONG_BODY), embedder=FakeEmbedder())
    assert index.search("where to buy a parking permit") == []
    assert index.search("where to buy a parking permit", mode="meaning") == []


@pytest.mark.parametrize("query", ["", "   ", '"', "AND", "' OR 1=1 --", '"; DROP TABLE docs; --',
                                   "NOT", "*", "exam*"])
@pytest.mark.parametrize("mode", ["hybrid", "meaning", "exact"])
def test_odd_queries_never_crash_and_leave_the_index_intact(tmp_path, query, mode):
    index = index_with(tmp_path, page(1, EXAM), embedder=FakeEmbedder())
    results = index.search(query, mode=mode)
    assert isinstance(results, list)
    assert index.search("Oct 12", mode="exact")  # the keyword index is still there
    assert VectorIndex(tmp_path / "index.db").passage_count() == 1  # and the vectors


def test_an_unknown_mode_is_refused(tmp_path):
    with pytest.raises(ValueError, match="mode must be one of"):
        SearchIndex(tmp_path / "index.db").search("exam", mode="fuzzy")


def test_with_no_vector_index_hybrid_falls_back_to_keyword_search_and_says_why(tmp_path):
    index = index_with(tmp_path, page(1, EXAM))  # keyword only, nothing embedded
    index = SearchIndex(index.index_path, embedder=FakeEmbedder())
    hits = index.search("Oct 12")
    assert [h.match for h in hits] == [MATCH_EXACT]
    assert "no index yet" in index.meaning_off_reason()
    assert index.search("when is the midterm") == []


def test_without_the_model_search_is_keyword_only_and_says_why(tmp_path):
    index = index_with(tmp_path, page(1, EXAM))
    index = SearchIndex(index.index_path, embedder=None)
    assert [h.match for h in index.search("Oct 12")] == [MATCH_EXACT]
    assert index.search("Oct 12", mode="meaning") == []
    assert index.meaning_off_reason()  # one line saying it is off


def test_a_model_that_fails_on_a_query_still_gives_the_keyword_results(tmp_path):
    embedder = FakeEmbedder()
    index = index_with(tmp_path, page(1, EXAM), embedder=embedder)

    def broken(text):
        raise RuntimeError("onnx said no")

    embedder.embed_query = broken
    assert [h.match for h in index.search("Oct 12")] == [MATCH_EXACT]
    assert index.meaning_off_reason() == "Search by meaning failed on that search: onnx said no"


def test_the_query_is_embedded_by_the_local_embedder_only(tmp_path):
    embedder = FakeEmbedder()
    index = index_with(tmp_path, page(1, EXAM), embedder=embedder)
    index.search("when is the midterm")
    assert embedder.queries == ["when is the midterm"]


@pytest.mark.parametrize("numpy_installed", [True, False])
def test_hybrid_search_over_five_thousand_passages_is_under_one_second(tmp_path, monkeypatch,
                                                                       numpy_installed):
    """NFR-04 with search by meaning on, with NumPy (it comes with fastembed) and without it."""
    embedder = FakeEmbedder()
    index = SearchIndex(tmp_path / "index.db", embedder=embedder)
    index.add_item(page(0, "Topic 0."))  # makes the tables
    db = sqlite3.connect(index.index_path)  # one connection for 5,000 rows keeps the setup quick
    with db:
        db.executemany("insert into docs (key, course, title, body, item_id, path) values (?, ?, ?, ?, ?, ?)",
                       [(f"FAKE-101/Page/{i}", "FAKE-101", f"Topic {i}",
                         f"Mitochondria give cell {i} energy.", i, f"p/{i}.md")
                        for i in range(1, 5000)])
    db.close()
    VectorIndex(index.index_path).update(embedder)
    assert VectorIndex(index.index_path).passage_count() == 5000
    if not numpy_installed:
        real_import = builtins.__import__

        def no_numpy(name, *args, **kwargs):
            if name == "numpy":
                raise ImportError("no numpy")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_numpy)
    start = time.perf_counter()
    hits = index.search("organelle energy")  # no item has "organelle": found by meaning
    assert time.perf_counter() - start < 1.0
    assert hits


def test_similarities_are_cosines_with_numpy_or_plain_python():
    """Both branches of _similarities() give the cosine; the NumPy one runs when NumPy is
    installed (fastembed brings it), the plain one always."""
    query = semantic._normalized([1.0, 2.0, 3.0])
    blobs = [semantic._normalized(v).tobytes() for v in ([1, 2, 3], [3, 2, 1], [0, 0, 1])]
    expected = [1.0, 10 / 14, 3 / 14 ** 0.5]
    real_import = builtins.__import__

    def no_numpy(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError
        return real_import(name, *args, **kwargs)

    builtins.__import__ = no_numpy
    try:
        assert semantic._similarities(query, blobs) == pytest.approx(expected, abs=1e-6)
        assert semantic._similarities(query, []) == []
    finally:
        builtins.__import__ = real_import
    assert semantic._similarities(query, blobs) == pytest.approx(expected, abs=1e-6)
    assert semantic._similarities(query, []) == []


# ================================================================ S3-13d the CLI


def test_canvas_getter_search_is_hybrid_and_labels_how_each_result_matched(monkeypatch, tmp_path, capsys):
    embedder = FakeEmbedder()
    user = cli_user(monkeypatch, tmp_path, embedder)
    index_with(user.storage_path, page(1, EXAM, title="Exam 1 date"), embedder=embedder)

    assert cli.main(["search", "when is the midterm"]) == 0

    out = capsys.readouterr().out
    assert "[FAKE-101 / Exam 1 date]  (similar meaning)" in out
    assert "Search by meaning is off" not in out


def test_canvas_getter_search_exact_is_keyword_only(monkeypatch, tmp_path, capsys):
    embedder = FakeEmbedder()
    user = cli_user(monkeypatch, tmp_path, embedder)
    index_with(user.storage_path, page(1, EXAM, title="Exam 1 date"), embedder=embedder)

    assert cli.main(["search", "--exact", "when is the midterm"]) == 0
    assert capsys.readouterr().out.strip() == "Nothing in your archive matches that."
    assert cli.main(["search", "--exact", "Oct 12"]) == 0
    out = capsys.readouterr().out
    assert "[FAKE-101 / Exam 1 date]\n" in out and "(exact words)" not in out


def test_canvas_getter_search_meaning_with_the_model_off_says_why_and_fails(monkeypatch, tmp_path, capsys):
    user = cli_user(monkeypatch, tmp_path, None)
    index_with(user.storage_path, page(1, EXAM, title="Exam 1 date"))
    assert cli.main(["search", "--meaning", "when is the midterm"]) == 1
    out = capsys.readouterr().out
    assert "Nothing in your archive matches that." in out and INSTALL_HINT in out


def test_canvas_getter_search_without_the_model_shows_keyword_results_and_one_line(monkeypatch, tmp_path, capsys):
    user = cli_user(monkeypatch, tmp_path, None)
    index_with(user.storage_path, page(1, EXAM, title="Exam 1 date"))
    assert cli.main(["search", "Oct 12"]) == 0
    out = capsys.readouterr().out
    assert "[FAKE-101 / Exam 1 date]\n" in out  # no label when only one kind of search ran
    assert out.strip().splitlines()[-1] == INSTALL_HINT


def test_search_flags_cannot_be_combined(monkeypatch, tmp_path):
    cli_user(monkeypatch, tmp_path, None)
    with pytest.raises(SystemExit):
        cli.main(["search", "--exact", "--meaning", "exam"])


# ================================================================ S3-13e the web page and the MCP connector


def web(tmp_path: Path, embedder):
    from canvas_getter.web.server import WebServer
    storage = tmp_path / "Canvas Getter"
    storage.mkdir(exist_ok=True)
    server = WebServer(storage, embedder=embedder)
    return server, server.app.test_client()


def test_the_web_page_finds_a_result_by_meaning_with_a_link_and_its_match_kind(tmp_path):
    embedder = FakeEmbedder()
    server, client = web(tmp_path, embedder)
    index_with(server.storage_path, page(1, EXAM, title="Exam 1 date", course="BIO-110"), embedder=embedder)

    body = client.get(f"/{server.secret}/search?q=when+is+the+midterm").data.decode()

    assert "Exam 1 date" in body and "BIO-110" in body
    # S3-11 quotes each part of a link, so a space is %20 (and a # or ? cannot break it)
    assert f'href="/{server.secret}/item/BIO-110/pages/Exam%201%20date-1.md"' in body
    assert '<span class="match">similar meaning</span>' in body
    assert 'name="exact"' in body and "Exact words only" in body
    assert '<p class="meaning-note">' not in body


def test_the_web_exact_words_toggle_gives_keyword_only_results(tmp_path):
    embedder = FakeEmbedder()
    server, client = web(tmp_path, embedder)
    index_with(server.storage_path, page(1, EXAM, title="Exam 1 date"), embedder=embedder)

    body = client.get(f"/{server.secret}/search?q=when+is+the+midterm&exact=1").data.decode()
    assert "Nothing in your archive matches that." in body
    assert 'value="1" checked' in body  # the box stays ticked

    body = client.get(f"/{server.secret}/search?q=Oct+12&exact=1").data.decode()
    assert "Exam 1 date" in body and 'class="match"' not in body


def test_the_web_page_says_when_search_by_meaning_is_off(tmp_path):
    server, client = web(tmp_path, None)
    index_with(server.storage_path, page(1, EXAM, title="Exam 1 date"))
    body = client.get(f"/{server.secret}/search?q=Oct+12").data.decode()
    assert "Exam 1 date" in body
    assert '<p class="meaning-note">Showing exact-word matches only.' in body
    assert '<span class="match">' not in body  # no label when only keyword search ran


def test_a_meaning_snippet_with_html_is_shown_as_text_on_the_web_page(tmp_path):
    embedder = FakeEmbedder()
    server, client = web(tmp_path, embedder)
    evil = Announcement(item_id=9, title="Exam 1 date", course_code="BIO-110",
                        local_path="BIO-110/announcements/x-9.md",
                        body="Exam date: Oct 12. &lt;script&gt;exam&lt;/script&gt;")
    index_with(server.storage_path, evil, embedder=embedder)
    body = client.get(f"/{server.secret}/search?q=when+is+the+midterm").data.decode()
    assert "Exam 1 date" in body
    assert '<span class="match">similar meaning</span>' in body
    assert "<script>exam" not in body  # S2-09: shown as text, never run


def test_the_mcp_search_tool_returns_the_passage_found_by_meaning_with_its_source(tmp_path):
    embedder = FakeEmbedder()
    archive = tmp_path / "Canvas Getter"
    index_with(archive, page(1, EXAM, title="Exam 1 date"), embedder=embedder)
    connector = AiConnector(archive, embedder=embedder)

    (hit,) = connector.search("when is the midterm")

    assert hit["source"] == "FAKE-101 / Exam 1 date"
    assert hit["path"] == "FAKE-101/pages/Exam 1 date-1.md"
    assert hit["match"] == MATCH_MEANING and EXAM in hit["snippet"]
    assert connector.search("when is the midterm", exact=True) == []
    assert connector.search("where to buy a parking permit") == []  # still no padding


def test_the_mcp_search_tool_offers_the_exact_flag():
    import mcp.types as mcp_types  # a required dependency (pyproject.toml)

    tools = {t.name: t for t in AiConnector._tool_schemas(mcp_types)}
    schema = tools["search"].model_dump(by_alias=True)["inputSchema"]
    assert schema["properties"]["exact"]["type"] == "boolean"
    assert schema["required"] == ["query"]


# ================================================================ S3-13f the evaluation set


@pytest.fixture(scope="module")
def fake_eval(tmp_path_factory):
    path = tmp_path_factory.mktemp("eval") / "index.db"
    return evalset.build(path, FakeEmbedder())


def test_the_evaluation_set_is_hand_written_and_complete():
    kinds = [q.kind for q in evalset.QUERIES]
    assert len(evalset.ITEMS) == 30 and len(evalset.QUERIES) == 30
    assert {"paraphrase", "exact", "none"} == set(kinds)
    assert len({item_key(i) for i in evalset.ITEMS}) == 30


def test_with_the_fake_model_hybrid_beats_keyword_on_paraphrases(fake_eval):
    keyword = evalset.evaluate(fake_eval, "exact", ("paraphrase",))
    hybrid = evalset.evaluate(fake_eval, "hybrid", ("paraphrase",))
    assert hybrid["recall@5"] > keyword["recall@5"]
    assert hybrid["recall@5"] >= HYBRID_RECALL_FLOOR_FAKE


def test_with_the_fake_model_hybrid_is_as_good_as_keyword_on_exact_terms(fake_eval):
    keyword = evalset.evaluate(fake_eval, "exact", ("exact",))
    hybrid = evalset.evaluate(fake_eval, "hybrid", ("exact",))
    assert hybrid["recall@5"] >= keyword["recall@5"] and hybrid["mrr"] >= keyword["mrr"]


def test_with_the_fake_model_no_answer_queries_get_nothing(fake_eval):
    assert evalset.evaluate(fake_eval, "hybrid")["none_with_results"] == 0


def test_the_evaluation_script_prints_the_numbers():
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "eval_search.py"), "--fake"],
                         capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert run.returncode == 0, run.stderr
    for words in ("recall@5", "MRR", "paraphrase", "exact", "hybrid", "highest score of a no-answer query"):
        assert words in run.stdout


@pytest.mark.real_model
def test_with_the_real_model_hybrid_beats_keyword_and_keeps_the_floor(tmp_path):
    """Needs `canvas-getter semantic download` (fastembed is part of Canvas Getter). CI runs it in its semantic
    job; locally: `pytest -m real_model --no-cov`."""
    embedder, reason = semantic.load_embedder()
    assert embedder is not None, reason
    index = evalset.build(tmp_path / "index.db", embedder)
    keyword = evalset.evaluate(index, "exact", ("paraphrase",))
    hybrid = evalset.evaluate(index, "hybrid", ("paraphrase",))
    assert hybrid["recall@5"] > keyword["recall@5"]
    assert evalset.evaluate(index, "hybrid", ("exact",))["recall@5"] >= \
        evalset.evaluate(index, "exact", ("exact",))["recall@5"]
    assert evalset.evaluate(index, "hybrid")["recall@5"] >= HYBRID_RECALL_FLOOR
    assert evalset.evaluate(index, "hybrid")["none_with_results"] == 0
