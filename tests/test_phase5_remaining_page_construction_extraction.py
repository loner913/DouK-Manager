from __future__ import annotations

from contextlib import ExitStack
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

import douk_manager.gui as gui
from tests.test_overview_local_integration import overview_window


PAGES = {
    'overview': ('总览', 'build_legacy_overview_page', ('startup_copy_button', 'startup_log_button', 'startup_recheck_button'), '_copy_startup_error', 'startup_copy_button', {}),
    'task': ('账号任务', 'build_account_task_page', ('task_quick_name_button', 'master_preview_button', 'master_persist_button'), '_preview_master_earliest', 'master_preview_button', {}),
    'account_audit': ('账号审计', 'build_account_audit_page', ('account_audit_table', 'account_audit_search', 'account_audit_refresh_button'), '_open_account_audit_profile', 'account_audit_open_home_button', {'account_model_factory': 'AccountAuditTableModel'}),
    'queue': ('下载队列', 'build_queue_page', ('task_list', 'queue_pause_button', 'queue_cancel_button'), '_toggle_queue_pause', 'queue_pause_button', {'task_list_factory': 'TaskTemplateList'}),
    'watchlist': ('观察名单', 'build_watchlist_page', ('watchlist_table', 'watchlist_review_button', 'watchlist_refresh_button'), '_review_watchlist', 'watchlist_review_button', {'watchlist_model_factory': 'WatchlistTableModel'}),
    'settings': ('路径与安全设置', 'build_settings_page', ('path_save_button', 'settings_save_button', 'engine_rollback_table'), '_save_paths', 'path_save_button', {'rollback_table_factory': 'EngineRollbackTable'}),
    'result': ('下载结果', 'build_download_results_page', ('result_table', 'result_account_filter', 'result_open_home_button'), '_open_result_profile', 'result_open_home_button', {'status_label_factory': '_status_label'}),
    'result_dashboard': ('结果看板', 'build_result_dashboard_page', ('dashboard_account_table', 'log_stats_output', 'dashboard_open_home_button'), '_open_dashboard_profile', 'dashboard_open_home_button', {'account_model_factory': 'DashboardAccountTableModel', 'log_output_factory': 'LogStatsOutput', 'status_label_factory': '_dashboard_status_label'}),
}
CONSTRUCTION_ORDER = (
    'build_legacy_overview_page', 'build_account_task_page', 'build_account_audit_page',
    'build_batch_generation_page', 'build_queue_page', 'build_collector_page',
    'build_watchlist_page', 'build_post_page', 'build_settings_page',
    'build_download_results_page', 'build_result_dashboard_page',
)


class RemainingPageConstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _identity(self, key):
        label, builder, fields, _handler, _button, factories = PAGES[key]
        order = []
        captured = []
        def observe(name, original):
            def construct(owner, **kwargs):
                order.append(name)
                page = original(owner, **kwargs)
                if name == builder:
                    captured.append((owner, page, {field: getattr(owner, field) for field in fields}, kwargs))
                return page
            return construct
        with ExitStack() as stack:
            for name in CONSTRUCTION_ORDER:
                stack.enter_context(patch.object(gui, name, side_effect=observe(name, getattr(gui, name))))
            with overview_window(populate=False) as window:
                for timer in window.findChildren(QTimer):timer.stop()
                self.assertEqual(tuple(order), CONSTRUCTION_ORDER)
                self.assertEqual(len(captured), 1)
                owner, page, controls, kwargs = captured[0]
                self.assertIs(owner, window)
                self.assertTrue(isValid(page))
                self.assertEqual(set(kwargs), set(factories))
                for argument, original_name in factories.items():
                    self.assertIs(kwargs[argument], getattr(gui, original_name))
                if key != 'overview':
                    wrapper = window.modern_feature_pages[window._PAGE_SLUGS[label]]
                    self.assertIsNone(wrapper.layout_reflow_error)
                    self.assertIs(wrapper.legacy_page, page)
                for field, control in controls.items():
                    self.assertTrue(isValid(control), field)
                    self.assertIs(getattr(window, field), control)
                    if key != 'overview':self.assertTrue(page.isAncestorOf(control), field)
                self.assertEqual(len({id(control) for control in controls.values()}), len(fields))

    def _signals(self, key):
        _label, _builder, _fields, handler, button, _factories = PAGES[key]
        calls = []
        def record(owner, *_args, **_kwargs):
            calls.append(owner)
        with patch.object(gui.MainWindow, handler, record):
            with overview_window(populate=False) as window:
                for timer in window.findChildren(QTimer):timer.stop()
                calls.clear()
                # Exercise the original Qt connection with business handling replaced.
                getattr(window, button).clicked.emit()
                self.assertEqual(calls, [window])

    def test_overview_original_controls_and_creation_order(self):self._identity('overview')
    def test_overview_original_signal_and_factory_bindings(self):self._signals('overview')
    def test_task_original_controls_and_creation_order(self):self._identity('task')
    def test_task_original_signal_and_factory_bindings(self):self._signals('task')
    def test_account_audit_original_controls_and_creation_order(self):self._identity('account_audit')
    def test_account_audit_original_signal_and_factory_bindings(self):self._signals('account_audit')
    def test_queue_original_controls_and_creation_order(self):self._identity('queue')
    def test_queue_original_signal_and_factory_bindings(self):self._signals('queue')
    def test_watchlist_original_controls_and_creation_order(self):self._identity('watchlist')
    def test_watchlist_original_signal_and_factory_bindings(self):self._signals('watchlist')
    def test_settings_original_controls_and_creation_order(self):self._identity('settings')
    def test_settings_original_signal_and_factory_bindings(self):self._signals('settings')
    def test_result_original_controls_and_creation_order(self):self._identity('result')
    def test_result_original_signal_and_factory_bindings(self):self._signals('result')
    def test_result_dashboard_original_controls_and_creation_order(self):self._identity('result_dashboard')
    def test_result_dashboard_original_signal_and_factory_bindings(self):self._signals('result_dashboard')
