# Reading scanned files (OCR)

**Experimental.** OCR (optical character recognition) reads the words in pictures of text.

**Why it is valuable.** Some of your coursework is really a picture: scanned PDFs of readings,
photos of notes, whiteboards or slides, handouts that were printed and scanned. Canvas Getter saves
those files either way, but without OCR it cannot read them. They never show up when you
search, and an AI tool you point at your saved folder cannot see what is in them either. With
OCR, Canvas Getter reads them on your computer and they become searchable like everything else.

**When to consider it.**
- Your courses have lots of scans. Some instructors post nearly everything as scans. The
  **Coverage** page and each sync's report list the files that could not be read.
- You have a desktop, or a computer that stays on and plugged in. Automatic sync can then do
  the slow part overnight.

**What it costs.**
- A big download: about 2.5 GB in all. The reading model is about 1.7 GB, and the PyTorch
  libraries it runs on add the rest.
- It is slow and works the processor hard: about 20 to 45 seconds a page and about 4.5 GB of
  memory. On a laptop it runs the fan and drains the battery, and a first sync with many scans
  can take hours. Later syncs only read new scans.
- It is still experimental. It can misread handwriting, tables and math, and it may change.
  What it reads is a best guess; the original file is always kept beside it.

**How to turn it on (Python install of Canvas Getter).** On the Setup page's **Settings** step,
click **Download (about 1.7 GB)** and wait for it to finish (the page shows how many MB and the
time left), then tick **Read scanned files on each sync** and click **Save**. Downloading never
turns it on. The next sync reads your scans, including ones skipped earlier, without downloading
them from Canvas again. You can turn it off the same way at any time.

**The installed app cannot run OCR yet.** Its Settings step says so and offers nothing to click.
The libraries OCR needs are too big to put in the installer, and nothing can be added to the
installed app. To use OCR today, run the Python version of Canvas Getter instead (for people
comfortable with a terminal). It uses the same saved coursework and settings. It takes about 15
minutes and a terminal:

1. Install Python 3.11, 3.12 or 3.13 from [python.org](https://www.python.org/downloads/). On
   Windows, tick **Add python.exe to PATH**. OCR does not work with newer Python versions yet.
2. Download Canvas Getter's code: on [the project page](https://github.com/BradyZapf/CptS_322_BARD), click **Code → Download
   ZIP**, and unzip it.
3. Open a terminal in the unzipped folder and make a Python environment:
   ```
   python -m venv .venv
   .venv\Scripts\activate          # Windows
   source .venv/bin/activate       # macOS / Linux
   ```
4. Linux only: `pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu`
   (this gets the smaller CPU build; the default one is about 2.5 GB bigger).
5. `pip install ".[ocr]"`
6. Close the installed Canvas Getter: close its browser tab and wait about 5 minutes until it
   stops by itself. Then start the Python version with `canvas-getter-launch`.
7. In its Setup page, open **Settings**: OCR now has its **Download** button and on/off
   switch. If you use automatic sync, save the schedule there again, so automatic syncs use the
   Python version too.

[Back to the README](../../README.md)
