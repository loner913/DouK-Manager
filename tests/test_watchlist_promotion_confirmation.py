from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMessageBox

from douk_manager.core.selector import compact_numbers
from douk_manager.core.watchlist_promotion import PromotionPreview
from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.watchlist_promotion_confirm import WatchlistPromotionConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


def preview(status='available', **changes):
    value = PromotionPreview(w_id=12, revision=7, display_name='合成观察账号', captured_nickname='合成昵称',
        douyin_id='synthetic-12', nickname_blank=False, formal_status=status, message_code='SYNTHETIC',
        next_a_number=301 if status == 'available' else None,
        existing_a_number=88 if status in {'formal_exists', 'recovery_ready'} else None,
        mark='A301合成昵称', recovery_phase='formal_committed_watchlist_pending' if status == 'recovery_ready' else None)
    return replace(value, **changes)


class _PromotionWindow(QMainWindow):
    _confirm_watchlist_promotion_dialog = MainWindow._confirm_watchlist_promotion_dialog
    _confirm_watchlist_promotion = MainWindow._confirm_watchlist_promotion

    def __init__(self):
        super().__init__()
        self.resize(1100, 850)
        self._modern_theme = ThemeManager(parent=self)
        self._selected_watchlist_record = Mock(return_value={'w_id': 12, 'state': 'watching'})
        self._watchlist_promotion_preview = preview()
        self._watchlist_snapshot = NS(revision=7)
        self.controller = NS(paths=NS(master_settings=Path('Engine/_internal/Volume/settings_master.json'),
            collector_excel=Path('Data/Collector/录制名单.xlsx')))
        self._submit_watchlist_promotion = Mock()


class WatchlistPromotionConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _PromotionWindow()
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
            dialog = WatchlistPromotionConfirmDialog(owner, value, *paths)
            dialog.show(); self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide(); dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_original_w_and_preview_a_identity_keep_distinct_meanings(self):
        value = preview()
        with self.dialog(value) as (dialog, _):
            self.assertIs(dialog.preview, value)
            self.assertEqual(dialog.w_identifier, 'W12')
            self.assertEqual(dialog.a_identifier, compact_numbers([301]))
            self.assertEqual(dialog.identity.text(), '观察账号 W12')
            self.assertEqual(dialog.target_label.text(), '预览正式编号：A301')
            self.assertIn('1 个', dialog.outcome.text())
            self.assertEqual(dialog.promote_button.text(), '转正 1 个观察账号')

    def test_fields_follow_a_different_preview_without_reading_an_account_list(self):
        with self.dialog(preview(w_id=97, revision=18, next_a_number=1620)) as (dialog, _):
            self.assertEqual(dialog.w_identifier, 'W97')
            self.assertEqual(dialog.a_identifier, 'A1620')
            self.assertEqual(dialog.preview.revision, 18)
            self.assertNotIn('W12', dialog.identity.text())
            self.assertNotIn('A301', dialog.target_label.text())

    def test_normal_mode_lists_both_targets_and_exact_existing_rollback_paths(self):
        with self.dialog() as (dialog, owner):
            self.assertFalse(dialog.completes_existing)
            self.assertEqual(dialog.files_caption.text(), '将写入的正式文件')
            self.assertEqual(dialog.files_label.text(), 'settings_master.json\n录制名单.xlsx')
            self.assertIn('写入并复读成功后', dialog.notice.text())
            details = dialog.details.toPlainText()
            for p in (owner.controller.paths.master_settings, owner.controller.paths.collector_excel):
                self.assertIn(str(p), details)
                self.assertIn(str(p.with_name(p.name+'.bak')), details)
            self.assertIn('执行前将保存', details)
            self.assertIn('尝试', details)
            self.assertNotIn('BeforeChange', details)
            self.assertNotIn('已创建备份', details)

    def test_both_existing_modes_complete_w_without_promising_a_duplicate_formal_write(self):
        for status in ('formal_exists', 'recovery_ready'):
            with self.subTest(status=status), self.dialog(preview(status)) as (dialog, _):
                self.assertTrue(dialog.completes_existing)
                self.assertEqual(dialog.target_label.text(), '关联已有正式账号：A88')
                self.assertEqual(dialog.files_caption.text(), '已核对的正式文件')
                self.assertIn('只补齐观察记录', dialog.notice.text())
                self.assertIn('不重复新增', dialog.backup_hint.text())
                self.assertNotIn('.bak', dialog.details.toPlainText())
                self.assertEqual(dialog.promote_button.text(), '完成 1 个账号转正')

    def test_missing_optional_preview_number_shows_none_without_adding_a_business_gate(self):
        with self.dialog(preview(next_a_number=None)) as (dialog, _):
            self.assertEqual(dialog.a_identifier, '无')
            self.assertEqual(dialog.target_label.text(), '预览正式编号：无')
            self.assertTrue(dialog.promote_button.isEnabled())

    def test_default_enter_escape_close_direct_accept_and_no_never_request_promotion(self):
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
                self.assertFalse(dialog.promotion_requested)

    def test_explicit_promotion_only_sets_intent_without_creating_formal_or_backup_files(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = (Path(directory)/'settings_master.json', Path(directory)/'录制名单.xlsx')
            with self.dialog(paths=paths) as (dialog, owner):
                dialog.details_button.click(); self.app.processEvents()
                dialog.promote_button.click()
                self.assertTrue(dialog.promotion_requested)
                self.assertFalse(any(Path(directory).iterdir()))
                owner._submit_watchlist_promotion.assert_not_called()

    def test_details_are_collapsed_by_default_and_never_remember_prior_expansion_or_consent(self):
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.details_button.isChecked())
            self.assertFalse(dialog.details.isVisible())
            dialog.details_button.click(); self.app.processEvents()
            self.assertTrue(dialog.details.isVisible())
            self.assertEqual(dialog.details_button.arrowType(), Qt.ArrowType.DownArrow)
            dialog.promote_button.click()
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.details_button.isChecked())
            self.assertFalse(dialog.details.isVisible())
            self.assertFalse(dialog.promotion_requested)

    def test_full_paths_remain_plain_readonly_wrapped_and_complete(self):
        folder = Path('合成_<b>路径&_'*30)
        paths = (folder/'settings_master.json', folder/'录制名单.xlsx')
        with self.dialog(paths=paths) as (dialog, _):
            dialog.details_button.click(); self.app.processEvents()
            for p in paths: self.assertIn(str(p), dialog.details.toPlainText())
            self.assertTrue(dialog.details.isReadOnly())
            self.assertFalse(dialog.details.acceptRichText())
            self.assertEqual(dialog.details.horizontalScrollBar().maximum(), 0)
            self.assertGreater(dialog.details.verticalScrollBar().maximum(), 0)
            self.assertFalse(dialog.findChildren(QLineEdit))

    def test_default_and_expanded_keep_header_clear_and_footer_buttons_reachable(self):
        with self.dialog() as (dialog, _):
            title = dialog.findChild(QLabel, 'watchlistPromotionTitle')
            self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
            self.assertGreaterEqual(title.x()-dialog._mark.x()-dialog._mark.width(), 8)
            for expanded in (False, True):
                dialog.details_button.setChecked(expanded); self.app.processEvents()
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
                dialog.body_scroll.verticalScrollBar().setValue(dialog.body_scroll.verticalScrollBar().maximum())
                for button in (dialog.no_button, dialog.promote_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                    self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width()-28)

    def test_light_dark_theme_changes_locally_without_changing_preview_or_paths(self):
        with self.dialog() as (dialog, owner):
            value = dialog.preview; text = dialog.details.toPlainText()
            owner._modern_theme.set_mode(ThemeMode.LIGHT); self.app.processEvents()
            self.assertIn('#8A5A00'.lower(), dialog.styleSheet().lower())
            owner._modern_theme.set_mode(ThemeMode.DARK); self.app.processEvents()
            self.assertIn('#F4C76B'.lower(), dialog.styleSheet().lower())
            self.assertIs(dialog.preview, value)
            self.assertEqual(dialog.details.toPlainText(), text)
            self.assertFalse(dialog.promotion_requested)

    def test_gui_cancel_does_not_submit_for_any_allowed_preview_status(self):
        for status in ('available', 'formal_exists', 'recovery_ready'):
            with self.subTest(status=status), self.window() as owner:
                owner._watchlist_promotion_preview = preview(status)
                with patch.object(WatchlistPromotionConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                    owner._confirm_watchlist_promotion()
                owner._submit_watchlist_promotion.assert_not_called()

    def test_gui_explicit_action_keeps_original_preview_w_revision_and_no_retry(self):
        for status in ('available', 'formal_exists', 'recovery_ready'):
            with self.subTest(status=status), self.window() as owner:
                value = preview(status); owner._watchlist_promotion_preview = value
                def confirm(dialog):
                    self.assertIs(dialog.preview, value)
                    self.assertEqual(dialog.master_path, owner.controller.paths.master_settings)
                    self.assertEqual(dialog.excel_path, owner.controller.paths.collector_excel)
                    owner._watchlist_promotion_preview = preview(w_id=97, revision=19)
                    owner._selected_watchlist_record.return_value = {'w_id': 97, 'state': 'watching'}
                    dialog.promote_button.click()
                with patch.object(WatchlistPromotionConfirmDialog, 'exec', confirm):
                    owner._confirm_watchlist_promotion()
                owner._submit_watchlist_promotion.assert_called_once_with(w_id=12, revision=7, retry_attempt_id=None)

    def test_gui_invalid_or_stale_preview_keeps_original_information_guard(self):
        for case in ('no_record', 'no_preview', 'wrong_type', 'no_snapshot', 'wrong_w', 'stale_revision', 'retry_required', 'inconsistent'):
            with self.subTest(case=case), self.window() as owner:
                if case == 'no_record': owner._selected_watchlist_record.return_value = None
                elif case == 'no_preview': owner._watchlist_promotion_preview = None
                elif case == 'wrong_type': owner._watchlist_promotion_preview = object()
                elif case == 'no_snapshot': owner._watchlist_snapshot = None
                elif case == 'wrong_w': owner._watchlist_promotion_preview = preview(w_id=97)
                elif case == 'stale_revision': owner._watchlist_promotion_preview = preview(revision=8)
                else: owner._watchlist_promotion_preview = preview(case)
                with patch.object(QMessageBox, 'information') as info, patch.object(owner, '_confirm_watchlist_promotion_dialog') as confirm:
                    owner._confirm_watchlist_promotion()
                info.assert_called_once_with(owner, '确认转正', '请先刷新并完成当前记录的转正预览。')
                confirm.assert_not_called(); owner._submit_watchlist_promotion.assert_not_called()


if __name__ == '__main__': unittest.main()
