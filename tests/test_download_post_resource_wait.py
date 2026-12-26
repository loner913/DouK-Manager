from pathlib import Path
from threading import Event
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QLabel, QStatusBar

from douk_manager.background import BackgroundTaskCoordinator, TaskSpec, TaskState
from douk_manager.controller import ManagerController
from douk_manager.gui import MainWindow
from douk_manager.integrations.screenshots import ScreenshotPreview, ScreenshotResult, ScreenshotService
from douk_manager.queue_monitor import QueueMonitorState
from douk_manager.startup import StartupState
from douk_manager.vendor import screenshot_organizer
import test_phase2_background_operations as background_tests
import test_queue_interruption_integration as interruption_tests


class DownloadPostResourceWaitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.inbox = root / "inbox"
        self.inbox.mkdir()
        self.videos = root / "videos"
        self.account = self.videos / "UID1001_A1account_works"
        self.account.mkdir(parents=True)
        self.source = self.inbox / "A1.png"
        self.source.write_bytes(b"synthetic screenshot")
        self.destination = self.account / self.source.name

        owner, self.run = background_tests.DownloadPostActionsCoordinatorCorrectionTests._post_window()
        self.owner = owner
        controller = object.__new__(ManagerController)
        controller.startup_state = StartupState.READY
        controller._download_lifecycle_active = True
        controller.require_operational_ready = Mock()
        controller.paths = SimpleNamespace(screenshot_inbox=self.inbox, video_root=self.videos)
        controller.screenshots = ScreenshotService()
        controller.screenshots.execute = Mock(wraps=controller.screenshots.execute)
        controller.logger = Mock()
        controller.download_post_config = lambda: controller.config
        controller.bind_started_run = Mock()
        controller.runtime_status_snapshot = Mock(return_value={"engine_running": False})
        controller.release_download_lifecycle = Mock(wraps=controller.release_download_lifecycle)
        controller.collector = SimpleNamespace(process=None)
        controller.stop_collector = Mock()
        controller._refresh_index = Mock(return_value=SimpleNamespace(display_summary=lambda label: label))
        controller._cleanup_index = Mock(return_value=SimpleNamespace(display_summary=lambda label: label))
        owner.controller = self.controller = controller
        owner.coordinator = self.coordinator = BackgroundTaskCoordinator()
        owner._background_binding_is_current = (
            lambda *args: MainWindow._background_binding_is_current(owner, *args)
        )
        owner._submit_background = lambda *args, **kwargs: MainWindow._submit_background(owner, *args, **kwargs)
        owner._submit_coalesced_background = (
            lambda *args, **kwargs: MainWindow._submit_coalesced_background(owner, *args, **kwargs)
        )
        owner._release_download_lifecycle = lambda: MainWindow._release_download_lifecycle(owner)
        owner._finish_cancelled_queue = lambda run: MainWindow._finish_cancelled_queue(owner, run)
        owner._cancel_shutdown_for_new_work = Mock()
        owner._cleanup_completion_marker = Mock()
        owner._record_task_elapsed = Mock()
        owner._render_health_snapshot = Mock()
        owner.refresh_all = lambda **kwargs: None
        owner.queue_pause_button = Mock()
        owner.queue_cancel_button = Mock()
        owner.queue_shutdown = Mock()
        owner.queue_pause_console = Mock()
        owner.queue_paused = owner.queue_cancel_requested = False
        owner.close = Mock()
        owner._close_notice_active = False
        owner.queue_started_at = None
        owner.task_elapsed_label = QLabel()
        owner.queue_elapsed_label = QLabel()
        self.status_bar = QStatusBar()
        owner.statusBar = lambda: self.status_bar
        owner.queue_monitor_widget = SimpleNamespace(render=Mock())
        owner._queue_monitor_state = self.state = QueueMonitorState()
        self.coordinator.task_settled.connect(lambda *args: MainWindow._on_background_task_settled(owner, *args))
        self.coordinator.task_progress.connect(lambda *args: MainWindow._on_background_task_progress(owner, *args))
        self.coordinator.task_removed.connect(lambda task_id: MainWindow._on_background_task_removed(owner, task_id))
        self.coordinator.idle.connect(lambda: MainWindow._on_background_tasks_idle(owner))
        self.releases = []
        self.addCleanup(self.finish_workers)

    def pump_until(self, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Qt callback did not reach its expected state")

    def finish_workers(self):
        for release in self.releases:
            release.set()
        self.pump_until(lambda: not self.coordinator.has_active_tasks())

    def hold_resource(self, key, title):
        release = Event()
        self.releases.append(release)
        task_id = self.coordinator.start(
            TaskSpec(key, title, resource_keys={key}), 1, lambda _token: release.wait(10)
        )
        return task_id, release

    def prepare(self, timing="queue", *, index=False):
        self.controller.config = SimpleNamespace(
            screenshot_post_mode=timing, index_post_mode=timing if index else "none", cleanup_after_index=index,
        )
        self.owner.queue_current = self.run if timing == "batch" else None
        if timing == "queue":
            self.owner.queue_pending.clear()
        self.state.configure(timing, self.controller.config.index_post_mode, index)
        self.state.start(self.owner._download_lifecycle_identity)

    def submit(self, timing="queue"):
        MainWindow._run_post_actions_background(self.owner, timing, self.owner.queue_current)

    def test_runtime_refresh_and_archive_use_actual_resource_owners(self):
        self.prepare(index=True)
        video_id, video_release = self.hold_resource("video_tree", "视频预检")
        index_id, index_release = self.hold_resource("index", "索引检查")
        unrelated_id, unrelated_release = self.hold_resource("result_logs", "读取结果")
        self.submit()
        self.submit()
        self.assertEqual(self.state.states["screenshots"], "resource_wait")
        self.assertIn("视频预检", self.state.resource_wait)
        self.assertIn("索引检查", self.state.resource_wait)
        self.assertNotIn("读取结果", self.state.resource_wait)
        self.assertEqual(self.owner.queue_monitor_widget.render.call_args.kwargs["status"], "等待资源")

        MainWindow._refresh_status(self.owner)
        self.pump_until(lambda: self.owner._render_health_snapshot.called)
        self.assertTrue(self.source.exists())
        self.controller.screenshots.execute.assert_not_called()
        video_release.set()
        self.pump_until(lambda: "视频预检" not in self.state.resource_wait)
        self.assertIn("索引检查", self.state.resource_wait)

        _, newcomer_release = self.hold_resource("video_tree", "新的视频预检")
        index_release.set()
        self.pump_until(lambda: "新的视频预检" in self.state.resource_wait)
        self.assertNotIn("索引检查", self.state.resource_wait)
        self.controller.screenshots.execute.assert_not_called()
        newcomer_release.set()
        self.pump_until(lambda: not self.owner.queue_active)
        self.assertIn(unrelated_id, {task.task_id for task in self.coordinator.activity_snapshot().tasks})
        unrelated_release.set()
        self.finish_workers()

        for task_id in (video_id, index_id, unrelated_id):
            MainWindow._on_background_task_removed(self.owner, task_id)
        self.submit()
        self.assertFalse(self.source.exists())
        self.assertEqual(self.destination.read_bytes(), b"synthetic screenshot")
        self.controller.screenshots.execute.assert_called_once()
        self.controller._refresh_index.assert_called_once()
        self.controller._cleanup_index.assert_called_once()
        self.assertEqual(set(self.state.states.values()), {"completed"})
        self.owner._begin_shutdown_countdown_if_requested.assert_called_once()

    def test_batch_cancel_retires_waiting_action_and_ignores_old_removal_in_next_queue(self):
        self.prepare("batch")
        old_id, old_release = self.hold_resource("video_tree", "旧队列占用者")
        self.submit("batch")
        self.owner._confirm_cancel_all_downloads = Mock(return_value=True)
        MainWindow._cancel_all_downloads(self.owner)
        self.assertFalse(self.owner.queue_active)
        self.assertEqual(self.owner.queue_pending, [])
        self.assertEqual(self.state.states["screenshots"], "cancelled")
        self.assertIsNone(self.owner._waiting_download_post_action)
        old_release.set()
        self.finish_workers()
        self.owner._start_next_queue_item.assert_not_called()
        self.owner._begin_shutdown_countdown_if_requested.assert_not_called()

        # Reuse the same window, as the user does after cancellation.
        self.controller._download_lifecycle_active = self.owner.queue_active = True
        self.owner._download_lifecycle_identity = "new download lifecycle"
        self.prepare()
        _, new_release = self.hold_resource("video_tree", "新队列占用者")
        self.submit()
        waiting = self.owner._waiting_download_post_action
        MainWindow._on_background_task_removed(self.owner, old_id)
        self.assertIs(self.owner._waiting_download_post_action, waiting)
        self.controller.screenshots.execute.assert_not_called()
        self.assertTrue(self.source.exists())
        new_release.set()
        self.finish_workers()
        self.controller.screenshots.execute.assert_called_once()

    def test_close_discards_the_wait_before_the_blocker_releases(self):
        self.prepare()
        _, release = self.hold_resource("video_tree", "视频预检")
        self.submit()
        event = QCloseEvent()
        with patch("douk_manager.gui.standard_message.information"):
            MainWindow.closeEvent(self.owner, event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(self.owner.queue_active)
        self.assertIsNone(self.owner._waiting_download_post_action)
        release.set()
        self.pump_until(lambda: self.owner.close.called)
        self.controller.screenshots.execute.assert_not_called()
        self.owner._begin_shutdown_countdown_if_requested.assert_not_called()
        self.assertTrue(self.source.exists())

    def test_cancel_after_worker_starts_waits_for_critical_write_and_removal(self):
        self.prepare("batch")
        _, release = self.hold_resource("video_tree", "视频预检")
        self.submit("batch")
        move_entered = Event()
        move_released = Event()
        self.releases.append(move_released)
        settled_before_removal = []
        move = screenshot_organizer.safe_move

        def delayed_move(plan):
            move_entered.set()
            if not move_released.wait(10):
                raise AssertionError("test did not release the archive")
            return move(plan)

        def confirm():
            release.set()
            self.pump_until(move_entered.is_set)
            return True

        def observe_settlement(_task_id, _generation, outcome, _payload):
            if move_entered.is_set():
                settled_before_removal.append((outcome, self.controller._download_lifecycle_active))

        self.coordinator.task_settled.connect(observe_settlement)
        self.owner._confirm_cancel_all_downloads = confirm
        with patch.object(screenshot_organizer, "safe_move", side_effect=delayed_move):
            MainWindow._cancel_all_downloads(self.owner)
            self.assertTrue(self.owner.queue_cancel_requested)
            self.assertTrue(self.controller._download_lifecycle_active)
            self.controller.release_download_lifecycle.assert_not_called()
            move_released.set()
            self.finish_workers()
        self.assertEqual(settled_before_removal, [(TaskState.SUCCEEDED, True)])
        self.assertEqual(self.state.states["screenshots"], "completed")
        self.assertFalse(self.owner.queue_active)
        self.assertTrue(self.destination.is_file())
        self.controller.release_download_lifecycle.assert_called_once()
        self.owner._start_next_queue_item.assert_not_called()
        self.owner._begin_shutdown_countdown_if_requested.assert_not_called()

    def test_cancel_after_release_before_critical_write_keeps_source(self):
        self.prepare()
        _, release = self.hold_resource("video_tree", "视频预检")
        self.submit()
        entered = Event()
        proceed = Event()
        self.releases.append(proceed)
        execute = ScreenshotService().execute

        def preflight(*args, **kwargs):
            entered.set()
            if not proceed.wait(10):
                raise AssertionError("test did not release the archive preflight")
            return execute(*args, **kwargs)

        def confirm():
            release.set()
            self.pump_until(entered.is_set)
            return True

        self.controller.screenshots.execute.side_effect = preflight
        self.owner._confirm_cancel_all_downloads = confirm
        MainWindow._cancel_all_downloads(self.owner)
        self.assertTrue(self.controller._download_lifecycle_active)
        proceed.set()
        self.finish_workers()
        self.assertEqual(self.state.states["screenshots"], "cancelled")
        self.assertTrue(self.source.is_file())
        self.assertFalse(self.destination.exists())
        self.owner._start_next_queue_item.assert_not_called()
        self.owner._begin_shutdown_countdown_if_requested.assert_not_called()

    def test_empty_archive_is_a_normal_terminal_with_no_file_changes(self):
        self.prepare()
        self.source.unlink()
        self.submit()
        self.finish_workers()
        self.assertEqual(self.state.states["screenshots"], "empty")
        self.assertEqual(self.owner._record_queue_elapsed.call_args.args, ("已完成",))
        self.assertEqual(list(self.account.iterdir()), [])
        self.owner._begin_shutdown_countdown_if_requested.assert_called_once()

    def test_retained_source_blocks_later_steps_and_shutdown(self):
        self.prepare(index=True)
        unlink = Path.unlink

        def fail_source_only(path, *args, **kwargs):
            if path == self.source:
                raise PermissionError("synthetic inbox handle")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_source_only):
            self.submit()
            self.finish_workers()
        self.assertEqual(self.source.read_bytes(), self.destination.read_bytes())
        self.assert_archive_needs_review()

    def test_partial_move_keeps_first_archive_and_blocks_shutdown(self):
        self.prepare(index=True)
        second = self.inbox / "A2.png"
        second.write_bytes(b"second synthetic screenshot")
        (self.videos / "UID1002_A2account_works").mkdir()
        move = screenshot_organizer.safe_move

        def fail_second(plan):
            if plan.image.path == second:
                raise OSError("synthetic second move failed")
            return move(plan)

        with patch.object(screenshot_organizer, "safe_move", side_effect=fail_second):
            self.submit()
            self.finish_workers()
        self.assertEqual(self.destination.read_bytes(), b"synthetic screenshot")
        self.assertFalse(self.source.exists())
        self.assertTrue(second.exists())
        self.assert_archive_needs_review()

    def test_result_shorter_than_archive_plan_blocks_shutdown(self):
        self.prepare(index=True)
        self.controller.screenshots.execute.return_value = ScreenshotResult(
            0, (), ScreenshotPreview(1, 1, 1, 0, 0, 0)
        )
        self.submit()
        self.finish_workers()
        self.assertTrue(self.source.exists())
        self.assert_archive_needs_review()

    def assert_archive_needs_review(self):
        self.controller.screenshots.execute.assert_called_once()
        self.controller._refresh_index.assert_not_called()
        self.controller._cleanup_index.assert_not_called()
        self.assertEqual(self.state.states, dict(screenshots="review", index="not_run", cleanup="not_run"))
        self.assertEqual(self.owner._record_queue_elapsed.call_args.args, ("后续动作待核对",))
        self.owner._begin_shutdown_countdown_if_requested.assert_not_called()

    def test_successful_status_refresh_clears_only_its_own_rejection(self):
        for unrelated_notice in (None, "引擎设置需要检查"):
            with self.subTest(unrelated_notice=unrelated_notice):
                _, release = self.hold_resource("settings", "写入设置")
                MainWindow._refresh_status(self.owner)
                self.assertIn("写入设置", self.status_bar.currentMessage())
                if unrelated_notice is not None:
                    self.status_bar.showMessage(unrelated_notice)
                release.set()
                self.finish_workers()
                MainWindow._refresh_status(self.owner)
                self.finish_workers()
                self.assertEqual(self.status_bar.currentMessage(), unrelated_notice or "")

    def test_new_queue_clears_the_previous_post_rejection_only(self):
        self.prepare(index=True)
        self.controller.config.screenshot_post_mode = "none"
        _, release = self.hold_resource("video_tree", "视频预检")
        self.submit()
        self.assertIn("下载后续动作未启动", self.status_bar.currentMessage())
        self.assertTrue(self.owner._activity_rejections)
        release.set()
        self.finish_workers()
        self.assertIsNone(self.owner._download_lifecycle_identity)
        self.owner.queue_active = True
        self.owner.queue_current = self.run
        self.run.task_log = Path("DownloadTask_New.log")
        self.owner._activity_rejections["unrelated"] = object()
        MainWindow._mark_download_started(self.owner, self.run)
        self.assertEqual(self.status_bar.currentMessage(), "")
        self.assertEqual(set(self.owner._activity_rejections), {"unrelated"})


class ResumePostWaitCloseTests(interruption_tests._QueueCoordinatorFixture):
    def wait_for_batch(self):
        config = SimpleNamespace(screenshot_post_mode="batch", index_post_mode="none", cleanup_after_index=False)
        self.controller.download_post_config = lambda: config
        lifecycle = self.window._download_lifecycle_identity
        self.window._queue_monitor_state.configure("batch", "none", False)
        self.window._queue_monitor_state.start(lifecycle)
        blocker_release = Event()
        self.addCleanup(blocker_release.set)
        self.window.coordinator.start(
            TaskSpec("preview", "视频预检", resource_keys={"video_tree"}), 1,
            lambda _token: blocker_release.wait(10),
        )
        MainWindow._run_post_actions_background(self.window, "batch", self.run)
        self.assertEqual(self.window._queue_monitor_state.states["screenshots"], "resource_wait")
        self.assertTrue(self.activation.pending())
        return blocker_release

    def test_close_restores_pending_settings_before_finishing(self):
        release = self.wait_for_batch()
        with patch("douk_manager.gui.standard_message.information"):
            self.assertFalse(self.window.close())
            self.assertTrue(self.run._resume_exit_restore.pending)
            self.assertIs(self.controller.startup_state, StartupState.READY)
            self.assertTrue(self.window.isVisible())
            release.set()
            self.pump_until(lambda: not self.window.isVisible())
        self.assert_files(restored=True)
        self.assertFalse(self.controller._download_lifecycle_active)
        self.assertIs(self.controller.startup_state, StartupState.CLOSING)

    def test_resume_restore_failure_leaves_window_and_evidence_for_review(self):
        release = self.wait_for_batch()
        self.probe_state = interruption_tests.ProcessProbeState.UNKNOWN
        self.assertFalse(self.window.close())
        release.set()
        self.assert_waiting_for_review(stopped=False)
        self.assertTrue(self.window.isVisible())
        self.assertIsNone(self.window._waiting_download_post_action)

    def test_cancel_wait_restores_pending_settings_and_stops_queue(self):
        release = self.wait_for_batch()
        self.window._cancel_all_downloads()
        release.set()
        self.assert_finished_and_close()
