"""Exercise the actual dashboard, queue and worker with local synthetic records."""
from dataclasses import replace
from pathlib import Path
from threading import Event
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from douk_manager.core.download_diagnostics import Diagnosis, Source
from douk_manager.queue_timing import QueueTiming
from douk_manager.ui.pages.download_diagnostics import advice
from tests.test_download_diagnostics import sample, RETURN, OK
from tests.test_overview_local_integration import overview_window, settle
from tests.test_queue_timing_results import example_summary, sample_run


def wait_until(test):
    end = time.monotonic() + 4
    while not test():
        if time.monotonic() > end:
            raise AssertionError("diagnostics did not settle")
        QApplication.processEvents()
        time.sleep(.01)


def prepare(w, number=1):
    timing = w._queue_timing if number > 1 else QueueTiming(0)
    w._queue_timing = timing
    run = sample_run("重复名称.json", n=1)
    run.task_log = Path.cwd() / f"task-{number}.log"
    timing.begin(run, number)
    d = w.diagnostics
    d.begin(timing)
    src = sample(Path.cwd()/f"segment-{number}.log",[RETURN,OK])
    summary = example_summary((1,0,0,0,0,0))
    summary = replace(summary,located=replace(summary.located,segments=src.segments))
    timing.summary = summary
    w.queue_monitor_widget.results.refresh(timing,run._progress_snapshot,"已完成",number,number)
    d.remember(timing,run,summary)
    return d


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

    def test_next_template_does_not_wait_or_show_old_results(self):
        with overview_window(populate=False) as w:
            w.queue_active=True
            d=prepare(w)
            first=d.latest
            d.start(first)
            self.assertIsNone(d.job)
            prepare(w,2)
            second=d.latest
            self.assertNotEqual(first.key,second.key)
            self.assertEqual(first.name,second.name)
            d.pin=first.key
            d.select()
            self.assertIn("第 2 个模板",d.panel.title.text())
            self.assertTrue(d.panel.action.isHidden())
            w.queue_active=False
            d.poll()
            d.panel.action.click()
            wait_until(lambda:first.result.state=="done")
            self.assertEqual(second.result.state,"pending")
            d.panel.toggle.click()
            d.pin=second.key
            d.select()
            self.assertFalse(d.panel.toggle.isChecked())
            self.assertIs(d.selected,second)
            self.assertFalse(w._queue_start_waiting_for_log_stats)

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
            second=d.job[1]
            w.queue_active=True
            d.poll()
            self.assertTrue(second.cancel.is_set())
            self.assertEqual(entry.result.state,"pending")
            w.queue_active=False
            d.start(entry)
            third=d.job[1]
            w.close()
            self.assertTrue(d.closed)
            self.assertTrue(third.cancel.is_set())
            release.set()
            for job in (first,second,third):
                self.assertTrue(job.finished.wait(2))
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

