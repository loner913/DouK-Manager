"""Non-blocking reader for the current queue. It never owns a queue resource."""
from __future__ import annotations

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
    def __init__(self, source):
        self.source = source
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
        self._auto_entry = None
        self._resized = False

    def _busy(self):
        w = self.owner
        timer = getattr(w, "shutdown_timer", None)
        return bool(self.closed or w.controller.startup_state is not StartupState.READY
                    or w.queue_active or getattr(w.controller, "_last_engine_running", False)
                    or (timer and timer.isActive()))

    def _queue(self):
        return getattr(getattr(self.owner, "queue_monitor_widget", None), "results", None)

    @_observer
    def begin(self, timing):
        self.auto.stop()
        self._auto_entry = None
        if len(timing.rows) == 1:
            self.entries.clear()
            self.selected = self.pin = None
        self.latest = None
        if self.job:
            self._cancel("pending")
        self.render()

    @_observer
    def remember(self, timing, run, summary):
        if (self.closed or not timing or timing.run is not run or not timing.rows
                or not isinstance(summary, DownloadSummary) or not getattr(run, "task_log", None)):
            return
        key = self.owner._canonical_task_log(run.task_log)
        source = Source.from_summary(summary)
        entry = _Entry(key, len(timing.rows), timing.current.name, source, source.base)
        self.entries[key] = self.latest = entry
        self.select()

    @_observer
    def ended(self, timing):
        if self.closed:
            return
        self._auto_entry = self.latest if timing.reason == "已完成" else None
        # The normal queue continuation and shutdown decision run first.
        self.auto.start(0)

    @_observer
    def _automatic(self):
        entry, self._auto_entry = self._auto_entry, None
        if entry and entry is self.latest and entry.result.state == "pending" and not self._busy():
            self.start(entry)
        else:
            self.render()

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
        if self.job and self.job[0] is entry:
            self._cancel("cancelled")
        elif not self.job and not self._busy():
            self.start(entry)

    def start(self, entry):
        if self._busy() or self.job or self.entries.get(entry.key) is not entry:
            return
        job = _Read(entry.source)
        self.job = entry, job
        entry.result = replace(entry.source.base, state="running")
        try:
            Thread(target=job.run, daemon=True, name="DownloadDiagnostics").start()
        except RuntimeError:
            self.job = None
            entry.result = job.result
        self.render()

    def _cancel(self, state):
        entry, job = self.job
        job.cancel.set()
        self.job = None
        entry.result = replace(entry.source.base, state=state)
        self.render()

    @_observer
    def poll(self):
        if self.closed:
            return
        if self.job:
            entry, job = self.job
            if self._busy():
                self._cancel("pending")
                return
            if job.finished.is_set():
                self.job = None
                if self.entries.get(entry.key) is entry:
                    entry.result = job.result
                self.render()
        elif not self._busy():
            self.render()

    def stop(self):
        self.closed = True
        for timer in (self.timer, self.auto, self.reveal, self.fit):
            timer.stop()
        if self.job:
            self.job[1].cancel.set()
            self.job = None

    def render(self):
        if self.closed:
            return
        queue = self._queue()
        latest = self.latest
        busy = self._busy()
        if queue is not None and (latest or not queue.diagnostic.isHidden()):
            if latest:
                result = latest.result
                queue.diagnostic.render(latest.key, latest.number, latest.name, result,
                                        advice(result, busy=busy or bool(self.job)))
            else:
                queue.diagnostic.hide()
            queue._resize_parent()
        entry = self.selected
        if not entry:
            self.panel.hide()
        else:
            w = self.owner
            timing = w._queue_timing
            later = len(timing.rows) if timing and len(timing.rows) > entry.number else 0
            message = advice(entry.result, busy=busy or bool(self.job), later=later,
                             queue_available=entry is latest and queue is not None and not queue.panel.isHidden(),
                             log_available=w.dashboard_task_selector.currentData() == entry.key
                             and w.dashboard_open_task_button.isEnabled())
            self.panel.render(entry.key, entry.number, entry.name, entry.result, message)
        self.schedule_fit()
        if self.job:
            self.timer.start(80)
        elif busy and self.entries:
            self.timer.start(600)
        else:
            self.timer.stop()

