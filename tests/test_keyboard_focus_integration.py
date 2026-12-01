import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidgetItem

from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog
from douk_manager.startup import StartupState
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as fixture


class KeyboardFocusIntegrationTests(unittest.TestCase):
    _window = fixture.ModernUiShellTests._window
    _dispose_window = fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        state = patch.dict(os.environ, {"DOUK_MANAGER_UI_STATE_PATH": str(self.root / "ui.ini")})
        state.start()
        self.addCleanup(state.stop)
        self.window = self._window(self.root)
        self.addCleanup(self._dispose_window, self.window)
        self.window.resize(2560, 1400)
        self.window._modern_status_timer.stop()
        self.window.poll_timer.stop()
        self.window.modern_overview._timer.stop()
        self.window.modern_overview._clock_timer.stop()
        # Keyboard-only synthetic UI context; this does not validate startup or
        # claim readiness of any real engine/data. Original gate tests stay intact.
        self.window.controller.startup_state = StartupState.READY
        self.window._apply_action_gate()
        self.window.activateWindow()
        self.focus = self.window._keyboard_focus

    def settle(self):
        QTest.qWait(15)
        elapsed = QElapsedTimer()
        elapsed.start()
        while (self.focus._pending.isActive() or self.window.activity_center.is_animating) and elapsed.elapsed() < 1000:
            QTest.qWait(5)
        self.assertFalse(self.focus._pending.isActive(), "focus/layout refresh did not settle")
        self.assertFalse(self.window.activity_center.is_animating, "approved drawer transition did not settle")

    def test_account_form_tab_and_backtab_preserve_editing_and_geometry(self):
        self.window.navigate_to_page_label("账号任务")
        edit, name = self.window.task_expression, self.window.task_name
        edit.setFocus(Qt.FocusReason.MouseFocusReason)
        self.settle()
        self.assertTrue(edit.isEnabled())
        self.assertIs(self.app.focusWidget(), edit)
        rects = edit.geometry(), name.geometry()
        QTest.keyClick(edit, Qt.Key.Key_Tab)
        self.settle()
        self.assertIs(self.app.focusWidget(), name)
        self.assertIs(self.focus._target, name)
        QTest.keyClick(name, Qt.Key.Key_Backtab)
        self.settle()
        self.assertIs(self.app.focusWidget(), edit)
        self.assertIs(self.focus._target, edit)
        self.assertEqual((edit.geometry(), name.geometry()), rects)

    def test_original_checkbox_toggles_once_in_both_themes(self):
        self.window.navigate_to_page_label("账号任务")
        checkbox = self.window.task_smart_private
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            before = checkbox.isChecked()
            checkbox.setFocus(Qt.FocusReason.TabFocusReason)
            self.settle()
            self.assertIs(self.focus._target, checkbox)
            QTest.keyClick(checkbox, Qt.Key.Key_Space)
            self.assertEqual(checkbox.isChecked(), not before)

    def test_original_template_keyboard_selection_does_not_change_check_states(self):
        self.window.navigate_to_page_label("下载队列")
        items = self.window.task_list
        items.clear()
        for number in range(3):
            item = QListWidgetItem(f"合成模板{number}.json")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if number == 0 else Qt.CheckState.Unchecked)
            items.addItem(item)
        items.setCurrentRow(0)
        before = [items.item(i).checkState() for i in range(3)]
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
        items.setFocus(Qt.FocusReason.TabFocusReason)
        self.settle()
        QTest.keyClick(items, Qt.Key.Key_Down)
        self.settle()
        self.assertEqual(items.currentRow(), 1)
        self.assertEqual([items.item(i).checkState() for i in range(3)], before)
        self.assertIs(self.focus._target, items)

    def test_real_c7_still_defaults_to_cancel_and_escape_never_deletes(self):
        self.window.navigate_to_page_label("下载队列")
        target = self.window.task_list
        QTest.keyClick(target, Qt.Key.Key_Tab)
        target.setFocus(Qt.FocusReason.TabFocusReason)
        self.settle()
        self.assertIs(self.focus._target, target)
        dialog = TaskDeleteConfirmDialog(self.window, (self.root / "Data/Tasks/合成模板.json",))
        dialog.show()
        self.settle()
        self.assertIs(self.app.focusWidget(), dialog.no_button)
        self.assertIs(self.focus._target, dialog.no_button)
        self.assertFalse(dialog.delete_requested)
        QTest.keyClick(dialog.no_button, Qt.Key.Key_Escape)
        self.settle()
        self.assertFalse(dialog.delete_requested)
        self.assertFalse(dialog.isVisible())
        self.window.activateWindow()
        target.setFocus(Qt.FocusReason.PopupFocusReason)
        self.settle()
        self.assertIs(self.focus._target, target)
        dialog.deleteLater()

    def test_activity_shortcut_focus_cycle_and_escape_return_are_preserved(self):
        button = self.window.modern_sidebar.activity_button
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.settle()
        QTest.keyClick(button, Qt.Key.Key_Space)
        self.settle()
        drawer = self.window.activity_center
        self.assertTrue(drawer.isVisible())
        self.assertIs(self.app.focusWidget(), drawer.close_button)
        QTest.keyClick(drawer.close_button, Qt.Key.Key_Tab)
        self.settle()
        self.assertTrue(drawer.isAncestorOf(self.app.focusWidget()))
        self.assertIs(self.focus._target, self.app.focusWidget())
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Escape)
        self.settle()
        self.assertFalse(drawer.isVisible())
        self.assertIs(self.app.focusWidget(), button)
        self.assertIs(self.focus._target, button)

    def test_ctrl_k_search_and_escape_focus_restore_keep_original_behavior(self):
        button = self.window.modern_sidebar.activity_button
        button.setFocus(Qt.FocusReason.MouseFocusReason)
        self.settle()
        QTest.keyClick(button, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.settle()
        palette = self.window._command_palette
        self.assertTrue(palette.isVisible())
        self.assertIs(self.app.focusWidget(), palette.search)
        self.assertIs(self.focus._target, palette.search)
        QTest.keyClick(palette.search, Qt.Key.Key_Escape)
        self.settle()
        self.assertIsNone(self.window._command_palette)
