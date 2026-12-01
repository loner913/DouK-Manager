from __future__ import annotations

import inspect
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from douk_manager import app as app_module
from douk_manager.config import AppConfig
from douk_manager.background import TaskFailure, TaskRejectedError, TaskState
from douk_manager.core.engine import ProcessProbe, ProcessProbeState
from douk_manager.gui import MainWindow
from douk_manager.startup import StartupSafetyResult, StartupStage, StartupState


def make_health() -> dict[str, object]:
    return {
        "engine_exe": True,
        "volume": True,
        "master_settings": True,
        "active_settings": True,
        "database": True,
        "video_root": True,
        "index_root": True,
        "collector_running": False,
        "engine_running": False,
        "engine_mode": "",
        "master_positions": 4,
        "master_valid_urls": 4,
    }


def make_result(
    generation: int,
    *,
    success: bool = True,
    state: StartupState = StartupState.READY,
    summary: str = "启动安全检查通过。",
    details: str = "synthetic startup result",
) -> StartupSafetyResult:
    return StartupSafetyResult(
        generation=generation,
        success=success,
        state=state,
        stage=StartupStage.SNAPSHOT,
        summary=summary,
        details=details,
        health=make_health(),
        startup_backup=Path("synthetic-backup.json") if success else None,
    )


class StartupGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, root: Path) -> MainWindow:
        (root / "Data").mkdir(parents=True, exist_ok=True)
        AppConfig(
            engine_exe=str(root / "Engine" / "main.exe"),
            video_root=str(root / "Video"),
            index_root=str(root / "Index"),
            old_screenshot_dir=str(root / "Old"),
            collector_token="SYNTHETIC_ONLY",
        ).save(root / "Data" / "app_config.json")
        self._home_patch = patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(root)})
        self._home_patch.start()
        window = MainWindow()
        window.show()
        self.app.processEvents()
        return window

    def _dispose_window(self, window: MainWindow) -> None:
        window.controller.begin_closing()
        window.hide()
        window.deleteLater()
        self.app.processEvents()
        logger = getattr(window.controller, "logger", None)
        if logger is not None:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()
        self._home_patch.stop()

    def _run_until(self, condition, *, timeout_ms: int = 3000) -> None:
        if condition():
            return
        loop = QEventLoop()
        timed_out: list[bool] = []
        poll = QTimer()
        poll.setInterval(1)

        def check() -> None:
            if condition():
                poll.stop()
                loop.quit()

        def timeout() -> None:
            timed_out.append(True)
            loop.quit()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(timeout)
        poll.timeout.connect(check)
        poll.start()
        timer.start(timeout_ms)
        loop.exec()
        poll.stop()
        timer.stop()
        self.assertFalse(timed_out, "bounded GUI event loop timed out")
        self.assertTrue(condition())

    def test_constructor_is_show_first_and_app_schedules_startup_after_show(self) -> None:
        constructor_source = inspect.getsource(MainWindow.__init__)
        app_source = inspect.getsource(app_module.main)

        self.assertNotIn("try_startup_backup", constructor_source)
        self.assertNotIn("refresh_all", constructor_source)
        self.assertLess(app_source.index("window.show()"), app_source.index("QTimer.singleShot"))
        self.assertIn("window.begin_startup_check", app_source)

    def test_real_offscreen_window_stays_responsive_while_safety_action_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entered = threading.Event()
            release = threading.Event()
            heartbeat = [0]
            service = Mock()

            def blocked_run(generation: int, _token: object) -> StartupSafetyResult:
                entered.set()
                if not release.wait(2.0):
                    raise RuntimeError("test release event timed out")
                return make_result(generation)

            service.run.side_effect = blocked_run
            with patch("douk_manager.gui.StartupSafetyService", return_value=service):
                window = self._window(root)
                heartbeat_timer = QTimer()
                heartbeat_timer.setInterval(1)
                heartbeat_timer.timeout.connect(lambda: heartbeat.__setitem__(0, heartbeat[0] + 1))
                heartbeat_timer.start()
                QTimer.singleShot(0, window.begin_startup_check)

                self._run_until(lambda: entered.is_set() and heartbeat[0] >= 5)
                window.tabs.setCurrentIndex(1)
                self.assertEqual(window.tabs.currentIndex(), 1)
                self.assertTrue(window.coordinator.has_active_tasks())
                release.set()
                self._run_until(
                    lambda: window.controller.startup_state is StartupState.READY
                    and not window.coordinator.has_active_tasks()
                )
                heartbeat_timer.stop()
                self.assertGreaterEqual(heartbeat[0], 5)
                self._dispose_window(window)

    def test_ready_result_renders_snapshot_and_enables_normal_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(1))

            window.apply_startup_result(make_result(1))

            self.assertIs(window.controller.startup_state, StartupState.READY)
            self.assertEqual(window.startup_state_label.text(), "READY")
            self.assertEqual(window.status_labels["volume"].text(), "正常")
            self.assertIn("有效URL 4", window.account_summary.text())
            self.assertTrue(any(widget.isEnabled() for widget in window._dangerous_widgets))
            self._dispose_window(window)

    def test_missing_startup_counts_render_unknown_without_changing_ready_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(1))
            result = make_result(1)
            result.health.pop("master_positions")
            result.health.pop("master_valid_urls")
            result.health["master_error"] = "synthetic read failure"

            window.apply_startup_result(result)

            self.assertEqual(window.account_summary.text(), "位置 未知；有效URL 未知")
            self.assertIs(window.controller.startup_state, StartupState.READY)
            self.assertTrue(any(widget.isEnabled() for widget in window._dangerous_widgets))
            self._dispose_window(window)

    def test_health_counts_distinguish_zero_and_invalid_or_missing_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            for counts, expected in (
                ({"master_positions": 0, "master_valid_urls": 0}, "位置 0；有效URL 0"),
                ({"master_positions": 4, "master_valid_urls": 2}, "位置 4；有效URL 2"),
                ({"master_positions": None}, "位置 未知；有效URL 未知"),
                ({"master_positions": -1, "master_valid_urls": False}, "位置 未知；有效URL 未知"),
            ):
                with self.subTest(counts=counts):
                    health = make_health()
                    health.pop("master_positions")
                    health.pop("master_valid_urls")
                    window._render_health_snapshot({**health, **counts})
                    self.assertEqual(window.account_summary.text(), expected)
            self._dispose_window(window)

    def test_result_scan_waits_until_startup_result_is_applied(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.refresh_results = Mock()

            window.tabs.setCurrentIndex(window.result_tab_index)
            window._schedule_result_refresh()
            self.app.processEvents()

            window.refresh_results.assert_not_called()
            self.assertFalse(window.result_refresh_timer.isActive())
            window.controller.startup_state = StartupState.READY
            window._schedule_result_refresh()
            self.assertTrue(window.result_refresh_timer.isActive())
            window.result_refresh_timer.stop()
            window.controller.startup_state = StartupState.SAFETY_CHECKING
            window._refresh_results_if_startup_applied()
            window.refresh_results.assert_not_called()
            window.controller.startup_state = StartupState.BOOTSTRAPPING
            self.assertTrue(window.controller.begin_startup_check(1))
            window.apply_startup_result(make_result(1))
            self._run_until(lambda: window.refresh_results.called)
            self._dispose_window(window)

    def test_startup_submission_failure_enters_degraded_and_can_recheck(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.coordinator.start = Mock(side_effect=TaskRejectedError("synthetic reject"))

            self.assertFalse(window.begin_startup_check())

            self.assertIs(
                window.controller.startup_state,
                StartupState.DEGRADED_READ_ONLY,
            )
            self.assertIn("synthetic reject", window.startup_details.toPlainText())
            self.assertTrue(window.startup_recheck_button.isEnabled())

            window.coordinator.start = Mock(return_value="retry-task")
            self.assertTrue(window.begin_startup_check())
            self.assertEqual(window.startup_generation, 2)
            self.assertIs(window.controller.startup_state, StartupState.SAFETY_CHECKING)
            self._dispose_window(window)

    def test_restore_recheck_is_suppressed_once_close_begins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
                window._close_pending = True
                window.coordinator.start = Mock(
                    side_effect=AssertionError("close must not submit startup recheck")
                )
                window.startup_recheck_timer.start(60_000)

                window._run_startup_recheck()

                window.coordinator.start.assert_not_called()
                self.assertIs(
                    window.controller.startup_state,
                    StartupState.DEGRADED_READ_ONLY,
                )
                self.assertFalse(window.startup_recheck_timer.isActive())

                window.controller.begin_closing()
                window._close_pending = False
                window.coordinator._closing = True
                window._run_startup_recheck()

                window.coordinator.start.assert_not_called()
                self.assertIs(window.controller.startup_state, StartupState.CLOSING)
            finally:
                self._dispose_window(window)

    def test_startup_submission_race_during_close_does_not_enter_degraded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY

                def reject_after_close(*_args, **_kwargs):
                    window.controller.begin_closing()
                    raise TaskRejectedError("background task coordinator is closing")

                window.coordinator.start = Mock(side_effect=reject_after_close)
                self.assertFalse(window.begin_startup_check())

                window.coordinator.start.assert_called_once()
                self.assertIs(window.controller.startup_state, StartupState.CLOSING)
                self.assertNotIn("只读保护", window.startup_summary_label.text())
            finally:
                self._dispose_window(window)

    def test_background_failure_keeps_message_and_traceback_in_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(1))
            window.startup_generation = 1
            window._startup_task_id = "startup-task"

            window._on_startup_task_settled(
                "startup-task",
                1,
                TaskState.FAILED,
                TaskFailure("RuntimeError", "synthetic failure", "synthetic traceback"),
            )

            self.assertIs(
                window.controller.startup_state,
                StartupState.DEGRADED_READ_ONLY,
            )
            details = window.startup_details.toPlainText()
            self.assertIn("synthetic failure", details)
            self.assertIn("synthetic traceback", details)

            self.assertTrue(window.controller.begin_startup_check(2))
            window.startup_generation = 2
            window._startup_task_id = "long-failure-task"
            window._on_startup_task_settled(
                "long-failure-task",
                2,
                TaskState.FAILED,
                TaskFailure(
                    "RuntimeError",
                    "message-head:" + ("m" * 5000),
                    ("t" * 5000) + ":traceback-tail",
                ),
            )
            long_details = window.startup_details.toPlainText()
            self.assertIn("message-head:", long_details)
            self.assertIn(":traceback-tail", long_details)
            self.assertLessEqual(len(long_details), 4000)
            self._dispose_window(window)

    def test_refresh_status_is_blocked_until_ready(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.refresh_all = Mock()

            self.assertFalse(window.refresh_status_button.isEnabled())
            window._refresh_status()
            window.refresh_all.assert_not_called()

            self.assertTrue(window.controller.begin_startup_check(1))
            window.apply_startup_result(make_result(1))
            window._refresh_status()
            window.refresh_all.assert_called_once_with(check_processes=True)
            self._dispose_window(window)

    def test_degraded_runtime_diagnostic_remains_available_without_enabling_actions(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
                window._apply_action_gate()
                self.assertFalse(window.result_refresh_button.isEnabled())
                self.assertTrue(window.refresh_status_button.isEnabled())
                self.assertTrue(
                    all(not widget.isEnabled() for widget in window._dangerous_widgets)
                )
                submit = Mock()
                window._submit_coalesced_background = submit

                window._refresh_status()

                submit.assert_called_once()
                spec = submit.call_args.args[0]
                self.assertEqual(spec.task_type, "runtime_status_snapshot")
                self.assertEqual(spec.refresh_targets, ())
                on_success = submit.call_args.kwargs["on_success"]
                with patch.object(
                    window.controller.engine,
                    "probe_external_running",
                    return_value=ProcessProbe(
                        ProcessProbeState.UNKNOWN,
                        "synthetic external process uncertainty",
                    ),
                ), patch.object(window.controller.collector, "health", return_value=False):
                    health = window.controller.health(check_processes=True)
                self.assertTrue(health["engine_running"])

                on_success(health)

                self.assertFalse(window.monitor_start_button.isEnabled())
                self.assertFalse(window.result_refresh_button.isEnabled())
                self.assertTrue(window.refresh_status_button.isEnabled())
                self.assertTrue(
                    all(not widget.isEnabled() for widget in window._dangerous_widgets)
                )
            finally:
                self._dispose_window(window)

    def test_degraded_result_schedulers_are_ready_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
            window.refresh_results = Mock()
            window.refresh_tasks = Mock()
            window.result_refresh_timer = SimpleNamespace(start=Mock())

            for trigger in (
                lambda: window._tab_changed(window.result_tab_index),
                window._schedule_result_refresh,
                window._refresh_results_if_startup_applied,
                window._refresh_noncritical_after_startup,
            ):
                with self.subTest(trigger=trigger):
                    window.refresh_results.reset_mock()
                    window.refresh_tasks.reset_mock()
                    window.result_refresh_timer.start.reset_mock()
                    generations = dict(window._background_generations)
                    pending = dict(window._background_pending)
                    bindings = dict(window._background_bindings)

                    trigger()

                    window.refresh_results.assert_not_called()
                    window.refresh_tasks.assert_not_called()
                    window.result_refresh_timer.start.assert_not_called()
                    self.assertEqual(window._background_generations, generations)
                    self.assertEqual(window._background_pending, pending)
                    self.assertEqual(window._background_bindings, bindings)
                    self.assertFalse(window.coordinator.has_active_tasks())
            self._dispose_window(window)

    def test_degraded_startup_delayed_refresh_does_not_submit_read_only_tasks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.refresh_results = Mock()
                window.refresh_tasks = Mock()
                generations = dict(window._background_generations)
                pending = dict(window._background_pending)
                bindings = dict(window._background_bindings)
                self.assertTrue(window.controller.begin_startup_check(1))

                window.apply_startup_result(
                    make_result(
                        1,
                        success=False,
                        state=StartupState.DEGRADED_READ_ONLY,
                        summary="synthetic degraded state",
                    )
                )
                self.app.processEvents()

                window.refresh_results.assert_not_called()
                window.refresh_tasks.assert_not_called()
                self.assertEqual(window._background_generations, generations)
                self.assertEqual(window._background_pending, pending)
                self.assertEqual(window._background_bindings, bindings)
                self.assertFalse(window.coordinator.has_active_tasks())
            finally:
                self._dispose_window(window)

    def test_degraded_result_disables_dangerous_controls_but_keeps_path_repair_and_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(2))

            window.apply_startup_result(
                make_result(
                    2,
                    success=False,
                    state=StartupState.DEGRADED_READ_ONLY,
                    summary="路径检查失败",
                    details="synthetic details",
                )
            )

            self.assertIs(
                window.controller.startup_state,
                StartupState.DEGRADED_READ_ONLY,
            )
            self.assertTrue(all(not widget.isEnabled() for widget in window._dangerous_widgets))
            self.assertTrue(window.engine_edit.isEnabled())
            self.assertTrue(window.video_edit.isEnabled())
            self.assertTrue(window.path_save_button.isEnabled())
            self.assertFalse(window.setting_batch_accounts.isEnabled())
            self.assertTrue(window.startup_copy_button.isEnabled())
            self.assertTrue(window.startup_log_button.isEnabled())
            self.assertTrue(window.startup_recheck_button.isEnabled())
            self.assertTrue(window.startup_snapshot_browse_button.isEnabled())
            self.assertTrue(window.startup_snapshot_open_button.isEnabled())
            self.assertFalse(window.startup_snapshot_restore_button.isEnabled())
            buttons = {button.text(): button for button in window.findChildren(QPushButton)}
            for text in (
                "创建并设为正式 settings.json",
                "运行当前 setting",
                "备份并安全安装",
                "手动完整备份 Volume（大文件）",
                "启动采集服务",
                "立即安全归档截图",
                "立即刷新索引",
            ):
                self.assertIn(text, buttons)
                self.assertFalse(buttons[text].isEnabled(), text)
            self._dispose_window(window)

    def test_startup_snapshot_restore_uses_path_repair_gate_and_waiting_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
                window._apply_action_gate()
                self.assertTrue(window.startup_snapshot_browse_button.isEnabled())
                self.assertTrue(window.startup_snapshot_open_button.isEnabled())
                self.assertFalse(window.startup_snapshot_restore_button.isEnabled())

                snapshot = (
                    Path(directory)
                    / "manager"
                    / "Backups"
                    / "Startup"
                    / "2026-09-13_00-00-00-000000"
                )
                window.startup_snapshot_edit.setText(str(snapshot))
                self.assertTrue(window.startup_snapshot_restore_button.isEnabled())
                window.controller.restore_startup_snapshot = Mock()
                window._submit_background = Mock(return_value="restore-task")

                with patch.object(
                    window, "_confirm_startup_restore", return_value=True
                ):
                    window._restore_startup_snapshot()

                window._submit_background.assert_called_once()
                spec = window._submit_background.call_args.args[0]
                self.assertEqual(spec.task_type, "startup_snapshot_restore")
                self.assertFalse(spec.cancellable)
                self.assertEqual(spec.close_policy.value, "WAIT")
                self.assertEqual(
                    spec.resource_keys,
                    frozenset({"startup_safety", "watchlist", "settings", "volume"}),
                )
                self.assertEqual(spec.refresh_targets, ())
                self.assertEqual(
                    window._submit_background.call_args.kwargs["buttons"],
                    (window.startup_snapshot_restore_button,),
                )
                on_success = window._submit_background.call_args.kwargs["on_success"]
                on_success(None)
                output = window.settings_output.toPlainText()
                self.assertIn("Startup 观察数据恢复完成", output)
                self.assertIn("正式 Volume 未执行恢复", output)
                self.assertIn("blocked", output)
                self.assertTrue(window.startup_recheck_timer.isActive())
                window.startup_recheck_timer.stop()

                window.coordinator.start = Mock(return_value="startup-task")
                window.refresh_tasks = Mock()
                window.refresh_results = Mock()
                self.assertTrue(window.begin_startup_check())
                generation = window.startup_generation
                self.assertTrue(window.apply_startup_result(make_result(generation)))
                output = window.settings_output.toPlainText()
                self.assertIn("重新执行启动安全检查已完成", output)
                self.assertIn("当前状态：READY", output)
                self.assertNotIn("正在重新执行启动安全检查", output)
            finally:
                self._dispose_window(window)

    def test_startup_snapshot_restore_confirmation_cancel_does_not_submit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
                window._apply_action_gate()
                window.startup_snapshot_edit.setText(
                    str(Path(directory) / "synthetic-startup")
                )
                window._submit_background = Mock()
                with patch.object(
                    window, "_confirm_startup_restore", return_value=False
                ):
                    window._restore_startup_snapshot()
                window._submit_background.assert_not_called()
            finally:
                self._dispose_window(window)

    def test_stale_result_is_ignored_and_recheck_increments_generation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(3))
            window.apply_startup_result(make_result(2))
            self.assertIs(window.controller.startup_state, StartupState.SAFETY_CHECKING)
            self.assertEqual(window.startup_summary_label.text(), "检查中")

            window.coordinator.start = Mock(return_value="startup-task")
            window.controller.startup_state = StartupState.READY
            window.startup_generation = 3
            window.begin_startup_check()

            self.assertEqual(window.startup_generation, 4)
            self.assertIs(window.controller.startup_state, StartupState.SAFETY_CHECKING)
            window.coordinator.start.assert_called_once()
            self._dispose_window(window)

    def test_copy_error_and_open_log_use_diagnostics_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertTrue(window.controller.begin_startup_check(5))
            window.apply_startup_result(
                make_result(
                    5,
                    success=False,
                    state=StartupState.DEGRADED_READ_ONLY,
                    summary="copy summary",
                    details="copy details",
                )
            )
            window.controller.reconfigure = Mock()
            QApplication.clipboard().clear()

            window.startup_copy_button.click()
            self.assertIn("copy details", QApplication.clipboard().text())
            with patch.object(QDesktopServices, "openUrl", return_value=True) as open_url:
                window.startup_log_button.click()
            open_url.assert_called_once()
            self.assertEqual(
                Path(open_url.call_args.args[0].toLocalFile()),
                window.controller.log_path,
            )
            window.controller.reconfigure.assert_not_called()
            self._dispose_window(window)

    def test_degraded_path_save_submits_only_path_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.controller.reconfigure = Mock(return_value="")
            window.refresh_all = Mock()
            window.engine_edit.setText(str(Path(directory) / "replacement.exe"))
            window.video_edit.setText(str(Path(directory) / "videos"))
            window.index_edit.setText(str(Path(directory) / "index"))
            window.old_screenshot_edit.setText(str(Path(directory) / "old"))

            window._save_paths()

            window.controller.reconfigure.assert_called_once_with(
                {
                    "engine_exe": str(Path(directory) / "replacement.exe"),
                    "video_root": str(Path(directory) / "videos"),
                    "index_root": str(Path(directory) / "index"),
                    "old_screenshot_dir": str(Path(directory) / "old"),
                }
            )
            self._dispose_window(window)


if __name__ == "__main__":
    unittest.main()
