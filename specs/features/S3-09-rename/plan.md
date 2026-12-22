# S3-09 Rename BARD to Canvas Getter: plan

1. A script does the mechanical rename in one commit: folders, imports, commands, settings and
   text. It changes nothing else, and the same tests pass before and after.
2. `code/backend/src/canvas_getter/names.py` (new) holds the names; the code imports them.
3. `schedule.py`: enable and disable also remove the old `bard-sync` cron line, systemd units,
   launchd entry and "BARD Sync" task.
4. Wording that a script cannot get right, by hand: page text, README, GETTING_STARTED,
   CONTRIBUTING, feature files, installer messages, the icon.
5. `code/backend/tests/test_s3_09_rename.py` (new): the names match everywhere, and old automatic
   sync entries are removed.

`models.py`: only the wording of one reason text changes.
