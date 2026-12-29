"""Exercise the actual dashboard, queue and worker with local synthetic records."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from douk_manager.background import ClosePolicy, TaskSpec
from douk_manager.core.download_diagnostics import Diagnosis, Source
from douk_manager.core.download_summary import format_summary_for_task_log
from douk_manager.queue_timing import QueueTiming
from douk_manager.ui.engine_style import DARK, LIGHT
from douk_manager.ui.pages.download_diagnostics import DiagnosticPanel, advice
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui_messages import format_information
from tests.test_download_diagnostics import sample, RETURN, OK, LIVE_OK
from tests.test_overview_local_integration import overview_window, settle
from tests.test_queue_timing_results import example_summary, sample_run, work_summary


def wait_until(test):
    end = time.monotonic() + 4
    while not test():
        if time.monotonic() > end:
            raise AssertionError("diagnostics did not settle")
        QApplication.processEvents()
        time.sleep(.01)


def prepare(w, number=1, *, summarize=True, events=(RETURN, OK), summary=None):
    timing = w._queue_timing if number > 1 else QueueTiming(0)
    w._queue_timing = timing
    run = sample_run("重复名称.json", n=1)
    run.task_log = w.controller.result_dashboard.log_directory / f"DownloadTask_{number}.log"
    timing.begin(run, number)
    d = w.diagnostics
    d.begin(timing)
    if summarize:
        finish_summary(w, events, summary=summary)
    return d


def finish_summary(w, events=(RETURN, OK), *, summary=None):
    timing = w._queue_timing
    run = timing.run
    number = len(timing.rows)
    run.task_log.parent.mkdir(parents=True, exist_ok=True)
    segments = sample(run.task_log.with_name(f"segment-{number}.log"), events).segments if events is not None else ()
    if summary is None:
        summary = example_summary((1,0,0,0,0,0))
    summary = replace(summary, located=replace(summary.located, segments=segments))
    timing.summary = summary
    ended = datetime(2026, 12, 25, 18, 0) + timedelta(seconds=number)
    header = format_information("Started", f"Task template: {run.task_template}",
                                at=ended - timedelta(seconds=1), merge=True, include_date=True)
    run.task_log.write_text(header + "\n\n" + format_summary_for_task_log(summary, ended), encoding="utf-8")
    w.queue_monitor_widget.results.refresh(timing,run._progress_snapshot,"已完成",number,number)
    w.diagnostics.remember(timing, run, summary, ended_at=ended)


def select_entry(w, entry):
    selector = w.dashboard_task_selector
    index = selector.findData(entry.key)
    if index < 0:
        raise AssertionError("completed task is missing from the dashboard selector")
    selector.setCurrentIndex(index)


class GuidanceTests(unittest.TestCase):
    def test_priorities_and_unavailable_actions(self):
        d = Diagnosis("done", errors=2, failed=1, attempted=8, succeeded=5)
        a = advice(d)
        self.assertEqual(a.tone, "bad")
        self.assertNotIn("打开任务日志", a.next_step)
        self.assertIn("打开任务日志",advice(d, log_available=True).next_step)
        self.assertIn("2 个作品",str(a.notes))
        self.assertNotIn("查看核对详情",advice(replace(d,failed=0)).next_step)
        self.assertIn("查看核对详情",advice(replace(d,failed=0),queue_available=True).next_step)

    def test_unconfirmed_is_never_success(self):
        for r in (Diagnosis("partial"), Diagnosis("done",attempted=1), Diagnosis("done",incomplete=True),
                  Diagnosis("done",ambiguous_files=True,recovered=2)):
            self.assertEqual(advice(r).tone,"gold")
        self.assertEqual(advice(Diagnosis("done",recovered=2)).tone,"ok")
        self.assertIn("筛选",advice(Diagnosis("done",zero=True)).next_step)

    def test_summary_boundary(self):
        summary=example_summary((0,0,0,0,1,0))
        source=Source.from_summary(replace(summary,located=replace(summary.located,reliable=False)))
        self.assertFalse(source.segments)
        self.assertEqual(source.base.errors,1)


class SessionTests(unittest.TestCase):
    def test_diagnostic_style_is_reused_and_tracks_theme_and_outcome(self):
        app = QApplication.instance() or QApplication([])
        theme = ThemeManager()
        panel = DiagnosticPanel(SimpleNamespace(_modern_theme=theme))
        self.addCleanup(panel.close)
        pending = Diagnosis("pending")
        panel.render("run", 1, "模板", pending, advice(pending))

        with patch.object(panel, "setStyleSheet", wraps=panel.setStyleSheet) as set_style:
            running = Diagnosis("running")
            panel.render("run", 1, "模板", running, advice(running))
            self.assertIn("分析中", panel.badge.text())
            succeeded = Diagnosis("done", attempted=2, succeeded=2)
            panel.render("run", 1, "模板", succeeded, advice(succeeded))
            set_style.assert_not_called()

        success_cell, _, success_count = panel.values[1]
        self.assertEqual(success_cell.objectName(), "diagok")
        self.assertEqual(success_count.text(), "2")
        self.assertIn(LIGHT.ok, success_count.styleSheet())
        theme.set_mode(ThemeMode.DARK)
        self.assertIn(DARK.ok, success_count.styleSheet())

        failed = Diagnosis("done", attempted=2, failed=2)
        panel.render("run", 1, "模板", failed, advice(failed))
        self.assertIn("有下载失败", panel.badge.text())
        self.assertIn(DARK.bad, panel.badge.styleSheet())
        self.assertEqual(success_cell.objectName(), "diagmuted")
        self.assertIn(DARK.muted, success_count.styleSheet())
        self.assertEqual(panel.values[3][2].text(), "2")
        app.processEvents()

    def test_live_download_has_matching_queue_and_dashboard_guidance(self):
        with overview_window(populate=False) as w:
            w.navigate_to_page_label("下载队列")
            d = prepare(w, events=[LIVE_OK], summary=work_summary(11, 1, 10))
            timing = w._queue_timing
            timing.reason, timing.end = "已完成", 10
            d.ended(timing)
            wait_until(lambda: d.latest.result.state == "not_applicable")
            queue_card = w.queue_monitor_widget.results.diagnostic
            self.assertEqual(queue_card.brief.text(), "本次无适用记录")
            queue_card.jump.click()
            settle(w)
            panel = d.panel
            self.assertTrue(panel.isVisible())
            self.assertEqual(panel.title.text(), queue_card.brief.text())
            self.assertIn("实况文件下载成功", panel.step.text())
            self.assertIn("视频恢复或换址记录", panel.step.text())
            self.assertTrue(panel.footer.isHidden())
            self.assertTrue(panel.details.isHidden())
            self.assertTrue(panel.action.isHidden())

    def test_auto_analysis_opens_dashboard_and_reflows(self):
        with overview_window(populate=False) as w:
            w.resize(1280,900)
            w.navigate_to_page_label("下载队列")
            d=prepare(w)
            timing=w._queue_timing
            timing.reason="已完成"
            timing.end=10
            self.assertFalse(w.log_stats_auto_checkbox.isChecked())
            d.ended(timing)
            wait_until(lambda:d.latest.result.state=="done")
            self.assertEqual(d.latest.result.succeeded,1)
            self.assertIsNone(w._log_stats_task_id)
            self.assertIsNone(w._log_stats_result)
            w.queue_monitor_widget.results.diagnostic.jump.click()
            settle(w)
            p=d.panel
            self.assertTrue(w.log_stats_expand_button.isChecked())
            self.assertTrue(p.isVisible())
            self.assertTrue(p.toggle.isEnabled())
            y=p.mapTo(d.scroll.viewport(),QPoint()).y()
            self.assertGreaterEqual(y,0)
            self.assertLess(y,100)
            self.assertFalse(p.toggle.isChecked())
            h=p.height()
            QTest.keyClick(p.toggle,Qt.Key.Key_Space)
            QTest.qWait(100)
            self.assertGreater(p.height(),h+350)
            self.assertGreaterEqual(p.height(),p.minimumSizeHint().height())
            self.assertGreaterEqual(w.log_stats_content.height(),w.log_stats_content.minimumSizeHint().height())
            self.assertGreaterEqual(w.log_stats_output.height(),300)
            d.render()
            self.assertTrue(p.toggle.isChecked())
            w.resize(1680,980)
            QTest.qWait(80)
            p.toggle.click()
            QTest.qWait(100)
            self.assertLessEqual(p.height(),h+10)
            self.assertTrue(p.details.isHidden())
            w.log_stats_expand_button.click()
            QTest.qWait(80)
            self.assertTrue(w.log_stats_content.isHidden())

    def test_review_wait_and_next_download_allow_manual_analysis(self):
        with overview_window(populate=False) as w:
            try:
                w.queue_active = True
                w.controller._last_engine_running = True
                d = prepare(w)
                first = d.latest
                d.open()
                self.assertEqual(d.panel.action.text(), "开始分析")
                settle(w)
                self.assertEqual(w._dashboard_snapshot.fingerprint.normalized_path, first.key)
                d.panel.action.click()
                wait_until(lambda: first.result.state == "done")
                prepare(w, 2, summarize=False)
                self.assertIsNone(d.latest)
                self.assertIs(d.selected, first)
                self.assertEqual(first.result.succeeded, 1)
                self.assertTrue(w.queue_active)
                self.assertFalse(w._queue_start_waiting_for_log_stats)
                self.assertTrue(w.queue_monitor_widget.results.diagnostic.isHidden())
            finally:
                w.queue_active = False
                w.controller._last_engine_running = False

    def test_manual_result_returns_to_original_template_after_switch(self):
        release = Event()
        def analyse(source, context):
            release.wait(5)
            return Diagnosis("done", recovered=7)
        with overview_window(populate=False) as w, patch(
                "douk_manager.ui.pages.diagnostic_session.diagnose", analyse):
            try:
                d = prepare(w)
                first = d.latest
                w.queue_active = True
                prepare(w, 2, summarize=False)
                select_entry(w, first)
                d.panel.action.click()
                self.assertIs(d.job[0], first)
                finish_summary(w)
                second = d.latest
                self.assertNotEqual(first.key, second.key)
                self.assertEqual(first.name, second.name)
                select_entry(w, second)
                release.set()
                wait_until(lambda: first.result.state == "done")
                self.assertEqual(first.result.recovered, 7)
                self.assertEqual(second.result.state, "pending")
                self.assertIs(d.selected, second)
                self.assertIn("第 2 个模板", d.panel.position.text())
                self.assertTrue(w.queue_active)
            finally:
                release.set()
                w.queue_active = False

    def test_whole_queue_auto_waits_for_owned_exit_and_reuses_manual_result(self):
        with overview_window(populate=False) as w:
            try:
                d = prepare(w)
                first = d.latest
                w.queue_active = True
                prepare(w, 2, summarize=False)
                select_entry(w, first)
                d.panel.action.click()
                wait_until(lambda: first.result.state == "done")
                finish_summary(w, events=None)
                second = d.latest
                prepare(w, 3)
                third = d.latest
                timing = w._queue_timing
                timing.reason, timing.end = "已完成", 10
                w.queue_active = False
                w.controller._last_engine_running = True
                owned = SimpleNamespace(running=True)
                with patch.object(w.controller.engine, "current", owned), patch.object(d, "start", wraps=d.start) as started:
                    select_entry(w, second)
                    d.ended(timing)
                    wait_until(lambda: d._waiting_reason == "下载引擎尚未退出")
                    self.assertIn("无需操作", d.panel.step.text())
                    self.assertEqual(d.panel.action.text(), "手动分析")
                    started.assert_not_called()
                    owned.running = False
                    wait_until(lambda: third.result.state == "done")
                    d.ended(timing)
                    w._poll_processes()
                    self.assertEqual([call.args[0].number for call in started.call_args_list], [2, 3])
                    self.assertTrue(all(call.kwargs["automatic"] for call in started.call_args_list))
                self.assertEqual(first.result.succeeded, 1)
                self.assertEqual(second.result.state, "unavailable")
                self.assertEqual(third.result.succeeded, 1)
            finally:
                w.queue_active = False
                w.controller._last_engine_running = False

    def test_open_completed_summary_while_other_result_task_holds_resource(self):
        release = Event()
        with overview_window(populate=False) as w:
            d = prepare(w)
            first = d.latest
            prepare(w, 2)
            settle(w)
            spec = TaskSpec(task_type="synthetic_result_summary", display_name="合成结果汇总",
                            resource_keys=frozenset({"result_logs"}), close_policy=ClosePolicy.CANCEL)
            holder = w._submit_background(spec, lambda context: release.wait(5))
            self.assertIsNotNone(holder)
            try:
                select_entry(w, first)
                wait_until(lambda: w._dashboard_snapshot is not None
                           and w._dashboard_snapshot.fingerprint.normalized_path == first.key)
                self.assertIn(holder, w._background_bindings)
            finally:
                release.set()

    def test_automatic_analysis_respects_shutdown_countdown(self):
        with overview_window(populate=False) as w:
            d = prepare(w)
            entry = d.latest
            timing = w._queue_timing
            timing.reason, timing.end = "已完成", 10
            # A timer with no shutdown callback represents the active countdown.
            w.shutdown_timer = QTimer(w)
            w.shutdown_timer.start(60_000)
            try:
                d.ended(timing)
                wait_until(lambda: d._waiting_reason == "关机倒计时正在运行")
                self.assertEqual(entry.result.state, "pending")
                self.assertIsNone(d.job)
                self.assertTrue(d.panel.action.isHidden())
            finally:
                w.shutdown_timer.stop()
            wait_until(lambda: entry.result.state == "done")

    def test_close_discards_unstarted_automatic_analysis(self):
        with overview_window(populate=False) as w:
            d = prepare(w)
            entry = d.latest
            timing = w._queue_timing
            timing.reason, timing.end = "已完成", 10
            settle(w)
            owned = SimpleNamespace(running=True)
            with patch.object(w.controller.engine, "current", owned):
                d.ended(timing)
                wait_until(lambda: d._waiting_reason == "下载引擎尚未退出")
            self.assertTrue(w.close())
            self.assertTrue(d.closed)
            self.assertFalse(d._automatic_entries)
            self.assertEqual(entry.result.state, "pending")
            self.assertIsNone(d.job)

    def test_new_queue_discards_pending_and_late_automatic_results(self):
        release = Event()
        def analyse(source, context):
            release.wait(5)
            return Diagnosis("done", recovered=99)
        with overview_window(populate=False) as w, patch(
                "douk_manager.ui.pages.diagnostic_session.diagnose", analyse):
            try:
                d = prepare(w)
                first = d.latest
                prepare(w, 2)
                second = d.latest
                old_timing = w._queue_timing
                old_timing.reason, old_timing.end = "已完成", 10
                d.ended(old_timing)
                wait_until(lambda: d.job is not None)
                reading = d.job[1]
                self.assertIs(d.job[0], first)
                self.assertEqual(second.result.state, "pending")
                prepare(w, 1, summarize=False)
                self.assertTrue(reading.cancel.is_set())
                self.assertFalse(d._automatic_entries)
                release.set()
                wait_until(lambda: d.job is None)
                d.ended(old_timing)
                self.assertFalse(d.entries)
                self.assertNotEqual(first.result.recovered, 99)
                self.assertEqual(second.result.state, "pending")
            finally:
                release.set()

    def test_manual_request_runs_before_remaining_automatic_templates(self):
        release = Event()
        def analyse(source, context):
            release.wait(5)
            return Diagnosis("done")
        with overview_window(populate=False) as w, patch(
                "douk_manager.ui.pages.diagnostic_session.diagnose", analyse):
            try:
                d = prepare(w)
                first = d.latest
                prepare(w, 2)
                second = d.latest
                prepare(w, 3)
                third = d.latest
                timing = w._queue_timing
                timing.reason, timing.end = "已完成", 10
                with patch.object(d, "start", wraps=d.start) as started:
                    d.ended(timing)
                    wait_until(lambda: d.job is not None)
                    self.assertIs(d.job[0], first)
                    select_entry(w, third)
                    d.panel.action.click()
                    self.assertIs(d._manual_entry, third)
                    release.set()
                    wait_until(lambda: second.result.state == "done")
                    self.assertEqual([call.args[0].number for call in started.call_args_list], [1, 3, 2])
                    self.assertEqual([call.kwargs.get("automatic", False) for call in started.call_args_list],
                                     [True, False, True])
            finally:
                release.set()

    def test_cancel_late_result_and_close(self):
        release=Event()
        def slow(source, context):
            release.wait(6)
            return Diagnosis("done",recovered=123)
        with overview_window(populate=False) as w, patch(
                "douk_manager.ui.pages.diagnostic_session.diagnose", slow):
            d=prepare(w)
            entry=d.latest
            d.pin=entry.key
            d.select()
            d.panel.action.click()
            first=d.job[1]
            d.panel.action.click()
            self.assertTrue(first.cancel.is_set())
            self.assertEqual(entry.result.state,"cancelled")
            d.panel.action.click()
            self.assertIs(d.job[1], first)
            self.assertIs(d._manual_entry, entry)
            release.set()
            self.assertTrue(first.finished.wait(2))
            release.clear()
            d.poll()
            second = d.job[1]
            self.assertIsNot(second, first)
            settle(w)
            w.close()
            self.assertTrue(d.closed)
            self.assertTrue(second.cancel.is_set())
            release.set()
            self.assertTrue(second.finished.wait(2))
            d.poll()
            self.assertNotEqual(entry.result.recovered,123)

    def test_broken_view_cannot_abort_queue_or_leak_exception(self):
        with overview_window(populate=False) as w:
            d=prepare(w)
            with patch.object(d,"render",side_effect=RuntimeError("private log")), patch.object(
                    w.controller.logger,"warning") as record:
                w.queue_active=True
                d.begin(QueueTiming(5))
                self.assertTrue(w.queue_active)
                self.assertTrue(d.closed)
                self.assertNotIn("private log",str(record.call_args))
                w.queue_active=False

    def test_worker_error_is_private_and_retryable(self):
        with overview_window(populate=False) as w:
            d=prepare(w)
            entry=d.latest
            d.pin=entry.key
            d.select()
            with patch("douk_manager.ui.pages.diagnostic_session.diagnose",
                       side_effect=ValueError("private_input")):
                d.start(entry)
                wait_until(lambda:d.job is None)
            self.assertEqual(entry.result.state,"error")
            self.assertNotIn("private_input",repr(entry.result)+d.panel.step.text())
            self.assertEqual(d.panel.action.text(),"重新分析")
            d.panel.action.click()
            wait_until(lambda:d.job is None)
            self.assertEqual(entry.result.state,"done")

