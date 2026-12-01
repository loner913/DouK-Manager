from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from douk_manager.config import AppConfig
from douk_manager.core.backup import BackupService
from douk_manager.core.download_progress import DownloadProgressSnapshot
from douk_manager.core.download_summary import PlannedAccount
from douk_manager.core.engine import EngineRun, EngineService, ENGINE_MODE_MONITOR
from tests.helpers import make_test_paths


def make_run(paths, total=10):
    directory=paths.volume/'Log'; directory.mkdir(parents=True,exist_ok=True)
    return EngineRun(Mock(poll=Mock(return_value=None)),datetime.now(),paths.logs/'task.log',
        tuple(PlannedAccount(i,i,f'A{i}') for i in range(1,total+1)),(),directory)


class ProgressIntegrationTests(unittest.TestCase):
    def test_real_engine_run_uses_existing_total_and_its_own_cursor(self):
        with TemporaryDirectory() as directory:
            paths=make_test_paths(Path(directory),0); service=EngineService(paths,AppConfig(),BackupService(paths)); run=make_run(paths)
            (run.native_log_dir/'run.log').write_text('共有 10 个账号的作品等待下载\n开始处理第 3 个账号\n用户已中止下载\n',encoding='utf-8')
            self.assertEqual(service.sample_download_progress(run).completed,2)
            # Progress consumption must not consume the original stop detector's bytes.
            with patch.object(service,'_EXPLICIT_INTERRUPTION_MARKERS',('用户已中止下载',)):
                self.assertTrue(service.detect_interruption(run))
                self.assertTrue(service.detect_interruption(run))
            self.assertEqual(service.sample_download_progress(run).completed,2)

    def test_locked_gui_poll_returns_cache_without_waiting_or_reading(self):
        with TemporaryDirectory() as directory:
            paths=make_test_paths(Path(directory),0); service=EngineService(paths,AppConfig(),BackupService(paths)); run=make_run(paths)
            run._progress_snapshot=DownloadProgressSnapshot(10,completed=2)
            run._progress_lock.acquire()
            try:
                with patch.object(Path,'open',side_effect=AssertionError('must not read')):
                    self.assertIs(service.sample_download_progress(run),run._progress_snapshot)
                    service.release_download_progress(run)
            finally: run._progress_lock.release()
            self.assertTrue(run._progress_released)

    def test_listener_does_not_sample_and_release_does_not_restart_sampler(self):
        with TemporaryDirectory() as directory:
            paths=make_test_paths(Path(directory),0); service=EngineService(paths,AppConfig(),BackupService(paths)); run=make_run(paths)
            run.mode=ENGINE_MODE_MONITOR
            self.assertIsNone(service.sample_download_progress(run))
            run.mode='batch'; before=service.sample_download_progress(run); service.release_download_progress(run)
            self.assertIs(service.sample_download_progress(run),before)
            self.assertTrue(run._progress_sampler.closed)

    def test_next_run_resets_and_old_cached_snapshot_cannot_replace_current(self):
        from douk_manager.gui import MainWindow
        with TemporaryDirectory() as directory:
            paths=make_test_paths(Path(directory),0); first=make_run(paths); second=make_run(paths,5)
            owner=SimpleNamespace(controller=SimpleNamespace(config=AppConfig()),queue_current=first)
            MainWindow._account_progress_begin(owner,first)
            first._progress_snapshot=DownloadProgressSnapshot(10,completed=4)
            MainWindow._account_progress_pull(owner,first)
            self.assertEqual(owner._account_progress_snapshot.completed,4)
            owner.queue_current=second; MainWindow._account_progress_begin(owner,second)
            MainWindow._account_progress_pull(owner,first)
            self.assertEqual((owner._account_progress_snapshot.planned,owner._account_progress_snapshot.completed),(5,0))

    def test_final_background_drain_reconciles_account_terminal_with_summary(self):
        with TemporaryDirectory() as directory:
            paths=make_test_paths(Path(directory),0); service=EngineService(paths,AppConfig(),BackupService(paths)); run=make_run(paths,1)
            run.task_log.parent.mkdir(parents=True,exist_ok=True); run.task_log.write_text('',encoding='utf-8')
            (run.native_log_dir/'run.log').write_text('共有 1 个账号的作品等待下载\n开始处理第 1 个账号\n标识：A1\n筛选处理后作品数量: 0\n程序共处理 1 个账号，成功 1 个，失败 0 个',encoding='utf-8')
            run.process.poll.return_value=0
            summary=service.summarize_finished_run(run,0,datetime.now())
            self.assertEqual(run._progress_snapshot.completed,summary.started_count)
            self.assertTrue(run._progress_snapshot.finished)
            before=run.task_log.read_bytes()
            self.assertIs(service.summarize_finished_run(run,0,datetime.now()),summary)
            self.assertEqual(run.task_log.read_bytes(),before)
