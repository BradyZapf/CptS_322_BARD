"""The installed app's entry point (#132): what PyInstaller freezes into the Canvas Getter program.

Double-clicked (the desktop shortcut): open Canvas Getter's page in the browser, starting it if needed.
With a command (`Canvas Getter sync --quiet`, what the computer's scheduler runs for automatic sync):
run that command. Both are canvas_getter.web.launcher.main.
"""

import multiprocessing
import sys

from canvas_getter.web.launcher import main

if __name__ == "__main__":
    # The page reads the archive in a helper process (browse.py, "spawn"), which starts this
    # same program again with Python's own arguments. Without this, those arguments reach the
    # canvas-getter command and fail ("invalid choice"), and the helper never runs.
    multiprocessing.freeze_support()
    sys.exit(main())
