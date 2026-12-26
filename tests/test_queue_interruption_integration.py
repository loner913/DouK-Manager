from contextlib import contextmanager
from datetime import datetime
import os
from threading import Event, get_ident
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from douk_manager.controller import ManagerController, ControllerError
from douk_manager.gui import MainWindow
from douk_manager.integrations.screenshots import ScreenshotPreview, ScreenshotResult
from douk_manager.core.queue_interruption_service import QueueInterruptionService
from test_resume_activation import C2Fixture
from test_engine_resume import prepared_service
from test_interrupted_evidence import summary
from test_interrupted_queue import uid
from douk_manager.background import TaskRejectedError
from douk_manager.config import AppConfig
from douk_manager.core.download_summary import DownloadSummary, LocatedNativeLogs, freeze_planned_accounts
from douk_manager.core.engine import EngineRun, ProcessProbe, ProcessProbeState
from douk_manager.core.json_store import write_json_atomic
from douk_manager.core.locks import critical_section
from douk_manager.core.resume_activation import ResumeActivation
from douk_manager.startup import StartupState
from douk_manager.ui.shell.main_window import ModernMainWindow
from douk_manager.ui_state import WindowStateStore
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication
from tests.helpers import make_test_paths


class ResumeDateControllerTests(C2Fixture):
    def test_date_channel_is_independent_of_runtime_and_keeps_global_and_active_bytes(self):
        from douk_manager.core.interrupted_evidence import final_evidence
        from test_resume_dates import custom_dates
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        owner = object.__new__(ManagerController)
        owner.interrupted_queue = QueueInterruptionService(self.store, self.activation)
        owner._require_runtime_diagnostic = Mock(); owner.require_operational_ready = Mock()
        owner.config = NS(batch_accounts=7, rest_seconds=5)
        owner.tasks = NS(load_master=lambda: self.master)
        tid = self.snapshot.templates[0].template_id
        view = owner.preview_saved_queue(self.snapshot.snapshot_id, "current", date_rules={tid: custom_dates()})
        self.assertEqual(view.plan.templates[0].run_options()["batch_accounts"], 7)
        self.assertEqual(view.plan.templates[0].configuration()["accounts_urls"][0]["earliest"], "2026/10/01")
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertEqual(owner.config.rest_seconds, 5)
        self.assertNotIn("date_rules", owner.preview_saved_queue(self.snapshot.snapshot_id).plan.to_dict())
        with self.assertRaisesRegex(ValueError, "INVALID_DATE"):
            owner.preview_saved_queue(self.snapshot.snapshot_id, date_rules={tid: dict(source="current", accounts_urls=[])})



class QueueInterruptionIntegrationTests(C2Fixture):
    def finish_abnormal_resume(self, *, stopped=True, restore_error=None):
        from douk_manager.startup import StartupState
        self.activate()
        self.temporary_settings = self.active.read_bytes()
        master, database = self.active.with_name("settings_master.json"), self.active.with_name("synthetic.db")
        master.write_bytes(b'{"latest":"master"}')
        database.write_bytes(b"latest synthetic database contents")
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (master, database)}
        run = NS(resume_run_id=uid(800), _download_lifecycle_identity="synthetic-lifecycle")
        service = QueueInterruptionService(self.store, self.activation)
        service.phase, service.context = "RUNNING", NS(run=run, confirmed=None)
        controller = object.__new__(ManagerController)
        controller.interrupted_queue = service
        controller.paths = NS(lock_file=self.root / "settings.lock")
        probe = ProcessProbe(ProcessProbeState.SAFE if stopped else ProcessProbeState.UNKNOWN, "synthetic")
        controller.engine = NS(confirm_snapshot_stop=Mock(return_value=probe))
        controller.logger = Mock()
        controller.startup_state = StartupState.READY
        controller._download_lifecycle_active = True

        def release():
            self.assertEqual(self.active.read_bytes(), self.before)
            self.assertFalse(self.activation.pending())
            controller.release_download_lifecycle()

        submit = Mock(return_value="restore-job")
        window = NS(controller=controller, queue_cancel_requested=False, queue_active=True, queue_current=run,
                    queue_pending=["later"], queue_output=object(), _record_task_elapsed=Mock(),
                    _record_queue_elapsed=Mock(), _cleanup_completion_marker=Mock(), _apply_action_gate=Mock(),
                    _append_info=Mock(), _release_download_lifecycle=Mock(side_effect=release),
                    _submit_background=submit, _download_lifecycle_identity=run._download_lifecycle_identity)
        with patch.object(self.activation, "recover_locked", wraps=self.activation.recover_locked,
                          side_effect=restore_error) as recover:
            MainWindow._finish_run_after_summary(window, run, NS(normal_exit=False))
            MainWindow._finish_run_after_summary(window, run, NS(normal_exit=False))
            submit.assert_called_once()
            window._release_download_lifecycle.assert_not_called()
            recover.assert_not_called()
            (spec, execute), callbacks = submit.call_args
            try:
                execute(None)
            except ControllerError as error:
                callbacks["on_failure"](error)
            else:
                callbacks["on_success"](None)
            window._release_download_lifecycle.assert_not_called()
            callbacks["on_removed"]()
            callbacks["on_removed"]()
            if stopped:
                recover.assert_called_once_with(engine_safe=True, expected_owner=(uid(800), None, None))
            else:
                recover.assert_not_called()
        self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before}, before)
        self.assertFalse(window.queue_active)
        self.assertIsNone(window.queue_current)
        self.assertEqual(window.queue_pending, [])
        return window, controller, service

    def test_abnormal_resume_restores_active_settings_before_lifecycle_release(self):
        window, controller, service = self.finish_abnormal_resume()
        window._release_download_lifecycle.assert_called_once_with()
        self.assertFalse(controller._download_lifecycle_active)
        self.assertEqual(service.phase, "IDLE")
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_abnormal_resume_unknown_stop_enters_review_without_restoring(self):
        self.assert_abnormal_resume_review(stopped=False)

    def test_abnormal_resume_restore_failure_enters_review_without_releasing(self):
        self.assert_abnormal_resume_review(stopped=True, restore_error=OSError("synthetic restore failure"))

    def assert_abnormal_resume_review(self, *, stopped, restore_error=None):
        from douk_manager.startup import StartupState
        window, controller, service = self.finish_abnormal_resume(stopped=stopped, restore_error=restore_error)
        self.assertEqual(controller.startup_state, StartupState.DEGRADED_READ_ONLY)
        self.assertEqual(controller.read_only_reason, "RESUME_ACTIVATION_REQUIRES_REVIEW")
        self.assertEqual((service.phase, service.stopped), ("REVIEW_REQUIRED", stopped))
        self.assertEqual(service.blocking, not stopped)
        self.assertTrue(controller._download_lifecycle_active)
        self.assertTrue(self.activation.pending())
        self.assertEqual(self.active.read_bytes(), self.temporary_settings)
        window._release_download_lifecycle.assert_not_called()
        window._cleanup_completion_marker.assert_not_called()
        window._apply_action_gate.assert_called_once()
        self.assertIn("待核对", window._append_info.call_args.args[1])

    def owner(self, service):
        owner = object.__new__(ManagerController)
        owner.interrupted_queue = service
        owner.config = NS(screenshot_post_mode="off", index_post_mode="off", cleanup_after_index=False)
        owner._download_lifecycle_active = True
        owner.require_operational_ready = Mock()
        owner.restore_resume_settings = Mock()
        owner._organize_screenshots = Mock(return_value=ScreenshotResult(
            3, tuple(f"已归档：A{n}.png" for n in (1, 2, 3)), ScreenshotPreview(3, 3, 3, 0, 0, 0)
        ))
        owner._refresh_index = Mock(return_value=NS(display_summary=lambda x:x))
        owner._cleanup_index = Mock(return_value=NS(display_summary=lambda x:x))
        return owner

    def test_original_post_settings_are_passed_without_global_replacement(self):
        service = prepared_service(self)
        service.context.current_template_id = self.snapshot.templates[0].template_id
        owner = self.owner(service)
        old = owner.config
        owner.run_post_actions("queue")
        owner._organize_screenshots.assert_called_once()
        self.assertEqual(owner._organize_screenshots.call_args.kwargs["post_options"]["screenshot_post_mode"], "queue")
        self.assertIs(owner.config, old)
        owner.run_post_actions("queue")
        self.assertEqual(owner._organize_screenshots.call_count, 1)

    def test_started_record_failure_prevents_actual_post_action(self):
        service = prepared_service(self)
        owner = self.owner(service)
        service.post_event = Mock(side_effect=OSError("synthetic record failure"))
        with self.assertRaises(OSError): owner.run_post_actions("queue")
        owner._organize_screenshots.assert_not_called()

    def test_completed_record_failure_is_not_blindly_replayed(self):
        service = prepared_service(self)
        owner = self.owner(service)
        original = service.post_event
        def writing(timing, action, status):
            if status in {"COMPLETED", "FAILED"}: raise OSError("synthetic record failure")
            return original(timing, action, status)
        service.post_event = writing
        with self.assertRaises(OSError): owner.run_post_actions("queue")
        with self.assertRaisesRegex(ControllerError, "REQUIRES_REVIEW"): owner.run_post_actions("queue")
        self.assertEqual(owner._organize_screenshots.call_count, 1)
        self.assertEqual(self.store.post_states(self.snapshot.snapshot_id)[("queue", None, "screenshots")], "UNCERTAIN")

    def test_late_completion_is_parked_before_finalized_flag(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.bind(self.snapshot.templates)
        run = NS(planned_accounts=(), _summary_result=summary())
        service.bind_run(run, self.snapshot.templates[0].configuration(), "generation")
        service.begin_capture(uid(881), "generation", Mock())
        owner = NS(controller=NS(interrupted_queue=service))
        MainWindow._finish_run_after_summary(owner, run, NS(normal_exit=True))
        self.assertFalse(getattr(run, "_download_summary_business_finalized", False))
        self.assertIs(service.deferred[0], run)

    def test_barrier_blocks_next_template_post_and_lifecycle_release(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.phase = "WAIT_EXIT"
        owner = NS(controller=NS(interrupted_queue=service))
        MainWindow._start_next_queue_item(owner)
        MainWindow._run_post_actions_background(owner, "batch", None)
        MainWindow._release_download_lifecycle(owner)
        self.assertTrue(MainWindow._download_run_blocks_close(owner))

    def test_submit_admission_failure_releases_only_capture_barrier(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.phase = "CAPTURE_BARRIER"; service.operation_id = uid(882)
        owner = NS(controller=NS(interrupted_queue=service), queue_output=object(),
                   _submit_background=Mock(return_value=None), _append_info=Mock())
        MainWindow._submit_interruption_stage(owner, "save", Mock())
        self.assertEqual(service.phase, "RUNNING")
        self.assertFalse(service.blocking)
        self.assertIn("原队列未完整保存；未请求停止", owner._interruption_notice_result)

    def test_summary_does_not_start_archive_until_save_worker_is_removed(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.bind(self.snapshot.templates)
        run = NS(running=False)
        service.bind_run(run, self.snapshot.templates[0].configuration(), "generation")
        operation_id = uid(890)
        service.begin_capture(operation_id, "generation", Mock())
        submit = Mock(side_effect=["save-job", "archive-job"])
        owner = NS(controller=NS(interrupted_queue=service), queue_output=object(),
                   _submit_background=submit)
        owner._finish_run_after_summary = lambda *args: MainWindow._finish_run_after_summary(owner, *args)
        MainWindow._submit_interruption_stage(owner, "save", Mock())
        save = submit.call_args.kwargs
        saved = service.save_and_request_stop(operation_id, lambda _: True)
        save["on_success"](saved)
        MainWindow._finish_run_after_summary(owner, run, NS(normal_exit=False))
        submit.assert_called_once()
        save["on_removed"]()
        save["on_removed"]()
        self.assertEqual(submit.call_count, 2)
        self.assertTrue(service.archive_started)

    def test_resume_has_safe_write_gate_and_owns_lease_after_event_failure(self):
        service = prepared_service(self)
        owner = self.owner(service)
        run = NS(resume_run_id=service.context.confirmed.resume_run_id)
        owner.engine = NS(start=Mock(return_value=run), current=run)
        service.resume_started = Mock(side_effect=OSError("synthetic failure"))
        with self.assertRaisesRegex(ControllerError, "REQUIRES_REVIEW"): owner.start_resume_download()
        self.assertTrue(owner._download_lifecycle_active)
        self.assertIs(owner.engine.current, run)

    def test_cancel_poll_waits_for_restore_worker_removal(self):
        service = QueueInterruptionService(self.store, self.activation)
        run = NS(resume_run_id=uid(885), running=True, _download_lifecycle_identity="cancel-run")
        calls = {}
        def submit(spec, execute, **callbacks): calls.update(callbacks); return "synthetic-task"
        owner = NS(queue_active=True, queue_current=run, queue_pending=["later"],
            queue_pause_button=Mock(), queue_shutdown=Mock(), queue_output=object(),
            _confirm_cancel_all_downloads=Mock(return_value=True), _submit_background=submit,
            _download_lifecycle_identity=run._download_lifecycle_identity,
            controller=NS(interrupted_queue=service, cancel_current_download=Mock()))
        MainWindow._cancel_all_downloads(owner)
        self.assertTrue(run._resume_exit_restore.pending)
        MainWindow._poll_processes(owner)  # Must return before touching unrelated GUI state.
        calls["on_success"](None)
        calls["on_removed"]()
        self.assertFalse(run._resume_exit_restore.pending)
        self.assertTrue(run._resume_exit_restore.restored)

    def test_late_restore_callbacks_do_not_finalize_a_replaced_lifecycle(self):
        service = QueueInterruptionService(self.store, self.activation)
        old = NS(resume_run_id=uid(885), _download_lifecycle_identity="old")
        current = NS(resume_run_id=uid(887), _download_lifecycle_identity="new")
        submit = Mock(return_value="restore-job")
        owner = NS(queue_current=old, _download_lifecycle_identity="old", _submit_background=submit,
                   queue_pending=["keep"], queue_output=object(), _append_info=Mock(),
                   _cleanup_completion_marker=Mock(), _release_download_lifecycle=Mock(),
                   controller=NS(interrupted_queue=service, restore_resume_settings=Mock(),
                                 mark_resume_settings_for_review=Mock()))
        self.assertTrue(MainWindow._submit_resume_exit_restore(owner, old, reason="异常中止"))
        callbacks = submit.call_args.kwargs
        owner.queue_current, owner._download_lifecycle_identity = current, "new"
        callbacks["on_success"](None)
        callbacks["on_failure"](RuntimeError("stale"))
        callbacks["on_removed"]()
        self.assertIs(owner.queue_current, current)
        self.assertEqual(owner.queue_pending, ["keep"])
        owner.controller.mark_resume_settings_for_review.assert_not_called()
        owner._append_info.assert_not_called()
        owner._cleanup_completion_marker.assert_not_called()
        owner._release_download_lifecycle.assert_not_called()

    def test_failed_archive_quarantines_old_queue_and_removed_is_once(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.phase, service.stopped, service.operation_id = "REVIEW_REQUIRED", True, uid(886)
        calls = {}
        def submit(spec, execute, **callbacks): calls.update(callbacks); return "synthetic-task"
        owner = NS(controller=NS(interrupted_queue=service), queue_output=object(),
            queue_pending=["old-next"], queue_current=object(), queue_active=True,
            _submit_background=submit, _append_info=Mock(), _release_download_lifecycle=Mock(side_effect=service.release),
            _record_task_elapsed=Mock(), _record_queue_elapsed=Mock())
        run = owner.queue_current
        MainWindow._submit_interruption_stage(owner, "archive", Mock())
        calls["on_removed"](); calls["on_removed"]()
        self.assertEqual(owner.queue_pending, [])
        self.assertFalse(owner.queue_active)
        owner._release_download_lifecycle.assert_called_once()
        self.assertIn("未能归档中断位置", owner._interruption_notice_result)
        owner._record_task_elapsed.assert_called_once_with(run, "中断待核对")
        owner._record_queue_elapsed.assert_called_once_with("中断待核对")

    def test_finished_original_notice_is_published_only_after_current_worker_is_removed(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.phase, service.stopped, service.operation_id = "ARCHIVING_FINAL_EVIDENCE", True, uid(887)
        owner = NS(controller=NS(interrupted_queue=service, startup_state=StartupState.READY),
                   queue_output=object(), queue_pending=[], queue_current=None, queue_active=True,
                   queue_save_interruption_button=Mock(), queue_interruption_notice=Mock(),
                   _submit_background=Mock(return_value="archive"), _append_info=Mock(),
                   _release_download_lifecycle=Mock(side_effect=service.release),
                   _record_task_elapsed=Mock(), _record_queue_elapsed=Mock())
        MainWindow._submit_interruption_stage(owner, "archive", Mock())
        stale = owner._submit_background.call_args.kwargs
        service.operation_id = uid(888)
        MainWindow._submit_interruption_stage(owner, "archive", Mock())
        current = owner._submit_background.call_args.kwargs
        stale["on_success"]("ORIGINAL_FINISHED")
        stale["on_removed"]()
        owner._release_download_lifecycle.assert_not_called()
        service.phase = "ORIGINAL_FINISHED"
        current["on_success"]("ORIGINAL_FINISHED")
        MainWindow._update_interruption_controls(owner)
        owner.queue_interruption_notice.setText.assert_called_with("正在完成中断收尾，请稍候。")
        current["on_removed"]()
        current["on_removed"]()
        owner._release_download_lifecycle.assert_called_once()
        self.assertEqual(service.phase, "IDLE")
        MainWindow._update_interruption_controls(owner)
        owner.queue_interruption_notice.setText.assert_called_with("原下载已结束，不生成空续跑任务。")
        for source in ("selected", "resume"):
            owner.queue_run_source = source
            owner.queue_started_at = None
            with patch.object(MainWindow, "_update_elapsed_labels"), patch.object(MainWindow, "_queue_monitor_started"):
                MainWindow._mark_download_started(owner, NS(task_log=self.root / f"{source}.log"))
            MainWindow._update_interruption_controls(owner)
            owner.queue_interruption_notice.setText.assert_called_with("请选择已保存快照核对；查看不会自动续跑。")
            owner._interruption_notice_result = "原下载已结束，不生成空续跑任务。"

    def test_restore_conflict_enters_existing_readonly_state(self):
        from douk_manager.startup import StartupState
        self.activate()
        self.active.write_bytes(b'{"external":"preserve"}')
        owner = object.__new__(ManagerController)
        owner.interrupted_queue = QueueInterruptionService(self.store, self.activation)
        owner.paths = NS(lock_file=self.root / "settings.lock")
        owner.engine = NS(confirm_snapshot_stop=Mock(return_value=ProcessProbe(ProcessProbeState.SAFE, "synthetic")))
        owner.logger = Mock()
        owner.startup_state = StartupState.READY
        with self.assertRaisesRegex(ControllerError, "REQUIRES_REVIEW"):
            owner.restore_resume_settings(NS(resume_run_id=uid(800)))
        self.assertEqual(owner.startup_state, StartupState.DEGRADED_READ_ONLY)
        self.assertEqual(self.active.read_bytes(), b'{"external":"preserve"}')
        self.assertTrue(self.activation.pending())

    def test_admission_failure_before_save_compensates_without_stopping(self):
        service = QueueInterruptionService(self.store, self.activation)
        service.phase = "CAPTURE_BARRIER"
        owner = object.__new__(ManagerController)
        owner.interrupted_queue = service
        owner.require_managed_runtime_control = Mock(side_effect=ControllerError("synthetic gate"))
        owner.engine = NS(stop_for_snapshot=Mock())
        with self.assertRaises(ControllerError): owner.save_queue_interruption(uid(891))
        self.assertEqual(service.phase, "RUNNING")
        owner.engine.stop_for_snapshot.assert_not_called()


class _QueueCoordinatorFixture(C2Fixture):
    window_type = MainWindow
    post_config = {}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        paths = make_test_paths(self.root / "gui-fixture", 20)
        AppConfig(
            engine_exe=str(paths.engine_exe), video_root=str(paths.video_root),
            index_root=str(paths.index_root), old_screenshot_dir=str(self.root / "old-screenshots"),
            collector_port=0, collector_token="SYNTHETIC_ONLY",
            **self.post_config,
        ).save(paths.config_file)
        with patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(paths.root)}):
            state = WindowStateStore(QSettings(str(self.root / "window.ini"), QSettings.Format.IniFormat))
            self.window = self.window_type(window_state_store=state)
        self.addCleanup(self.dispose_window)
        self.window.poll_timer.stop()
        self.controller = self.window.controller
        self.controller.startup_state = StartupState.READY
        # Preserve the real background status dispatch with only synthetic process state.
        self.controller.runtime_status_snapshot = lambda **kw: self.controller.health(check_processes=False, **kw)
        self.engine = self.controller.engine
        self.engine.detect_interruption = Mock(return_value=False)
        self.probe_threads = []
        self.probe_state = ProcessProbeState.SAFE
        self.engine.probe_external_running = self.sample_engine_processes
        self.window._run_post_actions_background = Mock()
        self.master_path, self.database = paths.master_settings, paths.database
        write_json_atomic(self.master_path, self.master)
        self.active = paths.active_settings
        write_json_atomic(self.active, self.master)
        self.before = self.active.read_bytes()
        self.activation = ResumeActivation(self.store, self.active)
        self.service = self.controller.interrupted_queue = prepared_service(self)
        config, _ = self.service.resume_inputs_locked(self.master)
        ctx = self.service.context
        self.activation.activate_locked(ctx.baseline.snapshot_id, ctx.confirmed.resume_run_id,
                                        ctx.current_template_id, config)
        self.temporary = self.active.read_bytes()
        self.protected = {p: p.read_bytes() for p in (self.master_path, self.database)}
        self.process = NS(pid=777, returncode=1, send_signal=Mock(), wait=Mock(side_effect=self.stop_process),
                          poll=lambda: self.process.returncode)
        log = paths.download_task_logs / "DownloadTask_ResumeExit.log"
        marker, review = log.with_suffix(".exit"), log.with_suffix(".review")
        for path in (marker, review, log):
            path.write_text("1\n", encoding="ascii")
        self.run = self.engine.current = EngineRun(
            self.process, datetime.now(), log, (), (), paths.download_task_logs,
            completion_marker=marker, review_control=review,
            resume_run_id=ctx.confirmed.resume_run_id, resume_snapshot_id=ctx.baseline.snapshot_id,
        )
        self.window.queue_current = self.run
        self.window.queue_active = True
        self.window.queue_pending[:] = ["synthetic-later-template"]
        self.controller._download_lifecycle_active = True
        self.service.resume_started(self.run)
        self.window._mark_download_started(self.run)
        self.window._confirm_cancel_all_downloads = Mock(return_value=True)
        self.summary_result = DownloadSummary(0, (), (), (), {}, (), False, False, (),
                                              LocatedNativeLogs((), "synthetic", False), 1)
        self.engine.summarize_finished_run = Mock(return_value=self.summary_result)
        self.window.show()

    def sample_engine_processes(self):
        self.probe_threads.append(get_ident())
        return ProcessProbe(self.probe_state, "synthetic")

    def stop_process(self, **_kwargs):
        self.process.returncode = 1
        return 1

    def pump_until(self, predicate):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Qt callback did not reach its expected state")

    def dispose_window(self):
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        self.window.hide()
        self.window.controller.begin_closing()
        for handler in list(self.window.controller.logger.handlers):
            self.window.controller.logger.removeHandler(handler)
            handler.close()
        self.window.deleteLater()
        self.app.processEvents()

    def assert_files(self, *, restored):
        self.assertEqual(self.active.read_bytes(), self.before if restored else self.temporary)
        self.assertEqual(self.activation.pending(), not restored)
        self.assertEqual({p: p.read_bytes() for p in self.protected}, self.protected)
        self.assertEqual(self.run.completion_marker.exists(), not restored)
        self.assertEqual(self.run.review_control.exists(), not restored)

    def assert_finished_and_close(self):
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        self.assert_files(restored=True)
        self.assertFalse(self.controller._download_lifecycle_active)
        self.assertIsNone(self.window.queue_current)
        self.assertIsNone(self.window._download_lifecycle_identity)
        self.assertFalse(self.window.queue_active)
        self.assertEqual(self.window.queue_pending, [])
        self.assertEqual(self.service.phase, "IDLE")
        self.window._run_post_actions_background.assert_not_called()
        self.assertTrue(self.probe_threads and all(t != get_ident() for t in self.probe_threads))
        self.assertTrue(self.window.close())
        self.assertIs(self.controller.startup_state, StartupState.CLOSING)

    def assert_waiting_for_review(self, *, stopped):
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        self.assert_files(restored=False)
        self.assertTrue(self.controller._download_lifecycle_active)
        self.assertFalse(self.window.queue_active)
        self.assertEqual(self.window.queue_pending, [])
        self.assertEqual((self.service.phase, self.service.stopped), ("REVIEW_REQUIRED", stopped))
        self.assertIs(self.controller.startup_state, StartupState.DEGRADED_READ_ONLY)
        self.assertFalse(MainWindow._resume_ui_state(self.window)[0])
        with self.assertRaises(ControllerError):
            self.controller.require_safe_write()
        self.window._run_post_actions_background.assert_not_called()


class QueueInterruptionCloseoutTests(_QueueCoordinatorFixture):
    window_type = ModernMainWindow

    def setUp(self):
        super().setUp()
        self.window._modern_status_timer.stop()
        self.window.modern_overview._timer.stop()
        self.window.modern_overview._clock_timer.stop()

    def begin_original_interruption(self):
        self.activation.recover_locked(engine_safe=True)
        self.service = self.controller.interrupted_queue = QueueInterruptionService(self.store, self.activation)
        self.service.bind(self.snapshot.templates)
        first, current, _ = self.snapshot.templates
        self.service.context.completed.append(first.template_id)
        document = current.configuration()
        self.run.resume_run_id = self.run.resume_snapshot_id = None
        self.run.planned_accounts = freeze_planned_accounts(document)
        self.run.started_at = datetime.now()
        self.service.bind_run(self.run, document, self.window._download_lifecycle_identity)
        self.run.completion_marker.unlink()
        self.process.returncode = None

        native = self.root / "synthetic-native"
        native.mkdir()
        self.run.native_log_dir = native
        (native / "download.log").write_text(
            f"共有 {self.run.selected_accounts} 个账号的作品等待下载\n"
            "开始处理第 1 个账号\n"
            f"标识：{self.run.planned_accounts[0].mark}\n"
            "筛选处理后作品数量: 1\n"
            "下载视频作品 0 个\n跳过视频作品 1 个\n"
            "下载图集作品 0 个\n跳过图集作品 0 个\n"
            "下载实况作品 0 个\n跳过实况作品 0 个\n",
            encoding="utf-8-sig",
        )
        self.engine.summarize_finished_run = Mock(wraps=type(self.engine).summarize_finished_run.__get__(self.engine))
        self.engine._terminate_process_tree = Mock(side_effect=lambda *_args, **_kwargs: self.stop_process())

        MainWindow._queue_monitor_refresh(self.window)
        self.window.queue_save_interruption_button.click()
        dialog = self.window._interruption_save_dialog
        self.assertTrue(dialog.isVisible())
        dialog.cancel_button.click()
        self.assertTrue(dialog.save_requested)

    def assert_interruption_elapsed_stopped(self, reason):
        self.assertIsNone(self.window.queue_started_at)
        self.assertIsNone(self.window.current_task_started_at)
        labels = (self.window.queue_elapsed_label, self.window.task_elapsed_label)
        elapsed = tuple(label.text() for label in labels)
        for text in elapsed:
            self.assertIn(reason, text)
        self.window._update_elapsed_labels()
        self.assertEqual(tuple(label.text() for label in labels), elapsed)

    def test_original_interruption_rechecks_after_exit_and_previews_before_normal_close(self):
        probe_entered, finish_probe = Event(), Event()

        def probe():
            self.probe_threads.append(get_ident())
            if len(self.probe_threads) == 1:
                probe_entered.set()
                if not finish_probe.wait(15):
                    raise RuntimeError("synthetic stop probe wait expired")
                return ProcessProbe(ProcessProbeState.UNKNOWN, "synthetic first probe")
            if len(self.probe_threads) == 2:
                return ProcessProbe(ProcessProbeState.RUNNING, "synthetic child still exiting")
            return ProcessProbe(ProcessProbeState.SAFE, "synthetic stop verified")

        self.engine.probe_external_running = probe
        self.addCleanup(finish_probe.set)
        self.begin_original_interruption()
        self.pump_until(probe_entered.is_set)
        # The results reader can briefly hold the summary's resource.
        # Use the same retry on the next poll as the running manager.
        self.window.poll_timer.start()
        try:
            self.window._poll_processes()
            self.pump_until(lambda: self.service.deferred is not None)
            self.assertFalse(self.service.archive_started)
        finally:
            self.window.poll_timer.stop()
            finish_probe.set()
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())

        snapshot = self.service.saved
        evidence = self.store.read_final_evidence(snapshot.snapshot_id)
        self.assertEqual(evidence["position"]["last_confirmed_a_number"], 1)
        self.assertEqual(evidence["position"]["completed_template_ids"], [snapshot.templates[0].template_id])
        self.assertEqual(evidence["position"]["current_template_id"], snapshot.templates[1].template_id)
        self.assertEqual(evidence["facts"], [{"task_index": 1, "a_number": 1, "status": "all_skipped"}])
        self.assert_interruption_elapsed_stopped("已中断")
        self.engine._terminate_process_tree.assert_called_once()
        self.engine.summarize_finished_run.assert_called_once()
        self.assertEqual(len(self.probe_threads), 3)
        notice = self.window.queue_interruption_notice
        expected = "原队列已保存且停止已确认，可另选任务；续跑需明确选择快照。"
        self.assertEqual(self.service.phase, "IDLE")
        for page in ("结果看板", "下载队列"):
            self.window.navigate_to_page_label(page)
            for _ in range(3):
                self.window._poll_processes()
            self.assertEqual(notice.text(), expected)

        self.window.queue_resume_saved_button.click()
        dialog = self.window._interruption_resume_dialog
        self.pump_until(lambda: dialog.snapshots.count() == 2)
        item = next(dialog.snapshots.item(row) for row in range(dialog.snapshots.count())
                    if dialog.snapshots.item(row).data(Qt.ItemDataRole.UserRole) == snapshot.snapshot_id)
        dialog.snapshots.setCurrentItem(item)
        self.pump_until(lambda: dialog._view is not None)
        self.assertEqual(dialog._view.plan.position.last_confirmed_a_number, 1)
        self.assertIn("A1", dialog.position.text())
        self.assertIn(snapshot.templates[2].template_id, [item.template_id for item in dialog._view.plan.templates])
        self.assertEqual(notice.text(), expected)
        dialog.reject()
        self.window._poll_processes()
        self.assertEqual(notice.text(), expected)
        self.assert_finished_and_close()

    def test_original_interruption_with_unknown_stop_preserves_snapshot_and_write_gate(self):
        self.probe_state = ProcessProbeState.UNKNOWN
        self.begin_original_interruption()
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        self.window._poll_processes()
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        snapshot = self.service.saved
        self.assertIsNotNone(self.store.load_snapshot(snapshot.snapshot_id))
        with self.assertRaises(ValueError):
            self.store.read_final_evidence(snapshot.snapshot_id)
        self.assertEqual(self.service.phase, "REVIEW_REQUIRED")
        self.assertIn("中断待核对", self.window.queue_interruption_notice.text())
        self.assertTrue(self.controller._download_lifecycle_active)
        self.assertTrue(self.run.review_control.is_file())
        self.assert_interruption_elapsed_stopped("中断待核对")
        self.assertFalse(MainWindow._resume_ui_state(self.window)[0])
        with self.assertRaises(ControllerError):
            self.controller.require_safe_write()
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertEqual({p: p.read_bytes() for p in self.protected}, self.protected)
        self.engine._terminate_process_tree.assert_called_once()
        self.assertEqual(len(self.probe_threads), 4)

    def test_original_interruption_archives_without_inventing_account_on_summary_failure(self):
        self.begin_original_interruption()
        self.engine.summarize_finished_run.side_effect = OSError("synthetic summary failure")
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        self.window._poll_processes()
        self.pump_until(lambda: not self.window.coordinator.has_active_tasks())
        snapshot = self.service.saved
        evidence = self.store.read_final_evidence(snapshot.snapshot_id)
        self.assertIsNone(evidence["position"]["last_confirmed_a_number"])
        self.assertIn("FINAL_LOG_UNRELIABLE", evidence["gaps"])
        self.assertEqual(evidence["facts"], [])
        self.assert_interruption_elapsed_stopped("已中断")
        self.assert_finished_and_close()


class ResumeExitCoordinatorTests(_QueueCoordinatorFixture):
    def setUp(self):
        super().setUp()
        self.engine._terminate_process_tree = Mock(side_effect=lambda *_args, **_kwargs: self.stop_process())

    def test_cancel_when_process_exits_during_confirmation_keeps_gui_responsive_in_lock_wait(self):
        self.process.returncode = None
        self.window._confirm_cancel_all_downloads.side_effect = lambda: bool(self.stop_process())
        entered, tick = Event(), Event()
        lock_threads = []

        @contextmanager
        def observed_lock(path):
            lock_threads.append(get_ident())
            entered.set()
            with critical_section(path):
                yield

        with critical_section(self.controller.paths.lock_file), patch("douk_manager.controller.critical_section", observed_lock):
            self.window._cancel_all_downloads()
            self.pump_until(entered.is_set)
            QTimer.singleShot(0, tick.set)
            self.pump_until(tick.is_set)
            self.assertTrue(self.run._resume_exit_restore.pending)
            self.assertEqual(self.active.read_bytes(), self.temporary)
            with patch("douk_manager.gui.standard_message.information"):
                self.assertFalse(self.window.close())
            self.assertTrue(self.controller._download_lifecycle_active)
            self.assertEqual(len(lock_threads), 1)
            self.assertNotEqual(lock_threads[0], get_ident())
        self.pump_until(lambda: not self.run._resume_exit_restore.pending)
        self.window._poll_processes()
        self.assert_finished_and_close()
        self.process.send_signal.assert_not_called()
        self.engine.summarize_finished_run.assert_called_once()

    def test_abnormal_exit_summary_failure_recovers_before_cleanup_and_closes(self):
        self.engine.summarize_finished_run.side_effect = OSError("synthetic summary failure")
        self.window._poll_processes()
        self.assert_finished_and_close()
        self.engine.summarize_finished_run.assert_called_once()

    def test_abnormal_exit_with_successful_summary_uses_background_restore(self):
        self.window._poll_processes()
        self.assert_finished_and_close()
        self.engine.summarize_finished_run.assert_called_once()

    def test_running_cancel_restores_once_even_when_its_summary_fails(self):
        self.process.returncode = None
        self.engine.summarize_finished_run.side_effect = OSError("synthetic summary failure")
        with patch.object(self.controller, "restore_resume_settings", wraps=self.controller.restore_resume_settings) as restore:
            self.window._cancel_all_downloads()
            self.pump_until(lambda: not self.run._resume_exit_restore.pending)
            self.assertTrue(self.controller._download_lifecycle_active)
            self.assertTrue(self.run.completion_marker.exists())
            self.window._poll_processes()
            self.assert_finished_and_close()
            restore.assert_called_once_with(self.run)
        self.engine._terminate_process_tree.assert_called_once_with(self.process, timeout=15.0, force=True)
        self.process.send_signal.assert_not_called()

    def test_running_cancel_retries_stop_probe_before_restoring_and_closing(self):
        self.process.returncode = None
        observations = []

        def probe():
            self.probe_threads.append(get_ident())
            snapshot = self.active.read_bytes()
            observations.append(snapshot)
            state = ProcessProbeState.RUNNING if len(observations) == 1 else ProcessProbeState.SAFE
            return ProcessProbe(state, "synthetic child shutdown")

        self.engine.probe_external_running = probe
        self.window._cancel_all_downloads()
        self.pump_until(lambda: not self.run._resume_exit_restore.pending)
        self.window._poll_processes()
        self.assert_finished_and_close()
        self.assertEqual(observations, [self.temporary, self.temporary])
        self.assertIn("User cancelled the current batch", self.run.task_log.read_text(encoding="utf-8"))

    def test_summary_removal_during_running_cancel_waits_for_recovery(self):
        self.process.returncode = None
        summarizing, finish_summary = Event(), Event()

        def fail_summary(*_args):
            summarizing.set()
            if not finish_summary.wait(5):
                raise RuntimeError("synthetic summary wait expired")
            raise OSError("synthetic summary failure")

        self.engine.summarize_finished_run.side_effect = fail_summary
        self.addCleanup(finish_summary.set)
        self.window._poll_processes()
        self.pump_until(summarizing.is_set)
        with patch.object(self.controller, "restore_resume_settings", wraps=self.controller.restore_resume_settings) as restore:
            with critical_section(self.controller.paths.lock_file):
                self.window._cancel_all_downloads()
                finish_summary.set()
                self.pump_until(lambda: self.run._resume_exit_restore.finish_reason == "已取消")
                self.assertTrue(self.run._resume_exit_restore.pending)
                self.assertTrue(self.controller._download_lifecycle_active)
                self.assert_files(restored=False)
            self.assert_finished_and_close()
            restore.assert_called_once_with(self.run)

    def test_cancel_after_exit_with_unknown_stop_preserves_transaction_and_markers(self):
        self.probe_state = ProcessProbeState.UNKNOWN
        self.window._cancel_all_downloads()
        self.assert_waiting_for_review(stopped=False)
        self.process.send_signal.assert_not_called()

    def test_abnormal_exit_with_summary_and_restore_failure_keeps_review_state(self):
        self.engine.summarize_finished_run.side_effect = OSError("synthetic summary failure")
        with patch.object(self.activation, "_atomic", side_effect=OSError("synthetic restore failure")):
            self.window._poll_processes()
            self.assert_waiting_for_review(stopped=True)
        self.assertTrue(self.window.close())
        self.assert_files(restored=False)

    def test_rejected_recovery_enters_review_without_writes(self):
        with patch.object(self.window.coordinator, "start", side_effect=TaskRejectedError("synthetic admission denial")):
            self.window._cancel_all_downloads()
        self.assert_waiting_for_review(stopped=False)
        self.assertEqual(self.probe_threads, [])

    def test_other_template_transaction_is_preserved(self):
        self.run.interrupted_template_id = self.snapshot.templates[-1].template_id
        self.window._cancel_all_downloads()
        self.assert_waiting_for_review(stopped=True)


class ResumePostMonitorTests(_QueueCoordinatorFixture):
    window_type = ModernMainWindow
    post_config = {"screenshot_post_mode": "none", "index_post_mode": "none", "cleanup_after_index": False}

    def test_monitor_and_session_follow_the_saved_post_options(self):
        state = self.window._queue_monitor_state
        expected = {"screenshots": "queue", "index": "batch", "cleanup": "batch"}
        self.assertEqual(self.controller.config.screenshot_post_mode, "none")
        self.assertEqual(self.controller.config.index_post_mode, "none")
        self.assertEqual(state.modes, expected)
        with patch.object(self.window, "_append_info") as log:
            for timing in ("batch", "queue"):
                binding = NS(timing=timing, task_id=timing, generation=1, deduplicate_key=timing)
                MainWindow._queue_post_begin(self.window, binding)
                scope = MainWindow._queue_monitor_scope(self.window, binding)
                for stage, mode in expected.items():
                    if mode == timing:
                        state.progress(scope, f"queue_post:{stage}:completed")
                MainWindow._queue_post_settled(self.window, binding, NS(name="SUCCEEDED"))
            MainWindow._queue_monitor_finished(self.window, "已完成")
        self.assertEqual(state.states, dict.fromkeys(expected, "completed"))
        view = self.window.queue_monitor_widget
        self.assertEqual(view.description.text(), "各步骤结果见下方。")
        self.assertTrue(all(label.text() == "已完成" for _, label in view.stage_labels.values()))
        log.assert_not_called()


class C3SavedQueueFacadeTests(C2Fixture):
    def service(self):
        from douk_manager.core.interrupted_evidence import final_evidence
        self.store.publish_final_evidence(self.snapshot.snapshot_id,final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id,summary=summary(),engine_stopped=True))
        return QueueInterruptionService(self.store,self.activation)

    def test_list_preview_cancel_never_changes_master_active_or_original_inputs(self):
        service=self.service()
        before=self.active.read_bytes();original=self.snapshot.fingerprint
        rows=service.list_saved();self.assertEqual(rows[0].snapshot_id,self.snapshot.snapshot_id)
        view=service.preview_saved(rows[0].snapshot_id,self.master)
        self.assertEqual(view.snapshot.snapshot_id,self.snapshot.snapshot_id)
        self.assertEqual(self.snapshot.fingerprint,original);self.assertEqual(self.active.read_bytes(),before)
        self.assertEqual(view.plan.templates[0].configuration()["cookie"],"SYNTHETIC_COOKIE_OLD")
        self.assertFalse(view.plan.templates[0].run_options()["shutdown_after"])

    def test_changed_master_requires_new_preview_and_explicit_pending_choice(self):
        from douk_manager.core.interrupted_queue import InterruptedQueueError
        service=self.service();old=service.preview_saved(self.snapshot.snapshot_id,self.master)
        self.master["accounts_urls"][0]["enable"]=False
        with self.assertRaises(InterruptedQueueError): service.confirm_saved(old,self.master,accepted_pending=True)
        fresh=service.preview_saved(self.snapshot.snapshot_id,self.master)
        with self.assertRaisesRegex(InterruptedQueueError,"PENDING"):
            service.confirm_saved(fresh,self.master,accepted_pending=False)
        confirmed=service.confirm_saved(fresh,self.master,accepted_pending=True)
        self.assertEqual(confirmed.plan.snapshot_id,self.snapshot.snapshot_id)
        self.assertTrue(confirmed.accepted_pending)

    def test_manual_review_is_versioned_bound_and_does_not_turn_post_uncertain_into_completed(self):
        from douk_manager.core.interrupted_queue import RuntimeEvent,InterruptedQueueError
        service=self.service();tid=self.snapshot.templates[0].template_id
        self.store.append_event(self.snapshot.snapshot_id,RuntimeEvent("POST_STATUS",self.snapshot.source_run_id,"RUNNING",None,"queue","index"),expected_revision=0)
        view=service.preview_saved(self.snapshot.snapshot_id,self.master)
        self.assertIn("UNCERTAIN",[s for key,s in view.post_states])
        service.mark_reviewed(self.snapshot.snapshot_id,self.snapshot.source_run_id,tid,expected_revision=view.revision)
        with self.assertRaisesRegex(InterruptedQueueError,"STALE_REVISION"):
            service.mark_reviewed(self.snapshot.snapshot_id,self.snapshot.source_run_id,tid,expected_revision=view.revision)
        self.assertEqual(self.store.post_states(self.snapshot.snapshot_id)[("queue",None,"index")],"UNCERTAIN")
        with self.assertRaisesRegex(InterruptedQueueError,"REVIEW_TARGET_CHANGED"):
            service.mark_reviewed(self.snapshot.snapshot_id,uid(998),tid,expected_revision=2)

    def test_current_parameter_source_is_rechecked_and_custom_does_not_mutate_global(self):
        service=self.service();owner=object.__new__(ManagerController)
        owner.interrupted_queue=service;owner.config=NS(batch_accounts=7,rest_seconds=5)
        owner.tasks=NS(load_master=lambda:self.master);owner._require_runtime_diagnostic=Mock();owner.require_operational_ready=Mock()
        current=owner.preview_saved_queue(self.snapshot.snapshot_id,"current")
        self.assertEqual(current.plan.templates[0].run_options()["rest_seconds"],5)
        owner.config.rest_seconds=6
        with self.assertRaisesRegex(ControllerError,"CURRENT_PARAMETERS_CHANGED"):
            owner.confirm_saved_queue(current)
        custom=owner.preview_saved_queue(self.snapshot.snapshot_id,"custom",{self.snapshot.templates[0].template_id:{"rest_seconds":1}})
        self.assertEqual(custom.plan.templates[0].run_options()["rest_seconds"],1)
        self.assertEqual(owner.config.rest_seconds,6)
        self.assertEqual(owner.preview_saved_queue(self.snapshot.snapshot_id).plan.templates[0].run_options()["rest_seconds"],30)

    def test_running_history_remains_readable_but_cannot_be_resumed_again(self):
        from douk_manager.core.interrupted_queue import RuntimeEvent,InterruptedQueueError
        service=self.service();view=service.preview_saved(self.snapshot.snapshot_id,self.master)
        confirmed=service.confirm_saved(view,self.master,accepted_pending=False)
        service.prepare(confirmed,lambda:self.master)
        self.store.append_event(self.snapshot.snapshot_id,RuntimeEvent("RUN_STATUS",confirmed.resume_run_id,"RUNNING"),expected_revision=self.store.revision(self.snapshot.snapshot_id))
        history=service.preview_saved(self.snapshot.snapshot_id,self.master)
        self.assertEqual(history.state,"HISTORICAL")
        self.assertEqual(history.history[0]["run_id"],confirmed.resume_run_id)
        with self.assertRaisesRegex(InterruptedQueueError,"SUPERSEDED"):
            service.confirm_saved(history,self.master,accepted_pending=False)

    def test_foreign_template_override_is_rejected_without_rebinding(self):
        owner=object.__new__(ManagerController);owner.interrupted_queue=self.service()
        owner._require_runtime_diagnostic=Mock();owner.config=NS(batch_accounts=7,rest_seconds=5)
        with self.assertRaisesRegex(ControllerError,"INVALID_PARAMETER_TEMPLATE"):
            owner.preview_saved_queue(self.snapshot.snapshot_id,"custom",{uid(999):{"rest_seconds":1}})
