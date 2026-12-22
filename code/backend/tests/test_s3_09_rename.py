"""S3-09 / #76: one name everywhere. Spec: specs/features/S3-09-rename/.

Python code imports canvas_getter.names. The installers, workflows and pyproject.toml cannot, so
these tests read them and fail when one uses another name.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from canvas_getter import names, schedule

ROOT = Path(__file__).resolve().parents[3]
PACKAGING = ROOT / "packaging"
WORKFLOW = ROOT / ".github" / "workflows" / "installers.yml"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ------------------------------------------------------------------ the names match


def test_the_commands_are_the_new_ones_and_the_old_ones_are_gone():
    scripts = tomllib.loads(_read(ROOT / "pyproject.toml"))["project"]["scripts"]
    assert set(scripts) == {names.SLUG, f"{names.SLUG}-web", f"{names.SLUG}-mcp", f"{names.SLUG}-launch"}


def test_the_linux_installer_uses_the_names():
    build, install = _read(PACKAGING / "linux" / "build.sh"), _read(PACKAGING / "linux" / "install.sh")
    assert f"dist/{names.PROGRAM}-linux" in build and f"dist/pyinstaller/{names.PROGRAM}" in build
    assert f"$DATA/{names.APP_FOLDER}" in install and f"*/{names.APP_FOLDER})" in install
    assert f"\nName={names.APP_NAME}\n" in install and f"ENTRY={names.SLUG}.desktop" in install
    assert f'Exec="$APP_DIR/{names.PROGRAM}/{names.PROGRAM}"' in install


def test_the_windows_installer_uses_the_names():
    iss = _read(PACKAGING / "windows" / f"{names.SLUG}.iss")
    assert f"\nAppName={names.APP_NAME}\n" in iss and f"\nOutputBaseFilename={names.PROGRAM}-setup\n" in iss
    assert f"{{app}}\\{names.PROGRAM}.exe" in iss and f"{{userdesktop}}\\{names.APP_NAME}" in iss


def test_the_mac_installer_uses_the_names():
    dmg, spec = _read(PACKAGING / "macos" / "build_dmg.sh"), _read(PACKAGING / f"{names.SLUG}.spec")
    # quoted: the name has a space, and the shell would read it as two words
    assert f'-volname "{names.APP_NAME}"' in dmg and f"dist/{names.PROGRAM}.dmg" in dmg
    assert f'name="{names.PROGRAM}.app"' in spec and spec.count(f'name="{names.PROGRAM}"') == 2
    assert f'"CFBundleDisplayName": "{names.APP_NAME}"' in spec


def test_the_workflow_uploads_the_files_the_installers_build():
    workflow = _read(WORKFLOW)
    for built in (f"{names.PROGRAM}-linux.tar.gz", f"{names.PROGRAM}-setup.exe", f"{names.PROGRAM}.dmg"):
        assert f"dist/{built}" in workflow
    assert set(re.findall(r"artifact: (\S+)", workflow)) == {
        f"{names.PROGRAM}-{os}" for os in ("Linux", "Windows", "macOS-apple-chip", "macOS-intel")}


@pytest.mark.parametrize("file", [".gitignore", ".dockerignore"])
def test_old_and_new_archives_and_settings_stay_out_of_the_repo(file):
    lines = {line.strip().strip("/") for line in _read(ROOT / file).splitlines()}
    assert {names.ARCHIVE_FOLDER, names.CONFIG_FOLDER, "BARD", ".bard"} <= lines


# ------------------------------------------------------------------ automatic sync an older BARD set up

OTHER_JOB = "0 9 * * * other-job\n"
OLD_LINE = "0 8 * * * python -m bard sync --quiet # bard-sync\n"
STOP_OLD = ["systemctl", "--user", "disable", "--now", "bard-sync.timer"]
RELOAD = ["systemctl", "--user", "daemon-reload"]


class Computer:
    """A computer whose scheduler is made up: nothing here reaches the real one."""

    def __init__(self, home: Path):
        self.commands: list[list[str]] = []
        self.fails: list[list[str]] = []
        self.crontab, self.system, self.systemd = OTHER_JOB, "Linux", True
        self.tasks: set[str] = set()
        units = home / ".config" / "systemd" / "user"
        self.units = [units / "bard-sync.timer", units / "bard-sync.service"]
        self.plist = home / "Library" / "LaunchAgents" / "com.bard.sync.plist"

    def run(self, args: list[str]) -> None:
        self.commands.append(args)
        if args in self.fails:
            raise OSError("the scheduler said no")

    def write_crontab(self, content: str) -> None:
        self.crontab = content

    def leave_old(self, *files: Path) -> None:
        for file in files:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("old")


@pytest.fixture
def computer(tmp_path, monkeypatch) -> Computer:
    c = Computer(tmp_path)
    monkeypatch.delenv("CANVAS_GETTER_CONFIG", raising=False)
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path)
    monkeypatch.setattr(schedule, "system_name", lambda: c.system)
    monkeypatch.setattr(schedule, "_has_user_systemd", lambda: c.systemd)
    monkeypatch.setattr(schedule, "_run", c.run)
    monkeypatch.setattr(schedule, "_read_crontab", lambda: c.crontab)
    monkeypatch.setattr(schedule, "_write_crontab", c.write_crontab)
    monkeypatch.setattr(schedule, "_task_scheduler_has", lambda task: task in c.tasks)
    return c


def test_turning_sync_off_removes_an_old_systemd_job_even_with_no_new_one(computer):
    computer.leave_old(*computer.units)
    schedule.disable()
    assert computer.commands == [STOP_OLD, RELOAD]
    assert not any(unit.exists() for unit in computer.units)


def test_turning_sync_on_replaces_the_old_job_with_the_new_one(computer):
    computer.leave_old(*computer.units)
    schedule.enable("daily")
    assert computer.commands[:2] == [STOP_OLD, RELOAD]
    assert computer.commands[-1][-1] == names.SYSTEMD_TIMER
    assert schedule.status().startswith("daily")


@pytest.mark.parametrize("turn", [lambda: schedule.enable("daily"), schedule.disable], ids=["on", "off"])
@pytest.mark.parametrize("systemd", [True, False])
def test_an_old_cron_line_goes_and_other_jobs_stay(computer, turn, systemd):
    computer.systemd, computer.crontab = systemd, OTHER_JOB + OLD_LINE
    turn()
    assert "bard" not in computer.crontab and OTHER_JOB in computer.crontab


def test_a_failing_step_is_reported_and_the_rest_is_still_removed(computer):
    computer.leave_old(*computer.units)
    computer.crontab, computer.fails = OTHER_JOB + OLD_LINE, [STOP_OLD]
    with pytest.raises(OSError, match="said no"):
        schedule.disable()
    assert not any(unit.exists() for unit in computer.units) and computer.crontab == OTHER_JOB


def test_an_old_mac_job_is_unloaded_and_removed(computer):
    computer.system = "Darwin"
    computer.leave_old(computer.plist)
    schedule.disable()
    assert computer.commands == [["launchctl", "unload", str(computer.plist)]]
    assert not computer.plist.exists()


def test_an_old_windows_task_is_deleted(computer):
    computer.system, computer.tasks = "Windows", {"BARD Sync"}
    schedule.disable()
    assert computer.commands == [["schtasks", "/Delete", "/TN", "BARD Sync", "/F"]]


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
def test_with_nothing_old_turning_sync_off_runs_no_command(computer, system):
    computer.system = system
    schedule.disable()
    assert computer.commands == [] and computer.crontab == OTHER_JOB


def test_a_computer_without_crontab_can_still_turn_sync_on(computer, monkeypatch):
    def missing() -> str:
        raise FileNotFoundError("crontab")
    monkeypatch.setattr(schedule, "_read_crontab", missing)
    schedule.enable("daily")
    assert schedule.status().startswith("daily")
