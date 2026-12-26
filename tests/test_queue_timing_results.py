"""Queue clocks, bounded reading and phase-aware presentation, without real downloads."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit
from douk_manager.core.download_progress import DownloadProgressSnapshot, ProgressParser, ProgressSampler
from douk_manager.core.download_summary import (
    AccountOutcome, AccountStatus, DownloadSummary, LocatedNativeLogs, NativeLogSegment, WorkCounts,
)
from douk_manager.gui import MainWindow
from douk_manager.queue_monitor import QueueMonitorState
from douk_manager.queue_timing import QueueMetric, QueueTiming, clock_text
from douk_manager.ui.pages.queue_page import QueueMonitorWidget
from douk_manager.ui.pages.queue_results import DETAIL_COLUMNS, SEQUENCE_ROLE, present_result


def example_summary(counts=(88, 185, 147, 80, 0, 0), recovered=0):
    categories = dict(zip(AccountStatus, counts, strict=True))
    outcomes = []
    for status, n in categories.items():
        for _ in range(n):
            i = len(outcomes) + 1
            outcomes.append(AccountOutcome(i, i, status, i <= recovered))
    return DownloadSummary(sum(counts), tuple(outcomes), (), (), categories,
                           tuple(range(1, recovered+1)), True, True, (),
                           LocatedNativeLogs((NativeLogSegment(Path("case.log"), 0, 100),), "synthetic", True), 0)


def sample_run(name="合成.json", seconds=4550, *, keep=True, n=500, files=200):
    snap = DownloadProgressSnapshot(n, n, n, n, files, terminal_count=n, engine_seconds=seconds)
    return SimpleNamespace(task_template=name, pause_after_exit=keep, _progress_snapshot=snap)


def work_summary(filtered, downloaded, skipped):
    summary = example_summary((1, 0, 0, 0, 0, 0))
    return replace(summary, started_outcomes=(replace(summary.started_outcomes[0],
                   works=WorkCounts(filtered, downloaded, skipped)),))


def mixed_queue():
    timing = QueueTiming(0)
    for name, start, duration, wait in (
        ("A1-A500.json", 0, 4550, 600), ("A501-A1000.json", 5250, 7820, 5400),
        ("A1001-A1500.json", 18570, 3930, 0),
    ):
        run = sample_run(name, duration, keep=bool(wait), files=124)
        timing.begin(run, start)
        timing.observe_exit(run, start + duration, marked=True)
        if wait:
            timing.observe_review(run, start + duration)
        timing.finish(run, start + duration + wait, "已完成")
    timing.end = 22600
    timing.reason = "已完成"
    timing.summary = example_summary()
    return timing


class ClockTests(unittest.TestCase):
    def test_queue_metrics_keep_execution_rows_and_ignore_stale_or_repeated_summaries(self):
        timing = QueueTiming(0)
        first = sample_run("同名.json", n=1, files=92)
        timing.begin(first, 0)
        timing.record_summary(first, work_summary(76, 48, 28))
        timing.record_summary(first, work_summary(7, 7, 0))
        timing.finish(first, 3, "已完成")
        second = sample_run("同名.json", n=1, files=42)
        timing.begin(second, 4)
        timing.record_summary(first, work_summary(7, 7, 0))
        self.assertIsNone(timing.summary)
        self.assertEqual(timing.metric_totals(), [(76, 1), (48, 1), (28, 1), (92, 1)])
        timing.record_summary(second, work_summary(59, 33, 26))
        timing.finish(second, 8, "已完成")
        self.assertEqual(timing.metric_totals(), [(135, 0), (81, 0), (54, 0), (134, 0)])
        self.assertEqual([row.name for row in timing.rows], ["同名.json", "同名.json"])
        self.assertEqual(QueueTiming(12).metric_totals(), [])

    def test_queue_metrics_preserve_zero_partial_and_unconfirmed_independently(self):
        timing = QueueTiming(0)
        first = sample_run(n=1, files=0)
        timing.begin(first, 0)
        timing.record_summary(first, work_summary(0, 0, 0))
        timing.finish(first, 1, "已完成")
        self.assertEqual(timing.current.metrics, (QueueMetric(0, True),) * 4)
        second = sample_run(n=1, files=3)
        second._progress_snapshot = replace(second._progress_snapshot, terminal_count=None, interrupted=True)
        timing.begin(second, 2)
        partial = replace(work_summary(5, None, 0), complete=False, exit_code=1)
        timing.record_summary(second, partial)
        timing.finish(second, 3, "已取消")
        self.assertEqual(timing.current.metrics, (QueueMetric(5), QueueMetric(), QueueMetric(0), QueueMetric(3)))
        self.assertEqual(timing.metric_totals(), [(5, 1), (0, 1), (0, 1), (3, 1)])
        third = sample_run(n=1, files=0)
        third._progress_snapshot = replace(third._progress_snapshot, logged_total=None)
        timing.begin(third, 4)
        timing.finish(third, 5, "汇总失败")
        self.assertEqual(timing.current.metrics, (QueueMetric(),) * 4)

    def test_mixed_review_and_distinct_queue_elapsed(self):
        timing = mixed_queue()
        self.assertEqual(timing.totals(99999), ("04:31:40", "01:40:00"))
        self.assertEqual(clock_text(timing.end - timing.start), "06:16:40")
        self.assertEqual(timing.current.values(99999)[1], "— 未等待")
        self.assertIn("1,500", timing.queue_text(3))
        self.assertEqual(clock_text(90008), "25:00:08")

    def test_early_key_long_wait_and_review_off(self):
        for keep, wait in ((True, 0), (True, 39600), (False, 0)):
            with self.subTest(keep=keep, wait=wait):
                t = QueueTiming(10)
                r = sample_run(keep=keep)
                t.begin(r, 10)
                t.observe_exit(r, 4564, marked=True)
                if wait:
                    t.observe_review(r, 4565)
                    t.observe_review(r, 4570)
                    t.close_review(r, 4565+wait)
                    t.close_review(r, 4567+wait)
                self.assertTrue(t.finish(r, 4570+wait, "已完成"))
                self.assertFalse(t.finish(r, 99999, "已取消"))
                self.assertEqual(t.current.download(99999), (4550, "引擎自报"))
                expected = "11:00:00（观测值）" if wait else ("未确认" if keep else "— 未等待")
                self.assertEqual(t.current.values(99999)[1], expected)

    def test_missing_marker_and_estimate_and_repeated_template(self):
        t = QueueTiming(0)
        a, b = sample_run(seconds=None), sample_run(seconds=None, keep=False)
        t.begin(a, 0)
        t.finish(a, 60, "异常中止")
        self.assertEqual(t.current.values(65), ("未确认", "未确认"))
        t.summary = example_summary()
        t.begin(b, 70)
        self.assertIsNone(t.summary)
        t.observe_exit(a, 80, marked=True)
        t.observe_exit(b, 90, marked=True)
        t.observe_exit(b, 100, marked=True)
        self.assertEqual(t.current.values(120), ("00:00:20（估算）", "— 未等待"))
        self.assertEqual(len(t.rows), 2)
        self.assertIn("1 项未确认", t.totals(150)[0])

    def test_completed_snapshot_stays_frozen_during_review(self):
        t = QueueTiming(0)
        r = sample_run()
        t.begin(r, 0)
        t.observe_exit(r, 4551, marked=True)
        t.summary_state = "结果已汇总"
        host = SimpleNamespace(queue_current=r, _queue_timing=t, controller=Mock())
        MainWindow._account_progress_poll(host)
        host.controller.engine.sample_download_progress.assert_not_called()
        r._progress_snapshot = replace(r._progress_snapshot, engine_seconds=7777)
        t.finish(r, 44000, "已完成")
        self.assertEqual(t.current.engine_seconds, 4550)

    def test_one_log_and_frozen_label_after_repeated_callback(self):
        r = sample_run()
        t = QueueTiming(0)
        t.begin(r, 0)
        t.observe_review(r, 4552)
        w = SimpleNamespace(_queue_timing=t, task_elapsed_label=QLabel(), queue_elapsed_label=QLabel(),
                            review_elapsed_label=QLabel(), _append_info=Mock(), queue_output=None,
                            controller=SimpleNamespace(logger=Mock()))
        with patch("douk_manager.gui.time.monotonic", return_value=4552.25):
            MainWindow._record_task_elapsed(w, r, "已完成")
            MainWindow._record_task_elapsed(w, r, "已完成")
            MainWindow._record_queue_elapsed(w, "已完成")
            MainWindow._record_queue_elapsed(w, "已完成")
        MainWindow._update_elapsed_labels(w)
        self.assertEqual(w.controller.logger.info.call_count, 2)
        self.assertIn("少于 1 秒", w.review_elapsed_label.text())
        self.assertIn("01:15:52", w.queue_elapsed_label.text())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class ProgressTests(unittest.TestCase):
    def test_limits_split_unicode_and_embedded_events(self):
        for length in (65535, 65536, 65537, 117643):
            with self.subTest(size=length), TemporaryDirectory() as tmp:
                root = Path(tmp)
                run = SimpleNamespace(native_log_dir=root, native_log_snapshot=(), selected_accounts=500,
                                      started_at=datetime.now()-timedelta(seconds=1))
                sampler = ProgressSampler(run)
                path = root/"native.log"
                path.write_bytes("共有 500 个账号的作品等待下载\n开始处理第 458 个账号\n".encode())
                sampler.sample(now=1)
                data = ("长"*length).encode()
                for chunk in (data[:1], data[1:]+b"\r", b"\n"):
                    with path.open("ab") as f:
                        f.write(chunk)
                    while True:
                        s = sampler.sample(now=2)
                        cursor = next(iter(sampler.cursors.values()))
                        self.assertLessEqual(len(cursor.pending), 65536)
                        if cursor.offset == path.stat().st_size:
                            break
                self.assertEqual(s.skipped_lines, int(length>65536))
                self.assertFalse(s.mismatch)
                with path.open("ab") as f:
                    f.write(("x"*117643+"开始处理第 500 个账号\n").encode())
                s = sampler.sample(drain=True, now=3)
                self.assertTrue(s.limited)
                self.assertEqual(s.completed, 457)
                with path.open("ab") as f:
                    f.write("开始处理第 459 个账号\n程序共处理 500 个账号，成功 498 个，失败 2 个，耗时 75 分钟 50 秒".encode())
                s = sampler.sample(drain=True, now=4)
                self.assertEqual((s.completed, s.engine_seconds, s.limited), (500, 4550, False))

    def test_limited_does_not_trust_other_file_or_discontinuous_index(self):
        p = ProgressParser(500)
        p.line("共有 500 个账号的作品等待下载", 0)
        p.line("开始处理第 50 个账号", 1)
        p.skip_line("synthetic")
        p.line("开始处理第 51 个账号", 2, "other")
        p.line("开始处理第 53 个账号", 3)
        p.line("【视频】abc 文件下载成功", 4)
        self.assertFalse(p.value.quiet(50))
        self.assertEqual((p.value.completed, p.value.files, p.value.last_activity), (49, 0, 1))
        p.line("开始处理第 51 个账号", 5)
        p.line("程序共处理 500 个账号，成功 500 个，失败 0 个，耗时 75 分钟 50 秒", 6)
        self.assertEqual((p.value.completed, p.value.terminal_count), (49, 500))
        self.assertTrue(p.value.limited)
        self.assertFalse(p.value.finished)
        p.line("共有 500 个账号的作品等待下载", 10, "other")
        self.assertTrue(p.value.mismatch)
        self.assertIsNone(p.value.percentage)

    def test_only_account_terminal_gives_engine_time(self):
        p = ProgressParser(500)
        p.line("共有 500 个账号的作品等待下载", 0)
        p.line("程序共处理 500 个合集，成功 498 个，失败 2 个，耗时 75 分钟 50 秒", 1)
        self.assertIsNone(p.value.engine_seconds)
        p.line("程序共处理 500 个账号，成功 498 个，失败 2 个，耗时 2 分钟 63 秒", 2)
        self.assertIsNone(p.value.engine_seconds)


class ResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait_until_hidden(self, *widgets):
        from PySide6.QtTest import QTest

        for _ in range(200):
            if all(widget.isHidden() for widget in widgets):
                QTest.qWait(30)
                return
            QTest.qWait(10)
        self.fail("Disclosure did not finish closing")

    def test_visible_queue_detail_retains_first_metrics_during_second_template(self):
        from tests.test_overview_local_integration import overview_window

        with overview_window(populate=False) as window:
            monitor = window.queue_monitor_widget
            panel = monitor.results
            timing = QueueTiming(0)
            first = sample_run("同名.json", n=1, files=92)
            second = sample_run("同名.json", n=1, files=42)
            timing.begin(first, 0)
            timing.record_summary(first, work_summary(76, 48, 28))
            timing.finish(first, 3, "已完成")
            timing.begin(second, 4)
            panel.refresh(timing, second._progress_snapshot, "下载中", 2, 5)
            panel.toggle.setChecked(True)

            def stats(row):
                return [panel.table.item(row, col).text() for col in range(4, 8)]

            self.assertEqual(stats(0), ["76", "48", "28", "92"])
            self.assertEqual(stats(1), ["未确认"] * 4)
            self.assertEqual(stats(2), [f"{n}（1 项未确认）" for n in (76, 48, 28, 92)])
            timing.record_summary(second, work_summary(59, 33, 26))
            panel.refresh(timing, second._progress_snapshot, "下载中", 2, 5)
            self.assertEqual(stats(1), ["59", "33", "26", "42"])
            self.assertEqual(stats(2), ["135", "81", "54", "134"])
            restarted = QueueTiming(10)
            restarted.begin(sample_run(n=1), 10)
            panel.refresh(restarted, None, "下载中", 1, 10)
            panel.toggle.setChecked(True)
            self.assertEqual(panel.table.rowCount(), 2)
            self.assertEqual(stats(0), ["未确认"] * 4)

    def test_closing_timing_table_releases_unused_height_in_queue_page(self):
        from PySide6.QtTest import QTest
        from test_modern_feature_reflow import ModernFeatureReflowTests

        helper = ModernFeatureReflowTests()
        helper.app = self.app
        with TemporaryDirectory() as directory:
            window = helper._window(Path(directory))
            try:
                for timer in (window.poll_timer, window._modern_status_timer,
                              window.modern_overview._timer, window.modern_overview._clock_timer):
                    timer.stop()
                window.resize(2560, 1400)
                window.navigate_to_page_label("下载队列")
                timing = mixed_queue()
                window._queue_timing = timing
                window._queue_monitor_total = 3
                monitor = window.queue_monitor_widget
                panel = monitor.results
                monitor.render(QueueMonitorState(), phase=4, status="已完成",
                               account_progress=timing.run._progress_snapshot)
                QTest.qWait(45)
                compact = panel.timing_card.height()
                for _ in range(2):
                    panel.toggle.click()
                    QTest.qWait(45)
                    self.assertGreater(panel.timing_card.height(), compact)
                    self.assertEqual(panel.table.item(3, 2).text(), "01:40:00")
                    panel.toggle.click()
                    self._wait_until_hidden(panel.timing_body)
                    self.assertTrue(panel.timing_body.isHidden())
                    self.assertEqual(panel.timing_card.height(), compact)
                    gap = panel.panel.y() - panel.timing_card.geometry().bottom() - 1
                    self.assertEqual(gap, panel.layout().spacing())
            finally:
                helper._dispose_window(window)

    def test_waiting_review_disclosures_release_height_in_queue_page(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from test_modern_feature_reflow import ModernFeatureReflowTests

        helper = ModernFeatureReflowTests()
        helper.app = self.app
        with TemporaryDirectory() as directory:
            window = helper._window(Path(directory))
            try:
                for timer in (window.poll_timer, window._modern_status_timer,
                              window.modern_overview._timer, window.modern_overview._clock_timer):
                    timer.stop()
                window.resize(2560, 1400)
                window.navigate_to_page_label("下载队列")
                run = sample_run("D2-千账号.json", 12213, n=1000, files=1878)
                timing = QueueTiming(0)
                timing.begin(run, 0)
                timing.observe_exit(run, 12216, marked=True)
                timing.observe_review(run, 12218)
                timing.summary = example_summary((305, 321, 201, 171, 2, 0))
                window._queue_timing = timing
                window._queue_monitor_total = 1
                monitor = window.queue_monitor_widget
                monitor.render(QueueMonitorState(), phase=2, status="等待查看结果",
                               current=timing.current.name, account_progress=run._progress_snapshot)
                QTest.qWait(45)
                panel = monitor.results
                compact = monitor.height(), panel.height(), panel.timing_card.height()

                panel.expand.setFocus()
                QTest.keyClick(panel.expand, Qt.Key.Key_Space)
                QTest.qWait(45)
                self.assertTrue(panel.detail_table.isVisible())
                self.assertEqual(panel.detail_model.rowCount(), 2)
                self.assertGreater(monitor.height(), compact[0])
                QTest.keyClick(panel.expand, Qt.Key.Key_Space)
                self._wait_until_hidden(panel.detail)
                self.assertFalse(panel.detail.isVisible())
                self.assertEqual((monitor.height(), panel.height(), panel.timing_card.height()), compact)

                panel.toggle.click()
                monitor.log_toggle.click()
                QTest.qWait(45)
                expanded = monitor.height(), panel.height()
                panel.expand.click()
                QTest.qWait(45)
                self.assertGreater(monitor.height(), expanded[0])
                panel.expand.click()
                self._wait_until_hidden(panel.detail)
                self.assertEqual((monitor.height(), panel.height()), expanded)
                self.assertEqual(panel.table.item(0, 1).text(), "03:23:33（引擎自报）")
                self.assertTrue(monitor.log_surface.isVisible())
                self.assertEqual(panel.timing_card.y(), 0)
                self.assertEqual(panel.panel.y() - panel.timing_card.geometry().bottom() - 1,
                                 panel.layout().spacing())
                self.assertEqual(monitor.post_band.y() - panel.geometry().bottom() - 1,
                                 monitor.layout().spacing())

                panel.toggle.click()
                monitor.log_toggle.click()
                self._wait_until_hidden(panel.timing_body, monitor.log_surface)
                self.assertEqual((monitor.height(), panel.height(), panel.timing_card.height()), compact)
                self.assertEqual(monitor.log_panel.y() - monitor.post_band.geometry().bottom() - 1,
                                 monitor.layout().spacing())

                scroll = helper._page(window, "下载队列").scroll
                bar = scroll.verticalScrollBar()
                viewport = scroll.viewport()
                compact_limit = bar.maximum()
                middle = compact_limit - 60
                self.assertGreater(middle, 0)
                for button, body, below in ((panel.toggle, panel.timing_body, panel.panel),
                                            (panel.expand, panel.detail, monitor.post_band),
                                            (monitor.log_toggle, monitor.log_surface,
                                             window.queue_interruption_review)):
                    with self.subTest(button=button.accessibleName()):
                        button.click()
                        QTest.qWait(45)
                        bar.setValue(middle)
                        button_y = button.mapTo(viewport, QPoint()).y()
                        opened_y = below.mapTo(viewport, QPoint()).y()
                        button.click()
                        self.assertTrue(button._collapse.isActive())
                        self.assertFalse(body.layout().isEnabled())
                        button._collapse.stop()
                        half_steps = button._COLLAPSE_STEPS // 2
                        for _ in range(half_steps):
                            button._advance_collapse()
                        mid_y = below.mapTo(viewport, QPoint()).y()
                        self.assertLess(mid_y, opened_y)
                        self.assertEqual(button.mapTo(viewport, QPoint()).y(), button_y)
                        self.assertEqual(bar.value(), middle)
                        for _ in range(half_steps):
                            button._advance_collapse()
                        self.assertTrue(body.isHidden())
                        self.assertTrue(body.layout().isEnabled())
                        self.assertLess(below.mapTo(viewport, QPoint()).y(), mid_y)
                        self.assertEqual(button.mapTo(viewport, QPoint()).y(), button_y)
                        self.assertEqual(bar.value(), middle)
                        self.assertEqual((monitor.height(), panel.height(), panel.timing_card.height()), compact)

                        button.click()
                        QTest.qWait(45)
                        bar.setValue(bar.maximum())
                        expanded_limit = bar.value()
                        self.assertGreater(expanded_limit, compact_limit)
                        button.click()
                        self.assertTrue(button._collapse.isActive())
                        button._collapse.stop()
                        for _ in range(half_steps):
                            button._advance_collapse()
                        self.app.processEvents()
                        self.assertTrue(body.isVisible())
                        self.assertGreater(bar.value(), compact_limit)
                        self.assertLess(bar.value(), expanded_limit)
                        for _ in range(half_steps):
                            button._advance_collapse()
                        QTest.qWait(45)
                        self.assertTrue(body.isHidden())
                        self.assertEqual(bar.value(), compact_limit)
                        self.assertEqual((monitor.height(), panel.height(), panel.timing_card.height()), compact)

                panel.expand.click()
                QTest.qWait(45)
                bar.setValue(bar.maximum())
                panel.expand.click()
                self.assertTrue(panel.expand._collapse.isActive())
                panel.expand.click()
                QTest.qWait(45)
                self.assertTrue(panel.detail.isVisible())
                self.assertTrue(panel.detail.layout().isEnabled())
                self.assertEqual(panel.detail_model.rowCount(), 2)
                self.assertFalse(panel.expand._collapse.isActive())
                bar.setValue(bar.maximum())
                window.reduced_motion_checkbox.setChecked(True)
                panel.expand.click()
                self.assertTrue(panel.detail.isHidden())
                self.assertFalse(panel.expand._collapse.isActive())
            finally:
                helper._dispose_window(window)

    def test_account_categories_and_gaps(self):
        summary = example_summary((305,321,201,171,2,0), 60)
        accounts = list(summary.started_outcomes)
        accounts[0] = replace(accounts[0], works=WorkCounts(5650,1217,4433))
        summary = replace(summary, started_outcomes=tuple(accounts))
        snap = sample_run(n=1000, files=1878)._progress_snapshot
        model = present_result(summary, snap)
        self.assertEqual(sum(model.counts), 1000)
        self.assertEqual(sum(model.counts[:3]), 827)
        self.assertEqual(model.metrics, (5650, 1217, 4433, 1878))
        self.assertIn("60 个账号", model.notes[-1])
        self.assertIn("2 个处理异常", model.warning)
        self.assertTrue(any(row[:2] == ("A999", "处理异常") for row in model.details))
        partial = present_result(summary, replace(snap, skipped_lines=1))
        self.assertEqual(partial.metrics[-1], 1878)
        self.assertTrue(partial.partial_metrics[-1])
        for i in range(20):
            accounts[i] = replace(accounts[i], works=WorkCounts(6 if i==0 else 3,1,1))
        issue = present_result(replace(summary, started_outcomes=tuple(accounts)), snap).warning
        self.assertIn("20 个账号有作品缺口，23 个作品待核对", issue)
        untrusted = replace(summary, located=LocatedNativeLogs((), "none", False))
        self.assertFalse(present_result(untrusted, snap).counts)

    def test_partial_and_missing_evidence(self):
        sub = replace(example_summary((1,0,0,0,2,0)), reliable=False, complete=False)
        a, b, c = sub.started_outcomes
        sub = replace(sub, started_outcomes=(a, replace(b, works=WorkCounts(5,1,1,2)), c))
        model = present_result(sub, None)
        self.assertIn("2 个明确失败，1 个作品待核对", model.warning)
        self.assertIn("至少 2 个", model.notes[0])
        self.assertEqual(sum(model.counts), 3)
        self.assertEqual(model.details[0], ("A2", "处理异常 · 有作品缺口", "5", "1", "1", "2", "1"))
        self.assertEqual(model.details[1][2:], ("未确认",) * 5)
        self.assertFalse(present_result(replace(sub, located=LocatedNativeLogs((), "none", True)), None).counts)
        unknown = replace(example_summary((0,)*6), unidentified=2, lower_bound=True)
        self.assertFalse(present_result(unknown, None).counts)

    def test_monitor_flow_detail_and_reset(self):
        t = mixed_queue()
        owner = SimpleNamespace(queue_elapsed_label=QLabel(), task_elapsed_label=QLabel(),
                                queue_output=QPlainTextEdit(), queue_control_status=QLabel(),
                                _queue_cancel_shutdown=lambda:None, _queue_timing=t, _queue_monitor_total=3)
        view = QueueMonitorWidget(owner)
        state = QueueMonitorState()
        try:
            view.resize(1100,1600)
            view.show()
            view.render(state, phase=4, status="已完成", account_progress=t.run._progress_snapshot)
            self.app.processEvents()
            panel = view.results
            self.assertFalse(panel.table.isVisible())
            self.assertIn("500 个账号", panel.scope.text())
            self.assertIn("1,500",panel.people.text())
            self.assertNotIn("正在汇总",view.account_progress.notice_text.text())
            self.assertEqual(view.account_progress.values[2].text(), "引擎已结束")
            panel.toggle.click()
            self.assertIn("收起", panel.toggle.text())
            self.assertEqual(panel.table.item(0,0).data(SEQUENCE_ROLE), 1)
            self.assertEqual(panel.table.item(0,0).text(), "A1-A500.json")
            self.assertEqual(panel.table.item(1,1).text(), "02:10:20（引擎自报）")
            self.assertIn("未等待",panel.table.item(2,2).text())
            self.assertEqual(panel.table.item(3,2).text(), "01:40:00")
            panel.expand.click()
            self.assertTrue(panel.detail.isVisible())
            self.assertEqual(panel.detail_model.columnCount(), len(DETAIL_COLUMNS))
            self.assertEqual(panel.detail_model.rowCount(), 0)
            self.assertFalse(view.log_surface.isVisible())
            view.log_toggle.click()
            self.assertTrue(view.log_surface.isVisible())
            view.log_toggle.click()
            self.assertFalse(view.log_surface.isVisible())
            owner._queue_timing = QueueTiming(0)
            owner._queue_timing.begin(sample_run(),0)
            view.render(state, phase=0, status="下载中", account_progress=DownloadProgressSnapshot(10))
            self.assertFalse(panel.panel.isVisible())
            self.assertFalse(panel.toggle.isChecked())
            self.assertFalse(panel.detail.isVisible())
            snap = sample_run()._progress_snapshot
            for status, mark in (("等待汇总", "waiting"), ("结果汇总中", "running"),
                                 ("结果已汇总", "completed"), ("汇总失败", "failed")):
                view.render(state, phase=1, status=status, account_progress=snap)
                self.assertEqual(view.flow_nodes[1][0].property("queueFlow"), mark)
                self.assertEqual("正在汇总" in view.account_progress.notice_text.text(), status == "结果汇总中")
            self.assertEqual(view.status.text(), "汇总失败")
            self.assertIn("汇总失败", view.flow_nodes[4][2].text())
        finally:
            view.close()
            view.deleteLater()

