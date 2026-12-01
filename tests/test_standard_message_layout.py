from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QElapsedTimer, QTimer, Qt
from PySide6.QtGui import QPalette, QTextDocument, QTextOption
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QTextBrowser, QWidget

from douk_manager.ui.dialogs import standard_message
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as fixture


class StandardMessageLayoutTests(unittest.TestCase):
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
        self.window._modern_status_timer.stop()
        self.window.poll_timer.stop()
        self.window.modern_overview._timer.stop()
        self.window.modern_overview._clock_timer.stop()

    def _invoke(self, *, kind="information", text="请先勾选要删除的模板。", title="未勾选模板",
                parent=None, probe=None, action="click", native=False):
        errors = []
        def opened():
            box = self.app.activeModalWidget()
            try:
                self.assertIsInstance(box, QMessageBox)
                if box.property("standardMessageLayout"):
                    elapsed = QElapsedTimer()
                    elapsed.start()
                    while not box.property("standardMessageReady") and elapsed.elapsed() < 1000:
                        QTest.qWait(5)
                    self.assertTrue(box.property("standardMessageReady"))
                self.assertEqual(box.text(), text)
                self.assertEqual(box.windowTitle(), title)
                self.assertEqual(box.standardButtons(), QMessageBox.StandardButton.Ok)
                if probe:
                    probe(box)
                if action == "return":
                    QTest.keyClick(box, Qt.Key.Key_Return)
                elif action == "escape":
                    QTest.keyClick(box, Qt.Key.Key_Escape)
                elif action == "close":
                    box.close()
                elif action == "header-close":
                    box.findChild(QPushButton, "standardMessageClose").click()
                else:
                    box.button(QMessageBox.StandardButton.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                if isinstance(box, QMessageBox):
                    box.button(QMessageBox.StandardButton.Ok).click()
        QTimer.singleShot(60, opened)
        route = getattr(QMessageBox if native else standard_message, kind)
        result = route(parent or self.window, title, text)
        if errors:
            raise errors[0]
        return result

    def test_information_uses_approved_layout_and_native_ok_result(self):
        def check(box):
            self.assertTrue(box.property("standardMessageLayout"))
            self.assertEqual(box.width(), 360)
            self.assertTrue(box.windowFlags() & Qt.WindowType.FramelessWindowHint)
            heading = box.findChild(QLabel, "standardMessageTitle")
            body = box.findChild(QTextBrowser, "standardMessageText")
            mark = box.findChild(QLabel, "standardMessageMark")
            ok = box.button(QMessageBox.StandardButton.Ok)
            self.assertEqual(heading.text(), "未勾选模板")
            self.assertEqual(heading.font().pixelSize(), 16)
            self.assertEqual(body.font().pixelSize(), 14)
            self.assertEqual(mark.size().width(), 28)
            self.assertEqual(mark.pixmap().size().width(), 20)
            self.assertEqual(ok.text(), "确定")
            self.assertEqual((ok.width(), ok.height()), (76, 36))
            self.assertIs(box.defaultButton(), ok)
            self.assertLess(box.height(), 190)
        self.assertEqual(self._invoke(probe=check), QMessageBox.StandardButton.Ok)

    def test_warning_preserves_type_and_uses_each_theme(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            def check(box):
                p = self.window._modern_theme.palette
                self.assertEqual(box.icon(), QMessageBox.Icon.Warning)
                self.assertTrue(box.property("standardMessageLayout"))
                label = box.findChild(QTextBrowser, "standardMessageText")
                self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText).name(), p.text_secondary.lower())
                self.assertEqual(box.palette().color(QPalette.ColorRole.Window).name(), p.surface.lower())
                self.assertIn("#E5AD65" if mode is ThemeMode.DARK else "#8A5A00", box.styleSheet())
            self.assertEqual(self._invoke(kind="warning", probe=check), QMessageBox.StandardButton.Ok)

    def test_return_keeps_native_single_ok_result(self):
        expected = self._invoke(native=True, action="return")
        self.assertEqual(self._invoke(action="return"), expected)

    def test_escape_keeps_native_single_ok_result(self):
        expected = self._invoke(native=True, action="escape")
        self.assertEqual(self._invoke(action="escape"), expected)

    def test_window_close_keeps_native_single_ok_result(self):
        expected = self._invoke(native=True, action="close")
        self.assertEqual(self._invoke(action="close"), expected)

    def test_header_close_uses_native_close_semantics(self):
        expected = self._invoke(native=True, action="close")
        self.assertEqual(self._invoke(action="header-close"), expected)

    def test_long_message_grows_without_fixed_empty_height(self):
        heights = []
        def check(box):
            heights.append(box.height())
            self.assertEqual(box.width(), 360)
            label = box.findChild(QTextBrowser, "standardMessageText")
            self.assertTrue(label.wordWrap())
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self._invoke(probe=check)
        self._invoke(text="\n".join(f"第{i}行：这是用于检查换行的合成消息。" for i in range(1, 10)), probe=check)
        self.assertGreater(heights[1], heights[0] + 100)

    def test_long_unbroken_path_remains_inside_content(self):
        path = "D:/合成路径/" + "very_long_filename_" * 12 + ".zip"
        def check(box):
            label = box.findChild(QTextBrowser, "standardMessageText")
            self.assertEqual(box.width(), 360)
            self.assertLessEqual(label.width(), 320)
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            self.assertEqual(label.text(), path)
        self._invoke(text=path, probe=check)

    def test_child_dialog_uses_modern_owner_theme(self):
        self.window._modern_theme.set_mode(ThemeMode.DARK)
        child = QWidget(self.window)
        self.addCleanup(child.deleteLater)
        def check(box):
            self.assertIs(box.parentWidget(), child)
            self.assertTrue(box.property("standardMessageLayout"))
            self.assertIn("#0E1B2B", box.styleSheet())
        self._invoke(parent=child, kind="warning", probe=check)

    def test_open_message_theme_switch_preserves_text_and_default(self):
        def check(box):
            before = box.defaultButton()
            for mode in (ThemeMode.DARK, ThemeMode.LIGHT):
                self.window._modern_theme.set_mode(mode)
                self.app.processEvents()
                p = self.window._modern_theme.palette
                self.assertEqual(box.text(), "请先勾选要删除的模板。")
                self.assertIs(box.defaultButton(), before)
                self.assertEqual(box.width(), 360)
                label = box.findChild(QTextBrowser, "standardMessageText")
                self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText).name(), p.text_secondary.lower())
        self._invoke(probe=check)

    def test_original_static_call_remains_patchable_with_same_arguments(self):
        for kind in ("information", "warning"):
            with patch.object(QMessageBox, kind, return_value=QMessageBox.StandardButton.Ok) as original:
                result = getattr(standard_message, kind)(self.window, "原题", "原文")
            original.assert_called_once_with(self.window, "原题", "原文")
            self.assertEqual(result, QMessageBox.StandardButton.Ok)

    def test_unrelated_message_during_call_is_not_restyled(self):
        def check(box):
            other = QMessageBox(QMessageBox.Icon.Warning, "其他消息", "不要改动", QMessageBox.StandardButton.Ok, self.window)
            try:
                other.show()
                self.app.processEvents()
                self.assertFalse(other.property("standardMessageLayout"))
                self.assertIsNone(other.findChild(QLabel, "standardMessageTitle"))
                self.assertTrue(box.property("standardMessageLayout"))
            finally:
                other.hide()
                other.deleteLater()
        self._invoke(probe=check)

    def test_native_messages_after_call_have_no_presentation_filter_effect(self):
        self._invoke()
        def check(box):
            self.assertFalse(box.property("standardMessageLayout"))
            self.assertIsNone(box.findChild(QLabel, "standardMessageTitle"))
        self._invoke(native=True, probe=check)

    def test_legacy_owner_falls_back_to_original_qt_message(self):
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        def check(box):
            self.assertFalse(box.property("standardMessageLayout"))
        self._invoke(parent=owner, probe=check)

    def test_real_empty_delete_route_uses_new_layout_without_deleting(self):
        self.assertEqual(self.window._selected_task_paths(), [])
        records = []
        errors = []
        def opened():
            box = self.app.activeModalWidget()
            try:
                self.assertIsInstance(box, QMessageBox)
                records.append((box.windowTitle(), box.text(), box.property("standardMessageLayout")))
            except BaseException as exc:
                errors.append(exc)
            finally:
                if isinstance(box, QMessageBox):
                    box.button(QMessageBox.StandardButton.Ok).click()
        before = {p.name: p.read_bytes() for p in (self.root / "Data/Tasks").glob("*.json")}
        QTimer.singleShot(60, opened)
        self.window._delete_selected_tasks()
        self.assertFalse(errors)
        self.assertEqual(records, [("未勾选模板", "请先勾选要删除的模板。", True)])
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / "Data/Tasks").glob("*.json")}, before)

    def test_two_calls_keep_independent_titles_bodies_and_results(self):
        for number in (1, 2):
            def check(box):
                self.assertTrue(box.property("standardMessageLayout"))
                self.assertEqual(box.findChild(QLabel, "standardMessageTitle").text(), f"消息{number}")
            self.assertEqual(self._invoke(title=f"消息{number}", text=f"正文{number}", probe=check), QMessageBox.StandardButton.Ok)

    def test_background_is_opaque_surface_in_both_modes(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            def check(box):
                pixel = box.grab().toImage().pixelColor(10, 70)
                self.assertEqual(pixel.alpha(), 255)
                self.assertEqual(pixel.name(), self.window._modern_theme.palette.surface.lower())
            self._invoke(probe=check)

    def test_unbroken_path_document_wraps_all_characters(self):
        text = "D:/合成路径/" + "very_long_filename_" * 12 + ".zip"
        def check(box):
            label = box.findChild(QTextBrowser, "standardMessageText")
            document = label.findChild(QTextDocument)
            self.assertIsNotNone(document)
            self.assertEqual(document.toPlainText(), text)
            self.assertEqual(document.defaultTextOption().wrapMode(), QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            self.assertGreater(document.size().height(), label.fontMetrics().height() * 4)
            self.assertGreaterEqual(label.height(), document.size().height())
        self._invoke(text=text, probe=check)

    def test_non_widget_test_double_preserves_original_call(self):
        from types import SimpleNamespace
        owner = SimpleNamespace()
        with patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok) as original:
            result = standard_message.information(owner, "原题", "原文")
        original.assert_called_once_with(owner, "原题", "原文")
        self.assertEqual(result, QMessageBox.StandardButton.Ok)
