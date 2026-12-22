# Using it with an AI tool

Optional. Canvas Getter has no AI inside, but your own AI tool can read what it saved.

**Before you start:** whatever an AI tool reads is sent to that tool's provider. Discussions hold
classmates' names and replies, and course materials may be copyrighted. Share only what you need,
and check your class's rules on AI.

## A chatbot in your browser

1. In Canvas Getter, open a course and click **Export this course**.
2. Tick the items you want, or tick nothing to include them all. Click **Copy**.
3. Paste into the chat and ask your question.

The export is text from **assignments, pages and announcements only**. Attach PDFs and other files
yourself from your coursework folder (the **Open folder** button shows where it is). If the chatbot
says the text is too long, tick fewer items.

## A desktop AI app

Do the same, or give the app your coursework folder if it can read folders.

## A coding agent

Open your coursework folder in the agent and say:

> Read README-for-AI.md first, then answer from these files and name the file you used. Do not
> change anything.

`README-for-AI.md` appears in the folder after a sync.

## The MCP connector

For AI tools that support MCP. It needs the Python version of Canvas Getter and a terminal; the
installed app does not include a connector you can point a tool at.

1. Install Python 3.11 or newer, then download the code from
   [the project page](https://github.com/BradyZapf/CptS_322_BARD) (**Code → Download ZIP**) and
   unzip it.
2. Open a terminal in the unzipped folder, make a Python environment and install:
   ```
   python -m venv .venv
   .venv\Scripts\activate          # Windows
   source .venv/bin/activate       # macOS / Linux
   pip install .
   ```
3. In your AI tool's MCP settings, add a server whose command is the **full path** of
   `canvas-getter-mcp`: `.venv\Scripts\canvas-getter-mcp.exe` (Windows) or
   `.venv/bin/canvas-getter-mcp` (macOS / Linux) inside that folder.

It reads the coursework folder you chose in setup. Restart the connector if you change folders.

[Back to the README](../../README.md)
