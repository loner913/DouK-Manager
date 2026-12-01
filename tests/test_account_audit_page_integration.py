"""Modern audit event, gate and readonly search contracts with the v1.1 presenter."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent
from douk_manager.activity_reasons import GateReason
from douk_manager.core.account_audit import Disposition
from douk_manager.core.search_index import SearchIndex
from douk_manager.gui import MainWindow as LegacyMainWindow
from douk_manager.startup import StartupState
from test_account_audit_page_layout import AuditPageFixture
from test_search_index_readonly import write_master, fingerprints


class AccountAuditPageIntegrationTests(AuditPageFixture):
    def test_counts_separate_current_selection_from_all_pending_and_reset(self):
        self.report()
        self.pending()
        self.choose(0, 1)
        self.assertEqual(self.p.selection_count.text(), '当前选中 2 行')
        self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
        self.assertEqual(self.p.pending_detail.text(), '停用 3 · 恢复 1 · 待复核 8')
        self.w.account_audit_filter.setCurrentIndex(5)
        self.app.processEvents()
        self.assertEqual(self.p.selection_count.text(), '当前选中 0 行')
        self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
        self.assertFalse(self.w.account_audit_apply_button.isEnabled())
        self.assertTrue(self.w.account_audit_clear_button.isEnabled())

    def test_six_filter_chips_bridge_original_filter_once_in_both_directions(self):
        self.report()
        with patch.object(LegacyMainWindow, '_apply_account_audit_filter', autospec=True) as original:
            self.p.filters[1].click()
            original.assert_called_once()
        self.assertEqual(self.w.account_audit_filter.currentData(), 'suggest_disable')
        self.w.account_audit_filter.setCurrentIndex(4)
        self.assertTrue(self.p.filters[4].isChecked())
        self.assertEqual(sum(button.isChecked() for button in self.p.filters), 1)

    def test_master_only_state_and_profile_single_selection_are_retained(self):
        self.choose(0)
        self.assertEqual(self.p.status.text(), '尚未审计')
        self.assertEqual(self.p.reason_title.text(), '主档备注')
        self.assertIn('example.test', self.p.decision_value.text())
        self.assertIn('尚未审计', self.p.evidence.text())
        self.assertTrue(self.w.account_audit_open_home_button.isEnabled())
        self.assertFalse(self.w.account_audit_apply_button.isEnabled())
        self.assertTrue(all(not b.isEnabled() for b in self.w.account_audit_decision_buttons))

    def test_stale_master_keeps_pending_but_never_displays_old_evidence_as_current(self):
        self.report()
        self.pending()
        write_master(self.paths, [dict(mark='NEW SYNTHETIC MASTER', url='https://example.test/new', enable=True)])
        self.w._refresh_account_master()
        self.choose(0)
        self.assertEqual(self.p.status.text(), '审计过期')
        self.assertEqual(self.w.account_audit_details.toPlainText(), 'NEW SYNTHETIC MASTER')
        self.assertEqual(self.p.decision_title.text(), '主页URL')
        self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
        self.assertFalse(self.w.account_audit_apply_button.isEnabled())

    def test_unreadable_master_has_no_old_rows_or_details(self):
        self.report()
        self.pending()
        self.choose(0)
        self.paths.master_settings.write_text('invalid SYNTHETIC json', encoding='utf-8')
        self.w._refresh_account_master()
        self.app.processEvents()
        self.assertEqual(self.w._account_audit_model.rowCount(), 0)
        self.assertFalse(self.p.drawer.isVisible())
        self.assertEqual(self.p.status.text(), '主档不可读')
        self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
        self.assertFalse(self.w.account_audit_apply_button.isEnabled())

    def test_readonly_search_still_clears_filters_and_selection_without_applying(self):
        self.report()
        self.pending()
        self.choose(0)
        matches = SearchIndex(self.paths).search('A7').account_matches
        self.assertTrue(matches)
        def business_inputs():
            return (fingerprints(self.paths.tasks), self.paths.master_settings.read_bytes(),
                    self.paths.master_settings.stat().st_mtime_ns,
                    (self.root / 'Data/app_config.json').read_bytes())
        before = business_inputs()
        with patch.object(self.w.controller, 'audit_accounts', side_effect=AssertionError('no audit')), \
             patch.object(self.w.controller, 'apply_account_audit', side_effect=AssertionError('no apply'), create=True):
            self.w._locate_account_from_command(matches[0])
        self.assertEqual(self.w.account_audit_filter.currentData(), 'all')
        self.assertEqual(self.p.selection_count.text(), '当前选中 0 行')
        self.assertFalse(self.p.drawer.isVisible())
        self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
        self.assertEqual(business_inputs(), before)

    def test_original_event_handlers_call_super_once_and_update_display(self):
        for name, args in (('_start_account_audit_scan', ()), ('_account_audit_progressed', ('progress',)),
                           ('_account_audit_applied', (object(),)), ('_account_audit_failed', ('failure',)),
                           ('_account_audit_cancelled', ()), ('_account_audit_task_removed', ()),
                           ('_account_audit_apply_removed', ()), ('_cancel_account_audit_task', ())):
            with self.subTest(event=name), patch.object(LegacyMainWindow, name, autospec=True, return_value='sentinel') as original, \
                 patch.object(self.p, 'sync') as synced:
                self.assertEqual(getattr(self.w, name)(*args), 'sentinel')
                original.assert_called_once_with(self.w, *args)
                synced.assert_called_once()

    def test_fail_cancel_progress_visibility_and_report_parameters_are_accurate(self):
        report = self.report()
        summary = self.w.account_audit_summary.text()
        self.w.account_audit_native_logs.setChecked(True)
        self.assertEqual(self.w.account_audit_summary.text(), summary)
        self.assertFalse(report.native_log_analysis)
        self.w._account_audit_failed('SYNTHETIC failure')
        self.assertEqual(self.p.status.text(), '失败')
        self.assertIn('SYNTHETIC failure', self.w.account_audit_output.toPlainText())
        self.w._account_audit_cancelled()
        self.assertEqual(self.p.status.text(), '已取消')

    def test_current_selection_and_pending_gate_predicates_remain_original(self):
        self.report()
        self.pending()
        for state, selected, busy, valid in ((StartupState.READY, True, False, True),
                                            (StartupState.READY, False, False, False),
                                            (StartupState.READY, True, True, False),
                                            (StartupState.CLOSING, True, False, False)):
            self.w.controller.startup_state = state
            self.choose(*(0,) if selected else ())
            bindings = {'audit-synthetic': SimpleNamespace(generation_key='account_audit_scan')} if busy else {}
            with patch.object(self.w, '_background_bindings', bindings), \
                 patch.object(self.w, '_activity_busy_reason', return_value=GateReason('busy', 'synthetic')):
                self.w._sync_account_search_gates()
                self.assertEqual(self.w.account_audit_apply_button.isEnabled(), valid)
                self.assertTrue(all(b.isEnabled() == valid for b in self.w.account_audit_decision_buttons))
                self.assertEqual(self.w.account_audit_clear_button.isEnabled(), state is StartupState.READY and not busy)
        self.w.controller.startup_state = StartupState.READY

    def test_scan_only_does_not_add_a_new_profile_gate(self):
        self.report()
        self.choose(0)
        with patch.object(self.w, '_background_bindings', {'audit': SimpleNamespace(generation_key='account_audit_scan')}), \
             patch.object(self.w, '_activity_busy_reason', return_value=GateReason('busy', 'synthetic')):
            self.w._update_profile_button_states()
            self.w._sync_account_search_gates()
            self.assertTrue(self.w.account_audit_open_home_button.isEnabled())
            self.assertFalse(self.w.account_audit_apply_button.isEnabled())

    def test_non_qt_selection_provider_does_not_break_gate_query(self):
        self.report()
        self.pending()
        self.choose(0)
        before = self.p.selection_count.text()
        selection = Mock(selectedRows=Mock(return_value=[object()]))
        with patch.object(self.w.account_audit_table, 'selectionModel', return_value=selection):
            self.w._sync_account_search_gates()
            self.assertTrue(self.w.account_audit_apply_button.isEnabled())
            selection.selectedRows.assert_called_once_with(0)
        self.assertEqual(self.p.selection_count.text(), before)
        self.p.sync()
        self.assertEqual(self.p.detail_number.text(), 'A1')

    def test_destroyed_presenter_ignores_late_display_notification(self):
        self.p.deleteLater()
        QCoreApplication.sendPostedEvents(self.p, QEvent.Type.DeferredDelete)
        self.w._sync_account_audit_page()
