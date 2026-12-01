from dataclasses import replace
from datetime import datetime
from pathlib import Path
import unittest
from douk_manager.core.download_summary import AccountStatus
from douk_manager.core.result_history import AccountHistoryRow, DownloadTaskHistory, ResultPageSnapshot
from douk_manager.ui.pages.download_results_presentation import project_result_detail, result_identity


def sample_snapshot():
    ended = datetime(2026, 10, 28, 12, 34, 56)
    first = AccountHistoryRow(Path('synthetic/one.log'), 'one.json', ended, 7, AccountStatus.DOWNLOADED, True)
    second = replace(first, task_log=Path('synthetic/two.log'), task_template='two.json',
                     status=AccountStatus.ERROR, completed_with_anomaly=False)
    runs = (DownloadTaskHistory(first.task_log, first.task_template, ended, 0, True, True, (first,), True),
            DownloadTaskHistory(second.task_log, second.task_template, ended, 1, False, False, (second,), False))
    return ResultPageSnapshot(runs, (first, second), 1)


class DownloadResultsPresentationTests(unittest.TestCase):
    def test_same_A_in_different_logs_keeps_its_own_evidence(self):
        snapshot = sample_snapshot()
        one, two = [project_result_detail(row, snapshot, str(row.status)) for row in snapshot.rows]
        self.assertNotEqual(one.identity, two.identity)
        self.assertEqual((one.complete, one.reliable, one.exit_code), (True, True, 0))
        self.assertEqual((two.complete, two.reliable, two.exit_code), (False, False, 1))

    def test_end_time_is_part_of_parent_and_row_identity(self):
        snapshot = sample_snapshot()
        row = replace(snapshot.rows[0], ended_at=datetime(2026, 10, 29, 1))
        detail = project_result_detail(row, snapshot, '历史结果')
        self.assertNotEqual(result_identity(row), result_identity(snapshot.rows[0]))
        self.assertIsNone(detail.complete)

    def test_missing_parent_preserves_unknown_instead_of_success(self):
        snapshot = sample_snapshot()
        detail = project_result_detail(snapshot.rows[0], replace(snapshot, runs=()), '有新作品下载')
        self.assertEqual((detail.complete, detail.reliable, detail.exit_code), (None, None, None))

    def test_ambiguous_parent_does_not_choose_one_arbitrarily(self):
        snapshot = sample_snapshot()
        duplicate = replace(snapshot.runs[0], exit_code=99)
        detail = project_result_detail(snapshot.rows[0], replace(snapshot, runs=(*snapshot.runs, duplicate)), '结果')
        self.assertIsNone(detail.exit_code)
        self.assertIsNone(detail.reliable)

    def test_unknown_completion_and_exit_are_distinct_from_false_and_zero(self):
        snapshot = sample_snapshot()
        run = replace(snapshot.runs[0], complete=None, reliable=False, exit_code=None)
        detail = project_result_detail(snapshot.rows[0], replace(snapshot, runs=(run,)), '结果')
        self.assertIsNone(detail.complete)
        self.assertIs(detail.reliable, False)
        self.assertIsNone(detail.exit_code)

    def test_anomaly_is_independent_and_no_historical_fields_are_invented(self):
        snapshot = sample_snapshot()
        detail = project_result_detail(snapshot.rows[0], snapshot, '有新作品下载')
        self.assertTrue(detail.anomaly)
        self.assertEqual(detail.status, '有新作品下载')
        self.assertFalse(hasattr(detail, 'historical_url'))
        self.assertFalse(hasattr(detail, 'file_count'))

    def test_full_text_and_unrecorded_template_are_preserved_without_IO(self):
        snapshot = sample_snapshot()
        row = replace(snapshot.rows[0], task_template='', task_log=Path('does-not-exist') / ('很长_<名称>_' * 40 + '.log'))
        detail = project_result_detail(row, snapshot, '旧日志状态')
        self.assertEqual(detail.source, str(row.task_log))
        self.assertEqual(detail.template, '日志未记录')
