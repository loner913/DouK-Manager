from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, date
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from douk_manager.config import AppConfig
from douk_manager.core.download_summary import AccountStatus
from douk_manager.startup import StartupState
from douk_manager.ui.pages.completed_data import read_completed
from douk_manager.ui.shell.main_window import ModernMainWindow
from tests.completed_overview_helpers import write_task


def settle(window):
    app = QApplication.instance()
    for i in range(500):
        app.processEvents()
        time.sleep(.003)
        if i > 5 and not window._background_bindings:
            return
    raise AssertionError("background did not settle")


@contextmanager
def overview_window(*, populate=True):
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        logs = home / "Logs/DownloadTasks"
        if populate:
            write_task(logs, "local", datetime.now().replace(microsecond=0), count=30, errors=3, anomalies=2)
        config = AppConfig(engine_exe=str(home / "Engine/main.exe"), video_root=str(home / "Video"),
                           index_root=str(home / "Index"), old_screenshot_dir=str(home / "Screenshots"))
        with patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(home), "DOUK_MANAGER_UI_STATE_PATH": str(home / "ui.ini"),
                                    "DOUK_MANAGER_PREVIEW_MOCK_DATA": "0", "DOUK_MANAGER_PREVIEW_LOG_DATA": "0"}), patch.object(AppConfig, "load", return_value=config):
            window = ModernMainWindow()
            window.resize(2560, 1400)
            window.show()
            try:
                window.controller.startup_state = StartupState.READY
                window.modern_overview.request_real_dashboard_refresh()
                settle(window)
                assert window._modern_shell_install_error is None, window._modern_shell_install_error
                yield window
            finally:
                settle(window)
                window.close()
                for handler in list(window.controller.logger.handlers):
                    window.controller.logger.removeHandler(handler)
                    handler.close()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


class OverviewLocalIntegrationTests(unittest.TestCase):
    def test_legend_loads_same_fingerprint_and_clears_old_A_search(self):
        with overview_window() as window:
            page = window.modern_overview
            original = page._completed
            window.dashboard_account_search.setText("999")
            page._local_open_status("error")
            settle(window)
            self.assertEqual(window._dashboard_snapshot.fingerprint, original.fingerprint)
            self.assertEqual(window.dashboard_account_scope.currentData(), "status:error")
            self.assertEqual(window.dashboard_account_search.text(), "")
            self.assertEqual(window._dashboard_account_model.visible_count, 3)
            window.dashboard_account_search.setText("1")
            window.dashboard_clear_status_filter.click()
            self.assertEqual(window.dashboard_account_scope.currentData(), "all")
            self.assertEqual(window.dashboard_account_search.text(), "1")
            self.assertFalse(window.dashboard_clear_status_filter.isEnabled())
            window.navigate_to_page_label("总览")
            self.assertEqual(page._completed.fingerprint, original.fingerprint)
            self.assertEqual(page.composition_legend.total_value.text(), "30 次")

    def test_old_callback_after_switch_is_ignored(self):
        with overview_window() as window:
            page = window.modern_overview
            old = page._completed
            page._completed = replace(old, fingerprint=replace(old.fingerprint, size=old.fingerprint.size + 1))
            before = window._dashboard_snapshot
            page._local_show_filtered_detail(old, "error")
            self.assertIs(window._dashboard_snapshot, before)

    def test_changed_log_uses_original_recheck_and_keeps_overview(self):
        with overview_window() as window:
            page = window.modern_overview
            snapshot = page._completed
            snapshot.task_log.write_text(snapshot.task_log.read_text(encoding="utf-8") + "\nchanged\n", encoding="utf-8")
            page._local_open_status("error")
            settle(window)
            self.assertIn("日志已变化或不可用", page.subtitle.text())
            self.assertEqual(page._completed.fingerprint, snapshot.fingerprint)
            self.assertIsNone(window._dashboard_snapshot)

    def test_incomplete_and_closing_have_no_detail_submission(self):
        with overview_window() as window:
            page = window.modern_overview
            snapshot = page._completed
            with patch.object(window, "_submit_coalesced_background") as submit:
                page._completed = replace(snapshot, details_complete=False)
                page._local_open_status("error")
                page._completed = snapshot
                window.controller.startup_state = StartupState.CLOSING
                page._local_open_status("error")
                page._local_show_filtered_detail(snapshot, "error")
                submit.assert_not_called()

    def test_help_does_not_replace_metric_math_or_watch_source(self):
        with overview_window() as window:
            page = window.modern_overview
            self.assertEqual(page.metrics["complete"].value_label.text(), "3")
            self.assertEqual(page.metrics["anomaly"].value_label.text(), "—")
            self.assertEqual(page.metrics["not_started"].note_label.text(), "当前观察名单")
            with patch.object(page, "_watchlist_due_count", return_value=7):
                page._apply_completed(read_completed(window.controller.result_dashboard, date.today()))
            self.assertEqual(page.metrics["not_started"].value_label.text(), "7")
            self.assertEqual(page.metrics["not_started"].note_label.text(), "当前观察名单")
