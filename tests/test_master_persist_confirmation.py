from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QTextEdit

from douk_manager.core.settings_tasks import EarliestRule
from douk_manager.ui.dialogs.master_persist_confirm import MasterPersistConfirmDialog, format_before_after
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from tests.test_master_earliest_service import master_fixture
from tests.test_overview_local_integration import overview_window
from tests.test_phase3_dark_color_scope import contrast


def pump_geometry():
    for _ in range(12):
        QApplication.processEvents()


@contextmanager
def master_dialog(preview):
    app = QApplication.instance() or QApplication([])
    owner = QMainWindow()
    owner.resize(1280, 1120)
    owner._modern_theme = ThemeManager(parent=owner)
    owner.show()
    dialog = MasterPersistConfirmDialog(owner, preview, Path('Synthetic/Backups'))
    dialog.show()
    app.processEvents()
    try:
        yield dialog, owner
    finally:
        dialog.hide()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        owner.hide()
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


class MasterPersistConfirmationTests(unittest.TestCase):
    def test_real_owner_rows_do_not_overlap_and_buttons_keep_declared_outer_sizes(self):
        with master_fixture() as (_paths, service):
            p = service.preview_master_earliest('A1-A5,A8-A90', EarliestRule.from_text('7'))
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            dialog = MasterPersistConfirmDialog(window, p, Path('Synthetic/Backups'))
            try:
                dialog.show()
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    pump_geometry()
                    for group in dialog.groups.values():
                        name = group.findChild(QLabel, 'masterGroupName')
                        count = group.findChild(QLabel, 'masterGroupCount')
                        self.assertGreaterEqual(name.width(), 138)
                        self.assertGreaterEqual(count.width(), 60)
                        self.assertLess(name.geometry().right(), group.summary.geometry().left())
                        self.assertLess(group.summary.geometry().right(), count.geometry().left())
                        self.assertLess(count.geometry().right(), group.width())
                    self.assertEqual((dialog.no_button.height(), dialog.write_button.height(),
                        dialog.backup_button.height()), (40, 40, 32))
                    self.assertLessEqual(dialog.write_button.mapTo(dialog, QPoint(0, 0)).y()
                        + dialog.write_button.height(), dialog.height())
                    warning = dialog.groups['disabled'].findChild(QLabel, 'masterGroupName')
                    color = warning.palette().color(QPalette.ColorRole.WindowText).name()
                    self.assertGreaterEqual(contrast(color, window._modern_theme.palette.surface), 4.5)
                    self.assertTrue(dialog.no_button.isDefault())
                    self.assertFalse(dialog.write_requested)
            finally:
                dialog.reject()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                pump_geometry()

    def test_real_owner_long_expression_and_expansion_keep_full_text_and_footer_geometry(self):
        with master_fixture(512) as (_paths, service):
            p = service.preview_master_earliest(','.join(f'A{i}' for i in range(1, 344, 2)), EarliestRule.from_text('7'))
        with overview_window(populate=False) as window:
            dialog = MasterPersistConfirmDialog(window, p, Path('Synthetic/Backups'))
            try:
                dialog.show()
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    pump_geometry()
                    expression = dialog.findChild(QTextEdit, 'masterPersistExpression')
                    self.assertEqual(expression.toPlainText(), '账号表达式：' + p.expression)
                    self.assertLessEqual(dialog.body_scroll.widget().width(), dialog.body_scroll.viewport().width())
                    self.assertLessEqual(expression.width(), dialog.body_scroll.viewport().width())
                    self.assertGreater(expression.heightForWidth(expression.width()), expression.fontMetrics().lineSpacing())
                    self.assertGreaterEqual(expression.height(), expression.heightForWidth(expression.width()))
                    group = dialog.groups['enabled']
                    group.toggle.setChecked(True)
                    pump_geometry()
                    self.assertTrue(group.details.isVisible())
                    self.assertEqual(group.details.height(), 140)
                    self.assertEqual(group.details.toPlainText(), group.full_text)
                    count = group.findChild(QLabel, 'masterGroupCount')
                    self.assertLessEqual(count.mapTo(dialog.body_scroll.widget(), QPoint(count.width(), 0)).x(),
                        dialog.body_scroll.viewport().width())
                    self.assertGreater(dialog.body_scroll.verticalScrollBar().maximum(), 0)
                    dialog.body_scroll.verticalScrollBar().setValue(dialog.body_scroll.verticalScrollBar().maximum())
                    pump_geometry()
                    self.assertEqual(dialog.write_button.height(), 40)
                    self.assertLessEqual(dialog.write_button.mapTo(dialog, QPoint(0, 0)).y()
                        + dialog.write_button.height(), dialog.height())
                    self.assertFalse(dialog.write_requested)
            finally:
                dialog.reject()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                pump_geometry()

    def test_same_preview_drives_axes_counts_values_and_no_presnapshot_claim(self):
        with master_fixture() as (_paths, service):
            p = service.preview_master_earliest('A1-A5,A8-A90', EarliestRule.from_text('7'))
        with master_dialog(p) as (dialog, _owner):
            self.assertIs(dialog.preview, p)
            self.assertIn('81', dialog.write_button.text())
            for key, numbers in [('enabled', p.enabled_numbers), ('disabled', p.disabled_numbers),
                    ('valid', p.valid_url_numbers), ('blank', p.blank_url_numbers), ('unchanged', p.unchanged_numbers)]:
                self.assertEqual(dialog.groups[key].numbers, numbers)
            labels = '\n'.join(label.text() for label in dialog.findChildren(QLabel))
            for value in ('30（74个）', '90（7个）', '96 → 96', '不新建任务模板，不写 settings.json', '预计备份位置'):
                self.assertIn(value, labels)
            self.assertTrue(dialog.no_button.isDefault())
            self.assertIs(dialog.focusWidget(), dialog.no_button)
            self.assertFalse(dialog.write_requested)

    def test_empty_axes_stay_visible_and_zero_or_keep_cannot_confirm(self):
        with master_fixture() as (_paths, service):
            zero = service.preview_master_earliest('A4,A5', EarliestRule.from_text('7'))
            keep = service.preview_master_earliest('A1-A5', EarliestRule.keep())
        for p in (zero, keep):
            with self.subTest(mode=p.change), master_dialog(p) as (dialog, _owner):
                for key in ('enabled', 'disabled', 'valid', 'blank'):
                    self.assertEqual(dialog.groups[key].summary.text(), '无')
                    self.assertTrue(dialog.groups[key].isVisible())
                self.assertFalse(dialog.write_button.isEnabled())
                dialog._request_write()
                self.assertFalse(dialog.write_requested)

    def test_cancel_enter_escape_and_direct_accept_never_request_write(self):
        with master_fixture() as (_paths, service):
            p = service.preview_master_earliest('A1-A3', EarliestRule.from_text('7'))
        for action in ('enter', 'escape', 'close', 'accept', 'no'):
            with self.subTest(action=action), master_dialog(p) as (dialog, _owner):
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                else: dialog.no_button.click()
                self.assertFalse(dialog.write_requested)
                self.assertFalse(dialog._shade.isVisible())

    def test_long_lists_expand_inside_scroll_and_footer_remains_inside_dialog(self):
        with master_fixture(256) as (_paths, service):
            p = service.preview_master_earliest(','.join(f'A{i}' for i in range(1, 200, 2)), EarliestRule.from_text('7'))
        p = replace(p, before_values=((1, 1), (2, 1), (3, 1), (4, len(p.changed_numbers) - 3)))
        self.assertIn('原值各异（共4种）', format_before_after(p))
        with master_dialog(p) as (dialog, owner):
            group = dialog.groups['enabled']
            self.assertTrue(group.toggle.isVisible())
            self.assertFalse(group.details.isVisible())
            group.toggle.click()
            QApplication.processEvents()
            self.assertTrue(group.details.isVisible())
            self.assertEqual(group.details.toPlainText(), group.full_text)
            self.assertLessEqual(group.details.height(), 140)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                owner._modern_theme.set_mode(mode)
                QApplication.processEvents()
                self.assertIn(owner._modern_theme.palette.surface, dialog.styleSheet())
                point = dialog.write_button.mapTo(dialog, QPoint(0, 0))
                self.assertGreaterEqual(point.y(), 0)
                self.assertLessEqual(point.y() + dialog.write_button.height(), dialog.height())
            opening = Mock()
            dialog.open_backup_requested.connect(opening)
            dialog.backup_button.click()
            opening.assert_called_once_with()
            self.assertFalse(dialog.write_requested)

    def test_only_explicit_enabled_write_sets_choice(self):
        with master_fixture() as (_paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.empty())
        with master_dialog(p) as (dialog, _owner):
            dialog.write_button.click()
            self.assertTrue(dialog.write_requested)
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
