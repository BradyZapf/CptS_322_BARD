# Canvas Getter

**Keep your Canvas coursework after the course closes.** Canvas Getter saves your assignments
with your scores, pages, announcements, discussions, modules and files to a folder on your own
computer, where you can search all of it and see what is due.

![The course list in Canvas Getter, with made-up courses](docs/images/courses.png)

- **It only reads Canvas.** It never submits, edits or deletes anything there. Whatever it opens is
  opened as you, so Canvas may record that you viewed a page or file, and a module may count it as
  viewed.
- **Your coursework stays on your computer** unless you share it, for example with an AI tool.
- **Free, for Windows, Mac and Linux computers** (not phones). No terminal needed.
- **You need a Canvas access key**, which setup helps you make. Some schools turn these off for
  students; [check yours first](#before-you-install).

A student project from Washington State University (CptS 322). It is not made or endorsed by
Instructure (the maker of Canvas) or by any school.

---

## Download

Get the newest version from the **[Releases page](https://github.com/BradyZapf/CptS_322_BARD/releases)**. Under
**Assets**, pick the file for your computer:

| Your computer | File |
|---|---|
| Windows | `CanvasGetter-setup.exe` |
| Mac with an M1 or later chip | `CanvasGetter-Mac-apple-chip.dmg` |
| Older Mac with an Intel chip | `CanvasGetter-Mac-intel.dmg` |
| Linux | `CanvasGetter-linux.tar.gz` |

Not sure which Mac you have? Apple menu → **About This Mac** shows the chip.

### Before you install

- **Check that your school allows access keys.** In Canvas, open **Account → Settings** and scroll
  to **Approved Integrations**. If there is a **+ New Access Token** button, you are set. If not,
  Canvas Getter cannot connect; your school's Canvas help desk can tell you whether students can
  get one.
- **Your computer will warn you the first time.** The installers are not signed, because signing
  costs money every year. The steps below show how to get past the warning.

---

## Install

### Windows

1. Open **CanvasGetter-setup.exe**. If your browser says the file isn't commonly downloaded, choose
   **Keep**.
2. A blue box says **"Windows protected your PC"**. Click **More info**, then **Run anyway**.
3. Follow the installer. It installs just for you (no administrator password) and puts a
   **Canvas Getter** shortcut on your desktop and in the Start menu.
4. Click **Finish**. Canvas Getter opens as a tab in your web browser, not in a window of its own.
   Give it a few seconds.

### Mac

1. Open the **.dmg** file and drag **CanvasGetter** onto the **Applications** folder.
2. Open **Applications** and double-click **CanvasGetter**. macOS says it **cannot verify** the app.
   Click **Done** (or **OK**). Do not move it to the Trash.
3. Open **System Settings → Privacy & Security**, scroll down to the message about CanvasGetter,
   and click **Open Anyway**. Enter your Mac password if asked, then click **Open Anyway** again.
4. It opens as a tab in your web browser. From now on it opens normally.

### Linux

1. Unpack **CanvasGetter-linux.tar.gz** (right-click → Extract, or
   `tar -xzf CanvasGetter-linux.tar.gz`).
2. Open the **CanvasGetter-linux** folder and run **install.sh** (right-click → Run as a Program, or
   `sh install.sh`). No password needed; it installs only for you.
3. Canvas Getter is now in your app menu and on your Desktop. On GNOME, if the Desktop icon shows a
   warning, right-click it → **Allow Launching**.

---

## Set it up

The first time, the page walks you through six short steps: **Welcome, Folder, Connect, Terms,
Settings** and **First sync**. Have Canvas open and signed in in another tab. You can come back to
any step later from the **Setup** tab.

![Choosing which terms to save](docs/images/setup.png)

The first sync can take a while if you have a lot of files. You can leave it running.
[The setup guide](docs/guide/setup.md) explains every step, if you get stuck.

## Use it

- **Find anything.** Search finds your exact words, and also passages that **mean** what you typed:
  "late work" finds "extension policy". It looks inside PDF, Word, PowerPoint, Excel, HTML, notebook,
  text and code files too.
- **See what is due next**, in your computer's time zone.
- **See your grades and feedback.** Each course page has the grade Canvas shows and a link to every
  score. An assignment's page has your instructor's comments and rubric. A grade your instructor
  hides says so.
- **Check what was saved.** Coverage counts it for every course, and the report after each sync says
  what could not be saved, and why.
- **Keep it up to date.** Click **Sync**, or let it sync by itself every day or every week
  (Setup → **Settings**). A later sync reads your current courses again but downloads only files
  that are new or changed. A past term that is already saved is skipped.

![Search results from saved coursework](docs/images/search.png)

**It closes by itself.** A few minutes after you close its tab, or leave it unused, Canvas Getter
stops. It never stops in the middle of a sync. Click the shortcut to open it again.

**Use it with an AI tool (optional).** Canvas Getter has no AI inside and never writes text for you,
but your own AI tool can read what it saved. The app's **Use it with AI** page gives one file per
course to upload to any chatbot, and ways to connect the Claude app, the ChatGPT desktop app and
coding tools. A connected AI can open the real page of a PDF to read handwriting, and can look back
over your earlier work and scores when you ask for help studying. See [Using it with an AI tool](docs/guide/ai-tools.md).

## Update

1. Close Canvas Getter: close its tab and wait about 5 minutes, or restart your computer. Quit any AI app
   that uses it. Do not update while it is syncing.
2. Download the new version from the [Releases page](https://github.com/BradyZapf/CptS_322_BARD/releases) and
   install it the same way, over the old one. Do not uninstall first.

Your coursework, settings and automatic sync are kept. They are not stored inside the app.

## Your privacy and your access key

- **What it contacts.** Your school's Canvas, and one download of a small search model (about 67 MB,
  from Hugging Face). [Reading scanned files](docs/guide/ocr.md) with the Light reader downloads nothing;
  the Accurate reader (Python version) downloads its model once. None of these downloads send anything of yours. There is no account and no tracking.
- **Your access key works like a password.** Anyone who has it can use Canvas as you.
  It is saved on your computer where only your user account can read it. Never send it to anyone.
- **Discussions and your own submissions are saved too**, unless you untick them in Setup →
  **Settings**. Discussions include classmates' names and replies.
- **Keep the folder private.** Course materials may be copyrighted. If you teach or assist in a
  course, consider unticking that course.
- **If you let an AI tool read your coursework**, what it reads is sent to that AI's provider.
- **To stop:** Setup → **Connect** can disconnect (forget the key) or erase everything Canvas Getter
  saved. Then delete the key in Canvas too (**Account → Settings → Approved Integrations**).

## Uninstall

- **Windows:** Settings → Apps → Canvas Getter → Uninstall.
- **Mac:** drag CanvasGetter from Applications to the Trash.
- **Linux:** run `sh install.sh --remove` in the folder you unpacked.

This keeps your saved coursework. To delete that too, first use **Erase everything** at the bottom of Setup →
**Connect**.

Automatic sync: uninstalling on Windows turns it off, and so does **Disconnect** or **Erase**. On a
Mac or Linux, turn it off in Setup → **Settings** before you uninstall.

## Back up or move to a new computer

Your coursework folder is the only copy Canvas Getter makes, and closed courses may not be
downloadable again, so back it up now and then. To move to a new laptop:

1. Copy the whole coursework folder to it.
2. Install Canvas Getter there and choose that folder in setup's **Folder** step.
3. Make a new access key in Canvas and connect with it. Delete the old key in Canvas.

## Feedback

Found a problem or have an idea? Click **Send feedback** at the bottom of any page, or email
ryan.brenner@wsu.edu or any of the
[contributors](https://github.com/BradyZapf/CptS_322_BARD/graphs/contributors). Please leave out
grades, coursework and your Canvas access key.

---

## More

- [Setup guide](docs/guide/setup.md): every step explained.
- [Using it with an AI tool](docs/guide/ai-tools.md)
- [Reading scanned files (OCR)](docs/guide/ocr.md): experimental and off until you turn it on.
- [Getting started for developers](GETTING_STARTED.md), [how to contribute](CONTRIBUTING.md), and
  [rules for coding agents](AGENTS.md).
- [Requirements](docs/Reports/01_Requirements.md), [design](docs/Reports/02_Design.md) and
  [test plan](docs/Reports/03_TestPlan.md). The spec of every feature is in `specs/`.

Canvas Getter was called BARD until December 2026, so you may still see that name in older documents.
