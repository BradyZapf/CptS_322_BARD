# Backend

The `canvas_getter` package: the Canvas connection, the sync, the search index, the command line,
the AI connector and the web page.

From the repository root, with Python 3.11 or newer:

```
pip install -e ".[dev]"         # set up
canvas-getter-launch            # run it: opens the page, like the desktop shortcut
canvas-getter --help            # or use the command line
pytest                          # test it
```

[GETTING_STARTED.md](../../GETTING_STARTED.md) has the full setup, including the virtual
environment and optional OCR.
