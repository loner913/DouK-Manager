"""Cancellation intent, retries and timer ownership with a synthetic process."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from douk_manager.gui import MainWindow, ENGINE_MODE_MONITOR
from douk_manager.queue_monitor import QueueMonitorState
from douk_manager.startup import StartupState


class Queue:
    _cancel_all_downloads = MainWindow._cancel_all_downloads
    _submit_download_stop = MainWindow._submit_download_stop

    def __init__(self):
        self.queue_active = self.queue_shutdown_requested = self.queue_paused = True
        self.queue_cancel_requested = False
        self.queue_pending = [Path('later.json')]
        self.queue_current = NS(running=True, result_review_waiting=False, task_template='synthetic')
        self._download_lifecycle_identity = 'first'
        self._stop_pending_summary = self._stopping_run = self._launch = None
        self._background_bindings = {}
        self.controller = NS(startup_state=StartupState.READY, engine=NS(current=None),
                             cancel_current_download=Mock(return_value=Path('cancel.log')),
                             stop_monitor=Mock())
        self._confirm_cancel_all_downloads = Mock(return_value=True)
        self._submit_background = Mock(return_value=None)
        self._queue_monitor_state = QueueMonitorState()
        self._queue_monitor_finished_reason = ''
        for name in ('queue_cancel_button', 'queue_pause_button', 'queue_shutdown', 'queue_output',
                     '_append_info', '_remove_download_summary', '_finish_cancelled_queue',
                     '_poll_processes', '_update_elapsed_labels', 'queue_monitor_widget',
                     'queue_pause_console', 'diagnostics', 'refresh_all', '_completion_marker_code'):
            setattr(self, name, Mock())


class DownloadStopHandoffTests(unittest.TestCase):
    def setUp(self):
        self.w = Queue()
        self.download = self.w.queue_current

    def test_rejected_stop_preserves_intent_and_natural_exit_cancels(self):
        w = self.w
        w._cancel_all_downloads()
        self.assertTrue(w.queue_cancel_requested)
        self.assertEqual(w.queue_pending, [])
        self.assertFalse(w.queue_paused or w.queue_shutdown_requested)
        w.queue_shutdown.setChecked.assert_called_once_with(False)
        self.assertIn('停止请求未能提交', w._append_info.call_args.args[1])
        self.assertTrue(MainWindow._can_request_queue_cancel(w))
        MainWindow._queue_monitor_refresh(w)
        self.assertEqual(w.queue_monitor_widget.render.call_args.kwargs['status'], '停止未确认')
        self.download.running = False
        self.assertFalse(MainWindow._can_request_queue_cancel(w))
        MainWindow._finish_run_after_summary(w, self.download, NS(normal_exit=True))
        w._finish_cancelled_queue.assert_called_once_with(self.download)
        w.controller.cancel_current_download.assert_not_called()

    def test_manual_retry_owns_one_stop_and_rejects_duplicate_click(self):
        w = self.w
        w._cancel_all_downloads()
        old = w._submit_background.call_args.kwargs
        w._submit_background.return_value = 'new-stop'
        w._cancel_all_downloads()
        self.assertIs(w._stopping_run, self.download)
        old['on_removed']()
        self.assertIs(w._stopping_run, self.download)
        w._cancel_all_downloads()
        self.assertEqual(w._confirm_cancel_all_downloads.call_count, 2)
        self.assertEqual(w._submit_background.call_count, 2)
        w.queue_shutdown.setChecked.assert_called_once_with(False)
        spec, action = w._submit_background.call_args.args
        self.assertEqual(spec.task_type, 'download_stop')
        callbacks = w._submit_background.call_args.kwargs
        callbacks['on_success'](action(None))
        w.controller.cancel_current_download.assert_called_once_with(self.download)
        self.download.running = False
        callbacks['on_removed']()
        self.assertTrue(w.queue_cancel_requested)
        self.assertFalse(MainWindow._can_request_queue_cancel(w))
        w._poll_processes.assert_called_once()

    def test_unrelated_gate_refresh_does_not_reopen_pause_or_duplicate_stop(self):
        w = self.w
        w._cancel_all_downloads()
        for retry in (True, False):
            if not retry:
                w._submit_background.return_value = 'in-flight'
                w._cancel_all_downloads()
            w.queue_pause_button.setEnabled(True)
            w.queue_cancel_button.setEnabled(True)
            MainWindow._sync_pending_cancel_controls(w)
            w.queue_pause_button.setEnabled.assert_called_with(False)
            w.queue_cancel_button.setEnabled.assert_called_with(retry)
            MainWindow._toggle_queue_pause(w)
            self.assertFalse(w.queue_paused)

    def test_unconfirmed_stop_releases_pending_summary_once(self):
        w = self.w
        w._submit_background.return_value = 'stop'
        w._cancel_all_downloads()
        callback = w._submit_background.call_args.kwargs['on_removed']
        summary = w._stop_pending_summary = object()
        callback()
        callback()
        self.assertIn('未确认进程退出', w._append_info.call_args.args[1])
        self.assertTrue(w.queue_cancel_requested and MainWindow._can_request_queue_cancel(w))
        w._remove_download_summary.assert_called_once_with(summary)
        self.assertIsNone(w._stop_pending_summary)

    def test_retry_cannot_cross_run_lifecycle_or_closing(self):
        w = self.w
        w._cancel_all_downloads()
        w.queue_current = NS(running=True)
        w._cancel_all_downloads()
        w.queue_current = self.download
        w._download_lifecycle_identity = 'next'
        w._cancel_all_downloads()
        w._download_lifecycle_identity = 'first'
        w.controller.startup_state = StartupState.CLOSING
        w._cancel_all_downloads()
        w._submit_background.assert_called_once()

    def test_exit_while_confirming_retry_cannot_stop_another_run(self):
        w = self.w
        w._cancel_all_downloads()
        def exit_before_answer():
            self.download.running = False
            return True
        w._confirm_cancel_all_downloads.side_effect = exit_before_answer
        w._cancel_all_downloads()
        w._submit_background.assert_called_once()
        self.assertTrue(w.queue_cancel_requested)

    def test_launch_and_stop_refresh_display_without_polling_engine(self):
        w = self.w
        w._queue_monitor_finished_reason = '已完成'
        w.controller.engine.current = NS(mode=ENGINE_MODE_MONITOR, running=False)
        w._launch = NS(cancelled=Event())
        w.queue_current = None
        with patch.object(MainWindow, '_account_progress_poll') as progress:
            for expected in ('正在准备下载', '正在取消准备', '正在停止下载'):
                if expected == '正在取消准备':
                    w._launch.cancelled.set()
                if expected == '正在停止下载':
                    w._launch = None
                    w.queue_current = w._stopping_run = self.download
                MainWindow._poll_processes(w)
                self.assertEqual(w.queue_monitor_widget.render.call_args.kwargs['status'], expected)
            self.assertEqual(w._update_elapsed_labels.call_count, 3)
            self.assertEqual(w.diagnostics.check_automatic.call_count, 3)
            self.assertEqual(w.queue_monitor_widget.render.call_count, 3)
            progress.assert_not_called()
            w.controller.stop_monitor.assert_not_called()
            w._completion_marker_code.assert_not_called()
            w._stopping_run = None
            w.queue_current = None
            w.queue_active = False
            MainWindow._poll_processes(w)
            w.controller.stop_monitor.assert_called_once()
            progress.assert_called_once_with(w)

    def test_resume_restore_retains_exclusive_ownership(self):
        self.download._resume_exit_restore = NS(pending=True)
        MainWindow._poll_processes(self.w)
        self.w.diagnostics.check_automatic.assert_not_called()
        self.w._completion_marker_code.assert_not_called()
        self.w.queue_monitor_widget.render.assert_not_called()
