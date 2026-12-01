from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QMainWindow, QMessageBox

from douk_manager.background import ClosePolicy
from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.watchlist_delete_confirm import WatchlistDeleteConfirmDialog


class _DeleteParent(QMainWindow):
    _confirm_archived_watchlist_delete = MainWindow._confirm_archived_watchlist_delete

    def __init__(self):
        super().__init__()
        self.resize(2560, 1400)
        self.record = {'w_id': 7, 'state': 'archived'}
        self._selected_watchlist_record = Mock(side_effect=lambda: self.record)
        self._watchlist_snapshot = SimpleNamespace(revision=23)
        self.controller = SimpleNamespace(delete_archived_watchlist=Mock())
        self.refresh_watchlist = Mock()
        self._submit_background = Mock()
        self.watchlist_output = object()
        self.watchlist_delete_button = object()
        self._watchlist_mutation_succeeded = Mock()
        self._watchlist_background_failed = Mock()


class WatchlistDeleteConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        window = _DeleteParent()
        try:
            yield window
        finally:
            window.hide()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, window, w_id=7):
        dialog = WatchlistDeleteConfirmDialog(window, w_id)
        try:
            yield dialog
        finally:
            dialog.hide()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def confirm(self, window, *, w_id=7, text='', action='no'):
        native_exec = QDialog.exec
        errors = []
        observed = {}
        def execute(dialog):
            def act():
                try:
                    observed['initial_focus_no'] = dialog.no_button.hasFocus()
                    observed['default_no'] = dialog.no_button.isDefault()
                    observed['initial_empty'] = dialog.identifier_edit.text() == ''
                    dialog.identifier_edit.setText(text)
                    observed['enabled'] = dialog.delete_button.isEnabled()
                    if action == 'delete': dialog.delete_button.click()
                    elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                    elif action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                    elif action == 'edit_enter':
                        dialog.identifier_edit.setFocus()
                        QTest.keyClick(dialog.identifier_edit, Qt.Key.Key_Return)
                    elif action == 'close': dialog.close()
                    elif action == 'accept': dialog.accept()
                    elif action == 'no': dialog.no_button.click()
                    else: raise AssertionError(action)
                    if dialog.isVisible(): dialog.reject()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()
            QTimer.singleShot(20, act)
            return native_exec(dialog)
        with patch.object(WatchlistDeleteConfirmDialog, 'exec', execute):
            result = window._confirm_archived_watchlist_delete(w_id)
        if errors: raise errors[0]
        return result, observed

    def test_initial_state_is_empty_disabled_and_default_no(self):
        with self.window() as window:
            result, shown = self.confirm(window)
            self.assertFalse(result)
            self.assertEqual(shown, dict(initial_focus_no=True, default_no=True, initial_empty=True, enabled=False))

    def test_target_identity_changes_with_w_id_and_is_plain_text(self):
        with self.window() as window:
            for w_id in (7, 217, 100000001):
                with self.dialog(window, w_id) as dialog:
                    labels = dialog.findChildren(QLabel)
                    text = '\n'.join(label.text() for label in labels)
                    self.assertIn(f'将永久删除 W{w_id}', text)
                    self.assertIn('1 条观察记录 · 已归档 → 永久删除', text)
                    self.assertIn('高水位不会回退', text)
                    self.assertIn('不生成备份点，删除后无法恢复', text)
                    self.assertIn('其他观察记录与正式账号不变', text)
                    self.assertNotIn(f'A{w_id}', text)
                    self.assertTrue(all(label.textFormat() == Qt.TextFormat.PlainText for label in labels))
                    self.assertEqual(dialog.delete_button.text(), f'永久删除 W{w_id}')
                    self.assertEqual(dialog.no_button.text(), '不删除')
                    self.assertEqual(dialog.identifier_edit.placeholderText(), f'W{w_id}')

    def test_only_exact_target_identity_enables_delete(self):
        with self.window() as window, self.dialog(window) as dialog:
            for value in ('', 'w7', 'W07', 'W8', 'A7', ' W7', 'W7 ', 'Ｗ７', 'W7W7'):
                with self.subTest(value=value):
                    dialog.identifier_edit.setText(value)
                    self.assertFalse(dialog.delete_button.isEnabled())
            dialog.identifier_edit.clear()
            QTest.keyClicks(dialog.identifier_edit, 'W7')
            self.assertTrue(dialog.delete_button.isEnabled())
            self.assertFalse(dialog.delete_requested)

    def test_clearing_a_matched_identity_disables_delete_again(self):
        with self.window() as window, self.dialog(window) as dialog:
            dialog.identifier_edit.setText('W7')
            self.assertTrue(dialog.delete_button.isEnabled())
            dialog.identifier_edit.clear()
            self.assertFalse(dialog.delete_button.isEnabled())
            self.assertFalse(dialog.delete_requested)

    def test_click_handler_rechecks_input_even_if_button_was_forced_enabled(self):
        with self.window() as window, self.dialog(window) as dialog:
            dialog.identifier_edit.setText('W8')
            dialog.delete_button.setEnabled(True)
            dialog.delete_button.click()
            self.assertFalse(dialog.delete_requested)
            self.assertFalse(dialog.delete_button.isEnabled())
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_matched_explicit_delete_button_is_required(self):
        with self.window() as window:
            result, shown = self.confirm(window, text='W7', action='delete')
            self.assertTrue(result)
            self.assertTrue(shown['enabled'])
            window.controller.delete_archived_watchlist.assert_not_called()

    def test_wrong_or_empty_input_cannot_confirm(self):
        with self.window() as window:
            for text in ('', 'W8', 'A7'):
                result, shown = self.confirm(window, text=text, action='delete')
                self.assertFalse(result)
                self.assertFalse(shown['enabled'])

    def test_cancel_escape_enter_and_close_decline_even_after_correct_input(self):
        with self.window() as window:
            for action in ('no', 'escape', 'enter', 'edit_enter', 'close'):
                with self.subTest(action=action):
                    result, shown = self.confirm(window, text='W7', action=action)
                    self.assertFalse(result)
                    self.assertTrue(shown['default_no'])

    def test_programmatic_accept_does_not_authorize_delete(self):
        with self.window() as window:
            for text in ('', 'W7'):
                result, _ = self.confirm(window, text=text, action='accept')
                self.assertFalse(result)

    def test_reopen_does_not_remember_entered_identifier(self):
        with self.window() as window:
            result, _ = self.confirm(window, text='W7')
            self.assertFalse(result)
            result, shown = self.confirm(window)
            self.assertFalse(result)
            self.assertTrue(shown['initial_empty'])
            self.assertFalse(shown['enabled'])

    def test_confirmation_does_not_persist_input_or_change_ui_state(self):
        with tempfile.TemporaryDirectory() as directory, self.window() as window:
            path = Path(directory) / 'ui.ini'
            before = b'[ui]\nconfirmations\\engine_update\\details_expanded=true\n'
            path.write_bytes(before)
            stat = path.stat().st_mtime_ns
            with patch.dict('os.environ', {'DOUK_MANAGER_UI_STATE_PATH': str(path)}):
                self.confirm(window, text='W7')
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(path.stat().st_mtime_ns, stat)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_decline_never_submits_a_background_delete(self):
        with self.window() as window:
            with patch.object(window, '_confirm_archived_watchlist_delete', return_value=False) as confirm:
                MainWindow._delete_archived_watchlist(window)
                confirm.assert_called_once_with(7)
            window._submit_background.assert_not_called()
            window.controller.delete_archived_watchlist.assert_not_called()

    def test_confirmed_path_retains_target_revision_resources_and_callbacks(self):
        with self.window() as window:
            with patch.object(window, '_confirm_archived_watchlist_delete', return_value=True) as confirm:
                MainWindow._delete_archived_watchlist(window)
                confirm.assert_called_once_with(7)
            spec, worker = window._submit_background.call_args.args
            options = window._submit_background.call_args.kwargs
            self.assertEqual(spec.task_type, 'watchlist_delete')
            self.assertEqual(spec.resource_keys, frozenset({'watchlist'}))
            self.assertEqual(spec.deduplicate_key, 'watchlist_delete')
            self.assertFalse(spec.cancellable)
            self.assertIs(spec.close_policy, ClosePolicy.WAIT)
            self.assertIs(options['on_success'], window._watchlist_mutation_succeeded)
            self.assertIs(options['on_failure'], window._watchlist_background_failed)
            self.assertEqual(options['buttons'], (window.watchlist_delete_button,))
            self.assertIs(options['output'], window.watchlist_output)
            window.controller.delete_archived_watchlist.assert_not_called()
            window.record['w_id'] = 99
            worker(None)  # Mock controller only; no core deletion or business write.
            window.controller.delete_archived_watchlist.assert_called_once_with(7, expected_revision=23)

    def test_non_archived_or_missing_selection_keeps_existing_guard(self):
        with self.window() as window:
            for record in (None, {'w_id': 7, 'state': 'watching'}):
                window.record = record
                with patch.object(QMessageBox, 'information') as information, patch.object(window, '_confirm_archived_watchlist_delete') as confirm:
                    MainWindow._delete_archived_watchlist(window)
                    information.assert_called_once()
                    confirm.assert_not_called()
            window._submit_background.assert_not_called()

    def test_missing_snapshot_refreshes_without_opening_confirmation(self):
        with self.window() as window:
            window._watchlist_snapshot = None
            with patch.object(window, '_confirm_archived_watchlist_delete') as confirm:
                MainWindow._delete_archived_watchlist(window)
                confirm.assert_not_called()
            window.refresh_watchlist.assert_called_once()
            window._submit_background.assert_not_called()

    def test_small_owner_keeps_footer_reachable_and_cleans_shade(self):
        with self.window() as window:
            window.resize(1080, 430)
            window.show()
            with self.dialog(window) as dialog:
                dialog.show()
                QTest.qWait(30)
                self.assertEqual(dialog.height(), 350)
                self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0)
                self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
                for button in (dialog.no_button, dialog.delete_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                shade = window.findChild(QFrame, 'watchlistDeleteConfirmationShade')
                self.assertTrue(shade.isVisible())
                dialog.reject()
                self.assertFalse(shade.isVisible())
            self.assertIsNone(window.findChild(QFrame, 'watchlistDeleteConfirmationShade'))
