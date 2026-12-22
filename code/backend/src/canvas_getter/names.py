"""Every name the product goes by, in one place (#76). Python code imports these. The files that
cannot (the installers, the workflows, pyproject.toml) are checked against them by
tests/test_s3_09_rename.py, so a name that changes here points at every file that must follow."""

APP_NAME = "Canvas Getter"  # what people read
SLUG = "canvas-getter"  # the command, the icons and the AI connector's id
PROGRAM = "CanvasGetter"  # the installed program and the downloads: no spaces
FEEDBACK_EMAIL = "ryan.brenner@wsu.edu"  # who gets "Send feedback" emails
RELEASES_URL = "https://github.com/BradyZapf/CptS_322_BARD/releases"  # where updates are
ARCHIVE_FOLDER = APP_NAME  # in the home folder, unless CANVAS_GETTER_HOME says otherwise
CONFIG_FOLDER = f".{SLUG}"
APP_FOLDER = f"{SLUG}-app"  # where the Linux installer puts the program

# automatic sync, as the computer's scheduler knows it
CRON_TAG = f"# {SLUG}-sync"
SYSTEMD_SERVICE = f"{SLUG}-sync.service"
SYSTEMD_TIMER = f"{SLUG}-sync.timer"
LAUNCHD_LABEL = f"com.{SLUG}.sync"
WINDOWS_TASK = f"{APP_NAME} Sync"
