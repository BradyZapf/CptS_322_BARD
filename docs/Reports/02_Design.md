# Design

## 1. Architecture Overview
High-level system diagram and description.

## 2. Components
| Component | Responsibility |
|-----------|-----------------|
| | |

## 3. Data Model
Description of key entities and relationships.

## 4. Interfaces / APIs
Description of key interfaces between components.

## 5. Technology Stack
-

## 6. Design Decisions & Trade-offs
* BARD only reads from Canvas: every call is a GET, and the token stays inside `CanvasConnection` (NFR-01, S2-02)
* A part of a course the instructor switched off, such as a hidden Files tab, is reported as blocked, not as an error (S2-03, FR-04)
* Files and pages are still found through modules and `/files/<id>` links in assignment, page, announcement and syllabus text (S2-02, FR-03)
* Search by meaning (S3-13, FR-11) is always included and always on (#132): fastembed, a main dependency bundled in the installer, runs `BAAI/bge-small-en-v1.5` (384 numbers per passage, about 67 MB, MIT licence) with ONNX Runtime and no PyTorch. The model is downloaded once into `~/.bard/models`, by the web page's first-time setup right after connecting (in the background) or by `bard semantic download`; a sync or a search loads it from disk only. Items are split into passages of at most 1,000 characters at headings and sentence ends, and their vectors are kept in `index.db` beside the keyword index, so there is one file to rebuild or erase. Search compares the query with every passage (an archive is a few thousand passages, about 0.1 s), keeps only passages above a similarity floor so unanswerable questions still get nothing, and merges the meaning ranking with the keyword ranking by reciprocal rank fusion, with items holding the exact query first. Without fastembed or the model, search is keyword only and says why. Alternatives set aside: sentence-transformers (needs PyTorch, hundreds of MB more), sqlite-vec and vector databases (one more native dependency for no gain at this size)
* A saved token is replaced only after Canvas accepts the new one, so a failed `connect --replace` keeps the old one, and `disconnect` removes the token and never the archive (S2-17, FR-01)
* When Canvas stops accepting the token partway through a sync, the sync stops with one message saying how to put in a new token, and keeps what it already saved (S2-17, FR-01)
* A link is followed only when it is relative or on the same Canvas, so a link to another site never makes BARD ask for an unrelated file (FR-03)
* A file counts as missing only if Canvas still links it today, so a page the instructor edited to point at a new copy leaves no gap (S2-03, FR-04)
* When an instructor re-uploads a file, BARD keeps the earlier version beside the new one, and a failed write leaves the old copy untouched (S2-19, FR-03)
* A sync with no term set pulls every active enrollment, including non-class hub courses such as the advising and resource hubs, because they hold things a student uses (FR-02)
* The user's own submission files and text from PDF and Word files are separate stories, not part of the Part A sync (S2-12, S2-10). Discussions moved to the product backlog for Sprint 3 (PB-07)
* **OCR engine (S3-12, team decision 2026-12-06):** scanned PDFs and images of text are read by **Xiaomi-OCR-0**, a small open vision model (0.9B parameters, Apache-2.0) run on the CPU with `transformers`. Most scans students need read are handwritten, and in the round-2 bake-off on 172 handwritten pages it read 87.5% of words, against 59% for RapidOCR and about 10% for Tesseract (which, side by side, were the 2026-11-30 choice). Accurate over fast: about 20 to 45 s a page and about 4.5 GB of memory while reading. It comes as an optional `pip install .[ocr]` extra (`torch`, `torchvision`, `transformers`, `pillow`, `pypdfium2`; on Linux torch from PyTorch's CPU index), plus a one-time model download of about 1.7 GB by `bard ocr download`. A sync only loads the model from the local cache, at a pinned revision, and never downloads (rule 6). Limits: 50 pages and 1800 s per file; a scan OCR could not read is remembered in `index.db` so it is not retried on every sync. Without OCR installed, BARD works exactly as before. Since #130, OCR on sync is off until the user turns it on (`bard ocr on`, saved with the sync choices; not recommended on laptops, as it is slow and CPU-heavy; `bard sync --ocr` / `--no-ocr` for one sync), and a later sync with it on reads the scans skipped before. Full results: `specs/features/S3-12-ocr/bakeoff-2/notes.md` (FR-06, NFR-07)
