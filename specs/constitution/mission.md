# Mission

Canvas Getter downloads a student's Canvas coursework to their own computer so they can search it and
point their own AI tool at it. The app itself only sends network requests to the student's own
Canvas, plus the model downloads the student or setup asks for. What the student shares after
that is their choice: an AI tool that reads the archive sends what it reads to that AI's
provider. Canvas Getter only reads from Canvas; it never writes to it.

*(Change this statement only as a team.)*

## Who it is for

Students. (Instructors are out of scope for now.)

| User | How they use Canvas Getter |
|---|---|
| Student with no AI tool | the local web page: browse and search (everyone gets this) |
| Student with a coding agent | the agent reads the archive folder directly, or uses `canvas-getter search` |
| Student with a desktop AI app | the AI connector (stdio MCP) |
| Student with only a browser chatbot | export a selection as one document and paste it |

## Rules every change must keep

These come from the non-functional requirements (NFR-01..07). A pull request that breaks one is
not merged, however good the feature is.

1. **Read-only.** Canvas Getter sends only GET requests to Canvas. Nothing in the code may create,
   change or delete anything in Canvas.
2. **Data-local (NFR-01).** Canvas Getter itself sends coursework and the token nowhere except the
   user's own computer and their own school's Canvas. Its only network requests are GETs to
   that Canvas, and the OCR and search-by-meaning model downloads, only when the user asks for
   them (`canvas-getter ocr download`, `canvas-getter semantic download`) or setup does. No analytics, no cloud, no "phone home".
   What the user shares is their choice: an AI tool that reads the archive (the folder,
   `canvas-getter search` or the connector) sends what it reads to that AI's provider. The docs say so,
   and never promise that nothing leaves the computer.
3. **The folder is the interface.** Every original is kept, and every readable thing gets a
   plain-text `.md` copy beside it. The search index is built from those files and can always
   be rebuilt. Anything (an editor, grep, an AI agent) can read the folder.
4. **Canvas Getter is not an AI or a chatbot.** It is an archive and search tool for your own
   coursework. It does not answer questions or write text. AI tools can connect to it (through
   the export and the local MCP connector) and use what it finds, but the AI lives in those
   tools, not in Canvas Getter. Search by meaning (S3-13) is allowed under this rule: its embedding
   model only turns text into numbers so similar passages can be found. It writes nothing, and
   search still returns the real passages from the archive. The model runs on the user's
   computer and is downloaded once: by first-time setup right after the user connects (#132),
   or by `canvas-getter semantic download`. Downloading it sends none of the user's data.
5. **Token safety (NFR-06).** The token lives in one file readable only by the user, and only
   `CanvasConnection` uses it. It is never printed, logged or committed.
6. **Works offline after a sync (NFR-02)**, and on Windows, macOS and Linux (NFR-07).
7. **Tests never use a real Canvas account or real Canvas data.** Hand-written fake data only.
8. **Honest reporting.** If something was not downloaded, say what and why (FR-04). "Unknown"
   is not "zero", and "handed in somewhere else" is not "missing".
