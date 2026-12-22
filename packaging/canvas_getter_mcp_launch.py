"""The installed app's MCP connector: what PyInstaller freezes into canvas-getter-mcp.

An AI app (such as Claude) starts it and talks MCP over stdin and stdout, so it prints nothing else
there. It is canvas_getter.ai_connector.main, the same as the canvas-getter-mcp command.
"""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # first: a helper process must not start the connector again
    from canvas_getter.ai_connector import main

    sys.exit(main())
