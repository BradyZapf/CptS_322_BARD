# Setup guide

Click the **Canvas Getter** shortcut. It opens as a tab in your web browser after a few seconds.
The first time, it walks you through six steps.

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
   background, and the page says so (see [Search by meaning](#search-by-meaning) below). No
   **+ New Access Token** button? Your school has turned access keys off for students, and Canvas
   Getter cannot connect.
4. **Terms.** Canvas Getter scans your courses once and lists every term (Fall, Spring, or whatever
   your school calls them) with how many courses and how much there is to download. Choose **My
   current courses**, **My current courses and every past term**, or **Let me pick**, which shows a box
   for each term and course. Past terms are downloaded once. The
   scan is saved, so you only do this once (use **Rescan** if your courses change). **Save and
   continue** saves your choices and moves on.
5. **Settings.** Choose what to download, whether Canvas Getter syncs by itself (every day or
   every Monday, at 8 AM), and OCR. One **Save** button saves the whole page and stays there;
   **Save and continue** moves on. **Reading scanned files (OCR)** is optional and experimental.
   The installed app cannot do it yet, and says so. A Python install has a **Download** button
   (about 1.7 GB, with progress and time left) and a separate on/off box, off by default. See
   [Reading scanned files (OCR)](ocr.md). A quiet line at the bottom says
   whether search by meaning is ready.
6. **First sync.** It shows a summary, including the folder it saves to. Click
   **Start sync** and watch the progress bar. When it finishes, the page stays put and shows
   **Setup complete**: where everything was saved, what each course got, anything it could not
   get, and **Open folder** / **See my courses** buttons.

## After setup

After that, the shortcut opens straight to your courses: browse them, search, see what is due
next, and check **Coverage** to see what could not be saved and why.

**Canvas Getter closes by itself.** When you close its tab (or leave it untouched for 5 minutes),
it stops a few minutes later. It never stops in the middle of a sync. A tab left open then
says "Canvas Getter has closed"; click the shortcut to open it again. It keeps the same address
from one launch to the next, so a bookmark works whenever it is running.

**Disconnect or erase.** The Setup page's **Connect** step can disconnect (forget the access key)
or erase everything Canvas Getter saved. After either, also delete the key in Canvas
(Account → Settings → Approved Integrations) so it can never be used again.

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

## How it works

- Canvas Getter uses your personal Canvas access key and the official Canvas API, and only ever
  **reads** (GET requests). It follows every page of results, retries when Canvas is busy,
  and fetches files linked from the Files tab, modules, and inside assignment and page text.
- Everything is saved as plain files in `~/Canvas Getter/<course>/` (or the folder you chose):
  Markdown text plus the original files. A later sync downloads only what changed.
- Search looks inside pages, assignments and announcements, and inside PDF, Word, PowerPoint,
  Excel, HTML, notebook, text and code files. Old .doc, .ppt and .xls files, zips, audio and video
  are saved but not searched; Coverage lists them.
- Search reads those saved files and shows the real passage with where it came from. Canvas Getter
  has no AI inside it; it never writes text for you.
- The web page runs only on your computer (`127.0.0.1`), behind a secret address, so other
  people and other websites cannot use it.

[Back to the README](../../README.md)
