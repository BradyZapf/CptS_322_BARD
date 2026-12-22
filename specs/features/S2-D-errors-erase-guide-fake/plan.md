# S2-D Errors, connect, erase, guide file and test fake: plan

One section per item. Each engineer adds the section for their own item in that item's pull request.

## S2-14 Erase follow-ups

**Files**

- `code/backend/src/canvas_getter/user.py`: `delete_all_data()` gets its refusal message from a new `erase_refusal()`, which the CLI also calls. `_unsafe_reason()` refuses a `CANVAS_GETTER_HOME` that is a link. `erase_refusal()` is a helper like `load_connection()`, so it is not in the class diagram.
- `code/backend/src/canvas_getter/cli.py`: `erase` moves into its own `erase()` function, which returns the exit code.
- `code/backend/tests/test_s1_05_erase.py`: the tests.
- `docs/TraceabilityMatrix.md`: S2-14 added to the FR-10 row.

**How it works**

- `erase` calls `erase_refusal()` before showing the preview. An unsafe folder is refused without asking "Type yes". The message says nothing was removed, not even the saved token, and never says "could not be removed". `delete_all_data()` checks again, so the web page gets the same protection.
- A refusal keeps the token: a wrong `CANVAS_GETTER_HOME` gets fixed and erase is run again, and removing only the token would leave a half-done erase that looks finished.
- The revoke reminder is shown after a full erase, after a partial one and after a refusal, because removing the file never cancels the token in Canvas. It is not shown for "Nothing to erase" or when the user does not type yes.
- A `CANVAS_GETTER_HOME` that is a link is refused before it is resolved, with a message that names where it points. Erase never follows a link.
- `erase` exits with 1 after a refusal or an erase that is not complete, and with 0 otherwise.
- The .md copies (S2-10), the earlier copies (S2-19) and the guide file (S2-15) all live inside the archive folder, so removing that folder removes them. A test puts hand-made copies of each in the archive and checks that they are gone.

This covers all of [#14](https://github.com/BradyZapf/CptS_322_BARD/issues/14), including its "smaller" items (the link message and the exit code).

## S2-15 Guide file for the user's AI tool

**Files**

- `code/backend/src/canvas_getter/ai_guide.py` (new): `guide_text()` and `write_guide()`, plus `PRODUCT_NAME` and the command names as constants, `STATUS_MEANINGS` (one line per `FileStatus`) and `CONNECTOR_TOOLS`. A helper like `coverage_report.py`, so it is not in the class diagram.
- `code/backend/src/canvas_getter/sync.py`: one call to `write_guide()` at the end of `_sync_courses`, after the meaning index. Not on the early returns (rejected token, no course list), so a rejected token still saves nothing. The sequence diagram gets a `writeGuide()` step at the end (the PNG is not updated in this PR).
- `code/backend/src/canvas_getter/ai_connector.py`: docstring only (the guide exists now).
- `code/backend/tests/test_s2_d_guide_file.py` (new): the tests, using `FakeCanvas` through the real `CanvasConnection`.
- `docs/TraceabilityMatrix.md`: a row for the new test file.

**How it works**

- The text is fixed: built only from the constants, never from course names or coursework, so it holds no token and no coursework by construction, and the test checks both against fake data.
- `write_guide()` compares with the file on disk and writes only if it differs, through a temp file and `os.replace`, so a failed write keeps the old guide. The sync catches `OSError` from it, says so in the progress, and keeps the report.
- The guide sits at the archive root, which every reader of the archive skips (they read course folders only), so it never shows up as a course, a search hit or an export.

## S2-16 A test harness: one fake Canvas for every test

**Files**

- `code/backend/tests/fakes.py`: add `FakeCanvas` and the file builders. `FakeConnection` and `canvas_json_*()` stay as they are until PB-06 moves their tests over.
- `code/backend/tests/test_s2_d_fakes.py` (new): one short test per thing the harness can simulate.
- `docs/TraceabilityMatrix.md`: a row for the new test file.

No file under `code/backend/src/` changes.

**How it works**

- `FakeCanvas` is a context manager built on `responses` (already a dev dependency). While it is open, one callback answers every request from the courses the test described, so Canvas Getter runs its real `CanvasConnection` and canvasapi code.
- A test describes Canvas in code: `fc.course(n)`, then `.block(tab)`, `.page()`, `.file()`, `.module()`, `.assignment()` (and `.submit()` on it), `.announcement()`. `FakeFile.replace()` uploads a new version with a later timestamp.
- Errors: `fc.fail(status, path=None, times=None)` for 401, 403, 404, 429, 500 or `UNREACHABLE`, on one path or on every request, always or only the first `times` requests.
- Safety: a request that is not a GET, or goes to any host but `canvas.example.edu`, fails the test at once. A request to `/api/` without the fake's token gets a 401.
- Retry waits are recorded in `fc.waits` instead of slept, and the real `_sleep` is put back on exit.
- `text_pdf()`, `scanned_pdf()`, `locked_pdf()` and `word_file()` build the files in code with pypdf and python-docx. The two plain PDFs are written as raw PDF bytes. `locked_pdf()` uses RC4, so it needs no `cryptography` package.

**Not in this item**

- Submissions: the fake answers `/courses/:id/assignments/:id/submissions/self`, but `CanvasConnection` does not ask for submissions until S2-12. Until then, the test for it calls that URL directly.
- The fake does not split long lists into pages (no `Link` headers).
- Moving the existing tests onto the harness is PB-06.

## S2-17 Connect with a saved token

**Files**

- `code/backend/src/canvas_getter/cli.py`: `connect` checks for a saved token first and takes `--replace`. Adds a new `disconnect` command. `sync` prints one plain message when Canvas rejects the saved token.
- `code/backend/src/canvas_getter/user.py`: `disconnect()` removes the token file and nothing else. It returns False if no token was saved. It is a helper like `load_connection()`, and like that one it is not in the class diagram.
- `code/backend/src/canvas_getter/sync.py`: if Canvas rejects the token partway through (a 401 while reading a course or downloading a file), the sync stops and records `TOKEN_REJECTED`; it no longer crashes with a traceback. Files already saved stay. The sequence diagram's order is unchanged.
- `code/backend/tests/test_s1_01_connect.py`: the tests, using `FakeCanvas` from S2-16.
- `docs/Reports/02_Design.md`: two design decisions. `docs/Reports/03_TestPlan.md`: hand tests TC-8 to TC-11.

**How it works**

- `connect` with a saved token prints the saved address, then the two commands. It calls neither `input` nor Canvas.
- `connect --replace` uses `connect_canvas()`, which saves only after `verify_token()` passes. So a rejected or unreachable new token leaves the old file byte-for-byte unchanged.
- `sync` looks for `TOKEN_REJECTED` among the report's missed reasons. If it finds it, it prints the "expired or was removed" message and `canvas-getter connect --replace`, plus how many items were kept, and exits with 1. No message contains the token.

**Depends on** S2-16 (`FakeCanvas`). This PR is stacked on #53.

**Overlap with S2-13:** a token rejected partway through a sync is also an S2-13 bullet, and this item covers it. An unreachable Canvas in `connect` now prints only "Could not reach Canvas at <address>", never "Canvas rejected that token." ([#60](https://github.com/BradyZapf/CptS_322_BARD/issues/60)). The 403 and 500 messages are still S2-13's.

**Saving the token (#60):** `connect_canvas()` writes the new config to a 0600 temp file in the same folder, fsyncs it, then `os.replace`s it over the old one. A crash or full disk partway through leaves the old token as it was and no temp file behind.
