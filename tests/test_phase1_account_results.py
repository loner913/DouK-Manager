import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from douk_manager.core.backup import BackupService
from douk_manager.config import AppConfig
from douk_manager.core.engine import EngineError, EngineService
from douk_manager.core.download_summary import (
    AccountStatus, PlannedAccount, format_summary_for_task_log, format_summary_for_ui,
    locate_native_logs, parse_download_summary,
)
from douk_manager.core.json_store import read_json, write_json_atomic
from douk_manager.core.result_history import ResultHistoryService
from douk_manager.core.result_dashboard import ResultDashboardService
from douk_manager.core.task_dates import TaskDateError, date_groups
from douk_manager.core.queue_resume_plan import build_resume_plan, confirm_resume_plan
from douk_manager.core.interrupted_queue import freeze_json
from tests.test_interrupted_queue import make_master, make_snapshot, within, uid
from douk_manager.core.settings_tasks import EarliestRule, SettingsTaskError, SettingsTaskService
from tests.helpers import make_test_paths


def totals(download, skip, gap=0):
    return [
        f"筛选处理后作品数量: {download + skip + gap}",
        f"下载视频作品 {download} 个", f"跳过视频作品 {skip} 个",
        "下载图集作品 0 个", "跳过图集作品 0 个",
        "下载实况作品 0 个", "跳过实况作品 0 个",
    ]


PRIVATE = "[WARNING]: 该账号为私密账号，需要使用登录后的 Cookie"


class PhaseOne(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def parse(self, blocks, *, count=None, before=()):
        count = count or len(blocks)
        lines = [f"共有 {count} 个账号的作品等待下载", *before]
        for n, block in enumerate(blocks, 1):
            lines.extend([f"开始处理第 {n} 个账号", *block])
        path = self.root / "synthetic.log"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        now = datetime.now()
        plan = tuple(PlannedAccount(n, n, f"A{n}") for n in range(1, count + 1))
        located = locate_native_logs((), self.root, now, now, count, plan)
        return parse_download_summary(plan, located, 0)

    def test_private_and_completed_in_both_orders(self):
        for items in ([PRIVATE, *totals(1, 17)], [*totals(1, 17), PRIVATE]):
            s = self.parse([["标识：A1", *items], [PRIVATE]])
            self.assertEqual(s.numbers_for(AccountStatus.DOWNLOADED), (1,))
            self.assertEqual(s.numbers_for(AccountStatus.PRIVATE), (2,))

    def record(self, summary, when, tag):
        logs = self.root / "tasks"
        logs.mkdir(exist_ok=True)
        path = logs / f"DownloadTask_{tag}.log"
        path.write_text(f"[{when:%Y-%m-%d %H:%M:%S}] Started；Task template: sample.json\n"
                        + format_summary_for_task_log(summary, when), encoding="utf-8")
        return path

    def test_private_conflict_and_retry_recovery(self):
        s = self.parse([
            ["标识：A1", PRIVATE, *totals(0, 3)],
            ["标识：A2", PRIVATE, "开始提取作品数据", *totals(0, 0)],
            ["标识：A3", "[WARNING]: 正在进行第 1 次重试", *totals(1, 0)],
            ["标识：A4", *totals(1, 0), "[WARNING]: 请求超时"],
        ])
        self.assertEqual(s.numbers_for(AccountStatus.ALL_SKIPPED), (1,))
        self.assertEqual(s.numbers_for(AccountStatus.NO_ELIGIBLE_WORKS), (2,))
        self.assertEqual(s.completed_with_anomaly, (1, 2, 3))
        self.assertEqual(s.numbers_for(AccountStatus.ERROR), (4,))
        self.assertEqual(s.numbers_for(AccountStatus.PRIVATE), ())

    def test_six_synthetic_rounds(self):
        for count, accounts, gaps, downloaded, skipped in (
            (100, 3, 3, 46, 322), (100, 0, 0, 3, 367), (100, 0, 0, 0, 370),
            (100, 2, 3, 61, 323), (100, 1, 2, 1, 385), (500, 20, 23, 542, 2085),
        ):
            with self.subTest(downloaded=downloaded):
                blocks = synthetic_round(count, accounts, gaps, downloaded, skipped)
                s = self.parse(blocks)
                self.assertEqual(s.actual_started, count)
                works = [o.works for o in s.started_outcomes if o.works]
                self.assertEqual(sum(w.downloaded for w in works), downloaded)
                self.assertEqual(sum(w.skipped for w in works), skipped)
                self.assertEqual(sum(w.gap for w in works), gaps)
                self.assertEqual(sum(bool(w.gap) for w in works), accounts)
                if count == 500:
                    self.assertEqual(len(s.numbers_for(AccountStatus.ERROR)), 24)
                    self.assertEqual(sum(bool(w.downloaded and w.gap) for w in works), 18)
                    self.assertIn("有新增的账号（含部分下载）：至少 167", format_summary_for_ui(s))

    def test_ambiguous_and_missing_identity_round_trip(self):
        for missing in (3, 13):
            blocks = [[f"标识：A{n}", *totals(0, 1)] for n in range(1, 101 - missing)]
            s = self.parse(blocks + [["[ERROR]: 响应异常"]] * missing)
            path = self.record(s, datetime.now(), str(missing))
            snapshot = ResultDashboardService(path.parent).selected_task(path)
            self.assertEqual(snapshot.started_count, 100)
            self.assertEqual(len(snapshot.account_rows), 100 - missing)
            self.assertFalse(snapshot.details_complete or snapshot.reliable)
            self.assertFalse(ResultHistoryService.parse(path).details_complete)
            self.assertIn(f"身份待核对：{missing}", snapshot.evidence_lines)

    def test_repeated_start_not_counted_twice_or_skipped(self):
        s = self.parse([[PRIVATE]], before=["开始处理第 1 个账号", PRIVATE])
        self.assertEqual(s.started_text, "至少 1")
        self.assertFalse(s.started_outcomes or s.reliable)
        s = self.parse([[PRIVATE]], before=["共有 1 个账号的作品等待下载"])
        self.assertEqual(s.started_text, "未确认")
        self.assertNotIn("账号明细版本", format_summary_for_task_log(s, datetime.now()))

    def test_failure_deduplicated_and_incomplete_totals(self):
        failure = "[ERROR]: 视频下载地址解析失败: 作品 123 无可用地址"
        stats = totals(5, 4, 1)
        s = self.parse([
            ["标识：A1", stats[0], failure, failure, *stats[1:]],
            ["标识：A2", stats[0], "[ERROR]: 下载中断", *stats[1:]],
            ["标识：A3", *stats[:-1]],
        ])
        self.assertEqual(s.numbers_for(AccountStatus.ERROR), (1, 2))
        self.assertEqual(s.numbers_for(AccountStatus.INTERRUPTED), (3,))
        self.assertEqual([o.works.failed for o in s.started_outcomes], [1, 0, 0])
        self.assertIsNone(s.started_outcomes[2].works.gap)
        path = self.record(s, datetime.now(), "gap")
        self.assertIn("部分下载", ResultHistoryService.parse(path).account_rows[0].work_note)
        row = ResultDashboardService(path.parent).selected_task(path).account_rows[0]
        self.assertIn("明确失败 1", row.work_note)

    def test_uncertain_does_not_extend_expiry(self):
        first = datetime(2026, 12, 18, 12)
        path = self.record(self.parse([[PRIVATE]]), first, "one")
        self.record(self.parse([["标识：A1", "[WARNING]: 请求超时"]]), first + timedelta(days=1), "two")
        history = ResultHistoryService(path.parent)
        limit = first + timedelta(days=3)
        def decision(when):
            return history.classify_private_reference((1,), 3, now=when)[0]
        self.assertEqual(decision(limit).category, "recent_private")
        self.assertIn("未延长", decision(limit).source_text)
        self.assertNotEqual(decision(limit + timedelta(seconds=1)).category, "recent_private")
        self.record(self.parse([["标识：A1", PRIVATE, *totals(1, 2)]]), limit, "three")
        self.assertEqual(decision(limit).category, "recent_non_private")

    def test_dates_resolved_at_execution_and_legacy_preserved(self):
        rows = [{"earliest": 1.5}, {"earliest": 30, "latest": "2028/03/30"}]
        dates = date_groups(rows, [1, 2], today=date(2028, 3, 1))
        self.assertIn("2028/02/29", dates[0])
        self.assertIn("2028/02/29", dates[1])
        self.assertIn("2028/03/01", date_groups(rows, [1], today=date(2028, 3, 2))[0])
        self.assertEqual(EarliestRule.from_text("2028/02/29").value, "2028/02/29")
        with self.assertRaisesRegex(TaskDateError, "晚于"):
            date_groups(rows, [2], rule=EarliestRule.from_text("2028/03/31"))
        self.assertIn("2016/09/20", date_groups(rows, [1], rule=EarliestRule.empty())[0])

    def test_invalid_legacy_never_activates_or_backs_up(self):
        paths = make_test_paths(self.root, 4)
        service = SettingsTaskService(paths, BackupService(paths))
        doc = read_json(paths.master_settings)
        doc["accounts_urls"][0].update(enable=True, earliest=0)
        write_json_atomic(paths.master_settings, doc)
        template = paths.tasks / "old.json"
        write_json_atomic(template, doc)
        files = (paths.master_settings, paths.active_settings, template)
        before = [p.read_bytes() for p in files]
        with patch.object(service.backup, "create_critical_snapshot") as backup:
            with self.assertRaisesRegex(SettingsTaskError, "A1"):
                service.activate_existing_task(template)
            with self.assertRaisesRegex(SettingsTaskError, "A1"):
                service.preview_master_earliest("A1", EarliestRule.keep())
            backup.assert_not_called()
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_resume_confirmation_rechecks_effective_dates(self):
        snapshot = make_snapshot(count=3, groups=1)
        template = snapshot.templates[0]
        doc = template.configuration()
        doc["accounts_urls"][-1]["earliest"] = "2026-11-16"
        snapshot = replace(snapshot, templates=(replace(template, configuration_json=freeze_json(doc)),))
        master = make_master(snapshot)
        plan = build_resume_plan(snapshot, within(snapshot, 2), master)
        with self.assertRaisesRegex(TaskDateError, "A3"):
            confirm_resume_plan(plan, snapshot, master, confirmation_id=uid(500),
                                expected_revision=0, accept_pending=True)

    def test_invalid_current_settings_do_not_start_or_backup(self):
        paths = make_test_paths(self.root, 2)
        doc = read_json(paths.active_settings)
        doc["run_command"] = "5 1 1 Q"
        doc["accounts_urls"][0].update(earliest="2026-11-16")
        write_json_atomic(paths.active_settings, doc)
        service = EngineService(paths, AppConfig(), BackupService(paths))
        with (patch.object(service, "external_running", return_value=False),
              patch.object(service.backup, "create_critical_snapshot") as backup,
              patch("douk_manager.core.engine.subprocess.Popen") as launch):
            with self.assertRaisesRegex(EngineError, "2026/11/16"):
                service.start()
            launch.assert_not_called()
            backup.assert_not_called()
        self.assertEqual(read_json(paths.active_settings), doc)
        self.assertFalse(list(paths.download_task_logs.iterdir()))

    def test_request_failure_not_private(self):
        for line in ("[WARNING]: 请求超时", "正在进行第 1 次重试", "[ERROR]: 账号发布作品响应异常"):
            with self.subTest(line=line):
                s = self.parse([["标识：A1", PRIVATE, line]])
                self.assertEqual(s.numbers_for(AccountStatus.ERROR), (1,))

    def test_missing_identity_keeps_start(self):
        s = self.parse([["标识：A1", *totals(1, 0)], ["[ERROR]: 账号发布作品响应异常"]])
        self.assertEqual(s.started_count, 1)
        self.assertIn("实际开始：2", format_summary_for_ui(s))
        self.assertFalse(s.reliable)

    def test_work_gap_has_no_identity_error(self):
        s = self.parse([["标识：A1", *totals(5, 4, 1)]])
        self.assertEqual(s.numbers_for(AccountStatus.ERROR), (1,))
        self.assertFalse(s.complete or s.reliable)
        text = "\n".join(format_summary_for_ui(s))
        self.assertNotIn("身份校验", text)
        self.assertIn("部分下载", text)
        self.assertIn("待核对 1", text)

    def test_prefetch_before_first_start(self):
        s = self.parse([["标识：A1", *totals(0, 1)]], count=2,
                       before=["[WARNING]: 配置文件 accounts_urls 第 2 个账号链接提取失败"])
        self.assertEqual(s.pre_start_errors, (2,))
        self.assertEqual(s.not_started, ())

    def test_dates_rejected(self):
        for v in ("", "0", "-1", "2026/02/29", "2026-11-16", "1.5"):
            with self.subTest(v=v), self.assertRaises(SettingsTaskError):
                EarliestRule.from_text(v)

    def test_bad_last_batch_never_written(self):
        paths = make_test_paths(self.root, 4)
        service = SettingsTaskService(paths, BackupService(paths))
        doc = read_json(paths.master_settings)
        for a in doc["accounts_urls"]:
            a.update(enable=True, earliest=7)
        doc["accounts_urls"][-1]["earliest"] = "2026-11-16"
        write_json_atomic(paths.master_settings, doc)
        with patch("douk_manager.core.settings_tasks.write_json_atomic") as write:
            with self.assertRaisesRegex(SettingsTaskError, "2026/11/16"):
                service.generate_batches(1, 4, 2)
            write.assert_not_called()


def synthetic_round(count, accounts, gaps, downloaded, skipped):
    coverage = 167 if count == 500 else min(count, downloaded)
    blocks = []
    for i in range(count):
        mark = f"标识：A{i + 1}"
        if count == 500 and i >= count - 4:
            blocks.append([mark, "[ERROR]: 请求超时"])
            continue
        gap = int(i < accounts) + (gaps - accounts if i == 0 else 0)
        new = int(i < coverage) + (downloaded - coverage if i == 0 else 0)
        if count == 500 and i in (18, 19, 167, 168):
            new = int(i >= 167)
        skip = skipped - count + 1 if i == 0 else 1
        if count == 500 and i == 0:
            skip += 4
        blocks.append([mark, *totals(new, skip, gap)])
    return blocks

