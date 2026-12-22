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
    "needs /proc (Linux)",  # install.sh finds the running app through /proc, which only Linux has
    # S3-12: OCR is an optional install (torch and a 1.7 GB model), so a teammate's computer
    # without it may skip these. CI installs it on every OS, and CANVAS_GETTER_REQUIRE_OCR=1 there turns
    # a missing model into a failure, so CI never skips them.
    "real OCR model: not installed on this computer",
    "needs the [ocr] extra",
    # #136: the light engine is an optional install for a Python copy; the installer build proves it
    "RapidOCR is not installed on this computer",
    # view_page: a copy installed before these became dependencies cannot draw pages
    "page pictures need pypdfium2 and Pillow",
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


@pytest.fixture(autouse=True)
def no_real_ocr(monkeypatch, tmp_path_factory):
    """S3-12. `canvas-getter sync` asks canvas_getter.ocr.find_engine() what OCR this computer has. Every test
    sees "none", so a test never depends on whether that machine has the OCR model
    downloaded. The OCR tests pass a fake engine, or call the real find_engine on purpose."""
    from canvas_getter import ocr

    monkeypatch.setattr(ocr, "find_engine", lambda: ocr.MissingOcr())
    # #136: the light engine is "not installed" unless a test says so, and each test has its own
    # record of what passed the self-check
    monkeypatch.setattr(ocr, "_light_installed", lambda: False)
    checks = tmp_path_factory.mktemp("ocr-checks")
    monkeypatch.setattr(ocr, "_check_file", lambda engine: checks / f"ocr-check-{engine}")


@pytest.fixture
def archive(tmp_path):
    """An empty archive folder for one test, owner-only like a real ~/Canvas Getter (#59)."""
    d = tmp_path / "Canvas Getter"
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
    from canvas_getter import semantic

    if request.node.get_closest_marker("real_model") is None:
        monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(_empty_model_dir))

        # #132: the page downloads the model by itself once the user has connected, so any web
        # test that connects would reach the internet. Here the download always fails at once;
        # tests about downloading pass their own fake downloader.
        def no_network() -> None:
            raise RuntimeError("tests never download the real model")

        monkeypatch.setattr(semantic, "download_model", no_network)
    semantic.forget_loaded_embedder()
    yield
    semantic.forget_loaded_embedder()
