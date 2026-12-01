from dataclasses import replace
from types import SimpleNamespace
import unittest

from douk_manager.core.download_summary import AccountStatus
from douk_manager.ui.pages.overview_presentation import (
    METRIC_EXPLANATIONS, attention_status, composition,
)


def sample(**changes):
    values = dict(main_status_counts=tuple(zip(AccountStatus, (960, 120, 55, 20, 20, 5))),
                  started_count=1180, details_complete=True)
    values.update(changes)
    return SimpleNamespace(**values)


class OverviewLocalPresentationTests(unittest.TestCase):
    def test_six_states_reconcile_percent_and_do_not_add_extra(self):
        snapshot = sample(completed_with_anomaly_count=17, pre_start_error_count=2, not_started_count=18)
        result = composition(snapshot)
        self.assertEqual(result.total, 1180)
        self.assertEqual(sum(row.count for row in result.rows), 1180)
        self.assertEqual(result.rows[0].ratio, "81.4%")
        self.assertTrue(all(row.enabled for row in result.rows))

    def test_zero_categories_hidden_but_known_empty_total_stays_zero(self):
        result = composition(sample(main_status_counts=tuple(zip(AccountStatus, (0,) * 6)), started_count=0))
        self.assertTrue(result.valid)
        self.assertEqual(result.total, 0)
        self.assertEqual(result.rows, ())

    def test_unknown_is_not_zero_or_clickable(self):
        counts = list(sample().main_status_counts)
        counts[2] = (AccountStatus.NO_ELIGIBLE_WORKS, None)
        result = composition(sample(main_status_counts=tuple(counts)))
        self.assertFalse(result.valid)
        self.assertIsNone(result.total)
        self.assertIsNone(result.rows[2].count)
        self.assertTrue(all(row.ratio == "—" and not row.enabled for row in result.rows))

    def test_mismatch_and_incomplete_details_disable_jump(self):
        for snapshot in (sample(started_count=1200), sample(details_complete=False)):
            self.assertFalse(any(row.enabled for row in composition(snapshot).rows))

    def test_missing_task_has_no_invented_evidence(self):
        result = composition(None)
        self.assertFalse(result.valid)
        self.assertEqual(result.rows, ())
        self.assertIsNone(result.total)

    def test_extra_flag_preserves_primary_status(self):
        self.assertEqual(attention_status(SimpleNamespace(status=AccountStatus.ERROR, completed_with_anomaly=True)),
                         ("error", "处理异常", True))
        self.assertEqual(attention_status(SimpleNamespace(status=AccountStatus.DOWNLOADED, completed_with_anomaly=True)),
                         ("downloaded", "有新作品", True))

    def test_help_explains_existing_failure_file_and_current_watch_sources(self):
        self.assertEqual(len(METRIC_EXPLANATIONS), 6)
        self.assertIn("五个主状态之和", METRIC_EXPLANATIONS["complete"][1])
        self.assertIn("不能用成功账号数推算", METRIC_EXPLANATIONS["anomaly"][1])
        self.assertIn("不随所选任务变化", METRIC_EXPLANATIONS["not_started"][1])
