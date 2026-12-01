from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMessageBox

from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.watchlist_archive_confirm import WatchlistArchiveConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class _ArchiveWindow(QMainWindow):
    _confirm_watchlist_archive_dialog = MainWindow._confirm_watchlist_archive_dialog
    _archive_watchlist = MainWindow._archive_watchlist

    def __init__(self):
        super().__init__()
        self.resize(1100, 850)
        self._modern_theme = ThemeManager(parent=self)
        self._selected_watchlist_record = Mock(return_value={'w_id': 12, 'state': 'watching'})
        self._watchlist_snapshot = NS(revision=7)
        self.refresh_watchlist = Mock()
        self._submit_background = Mock()
        self.controller = NS(archive_watchlist=Mock())
        self.watchlist_output, self.watchlist_archive_button = object(), object()
        self._watchlist_mutation_succeeded, self._watchlist_background_failed = Mock(), Mock()


class WatchlistArchiveConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _ArchiveWindow()
        try: yield owner
        finally:
            owner.hide(); owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, w_id=12):
        with self.window() as owner:
            dialog = WatchlistArchiveConfirmDialog(owner, w_id)
            dialog.show(); self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide(); dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_captured_w_identity_state_and_actual_restore_entry_are_clear(self):
        for w_id in (12, 9703):
            with self.subTest(w_id=w_id), self.dialog(w_id) as (dialog, _):
                self.assertEqual(dialog.w_identifier, f'W{w_id}')
                self.assertEqual(dialog.identity.text(), f'观察账号 W{w_id}')
                labels = '\n'.join(label.text() for label in dialog.findChildren(QLabel))
                for text in ('将归档 1 个观察账号', '观察中 → 已归档', '不再安排复查提醒', '历史记录', '不回退'):
                    self.assertIn(text, labels)
                for text in ('已归档', f'选中 W{w_id}', '恢复观察', '新的复查时间'):
                    self.assertIn(text, dialog.recovery_hint.text())
                self.assertFalse(dialog.findChildren(QLineEdit))
                self.assertNotIn('已创建备份', labels)

    def test_enter_escape_close_direct_accept_and_cancel_do_not_archive(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no', 'x'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.archive_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                elif action == 'no': dialog.no_button.click()
                else: dialog.findChild(type(dialog.no_button), 'watchlistArchiveClose').click()
                self.assertFalse(dialog.archive_requested)

    def test_explicit_archive_only_sets_intent_without_io_or_controller_call(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.dialog() as (dialog, owner):
                dialog.archive_button.click()
                self.assertTrue(dialog.archive_requested)
                owner.controller.archive_watchlist.assert_not_called()
                owner._submit_background.assert_not_called()
                self.assertFalse(any(Path(directory).iterdir()))

    def test_new_dialog_never_remembers_previous_archive_consent(self):
        with self.dialog() as (dialog, _):
            dialog.archive_button.click()
            self.assertTrue(dialog.archive_requested)
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.archive_requested)
            self.assertTrue(dialog.no_button.isDefault())

    def test_theme_scope_and_fixed_actions_do_not_change_identity(self):
        with self.dialog() as (dialog, owner):
            self.assertEqual(dialog.objectName(), 'watchlistArchiveConfirmation')
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                owner._modern_theme.set_mode(mode); self.app.processEvents()
                self.assertIn('QDialog#watchlistArchiveConfirmation', dialog.styleSheet())
                self.assertNotIn('QDialog#watchlistPromotion', dialog.styleSheet())
                self.assertEqual(dialog.identity.text(), '观察账号 W12')
                self.assertFalse(dialog.archive_requested)
                title = dialog.findChild(QLabel, 'watchlistArchiveTitle')
                self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
                self.assertGreaterEqual(title.x()-dialog._mark.x()-dialog._mark.width(), 8)
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(dialog.body_scroll.verticalScrollBar().maximum(), 0)
                for button in (dialog.no_button, dialog.archive_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                    self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width()-28)

    def test_gui_cancel_never_submits_background_archive(self):
        with self.window() as owner:
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                owner._archive_watchlist()
            owner._submit_background.assert_not_called()

    def test_gui_keeps_original_selection_and_snapshot_guards(self):
        for case in ('none', 'archived', 'promoted', 'no_snapshot'):
            with self.subTest(case=case), self.window() as owner:
                if case == 'none': owner._selected_watchlist_record.return_value = None
                elif case == 'no_snapshot': owner._watchlist_snapshot = None
                else: owner._selected_watchlist_record.return_value['state'] = case
                with patch.object(QMessageBox, 'information') as info, patch.object(owner, '_confirm_watchlist_archive_dialog') as confirm:
                    owner._archive_watchlist()
                confirm.assert_not_called(); owner._submit_background.assert_not_called()
                if case == 'no_snapshot': owner.refresh_watchlist.assert_called_once(); info.assert_not_called()
                else: info.assert_called_once_with(owner, '归档观察账号', '请先选择一个观察中的记录。')

    def test_explicit_gui_archive_keeps_captured_identity_and_revision(self):
        with self.window() as owner:
            def confirm(dialog):
                self.assertEqual(dialog.identity.text(), '观察账号 W12')
                owner._selected_watchlist_record.return_value = {'w_id': 97, 'state': 'watching'}
                dialog.archive_button.click()
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', confirm):
                owner._archive_watchlist()
            owner._submit_background.assert_called_once()
            action = owner._submit_background.call_args.args[1]
            action(None)
            owner.controller.archive_watchlist.assert_called_once_with(12, expected_revision=7, archive_note='')

    def test_original_observation_note_is_plain_readonly_and_never_prefills_input(self):
        with self.window() as owner:
            original = '<b>原观察备注</b> & 等更新'
            dialog = WatchlistArchiveConfirmDialog(owner, 12, original)
            try:
                dialog.show(); self.app.processEvents()
                self.assertEqual(dialog.note_edit.toPlainText(), '')
                self.assertEqual(dialog.original_note_label.text(), original)
                self.assertEqual(dialog.original_note_label.textFormat(), Qt.TextFormat.PlainText)
                self.assertFalse(dialog.original_note_label.isVisible())
                dialog.original_note_button.click(); self.app.processEvents()
                self.assertTrue(dialog.original_note_label.isVisible())
                dialog.note_edit.setPlainText('本次说明')
                self.assertEqual(dialog.original_note_label.text(), original)
                dialog.archive_button.click()
                self.assertEqual(dialog.archive_note, '本次说明')
            finally: dialog.deleteLater()

    def test_typed_note_is_discarded_by_all_cancel_paths(self):
        for action in ('escape', 'close', 'no', 'x', 'accept'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                dialog.note_edit.setPlainText('不得保存的归档说明')
                if action == 'escape': QTest.keyClick(dialog.note_edit, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'no': dialog.no_button.click()
                elif action == 'accept': dialog.accept()
                else: dialog.findChild(type(dialog.no_button), 'watchlistArchiveClose').click()
                self.assertFalse(dialog.archive_requested)
                self.assertEqual(dialog.archive_note, '')

    def test_blank_note_is_a_confirmed_empty_value_not_cancellation(self):
        with self.window() as owner:
            def confirm(dialog):
                dialog.note_edit.setPlainText(' \n\t ')
                dialog.archive_button.click()
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', confirm):
                self.assertEqual(owner._confirm_watchlist_archive_dialog(12, '原备注'), '')
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                self.assertIsNone(owner._confirm_watchlist_archive_dialog(12, '原备注'))

    def test_new_window_does_not_reuse_note_or_original_expansion(self):
        with self.dialog() as (dialog, _):
            dialog.note_edit.setPlainText('上次归档说明')
            dialog.original_note_button.click()
            dialog.archive_button.click()
        with self.dialog() as (dialog, _):
            self.assertEqual(dialog.note_edit.toPlainText(), '')
            self.assertFalse(dialog.original_note_button.isChecked())
            self.assertFalse(dialog.original_note_label.isVisible())
            self.assertFalse(dialog.archive_requested)

    def test_existing_history_note_limit_rejects_oversize_without_truncation(self):
        with self.dialog() as (dialog, _):
            text = '汉' * 4001
            dialog.note_edit.setPlainText(text); self.app.processEvents()
            self.assertEqual(dialog.note_edit.toPlainText(), text)
            self.assertFalse(dialog.archive_button.isEnabled())
            self.assertTrue(dialog.note_error.isVisible())
            dialog._request_archive()
            self.assertFalse(dialog.archive_requested)
            dialog.note_edit.setPlainText(text[:-1]); self.app.processEvents()
            self.assertTrue(dialog.archive_button.isEnabled())
            self.assertFalse(dialog.note_error.isVisible())
            dialog.archive_button.click()
            self.assertEqual(dialog.archive_note, text[:-1])

    def test_gui_freezes_selected_identity_original_note_and_new_note_for_background(self):
        with self.window() as owner:
            owner._selected_watchlist_record.return_value['note'] = '原备注 O'
            def confirm(dialog):
                self.assertEqual(dialog.original_note_label.text(), '原备注 O')
                dialog.note_edit.setPlainText('  本次说明 A  ')
                owner._selected_watchlist_record.return_value = {'w_id': 97, 'state': 'watching', 'note': '别的备注'}
                dialog.archive_button.click()
                dialog.note_edit.setPlainText('提交后改动不能影响已确认值')
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', confirm):
                owner._archive_watchlist()
            owner._submit_background.call_args.args[1](None)
            owner.controller.archive_watchlist.assert_called_once_with(12, expected_revision=7, archive_note='本次说明 A')

    def test_long_original_note_scrolls_without_hiding_fixed_actions(self):
        with self.window() as owner:
            text = '<b>合成原备注</b>' * 250
            dialog = WatchlistArchiveConfirmDialog(owner, 12, text)
            try:
                dialog.show(); dialog.original_note_button.click(); self.app.processEvents()
                self.assertEqual(dialog.original_note_label.text(), text)
                self.assertGreater(dialog.body_scroll.verticalScrollBar().maximum(), 0)
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
                for button in (dialog.no_button, dialog.archive_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
            finally: dialog.deleteLater()

    def test_archive_retains_original_waiting_uncancellable_background_contract(self):
        with self.window() as owner:
            with patch.object(WatchlistArchiveConfirmDialog, 'exec', lambda dialog: dialog.archive_button.click()):
                owner._archive_watchlist()
            spec, _ = owner._submit_background.call_args.args
            self.assertEqual(spec.task_type, 'watchlist_archive')
            self.assertEqual(spec.deduplicate_key, 'watchlist_archive')
            self.assertEqual(spec.resource_keys, frozenset({'watchlist'}))
            self.assertFalse(spec.cancellable)
            self.assertEqual(spec.close_policy.value, 'WAIT')
            self.assertFalse(spec.critical_write_started)
            self.assertEqual(owner._submit_background.call_args.kwargs, dict(output=owner.watchlist_output,
                buttons=(owner.watchlist_archive_button,), on_success=owner._watchlist_mutation_succeeded,
                on_failure=owner._watchlist_background_failed))


if __name__ == '__main__': unittest.main()
