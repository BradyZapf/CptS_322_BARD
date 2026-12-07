# S3-12 OCR bake-off, round 2: handwriting (2026-12-05 to 06)

**Status:** decided 2026-12-06: Xiaomi-OCR-0 is BARD's only OCR engine, torch and the one-time
download are approved, and OCR is on by default once installed (see `../notes.md`). The
questions at the end were answered by that decision.

**Why a round 2:** most of the scanned text BARD will read is handwritten (team, 2026-12-05).
Round 1 (`../bakeoff/`, `../notes.md`) only used printed pages. The team said a one-time model
download is OK if it buys clearly better handwriting.

## Test data

- **Handwriting:** the 172-page GNHK test split (phone photos of handwritten notes, writers from
  Africa, Asia, Europe and North America; Lee, Chung & Lee, ICDAR 2021, CC BY 4.0), downloaded from
  Hugging Face (`staghado/GNHK-Dataset`). Every image's SHA-256 was checked against ScanPilot's list.
  Answer keys and the scorer come from ScanPilot's open benchmark
  (github.com/ScanPilot/handwriting-ocr-benchmark): `score_scanpilot.py` is their `score.py`,
  copied unchanged (MIT, `LICENSE-scanpilot-score.txt`), so the numbers line up with their
  published table. Calibration: Tesseract scored 11.6% here vs their 13.1%; TrOCR 67% vs their 64.3%.
- **Printed:** the 7 round-1 pages, rendered at 200 dpi like BARD, plus a blank page. The blank
  page and the diagram page check for made-up text (right answer: 0 words).
- No real coursework anywhere (rule 7). Neither the dataset nor the per-page outputs are committed.

**Screen set:** 14 pages (10 handwritten spread over the four regions, 3 printed, the blank
page), listed in `test_ids.txt`. All 17 engines ran on it. **Full set:** all 172 handwritten pages
plus the printed and no-text pages, for the finalists only.

## Measures

- **Handwriting word F1** (main score): ScanPilot's micro-averaged word recall and precision,
  order ignored, after NFKC, lower case and punctuation removal. Markdown, HTML and LaTeX
  wrappers are stripped first (`adapters._strip_markup`).
- **Character errors (CER):** ordered, so it also punishes a different reading order.
- **Typed words:** share of the printed pages' words found (multiset).
- **Made up:** words written for the blank and diagram pages.
- **Speed:** median seconds per handwritten page, after one untimed warm-up read.

Laptop: i7-13700H (14 cores), 32 GB, no NVIDIA GPU, Windows 11, Python 3.12, torch 2.15 CPU,
transformers 5.25.1. Vision models: page scaled down to 1 MP, greedy decoding, at most 768 new
tokens, 240 s per page; fp32 up to about 3B, bf16 for 4B and up.

## Results: screen set (10 handwritten pages), `results/results-test.json`

| Engine | License | HW F1 | CER | Typed | Made up | Sec/page | Peak RAM |
|---|---|---:|---:|---:|---:|---:|---:|
| Qwen3-VL-2B-Instruct | Apache-2.0 | 87.6% | 9.6% | 100% | **583** | 57 | 9.1 GB |
| GLM-OCR (1.3B) | MIT | 86.8% | 8.9% | 100% | 1 | 47 | 5.2 GB |
| **Xiaomi-OCR-0 (0.9B)** | Apache-2.0 | 86.6% | 8.8% | 100% | 0 | 28 | 4.2 GB |
| Nanonets-OCR2-3B | unclear | 80.6% | 24.5% | stopped | 0 | 93 | 15.3 GB |
| TrOCR-large-handwritten (+ RapidOCR line boxes) | MIT | 66.8% | 26.0% | 98% | 1 | 75 | 5.0 GB |
| PaddleOCR-VL-1.6 | Apache-2.0 | 49.1% | 60.4% | 70% | 0 | 332 | 4.3 GB |
| RapidOCR 3.10 (BARD today) | Apache-2.0 | 43.6% | 30.7% | 100% | 1 | 2.7 | 0.7 GB |
| GOT-OCR-2.0 | Apache-2.0 | 40.7% | 43.8% | 100% | 4 | 62 | 5.1 GB |
| LightOnOCR-3-0.8B | Apache-2.0 | 30.3% | 78.5% | stopped | 0 | 265 | 4.1 GB |
| docTR | Apache-2.0 | 28.5% | 41.0% | 100% | 0 | 5.7 | 1.1 GB |
| granite-docling-258M | Apache-2.0 | 17.7% | 88.5% | 7% | 10 | 259 | 2.4 GB |
| EasyOCR | Apache-2.0 | 11.6% | 66.2% | 99% | 0 | 26 | 3.9 GB |
| Tesseract 5.5 (BARD today) | Apache-2.0 | 6.0% | 82.0% | 98% | 0 | 3.7 | 0.1 GB |
| Qianfan-OCR (4.7B) | Apache-2.0 | 0% | 98.5% | stopped | 0 | 553 | 10.2 GB |

Not run to the end: LightOnOCR-3-4B, Qwen3-VL-4B and 8B, OCRia-1, Chandra-OCR-2 and olmOCR-2-7B.
In bf16 on a laptop CPU (no fast bf16 math), each passed 5 minutes on its first page. Qianfan
shows the same: 9 minutes for one page. Too slow for a student laptop, whatever the accuracy.
Surya 2.5 needs llama.cpp or vLLM (not installed); MiniCPM-OCR needs its own library.
PaddleOCR-VL and LightOnOCR-0.8B kept hitting the time limit (repetition loops), which may be a
settings problem rather than the model.

## Results: full set (172 handwritten pages)

`results/results-full.json`

| Engine | HW F1 | Recall | Precision | Made up | Sec/page (screen run) | Peak RAM |
|---|---:|---:|---:|---:|---:|---:|
| GLM-OCR | 88.7% | 89.9% | 87.5% | 1 | 47 | 5.2 GB |
| **Xiaomi-OCR-0** | 87.5% | 87.8% | 87.2% | 0 | 28 | 4.3 GB |
| RapidOCR 3.10 | 59.4% | 58.6% | 60.2% | 1 | 2.7 | 0.8 GB |

Partway through the night the laptop slowed down about 4×, even though it was plugged in and
otherwise idle: RapidOCR took 12 s a page on the same pages that took 2.7 s earlier, probably
heat. Xiaomi-OCR's full run (04:30-05:22, median 19 s) came before the slowdown; GLM-OCR's
(05:22-10:08, median 99 s) mostly ran during it. So speeds come from the screen run, where the
conditions matched. GLM-OCR hit the 240 s per-page limit on 2 pages. The 1-point gap between
GLM-OCR and Xiaomi-OCR is within noise.

Published on the same 172 pages with the same scorer (ScanPilot, Nov 2026): ScanPilot 90.9%,
Azure Document Intelligence 86.6%, Google Cloud Vision 84.5%, Amazon Textract 84.1%, TrOCR
64.3%, PaddleOCR PP-OCRv5 48.9%, EasyOCR 15.0%, Tesseract 13.1%. Cloud services are ruled out
for BARD (rule 2); they mark the ceiling.

## Surprises

- **Qwen3-VL-2B made up a paragraph of Chinese about tech policy for the blank page**, and wrote
  "H O H O ..." hundreds of times for the diagram. A general chat model is unsafe for OCR even
  when its handwriting score is the best.
- **Handwritten math comes out as LaTeX** from Xiaomi-OCR (a calculus page: series and limits).
  The scorer counts that as wrong words; for students it is probably the most useful output here.
- **Plausible misreads:** GLM-OCR wrote "Your faithfulness" for "Yours faithfully." Old engines
  fail with obvious garbage; these fail with real words.
- **The laptop went to sleep overnight** and stalled a run. The full runs used
  `SetThreadExecutionState` to stay awake.

## Caveats

- GNHK is phone photos of messy notes; BARD reads scans instructors post. Ryan measured RapidOCR at
  91% on 6 real handwritten scans (PR #103 review), so the gap on BARD's real input may be smaller.
- GNHK has been public since 2021; the vision models' training data is not listed in detail. If
  they saw GNHK, these scores flatter them. Checking on real scans guards against this.
- Speed is from a fast 14-core laptop. Expect 2 to 3 times slower on a typical one.

## Questions for the team

1. Does a vision-language OCR model fit mission rule 4 ("BARD writes no text of its own")? It
   reads the page, but its mistakes are plausible words.
2. Is `torch` + `transformers` (about 1 GB, CPU) OK as a separate optional extra, for example
   `[ocr-accurate]`?
3. Is a one-time 1.7 GB model download OK if it is its own explicit command, never during a sync
   (rule 6)?
4. Default or opt-in? Suggested: RapidOCR as the default, the accurate model opt-in (Ryan's
   "quality level" idea).

## Reproducing

The scripts expect this layout in a scratch folder (not the repo): `scanpilot/` (a clone of the
benchmark, with GNHK images in `data/`), `ocr-samples/samples/` (round-1 pages from
`../bakeoff/make_samples.py`), `bench/` (these scripts), and two venvs (`venv-base`: rapidocr,
onnxruntime, pytesseract, jiwer, psutil; `venv-torch`: torch CPU, transformers, accelerate, timm,
einops, easyocr, python-doctr). `prepare.py` builds the pages and manifest, `run.py <model>` reads
them (resumable), `score.py --set test|full` prints the table. Model ids and prompts are in
`adapters.py`.
