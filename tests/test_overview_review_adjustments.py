"""Functional coverage for the two approved review corrections."""
import unittest
from PySide6.QtCore import QSize
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication
from douk_manager.core.download_summary import AccountStatus
from douk_manager.gui import DashboardAccountRow, _dashboard_status_label
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window, settle


class OverviewReviewAdjustmentTests(unittest.TestCase):
    def test_theme_button_matches28px_status_and_theme_toggle_dispatch_once(self):
        with overview_window() as window:
            header = window.modern_header
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                QApplication.processEvents()
                self.assertEqual(header.theme_button.size(), QSize(28, 28))
                self.assertEqual(header.theme_button.height(), header.status_summary.height())
                self.assertFalse(header.theme_button.icon().isNull())
                status = header.status_summary.text()
                changed = QSignalSpy(window._modern_theme.theme_changed)
                header.theme_button.click()
                QApplication.processEvents()
                self.assertEqual(changed.count(), 1)
                self.assertEqual(header.status_summary.text(), status)
                self.assertEqual(header.theme_button.size(), QSize(28, 28))

    def test_both_status_columns_fit_all_known_status_text_and_keep_evidence_flexible(self):
        with overview_window() as window:
            window.modern_overview._local_open_status('error')
            settle(window)
            states = (*AccountStatus, 'pre_start_error', 'not_started')
            rows = tuple(DashboardAccountRow(i, state, False) for i, state in enumerate(states, 1))
            evidence = 'DownloadTask_合成状态列完整显示.log'
            window._dashboard_account_model.set_rows(rows, evidence_source=evidence)
            window.dashboard_account_scope.setCurrentIndex(window.dashboard_account_scope.findData('all'))
            window.dashboard_account_search.clear()
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                QApplication.processEvents()
                fonts = (window.dashboard_account_table.font().toString(), window.dashboard_distribution.font().toString())
                window._apply_dashboard_account_filter()
                QApplication.processEvents()
                for table, column in ((window.dashboard_account_table, 1), (window.dashboard_distribution, 0)):
                    longest = max(table.fontMetrics().horizontalAdvance(_dashboard_status_label(state)) for state in states)
                    self.assertGreaterEqual(table.columnWidth(column) - 8, longest)
                    self.assertTrue(table.horizontalHeader().stretchLastSection())
                table = window.dashboard_account_table
                self.assertGreater(table.columnWidth(3), table.columnWidth(1))
                self.assertEqual(table.height(), 230)
                self.assertEqual(table.verticalHeader().defaultSectionSize(), 24)
                self.assertEqual((table.font().toString(), window.dashboard_distribution.font().toString()), fonts)
                model = window._dashboard_account_model
                self.assertEqual(model.visible_count, len(states))
                self.assertEqual([model.index(i, 1).data() for i in range(len(states))],
                                 [_dashboard_status_label(state) for state in states])
                self.assertEqual(model.index(0, 3).data(), evidence)

    def test_theme_button_remains_square_after_full_window_resize_and_layout(self):
        with overview_window() as window:
            header = window.modern_header
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                for width in (2560, 2480, 2560):
                    window.resize(width, 1400)
                    for _ in range(4):
                        QApplication.processEvents()
                    self.assertEqual(window.size(), QSize(width, 1400))
                    self.assertEqual(header.theme_button.size(), QSize(28, 28))
                    self.assertEqual(header.theme_button.height(), header.status_summary.height())
