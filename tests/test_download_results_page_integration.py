from dataclasses import replace
from unittest.mock import patch
import unittest
from PySide6.QtCore import Qt
from douk_manager.core.result_history import ResultPageSnapshot
from douk_manager.startup import StartupState
from douk_manager.ui.pages.download_results_page import notify_result_details
from tests.test_download_results_page_layout import results_window, render, events
from tests.test_overview_local_integration import settle
from tests.test_download_results_presentation import sample_snapshot


class DownloadResultsPageIntegrationTests(unittest.TestCase):
    def test_sorting_each_column_keeps_detail_attached_to_selected_table_item(self):
        with results_window() as (window, presenter):
            render(window)
            for column in range(6):
                for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
                    window.result_table.sortItems(column, order)
                    window.result_table.selectRow(0)
                    events()
                    self.assertEqual(presenter.selected_detail.source, window.result_table.item(0, 5).text())
                    self.assertEqual(presenter.selected_detail.template, window.result_table.item(0, 4).text())
                    self.assertEqual(presenter.selected_detail.status, window.result_table.item(0, 2).text())

    def test_same_account_different_task_has_distinct_complete_evidence(self):
        with results_window() as (window, presenter):
            render(window)
            found = {}
            for index in range(2):
                window.result_table.selectRow(index)
                events()
                value = presenter.selected_detail
                found[value.template] = value.exit_code
                self.assertEqual(value.account, 'A7')
            self.assertEqual(found, {'one.json': 0, 'two.json': 1})

    def test_new_snapshot_replaces_unfinished_large_render_without_old_detail(self):
        with results_window() as (window, presenter):
            snapshot = sample_snapshot()
            rows = tuple(replace(snapshot.rows[0], a_number=index) for index in range(1, 351))
            window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
            window.result_render_timer.stop()
            window._render_result_rows_chunk()
            newer = replace(snapshot.rows[1], a_number=999)
            window._render_result_snapshot(ResultPageSnapshot((), (newer,), 0))
            events()
            self.assertEqual(window.result_table.rowCount(), 1)
            window.result_table.selectRow(0)
            events()
            self.assertEqual(presenter.selected_detail.account, 'A999')
            self.assertIsNone(presenter.selected_detail.complete)

    def test_filter_invalidates_selection_immediately_and_keeps_original_debounce(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            window.result_account_filter.setText('999')
            self.assertIsNone(presenter.selected_detail)
            self.assertFalse(window.result_open_home_button.isEnabled())
            self.assertFalse(presenter.source_button.isEnabled())
            self.assertEqual(window.result_refresh_timer.interval(), 150)
            window.result_refresh_timer.stop()

    def test_stale_removed_callback_cannot_finish_newer_loading(self):
        with results_window() as (window, presenter):
            first = notify_result_details(window, 'invalidate')
            second = notify_result_details(window, 'invalidate')
            notify_result_details(window, 'removed', first)
            self.assertTrue(presenter.loading)
            notify_result_details(window, 'removed', second)
            self.assertFalse(presenter.loading)
            self.assertIn('未取得新结果', presenter.refresh_notice.text())

    def test_removed_after_success_waits_for_chunk_completion(self):
        with results_window() as (window, presenter):
            token = notify_result_details(window, 'invalidate')
            window._render_result_snapshot(sample_snapshot())
            window.result_render_timer.stop()
            notify_result_details(window, 'removed', token)
            self.assertTrue(presenter.loading)
            window._render_result_rows_chunk()
            self.assertFalse(presenter.loading)
            self.assertTrue(presenter.refresh_notice.isHidden())

    def test_rejected_refresh_clears_loading_without_changing_task_protocol(self):
        with results_window() as (window, presenter):
            render(window)
            with patch.object(window, '_submit_coalesced_background', return_value=None) as submit:
                window.refresh_results()
                spec = submit.call_args.args[0]
                self.assertEqual(spec.task_type, 'result_page_snapshot')
                self.assertEqual(spec.resource_keys, frozenset({'result_logs'}))
                self.assertTrue(spec.cancellable)
                self.assertIsNone(submit.call_args.kwargs.get('on_failure'))
            self.assertFalse(presenter.loading)
            self.assertIsNone(presenter.selected_detail)
            self.assertTrue(presenter.refresh_notice.isVisible())

    def test_explicit_source_action_reuses_original_column_five_handler(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            with patch.object(window, '_open_result_log') as original:
                presenter.source_button.click()
                original.assert_called_once_with(0, 5)
            window.result_table.clearSelection()
            with patch.object(window, '_open_result_log') as original:
                presenter.open_source()
                original.assert_not_called()

    def test_original_homepage_gate_and_current_master_explanation_are_preserved(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            self.assertTrue(window.result_open_home_button.isEnabled())
            self.assertIn('当前正式主档', presenter.hint.text())
            window.controller.startup_state = StartupState.SAFETY_CHECKING
            window._update_profile_button_states()
            self.assertFalse(window.result_open_home_button.isEnabled())
            window.controller.startup_state = StartupState.READY

    def test_empty_snapshot_and_missing_parent_do_not_invent_evidence(self):
        with results_window() as (window, presenter):
            render(window, ResultPageSnapshot((), (), 0))
            self.assertEqual(window.result_table.rowCount(), 0)
            self.assertIsNone(presenter.selected_detail)
            row = sample_snapshot().rows[0]
            render(window, ResultPageSnapshot((), (row,), 0))
            window.result_table.selectRow(0)
            events()
            self.assertEqual(presenter.evidence.text(), '完整性：未知\n可靠性：未知\n退出码：未知')

    def test_return_to_page_keeps_original_refresh_and_invalidates_old_detail(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            with patch.object(window.controller, 'result_snapshot', return_value=sample_snapshot()) as reader:
                window.navigate_to_page_label('账号采集')
                window.navigate_to_page_label('下载结果')
                settle(window)
                events()
                reader.assert_called_once()
                self.assertIsNone(presenter.selected_detail)
                self.assertFalse(presenter.source_button.isEnabled())
                window.result_table.selectRow(0)
                events()
                self.assertIsNotNone(presenter.selected_detail)

    def test_coalesced_pending_rejection_finishes_loading_via_original_removal(self):
        import threading
        release = threading.Event()
        with results_window() as (window, presenter):
            render(window)
            def reader(*, limit, context):
                release.wait(5)
                return sample_snapshot()
            try:
                with patch.object(window.controller, 'result_snapshot', side_effect=reader):
                    window.refresh_results()
                    window.refresh_results()
                    self.assertIn('result_page_snapshot', window._background_pending)
                    with patch('douk_manager.gui.MainWindow._submit_background', return_value=None):
                        release.set()
                        settle(window)
                        events()
                self.assertFalse(presenter.loading)
                self.assertIsNone(presenter.selected_detail)
                self.assertFalse(presenter.source_button.isEnabled())
                self.assertIn('未取得新结果', presenter.refresh_notice.text())
            finally:
                release.set()
