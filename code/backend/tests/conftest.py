"""Shared test setup.

A test that hits a method still raising NotImplementedError is reported as SKIPPED
("not built yet: story S1-0x") instead of failing. So on day one the whole suite is green,
and as each story is built, its tests flip from skipped to passed (or failed).
`pytest -rs` lists what is still waiting.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# DIAGNOSTIC (temporary): when BARD_HANG_TIMEOUT is set, arm a faulthandler watchdog that
# dumps every thread's stack to BARD_HANG_FILE and aborts after that many seconds. The dump is
# written to a file (PowerShell on CI swallows the native-abort stderr) so a later step can
# print it. Used to locate a Windows-only CI hang. Remove before merge.
if os.environ.get("BARD_HANG_TIMEOUT"):
    import atexit
    import faulthandler
    _hang_file = open(os.environ.get("BARD_HANG_FILE", "hang.txt"), "w")  # noqa: SIM115
    atexit.register(_hang_file.close)
    faulthandler.dump_traceback_later(
        int(os.environ["BARD_HANG_TIMEOUT"]), exit=True, file=_hang_file)


# Skip allowlist (issue #97). A test may be skipped only for one of these
# reasons; the check matches on substring so the exact OS detail after the colon
# does not matter. Any other skip means a test silently stopped running, which
# the CI "no unexpected skips" gate must catch. Add a reason here only when the
# skip is a true platform limit (CI runs Linux, macOS and Windows), never to
# hide a test that broke.
ALLOWED_SKIP_REASONS = (
    "time.tzset is not available on Windows",
    "file modes differ on Windows",
    "this OS account cannot make symbolic links",
    "checks the Windows branch",  # #59: the Windows-only test is skipped on Linux and macOS
)

# Collected during the run, graded at the end.
_unexpected_skips: list[str] = []


def _skip_reason(rep) -> str:
    """The human reason text from a skip report, whatever shape pytest used."""
    longrepr = rep.longrepr
    # A plain skip is a (path, lineno, "Skipped: reason") tuple.
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        text = str(longrepr[2])
        return text.split("Skipped: ", 1)[-1]
    # skipif / marker skips expose the reason on the wrapped keyword.
    for key in ("Skipped", "reason"):
        value = getattr(longrepr, key, None)
        if value:
            return str(value)
    return str(longrepr)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" and call.excinfo and call.excinfo.errisinstance(NotImplementedError):
        rep.outcome = "skipped"
        rep.longrepr = (str(item.path), item.location[1] or 0,
                        str(call.excinfo.value))
    if rep.skipped:
        reason = _skip_reason(rep)
        if not any(allowed in reason for allowed in ALLOWED_SKIP_REASONS):
            _unexpected_skips.append(f"{item.nodeid}: {reason}")


def pytest_sessionfinish(session, exitstatus):
    """Fail the session if any test skipped for a reason not on the allowlist."""
    if not _unexpected_skips:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("")
        reporter.write_line("Unexpected skipped test(s) (issue #97 skip allowlist):",
                            red=True, bold=True)
        for line in _unexpected_skips:
            reporter.write_line(f"  {line}", red=True)
        reporter.write_line("Add the reason to ALLOWED_SKIP_REASONS in "
                            "conftest.py only if it is a true platform limit.",
                            red=True)
    # Turn a green-but-skipping run into a failure.
    session.exitstatus = 1


@pytest.fixture
def archive(tmp_path):
    """An empty archive folder for one test, owner-only like a real ~/BARD (#59)."""
    d = tmp_path / "BARD"
    d.mkdir()
    if os.name == "posix":
        os.chmod(d, 0o700)
    return d


# S3-13: no test may use (or download) the real embedding model unless it is marked
# `real_model`. Every other test sees an empty model folder, so load_embedder() reports search by
# meaning as off, the same on a laptop with the model downloaded as on CI. Tests that want search
# by meaning pass a FakeEmbedder (tests/fakes.py).
@pytest.fixture(scope="session")
def _empty_model_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("no-model")


@pytest.fixture(autouse=True)
def _hide_the_real_model(request, monkeypatch, _empty_model_dir):
    from bard import semantic

    if request.node.get_closest_marker("real_model") is None:
        monkeypatch.setenv("BARD_MODEL_DIR", str(_empty_model_dir))
    semantic.forget_loaded_embedder()
    yield
    semantic.forget_loaded_embedder()
