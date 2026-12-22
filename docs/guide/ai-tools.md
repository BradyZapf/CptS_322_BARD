# Using it with an AI tool

Optional. Canvas Getter has no AI inside, but your own AI tool can read what it saved.

**Before you start:** whatever an AI tool reads is sent to that tool's provider. Discussions hold
classmates' names and replies, and course materials may be copyrighted. Share only what you need,
and check your class's rules on AI.

In Canvas Getter, click **Use it with AI** in the top menu. It shows the settings and addresses for
your computer, with Copy buttons. There are three ways.

## 1. The Claude app on this computer

Claude can then search and read your saved coursework itself. The installed app includes the
connector (MCP) this needs, so there is nothing else to install.

1. Open the Claude app's menu in your computer's menu bar and choose **Settings**, then
   **Developer**, then **Edit Config**.
2. Paste the settings from the **Use it with AI** page into that file and save it. If the file
   already has entries, keep them and add the Canvas Getter part beside them.
3. Quit the Claude app completely, open it again, and ask a question.

Other AI apps that support MCP can use the same program as their server command.

## 2. Claude Code or another agent that opens folders

Open your coursework folder in the agent and say:

> Read README-for-AI.md first, then answer from these files and name the file you used. Do not
> change anything.

`README-for-AI.md` appears in the folder after a sync. Claude Code can also use the connector; the
page shows the one line that adds it.

## 3. Any chatbot

1. Open a course and click **Export this course**.
2. Tick the items you want, or tick nothing to include them all. Click **Copy** (a long course has
   one button for each part).
3. Paste into the chat and ask your question.

The export is text from **assignments, pages and announcements only**. Attach PDFs and other files
yourself from your coursework folder. If the chatbot says the text is too long, tick fewer items.

## If you run the Python version

`pip install .` in the project folder also installs the connector: the `canvas-getter-mcp` command,
in `.venv\Scripts` (Windows) or `.venv/bin` (macOS / Linux). The **Use it with AI** page shows its
full path. It reads the folder you chose in setup; restart your AI app if you change folders.

[Back to the README](../../README.md)
