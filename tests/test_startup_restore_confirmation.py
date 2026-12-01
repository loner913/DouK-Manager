from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMessageBox

from douk_manager.background import ClosePolicy
from douk_manager.core.backup import BackupService
from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.startup_restore_confirm import StartupRestoreConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class _RestoreWindow(QMainWindow):
    _confirm_startup_restore = MainWindow._confirm_startup_restore
    _restore_startup_snapshot = MainWindow._restore_startup_snapshot

    def __init__(self):
        super().__init__()
        self.resize(1100, 850)
        self._modern_theme = ThemeManager(parent=self)
        self.startup_snapshot_edit = QLineEdit('Backups/Startup/合成快照', self)
        self.controller = NS(restore_startup_snapshot=Mock())
        self.settings_output = object()
        self.startup_snapshot_restore_button = object()
        self._submit_background = Mock()
        self._replace_info = Mock()
        self._apply_action_gate = Mock()
        self._startup_check_blocked_by_closing = Mock(return_value=False)
        self.startup_recheck_timer = NS(start=Mock())


class StartupRestoreConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _RestoreWindow()
        try: yield owner
        finally:
            owner.hide(); owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, source=None):
        with self.window() as owner:
            dialog = StartupRestoreConfirmDialog(owner, Path(source or 'Backups/Startup/合成快照'))
            dialog.show(); self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide(); dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_targets_count_and_action_use_the_original_restore_allowlist(self):
        with self.dialog() as (dialog, _):
            self.assertEqual(dialog.data_files, BackupService.STARTUP_DATA_FILES)
            self.assertEqual(dialog.data_files, ('watchlist.json', 'watchlist_w_watermark.json', 'watchlist_control.json'))
            self.assertEqual(dialog.files_label.text().splitlines(), list(dialog.data_files))
            self.assertEqual(dialog.outcome.text(), '将恢复 3 个观察数据文件')
            self.assertEqual(dialog.restore_button.text(), '恢复 3 个数据文件')
            self.assertEqual(dialog.no_button.text(), '取消恢复')

    def test_nonrollback_and_unaffected_scope_are_explicit_without_backup_promises(self):
        with self.dialog() as (dialog, _):
            self.assertEqual(dialog.notice.text(), '不可回退项：W 高水位和请求收据按不可回退规则合并。')
            labels = '\n'.join(w.text() for w in dialog.findChildren(QLabel))
            for term in ('正式 Volume', 'Excel', '数据库', '任务模板', '阻止观察写入', '启动安全检查'):
                self.assertIn(term, labels)
            self.assertNotIn('已校验', labels)
            self.assertNotIn('创建备份', labels)
            self.assertFalse(dialog.findChildren(QLineEdit))

    def test_default_enter_escape_close_direct_accept_and_no_never_request_restore(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no', 'x'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.restore_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                elif action == 'no': dialog.no_button.click()
                else: dialog.findChild(type(dialog.no_button), 'startupRestoreClose').click()
                self.assertFalse(dialog.restore_requested)

    def test_explicit_action_sets_intent_without_restoring_or_reading_source(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'missing-snapshot'
            with self.dialog(source) as (dialog, owner):
                self.assertFalse(source.exists())
                dialog.restore_button.click()
                self.assertTrue(dialog.restore_requested)
                self.assertFalse(source.exists())
                owner.controller.restore_startup_snapshot.assert_not_called()

    def test_full_source_is_plain_readonly_and_wraps_instead_of_horizontal_overflow(self):
        source = Path('Backups/Startup') / ('合成_<b>原始路径&_' * 24)
        with self.dialog(source) as (dialog, _):
            self.assertEqual(dialog.source_path.toPlainText(), str(source))
            self.assertEqual(dialog.snapshot, source)
            self.assertTrue(dialog.source_path.isReadOnly())
            self.assertFalse(dialog.source_path.acceptRichText())
            self.assertEqual(dialog.source_path.horizontalScrollBar().maximum(), 0)

    def test_header_clearance_and_fixed_footer_keep_cancel_and_action_visible(self):
        with self.dialog() as (dialog, _):
            title = dialog.findChild(QLabel, 'startupRestoreTitle')
            self.assertGreaterEqual(title.x() - dialog._mark.x() - dialog._mark.width(), 8)
            self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
            self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
            for button in (dialog.no_button, dialog.restore_button):
                self.assertEqual(button.height(), 40)
                self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width()-28)

    def test_light_dark_switch_keeps_source_and_uses_readable_warning_text(self):
        with self.dialog() as (dialog, owner):
            snapshot = dialog.snapshot
            owner._modern_theme.set_mode(ThemeMode.LIGHT); self.app.processEvents()
            self.assertIn('#8A5A00'.lower(), dialog.styleSheet().lower())
            owner._modern_theme.set_mode(ThemeMode.DARK); self.app.processEvents()
            self.assertIn('#F4C76B'.lower(), dialog.styleSheet().lower())
            self.assertEqual(dialog.snapshot, snapshot)
            self.assertFalse(dialog.restore_requested)

    def test_gui_cancel_does_not_submit_restore(self):
        with self.window() as owner:
            with patch.object(StartupRestoreConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                owner._restore_startup_snapshot()
            owner._submit_background.assert_not_called()
            owner.controller.restore_startup_snapshot.assert_not_called()

    def test_gui_confirmation_uses_captured_source_even_if_edit_changes(self):
        with self.window() as owner:
            source = Path(owner.startup_snapshot_edit.text())
            def confirm(dialog):
                self.assertEqual(dialog.snapshot, source)
                owner.startup_snapshot_edit.setText('Backups/Startup/另一个快照')
                dialog.restore_button.click()
            with patch.object(StartupRestoreConfirmDialog, 'exec', confirm):
                owner._restore_startup_snapshot()
            args, kwargs = owner._submit_background.call_args
            spec, action = args
            self.assertEqual(spec.task_type, 'startup_snapshot_restore')
            self.assertEqual(spec.resource_keys, frozenset({'startup_safety', 'watchlist', 'settings', 'volume'}))
            self.assertFalse(spec.cancellable)
            self.assertEqual(spec.close_policy, ClosePolicy.WAIT)
            self.assertEqual(kwargs['buttons'], (owner.startup_snapshot_restore_button,))
            action(None)
            owner.controller.restore_startup_snapshot.assert_called_once_with(source)

    def test_original_success_callback_keeps_blocked_gate_and_schedules_recheck(self):
        for closing in (False, True):
            with self.subTest(closing=closing), self.window() as owner:
                source = Path(owner.startup_snapshot_edit.text())
                owner._startup_check_blocked_by_closing.return_value = closing
                with patch.object(owner, '_confirm_startup_restore', return_value=True):
                    owner._restore_startup_snapshot()
                owner._submit_background.call_args.kwargs['on_success'](None)
                self.assertEqual(owner._startup_restore_recheck_source, source)
                owner._apply_action_gate.assert_called_once_with()
                if closing: owner.startup_recheck_timer.start.assert_not_called()
                else: owner.startup_recheck_timer.start.assert_called_once_with(0)
                self.assertIn('blocked', '\n'.join(owner._replace_info.call_args.args[1:]))

    def test_empty_selection_keeps_original_information_prompt(self):
        with self.window() as owner:
            owner.startup_snapshot_edit.clear()
            with patch.object(QMessageBox, 'information') as info, patch.object(owner, '_confirm_startup_restore') as confirm:
                owner._restore_startup_snapshot()
            info.assert_called_once_with(owner, '未选择快照', '请先选择一个有效的 Startup 快照目录。')
            confirm.assert_not_called(); owner._submit_background.assert_not_called()

    def test_new_dialog_never_remembers_previous_restore_confirmation(self):
        with self.dialog() as (dialog, _):
            dialog.restore_button.click()
            self.assertTrue(dialog.restore_requested)
        with self.dialog('Backups/Startup/另一个快照') as (dialog, _):
            self.assertFalse(dialog.restore_requested)
            self.assertTrue(dialog.no_button.isDefault())


if __name__ == '__main__': unittest.main()
