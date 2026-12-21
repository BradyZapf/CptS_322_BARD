"""S3-13f. A hand-written evaluation set for search: made-up courses, items and queries (mission
rule 7: no real coursework). Used by scripts/eval_search.py to compare keyword, meaning and
hybrid search with numbers, and by test_s3_13_semantic_search.py as a regression test.

Each query says which items should come back:
- "paraphrase": the right item shares none of the query's words, so keyword search misses it
- "exact": the query uses the item's own words, so keyword search already finds it
- "none": nothing in the archive answers it; every search should return nothing
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from canvas_getter.models import Announcement, Assignment, CourseItem, Page
from canvas_getter.search_index import SearchIndex, item_key
from canvas_getter.semantic import Embedder, VectorIndex

BIO, SWE, HIST = "BIO-110", "CPTS-322", "HIST-105"


def _page(course: str, i: int, title: str, body: str) -> Page:
    return Page(item_id=i, title=title, course_code=course, body=body,
                local_path=f"{course}/pages/{title}-{i}.md")


def _ann(course: str, i: int, title: str, body: str) -> Announcement:
    return Announcement(item_id=i, title=title, course_code=course, body=body,
                        local_path=f"{course}/announcements/{title}-{i}.md")


def _asg(course: str, i: int, title: str, body: str) -> Assignment:
    return Assignment(item_id=i, title=title, course_code=course, description=body,
                      local_path=f"{course}/assignments/{title}-{i}.md")


ITEMS: list[CourseItem] = [
    # BIO-110: introductory biology
    _ann(BIO, 1, "Exam 1 date", "Exam 1 is on Oct 12 in the usual lecture hall. Bring a pencil."),
    _page(BIO, 2, "Syllabus", "<h2>Grading</h2><p>Labs count for 30 percent, exams for 50 percent "
                              "and quizzes for 20 percent.</p><h2>Late work</h2><p>Lab reports handed "
                              "in after the deadline lose ten points per day.</p>"),
    _page(BIO, 3, "Office hours", "Dr. Reyes is in Abelson 201 on Tuesdays from 2 to 4."),
    _page(BIO, 4, "Cell structure notes", "Mitochondria produce most of the cell's ATP. The "
                                          "nucleus stores DNA. Ribosomes build proteins."),
    _asg(BIO, 5, "Lab 3 report", "Write up the osmosis experiment with potato slices in salt "
                                 "water. Include a graph of mass change."),
    _page(BIO, 6, "Photosynthesis", "Plants capture sunlight in chloroplasts and turn carbon "
                                    "dioxide and water into glucose, releasing oxygen."),
    _ann(BIO, 7, "Lab safety", "Goggles and closed-toe shoes are required in the lab at all "
                               "times. No food or drink near the benches."),
    _page(BIO, 8, "Genetics review", "Each parent passes one allele to the offspring. A Punnett "
                                     "square predicts the ratio of traits."),
    _asg(BIO, 9, "Reading quiz 4", "Read chapter 9 on enzymes before Thursday's quiz."),
    _page(BIO, 10, "Textbook", "The required book is Campbell Biology, 12th edition. A used copy "
                               "is fine."),
    # CPTS-322: software engineering
    _page(SWE, 11, "Team project overview", "Teams of four build a web application over the "
                                            "semester and present a demo in the last week."),
    _asg(SWE, 12, "Sprint 2 report", "Submit the burndown chart, the retrospective notes and "
                                     "the link to your release tag."),
    _page(SWE, 13, "Git workflow", "Create a feature branch for every story, open a pull request, "
                                   "and get one review before merging into main."),
    _ann(SWE, 14, "Class cancelled Friday", "There is no lecture this Friday; use the time to "
                                           "meet with your team."),
    _page(SWE, 15, "Testing guide", "Write unit tests with pytest. Every bug fix comes with a "
                                    "test that fails before the fix."),
    _page(SWE, 16, "UML diagrams", "Draw the class diagram and the sequence diagram before you "
                                   "write the code."),
    _asg(SWE, 17, "Requirements document", "List the functional and non-functional "
                                           "requirements and trace each one to a test."),
    _page(SWE, 18, "Grading policy", "Each sprint is graded by the team, with peer evaluations "
                                     "adjusting individual marks by up to 15 percent."),
    _ann(SWE, 19, "Final presentation schedule", "Demos run December 8 to 10; sign up for a "
                                                 "twenty-minute slot on the sheet."),
    _page(SWE, 20, "Code review checklist", "Check names, error handling, tests and that the "
                                            "change does one thing."),
    # HIST-105: world history
    _page(HIST, 21, "Week 3 reading", "The fall of the Western Roman Empire in 476 ended "
                                      "centuries of rule from Rome."),
    _asg(HIST, 22, "Essay 1", "Write 1500 words on the causes of the French Revolution. Cite at "
                              "least three primary sources."),
    _page(HIST, 23, "Citation guide", "Use Chicago style footnotes for every source you quote "
                                      "or paraphrase."),
    _ann(HIST, 24, "Essay deadline moved", "Essay 1 is now accepted until Monday at midnight."),
    _page(HIST, 25, "Industrial Revolution", "Steam engines and factories transformed Britain's "
                                             "economy in the late 1700s."),
    _page(HIST, 26, "Cold War", "The United States and the Soviet Union competed for influence "
                                "without fighting directly, from 1947 to 1991."),
    _asg(HIST, 27, "Map quiz", "Label the countries of Europe as they stood in 1914."),
    _page(HIST, 28, "Attendance", "Missing more than three discussion sections lowers the "
                                  "participation grade."),
    _page(HIST, 29, "Silk Road", "Merchants carried silk, spices and ideas between China and "
                                 "the Mediterranean."),
    _page(HIST, 30, "Writing center", "Free tutors in the library read drafts and help with "
                                      "structure and grammar."),
]


@dataclass(frozen=True)
class Query:
    text: str
    kind: str  # "paraphrase", "exact" or "none"
    expected: frozenset[str]  # item keys that should come back (empty for "none")


def _key(course: str, kind: type, i: int) -> str:
    return f"{course}/{kind.__name__}/{i}"


def _q(text: str, kind: str, *keys: str) -> Query:
    return Query(text, kind, frozenset(keys))


QUERIES: list[Query] = [
    # paraphrases: no word of the query is in the right item
    _q("when is the midterm", "paraphrase", _key(BIO, Announcement, 1)),
    _q("penalty for submitting late", "paraphrase", _key(BIO, Page, 2)),
    _q("where can I find the professor", "paraphrase", _key(BIO, Page, 3)),
    _q("energy powerhouse organelle", "paraphrase", _key(BIO, Page, 4)),
    _q("how do leaves make food from light", "paraphrase", _key(BIO, Page, 6)),
    _q("protective eyewear rules", "paraphrase", _key(BIO, Announcement, 7)),
    _q("inheritance of genes from mom and dad", "paraphrase", _key(BIO, Page, 8)),
    _q("which book should I buy", "paraphrase", _key(BIO, Page, 10)),
    _q("version control branching steps", "paraphrase", _key(SWE, Page, 13)),
    _q("is there lecture at the end of the week", "paraphrase", _key(SWE, Announcement, 14)),
    _q("how to check my program for bugs", "paraphrase", _key(SWE, Page, 15)),
    _q("when do we show our finished app", "paraphrase", _key(SWE, Announcement, 19)),
    _q("collapse of ancient Rome", "paraphrase", _key(HIST, Page, 21)),
    _q("how to format references", "paraphrase", _key(HIST, Page, 23)),
    _q("extension on the paper", "paraphrase", _key(HIST, Announcement, 24)),
    _q("rivalry between America and Russia", "paraphrase", _key(HIST, Page, 26)),
    _q("trade route to Asia", "paraphrase", _key(HIST, Page, 29)),
    _q("help with my writing", "paraphrase", _key(HIST, Page, 30)),
    # exact terms: the item's own words
    _q("osmosis", "exact", _key(BIO, Assignment, 5)),
    _q("Punnett square", "exact", _key(BIO, Page, 8)),
    _q("burndown chart", "exact", _key(SWE, Assignment, 12)),
    _q("pull request", "exact", _key(SWE, Page, 13)),
    _q("sequence diagram", "exact", _key(SWE, Page, 16)),
    _q("peer evaluations", "exact", _key(SWE, Page, 18)),
    _q("French Revolution", "exact", _key(HIST, Assignment, 22)),
    _q("steam engines", "exact", _key(HIST, Page, 25)),
    # nothing in the archive answers these
    _q("where to buy a parking permit", "none"),
    _q("cafeteria lunch menu", "none"),
    _q("basketball tryouts", "none"),
    _q("scholarship application", "none"),
]

MODES = ("exact", "meaning", "hybrid")
TOP_K = 5


def build(index_path: Path, embedder: Embedder) -> SearchIndex:
    """Put every evaluation item into a fresh index (keyword and vectors)."""
    index = SearchIndex(index_path, embedder=embedder)
    for item in ITEMS:
        index.add_item(item)
    VectorIndex(index_path).update(embedder)
    return index


def evaluate(index: SearchIndex, mode: str, kinds: tuple[str, ...] = ("paraphrase", "exact")) -> dict:
    """recall@5 and MRR over the queries of `kinds`, and how many "none" queries got results."""
    recalls, reciprocal_ranks = [], []
    for q in QUERIES:
        if q.kind not in kinds:
            continue
        keys = [p.key for p in index.search(q.text, limit=TOP_K, mode=mode)]
        recalls.append(len(q.expected & set(keys)) / len(q.expected))
        rank = next((i for i, k in enumerate(keys, start=1) if k in q.expected), None)
        reciprocal_ranks.append(1 / rank if rank else 0.0)
    false_hits = sum(1 for q in QUERIES if q.kind == "none" and index.search(q.text, mode=mode))
    n = len(recalls) or 1
    return {"recall@5": sum(recalls) / n, "mrr": sum(reciprocal_ranks) / n, "queries": len(recalls),
            "none_with_results": false_hits}


def highest_none_similarity(index_path: Path, embedder: Embedder) -> float:
    """The closest any "should find nothing" query came to a passage. min_similarity must stay
    above this, or those questions get unrelated passages."""
    best = 0.0
    keep = embedder.min_similarity
    try:
        embedder.min_similarity = -1.0  # see every score
        for q in QUERIES:
            if q.kind == "none":
                hits = VectorIndex(index_path).search(embedder, q.text, limit=1)
                if hits:
                    best = max(best, hits[0].similarity)
    finally:
        embedder.min_similarity = keep
    return best


def lowest_answer_similarity(index_path: Path, embedder: Embedder) -> float:
    """The lowest score a paraphrase query gave its right item. min_similarity must stay below
    this, or those answers are thrown away."""
    lowest = 1.0
    keep = embedder.min_similarity
    try:
        embedder.min_similarity = -1.0
        for q in QUERIES:
            if q.kind == "paraphrase":
                hits = VectorIndex(index_path).search(embedder, q.text, limit=len(ITEMS))
                scores = [h.similarity for h in hits if h.chunk.key in q.expected]
                if scores:
                    lowest = min(lowest, max(scores))
    finally:
        embedder.min_similarity = keep
    return lowest


assert all(k in {item_key(i) for i in ITEMS} for q in QUERIES for k in q.expected), "a query names no item"
