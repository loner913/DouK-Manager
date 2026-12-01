"""Real style polish must keep adopted density without Qt size-limit warnings."""
import os
from pathlib import Path
import sys
import tempfile
from contextlib import ExitStack
import unittest
from unittest.mock import patch

from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtGui import QFont
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QStyleFactory

from douk_manager.startup import StartupState
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as fixture


class ControlDensitySizeWarningTests(unittest.TestCase):
    _window = fixture.ModernUiShellTests._window
    _dispose_window = fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _exercise(self, style):
        self.assertIn(style.lower(), [key.lower() for key in QStyleFactory.keys()])
        original_style = self.app.style().objectName()
        original_font = QFont(self.app.font())
        messages = []

        def collect(kind, context, message):
            messages.append(message)
            # Keep diagnostics visible in test stderr; production has no filter.
            sys.stderr.write(message + '\n')

        previous = qInstallMessageHandler(collect)
        try:
            self.app.setStyle(style)
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.dict(os.environ, {'DOUK_MANAGER_UI_STATE_PATH': str(root/'ui.ini')}), ExitStack() as cleanup:
                    window = self._window(root)
                    cleanup.callback(self._dispose_window, window)
                    self.assertIsNone(window._modern_shell_install_error)
                    for timer in (window._modern_status_timer, window.poll_timer,
                                  window.modern_overview._timer, window.modern_overview._clock_timer):
                        timer.stop()
                    window.controller.startup_state = StartupState.READY
                    window._apply_action_gate()
                    window.task_expression.setText('A1-A50')
                    window.task_private_days.setValue(7)
                    buttons = (window.task_preview_button, window.queue_run_button,
                               window.queue_activate_button)
                    clicks = [QSignalSpy(button.clicked) for button in buttons]
                    for theme in (ThemeMode.LIGHT, ThemeMode.DARK):
                        window._modern_theme.set_mode(theme)
                        fonts = {id(c): c.font().toString() for c in window._control_density.controls}
                        for width, height in ((2560, 40), (1279, 32), (1280, 40)):
                            window.resize(width, 1400)
                            QTest.qWait(25)
                            window._control_density.set_width(width, force=True)
                            self.app.processEvents()
                            self.assertGreater(len(window._control_density.controls), 50)
                            for control in window._control_density.controls:
                                self.assertEqual((control.minimumHeight(), control.maximumHeight()), (height, height),
                                                 (style, theme, width, control.objectName()))
                                self.assertEqual(control.font().toString(), fonts[id(control)])
                            for page in ('账号任务', '下载队列', '账号审计', '观察名单', '设置', '总览'):
                                window.navigate_to_page_label(page)
                                self.app.processEvents()
                                # Qt can defer the layout of widgets on inactive tabs.
                                for control in window._control_density.controls:
                                    if control.isVisible():
                                        self.assertEqual(control.height(), height,
                                                         (style, theme, width, control.objectName()))
                            window.navigate_to_page_label('下载队列')
                            self.app.processEvents()
                            for button in buttons[1:]:
                                geometry = button.geometry()
                                for active in (True, False, True, False):
                                    window._set_queue_action_active(button, active)
                                    self.app.processEvents()
                                    self.assertEqual(button.height(), height)
                                    self.assertEqual(button.geometry(), geometry)
                    self.assertEqual(window.task_expression.text(), 'A1-A50')
                    self.assertEqual(window.task_private_days.value(), 7)
                    self.assertEqual([spy.count() for spy in clicks], [0, 0, 0])
        finally:
            self.app.setFont(original_font)
            self.app.setStyle(original_style)
            self.app.processEvents()
            qInstallMessageHandler(previous)
        size_messages = [message for message in messages if
                         'QWidget::setMaximumSize' in message or
                         'QWidget::setMinimumSize' in message]
        self.assertFalse(size_messages, (style, len(size_messages), size_messages[:8]))

    def test_windows11_shell_startup_theme_resize_and_repolish_have_no_size_warning(self):
        self._exercise('windows11')

    def test_fusion_shell_startup_theme_resize_and_repolish_have_no_size_warning(self):
        self._exercise('Fusion')
