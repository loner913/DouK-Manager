"""Width regressions for download results and rollback history; synthetic UI only."""
from dataclasses import replace
from datetime import datetime
import os
from pathlib import Path
import unittest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHeaderView
from douk_manager.core.download_summary import AccountStatus
from douk_manager.core.engine_update import EngineRollbackPoint, RollbackIntegrity, RollbackOrigin, rollback_can_apply
from douk_manager.core.result_history import AccountHistoryRow, ResultPageSnapshot
from douk_manager.gui import _status_label
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window, settle


def history_rows():
    home = Path(os.environ['DOUK_MANAGER_HOME'])
    return tuple(AccountHistoryRow(home / 'Logs/DownloadTasks' / ('合成来源日志_' + '名称很长_' * 12 + '.log'),
        '合成任务模板_' + '长名称_' * 14 + '.json', datetime(2026, 10, 28, 12, 34, 56),
        123456 + index, state, index % 2 == 0) for index, state in enumerate(AccountStatus))


def rollback_point(integrity, reason=''):
    home = Path(os.environ['DOUK_MANAGER_HOME'])
    return EngineRollbackPoint(home / 'synthetic-rollback' / integrity.value, RollbackOrigin.ROLLBACK,
        '2026-10-28_120000', datetime(2026, 10, 28, 12), '合成更新包.zip', 'a' * 64, 'b' * 64,
        2048, 3, integrity is not RollbackIntegrity.NO_MANIFEST, integrity, reason,
        observed_main_sha256='c' * 64, note='合成保留备注')


class CrossPageTableWidthTests(unittest.TestCase):
    def test_download_compact_columns_fit_full_time_account_and_all_statuses(self):
        with overview_window() as window:
            window.navigate_to_page_label('下载结果')
            settle(window)
            table = window.result_table
            rows = history_rows()
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
                settle(window)
                for width in (2560, 2480, 2560):
                    window.resize(width, 1400)
                    for _ in range(4):
                        QApplication.processEvents()
                    for column in range(4):
                        for row in range(table.rowCount()):
                            text = table.item(row, column).text()
                            self.assertGreaterEqual(table.columnWidth(column) - 8, table.fontMetrics().horizontalAdvance(text))
                self.assertEqual({table.item(row, 2).text() for row in range(table.rowCount())},
                                 {_status_label(state) for state in AccountStatus})

    def test_download_long_fields_share_remaining_width_and_preserve_filter_and_sort(self):
        with overview_window() as window:
            window.resize(2560, 1400)
            QApplication.processEvents()
            self.assertEqual((window.width(), window.height()), (2560, 1400))
            window.navigate_to_page_label('下载结果')
            settle(window)
            table = window.result_table
            rows = history_rows()
            font = table.font().toString()
            row_height = table.verticalHeader().defaultSectionSize()
            table.sortItems(1, Qt.SortOrder.DescendingOrder)
            window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
            settle(window)
            header = table.horizontalHeader()
            self.assertEqual(header.sectionResizeMode(4), QHeaderView.ResizeMode.Fixed)
            self.assertEqual(header.sectionResizeMode(5), QHeaderView.ResizeMode.Stretch)
            self.assertEqual(table.columnWidth(4), 240)
            self.assertGreater(table.columnWidth(5), table.columnWidth(4))
            self.assertGreater(table.columnWidth(4), table.columnWidth(2))
            self.assertEqual(table.item(0, 4).toolTip(), rows[0].task_template)
            self.assertIn(str(rows[0].task_log), table.item(0, 5).toolTip())
            self.assertIn('双击打开来源日志', table.item(0, 5).toolTip())
            self.assertEqual(header.sortIndicatorSection(), 1)
            self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)
            self.assertTrue(table.isSortingEnabled())
            window.result_account_filter.setText(str(rows[2].a_number))
            window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
            settle(window)
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 1).text(), f'A{rows[2].a_number}')
            self.assertEqual(table.font().toString(), font)
            self.assertEqual(table.verticalHeader().defaultSectionSize(), row_height)

    def test_template_width_is_reserved_for_log_through_details_empty_and_refresh(self):
        from tests.test_download_results_selection import selection_window
        from tests.test_download_results_page_layout import events
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            with self.subTest(theme=mode), selection_window(mode) as (window, presenter):
                table = window.result_table
                window.resize(2560, 1400)
                events()
                self.assertEqual((window.width(), window.height()), (2560, 1400))
                font, height = table.font().toString(), table.rowHeight(0)
                short_columns = [table.columnWidth(c) for c in range(4)]
                table.selectRow(0)
                presenter.reopen.setFocus()
                events()
                for width in (2560, 2480, 2560):
                    window.resize(width, 1400)
                    events()
                    self.assertEqual(table.columnWidth(4), 240)
                    self.assertGreater(table.columnWidth(5), table.columnWidth(4) + 200)
                    self.assertEqual([table.columnWidth(c) for c in range(4)], short_columns)
                presenter.close_detail()
                events()
                closed_log_width = table.columnWidth(5)
                presenter.show_detail()
                events()
                self.assertEqual(table.columnWidth(4), 240)
                self.assertLess(table.columnWidth(5), closed_log_width)
                rows = history_rows()
                for snapshot in (ResultPageSnapshot((), (), 0), ResultPageSnapshot((), rows, 0)):
                    window._render_result_snapshot(snapshot)
                    settle(window)
                    self.assertEqual(table.columnWidth(4), 240)
                    self.assertEqual(table.horizontalHeader().sectionResizeMode(4), QHeaderView.ResizeMode.Fixed)
                    self.assertEqual(table.horizontalHeader().sectionResizeMode(5), QHeaderView.ResizeMode.Stretch)
                self.assertEqual(table.item(0, 4).toolTip(), rows[0].task_template)
                self.assertIn(str(rows[0].task_log), table.item(0, 5).toolTip())
                self.assertEqual(table.font().toString(), font)
                self.assertEqual(table.rowHeight(0), height)

    def test_rollback_known_reasons_fit_without_changing_gates_or_note_editing(self):
        with overview_window() as window:
            table = window.engine_rollback_table
            points = tuple(rollback_point(state) for state in RollbackIntegrity)
            font = table.font().toString()
            height = table.verticalHeader().defaultSectionSize()
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                window._render_engine_rollback_points(points)
                QApplication.processEvents()
                for row, point in enumerate(points):
                    text = table.item(row, 6).text()
                    self.assertGreaterEqual(table.columnWidth(6) - 8, table.fontMetrics().horizontalAdvance(text))
                    self.assertIn(text, table.item(row, 6).toolTip())
                    self.assertTrue(table.item(row, 5).flags() & Qt.ItemFlag.ItemIsEditable)
                    self.assertFalse(table.item(row, 6).flags() & Qt.ItemFlag.ItemIsEditable)
                    self.assertEqual(rollback_can_apply(window._engine_rollback_points[row]), rollback_can_apply(point))
                self.assertLessEqual(table.columnWidth(6), 480)
                self.assertEqual(table.font().toString(), font)
                self.assertEqual(table.verticalHeader().defaultSectionSize(), height)

    def test_rollback_extreme_reason_is_bounded_full_tooltip_and_next_refresh_recovers(self):
        with overview_window() as window:
            table = window.engine_rollback_table
            point = rollback_point(RollbackIntegrity.UNREADABLE, '合成长原因：' + '文件读取被拒绝，需要核对来源。' * 50)
            previous = table.blockSignals(True)
            try:
                window._render_engine_rollback_points((point,))
                self.assertTrue(table.signalsBlocked())
                self.assertEqual(table.columnWidth(6), 480)
                self.assertEqual(table.item(0, 6).toolTip(), table.item(0, 6).text())
                self.assertIn(point.reject_reason, table.item(0, 6).toolTip())
                self.assertEqual(table.item(0, 5).text(), point.note)
                window._render_engine_rollback_points((rollback_point(RollbackIntegrity.OK),))
                self.assertEqual(table.columnWidth(6), 180)
                window._render_engine_rollback_points(())
                self.assertEqual(table.rowCount(), 0)
                self.assertEqual(table.columnWidth(6), 180)
            finally:
                table.blockSignals(previous)
