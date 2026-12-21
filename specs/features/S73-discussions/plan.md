# S73 Discussions sync: plan

All paths under `code/backend/` unless they start with `docs/`, `features/` or `specs/`.

## Files changed

- `src/canvas_getter/models.py`: new `DiscussionReply` dataclass and new `Discussion(CourseItem)`,
  both with defaults so nothing else in `models.py` changes (allowed addition per AGENTS.md
  section 3). `Discussion.to_text()` renders the topic message and its replies as indented
  markdown, keeping the thread; a blocked topic renders its message plus a "replies not available"
  line. A module helper `_reply_lines()` does the indenting.
- `src/canvas_getter/canvas_connection.py`: discussions are read inside `get_course_items`, as a new
  Step 3b between modules and files, so they ride the existing part-result / blocked-tab / retry
  machinery.
  - `_discussions()`: the course's own topics (`get_discussion_topics`), skipping any topic with
    `is_announcement` set (those sync as `Announcement`s already), then group discussions.
  - `_group_discussions()`: lists the student's groups (`get_groups`), reads each group's topics.
  - `_one_discussion()`: builds one `Discussion` from a topic, fetching its threaded replies with
    `get_full_discussion_topic()` (`GET .../discussion_topics/:id/view`). A topic Canvas marks
    `locked_for_user`, or whose view answers 403/404, is marked `blocked` with a reason; its own
    message is still kept.
  - `_discussion_replies()`: turns the view's nested entries into `DiscussionReply`s, keeping
    nesting; a deleted entry drops out but keeps its surviving replies; a missing author is "".
  - `_discussion_html()`: all the HTML of a topic and its replies, fed into the existing file
    scan so inline `/files/<id>` attachments download like any other file.
  - New reason constant `REPLIES_HIDDEN_REASON`.
- `src/canvas_getter/sync.py`: the item loop already saves any non-`CourseFile` item through
  `_save_text`, so a `Discussion` is saved and indexed with no new branch. One added line: a
  blocked discussion is also recorded in the report
  (`record_missed(f"{title} (replies)", reason)`) so it is reported honestly (FR-04).
- `tests/fakes.py`: `FakeReply`, `FakeDiscussion`, `FakeGroup`; `FakeCourse.discussion()` and
  `.group()`; `"discussions"` added to the tabs that can be `block()`ed; routes for
  `/discussion_topics`, `/discussion_topics/:id/view`, course `/groups`, and
  `/api/v1/groups/:id/discussion_topics[/view]`.
- `tests/test_s73_discussions.py` (new): the story's tests.
- `features/discussions_sync.feature` (new): the behaviour spec.
- `docs/TraceabilityMatrix.md`: rows for the new feature file and the new test file.

## Deliberately not changed

- The coverage report's table columns (`PARTS` in `coverage_report.py`) stay as they are: adding
  a "discussions" column would change S2-04's output and its test, which is another story's lane.
  Blocked discussions are still reported honestly through `report.missed` (the Problems section).
  Changing the coverage table to add discussion columns would be a separate, team-agreed change.

## Failure modes

- Discussions tab switched off: the topic list answers 403 -> recorded blocked, rest syncs.
- A single topic's replies hidden until you post: `locked_for_user` or a 403 on the view -> that
  one topic is blocked (message kept), other topics unaffected.
- Canvas unreachable mid-read: handled by the existing retry/`CanvasUnreachable` path; a part that
  keeps failing is recorded as an error, same as every other part.
- A group with no topics: contributes nothing, not an error.
