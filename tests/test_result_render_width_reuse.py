"""Functional checks for batch-local text-width reuse; no timing or tracing."""
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt

from douk_manager.core.download_summary import AccountStatus
from douk_manager.core.result_history import ResultPageSnapshot
from douk_manager.gui import _status_label
from tests.test_download_results_page_layout import results_window, events
from tests.test_download_results_presentation import sample_snapshot


def prepare_rows(window, count):
    first = sample_snapshot().rows[0]
    states = tuple(AccountStatus)
    rows = tuple(replace(first, a_number=index + 1, status=states[index % len(states)],
                         completed_with_anomaly=index % 2 == 0)
                 for index in range(count))
    window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
    window.result_render_timer.stop()
    return rows


class ResultRenderWidthReuseTests(unittest.TestCase):
    def test_repeated_short_fields_measure_once_and_keep_original_item_geometry(self):
        with results_window() as (window, presenter):
            rows = prepare_rows(window, 100)
            table = window.result_table
            metrics = table.fontMetrics()
            measured = Mock(wraps=metrics)
            expected = set()
            for row in rows:
                expected.update((row.ended_at.strftime('%Y-%m-%d %H:%M:%S'),
                                 f'A{row.a_number}', _status_label(row.status),
                                 '是' if row.completed_with_anomaly else '否'))
            with patch.object(table, 'fontMetrics', return_value=measured) as get_metrics:
                window._render_result_rows_chunk()
            get_metrics.assert_called_once_with()
            self.assertEqual(measured.horizontalAdvance.call_count, len(expected))
            self.assertLess(measured.horizontalAdvance.call_count, len(rows) * 2)
            self.assertEqual(window._result_render_cursor, 100)
            self.assertFalse(window.result_render_timer.isActive())
            self.assertEqual(table.rowCount(), 100)
            for index in range(table.rowCount()):
                for column in range(4):
                    item = table.item(index, column)
                    self.assertEqual(item.sizeHint().width(), metrics.horizontalAdvance(item.text()) + 24)
                    self.assertEqual(item.textAlignment(), Qt.AlignmentFlag.AlignCenter)
                self.assertEqual(table.item(index, 4).toolTip(), table.item(index, 4).text())
                self.assertEqual(table.item(index, 5).toolTip(), table.item(index, 5).text() + '\n双击打开来源日志')
            table.selectRow(0)
            events()
            self.assertEqual(presenter.selected_detail.account, table.item(0, 1).text())
            self.assertEqual(presenter.selected_detail.source, table.item(0, 5).text())

    def test_next_batch_uses_current_font_and_preserves_timer_continuation(self):
        with results_window() as (window, presenter):
            prepare_rows(window, 201)
            table = window.result_table
            font = table.font()
            original = table.fontMetrics()
            first_measure = Mock(wraps=original)
            with patch.object(table, 'fontMetrics', return_value=first_measure):
                window._render_result_rows_chunk()
            self.assertEqual(window._result_render_cursor, 100)
            self.assertTrue(window.result_render_timer.isActive())
            window.result_render_timer.stop()
            old_time_width = table.item(0, 0).sizeHint().width()
            next_pixels = max(14, font.pixelSize()) + 6
            table.setStyleSheet(table.styleSheet() + f'\nQTableWidget {{ font-size: {next_pixels}px; }}')
            current = table.fontMetrics()
            self.assertGreater(current.horizontalAdvance(table.item(0, 0).text()) + 24, old_time_width)
            second_measure = Mock(wraps=current)
            with patch.object(table, 'fontMetrics', return_value=second_measure) as get_metrics:
                window._render_result_rows_chunk()
            get_metrics.assert_called_once_with()
            self.assertEqual(window._result_render_cursor, 200)
            self.assertTrue(window.result_render_timer.isActive())
            self.assertIn('正在显示 201 条', window.result_note.text())
            for index in range(100, 200):
                for column in range(4):
                    item = table.item(index, column)
                    self.assertEqual(item.sizeHint().width(), current.horizontalAdvance(item.text()) + 24)
            window.result_render_timer.stop()
            window._render_result_rows_chunk()
            self.assertEqual(window._result_render_cursor, 201)
            self.assertFalse(window.result_render_timer.isActive())
            self.assertIn('显示 201 条账号结果', window.result_note.text())
            self.assertEqual(table.rowCount(), 201)
            table.selectRow(200)
            events()
            self.assertEqual(presenter.selected_detail.account, table.item(200, 1).text())



from PySide6.QtWidgets import QHeaderView


class ResultRenderBatchingTests(unittest.TestCase):
    def test_each_batch_suppresses_painting_and_restores_outer_update_state(self):
        with results_window() as (window, _presenter):
            table = window.result_table
            for enabled in (True, False):
                table.setUpdatesEnabled(enabled)
                prepare_rows(window, 101)
                self.assertEqual(table.updatesEnabled(), enabled)
                original = table.setItem
                observed = []

                def insert(*args):
                    observed.append(table.updatesEnabled())
                    return original(*args)

                with patch.object(table, 'setItem', side_effect=insert):
                    window._render_result_rows_chunk()
                self.assertEqual(observed, [False] * 600)
                self.assertEqual(table.updatesEnabled(), enabled)
                self.assertEqual(window._result_render_cursor, 100)
                self.assertTrue(window.result_render_timer.isActive())
                window.result_render_timer.stop()
                window._render_result_rows_chunk()
                self.assertEqual(table.updatesEnabled(), enabled)
                self.assertFalse(window.result_render_timer.isActive())
            table.setUpdatesEnabled(True)

    def test_auto_width_modes_restore_only_when_last_batch_finishes(self):
        with results_window() as (window, _presenter):
            table = window.result_table
            header = table.horizontalHeader()
            modes = tuple(header.sectionResizeMode(c) for c in range(6))
            table.sortItems(1, Qt.SortOrder.DescendingOrder)
            prepare_rows(window, 201)
            self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(4)),
                             (QHeaderView.ResizeMode.Fixed,) * 4)
            self.assertEqual(tuple(header.sectionResizeMode(c) for c in (4, 5)), modes[4:])
            self.assertFalse(table.isSortingEnabled())
            with patch.object(header, 'setSectionResizeMode', wraps=header.setSectionResizeMode) as restore:
                for expected in (100, 200):
                    window._render_result_rows_chunk()
                    window.result_render_timer.stop()
                    self.assertEqual(window._result_render_cursor, expected)
                    restore.assert_not_called()
                window._render_result_rows_chunk()
                self.assertEqual(restore.call_count, 4)
                self.assertEqual(restore.call_args_list,
                                 [((column, modes[column]),) for column in range(4)])
            self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(6)), modes)
            self.assertTrue(table.isSortingEnabled())
            self.assertEqual(header.sortIndicatorSection(), 1)
            self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)
            accounts = [table.item(index, 1).text() for index in range(201)]
            self.assertEqual(accounts, sorted(accounts, reverse=True))
            events()
            for column in range(4):
                for index in range(201):
                    item = table.item(index, column)
                    self.assertGreaterEqual(table.columnWidth(column) - 8,
                                            table.fontMetrics().horizontalAdvance(item.text()))

    def test_replacement_and_empty_snapshot_restore_original_modes_and_sorting(self):
        with results_window() as (window, presenter):
            table = window.result_table
            header = table.horizontalHeader()
            modes = tuple(header.sectionResizeMode(c) for c in range(6))
            table.sortItems(1, Qt.SortOrder.DescendingOrder)
            prepare_rows(window, 301)
            window._render_result_rows_chunk()
            window.result_render_timer.stop()
            newer = replace(sample_snapshot().rows[1], a_number=999)
            window._render_result_snapshot(ResultPageSnapshot((), (newer,), 0))
            window.result_render_timer.stop()
            window._render_result_rows_chunk()
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 1).text(), 'A999')
            self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(6)), modes)
            self.assertTrue(table.isSortingEnabled())
            table.selectRow(0)
            events()
            self.assertEqual(presenter.selected_detail.account, 'A999')
            window._render_result_snapshot(ResultPageSnapshot((), (), 0))
            window.result_render_timer.stop()
            window._render_result_rows_chunk()
            self.assertEqual(table.rowCount(), 0)
            self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(6)), modes)
            self.assertTrue(table.isSortingEnabled())
            self.assertFalse(window.result_render_timer.isActive())
            self.assertIsNone(window._result_column_resize_modes)

    def test_insertion_exception_restores_modes_painting_and_stops_pending_batch(self):
        with results_window() as (window, _presenter):
            table = window.result_table
            header = table.horizontalHeader()
            modes = tuple(header.sectionResizeMode(c) for c in range(6))
            for enabled in (True, False):
                table.setUpdatesEnabled(enabled)
                prepare_rows(window, 101)
                window.result_render_timer.start(0)
                with patch.object(table, 'setItem', side_effect=ValueError('synthetic insertion error')):
                    with self.assertRaisesRegex(ValueError, 'synthetic insertion error'):
                        window._render_result_rows_chunk()
                self.assertEqual(table.updatesEnabled(), enabled)
                self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(6)), modes)
                self.assertTrue(table.isSortingEnabled())
                self.assertFalse(window.result_render_timer.isActive())
                self.assertIsNone(window._result_column_resize_modes)
            table.setUpdatesEnabled(True)

    def test_reset_exception_restores_original_geometry_and_update_state(self):
        with results_window() as (window, _presenter):
            table = window.result_table
            header = table.horizontalHeader()
            modes = tuple(header.sectionResizeMode(c) for c in range(6))
            for enabled in (True, False):
                table.setUpdatesEnabled(enabled)
                with patch.object(table, 'setRowCount', side_effect=ValueError('synthetic reset error')):
                    with self.assertRaisesRegex(ValueError, 'synthetic reset error'):
                        window._render_result_snapshot(sample_snapshot())
                self.assertEqual(table.updatesEnabled(), enabled)
                self.assertEqual(tuple(header.sectionResizeMode(c) for c in range(6)), modes)
                self.assertTrue(table.isSortingEnabled())
                self.assertFalse(window.result_render_timer.isActive())
                self.assertIsNone(window._result_column_resize_modes)
            table.setUpdatesEnabled(True)



import threading
from douk_manager.background import TaskState
from douk_manager.startup import StartupState
from tests.test_overview_local_integration import settle


def apply_filter_timer(window):
    window.result_refresh_timer.stop()
    window.result_refresh_timer.timeout.emit()
    settle(window)
    events()


class ResultFilterSnapshotTests(unittest.TestCase):
    def test_filters_reuse_full_snapshot_without_service_reads_and_keep_detail_epochs(self):
        with results_window() as (window, presenter):
            snapshot=sample_snapshot()
            with patch.object(window.controller,'result_snapshot',return_value=snapshot) as reader:
                window.refresh_results();settle(window);events()
                self.assertIs(window._result_filter_snapshot,snapshot)
                self.assertEqual(reader.call_count,1)
                window.result_table.selectRow(0);events()
                old_epoch=presenter.render_epoch
                window.result_status_filter.setCurrentIndex(window.result_status_filter.findData(snapshot.rows[1].status.value))
                self.assertIsNone(presenter.selected_detail)
                self.assertFalse(presenter.source_button.isEnabled())
                self.assertEqual(window.result_refresh_timer.interval(),150)
                apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),1)
                self.assertEqual(window.result_table.item(0,4).text(),'two.json')
                self.assertGreater(presenter.render_epoch,old_epoch)
                window.result_status_filter.setCurrentIndex(0);apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),2)
                window.result_account_filter.setText('A999');apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),0)
                window.result_account_filter.clear()
                window.result_task_filter.setText('one');apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),1)
                self.assertEqual(window.result_table.item(0,4).text(),'one.json')
                window.result_task_filter.clear();apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),2)
                self.assertEqual(reader.call_count,1)
                window.result_table.selectRow(1);events()
                self.assertEqual(presenter.selected_detail.source,window.result_table.item(1,5).text())

    def test_manual_refresh_and_page_entry_read_new_snapshot(self):
        with results_window() as (window,_presenter):
            first=sample_snapshot()
            second=ResultPageSnapshot((),(replace(first.rows[0],a_number=999,task_template='new.json'),),0)
            third=ResultPageSnapshot((),(replace(first.rows[0],a_number=998,task_template='later.json'),),0)
            with patch.object(window.controller,'result_snapshot',side_effect=(first,second,third)) as reader:
                window.refresh_results();settle(window);events()
                window.result_account_filter.setText('999');apply_filter_timer(window)
                self.assertEqual(window.result_table.rowCount(),0)
                self.assertEqual(reader.call_count,1)
                window.result_refresh_button.click();settle(window);events()
                self.assertEqual(reader.call_count,2)
                self.assertEqual(window.result_table.item(0,1).text(),'A999')
                self.assertIs(window._result_filter_snapshot,second)
                window.result_account_filter.clear()
                window.navigate_to_page_label('账号采集')
                window.navigate_to_page_label('下载结果')
                settle(window);events()
                self.assertEqual(reader.call_count,3)
                self.assertEqual(window.result_table.item(0,1).text(),'A998')
                self.assertFalse(window.result_refresh_timer.isActive())
                self.assertIs(window._result_filter_snapshot,third)

    def test_empty_success_is_reusable_but_rejected_read_invalidates_previous(self):
        with results_window() as (window,presenter):
            empty=ResultPageSnapshot((),(),0)
            with patch.object(window.controller,'result_snapshot',return_value=empty) as reader:
                window.refresh_results();settle(window);events()
                window.result_account_filter.setText('7');apply_filter_timer(window)
                self.assertEqual(reader.call_count,1)
                self.assertIs(window._result_filter_snapshot,empty)
                self.assertEqual(window.result_table.rowCount(),0)
            with patch.object(window,'_submit_coalesced_background',return_value=None) as submit:
                window.refresh_results()
                self.assertIsNone(window._result_filter_snapshot)
                self.assertIsNone(presenter.selected_detail)
                window.result_account_filter.clear();apply_filter_timer(window)
                self.assertEqual(submit.call_count,2)
                self.assertIsNone(window._result_filter_snapshot)

    def test_failed_and_cancelled_read_cannot_keep_previous_filter_snapshot(self):
        for outcome in ('failure','cancel'):
            with self.subTest(outcome=outcome),results_window() as (window,presenter):
                window._render_result_snapshot(sample_snapshot());events()
                self.assertIsNotNone(window._result_filter_snapshot)
                entered=threading.Event();release=threading.Event()
                def reader(*,limit,context):
                    entered.set()
                    if not release.wait(5):raise AssertionError('synthetic release timeout')
                    if outcome=='failure':raise ValueError('synthetic result read failure')
                    context.raise_if_cancelled()
                    return sample_snapshot()
                try:
                    with patch.object(window.controller,'result_snapshot',side_effect=reader):
                        window.refresh_results()
                        self.assertIsNone(window._result_filter_snapshot)
                        self.assertTrue(entered.wait(2))
                        if outcome=='cancel':
                            task_id=next(k for k,b in window._background_bindings.items() if b.generation_key=='result_page_snapshot')
                            self.assertTrue(window.coordinator.request_cancel(task_id))
                        release.set();settle(window);events()
                    self.assertIsNone(window._result_filter_snapshot)
                    self.assertIsNone(presenter.selected_detail)
                    with patch.object(window,'_submit_coalesced_background',return_value=None) as submit:
                        window.result_task_filter.setText('one');apply_filter_timer(window)
                        submit.assert_called_once()
                finally:release.set()

    def test_late_older_read_never_replaces_latest_filter_snapshot(self):
        entered=threading.Event();release=threading.Event()
        with results_window() as (window,_presenter):
            first=sample_snapshot()
            latest=ResultPageSnapshot((),(replace(first.rows[0],a_number=999),),0)
            calls=[]
            def reader(*,limit,context):
                calls.append(limit)
                if len(calls)==1:
                    entered.set()
                    if not release.wait(5):raise AssertionError('synthetic release timeout')
                    return first
                return latest
            try:
                with patch.object(window.controller,'result_snapshot',side_effect=reader):
                    window.refresh_results();self.assertTrue(entered.wait(2))
                    task_id,binding=next((k,b) for k,b in window._background_bindings.items() if b.generation_key=='result_page_snapshot')
                    old_generation=binding.generation
                    window.refresh_results()
                    window._on_background_task_settled(task_id,old_generation,TaskState.SUCCEEDED,first)
                    self.assertIsNone(window._result_filter_snapshot)
                    release.set();settle(window);events()
                self.assertEqual(calls,[500,500])
                self.assertIs(window._result_filter_snapshot,latest)
                self.assertEqual(window.result_table.item(0,1).text(),'A999')
            finally:release.set()

    def test_hidden_and_non_ready_filter_timer_cannot_render_or_read(self):
        with results_window() as (window,_presenter):
            window._render_result_snapshot(sample_snapshot());events()
            with patch.object(window,'_render_result_snapshot') as render,patch.object(window,'refresh_results') as reader:
                for state in (StartupState.SAFETY_CHECKING,StartupState.DEGRADED_READ_ONLY,StartupState.CLOSING):
                    window.controller.startup_state=state
                    window.result_refresh_timer.timeout.emit()
                    render.assert_not_called();reader.assert_not_called()
                window.controller.startup_state=StartupState.READY
                window.hide();window.result_refresh_timer.timeout.emit()
                render.assert_not_called();reader.assert_not_called()
                window.show()



from datetime import datetime


class ResultFilterReadTimeTests(unittest.TestCase):
    def test_filter_keeps_read_time_until_next_actual_refresh(self):
        with results_window() as (window,_presenter):
            snapshot=sample_snapshot()
            with patch.object(window.controller,'result_snapshot',return_value=snapshot) as reader:
                window.refresh_results();settle(window);events()
                previous=datetime(2026,1,2,3,4,5)
                window._result_snapshot_read_at=previous
                window.result_account_filter.setText('A7');apply_filter_timer(window)
                self.assertIs(window._result_filter_snapshot,snapshot)
                self.assertEqual(window.result_last_refresh.text(),'最近刷新：2026-01-02 03:04:05')
                self.assertEqual(reader.call_count,1)
                window.result_refresh_button.click();settle(window);events()
                self.assertEqual(reader.call_count,2)
                self.assertGreater(window._result_snapshot_read_at,previous)
                self.assertEqual(window.result_last_refresh.text(),
                                 '最近刷新：'+window._result_snapshot_read_at.strftime('%Y-%m-%d %H:%M:%S'))
