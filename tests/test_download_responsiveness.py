"""Deterministic concurrency and log-boundary contracts, with no real engine."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest import TestCase
from unittest.mock import Mock, patch

from douk_manager.config import AppConfig
from douk_manager.controller import ControllerError, ManagerController
from douk_manager.core.backup import BackupService
from douk_manager.core.download_launch import DownloadLaunch, check_launch_cancelled
from douk_manager.core.download_progress import ProgressParser
from douk_manager.core.download_summary import NativeLogSegment, snapshot_native_logs
from douk_manager.core.engine import EngineRun, EngineService
from douk_manager.core.interruption_probe import InterruptionProbe
from douk_manager.core.log_scan_budget import LogScanBudget
from douk_manager.core import log_scan_budget
from douk_manager.core.log_stats import _scan_segments, LogStatsReadError
from tests.helpers import make_test_paths


class LiveLogTests(TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.paths = make_test_paths(Path(home.name), 0)
        self.directory = self.paths.volume / "Log"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "one.log"
        self.probe = InterruptionProbe(())

    def scan(self):
        return self.probe.scan(self.directory, EngineService._EXPLICIT_INTERRUPTION_MARKERS)

    def test_no_rescan_or_prior_task_marker(self):
        self.path.write_bytes(b"previous: Ctrl+C\n")
        self.probe = InterruptionProbe(snapshot_native_logs(self.directory))
        with self.path.open("ab") as stream:
            stream.write("下载中断，正在重试\n".encode())
        self.assertFalse(self.scan())
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file read")):
            for _ in range(5):
                self.assertFalse(self.scan())

    def test_new_stop_spans_both_chunk_and_utf8_boundary(self):
        data = "用户主动中断".encode()
        self.path.write_bytes(b"-" * (65536 - 5) + data[:7])
        self.assertFalse(self.scan())
        with self.path.open("ab") as stream:
            stream.write(data[7:])
        self.assertTrue(self.scan())

    def test_interruption_scan_checks_budget_at_each_block(self):
        marker = "用户主动中断".encode()
        self.path.write_bytes(b"-" * (2 * 65536 - 5) + marker)

        with patch.object(LogScanBudget, "checkpoint") as checkpoint:
            self.assertTrue(self.scan())

        self.assertEqual(checkpoint.call_count, 3)

    def test_different_logs_do_not_complete_each_others_partial_markers(self):
        self.path.write_bytes(b"keyboardinter")
        (self.directory / "two.log").write_bytes(b"rupt")
        self.assertFalse(self.scan())
        with self.path.open("ab") as stream:
            stream.write(b"RUPT")
        self.assertTrue(self.scan())

    def test_rename_preserves_prior_task_boundary_and_new_file_starts_at_zero(self):
        self.path.write_bytes(b"Ctrl+Break\n" + b"x" * 500)
        self.probe = InterruptionProbe(snapshot_native_logs(self.directory))
        self.path.rename(self.directory / "rotated.log")
        self.path.write_bytes(b"no stop")
        self.assertFalse(self.scan())
        with self.path.open("ab") as stream:
            stream.write(b"CTRL+C")
        self.assertTrue(self.scan())

    def test_replacement_does_not_join_history_to_new_bytes(self):
        self.path.write_bytes(b"KEYBOARDINTER")
        self.assertFalse(self.scan())
        replacement = self.directory / "replace.tmp"
        replacement.write_bytes(b" " * 13 + b"RUPT")
        replacement.replace(self.path)
        self.assertFalse(self.scan())
        self.path.write_bytes(b"ctrl+c")
        self.assertTrue(self.scan())

    def test_temporary_open_error_does_not_advance_offset(self):
        self.path.write_bytes(b"retry")
        self.assertFalse(self.scan())
        with self.path.open("ab") as stream:
            stream.write(b"ctrl+break")
        with patch.object(Path, "open", side_effect=PermissionError):
            self.assertFalse(self.scan())
        self.assertTrue(self.scan())

    def test_slow_reader_never_runs_on_caller_and_ticks_coalesce(self):
        engine = EngineService(self.paths, AppConfig(), BackupService(self.paths))
        self.addCleanup(engine._live_reader.shutdown)
        run = EngineRun(Mock(), datetime.now(), self.paths.logs / "test.log", (), (), self.directory)
        ready, resume = Event(), Event()
        caller = get_ident()

        def slow(_run):
            self.assertNotEqual(caller, get_ident())
            ready.set()
            self.assertTrue(resume.wait(3))
            return True

        with patch.object(engine, "detect_interruption", side_effect=slow) as probe:
            try:
                self.assertFalse(engine.poll_live_log(run))
                self.assertTrue(ready.wait(2))
                pending = run._live_read
                for _ in range(30):
                    self.assertFalse(engine.poll_live_log(run))
                    self.assertIs(run._live_read, pending)
            finally:
                resume.set()
            self.assertTrue(pending.result(timeout=3))
            self.assertTrue(engine.poll_live_log(run))
            probe.assert_called_once_with(run)


class LogProcessingTests(TestCase):
    def test_worker_yields_only_when_due_and_never_on_caller(self):
        def exercise():
            budget = LogScanBudget()
            budget.checkpoint()
            budget.checkpoint()
            budget.checkpoint()

        with (patch.object(log_scan_budget, "_paint_until", 0.0),
              patch.object(log_scan_budget, "sleep") as pause):
            with patch("douk_manager.core.log_scan_budget.monotonic", return_value=0):
                exercise()
            pause.assert_not_called()
            with patch("douk_manager.core.log_scan_budget.monotonic",
                       side_effect=[0, 0.001, 0.007, 0.008, 0.009]):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(exercise).result(timeout=3)
            pause.assert_called_once()

    def test_page_change_handoff_is_bounded_and_expires_without_ack(self):
        def scan():
            budget = LogScanBudget()
            budget.checkpoint()
            budget.checkpoint()

        with (patch.object(log_scan_budget, "_paint_until", 0.0),
              patch.object(log_scan_budget, "sleep") as pause,
              patch.object(log_scan_budget, "monotonic",
                           side_effect=[1.0, 1.0, 1.002, 1.035, 1.045, 1.046])):
            log_scan_budget.note_page_change()
            pause.assert_not_called()
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(scan).result(timeout=2)
            self.assertEqual(pause.call_count, 2)
            self.assertAlmostEqual(pause.call_args_list[0].args[0], 0.033)
            self.assertEqual(pause.call_args_list[1].args[0], 0.001)

    def test_duplicate_activity_reuses_snapshot_but_same_tick_counts_change(self):
        parser = ProgressParser(2)
        parser.line("共有 2 个账号的作品等待下载", 10)
        before = parser.value
        parser.line("ordinary output", 10)
        self.assertIs(parser.value, before)
        parser.line("开始处理第 2 个账号", 10)
        self.assertEqual((parser.value.current, parser.value.completed), (2, 1))
        parser.line("ordinary output", 11)
        self.assertEqual(parser.value.last_activity, 11)

    def test_log_statistics_chunked_utf8_and_limits(self):
        with TemporaryDirectory() as home:
            path = Path(home) / "sample.log"
            raw = "\ufeff开始\r\n第二条\n\n最后一条\n".encode()
            path.write_bytes(raw)
            segment = NativeLogSegment(path, 0, len(raw))
            for size in (1, 2, 4, 8, 65536):
                with self.subTest(size=size), patch("douk_manager.core.log_stats._READ_CHUNK_SIZE", size):
                    seen = []
                    result = _scan_segments((segment,), seen.append)
                    self.assertEqual(seen, ["开始", "第二条", "", "最后一条"])
                    self.assertEqual(result, (4, len(raw), False, ""))
                    seen.clear()
                    result = _scan_segments((segment,), seen.append, max_lines=2)
                    self.assertEqual(seen, ["开始", "第二条"])
                    self.assertEqual(result[2:], (True, "line_limit"))
            path.write_bytes(raw[:-1])
            with self.assertRaises(LogStatsReadError):
                _scan_segments((NativeLogSegment(path, 0, len(raw)-1),), seen.append)

    def test_stats_cancel_during_single_large_chunk(self):
        with TemporaryDirectory() as home:
            path = Path(home) / "sample.log"
            path.write_bytes(b"row\n" * 1500)
            seen = []
            def check():
                if len(seen) >= 256:
                    raise InterruptedError
            context = Mock(raise_if_cancelled=check)
            with self.assertRaises(InterruptedError):
                _scan_segments((NativeLogSegment(path, 0, path.stat().st_size),),
                               seen.append, context=context)
            self.assertEqual(len(seen), 256)


class LaunchProtectionTests(TestCase):
    def test_only_owning_worker_may_prepare_and_context_resets(self):
        controller = ManagerController.__new__(ManagerController)
        launch = controller._download_preparing = DownloadLaunch()
        with self.assertRaises(ControllerError):
            controller.require_download_lifecycle_idle()
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(launch.execute, controller.require_download_lifecycle_idle).result(timeout=2)
            self.assertFalse(worker.submit(launch.owns_current_context).result(timeout=2))
        controller._download_lifecycle_active = True
        with self.assertRaises(ControllerError):
            launch.execute(controller.require_download_lifecycle_idle)

    def test_cancel_before_start_and_during_prepare(self):
        launch = DownloadLaunch()
        launch.cancelled.set()
        start = Mock()
        with self.assertRaises(RuntimeError):
            launch.execute(start)
        start.assert_not_called()
        other = DownloadLaunch()
        with self.assertRaises(RuntimeError):
            other.execute(lambda: (other.cancelled.set(), check_launch_cancelled()))
        check_launch_cancelled()

