# Using it with an AI tool

Optional. Canvas Getter has no AI inside, but your own AI tool can read what it saved.

**Before you start:** whatever an AI tool reads is sent to that tool's provider. Discussions hold
classmates' names and replies, and course materials may be copyrighted. Share only what you need,
and check your class's rules on AI.

In Canvas Getter, click **Use it with AI** in the top menu. It has the files, buttons and
addresses for your computer.

## 1. Any chatbot

For ChatGPT, Gemini, Claude, Copilot, NotebookLM and others.

1. Click **Download** next to a course. You get one text file.
2. Attach the file in a chat or a project.
3. Ask your question.

The file holds the course's assignments, pages, announcements and the text of its PDF and Word
files, each under the name of its source, after a short instruction to the AI. Discussions and the
files you handed in are left out unless you tick them. Canvas Getter does not save grades. Files
with no readable text (such as slides) are listed by name; attach those yourself. A very big course
comes as numbered parts, each under 30 MB and 500,000 words. Free ChatGPT allows only a few
uploads a day; NotebookLM takes many files. A chatbot may read only part of a very big file.

To send only some items instead, open a course and click **Export this course**.

## 2. Claude app

The Claude app can then search and read your saved coursework itself, through the connector (MCP)
that comes with the installed app.

1. Click **Download the Claude extension** (`canvas-getter.mcpb`).
2. Double-click the file, or in the Claude app open **Settings**, **Extensions** and drag it in.
3. Click **Install**.

The file only says where the connector is on this computer, so download it again if you move or
reinstall Canvas Getter somewhere else. If it does not work, the page has the settings to paste
under **If that does not work** (Claude app **Settings**, **Developer**, **Edit Config**).

A connected app (this one or the ones below) can also open the picture of a page to read
handwriting itself, if the app can read pictures. The picture then goes to that AI's maker.

## 3. ChatGPT desktop app

Copy the program address from the page. In ChatGPT open **Settings**, **MCP servers**, **Add
server**, choose **STDIO**, paste the address, click **Save**, then **Restart**
([OpenAI's steps](https://learn.chatgpt.com/docs/extend/mcp)). This may depend on your plan.

## 4. Coding tools

The page has links that add the connector to VS Code, Cursor and LM Studio, and lines to copy for
Claude Code and Codex. Or open your coursework folder in an agent and say:

> Read README-for-AI.md first, then answer from these files and name the file you used. Do not
> change anything.

`README-for-AI.md` appears in the folder after a sync.

## If you run the Python version

`pip install .` in the project folder also installs the connector: the `canvas-getter-mcp` command,
in `.venv\Scripts` (Windows) or `.venv/bin` (macOS / Linux). The **Use it with AI** page shows its
full path. It reads the folder you chose in setup; restart your AI app if you change folders.

[Back to the README](../../README.md)
