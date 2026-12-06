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
* Search by meaning (S3-13, FR-11) is optional: `pip install .[semantic]` adds fastembed, which runs `BAAI/bge-small-en-v1.5` (384 numbers per passage, about 67 MB, MIT licence) with ONNX Runtime and no PyTorch. The model is downloaded once, only by `bard semantic download`, into `~/.bard/models`; a sync or a search loads it from disk only. Items are split into passages of at most 1,000 characters at headings and sentence ends, and their vectors are kept in `index.db` beside the keyword index, so there is one file to rebuild or erase. Search compares the query with every passage (an archive is a few thousand passages, about 0.1 s), keeps only passages above a similarity floor so unanswerable questions still get nothing, and merges the meaning ranking with the keyword ranking by reciprocal rank fusion, with items holding the exact query first. Without the extra, search is keyword only, as before. Alternatives set aside: sentence-transformers (needs PyTorch, hundreds of MB more), sqlite-vec and vector databases (one more native dependency for no gain at this size)
* A saved token is replaced only after Canvas accepts the new one, so a failed `connect --replace` keeps the old one, and `disconnect` removes the token and never the archive (S2-17, FR-01)
* When Canvas stops accepting the token partway through a sync, the sync stops with one message saying how to put in a new token, and keeps what it already saved (S2-17, FR-01)
* A link is followed only when it is relative or on the same Canvas, so a link to another site never makes BARD ask for an unrelated file (FR-03)
* A file counts as missing only if Canvas still links it today, so a page the instructor edited to point at a new copy leaves no gap (S2-03, FR-04)
* When an instructor re-uploads a file, BARD keeps the earlier version beside the new one, and a failed write leaves the old copy untouched (S2-19, FR-03)
* A sync with no term set pulls every active enrollment, including non-class hub courses such as the advising and resource hubs, because they hold things a student uses (FR-02)
* The user's own submission files and text from PDF and Word files are separate stories, not part of the Part A sync (S2-12, S2-10). Discussions moved to the product backlog for Sprint 3 (PB-07)
* **OCR engines (S3-12, team decision 2026-11-30):** scanned PDFs and images of text are read by **both Tesseract and RapidOCR 3.10, side by side**, and BARD keeps whichever engine's text has more real words on each page (a tie goes to Tesseract, which keeps two-column pages in order). If only one engine is installed, BARD uses that one. In the bake-off both found 97 to 100% of the words on hand-made scans; RapidOCR was better on bad photocopies and numbered lists, Tesseract on two-column pages, so each page gets the better read. They come as an optional `pip install .[ocr]` extra (`pytesseract`, `pypdfium2`, `rapidocr`, `onnxruntime`, about 300 MB from pip, Python 3.11 to 3.13 until onnxruntime supports 3.15) plus the Tesseract program: the UB Mannheim installer on Windows (`winget install UB-Mannheim.TesseractOCR`; it does not add Tesseract to PATH, so BARD looks in its default folder), `brew install tesseract` on macOS, `sudo apt install tesseract-ocr` on Linux, each with the English data. RapidOCR uses only its bundled models, so nothing is downloaded during a sync. Limits: 50 pages and 600 s per file; a scan OCR could not read is remembered in `index.db` so it is not retried on every sync. Without OCR installed, BARD works exactly as before. Full results: `specs/features/S3-12-ocr/notes.md` (FR-06, NFR-07)
