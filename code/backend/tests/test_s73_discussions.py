"""#73 Discussions sync: course and group discussion topics, with their replies, downloaded
like every other item (FR-03, FR-04). GET only.

- A topic's own message and every reply (threaded) are saved to a .md and the search index, so a
  phrase only a classmate wrote is found.
- Group discussions sync too: the student's groups are listed, then each group's topics the same
  way. The saved topic says which group it came from.
- A topic that hides replies until the student posts, or a switched-off Discussions tab, is kept
  as far as it can be (the topic message) and reported; the rest of the course still syncs.
- Announcements are discussion topics with is_announcement set; they already sync as Announcements
  and must not be saved a second time as discussions.
- Classmates' replies are stored as sent (their HTML). Leaving them out of an export is #74's job.
Spec: specs/features/S73-discussions/
"""

from pathlib import Path

import pytest

from canvas_getter.canvas_connection import REPLIES_HIDDEN_REASON
from canvas_getter.models import Discussion, DiscussionReply
from canvas_getter.search_index import SearchIndex
from fakes import FakeCanvas, text_pdf, word_file


@pytest.fixture
def fc():
    with FakeCanvas() as canvas:
        yield canvas


def discussions_dir(archive: Path) -> Path:
    return archive / "FAKE-101" / "discussions"


# ---------------------------------------------------------------- Discussion.to_text()


def test_to_text_holds_the_topic_message_and_its_replies_in_thread_order():
    reply = DiscussionReply(author="Bo", posted_at=None, body="Top-level thought",
                            replies=[DiscussionReply(author="Cy", posted_at=None, body="A nested answer")])
    d = Discussion(item_id=1, title="Week 1", course_code="FAKE-101", body="Discuss chapter one.",
                   replies=[reply])

    text = d.to_text()

    assert "# Week 1" in text
    assert "Discuss chapter one." in text
    assert "Bo" in text and "Top-level thought" in text
    assert "Cy" in text and "A nested answer" in text
    # the nested answer is indented deeper than its parent (kept in its thread)
    parent_line = next(line for line in text.splitlines() if "Top-level thought" in line)
    child_line = next(line for line in text.splitlines() if "A nested answer" in line)
    assert len(child_line) - len(child_line.lstrip()) > len(parent_line) - len(parent_line.lstrip())


def test_to_text_of_a_blocked_topic_keeps_the_message_and_says_replies_are_unavailable():
    d = Discussion(item_id=1, title="Private", course_code="FAKE-101", body="Post first to see.",
                   blocked=True, blocked_reason=REPLIES_HIDDEN_REASON)

    text = d.to_text()

    assert "Post first to see." in text
    assert REPLIES_HIDDEN_REASON in text


def test_to_text_names_the_group_for_a_group_topic():
    d = Discussion(item_id=1, title="Standup", course_code="FAKE-101", body="How is it going?",
                   group_name="Team Rocket")

    assert "Team Rocket" in d.to_text()


# ---------------------------------------------------------------- a course topic in a sync


def test_a_course_topic_is_saved_with_its_message_and_replies(fc, archive):
    c = fc.course(1)
    topic = c.discussion("Week 1 reading", "<p>What stood out?</p>")
    topic.reply("Alex", "<p>The second chapter changed my mind</p>")

    fc.sync(archive)

    (saved,) = discussions_dir(archive).glob("*.md")
    text = saved.read_text(encoding="utf-8")
    assert "What stood out?" in text
    assert "The second chapter changed my mind" in text


def test_a_phrase_only_a_classmate_wrote_is_found_by_search(fc, archive):
    c = fc.course(1)
    topic = c.discussion("Lab help", "<p>Ask here.</p>")
    topic.reply("Jordan", "<p>Remember to free the allocated buffer afterwards</p>")

    fc.sync(archive)

    passages = SearchIndex(archive / "index.db").search("free the allocated buffer")
    assert any("discussions" in p.item.local_path for p in passages)


def test_nested_replies_keep_their_thread_in_the_saved_file(fc, archive):
    c = fc.course(1)
    topic = c.discussion("Design debate", "<p>Monolith or services?</p>")
    first = topic.reply("Sam", "<p>I favour a monolith to start</p>")
    topic.reply("Lee", "<p>Agreed, splitting later is cheaper than merging</p>", to=first)

    fc.sync(archive)

    text = next(discussions_dir(archive).glob("*.md")).read_text(encoding="utf-8")
    parent = next(line for line in text.splitlines() if "favour a monolith" in line)
    child = next(line for line in text.splitlines() if "splitting later" in line)
    assert len(child) - len(child.lstrip()) > len(parent) - len(parent.lstrip())


def test_an_anonymous_reply_is_saved_without_inventing_a_name(fc, archive):
    c = fc.course(1)
    topic = c.discussion("Anonymous feedback", "<p>Say anything.</p>")
    topic.reply("", "<p>The pacing was too fast</p>")  # Canvas gave no name

    fc.sync(archive)

    text = next(discussions_dir(archive).glob("*.md")).read_text(encoding="utf-8")
    assert "The pacing was too fast" in text
    assert "unknown" in text  # a missing name renders as "unknown", never a guessed one


# ---------------------------------------------------------------- group discussions


def test_a_group_topic_is_saved_and_says_which_group_it_came_from(fc, archive):
    c = fc.course(1)
    group = c.group("Team Rocket")
    topic = group.discussion("Sprint plan", "<p>Who takes the parser?</p>")
    topic.reply("Robin", "<p>I will take the parser this week</p>")

    fc.sync(archive)

    files = list(discussions_dir(archive).glob("*.md"))
    group_file = next(f for f in files if "Team Rocket" in f.read_text(encoding="utf-8"))
    text = group_file.read_text(encoding="utf-8")
    assert "Who takes the parser?" in text
    assert "I will take the parser this week" in text


def test_a_group_with_no_discussions_adds_nothing_and_is_not_an_error(fc, archive):
    c = fc.course(1)
    c.group("Empty Team")  # no topics
    c.discussion("Course topic", "<p>Only this one.</p>")

    report = fc.sync(archive)

    assert len(list(discussions_dir(archive).glob("*.md"))) == 1
    assert report.missed == []


# ---------------------------------------------------------------- blocked topic / tab


def test_a_topic_that_hides_replies_keeps_its_message_and_is_reported(fc, archive):
    c = fc.course(1)
    c.discussion("Graded post", "<p>Post before you can read others.</p>", blocked=True)

    report = fc.sync(archive)

    (saved,) = discussions_dir(archive).glob("*.md")
    assert "Post before you can read others." in saved.read_text(encoding="utf-8")
    assert any("Graded post" in what and REPLIES_HIDDEN_REASON in reason
               for what, reason in report.missed)


def test_a_blocked_topic_never_requests_its_replies(fc, archive):
    c = fc.course(1)
    c.discussion("Graded post", "<p>Post first.</p>", blocked=True)

    fc.sync(archive)

    assert not any(p.endswith("/view") for _, p in fc.requests)


def test_a_switched_off_discussions_tab_does_not_stop_the_rest_of_the_course(fc, archive):
    c = fc.course(1).block("discussions")
    c.assignment("Homework 1")
    c.file("notes.pdf", text_pdf("Readable notes"))

    report = fc.sync(archive)

    assert isinstance(report.missed, list)  # the sync finished
    (good,) = (archive / "FAKE-101" / "files").glob("notes*.pdf")
    assert good.with_name(good.name + ".md").exists()  # the rest of the course still synced
    assert list((archive / "FAKE-101" / "assignments").glob("*.md"))


# ---------------------------------------------------------------- announcements not synced twice


def test_an_announcement_is_not_saved_again_as_a_discussion(fc, archive):
    c = fc.course(1)
    c.announcement("Exam moved")
    # The same notice shows up in the discussion_topics list flagged is_announcement.
    c.discussion("Exam moved", "<p>Now on Friday.</p>", is_announcement=True)

    fc.sync(archive)

    assert list((archive / "FAKE-101" / "announcements").glob("*.md"))
    assert not discussions_dir(archive).exists() or list(discussions_dir(archive).glob("*.md")) == []


# ---------------------------------------------------------------- attachments and GET-only


def test_a_file_linked_inside_a_reply_downloads_like_any_other_file(fc, archive):
    c = fc.course(1)
    handout = c.file("handout.pdf", text_pdf("The rubric is attached"), listed=False)
    topic = c.discussion("Project", "<p>See the rubric.</p>")
    topic.reply("TA", f'<p>Rubric: <a href="/files/{handout.file_id}/download">here</a></p>')

    fc.sync(archive)

    (saved,) = (archive / "FAKE-101" / "files").glob("handout*.pdf")
    assert saved.read_bytes() == handout.data  # the attachment was downloaded, like any file


def test_syncing_discussions_sends_only_get_requests(fc, archive):
    c = fc.course(1)
    group = c.group("Team")
    group.discussion("G", "<p>hi</p>").reply("Pat", "<p>hello</p>")
    c.discussion("C", "<p>hi</p>").reply("Sam", "<p>hey</p>")

    fc.sync(archive)  # FakeCanvas raises if Canvas Getter ever sends a non-GET request

    assert all(method == "GET" for method, _ in fc.requests)
    assert any(p.endswith("/discussion_topics") for _, p in fc.requests)
    assert any("/groups" in p for _, p in fc.requests)


def test_a_word_file_linked_inside_a_topic_message_is_downloaded(fc, archive):
    c = fc.course(1)
    doc = c.file("brief.docx", word_file("Project brief body"), listed=False)
    c.discussion("Kickoff", f'<p>Read the <a href="/files/{doc.file_id}/download">brief</a>.</p>')

    fc.sync(archive)

    (saved,) = (archive / "FAKE-101" / "files").glob("brief*.docx")
    md = saved.with_name(saved.name + ".md")
    assert "Project brief body" in md.read_text(encoding="utf-8")
