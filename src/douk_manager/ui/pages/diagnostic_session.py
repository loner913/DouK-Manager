"""Non-blocking reader for the current queue. It never owns a queue resource."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from functools import wraps
from threading import Event, Thread

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QTimer, Qt

from ...core.download_diagnostics import Diagnosis, Source, diagnose
from ...core.download_summary import DownloadSummary
from ...startup import StartupState
from .download_diagnostics import DiagnosticPanel, advice


@dataclass
class _Entry:
    key: str
    number: int
    name: str
    source: Source
    result: Diagnosis


class _Read:
    """The worker holds only an immutable input, never a widget or controller."""
    def __init__(self, source, *, automatic):
        self.source = source
        self.automatic = automatic
        self.cancel = Event()
        self.finished = Event()
        self.result = replace(source.base, state="error")

    def raise_if_cancelled(self):
        if self.cancel.is_set():
            raise InterruptedError

    def run(self):
        try:
            self.result = diagnose(self.source, self)
        except Exception:
            # Never propagate paths, raw log messages or decoder exceptions.
            self.result = replace(self.source.base, state="error")
        finally:
            self.finished.set()


def _observer(method):
    """Presentation failures must not unwind a queue/summarisation callback."""
    @wraps(method)
    def observe(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:
            self.stop()
            self.panel.hide()
            queue = self._queue()
            if queue is not None:
                queue.diagnostic.hide()
            self.owner.controller.logger.warning("本次下载诊断已停止，原任务结果保持不变。")
    return observe


class Diagnostics(QObject):
    def __init__(self, owner, scroll):
        super().__init__(scroll)
        self.owner = owner
        self.scroll = scroll
        self.panel = DiagnosticPanel(owner)
        self.panel.action.clicked.connect(self.act)
        self.fit = QTimer(self)
        self.fit.setSingleShot(True)
        self.fit.timeout.connect(self._fit_dashboard)
        self.panel.toggle.toggled.connect(self.schedule_fit)
        owner.log_stats_expand_button.toggled.connect(self.schedule_fit)
        scroll.viewport().installEventFilter(self)
        self.entries = {}
        self.latest = self.selected = self.pin = None
        self._timing = None
        self._ended = False
        self._manual_entry = None
        self.job = None
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.poll)
        self.reveal = QTimer(self)
        self.reveal.setSingleShot(True)
        self.reveal.timeout.connect(self._scroll)
        self.auto = QTimer(self)
        self.auto.setSingleShot(True)
        self.auto.timeout.connect(self._automatic)
        self._automatic_entries = deque()
        self._waiting_reason = ""
        self._resized = False

    def _unavailable(self):
        w = self.owner
        timer = getattr(w, "shutdown_timer", None)
        if (self.closed or w.controller.startup_state is not StartupState.READY
                or getattr(getattr(w, "coordinator", None), "is_closing", False)):
            return "管理器尚未就绪或正在关闭"
        if timer is not None and timer.isActive():
            return "关机倒计时正在运行"
        return ""

    def _automatic_blocker(self):
        w = self.owner
        if reason := self._unavailable():
            return reason
        if w.queue_active or getattr(w, "_resume_preparation_active", False):
            return "下载队列仍在运行或收尾"
        engine = getattr(w.controller, "engine", None)
        current = getattr(engine, "current", None)
        # Check the owned process itself. A snapshot from the black console's
        # review interval may still say running after the wrapper has exited.
        if current is not None:
            engine_running = current.running
        else:
            engine_running = getattr(w.controller, "_last_engine_running", False)
        if engine_running:
            return "下载引擎尚未退出"
        if self.job and self.job[1].cancel.is_set():
            return "上一项诊断正在退出"
        if self.job or self._manual_entry is not None:
            return "手动诊断正在运行或等待执行"
        return ""

    def _queue(self):
        return getattr(getattr(self.owner, "queue_monitor_widget", None), "results", None)

    @_observer
    def begin(self, timing):
        if timing is not self._timing:
            self._discard_automatic("新队列开始")
            self._timing = timing
            self._ended = False
            self._manual_entry = None
            if self.job:
                self._cancel()
            self.entries.clear()
            self.selected = self.pin = None
        self.latest = None
        self.render()

    @_observer
    def remember(self, timing, run, summary, *, ended_at=None):
        if (self.closed or timing is not self._timing or timing is None
                or self._ended or timing.run is not run or not timing.rows
                or not isinstance(summary, DownloadSummary) or not getattr(run, "task_log", None)):
            return
        key = self.owner._dashboard_key(run.task_log)
        if key not in self.entries:
            source = Source.from_summary(summary)
            self.entries[key] = _Entry(key, len(timing.rows), timing.current.name, source, source.base)
        self.latest = self.entries[key]
        if ended_at is not None:
            self.owner._publish_completed_dashboard_task(run, ended_at)
        self.select()

    @_observer
    def ended(self, timing):
        if self.closed or timing is not self._timing or self._ended:
            return
        self._ended = True
        if timing.reason == "已完成":
            self._automatic_entries.extend(
                entry for entry in self.entries.values() if entry.result.state in ("pending", "running")
            )
        # The normal queue continuation and shutdown decision run first.
        self.check_automatic()

    def check_automatic(self):
        if not self.closed and self._automatic_entries and not self.auto.isActive():
            self.auto.start(0)

    def _discard_automatic(self, reason):
        self.auto.stop()
        if self._automatic_entries or (self.job and self.job[1].automatic and not self.job[1].cancel.is_set()):
            self.owner.controller.logger.info("本轮自动下载诊断已撤销：%s", reason)
        self._automatic_entries.clear()
        self._waiting_reason = ""

    @_observer
    def _automatic(self):
        if self.closed:
            return
        if self._timing is not self.owner._queue_timing:
            self._discard_automatic("下载队列已切换")
            return
        if self.job and self.job[1].automatic and not self.job[1].cancel.is_set():
            return
        while self._automatic_entries and self._automatic_entries[0].result.state not in ("pending", "running"):
            self._automatic_entries.popleft()
        if not self._automatic_entries:
            return
        reason = self._automatic_blocker()
        if reason:
            if self._waiting_reason != reason:
                self._waiting_reason = reason
                self.owner.controller.logger.info("本轮自动下载诊断等待：%s", reason)
                self.render()
            return
        self._waiting_reason = ""
        if self.start(self._automatic_entries[0], automatic=True):
            self._automatic_entries.popleft()

    @_observer
    def select(self, *, manual=False):
        if self.closed:
            return
        if manual:
            self.pin = None
        selector = self.owner.dashboard_task_selector
        if self.pin == selector.currentData():
            self.pin = None
        self.selected = self.entries.get(self.pin or selector.currentData())
        self.render()

    def open(self):
        w = self.owner
        entry = self.latest
        if self.closed or not entry:
            return
        if hasattr(w, "navigate_to_page_label"):
            w.navigate_to_page_label("结果看板")
        elif hasattr(w, "tabs"):
            w.tabs.setCurrentWidget(self.scroll)
        self.pin = entry.key
        index = w.dashboard_task_selector.findData(entry.key)
        if index >= 0:
            w.dashboard_task_selector.setCurrentIndex(index)
            w._dashboard_user_selected = True
        self.select()
        w.log_stats_expand_button.setChecked(True)
        self.reveal.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.schedule_fit()
        return False

    def schedule_fit(self):
        if not self.closed:
            self.fit.start(0)

    def _fit_dashboard(self):
        if self.closed:
            return
        if not self.panel.isVisible() and not self._resized:
            return
        self._resized = self.panel.isVisible()
        parent = self.panel.parentWidget()
        while parent and parent is not self.scroll.viewport():
            layout = parent.layout()
            if layout:
                layout.invalidate()
                if parent is not self.scroll.widget():
                    height = 0
                    if self.panel.isVisible():
                        height = layout.totalMinimumSize().height()
                        if layout.hasHeightForWidth():
                            height = max(height, layout.totalHeightForWidth(parent.width()))
                    parent.setMinimumHeight(height)
                layout.activate()
            parent = parent.parentWidget()
        QCoreApplication.sendEvent(self.scroll, QEvent(QEvent.Type.LayoutRequest))

    def _scroll(self):
        if self.closed or not self.selected:
            return
        button = self.panel.action if self.panel.action.isVisible() else self.panel.toggle
        if button.isVisible():
            button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._fit_dashboard()
        top = self.panel.mapTo(self.scroll.widget(), QPoint()).y()
        self.scroll.verticalScrollBar().setValue(max(0, top - 12))

    def act(self):
        entry = self.selected
        if self.closed or entry is None:
            return
        if self._manual_entry is entry:
            self._manual_entry = None
            self.render()
        elif self.job and self.job[0] is entry and not self.job[1].cancel.is_set():
            self._cancel()
            self.render()
        elif not self._unavailable() and entry.result.state in ("pending", "cancelled", "error"):
            self.owner._dashboard_user_selected = True
            if self.job:
                self._manual_entry = entry
                self.render()
                return
            self.start(entry)

    def start(self, entry, *, automatic=False):
        if self._unavailable() or self.job or self.entries.get(entry.key) is not entry:
            return False
        job = _Read(entry.source, automatic=automatic)
        self.job = entry, job
        entry.result = replace(entry.source.base, state="running")
        if automatic:
            self.owner.controller.logger.info("自动下载诊断已启动：第 %d 个模板", entry.number)
        try:
            Thread(target=job.run, daemon=True, name="DownloadDiagnostics").start()
        except RuntimeError:
            self.job = None
            entry.result = job.result
            if automatic:
                self.owner.controller.logger.info("自动下载诊断结束：第 %d 个模板；结果=%s", entry.number, job.result.state)
                self.check_automatic()
        self.render()
        return True

    def _cancel(self):
        entry, job = self.job
        if job.automatic and not job.cancel.is_set():
            self.owner.controller.logger.info("自动下载诊断已取消：第 %d 个模板", entry.number)
        job.cancel.set()
        entry.result = replace(entry.source.base, state="cancelled")

    @_observer
    def poll(self):
        if self.closed:
            return
        if self.job:
            entry, job = self.job
            if not job.finished.is_set():
                return
            self.job = None
            if not job.cancel.is_set() and self.entries.get(entry.key) is entry:
                entry.result = job.result
                if job.automatic:
                    self.owner.controller.logger.info("自动下载诊断结束：第 %d 个模板；结果=%s", entry.number, job.result.state)
        if self._manual_entry is not None and not self._unavailable():
            entry, self._manual_entry = self._manual_entry, None
            self.start(entry)
        else:
            self.render()
            self.check_automatic()

    def stop(self):
        if self.closed:
            return
        self.closed = True
        self._discard_automatic("管理器关闭或诊断停止")
        self._manual_entry = None
        for timer in (self.timer, self.reveal, self.fit):
            timer.stop()
        if self.job:
            self.job[1].cancel.set()
            self.job = None

    def render(self):
        if self.closed:
            return
        queue = self._queue()
        latest = self.latest
        unavailable = self._unavailable()
        if queue is not None and (latest or not queue.diagnostic.isHidden()):
            if latest:
                result = latest.result
                queue.diagnostic.render(latest.key, latest.number, latest.name, result,
                                        self._advice(latest, unavailable))
            else:
                queue.diagnostic.hide()
            queue._resize_parent()
        entry = self.selected
        if not entry:
            self.panel.hide()
        else:
            w = self.owner
            message = self._advice(entry, unavailable,
                                   queue_available=entry is latest and queue is not None and not queue.panel.isHidden(),
                                   log_available=w.dashboard_task_selector.currentData() == entry.key
                                   and w.dashboard_open_task_button.isEnabled())
            self.panel.render(entry.key, entry.number, entry.name, entry.result, message)
        self.schedule_fit()
        if self.job or self._manual_entry is not None:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def _advice(self, entry, unavailable, **actions):
        result = advice(entry.result, busy=bool(unavailable), **actions)
        if entry is self._manual_entry:
            return replace(result, status="等待分析", title="当前诊断结束后自动开始", action="取消分析")
        if entry.result.state == "pending" and entry in self._automatic_entries:
            return replace(
                result, status="等待自动分析", title=self._waiting_reason or "等待本轮自动分析",
                next_step="无需操作。条件满足后，管理器会自动分析这个模板。",
                action="" if unavailable else "手动分析",
            )
        if unavailable and entry.result.state in ("pending", "cancelled", "error"):
            return replace(result, title=unavailable, next_step="可继续查看已有结果。")
        return result

