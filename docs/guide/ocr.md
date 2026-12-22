# Reading scanned files (OCR)

**Experimental.** OCR (optical character recognition) reads the words in pictures of text.

**Why it is valuable.** Some of your coursework is really a picture: scanned PDFs of readings,
photos of notes, whiteboards or slides, handouts that were printed and scanned. Canvas Getter saves
those files either way, but without OCR it cannot search inside them. With OCR, it reads them on
your computer and they become searchable like everything else.

It is **off** until you turn it on.

## Light or Accurate

- **Light (best for laptops).** Quickly makes your scans searchable. It often misreads
  handwriting, but it catches enough words to find the right page. An AI app connected to Canvas
  Getter can then open that page and read it for itself. It comes with Canvas Getter, so there is
  nothing to download. A few seconds a page. In our trial it got about 56% of handwritten words
  right.
- **Accurate (best for a desktop or server).** Reads handwriting much better (about 87% in the
  same trial), but it is far slower: about 20 to 45 seconds a page and about 4.5 GB of memory.
  **In the installed app, Accurate is coming in a later update.** Today it needs the Python
  version (below) and a one-time download of about 1.7 GB.

Opening a page needs an AI app that uses the connector and can read pictures; see
[Use it with AI](ai-tools.md).

## Which pages get read

Canvas Getter first picks what needs reading, so no time goes on pages it already has:

- A page with no typed text is read. A blank page is not.
- A page with typed text is read too when there is writing in its pictures or drawn on it, such as a
  scan with a page number or handwritten notes. Only the new lines are added under the typed text.
- Pictures with writing in PowerPoint and Word files are read, and added under their slide.
- A page or picture already read is not read again.

This picking can miss things, such as a few words in a small picture. It happens once per file and
counts toward the time limit, usually under a second a page.

## Turning it on

On the Setup page's **Settings** step, click **Set up Light** (or **Download** for Accurate). That
one click saves your pick, turns reading scans on and checks that it works. The next sync then
uses it, including automatic syncs, and reads scans saved earlier without downloading them from
Canvas again. To turn it off, pick **Off** and click **Save**. What was already read stays.

## Time limit

**How long may each sync spend reading scans?** 1 hour (the usual choice), 3 hours, or no limit.
When the time is up the sync finishes as usual. Everything read so far is saved and searchable,
and the next sync carries on with the pages left, also in the middle of a long file. No page is
read twice. Downloads and typed text never wait for scans, and current courses are read first.

The page shows how many pages are waiting and about how long they will take on your computer.
If that is more than about a week, this computer is probably not a good fit: try Light, choose
fewer courses, use a desktop or server that stays on, or leave reading scans off.

## What it writes

The text goes in a `.md` file beside the original. Its first line says it was read with OCR and
by which reader. Each page starts with a line like `[page 14]`, the page's number in the PDF.
OCR can misread handwriting, tables and math; the original file is always kept.

## Python version

For people comfortable with a terminal. In the Canvas Getter code folder:

1. Install Python 3.11, 3.12 or 3.13 from [python.org](https://www.python.org/downloads/).
2. `python -m venv .venv`, then activate it (`.venv\Scripts\activate` on Windows,
   `source .venv/bin/activate` elsewhere).
3. For Light: `pip install ".[ocr-light]"`. For Accurate: `pip install ".[ocr]"` (on Linux, first
   `pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu`).
4. Start it with `canvas-getter-launch`, then pick on the Settings step. If you use automatic
   sync, save the schedule there again.

[Back to the README](../../README.md)
