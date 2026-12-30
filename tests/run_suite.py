"""Run unittest with an isolated manager home and temporary directory."""

import faulthandler
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


_GITHUB_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"
# Use a fresh QApplication for the recovery tests that stalled in CI and
# the native hover check that was running when the shared process exited.
_RECOVERY_CLASS = "test_queue_interruption_integration.ResumeExitCoordinatorTests"
_HOVER_TEST = (
    "test_phase3_remaining_text_contrast.RemainingTextContrastQtTests."
    "test_actual_filter_and_status_hover_use_native_style_rendering"
)
_CI_ISOLATED = (
    f"{_RECOVERY_CLASS}.test_abnormal_exit_summary_failure_recovers_before_cleanup_and_closes",
    f"{_RECOVERY_CLASS}.test_summary_removal_during_running_cancel_waits_for_recovery",
    _HOVER_TEST,
)


def _cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _cases(test)
        else:
            yield test


def _partition_ci_suite(suite: unittest.TestSuite) -> unittest.TestSuite:
    remaining = unittest.TestSuite()
    found = []
    for test in _cases(suite):
        if test.id() in _CI_ISOLATED:
            found.append(test.id())
        else:
            remaining.addTest(test)
    if sorted(found) != sorted(_CI_ISOLATED):
        raise RuntimeError(f"Expected each isolated test exactly once, discovered {found!r}")
    return remaining


def _run_ci_case(repo: Path, name: str) -> bool:
    print(f"CI isolated test: {name}", flush=True)
    try:
        # Leave unittest and faulthandler stderr live. A clean exit without
        # the runner's completion line must not count as a successful test.
        child = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-X", "faulthandler", "-u", __file__, name],
            cwd=repo, stdout=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=120,
        )
    except subprocess.TimeoutExpired:
        print(f"CI isolated test timed out after 120 seconds: {name}", file=sys.stderr)
        return False
    print(child.stdout, end="", flush=True)
    if child.returncode or f"CI passed: {name}" not in child.stdout.splitlines():
        print(f"CI isolated test failed (exit {child.returncode}): {name}", file=sys.stderr)
        return False
    return True


class HeadlessTestResult(unittest.TextTestResult):
    def startTest(self, test):
        if _GITHUB_ACTIONS:
            faulthandler.dump_traceback_later(90, repeat=True)
        super().startTest(test)

    def addError(self, test, err):
        super().addError(test, err)
        if _GITHUB_ACTIONS:
            self.stream.writeln(self.errors[-1][1])

    def addFailure(self, test, err):
        super().addFailure(test, err)
        if _GITHUB_ACTIONS:
            self.stream.writeln(self.failures[-1][1])

    def stopTest(self, test):
        try:
            from PySide6.QtCore import QCoreApplication, QEvent

            if QCoreApplication.instance() is not None:
                # A headless unittest run does not enter Qt's main event loop.
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            super().stopTest(test)
        finally:
            if _GITHUB_ACTIONS:
                faulthandler.cancel_dump_traceback_later()


def initialize_windows_qt(font_directory: Path):
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication

    fonts = Path(os.environ["SystemRoot"]) / "Fonts"
    # Use the fonts loaded below for the offscreen test layout.
    font_directory.mkdir()
    os.environ["QT_QPA_FONTDIR"] = os.fspath(font_directory)
    app = QApplication.instance() or QApplication([])
    for name in ("segoeui.ttf", "msyh.ttc", "msyhbd.ttc"):
        path = fonts / name
        if path.is_file():
            QFontDatabase.addApplicationFont(os.fspath(path))
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    app.setFont(font)
    return app


def main(test_names: list[str]) -> int:
    tests = Path(__file__).resolve().parent
    repo = tests.parent
    storage = repo / ".test-runs"
    storage.mkdir(exist_ok=True)
    if storage.resolve() != storage:
        raise RuntimeError("Test storage must be a regular directory in this checkout")
    run = Path(tempfile.mkdtemp(prefix="run-", dir=storage))
    directories = {
        "APPDATA": run / "appdata",
        "LOCALAPPDATA": run / "local",
        "USERPROFILE": run / "home",
        "HOME": run / "home",
        "XDG_CONFIG_HOME": run / "config",
        "XDG_CACHE_HOME": run / "cache",
        "XDG_DATA_HOME": run / "data",
        "TEMP": run / "tmp",
        "TMP": run / "tmp",
        "TMPDIR": run / "tmp",
        "DOUK_SEARCH_TEST_TMP": run / "tmp",
        "DOUK_MANAGER_HOME": run / "manager",
    }
    for directory in set(directories.values()):
        directory.mkdir()
    for key in tuple(os.environ):
        if key.startswith("DOUK_") and key != "DOUK_RUN_DESKTOP_SHELL_TEST":
            del os.environ[key]
    os.environ.update({key: os.fspath(path) for key, path in directories.items()})
    os.environ["PSModuleAnalysisCachePath"] = os.fspath(run / "cache" / "PSModuleAnalysisCache")
    os.environ["PYTHONPATH"] = os.fspath(repo / "src")
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.dont_write_bytecode = True
    tempfile.tempdir = os.fspath(run / "tmp")
    os.chdir(run)
    sys.path[:0] = [os.fspath(repo / "src"), os.fspath(repo), os.fspath(tests)]

    # The 2560x1400 window puts the hover targets outside Qt's default
    # 800x800 offscreen desktop. Leave room for the window frame as well.
    hover_ci = _GITHUB_ACTIONS and sys.platform == "win32" and test_names == [_HOVER_TEST]
    if hover_ci:
        (run / "hover-screen.json").write_text(
            '{"screens":[{"width":3200,"height":1800}]}', encoding="utf-8"
        )
        # Qt separates platform options with colons, so avoid a drive letter.
        os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=hover-screen.json"

    print(f"Test data: {run}", flush=True)
    # Qt's offscreen plugin does not reliably load the Windows UI fonts itself.
    app = initialize_windows_qt(run / "qt-fonts") if sys.platform == "win32" else None
    if hover_ci:
        screen = app.primaryScreen().availableGeometry()
        if screen.width() < 2560 or screen.height() < 1400:
            raise RuntimeError("Offscreen desktop is too small for the hover test")
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(test_names) if test_names else loader.discover(os.fspath(tests))
    isolated = _GITHUB_ACTIONS and len(test_names) == 1 and test_names[0] in _CI_ISOLATED
    full_ci = _GITHUB_ACTIONS and not test_names
    if full_ci:
        suite = _partition_ci_suite(suite)
        for name in _CI_ISOLATED:
            if not _run_ci_case(repo, name):
                return 1
    elif isolated and [test.id() for test in _cases(suite)] != test_names:
        raise RuntimeError(f"Isolated test did not resolve exactly: {test_names!r}")
    expected = suite.countTestCases()
    result = unittest.TextTestRunner(verbosity=2, resultclass=HeadlessTestResult).run(suite)
    if app is not None:
        app.processEvents()
    if not result.testsRun or not result.wasSuccessful():
        return 1
    if (full_ci or isolated) and result.testsRun != expected:
        print(f"Incomplete CI suite: ran {result.testsRun} of {expected}", file=sys.stderr)
        return 1
    if isolated:
        if result.skipped or result.expectedFailures:
            return 1
        print(f"CI passed: {test_names[0]}", flush=True)
    elif full_ci:
        print(f"CI total: {len(_CI_ISOLATED)} isolated + {result.testsRun} remaining", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
