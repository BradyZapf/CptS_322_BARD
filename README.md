# Canvas Getter

Canvas Getter saves your Canvas coursework (assignments, pages, announcements, modules and files)
to a folder on your own computer, so you can find anything later, see what is due, keep it after a
course closes, and point your own AI tool at it if you want to.

- **It only reads Canvas.** It never submits, edits or deletes anything in Canvas.
- **It talks only to your school's Canvas.** It sends no data anywhere else. The one other
  download is the search-by-meaning model (about 67 MB, from Hugging Face), fetched once during
  setup; nothing of yours is sent. What you do with the saved folder afterwards is up to you:
  if you let an AI tool read it, what it reads is sent to that AI's provider.
- **No terminal needed.** You install it, click the Canvas Getter shortcut, and set it up in your
  web browser.

---

## Install

Download the installer for your computer. The installers are built by the project's
**Installers** workflow on GitHub: open the repo's **Actions** tab, pick **Installers**, open the
latest run, and download the file under **Artifacts**. Unzip it first if your browser leaves it
zipped.

- Windows: `CanvasGetter-Windows`
- Linux: `CanvasGetter-Linux`
- Mac with an M1 or later chip: `CanvasGetter-macOS-apple-chip`
- Older Intel Mac: `CanvasGetter-macOS-intel` (Apple menu → About This Mac says which you have)

The installers are **not signed** (signing costs money every year). Your computer will warn you
the first time. That warning is expected; the steps below get you past it.

### Windows

1. Double-click **CanvasGetter-setup.exe**.
2. A blue box says **"Windows protected your PC"**. Click **More info**, then **Run anyway**.
3. Follow the installer. It installs just for you (no administrator password) and puts a
   **Canvas Getter** shortcut on your desktop and in the Start menu.
4. Leave **Open Canvas Getter now** ticked and click **Finish**.

### macOS

1. Double-click **CanvasGetter.dmg**. Drag **CanvasGetter** onto the **Applications** folder in
   the window that opens.
2. Open **Applications** and double-click **CanvasGetter**. macOS says it **cannot verify** the app.
   Click **Done** (or **OK**). Do not move it to the Trash.
3. Open **System Settings → Privacy & Security**, scroll down to the message about CanvasGetter,
   and click **Open Anyway**. Enter your Mac password if asked, then click **Open Anyway** again.
4. From now on it opens normally. To keep it in the Dock, right-click its Dock icon →
   **Options → Keep in Dock**.

### Linux

1. Unpack **CanvasGetter-linux.tar.gz** (right-click → Extract, or
   `tar -xzf CanvasGetter-linux.tar.gz`).
2. Open the **CanvasGetter-linux** folder and run **install.sh** (right-click → Run as a Program, or
   `sh install.sh`). No password needed; it installs only for you.
3. Canvas Getter is now in your app menu and on your Desktop. On GNOME, if the Desktop icon shows a
   warning, right-click it → **Allow Launching**.

To uninstall on Linux: `sh install.sh --remove`. On Windows: Settings → Apps → Canvas Getter →
Uninstall. On macOS: drag CanvasGetter from Applications to the Trash. Uninstalling keeps your
saved coursework; to delete that too, use **Erase** on Canvas Getter's Setup page first.

---

## First time: set it up in your browser

Click the **Canvas Getter** shortcut. It has no window of its own: after a few seconds your web
browser opens its page, and the first time it walks you through six short steps. You can come
back to any step later from the **Setup** tab.

1. **Welcome.** What Canvas Getter saves and what you need.
2. **Folder.** Where to save your coursework. Keep the suggested `Canvas Getter` folder in your
   home folder, or click **Choose folder** for another place, like a different drive. Already have
   a folder from before (older ones are called `BARD`)? Choose it, and nothing downloads again.
   **Keep the folder where it is** afterwards: if you move or rename it, Canvas Getter can't find
   your coursework and asks where it went.
3. **Connect.** Paste your school's Canvas address: open Canvas in another tab and copy any link
   from the top of the browser (only the first part is kept). Click **Get my access key**: it
   opens your Canvas settings in a new tab. There, under **Approved Integrations**, click **+ New
   Access Token**, give it a name like "Canvas Getter", pick an end date (like the end of the
   term; the page tells you when it stops working), and copy the key (Canvas calls it a token).
   Paste it back into Canvas Getter and click **Check and connect**. It checks the key with Canvas
   and shows who you are connected as; click **Next** when you are ready. The key is saved on your
   computer where only your account can read it. A small search helper now also downloads in the
   background, and the page says so (see [Search by meaning](#search-by-meaning)). No
   **+ New Access Token** button? Your school has turned access keys off for students, and Canvas
   Getter cannot connect.
4. **Terms.** Canvas Getter scans your courses once and lists every term (Fall, Spring, Summer,
   Winter) with how many courses and how much there is to download. Your current term is ticked.
   Tick past terms too if you want them; downloading old terms is a one-time job. Open a term to
   untick single courses (ticking anything switches to "Only the terms and courses I tick"). The
   scan is saved, so you only do this once (use **Rescan** if your courses change). **Save and
   continue** saves your choices and moves on.
5. **Settings.** Choose what to download, whether Canvas Getter syncs by itself (every day or
   every Monday, at 8 AM), and OCR. One **Save** button saves the whole page and stays there;
   **Save and continue** moves on. **Reading scanned files (OCR)** is optional and experimental.
   The installed app cannot do it yet, and says so. A Python install has a **Download** button
   (about 1.7 GB, with progress and time left) and a separate on/off box, off by default. See
   [Reading scanned files (OCR)](#reading-scanned-files-ocr). A quiet line at the bottom says
   whether search by meaning is ready.
6. **First sync.** It shows a summary, including the folder it saves to. Click
   **Start sync** and watch the progress bar. When it finishes, the page stays put and shows
   **Setup complete**: where everything was saved, what each course got, anything it could not
   get, and **Open folder** / **See my courses** buttons.

After that, the shortcut opens straight to your courses: browse them, search, see what is due
next, and check **Coverage** to see what could not be saved and why.

**Canvas Getter closes by itself.** When you close its tab (or leave it untouched for 5 minutes),
it stops a few minutes later. It never stops in the middle of a sync. A tab left open then
says "Canvas Getter has closed"; click the shortcut to open it again. It keeps the same address
from one launch to the next, so a bookmark works whenever it is running.

**Disconnect or erase.** The Setup page's **Connect** step can disconnect (forget the token)
or erase everything Canvas Getter saved. After either, also delete the token in Canvas
(Account → Settings → Approved Integrations) so it can never be used again.

---

## Search by meaning

Search finds your exact words, and also passages that **mean** what you typed: "late work"
finds "extension policy". It is always included and always on; there is nothing to set up.

- It needs a small model (about 67 MB) that Canvas Getter downloads **once**, by itself, right
  after you connect to Canvas, so it is ready for your first sync. The model runs on your
  computer; your coursework is never sent anywhere. Setup's **Settings** step says "Search by
  meaning: ready" when it is done.
- If that download fails (no internet, for example), nothing else is affected: syncs work and
  search finds your exact words. The Settings step says so and has a **Retry download**
  button. A sync that runs before the model is ready is searchable by meaning after the next
  sync.

---

## Reading scanned files (OCR)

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
2. Download Canvas Getter's code: on this page, click **Code → Download ZIP**, and unzip it.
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

---

## How it works

- Canvas Getter uses your personal Canvas access token and the official Canvas API, and only ever
  **reads** (GET requests). It follows every page of results, retries when Canvas is busy,
  and fetches files linked from the Files tab, modules, and inside assignment and page text.
- Everything is saved as plain files in `~/Canvas Getter/<course>/` (or the folder you chose):
  Markdown text plus the original files. A later sync downloads only what changed.
- Search reads those saved files and shows the real passage with where it came from. Canvas Getter
  has no AI inside it; it never writes text for you.
- The web page runs only on your computer (`127.0.0.1`), behind a secret address, so other
  people and other websites cannot use it.
- **Using it with your AI tool (optional):** Canvas Getter includes a read-only connector (an MCP
  server, `canvas-getter-mcp`) that lets an AI tool such as Claude look up your saved coursework. It
  needs the developer install below for now. Whatever that AI tool does with what it reads is
  up to you and the tool.

**How it got here.** Canvas Getter is a CptS 322 (Washington State University) team project. It
was first called BARD. It began as a command-line tool (`canvas-getter connect`,
`canvas-getter sync`, `canvas-getter search`), grew a local web page for browsing and setup, and
now ships as an installer so a student never needs a terminal. The plan, requirements and tests
for every feature are in `specs/` and `docs/`.

---

## Feedback

Found a problem or have an idea? Click **Send feedback** at the bottom of any page, or email
ryan.brenner@wsu.edu or any of the
[contributors](https://github.com/BradyZapf/CptS_322_BARD/graphs/contributors). Please leave out
grades, coursework and your Canvas access key.

---

## For developers

The command line still does everything the page does (`python -m canvas_getter --help`). To work on
Canvas Getter, or to run it from source:

```
git clone https://github.com/BradyZapf/CptS_322_BARD
cd CptS_322_BARD
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS / Linux
pip install -e ".[dev]"
canvas-getter-launch            # what the desktop shortcut runs
```

- [GETTING_STARTED.md](GETTING_STARTED.md): team setup, stories, tests and how we work.
- [AGENTS.md](AGENTS.md): rules for every person and coding agent working on the repo.
- [CONTRIBUTING.md](CONTRIBUTING.md), `docs/` (requirements, design, reports), `specs/`.
- Building the installers: `pip install -e ".[build]"`, then `sh packaging/linux/build.sh`
  (Linux, writes `dist/CanvasGetter-linux.tar.gz`). Windows and macOS are built by
  `.github/workflows/installers.yml` (on a `v*` tag, or **Run workflow**).
- A first-time-setup demo with made-up courses (no real Canvas, throwaway folder):
  `python deploy/demo_first_setup.py`.
