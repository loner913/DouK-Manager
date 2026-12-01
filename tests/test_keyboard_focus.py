import unittest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.widgets.keyboard_focus import KeyboardFocusController


class KeyboardFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.setObjectName("focusTestWindow")
        self.window.resize(360, 420)
        self.theme = ThemeManager(parent=self.window)
        layout = QVBoxLayout(self.window)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(20)
        self.button = QPushButton("预览")
        self.edit = QLineEdit("A1-A20")
        self.check = QCheckBox("智能跳过近期已确认私密账号")
        self.items = QListWidget()
        for number in range(3):
            item = QListWidgetItem(f"任务模板 {number + 1}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.items.addItem(item)
        self.items.setCurrentRow(0)
        for widget, height in ((self.button, 40), (self.edit, 40), (self.check, 32), (self.items, 108)):
            widget.setFixedHeight(height)
            layout.addWidget(widget)
        layout.addStretch()
        QWidget.setTabOrder(self.button, self.edit)
        QWidget.setTabOrder(self.edit, self.check)
        QWidget.setTabOrder(self.check, self.items)
        self.controller = KeyboardFocusController(self.window, self.theme)
        self.window.show()
        self.window.activateWindow()
        self.button.setFocus(Qt.FocusReason.MouseFocusReason)
        self.wait()
        self.addCleanup(self._dispose)

    def _dispose(self):
        self.window.close()
        self.window.deleteLater()
        QTest.qWait(10)

    def wait(self):
        QTest.qWait(10)

    def keyboard(self, widget):
        QTest.keyClick(self.app.focusWidget() or self.button, Qt.Key.Key_Tab)
        widget.setFocus(Qt.FocusReason.TabFocusReason)
        self.wait()
        self.assertIs(self.app.focusWidget(), widget.focusProxy() or widget)
        self.assertIs(self.controller._target, widget)
        self.assertTrue(self.controller._ring.isVisible())

    def test_mouse_click_clears_ring_even_without_focus_change(self):
        self.assertIsNone(self.controller._target)
        self.keyboard(self.button)
        spy = QSignalSpy(self.button.clicked)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.button)
        self.assertIsNone(self.controller._target)
        self.assertFalse(self.controller._ring.isVisible())
        self.assertEqual(spy.count(), 1)

    def test_actual_tab_and_backtab_keep_original_focus_order_and_geometry(self):
        rects = [w.geometry().getRect() for w in (self.button, self.edit, self.check, self.items)]
        QTest.keyClick(self.button, Qt.Key.Key_Tab)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.edit)
        self.assertIs(self.controller._target, self.edit)
        QTest.keyClick(self.edit, Qt.Key.Key_Backtab)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.button)
        self.assertIs(self.controller._target, self.button)
        self.assertEqual([w.geometry().getRect() for w in (self.button, self.edit, self.check, self.items)], rects)

    def test_typing_does_not_add_keyboard_navigation_ring_after_mouse_focus(self):
        QTest.mouseClick(self.edit, Qt.MouseButton.LeftButton)
        QTest.keyClicks(self.edit, ",A21")
        self.wait()
        self.assertIn("A21", self.edit.text())
        self.assertIsNone(self.controller._target)

    def test_space_and_mouse_keep_original_checkbox_semantics(self):
        spy = QSignalSpy(self.check.toggled)
        self.keyboard(self.check)
        QTest.keyClick(self.check, Qt.Key.Key_Space)
        self.wait()
        self.assertTrue(self.check.isChecked())
        self.assertEqual(spy.count(), 1)
        self.assertIs(self.controller._target, self.check)
        QTest.mouseClick(self.check, Qt.MouseButton.LeftButton, pos=QPoint(7, self.check.height() // 2))
        self.wait()
        self.assertFalse(self.check.isChecked())
        self.assertEqual(spy.count(), 2)
        self.assertIsNone(self.controller._target)

    def test_list_arrow_changes_current_row_without_changing_checks(self):
        self.keyboard(self.items)
        QTest.keyClick(self.items, Qt.Key.Key_Down)
        self.wait()
        self.assertEqual(self.items.currentRow(), 1)
        self.assertEqual([self.items.item(i).checkState() for i in range(3)], [Qt.CheckState.Unchecked] * 3)
        self.assertIs(self.controller._target, self.items)

    def test_two_pixel_ring_and_two_pixel_gap_in_both_themes(self):
        for mode, background, colour in ((ThemeMode.LIGHT, "#FFFFFF", "#1677FF"),
                                         (ThemeMode.DARK, "#0E1B2B", "#3287FF")):
            self.theme.set_mode(mode)
            self.window.setStyleSheet(f"QWidget#focusTestWindow {{ background: {background}; }}")
            self.keyboard(self.button)
            pos = self.button.mapTo(self.window, QPoint())
            ring = self.controller._ring
            self.assertEqual(ring.geometry(), self.button.geometry().adjusted(-4, -4, 4, 4))
            image = self.window.grab().toImage()
            x = pos.x() + self.button.width() // 2
            self.assertEqual([image.pixelColor(x, pos.y() - offset) for offset in (4, 3)], [QColor(colour)] * 2)
            self.assertEqual([image.pixelColor(x, pos.y() - offset) for offset in (2, 1)], [QColor(background)] * 2)

    def test_theme_switch_repaints_same_target_without_changing_control_style(self):
        self.keyboard(self.edit)
        rect, style, policy = self.edit.geometry(), self.edit.styleSheet(), self.edit.focusPolicy()
        self.theme.set_mode(ThemeMode.DARK)
        self.wait()
        self.assertEqual(self.controller._ring.colour, QColor("#3287FF"))
        self.assertIs(self.controller._target, self.edit)
        self.assertEqual((self.edit.geometry(), self.edit.styleSheet(), self.edit.focusPolicy()), (rect, style, policy))

    def test_move_and_resize_track_target_without_changing_its_geometry(self):
        self.keyboard(self.button)
        self.window.resize(470, 480)
        self.wait()
        rect = self.button.geometry()
        self.assertEqual(self.controller._ring.geometry(), rect.adjusted(-4, -4, 4, 4))
        self.wait()
        self.assertEqual(self.button.geometry(), rect)

    def test_hidden_or_disabled_control_cannot_keep_a_ring(self):
        self.keyboard(self.edit)
        self.edit.hide()
        self.wait()
        self.assertIsNot(self.controller._target, self.edit)
        self.edit.show()
        self.keyboard(self.edit)
        self.edit.setEnabled(False)
        self.wait()
        self.assertIsNot(self.controller._target, self.edit)

    def test_foreign_window_has_no_overlay_or_controller_side_effect(self):
        foreign = QWidget()
        edit = QLineEdit(foreign)
        foreign.show()
        foreign.activateWindow()
        edit.setFocus(Qt.FocusReason.TabFocusReason)
        self.wait()
        self.assertIsNone(self.controller._target)
        self.assertIsNone(foreign.findChild(QWidget, "keyboardFocusRing"))
        foreign.close()
        foreign.deleteLater()

    def test_composite_spinbox_keeps_editing_and_gets_one_outer_ring(self):
        spin = QSpinBox(self.window)
        spin.setRange(0, 999)
        spin.setGeometry(20, 365, 120, 36)
        spin.show()
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
        spin.lineEdit().setFocus(Qt.FocusReason.TabFocusReason)
        self.wait()
        self.assertIs(self.controller._target, spin)
        QTest.keyClick(spin, Qt.Key.Key_Up)
        self.assertEqual(spin.value(), 1)
        self.assertEqual(len(self.window.findChildren(QWidget, "keyboardFocusRing")), 1)

    def test_keyboard_shortcut_marks_programmatic_focus_as_keyboard(self):
        shortcut = QShortcut(QKeySequence("Ctrl+L"), self.window)
        shortcut.activated.connect(lambda: self.edit.setFocus(Qt.FocusReason.OtherFocusReason))
        QTest.keyClick(self.button, Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.edit)
        self.assertIs(self.controller._target, self.edit)

    def test_modal_cancel_and_focus_restore_preserve_keyboard_modality(self):
        self.keyboard(self.button)
        dialog = QDialog(self.window)
        dialog.setModal(True)
        cancel = QPushButton("取消", dialog)
        cancel.setGeometry(20, 20, 90, 36)
        dialog.resize(160, 90)
        dialog.show()
        cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.wait()
        self.assertIs(self.controller._target, cancel)
        self.assertIs(self.controller._ring.parentWidget(), dialog)
        QTest.keyClick(cancel, Qt.Key.Key_Escape)
        self.window.activateWindow()
        self.button.setFocus(Qt.FocusReason.PopupFocusReason)
        self.wait()
        self.assertIs(self.controller._target, self.button)
        self.assertIs(self.controller._ring.parentWidget(), self.window)
        dialog.deleteLater()

    def test_native_menu_keeps_its_original_popup_focus_presentation(self):
        self.keyboard(self.button)
        menu = QMenu(self.window)
        menu.addAction("复制")
        menu.popup(self.button.mapToGlobal(QPoint(0, self.button.height())))
        self.wait()
        self.assertIsNone(self.controller._target)
        self.assertIsNone(menu.findChild(QWidget, "keyboardFocusRing"))
        menu.close()
        menu.deleteLater()

    def test_scroll_tracking_never_changes_scroll_value_or_exposes_hidden_controls(self):
        self.items.hide()
        area = QScrollArea(self.window)
        area.setGeometry(20, 245, 310, 150)
        content = QWidget()
        content.resize(270, 650)
        button = QPushButton("滚动目标", content)
        button.setGeometry(20, 290, 180, 40)
        area.setWidget(content)
        area.show()
        area.verticalScrollBar().setValue(240)
        self.keyboard(button)
        area.verticalScrollBar().setValue(260)
        self.wait()
        self.assertEqual(area.verticalScrollBar().value(), 260)
        self.assertEqual(self.controller._ring.pos(), button.mapTo(self.window, QPoint()) - QPoint(4, 4))
        area.verticalScrollBar().setValue(500)
        self.wait()
        self.assertIsNone(self.controller._target)
        self.assertEqual(area.verticalScrollBar().value(), min(500, area.verticalScrollBar().maximum()))

    def test_destroying_modal_overlay_host_allows_safe_owner_reuse(self):
        self.keyboard(self.button)
        dialog = QDialog(self.window)
        button = QPushButton("临时", dialog)
        dialog.show()
        dialog.activateWindow()
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.wait()
        self.assertIs(self.controller._target, button)
        dialog.close()
        dialog.deleteLater()
        self.wait()
        self.window.activateWindow()
        self.keyboard(self.edit)
        self.assertIs(self.controller._ring.parentWidget(), self.window)

    def test_hidden_owner_can_show_again_and_resume_keyboard_navigation(self):
        self.keyboard(self.button)
        self.window.hide()
        self.wait()
        self.assertFalse(self.controller._ring.isVisible())
        self.window.show()
        self.window.activateWindow()
        self.app.setActiveWindow(self.window)
        self.button.setFocus(Qt.FocusReason.MouseFocusReason)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.button)
        QTest.keyClick(self.button, Qt.Key.Key_Tab)
        self.wait()
        self.assertIs(self.controller._target, self.app.focusWidget())
        self.assertTrue(self.controller._ring.isVisible())

    def test_programmatic_focus_and_theme_changes_do_not_invent_keyboard_input(self):
        self.edit.setFocus(Qt.FocusReason.TabFocusReason)
        self.wait()
        self.theme.set_mode(ThemeMode.DARK)
        self.wait()
        self.assertIs(self.app.focusWidget(), self.edit)
        self.assertIsNone(self.controller._target)
        self.assertIsNone(self.window.findChild(QWidget, "keyboardFocusRing"))
        QTest.keyClick(self.edit, Qt.Key.Key_Tab)
        self.wait()
        self.assertIs(self.controller._target, self.check)
        self.assertTrue(self.controller._ring.isVisible())

    def test_non_qobject_parent_during_teardown_does_not_break_valid_focus(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QSpacerItem
        foreign = QWidget()
        spacer = QSpacerItem(1, 1)
        try:
            self.assertTrue(self.controller._belongs(self.edit))
            self.assertFalse(self.controller._belongs(foreign))
            with patch.object(foreign, "parent", return_value=spacer):
                self.assertFalse(self.controller._belongs(foreign))
            self.keyboard(self.edit)
            self.assertTrue(self.controller._ring.isVisible())
        finally:
            foreign.deleteLater()
