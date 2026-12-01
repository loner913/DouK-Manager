from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QTextEdit, QToolTip, QWidget,
)

from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as shell_fixture


class StandardWidgetThemeTests(unittest.TestCase):
    _window = shell_fixture.ModernUiShellTests._window
    _dispose_window = shell_fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        state = patch.dict(os.environ, {"DOUK_MANAGER_UI_STATE_PATH": str(root / "ui.ini")})
        state.start()
        self.addCleanup(state.stop)
        self.window = self._window(root)
        self.addCleanup(self._dispose_window, self.window)
        self.window._modern_status_timer.stop()
        self.window.poll_timer.stop()
        self.window.modern_overview._timer.stop()
        self.window.modern_overview._clock_timer.stop()
        self.window._modern_theme.set_mode(ThemeMode.DARK)
        self.app.processEvents()

    def _show(self, widget):
        widget.show()
        self.app.processEvents()
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.hide)
        return widget

    def _message(self, icon=QMessageBox.Icon.Information, buttons=QMessageBox.StandardButton.Ok):
        box = QMessageBox(icon, "合成只读提示", "请先选择账号并设置决定。", buttons, self.window)
        return self._show(box)

    def _assert_message_palette(self, box):
        p = self.window._modern_theme.palette
        self.assertEqual(box.palette().color(QPalette.ColorRole.Window).name(), p.surface.lower())
        label = box.findChild(QLabel, "qt_msgbox_label")
        self.assertIsNotNone(label)
        self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText).name(), p.text_primary.lower())
        for button in box.buttons():
            self.assertEqual(button.palette().color(QPalette.ColorRole.ButtonText).name(), p.text_primary.lower())
            self.assertGreaterEqual(button.height(), 36)

    def test_information_dialog_reaches_mainwindow_theme_in_both_modes(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            box = self._message()
            self._assert_message_palette(box)
            self.assertEqual(box.text(), "请先选择账号并设置决定。")
            box.reject()

    def test_warning_and_critical_preserve_icon_and_message(self):
        for icon in (QMessageBox.Icon.Warning, QMessageBox.Icon.Critical):
            box = self._message(icon)
            self._assert_message_palette(box)
            self.assertEqual(box.icon(), icon)
            self.assertEqual(box.standardButtons(), QMessageBox.StandardButton.Ok)
            box.reject()

    def test_escape_keeps_original_no_return_value(self):
        box = QMessageBox(self.window)
        box.setText("合成取消语义")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        self._show(box)
        self.assertIs(box.defaultButton(), box.button(QMessageBox.StandardButton.No))
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual(box.result(), QMessageBox.StandardButton.No.value)

    def test_return_keeps_explicit_cancel_default(self):
        box = QMessageBox(self.window)
        box.setText("合成默认按钮")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        self._show(box)
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual(box.result(), QMessageBox.StandardButton.No.value)

    def test_single_ok_return_semantics_remain_native(self):
        box = self._message()
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual(box.result(), QMessageBox.StandardButton.Ok.value)

    def test_readonly_message_details_use_readable_theme(self):
        box = self._message()
        box.setDetailedText("完整合成路径与错误详情\n不执行真实操作。")
        self.app.processEvents()
        details = box.findChild(QTextEdit)
        self.assertIsNotNone(details)
        details.show()
        self.app.processEvents()
        p = self.window._modern_theme.palette
        self.assertTrue(details.isReadOnly())
        self.assertEqual(details.toPlainText(), "完整合成路径与错误详情\n不执行真实操作。")
        self.assertEqual(details.palette().color(QPalette.ColorRole.Text).name(), p.text_primary.lower())
        self.assertEqual(details.palette().color(QPalette.ColorRole.Base).name(), p.surface_alt.lower())
        box.reject()

    def test_input_cancel_keeps_value_and_rejected_result(self):
        dialog = QInputDialog(self.window)
        dialog.setLabelText("下一次复查时间（UTC RFC3339）")
        dialog.setTextValue("2026-11-01T00:00:00Z")
        self._show(dialog)
        edit = dialog.findChild(QLineEdit)
        p = self.window._modern_theme.palette
        self.assertEqual(edit.palette().color(QPalette.ColorRole.Base).name(), p.surface.lower())
        self.assertEqual(edit.palette().color(QPalette.ColorRole.Text).name(), p.text_primary.lower())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertEqual(dialog.result(), QInputDialog.DialogCode.Rejected.value)
        self.assertEqual(dialog.textValue(), "2026-11-01T00:00:00Z")

    def test_input_return_keeps_native_accepted_value(self):
        dialog = QInputDialog(self.window)
        dialog.setTextValue("2026-11-02T00:00:00Z")
        self._show(dialog)
        edit = dialog.findChild(QLineEdit)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.assertEqual(dialog.result(), QInputDialog.DialogCode.Accepted.value)
        self.assertEqual(dialog.textValue(), "2026-11-02T00:00:00Z")

    def test_open_message_updates_theme_without_changing_default_or_text(self):
        box = self._message()
        button = box.defaultButton()
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            self.app.processEvents()
            self._assert_message_palette(box)
            self.assertIs(box.defaultButton(), button)
            self.assertEqual(box.text(), "请先选择账号并设置决定。")
        box.reject()

    def _assert_tooltip(self, source):
        QToolTip.showText(source.mapToGlobal(QPoint(8, 8)), "合成只读提示", source)
        QTest.qWait(40)
        tip = next((w for w in self.app.topLevelWidgets()
                    if w.metaObject().className() == "QTipLabel" and w.isVisible()), None)
        try:
            self.assertIsNotNone(tip)
            p = self.window._modern_theme.palette
            self.assertEqual(tip.palette().color(QPalette.ColorGroup.Inactive, QPalette.ColorRole.ToolTipBase).name(), p.surface_alt.lower())
            self.assertEqual(tip.palette().color(QPalette.ColorGroup.Inactive, QPalette.ColorRole.ToolTipText).name(), p.text_primary.lower())
            self.assertEqual(tip.font().pixelSize(), 12)
        finally:
            QToolTip.hideText()
            QTest.qWait(340)

    def test_tooltip_from_content_reaches_window_theme(self):
        self._assert_tooltip(self.window._modern_root)

    def test_tooltip_from_sidebar_reaches_window_theme(self):
        self._assert_tooltip(self.window.modern_sidebar)

    def test_parented_standard_menu_uses_surface_and_text_colors(self):
        menu = QMenu(self.window)
        action = menu.addAction("合成只读条目")
        disabled = menu.addAction("暂不可用")
        disabled.setEnabled(False)
        self._show(menu)
        p = self.window._modern_theme.palette
        self.assertEqual(menu.palette().color(QPalette.ColorRole.Window).name(), p.surface.lower())
        self.assertEqual(menu.palette().color(QPalette.ColorRole.WindowText).name(), p.text_primary.lower())
        self.assertEqual(action.text(), "合成只读条目")
        self.assertFalse(disabled.isEnabled())

    def test_repeated_theme_changes_preserve_base_and_do_not_grow_stylesheet(self):
        base = self.window._standard_widget_base_stylesheet
        old_app_style = self.app.styleSheet()
        lengths = {}
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK, ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            self.app.processEvents()
            style = self.window.styleSheet()
            self.assertTrue(style.startswith(base + "\n\n"))
            if mode in lengths:
                self.assertEqual(len(style), lengths[mode])
            lengths[mode] = len(style)
            self.assertEqual(self.app.styleSheet(), old_app_style)

    def test_menu_scope_preserves_foreign_and_explicitly_styled_menus(self):
        foreign_owner = QWidget()
        self.addCleanup(foreign_owner.deleteLater)
        foreign = self._show(QMenu(foreign_owner))
        self.assertIsNot(foreign.property("standardPopupTheme"), True)
        custom = QMenu(self.window)
        custom.setStyleSheet("QMenu { background:#102030; color:#fafafa; }")
        self._show(custom)
        self.assertIsNot(custom.property("standardPopupTheme"), True)
        self.assertEqual(custom.palette().color(QPalette.ColorRole.Window).name(), "#102030")
        self.assertEqual(custom.palette().color(QPalette.ColorRole.WindowText).name(), "#fafafa")

    def test_lineedit_context_menu_inherits_owner_theme(self):
        edit = QLineEdit(self.window)
        edit.setText("合成可复制文字")
        edit.selectAll()
        self.addCleanup(edit.deleteLater)
        menu = self._show(edit.createStandardContextMenu())
        p = self.window._modern_theme.palette
        self.assertEqual(menu.palette().color(QPalette.ColorRole.Window).name(), p.surface.lower())
        self.assertEqual(menu.palette().color(QPalette.ColorRole.WindowText).name(), p.text_primary.lower())

    def test_textedit_context_menu_inherits_owner_theme(self):
        edit = QTextEdit(self.window)
        edit.setPlainText("合成可复制详情")
        edit.selectAll()
        self.addCleanup(edit.deleteLater)
        menu = self._show(edit.createStandardContextMenu())
        p = self.window._modern_theme.palette
        self.assertEqual(menu.palette().color(QPalette.ColorRole.Window).name(), p.surface.lower())
        self.assertEqual(menu.palette().color(QPalette.ColorRole.WindowText).name(), p.text_primary.lower())

    def test_accepted_delete_dialog_geometry_and_palette_are_unchanged(self):
        dialog = self._show(TaskDeleteConfirmDialog(self.window, (Path("合成_A1-A50.json"),)))
        p = self.window._modern_theme.palette
        def snapshot():
            return [(w.metaObject().className(), w.objectName(), w.geometry().getRect(),
                     w.font().pixelSize(), w.palette().color(QPalette.ColorRole.Window).name(),
                     w.palette().color(QPalette.ColorRole.WindowText).name())
                    for w in (dialog, *dialog.findChildren(QWidget))]
        current = snapshot()
        self.window.setStyleSheet(self.window._standard_widget_base_stylesheet)
        self.app.processEvents()
        self.assertEqual(snapshot(), current)
        self.window._apply_modern_theme()
        self.app.processEvents()
        self.assertEqual(snapshot(), current)
        self.assertEqual(dialog.no_button.text(), "取消删除")
        self.assertFalse(dialog.delete_requested)

    def test_existing_status_menu_geometry_and_palette_are_unchanged(self):
        menu = self.window.modern_header.status_menu
        self._show(menu)
        def snapshot():
            return [(w.metaObject().className(), w.objectName(), w.geometry().getRect(),
                     w.font().pixelSize(), w.palette().color(QPalette.ColorRole.Window).name(),
                     w.palette().color(QPalette.ColorRole.WindowText).name())
                    for w in (menu, *menu.findChildren(QWidget))]
        current = snapshot()
        self.window.setStyleSheet(self.window._standard_widget_base_stylesheet)
        self.app.processEvents()
        self.assertEqual(snapshot(), current)
        self.window._apply_modern_theme()
        self.app.processEvents()
        self.assertEqual(snapshot(), current)
