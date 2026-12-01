from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QTextEdit

from douk_manager.core.account_audit import AuditApplyPreview, AuditDecision, Disposition
from douk_manager.core.selector import compact_numbers
from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.account_audit_apply_confirm import AccountAuditApplyConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
import test_account_audit_gui as fixture


class _AuditWindow(QMainWindow):
    _confirm_account_audit_apply_dialog = MainWindow._confirm_account_audit_apply_dialog
    _preview_and_apply_account_audit = MainWindow._preview_and_apply_account_audit

    def __init__(self):
        super().__init__()
        self.resize(1280, 1000)
        self._modern_theme = ThemeManager(parent=self)
        self._account_audit_report = fixture._report()
        self.decisions = (AuditDecision(1, Disposition.PERMANENTLY_DISABLED), AuditDecision(2, Disposition.ENABLED), AuditDecision(3, Disposition.PENDING_REVIEW))
        self._account_audit_decision_tuple = Mock(return_value=self.decisions)
        self.value = AuditApplyPreview((1,), (2,), (3,), 1, 3, 4, 4)
        self.controller = NS(paths=NS(master_settings=Path('Engine/Volume/settings_master.json'),
            account_audit=Path('Data/AccountAudit'), backups=Path('Backups')),
            account_audit=NS(preview_decisions=Mock(return_value=self.value)), apply_audit_decisions=Mock())
        self.account_audit_progress = QLabel(self)
        self.account_audit_output = QTextEdit(self)
        self.account_audit_refresh_button, self.account_audit_apply_button, self.account_audit_clear_button = object(), object(), object()
        self.account_audit_decision_buttons = ()
        self.account_audit_cancel_button = QPushButton(self)
        self._submit_background = Mock(return_value='apply-task')
        self._replace_info, self._append_info = Mock(), Mock()
        self._account_audit_applied, self._account_audit_failed = Mock(), Mock()
        self._account_audit_cancelled, self._account_audit_progressed, self._account_audit_apply_removed = Mock(), Mock(), Mock()


class AccountAuditApplyConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        window = _AuditWindow()
        try: yield window
        finally:
            window.hide(); window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, value=None, report=None, root=Path('Synthetic')):
        with self.window() as owner:
            report = report or owner._account_audit_report
            value = value or owner.value
            dialog = AccountAuditApplyConfirmDialog(owner, report, value, sum(e.master_enable for e in report.entries),
                root/'Engine/Volume/settings_master.json', root/'Data/AccountAudit/audit-state.json', root/'Backups/BeforeAccountAudit')
            dialog.show(); self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide(); dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_original_preview_groups_counts_before_after_preserved_fields_and_warnings(self):
        report = fixture._report()
        value = AuditApplyPreview((1,), (2,), (3,), 1, 3, 4, 4)
        with self.dialog(value, report) as (dialog, _):
            self.assertIs(dialog.report, report); self.assertIs(dialog.preview, value)
            self.assertEqual(dialog.changed_count, 3)
            self.assertEqual(dialog.apply_button.text(), '应用 3 个决定')
            self.assertEqual(dialog.enabled_summary.text(), '应用后启用账号数：3 → 3')
            for key, numbers in [('disable', (1,)), ('enable', (2,)), ('pending', (3,))]:
                self.assertEqual(dialog.groups[key].details.toPlainText(), compact_numbers(numbers))
            labels = '\n'.join(label.text() for label in dialog.findChildren(QLabel))
            for text in ('永久停用 1', '恢复启用 1', '待复核 1', '不改主档', '数组长度保持 4 项不变', '所有 A 编号保持不变', '不会被删除', '管理器会先做完整备份'):
                self.assertIn(text, labels)
            self.assertEqual(dialog.warnings.toPlainText(), '\n'.join(report.warnings))

    def test_different_preview_changes_counts_and_identifiers_without_new_classification(self):
        value = AuditApplyPreview((11, 12), (), (17,), 17, 18, 20, 20)
        with self.dialog(value, fixture._report(20)) as (dialog, _):
            self.assertEqual(dialog.groups['disable'].details.toPlainText(), 'A11-A12')
            self.assertEqual(dialog.groups['pending'].details.toPlainText(), 'A17')
            self.assertEqual(dialog.groups['enable'].preview.text(), '无')
            self.assertIn('18', dialog.enabled_summary.text())
            self.assertEqual(dialog.changed_count, 3)

    def test_empty_groups_are_shown_as_none_and_no_new_zero_change_gate(self):
        with self.dialog(AuditApplyPreview((), (), (), 4, 3, 4, 4)) as (dialog, _):
            for group in dialog.groups.values():
                self.assertTrue(group.isVisible())
                self.assertEqual(group.details.toPlainText(), '无')
            self.assertEqual(dialog.apply_button.text(), '应用 0 个决定')
            self.assertTrue(dialog.apply_button.isEnabled())

    def test_default_enter_escape_close_direct_accept_and_no_never_apply(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no', 'x'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.apply_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                elif action == 'no': dialog.no_button.click()
                else: dialog.findChild(type(dialog.no_button), 'auditApplyClose').click()
                self.assertFalse(dialog.apply_requested)

    def test_explicit_apply_only_sets_intent_without_file_or_backup_io(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.dialog(root=Path(directory)) as (dialog, owner):
                dialog.apply_button.click()
                self.assertTrue(dialog.apply_requested)
                owner.controller.apply_audit_decisions.assert_not_called()
                owner._submit_background.assert_not_called()
                self.assertFalse(any(Path(directory).iterdir()))

    def test_long_compact_lists_use_available_width_and_expand_complete_readonly_data(self):
        numbers = tuple(range(1, 1400, 3))
        value = AuditApplyPreview(numbers, (), (), 1400-len(numbers), 900, 1400, 1400)
        with self.dialog(value, fixture._report(1400)) as (dialog, _):
            group = dialog.groups['disable']
            self.assertTrue(group.preview.truncated)
            self.assertTrue(group.toggle.isVisible())
            self.assertGreater(group.preview.text().count(','), 3)
            self.assertLessEqual(group.preview.fontMetrics().horizontalAdvance(group.preview.text()), group.preview.contentsRect().width())
            group.toggle.click(); self.app.processEvents()
            self.assertEqual(group.details.toPlainText(), compact_numbers(numbers))
            self.assertTrue(group.details.isReadOnly())
            self.assertFalse(group.details.acceptRichText())
            self.assertEqual(group.details.horizontalScrollBar().maximum(), 0)
            self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)

    def test_every_warning_is_complete_plain_text_and_empty_warning_stays_hidden(self):
        warnings = ('<b>不要当成 HTML</b>', '长警告' * 500, '最后一个警告')
        with self.dialog(report=replace(fixture._report(), warnings=warnings)) as (dialog, _):
            self.assertEqual(dialog.warnings.toPlainText(), '\n'.join(warnings))
            self.assertFalse(dialog.warnings.acceptRichText())
            self.assertTrue(dialog.warnings.isReadOnly())
        with self.dialog(report=replace(fixture._report(), warnings=())) as (dialog, _):
            self.assertFalse(dialog.warnings.isVisible())

    def test_predicted_backup_and_target_paths_are_complete_and_not_claimed_created(self):
        root = Path('原样_<b>路径&_' * 24)
        with self.dialog(root=root) as (dialog, _):
            dialog.details_button.click(); self.app.processEvents()
            text = dialog.details.toPlainText()
            for tail in ('Engine/Volume/settings_master.json', 'Data/AccountAudit/audit-state.json', 'Backups/BeforeAccountAudit'):
                self.assertIn(str(root/tail), text)
            self.assertIn('预计', text); self.assertIn('执行时生成时间戳', text)
            self.assertIn('不会提前创建备份', text); self.assertIn('尝试恢复', text)
            self.assertTrue(dialog.details.isReadOnly())
            self.assertFalse(dialog.details.acceptRichText())
            self.assertEqual(dialog.details.horizontalScrollBar().maximum(), 0)
            self.assertFalse(dialog.findChildren(QLineEdit))

    def test_details_consent_and_number_expansion_are_never_remembered(self):
        with self.dialog() as (dialog, _):
            dialog.details_button.click(); dialog.groups['disable'].toggle.setChecked(True)
            dialog.apply_button.click()
        with self.dialog() as (dialog, _):
            self.assertFalse(dialog.details_button.isChecked())
            self.assertFalse(dialog.apply_requested)
            self.assertTrue(all(not group.toggle.isChecked() for group in dialog.groups.values()))

    def test_theme_root_header_and_fixed_actions_survive_expanded_scrolling(self):
        with self.dialog() as (dialog, owner):
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                owner._modern_theme.set_mode(mode); dialog.details_button.setChecked(True); self.app.processEvents()
                self.assertEqual(dialog.objectName(), 'accountAuditApplyConfirmation')
                self.assertIn('QDialog#accountAuditApplyConfirmation', dialog.styleSheet())
                self.assertIn('#F4C76B' if mode is ThemeMode.DARK else '#C97B06', dialog.styleSheet())
                title = dialog.findChild(QLabel, 'auditApplyTitle')
                self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
                for button in (dialog.no_button, dialog.apply_button):
                    self.assertEqual(button.height(), 40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))
                    self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width()-28)

    def test_gui_cancel_preserves_decisions_and_never_submits(self):
        with self.window() as owner:
            with patch.object(AccountAuditApplyConfirmDialog, 'exec', lambda dialog: dialog.no_button.click()):
                owner._preview_and_apply_account_audit()
            owner._submit_background.assert_not_called()
            owner.controller.account_audit.preview_decisions.assert_called_once_with(owner._account_audit_report, owner.decisions)

    def test_gui_captures_original_report_preview_decisions_and_context(self):
        with self.window() as owner:
            report, value, decisions = owner._account_audit_report, owner.value, owner.decisions
            def confirm(dialog):
                self.assertIs(dialog.preview, value); self.assertIs(dialog.report, report)
                self.assertIn(str(owner.controller.paths.master_settings), dialog.details.toPlainText())
                owner._account_audit_report = None
                owner._account_audit_decision_tuple.return_value = ()
                dialog.apply_button.click()
            with patch.object(AccountAuditApplyConfirmDialog, 'exec', confirm):
                owner._preview_and_apply_account_audit()
            action = owner._submit_background.call_args.args[1]
            context = object(); action(context)
            owner.controller.apply_audit_decisions.assert_called_once_with(report, decisions, context=context)

    def test_original_report_decision_and_preview_error_guards_still_stop(self):
        for case in ('no_report', 'no_decisions', 'preview_failure'):
            with self.subTest(case=case), self.window() as owner:
                if case == 'no_report': owner._account_audit_report = None
                elif case == 'no_decisions': owner._account_audit_decision_tuple.return_value = ()
                else: owner.controller.account_audit.preview_decisions.side_effect = RuntimeError('synthetic preview failure')
                with patch.object(QMessageBox, 'information') as info, patch.object(QMessageBox, 'critical') as error, patch.object(owner, '_confirm_account_audit_apply_dialog') as confirm:
                    owner._preview_and_apply_account_audit()
                confirm.assert_not_called(); owner._submit_background.assert_not_called()
                if case == 'preview_failure': error.assert_called_once()
                else: info.assert_called_once()

    def test_original_dynamic_cancellation_and_background_callbacks_are_unchanged(self):
        with self.window() as owner:
            with patch.object(AccountAuditApplyConfirmDialog, 'exec', lambda dialog: dialog.apply_button.click()):
                owner._preview_and_apply_account_audit()
            spec, _ = owner._submit_background.call_args.args
            self.assertEqual(spec.resource_keys, frozenset({'settings', 'volume', 'collector_process'}))
            self.assertTrue(spec.cancellable and spec.dynamic_cancellation)
            self.assertEqual(spec.close_policy.value, 'CANCEL')
            self.assertEqual(spec.deduplicate_key, 'account_audit_apply')
            self.assertEqual(owner._account_audit_task_id, 'apply-task')
            kwargs = owner._submit_background.call_args.kwargs
            self.assertIs(kwargs['on_success'], owner._account_audit_applied)
            self.assertIs(kwargs['on_removed'], owner._account_audit_apply_removed)
            self.assertEqual(kwargs['generation_key'], 'account_audit_apply')


if __name__ == '__main__': unittest.main()
