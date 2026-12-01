from __future__ import annotations

import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class AppEntrypointTests(unittest.TestCase):
    def test_module_execution_calls_main_and_returns_app_exit_code(self) -> None:
        events: list[tuple[str, str | None]] = []

        class FakeIcon:
            def __init__(self, path: str) -> None:
                self.path = path

        class FakeApplication:
            def __init__(self, _arguments) -> None:
                pass

            def setApplicationName(self, _name: str) -> None:
                pass

            def setOrganizationName(self, _name: str) -> None:
                pass

            def setWindowIcon(self, icon: FakeIcon) -> None:
                events.append(("icon", icon.path))

            def exec(self) -> int:
                return 23

        class FakeTimer:
            @staticmethod
            def singleShot(_delay: int, _callback) -> None:
                pass

        class FakeWindow:
            def __init__(self) -> None:
                events.append(("window created", None))

            def show(self) -> None:
                events.append(("window shown", None))

            def begin_startup_check(self) -> None:
                pass

        qtcore = types.ModuleType("PySide6.QtCore")
        qtcore.QTimer = FakeTimer
        qtgui = types.ModuleType("PySide6.QtGui")
        qtgui.QIcon = FakeIcon
        qtwidgets = types.ModuleType("PySide6.QtWidgets")
        qtwidgets.QApplication = FakeApplication
        window_module = types.ModuleType("douk_manager.ui.shell.main_window")
        window_module.ModernMainWindow = FakeWindow

        with patch.dict(
            sys.modules,
            {
                "PySide6": types.ModuleType("PySide6"),
                "PySide6.QtCore": qtcore,
                "PySide6.QtGui": qtgui,
                "PySide6.QtWidgets": qtwidgets,
                "douk_manager.ui.shell.main_window": window_module,
            },
        ):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_module("douk_manager.app", run_name="__main__")

        self.assertEqual(raised.exception.code, 23)
        icon_path = Path(__file__).resolve().parents[1] / "resources/icons/manager.ico"
        self.assertEqual(events, [
            ("icon", str(icon_path)),
            ("window created", None),
            ("window shown", None),
        ])


if __name__ == "__main__":
    unittest.main()
