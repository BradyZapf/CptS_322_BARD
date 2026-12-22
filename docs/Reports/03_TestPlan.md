# Test Plan

## 1. Scope
Everything a student can do from the web page or the command line, on Windows, macOS and Linux:
connecting, setup, sync, browsing, search, export, the AI connector, disconnecting and erasing.
Not tested: Canvas itself, and how well someone else's AI tool uses what it reads.

## 2. Test Strategy
* Automated: `pytest` runs unit tests and whole-app tests (real sync, real web page, fake Canvas) on
  every pull request. `docs/TraceabilityMatrix.md` says which test covers which requirement.
* By hand: the cases below, against a real Canvas account, read only.

## 3. Test Environment
* Unit and integration tests run against a fake Canvas (`tests/fakes.py`) with hand-written data, so no real coursework is in the repo. CI runs them on Ubuntu, Windows and macOS.
* The Part A sync was also run against a real WSU Canvas account, read only (every request a GET):
  * 2026-10-29: a full sync of five courses into a throwaway folder, deleted afterwards. Its results were compared with an independent archive of the same courses, matched by Canvas id, and files also by size and sha256.
  * 2026-11-03: three syncs into an existing archive on a laptop, one with each of the last three Part A pull requests (#49, #50, #52), to check the live progress, the coverage report and that nothing was copied by mistake.

## 4. Test Cases
| ID | Description | Steps | Expected Result | Status |
|----|--------------|-------|------------------|--------|
| TC-1 | Full sync of the current term against real Canvas | `canvas-getter sync` with no term, into an empty archive folder | Every file Canvas still links is saved, with the same sha256 as the reference archive | 2026-10-29: 276 of the 278 files Canvas linked were saved (over five courses), about 16 minutes, 417 MB. The 2 misses were module files (a slide deck and a syllabus). By 2026-11-03 those modules pointed at replacement files, and Canvas Getter saved them. |
| TC-2 | Second sync with nothing changed | Run `canvas-getter sync` again on the same folder | Nothing is downloaded again, and no earlier-version copies are made (NFR-03) | Pass: 0 saved, all unchanged (about 5 minutes on 2026-10-29). On 2026-11-03 three more syncs found every file unchanged and made no earlier-version copies. |
| TC-3 | Hidden Files tab | Sync a course whose Files tab answers 403 (two real courses) | The tab shows as blocked, with a note that the linked files were still saved | Pass after a fix. Every linked file was saved both times, but review showed the first version of the report called the tab ok. On 2026-11-03 the report showed both tabs as blocked, with 42 and 50 files saved another way. |
| TC-4 | Assignments, announcements, pages, modules and syllabus | Compare the synced items with the reference archive by Canvas id | Same items; assignments match on name, due date and points | Pass, apart from 2 pages that had been renamed since the reference archive was made (see TC-6). Assignments, announcements, modules and syllabus matched in every course. |
| TC-5 | A file the instructor forbids | A page links a file that answers 403 | The file is listed as blocked with its reason, not dropped | Pass: one file answered 403 on both dates and was listed as blocked with its reason |
| TC-6 | Renamed or replaced items | A page renamed, or a module file replaced at the same position | The current version is saved; the old one is not reported as missing | Pass: checked live, the old page address redirects to the renamed page |
| TC-7 | Quota header | Read one Canvas answer | Canvas sends `X-Rate-Limit-Remaining`, so the quota wait (S2-05) has something to read | Pass: a full quota reads 700.0 and one request cost about 0.08. A normal sync never got near the limit of 100, so the wait itself has only run in the tests. |
| TC-8 | Connect with a saved token (S2-17) | With `CANVAS_GETTER_HOME` and `CANVAS_GETTER_CONFIG` set to throwaway folders, connect with a real token, then run `canvas-getter connect` again | It asks for nothing, makes no call to Canvas, and says "Already connected to", the address, and the replace and disconnect commands | Pass (2026-11-04): run by hand against a real Canvas account, with throwaway `CANVAS_GETTER_HOME` and `CANVAS_GETTER_CONFIG` folders, erased afterwards |
| TC-9 | Replace with a wrong token (S2-17) | `canvas-getter connect --replace` and type a wrong token | Canvas rejects it, and the old token is still saved and still works | Pass (2026-11-04): run by hand against a real Canvas account, with throwaway `CANVAS_GETTER_HOME` and `CANVAS_GETTER_CONFIG` folders, erased afterwards |
| TC-10 | Saved token no longer accepted (S2-17) | Replace the saved token in the config file with a bad one, then `canvas-getter sync` | One message saying the token expired or was removed, with `canvas-getter connect --replace`, and no traceback | Pass (2026-11-04): run by hand against a real Canvas account, with throwaway `CANVAS_GETTER_HOME` and `CANVAS_GETTER_CONFIG` folders, erased afterwards |
| TC-11 | Disconnect (S2-17) | `canvas-getter disconnect`, then `canvas-getter disconnect` again | First: the token file is gone and the archive is unchanged. Second: "Not connected" | Pass (2026-11-04): run by hand against a real Canvas account, with throwaway `CANVAS_GETTER_HOME` and `CANVAS_GETTER_CONFIG` folders, erased afterwards |
| TC-12 | Search by meaning: evaluation set (S3-13f) | `python scripts/eval_search.py` (real model) and `--fake` | Hybrid beats keyword-only on paraphrase queries, is at least as good on exact-term queries, and no-answer queries get nothing | Fake embedder (2026-12-06): keyword 0.00 / hybrid 1.00 recall@5 on 18 paraphrases; 1.00 / 1.00 on 8 exact-term queries; 0 of 4 no-answer queries with results. Real model `BAAI/bge-small-en-v1.5`, min_similarity 0.62 (CI semantic job, PR #113, 2026-12-06): keyword 0.00 / hybrid 0.89 recall@5 (MRR 0.82) on paraphrases; 1.00 / 1.00 on exact terms; 0 of 4 no-answer queries with results; `pytest -m real_model` passed. The highest no-answer score was 0.574 and the lowest right-answer score 0.601, so 0.62 drops two paraphrase answers in exchange for a safer margin |

## 5. Risks & Mitigations
* A reference list built from an older archive overstates what Canvas links today, because an archive keeps old links. Mitigation: count a miss only if Canvas still links the item, and check each miss against Canvas directly.
* Search by meaning's similarity floor (`MIN_SIMILARITY`) depends on the model. Mitigation: `scripts/eval_search.py` prints the highest score of a no-answer query and the lowest score of a right answer, and the floor must sit between them; the `real_model` test fails if no-answer queries start getting results.
