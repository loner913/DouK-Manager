"""Run unittest with an isolated manager home and temporary directory."""

import faulthandler
import os
from pathlib import Path
import sys
import tempfile
import unittest


_GITHUB_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"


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

    print(f"Test data: {run}", flush=True)
    # Qt's offscreen plugin does not reliably load the Windows UI fonts itself.
    app = initialize_windows_qt(run / "qt-fonts") if sys.platform == "win32" else None
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(test_names) if test_names else loader.discover(os.fspath(tests))
    result = unittest.TextTestRunner(verbosity=2, resultclass=HeadlessTestResult).run(suite)
    if app is not None:
        app.processEvents()
    return 0 if result.testsRun and result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
