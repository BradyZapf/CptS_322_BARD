"""#132 / S3-10 R8: the installers. Spec: specs/features/S3-10-move-off-cli/ (R8).

The real bundles are built by .github/workflows/installers.yml (and by hand with
packaging/linux/build.sh). These tests check what can be checked without building: the
installed app's scheduled command, the entry point's command pass-through, the PyInstaller
spec, and the Linux install script, run against temporary folders only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from xml.etree import ElementTree

import pytest

from canvas_getter import cli, schedule
from canvas_getter.web import launcher

ROOT = Path(__file__).resolve().parents[3]
PACKAGING = ROOT / "packaging"
posix_only = pytest.mark.skipif(os.name != "posix" or shutil.which("sh") is None,
                                reason="file modes differ on Windows")


# ------------------------------------------------------------------ the scheduled command


def test_a_python_install_is_scheduled_as_python_dash_m_canvas_getter(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert schedule.sync_arguments() == ["-m", "canvas_getter", "sync", "--quiet"]


def test_the_installed_app_is_scheduled_as_the_program_itself(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert schedule.sync_arguments() == ["sync", "--quiet"]


@pytest.mark.parametrize("frozen", [False, True])
def test_every_scheduler_uses_the_same_command(monkeypatch, tmp_path, frozen):
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path)
    args = " ".join(schedule.sync_arguments())
    assert f" {args} >> " in schedule._cron_line("daily")
    task = ElementTree.fromstring(schedule._windows_task_xml("daily").encode("utf-16"))
    assert f" {args} >> " in task.findtext(f".//{_TASK_NS}Arguments")
    middle = "".join(f"<string>{a}</string>" for a in schedule.sync_arguments())
    monkeypatch.setattr(schedule, "_run", lambda *a, **k: None)
    schedule._enable_macos("daily")
    plist = (tmp_path / "Library" / "LaunchAgents" / schedule._PLIST).read_text()
    assert f"<string>{schedule.interpreter_path()}</string>{middle}</array>" in plist
    assert ("<string>-m</string>" in plist) is (not frozen)


def test_the_app_runs_a_command_it_is_given(monkeypatch):
    seen: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: seen.append(argv) or 7)
    monkeypatch.setattr(launcher, "launch", lambda user: pytest.fail("must not open the page"))
    assert launcher.main(["sync", "--quiet"]) == 7
    assert seen == [["sync", "--quiet"]]


def test_the_app_with_no_command_opens_the_page(monkeypatch):
    opened: list[object] = []
    monkeypatch.setattr(launcher, "launch", lambda user: opened.append(user) or "stopped")
    monkeypatch.setattr(sys, "argv", ["Canvas Getter"])
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)
    assert launcher.main() == 0 and len(opened) == 1


_TASK_NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
_AWKWARD = "Zoë & Jö's"  # a user name that is not safe to paste into XML


def _awkward_install(monkeypatch, tmp_path: Path) -> Path:
    program = tmp_path / _AWKWARD / "CanvasGetter.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(schedule, "interpreter_path", lambda: program)
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path / _AWKWARD)
    monkeypatch.setenv("CANVAS_GETTER_CONFIG", str(tmp_path / _AWKWARD / "config.json"))
    monkeypatch.setattr(schedule, "_run", lambda *a, **k: None)
    return program


@pytest.mark.parametrize("every", ["daily", "weekly"])
def test_the_windows_task_file_is_real_utf16_xml_for_any_user_name(monkeypatch, tmp_path, every):
    program = _awkward_install(monkeypatch, tmp_path)
    schedule._enable_windows(every)
    data = (tmp_path / _AWKWARD / "canvas-getter-sync.xml").read_bytes()
    assert data.startswith((b"\xff\xfe", b"\xfe\xff"))  # the byte order mark
    task = ElementTree.fromstring(data)  # the parser reads the bytes as schtasks would
    arguments = task.findtext(f".//{_TASK_NS}Arguments")
    log = tmp_path / _AWKWARD / "sync.log"
    assert arguments == f'/d /c ""{program}" sync --quiet >> "{log}" 2>&1"'


def test_the_windows_task_also_syncs_on_battery(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "_state_dir", lambda: tmp_path)
    task = ElementTree.fromstring(schedule._windows_task_xml("daily").encode("utf-16"))
    for setting in ("DisallowStartIfOnBatteries", "StopIfGoingOnBatteries"):
        assert task.findtext(f"{_TASK_NS}Settings/{_TASK_NS}{setting}") == "false"


def test_the_mac_job_file_is_xml_for_any_user_name(monkeypatch, tmp_path):
    program = _awkward_install(monkeypatch, tmp_path)
    schedule._enable_macos("daily")
    plist = (tmp_path / _AWKWARD / "Library" / "LaunchAgents" / schedule._PLIST).read_bytes()
    texts = [node.text for node in ElementTree.fromstring(plist).iter("string")]
    assert str(program) in texts and texts.count(str(tmp_path / _AWKWARD / "sync.log")) == 2


# ------------------------------------------------------------------ build files


def test_pyinstaller_is_a_build_only_extra():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert any(d.startswith("pyinstaller") for d in project["optional-dependencies"]["build"])
    assert not any("pyinstaller" in d.lower() for d in project["dependencies"])


def _spec_list(spec: str, name: str) -> list[str]:
    import ast
    start = spec.index(f"{name} = [")
    return ast.literal_eval(spec[start + len(name) + 3:spec.index("]", start) + 1])


def test_the_bundle_has_search_by_meaning_and_leaves_out_ocr():
    # #132: search by meaning is always included, so its libraries are bundled; OCR's
    # (PyTorch, transformers: gigabytes) never are.
    spec = (PACKAGING / "canvas-getter.spec").read_text()
    excludes = _spec_list(spec, "EXCLUDES")
    for heavy in ("torch", "torchvision", "transformers"):
        assert heavy in excludes
    for needed in ("fastembed", "onnxruntime", "numpy", "PIL", "tokenizers", "huggingface_hub"):
        assert needed not in excludes
    assert "fastembed" in _spec_list(spec, "SEMANTIC") and 'collect_submodules("fastembed")' in spec
    assert 'collect_data_files("canvas_getter.web")' in spec  # the page's templates and scripts
    assert "canvas_getter_launch.py" in spec
    launch = (PACKAGING / "canvas_getter_launch.py").read_text()
    assert "from canvas_getter.web.launcher import main" in launch
    # the page's helper process starts the frozen program again; without this it fails
    assert launch.index("multiprocessing.freeze_support()") < launch.index("sys.exit(main())")


def test_the_bundle_has_the_mcp_connector_as_a_second_console_program():
    spec = (PACKAGING / "canvas-getter.spec").read_text()
    assert 'analysis("canvas_getter_mcp_launch.py")' in spec
    assert 'program(connector, name="canvas-getter-mcp", console=True)' in spec  # console on every system
    assert spec.index("coll = COLLECT(mcp_exe,") < spec.index("exe, a.binaries")  # the app last
    assert '"LSBackgroundOnly": False' in spec and '"CFBundleExecutable": "CanvasGetter"' in spec
    assert "mcp.server.stdio" in _spec_list(spec, "CONNECTOR")
    assert "mcp" in _spec_list(spec, "CONNECTOR_METADATA")
    launch = (PACKAGING / "canvas_getter_mcp_launch.py").read_text()
    assert launch.index("multiprocessing.freeze_support()  #") < launch.index("ai_connector import")
    assert "print(" not in launch  # stdout is MCP only


def test_the_windows_installer_also_closes_the_connector():
    iss = (PACKAGING / "windows" / "canvas-getter.iss").read_text()
    kill = "/F /IM canvas-getter-mcp.exe"
    assert kill in iss[iss.index("function PrepareToInstall"):]
    assert kill in iss[iss.index("\n[UninstallRun]"):iss.index("\n[Code]")]


def test_both_smoke_tests_talk_to_the_built_connector():
    flow = (ROOT / ".github" / "workflows" / "installers.yml").read_text()
    assert 'check_connector.py "$T/data/canvas-getter-app/CanvasGetter/canvas-getter-mcp"' in flow
    assert 'check_connector.py "$app\\canvas-getter-mcp.exe"' in flow


@pytest.mark.skipif(not Path("/proc/self/exe").exists(), reason="needs /proc (Linux)")
@posix_only
@pytest.mark.parametrize("args", [(), ("--remove",)])
def test_nothing_changes_while_an_ai_app_runs_the_connector(tmp_path, args):
    stage = _fake_download(tmp_path)
    shutil.copy(os.path.realpath("/bin/sh"), stage / "CanvasGetter" / "canvas-getter-mcp")
    assert _install(stage, tmp_path).returncode == 0
    app = tmp_path / "data" / "canvas-getter-app" / "CanvasGetter"
    (app / "old-file").write_text("old")
    running = subprocess.Popen([str(app / "canvas-getter-mcp"), "-c", "read line"],
                               stdin=subprocess.PIPE)
    try:
        result = _install(stage, tmp_path, *args)
    finally:
        running.communicate(b"\n", timeout=30)
    assert result.returncode == 1 and "An AI app is using Canvas Getter" in result.stderr
    assert (app / "old-file").exists()


def test_search_by_meaning_is_a_main_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert any(d.startswith("fastembed") for d in project["dependencies"])
    assert "semantic" not in project["optional-dependencies"]


def test_the_windows_installer_is_per_user_with_a_desktop_shortcut():
    iss = (PACKAGING / "windows" / "canvas-getter.iss").read_text()
    assert "PrivilegesRequired=lowest" in iss
    assert "{userdesktop}\\Canvas Getter" in iss and "OutputBaseFilename=CanvasGetter-setup" in iss


def test_the_windows_installer_closes_the_app_and_removes_automatic_sync():
    iss = (PACKAGING / "windows" / "canvas-getter.iss").read_text()
    assert "CloseApplications=force" in iss and "RestartApplications=no" in iss
    update = iss[iss.index("function PrepareToInstall"):]
    assert "taskkill.exe" in update and "/F /IM CanvasGetter.exe" in update
    run = iss[iss.index("\n[UninstallRun]"):iss.index("\n[Code]")]
    # stop the running app, then turn sync off with the program, then by name as a fallback
    assert run.index("/F /IM CanvasGetter.exe") < run.index('Parameters: "schedule off"') \
        < run.index('/Delete /TN ""Canvas Getter Sync"" /F')


def test_the_windows_smoke_test_turns_sync_on_and_off_and_updates_while_open():
    flow = (ROOT / ".github" / "workflows" / "installers.yml").read_text()
    smoke = flow[flow.index("Windows smoke test"):flow.index("name: macOS disk image")]
    for step in ('Schedule "enable(\'daily\')"', 'Schedule "disable()"',
                 'schtasks /Query /TN "Canvas Getter Sync"', 'if ($time -eq "update") { OpenApp }',
                 "uninstalling left the automatic sync task", "/RESTARTEXITCODE=3010"):
        assert step in smoke


def test_a_release_needs_windows_and_publishes_whatever_else_was_built():
    flow = (ROOT / ".github" / "workflows" / "installers.yml").read_text()
    release = flow[flow.index("\n  release:"):]
    assert "if: always() && startsWith(github.ref, 'refs/tags/v')" in release
    assert "The Windows installer was not built, so nothing is published" in release
    for name in ("CanvasGetter-setup.exe", "CanvasGetter-linux.tar.gz",
                 "CanvasGetter-Mac-apple-chip.dmg", "CanvasGetter-Mac-intel.dmg"):
        assert f" {name}\n" in release
    assert "sha256sum * > ../SHA256SUMS.txt" in release and 'NOTES="docs/releases/v$VERSION.md"' in release
    assert '*-*) PRE="--prerelease"' in release


def test_the_workflow_builds_all_three_on_a_tag_or_by_hand():
    flow = (ROOT / ".github" / "workflows" / "installers.yml").read_text()
    assert "workflow_dispatch" in flow and 'tags: ["v*"]' in flow
    for os_name in ("ubuntu-latest", "windows-latest", "macos-latest"):
        assert os_name in flow
    for output in ("CanvasGetter-linux.tar.gz", "CanvasGetter-setup.exe", "CanvasGetter.dmg"):
        assert f"dist/{output}" in flow


# ------------------------------------------------------------------ the Linux install script


def _fake_download(tmp_path: Path) -> Path:
    """What build.sh puts in the tar.gz, with a stand-in program."""
    stage = tmp_path / "CanvasGetter-linux"
    (stage / "CanvasGetter").mkdir(parents=True)
    program = stage / "CanvasGetter" / "CanvasGetter"
    program.write_text("#!/bin/sh\necho stand-in\n")
    program.chmod(0o755)
    shutil.copy(PACKAGING / "linux" / "install.sh", stage / "install.sh")
    shutil.copy(PACKAGING / "canvas-getter.png", stage / "canvas-getter.png")
    return stage


def _install(stage: Path, tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "XDG_DATA_HOME": str(tmp_path / "data"), "CANVAS_GETTER_DESKTOP_DIR": str(tmp_path / "desk")}
    return subprocess.run(["sh", str(stage / "install.sh"), *args], env=env,
                          capture_output=True, text=True, timeout=60)


@posix_only
def test_remove_turns_automatic_sync_off_before_the_program_goes(tmp_path):
    stage = _fake_download(tmp_path)
    calls = tmp_path / "calls"
    (stage / "CanvasGetter" / "CanvasGetter").write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n')
    assert _install(stage, tmp_path).returncode == 0
    assert not calls.exists()
    result = _install(stage, tmp_path, "--remove")
    assert result.returncode == 0, result.stderr
    assert calls.read_text() == "schedule off\n"


@posix_only
def test_remove_still_removes_when_sync_cannot_be_turned_off(tmp_path):
    stage = _fake_download(tmp_path)
    (stage / "CanvasGetter" / "CanvasGetter").write_text("#!/bin/sh\nexit 1\n")
    assert _install(stage, tmp_path).returncode == 0
    result = _install(stage, tmp_path, "--remove")
    assert result.returncode == 0 and "Automatic sync could not be turned off" in result.stderr
    assert not (tmp_path / "data" / "canvas-getter-app").exists()


@pytest.mark.skipif(not Path("/proc/self/exe").exists(), reason="needs /proc (Linux)")
@pytest.mark.parametrize("args", [(), ("--remove",)])
def test_nothing_changes_while_the_app_is_running(tmp_path, args):
    stage = _fake_download(tmp_path)
    # a real program (a script would show up as the shell that runs it): the shell, waiting
    shutil.copy(os.path.realpath("/bin/sh"), stage / "CanvasGetter" / "CanvasGetter")
    assert _install(stage, tmp_path).returncode == 0
    app = tmp_path / "data" / "canvas-getter-app" / "CanvasGetter"
    (app / "old-file").write_text("old")
    running = subprocess.Popen([str(app / "CanvasGetter"), "-c", "read line"], stdin=subprocess.PIPE)
    try:
        result = _install(stage, tmp_path, *args)
    finally:
        running.communicate(b"\n", timeout=30)
    assert result.returncode == 1 and "is running, so nothing was changed" in result.stderr
    assert (app / "old-file").exists()


@posix_only
def test_install_puts_the_app_a_menu_entry_and_a_desktop_shortcut(tmp_path):
    stage = _fake_download(tmp_path)
    (tmp_path / "desk").mkdir()
    result = _install(stage, tmp_path)
    assert result.returncode == 0, result.stderr
    app = tmp_path / "data" / "canvas-getter-app"
    assert os.access(app / "CanvasGetter" / "CanvasGetter", os.X_OK) and (app / "canvas-getter.png").exists()
    for entry in (tmp_path / "data" / "applications" / "canvas-getter.desktop", tmp_path / "desk" / "canvas-getter.desktop"):
        text = entry.read_text()
        assert f'Exec="{app}/CanvasGetter/CanvasGetter"' in text and "Terminal=false" in text
        assert f"Icon={app}/canvas-getter.png" in text
    assert "installed" in result.stdout
    assert not (tmp_path / "home").exists()  # nothing else in the home folder


@posix_only
def test_installing_again_replaces_the_old_program_whole(tmp_path):
    stage = _fake_download(tmp_path)
    assert _install(stage, tmp_path).returncode == 0
    old = tmp_path / "data" / "canvas-getter-app" / "CanvasGetter" / "left-over"
    old.write_text("old")
    assert _install(stage, tmp_path).returncode == 0
    assert not old.exists()


@posix_only
def test_without_a_desktop_folder_only_the_menu_entry_is_written(tmp_path):
    stage = _fake_download(tmp_path)
    assert _install(stage, tmp_path).returncode == 0
    assert (tmp_path / "data" / "applications" / "canvas-getter.desktop").exists()
    assert not (tmp_path / "desk").exists()


@posix_only
def test_an_incomplete_download_is_refused_plainly(tmp_path):
    stage = _fake_download(tmp_path)
    shutil.rmtree(stage / "CanvasGetter")
    result = _install(stage, tmp_path)
    assert result.returncode == 1 and "Unpack the whole download" in result.stderr
    assert not (tmp_path / "data").exists()


@posix_only
def test_remove_deletes_the_app_and_shortcuts_but_keeps_the_archive(tmp_path):
    stage = _fake_download(tmp_path)
    (tmp_path / "desk").mkdir()
    archive = tmp_path / "home" / "Canvas Getter" / "COURSE" / "page.md"
    archive.parent.mkdir(parents=True)
    archive.write_text("kept")
    assert _install(stage, tmp_path).returncode == 0
    result = _install(stage, tmp_path, "--remove")
    assert result.returncode == 0 and "kept" in result.stdout
    assert not (tmp_path / "data" / "canvas-getter-app").exists()
    assert not (tmp_path / "data" / "applications" / "canvas-getter.desktop").exists()
    assert not (tmp_path / "desk" / "canvas-getter.desktop").exists()
    assert archive.read_text() == "kept"


@posix_only
def test_remove_refuses_a_folder_not_named_canvas_getter_app(tmp_path):
    stage = _fake_download(tmp_path)
    precious = tmp_path / "precious"
    precious.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data"),
           "CANVAS_GETTER_DESKTOP_DIR": str(tmp_path / "desk"), "CANVAS_GETTER_APP_DIR": str(precious)}
    result = subprocess.run(["sh", str(stage / "install.sh"), "--remove"], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and precious.exists()


# ------------------------------------------------------------------ which archive the app opens

_WHERE = ("import sys; from canvas_getter.web import launcher; from canvas_getter import cli;"
          "seen = []; launcher.launch = lambda user: seen.append(user) or 'stopped';"
          "launcher.main([]); u = seen[0];"
          "print(u.storage_path); print(u.config_file)")


def _resolve_home(tmp_path: Path, **extra: str) -> list[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CANVAS_GETTER_HOME", "CANVAS_GETTER_CONFIG")}
    env.update({"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), **extra})
    result = subprocess.run([sys.executable, "-c", _WHERE], env=env, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()[-2:]


def test_the_app_opens_the_same_archive_as_python_dash_m_canvas_getter(tmp_path):
    # Ryan: the installed shortcut opens the real archive, ~/Canvas Getter, like the commands do.
    assert _resolve_home(tmp_path) == [str(tmp_path / "Canvas Getter"), str(tmp_path / ".canvas-getter" / "config.json")]


def test_the_app_honors_canvas_getter_home_and_canvas_getter_config(tmp_path):
    home, config = tmp_path / "elsewhere", tmp_path / "cfg.json"
    assert _resolve_home(tmp_path, CANVAS_GETTER_HOME=str(home), CANVAS_GETTER_CONFIG=str(config)) == [str(home), str(config)]


def test_the_launcher_and_the_cli_use_the_same_defaults():
    import inspect

    from canvas_getter.user import User
    assert "User()" in inspect.getsource(launcher.main) and "User()" in inspect.getsource(cli.main)
    # nothing given means: CANVAS_GETTER_HOME, else the folder chosen in setup (#132), else ~/Canvas Getter
    defaults = inspect.signature(User).parameters
    assert defaults["storage_path"].default is None and defaults["config_file"].default is not None
