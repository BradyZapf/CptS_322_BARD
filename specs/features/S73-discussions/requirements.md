# S73 Discussions sync: requirements

**Covers:** FR-03, FR-04

**Issue:** #73. Scope agreed with the team before building (recorded on the issue).

**User story.** As a student, I want my course and group discussions downloaded with their
replies and threading, so that my archive holds the whole conversation, not just my own posts.

**Gherkin:** `features/discussions_sync.feature`

**Depends on / provides.**
- Reads: nothing new from other stories.
- Provides: a new `Discussion` item kind and `DiscussionReply`, both added to `models.py` with
  defaults (no existing field or type changed). Saved under each course's `discussions/` folder
  and added to the search index, same as a page or an announcement.

## Acceptance criteria

- Every course discussion topic is downloaded: its own opening message (the author's HTML, kept
  as sent), its replies, and the replies to those replies, kept in their thread.
- Each topic gets a `.md` copy under the course's `discussions/` folder and is added to the
  search index, so a phrase only a classmate wrote is found by search.
- Group discussions are downloaded too: the student's groups in the course are listed, then each
  group's topics are read the same way. A saved group topic says which group it came from.
- A reply whose author Canvas did not name (an anonymous discussion) is saved without a guessed
  name.
- A topic that hides its replies until the student posts (Canvas marks it locked), or a
  switched-off Discussions tab, is kept as far as it can be (the topic's own message is still
  saved) and reported in the coverage report with a reason; the rest of the course still syncs.
- Announcements are not synced twice. Canvas sends announcements as discussion topics with
  `is_announcement` set; those are skipped here, because they already sync as `Announcement`s.
- Attachments inside a topic or a reply download like any other file: an inline
  `/files/<id>` link is collected by the existing file scan and saved under the course's
  `files/` folder, with its `.md` text copy for PDF and Word.
- GET requests to Canvas only. A test fails if the sync ever sends a non-GET request.
- Classmates' replies are stored and searchable. Leaving them out of an export, and replacing
  names with "Student A", "Student B" when included, belongs to #74, not this story.

## Out of scope (noted, not built here)

- Export anonymisation of classmates' replies: issue #74.
- Posting, rating or marking entries read: Canvas Getter is read-only, so none of those are ever
  called.
