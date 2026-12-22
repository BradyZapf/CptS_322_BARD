"""The installed app's entry point (#132): what PyInstaller freezes into the BARD program.

Double-clicked (the desktop shortcut): open BARD's page in the browser, starting it if needed.
With a command (`BARD sync --quiet`, what the computer's scheduler runs for automatic sync):
run that command. Both are bard_web.launcher.main.
"""

import multiprocessing
import sys

from bard_web.launcher import main

if __name__ == "__main__":
    # The page reads the archive in a helper process (browse.py, "spawn"), which starts this
    # same program again with Python's own arguments. Without this, those arguments reach the
    # bard command and fail ("invalid choice"), and the helper never runs.
    multiprocessing.freeze_support()
    sys.exit(main())
