from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox

from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.watchlist_promotion_retry_confirm import WatchlistPromotionRetryConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeMode
from test_watchlist_promotion_confirmation import _PromotionWindow, preview


class _RetryWindow(_PromotionWindow):
    _confirm_watchlist_promotion_retry_dialog = MainWindow._confirm_watchlist_promotion_retry_dialog
    _retry_watchlist_promotion = MainWindow._retry_watchlist_promotion

    def __init__(self):
        super().__init__()
        self.record = {'w_id': 12, 'state': 'watching', 'promotion_recovery': {'attempt_id': 'previous-intent'}}
        self._selected_watchlist_record.return_value = self.record
        self._watchlist_promotion_preview = preview('retry_required')


class WatchlistPromotionRetryConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _RetryWindow()
        try: yield owner
        finally:
            owner.hide(); owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, value=None, paths=None):
        with self.window() as owner:
            value = value or owner._watchlist_promotion_preview
            paths = paths or (owner.controller.paths.master_settings, owner.controller.paths.collector_excel)
            dialog = WatchlistPromotionRetryConfirmDialog(owner, value, *paths)
            dialog.show(); self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide(); dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_w_identity_original_prerequisite_and_one_transaction_are_explicit(self):
        value = preview('retry_required')
        with self.dialog(value) as (dialog, _):
            self.assertIs(dialog.preview, value)
            self.assertEqual(dialog.w_identifier, 'W12')
            self.assertEqual(dialog.identity.text(), '观察账号 W12')
            self.assertEqual(dialog.windowTitle(), '明确重试观察账号转正')
            self.assertEqual(dialog.notice.text(), '预览自动检查：正式主档与 Excel 均未发现 W12 对应账号。\n执行前将再次自动检查，请确认是否重试一次。')
            self.assertEqual(dialog.target_label.text(), '本操作会重新执行一次正式双文件事务。')
            labels = '\n'.join(w.text() for w in dialog.findChildren(QLabel))
            self.assertIn('不会自动循环重试', labels)
            self.assertIn('保留原 W 编号', labels)
            self.assertNotIn('预览正式编号', labels)
            self.assertEqual(dialog.files_label.text(), 'settings_master.json\n录制名单.xlsx')
            self.assertEqual(dialog.promote_button.text(), '重试 1 个观察账号')
            self.assertEqual(dialog.no_button.text(), '取消重试')

    def test_different_retry_preview_changes_identity_and_prerequisite_together(self):
        with self.dialog(preview('retry_required', w_id=97, revision=18)) as (dialog, _):
            self.assertEqual(dialog.identity.text(), '观察账号 W97')
            self.assertIn('W97', dialog.notice.text())
            self.assertNotIn('W12', dialog.notice.text())
            self.assertEqual(dialog.preview.revision, 18)

    def test_default_enter_escape_close_direct_accept_and_no_never_request_retry(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no', 'x'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.promote_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                elif action == 'no': dialog.no_button.click()
                else: dialog.findChild(type(dialog.no_button), 'watchlistPromotionClose').click()
                self.assertFalse(dialog.retry_requested)

    def test_explicit_retry_only_sets_intent_without_formal_or_backup_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = (Path(directory)/'settings_master.json', Path(directory)/'录制名单.xlsx')
            with self.dialog(paths=paths) as (dialog, owner):
                dialog.promote_button.click()
                self.assertTrue(dialog.retry_requested)
                self.assertFalse(any(Path(directory).iterdir()))
                owner._submit_watchlist_promotion.assert_not_called()

    def test_unique_C3_styles_survive_theme_changes_without_modifying_the_preview(self):
        with self.dialog() as (dialog, owner):
            self.assertEqual(dialog.objectName(), 'watchlistPromotionRetryConfirmation')
            value = dialog.preview
            for mode, colour in [(ThemeMode.LIGHT, '#8A5A00'), (ThemeMode.DARK, '#F4C76B')]:
                owner._modern_theme.set_mode(mode); self.app.processEvents()
                self.assertIn('QDialog#watchlistPromotionRetryConfirmation', dialog.styleSheet())
                self.assertNotIn('QDialog#watchlistPromotionConfirmation', dialog.styleSheet())
                self.assertIn(colour.lower(), dialog.styleSheet().lower())
                self.assertIs(dialog.preview, value)
                self.assertFalse(dialog.retry_requested)

    def test_details_and_consent_are_not_remembered_when_a_new_retry_opens(self):
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.details_button.isChecked())
            dialog.details_button.click(); self.app.processEvents()
            self.assertTrue(dialog.details.isVisible())
            dialog.promote_button.click()
            self.assertTrue(dialog.retry_requested)
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.details_button.isChecked())
            self.assertFalse(dialog.details.isVisible())
            self.assertFalse(dialog.retry_requested)

    def test_long_paths_keep_complete_plain_rollback_details_without_horizontal_overflow(self):
        folder = Path('合成_<b>路径&_'*30)
        paths = (folder/'settings_master.json', folder/'录制名单.xlsx')
        with self.dialog(paths=paths) as (dialog, _):
            dialog.details_button.click(); self.app.processEvents()
            text = dialog.details.toPlainText()
            for path in paths:
                self.assertIn(str(path), text)
                self.assertIn(str(path.with_name(path.name+'.bak')), text)
            self.assertIn('执行前将保存', text)
            self.assertIn('尝试', text)
            self.assertNotIn('已创建备份', text)
            self.assertTrue(dialog.details.isReadOnly())
            self.assertFalse(dialog.details.acceptRichText())
            self.assertEqual(dialog.details.horizontalScrollBar().maximum(), 0)
            self.assertFalse(dialog.findChildren(QLineEdit))

    def test_retry_header_and_fixed_buttons_remain_reachable_with_expanded_details(self):
        with self.dialog() as (dialog, _):
            title = dialog.findChild(QLabel, 'watchlistPromotionTitle')
            self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
            self.assertGreaterEqual(title.x()-dialog._mark.x()-dialog._mark.width(), 8)
            for expanded in (False, True):
                dialog.details_button.setChecked(expanded); self.app.processEvents()
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
                for button in (dialog.no_button, dialog.promote_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                    self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width()-28)

    def test_gui_cancel_does_not_submit_retry(self):
        with self.window() as owner:
            with patch.object(WatchlistPromotionRetryConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                owner._retry_watchlist_promotion()
            owner._submit_watchlist_promotion.assert_not_called()

    def test_gui_explicit_retry_keeps_captured_w_revision_and_original_attempt_id(self):
        with self.window() as owner:
            value = owner._watchlist_promotion_preview
            def confirm(dialog):
                self.assertIs(dialog.preview, value)
                self.assertEqual(dialog.master_path, owner.controller.paths.master_settings)
                self.assertEqual(dialog.excel_path, owner.controller.paths.collector_excel)
                owner._watchlist_promotion_preview = preview('retry_required', w_id=97, revision=19)
                owner._selected_watchlist_record.return_value = {'w_id': 97, 'promotion_recovery': {'attempt_id': 'different'}}
                dialog.promote_button.click()
            with patch.object(WatchlistPromotionRetryConfirmDialog, 'exec', confirm):
                owner._retry_watchlist_promotion()
            owner._submit_watchlist_promotion.assert_called_once_with(w_id=12, revision=7, retry_attempt_id='previous-intent')

    def test_gui_invalid_or_stale_retry_keeps_original_information_guard(self):
        cases = ('no_record', 'no_preview', 'wrong_type', 'no_snapshot', 'wrong_w', 'stale_revision', 'available', 'formal_exists', 'recovery_ready', 'no_recovery', 'wrong_recovery_type')
        for case in cases:
            with self.subTest(case=case), self.window() as owner:
                if case == 'no_record': owner._selected_watchlist_record.return_value = None
                elif case == 'no_preview': owner._watchlist_promotion_preview = None
                elif case == 'wrong_type': owner._watchlist_promotion_preview = object()
                elif case == 'no_snapshot': owner._watchlist_snapshot = None
                elif case == 'wrong_w': owner._watchlist_promotion_preview = preview('retry_required', w_id=97)
                elif case == 'stale_revision': owner._watchlist_promotion_preview = preview('retry_required', revision=8)
                elif case == 'no_recovery': owner.record['promotion_recovery'] = None
                elif case == 'wrong_recovery_type': owner.record['promotion_recovery'] = []
                else: owner._watchlist_promotion_preview = preview(case)
                with patch.object(QMessageBox, 'information') as info, patch.object(owner, '_confirm_watchlist_promotion_retry_dialog') as confirm:
                    owner._retry_watchlist_promotion()
                info.assert_called_once_with(owner, '明确重试转正', '请先刷新并确认当前记录处于可明确重试状态。')
                confirm.assert_not_called(); owner._submit_watchlist_promotion.assert_not_called()

    def test_confirmed_retry_still_uses_original_critical_waiting_background_task(self):
        with self.window() as owner:
            owner._submit_watchlist_promotion = MainWindow._submit_watchlist_promotion.__get__(owner)
            owner.controller.promote_watchlist = Mock()
            owner.controller.retry_watchlist_promotion = Mock()
            owner._submit_background = Mock()
            owner.watchlist_output = object()
            owner.watchlist_confirm_button, owner.watchlist_retry_button = object(), object()
            owner._watchlist_promotion_succeeded, owner._watchlist_promotion_failed = Mock(), Mock()
            with patch.object(WatchlistPromotionRetryConfirmDialog, 'exec', lambda dialog: dialog.promote_button.click()):
                owner._retry_watchlist_promotion()
            owner._submit_background.assert_called_once()
            spec, action = owner._submit_background.call_args.args
            self.assertEqual(spec.task_type, 'watchlist_promotion_retry')
            self.assertFalse(spec.cancellable)
            self.assertEqual(spec.close_policy.value, 'WAIT')
            self.assertTrue(spec.critical_write_started)
            self.assertEqual(spec.resource_keys, frozenset({'startup_safety','watchlist','settings','volume','collector_data'}))
            action(None)
            owner.controller.retry_watchlist_promotion.assert_called_once_with(12, expected_revision=7, attempt_id='previous-intent')
            owner.controller.promote_watchlist.assert_not_called()


if __name__ == '__main__': unittest.main()
