"""Three-zone queue layout. Original business widgets and signals are reused."""
from __future__ import annotations

import time
from html import escape
from ...core.download_progress import DownloadProgressSnapshot
from ...ui_state import QueueResultViewPreference
from ..theme.tokens import PageColors
from ..label_updates import set_label_text
from ..widgets.buttons import declare_button_role
from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget, QProgressBar, QBoxLayout,
)

from ...queue_monitor import STAGES, STAGE_LABELS, STATE_LABELS
from .queue_results import QueueResults, queue_disclosure
from ..icons import icon_pixmap, vector_icon
from ..dialogs.master_persist_confirm import ContentSizedLabel


def _label(text: str, role: str = "", parent=None) -> QLabel:
    result = ContentSizedLabel(text, parent) if role in ("muted", "notice") else QLabel(text, parent)
    result.setProperty("queueText", role)
    if role in ("muted", "notice"):
        result.setWordWrap(True)
    return result


def _row(*widgets) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def set_queue_clock(label, title, reading):
    if not isinstance(label, QLabel) or label.property("queueText") != "clock":
        label.setText(f"{title}\n{reading}")
        return
    value, qualifier = reading, ""
    if "（" in reading:
        value, suffix = reading.split("（", 1)
        qualifier = "　（" + suffix
    elif reading == "— 未等待":
        value, qualifier = "—", "　未等待"
    label.setText(
        f'<span style="font-size:13px">{escape(title)}</span><br>'
        f'<span style="font-size:20px;font-weight:700">{escape(value)}</span>'
        f'<span style="font-size:12px">{escape(qualifier)}</span>'
    )


from shiboken6 import isValid
from ..widgets.session_log_view import SessionLogSurface, SessionLogChannel

class _Divider(QFrame):
    def sizeHint(self):
        # Shared compact-card polish clears minimum heights. Preserve a real
        # one-pixel preferred height without changing that shared policy.
        return QSize(1, 1)


def _line(*, vertical=False):
    line = _Divider()
    line.setProperty("queueDivider", True)
    line.setProperty("queueDividerVertical", vertical)
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


def _compact(widget, width=None):
    widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    if width is not None:
        widget.setFixedWidth(width)
    return widget


def _heading(title, number=None):
    row = QHBoxLayout()
    row.setSpacing(10)
    if number is not None:
        badge = _label(str(number), "section")
        badge.setFixedSize(24, 24)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(badge)
    row.addWidget(_label(title, "title"))
    return row


def _card(name: str, title: str, parent: QWidget, number=None):
    frame = QFrame(parent)
    frame.setObjectName(name)
    frame.setProperty("queueCard", True)
    frame.setProperty("legacySectionCard", True)
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(10)
    if title:
        heading = _heading(title, number)
        heading.addStretch()
        layout.addLayout(heading)
    return frame, layout


class _ButtonIcon(QObject):
    """Keep existing vector icons in the button's current theme colour."""
    def __init__(self, button, name):
        super().__init__(button)
        self.button, self.name = button, name
        button.installEventFilter(self)
        self.refresh()

    def refresh(self):
        self.button.setIcon(vector_icon(self.name, color=self.button.palette().color(QPalette.ColorRole.ButtonText).name(), size=17))
        self.button.setIconSize(QSize(17, 17))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self.refresh()
        return False


def _icon(button, name):
    button._queue_icon = _ButtonIcon(button, name)
    return button


class _IconLabel(QLabel):
    def __init__(self, name, role="secondary"):
        super().__init__()
        self.name = name
        self.setFixedSize(17, 17)
        self.setProperty("queueText", role)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, icon_pixmap(self.name, self.palette().color(QPalette.ColorRole.WindowText).name(), 17))
        painter.end()


class QueueListenerButton(QPushButton):
    """A disclosure arrow uses the button's active theme text colour."""
    def __init__(self, parent=None):
        super().__init__("后台监听", parent)
        self.setObjectName("queueListenerToggle")
        self.setCheckable(True)
        self.setProperty("queueDisclosure", True)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.ButtonText), 2,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x = 5
        y = self.height() // 2
        if self.isChecked():
            painter.drawLine(x - 3, y - 2, x, y + 1)
            painter.drawLine(x, y + 1, x + 3, y - 2)
        else:
            painter.drawLine(x - 2, y - 3, x + 1, y)
            painter.drawLine(x + 1, y, x - 2, y + 3)
        painter.end()


class AccountProgressWidget(QFrame):
    """A read-only projection of the current run's immutable counters."""
    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.setObjectName("accountProgressPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setMinimumWidth(0)
        self._snapshot = None
        self._stage = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        title = _row(_label("账号级进度", "strong"))
        title.addStretch()
        title.addWidget(_label("按账号处理数统计", "muted"))
        root.addLayout(title)
        self.caption = _label("已完成处理", "muted")
        root.addWidget(self.caption)
        self.done = _label("0")
        self.done.setObjectName("accountProgressDone")
        self.total = _label("")
        self.total.setObjectName("accountProgressTotal")
        self.percentage = _label("—", "strong")
        self.percentage.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.percent_caption = _label("账号完成比例", "muted")
        self.percent_caption.setAlignment(Qt.AlignmentFlag.AlignRight)
        metric = _row(self.done, self.total, _label("个账号", "muted"))
        metric.setAlignment(Qt.AlignmentFlag.AlignBottom)
        metric.addStretch()
        ratio = QVBoxLayout()
        ratio.setSpacing(2)
        ratio.addWidget(self.percentage)
        ratio.addWidget(self.percent_caption)
        metric.addLayout(ratio)
        root.addLayout(metric)
        self.meter = QProgressBar(self)
        self.meter.setAccessibleName("账号已确认完成比例")
        self.meter.setRange(0, 1000)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(6)
        root.addWidget(self.meter)
        self.current = _label("", "notice")
        self.current.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.current)
        self.reconcile = _label("", "notice")
        root.addWidget(self.reconcile)
        root.addWidget(_line())
        details = QHBoxLayout()
        details.setSpacing(16)
        self.values = []
        for index, text in enumerate(("本模板已记录成功文件", "最近作品记录", "下载引擎日志", "总数核对")):
            if index:
                details.addWidget(_line(vertical=True))
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(_label(text, "muted"))
            label = _label("—", "notice")
            label.setProperty("accountProgressValue", True)
            label.setMinimumWidth(0)
            label.setTextFormat(Qt.TextFormat.PlainText)
            column.addWidget(label)
            details.addLayout(column, 1)
            self.values.append(label)
        root.addLayout(details)
        self.notice = QFrame(self)
        self.notice.setObjectName("accountProgressNotice")
        notice_row = QHBoxLayout(self.notice)
        notice_row.setContentsMargins(14, 10, 14, 10)
        notice_row.setSpacing(10)
        self.notice_icon = QLabel(self.notice)
        self.notice_icon.setFixedSize(22, 22)
        notice_row.addWidget(self.notice_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.notice_text = ContentSizedLabel("", self.notice, height_owner=self.notice)
        self.notice_text.setProperty("queueText", "notice")
        self.notice_text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.notice_text.setTextFormat(Qt.TextFormat.PlainText)
        notice_row.addWidget(self.notice_text, 1)
        root.addWidget(self.notice)
        self.help = _label("", "muted")
        root.addWidget(self.help)
        self.hide()
        theme = getattr(owner, "_modern_theme", None)
        if theme is not None:
            theme.theme_changed.connect(self._theme_changed)

    def _sync_progress_height(self):
        layout = self.layout()
        if layout is None:
            return
        minimum = layout.totalMinimumSize().height()
        if layout.hasHeightForWidth():
            minimum = max(minimum, layout.totalHeightForWidth(self.width()))
        if self.minimumHeight() != minimum:
            self.setMinimumHeight(minimum)
            self.updateGeometry()
        monitor = self.parentWidget()
        if monitor is not None and monitor.objectName() == "queueMonitor" and monitor.layout() is not None:
            monitor_layout = monitor.layout()
            monitor_layout.invalidate()
            minimum = monitor_layout.totalMinimumSize().height()
            if monitor_layout.hasHeightForWidth():
                minimum = max(minimum, monitor_layout.totalHeightForWidth(monitor.width()))
            if monitor.minimumHeight() != minimum:
                monitor.setMinimumHeight(minimum)
                monitor.updateGeometry()
            if not getattr(self, "_updating_monitor_layout", False):
                self._updating_monitor_layout = True
                try:
                    monitor_layout.invalidate()
                    monitor_layout.activate()
                finally:
                    self._updating_monitor_layout = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_progress_height()

    def _theme_changed(self, *_args):
        if self._snapshot is not None:
            self.render_progress(self._snapshot, stage=self._stage)

    def render_progress(self, snapshot: DownloadProgressSnapshot | None, *, now=None, stage="", sync_height=True):
        self._snapshot = snapshot
        self._stage = stage
        self.setVisible(snapshot is not None)
        if snapshot is None:
            return
        now = time.monotonic() if now is None else now
        s = snapshot
        percent = s.percentage
        stale = s.unavailable
        self.caption.setText("上次已确认完成处理" if s.mismatch or stale else "已完成处理")
        self.done.setText(str(s.completed))
        self.total.setText(f"/ {s.planned}")
        self.total.setVisible(not s.mismatch)
        self.percentage.setText("—" if percent is None else f"{percent:.1f}".rstrip("0").rstrip(".") + "%")
        self.percent_caption.setText("暂不提供百分比" if percent is None else "上次确认比例" if stale or s.limited else "账号完成比例")
        self.meter.setVisible(percent is not None)
        self.meter.setValue(round((percent or 0) * 10))
        if s.limited and s.terminal_count is not None:
            current = f"连续进度确认 {s.completed} 个，另有引擎收尾报告处理 {s.terminal_count} 个账号"
        elif s.terminal_count is not None:
            current = "本次账号处理已结束" if s.finished else f"本次确认处理 {s.completed} 个账号"
        elif s.limited:
            current = f"日志解析受限，保留已确认的 {s.completed} 个账号"
        elif s.current == s.planned and s.planned and not s.interrupted:
            current = f"正在处理最后一个账号（第 {s.current} 个），尚未收到收尾记录"
        elif s.current:
            current = f"{'中断时处于' if s.interrupted else '当前处理'}第 {s.current} / {s.planned} 个账号；当前账号完成尚未确认"
        else:
            current = "等待第一条账号处理记录；启动计划已确认"
        self.current.setText(("保留上次确认：" if s.mismatch or stale else "") + current)
        self.reconcile.setVisible(s.mismatch)
        self.reconcile.setText(f"启动计划 {s.planned} 个账号 · 日志总数 {s.logged_total if s.logged_total is not None else '尚未确认'} · {s.issue or '启动计划与日志不一致'}")
        work = f"{s.work_type} · {s.work_status}" if s.work_status else "未确认"
        if stage == "等待查看结果":
            activity = "等待查看"
        elif s.terminal_count is not None or stage or s.interrupted:
            activity = "引擎已结束" if s.terminal_count is not None or stage else "采样已停止"
        elif s.limited:
            activity = "日志解析受限"
        elif s.last_activity is None:
            activity = "尚未收到日志"
        else:
            age = max(0, int(now - s.last_activity))
            activity = f"{age} 秒前更新" if age < 15 else f"已 {age} 秒无新日志"
        check = "启动计划与日志不一致" if s.mismatch else "等待日志对账" if s.logged_total is None else "与启动计划一致"
        if s.issue and s.logged_total == s.planned:
            check = "日志证据待核对"
        if s.logged_total is None or (not s.files and (s.mismatch or stale or s.skipped_lines)):
            files = "未确认"
        else:
            files = f"{s.files:,}"
            if s.mismatch or stale:
                files += "（上次确认）"
            elif s.skipped_lines or s.interrupted or (s.terminal_count is not None and not s.files_complete):
                files += "（部分）"
        if s.work_status and (stale or s.mismatch):
            work += "（上次确认）"
        for label, text in zip(self.values, (files, work, activity, check)):
            label.setText(text)
        tone, message = "info", ""
        if s.mismatch:
            tone, message = "warning", "账号进度对账异常。保留此前确认数量，百分比暂不提供；冲突数据不能作为全部完成的依据。"
        elif stage in ("汇总失败", "汇总协议失败", "已取消", "汇总已取消", "中断待核对", "异常中止"):
            tone, message = "danger", f"{stage}。请查看队列运行日志，保留已确认的账号记录。"
        elif stale:
            tone, message = "warning", "暂时无法读取新增日志。保留上次确认值，不凭静默推断任务成功或失败。"
        elif s.limited:
            tone, message = "warning", f"日志解析受限，已跳过 {s.skipped_lines} 行超长日志。保留上次确认进度。"
        elif s.finished:
            tone = "success" if not stage else "info"
            message = {
                "结果汇总中": "正在汇总账号结果。",
                "等待查看结果": "结果已汇总，请在下载窗口按任意键继续。",
                "结果已汇总": "账号结果已汇总，等待收尾。",
                "已完成": "队列已结束，请查看本模板结果。",
                "后续处理中": "结果已汇总，正在执行后续处理。",
                "等待下一模板": "结果已汇总，等待下一模板。",
                "队列已暂停": "结果已汇总，队列已暂停。",
            }.get(stage, stage if stage and stage != "等待汇总" else "账号处理已结束，等待汇总。")
            message += "\n下载是否成功以最终账号汇总为准。"
        elif s.terminal_count is not None:
            tone, message = "warning", f"本次仅部分完成：{s.completed} / {s.planned}；另有 {s.planned - s.completed} 个未确认处理，不补齐为100%。"
        elif s.interrupted:
            tone, message = "danger", "运行已中断。\n未收到账号收尾结果，保留此前已确认完成的账号，后续结果仍须汇总核对。"
        elif not stage and s.quiet(now):
            tone, message = "warning", "可能处于批间等待（推断）\n根据账号位置和日志静默情况提示，不代表引擎已报告暂停；当前账号不提前计为完成。"
        if s.skipped_lines and not s.limited:
            message = (message + f" 已跳过 {s.skipped_lines} 行超长日志，后续账号进度已恢复。").strip()
        self.notice.setProperty("progressTone", tone)
        self.notice.setVisible(bool(message))
        self.notice_text.setText(message)
        self.help.setText("下载引擎日志反映引擎输出，下方队列日志记录管理器事件。完成处理不等于下载成功。"
                          if not s.mismatch else "对账异常不增删任务，也不自动取消当前下载。")
        self._apply_progress_theme(tone)
        if sync_height:
            self._sync_progress_height()

    def _apply_progress_theme(self, tone):
        from ..theme.tokens import LIGHT_THEME
        theme = getattr(self.owner, "_modern_theme", None)
        p = theme.palette if theme is not None else LIGHT_THEME
        dark = getattr(getattr(theme, "mode", None), "value", "") == "dark"
        foreground, background = {
            "success": (PageColors.SUCCESS_DARK_TEXT if dark else PageColors.SUCCESS_TEXT,
                        PageColors.SUCCESS_BACKGROUND_DARK if dark else PageColors.SUCCESS_BACKGROUND_LIGHT),
            "warning": (PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT,
                        PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT),
            "danger": ("#FF7182" if dark else p.danger_fg, "#381B23" if dark else "#FFF1F2"),
            "info": (p.primary_on_selected if dark else p.primary_fg,
                     PageColors.INFORMATION_BACKGROUND_DARK if dark else PageColors.INFORMATION_BACKGROUND_LIGHT),
        }[tone]
        icon_key = (tone, foreground)
        if getattr(self, "_notice_icon_key", None) != icon_key:
            self.notice_icon.setPixmap(vector_icon("check" if tone == "success" else "info", color=foreground, size=22).pixmap(22, 22))
            self._notice_icon_key = icon_key
        style = f'''
QFrame#accountProgressPanel {{ background:{p.surface};border:1px solid {p.border};border-radius:10px; }}
QFrame#accountProgressPanel QLabel {{ background:transparent;border:none;color:{p.text_primary};font-size:14px; }}
QFrame#accountProgressPanel QLabel[queueText="muted"] {{ color:{p.text_secondary};font-size:13px; }}
QFrame#accountProgressPanel QLabel[accountProgressValue="true"] {{ padding:0; }}
QFrame#accountProgressPanel QLabel#accountProgressDone {{ font-size:30px;font-weight:700; }}
QFrame#accountProgressPanel QLabel#accountProgressTotal {{ font-size:22px; }}
QFrame#accountProgressPanel QProgressBar {{ background:{p.surface_alt};border:none;border-radius:3px; }}
QFrame#accountProgressPanel QProgressBar::chunk {{ background:{p.primary};border-radius:3px; }}
QFrame#accountProgressPanel QFrame#accountProgressNotice {{ background:{background};border:1px solid {p.border};border-radius:8px; }}
QFrame#accountProgressPanel QFrame#accountProgressNotice QLabel {{ color:{foreground}; }}
QFrame#accountProgressPanel QFrame#accountProgressNotice QLabel[queueText="notice"] {{ padding:0; }}
'''
        if self.styleSheet() != style:
            self.setStyleSheet(style)
        line_height = self.notice_text.fontMetrics().lineSpacing()
        inset = max(0, (self.notice_icon.height() - line_height) // 2)
        self.notice_text.setContentsMargins(0, inset, 0, inset)
        if self.notice_text.isVisible():
            self.notice_text.sync_content_geometry()


class QueueMonitorWidget(QFrame):
    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.setObjectName("queueMonitor")
        self.setProperty("queueCard", True)
        self.setProperty("legacySectionCard", True)
        self.owner = owner
        root = QVBoxLayout(self)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        self.status = _label("尚未启动", "status")
        self.status.setMaximumWidth(160)
        heading = _heading("运行监视", 3)
        heading.addWidget(self.status)
        heading.addStretch()
        root.addLayout(heading)
        owner.review_elapsed_label = _label("")
        clocks = QHBoxLayout()
        clocks.setSpacing(14)
        for index, (label, title) in enumerate((
            (owner.task_elapsed_label, "本任务下载用时"), (owner.review_elapsed_label, "等待查看"),
            (owner.queue_elapsed_label, "本次队列总时长"),
        )):
            if index:
                clocks.addWidget(_line(vertical=True))
            label.setProperty("queueText", "clock")
            label.setProperty("queueAccent", index == 0)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            set_queue_clock(label, title, "未开始")
            clocks.addWidget(label, 1)
        root.addLayout(clocks)
        self.current = _label("尚未启动队列", "strong")
        self.description = _label("勾选模板后，可从运行控制区开始运行。", "secondary")
        self.position = _label("", "muted")
        self.position.setWordWrap(False)
        current_row = _row(self.current, self.description)
        current_row.addStretch()
        current_row.addWidget(self.position)
        root.addLayout(current_row)
        self.notice = _label("", "notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        root.addWidget(self.notice)
        self.countdown_notice = QFrame(self)
        self.countdown_notice.setObjectName("queueCountdownNotice")
        self.countdown_notice.setProperty("queueCountdown", True)
        countdown_row = QHBoxLayout(self.countdown_notice)
        countdown_row.setContentsMargins(14, 10, 14, 10)
        countdown_row.setSpacing(14)
        countdown_row.addWidget(_IconLabel("warning", "warning"))
        countdown_row.addWidget(_label("准备正常关机", "warning"))
        countdown_row.addStretch()
        self.countdown_remaining = _label("", "warning")
        countdown_row.addWidget(self.countdown_remaining)
        self.cancel_shutdown = declare_button_role(QPushButton("取消关机", self.countdown_notice), 'secondary')
        self.cancel_shutdown.setObjectName("queueCountdownCancel")
        self.cancel_shutdown.setProperty("legacyModernized", True)
        self.cancel_shutdown.clicked.connect(owner._queue_cancel_shutdown)
        self.cancel_shutdown.hide()
        countdown_row.addWidget(_compact(self.cancel_shutdown))
        self.countdown_notice.hide()
        root.addWidget(self.countdown_notice)
        flow = QHBoxLayout()
        flow.setSpacing(10)
        self.flow_nodes = []
        for index, title in enumerate(("下载", "结果汇总", "查看结果", "后续处理", "结束")):
            frame = QFrame(self)
            frame.setProperty("queueFlow", "waiting")
            row = QHBoxLayout(frame)
            row.setContentsMargins(12, 8, 12, 8)
            dot = _label(str(index + 1), "dot")
            dot.setFixedSize(22, 22)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dot.setProperty("queueMark", "waiting")
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(_label(title, "strong"))
            sub = _label("", "muted")
            texts.addWidget(sub)
            row.addWidget(dot)
            row.addLayout(texts, 1)
            flow.addWidget(frame, 1)
            self.flow_nodes.append((frame, dot, sub))
        root.addLayout(flow)
        self.account_progress = AccountProgressWidget(owner, self)
        root.addWidget(self.account_progress)
        self.results = QueueResults(self)
        root.addWidget(self.results)
        self.post_band = QFrame(self)
        self.post_band.setObjectName("queuePostBand")
        self.post_band.setProperty("queuePostBand", True)
        post_layout = QVBoxLayout(self.post_band)
        post_layout.setContentsMargins(14, 12, 14, 12)
        post_layout.setSpacing(8)
        self.post_scope = _label("各项按策略执行", "muted")
        self.post_scope.setWordWrap(False)
        post_heading = _row(_label("本轮后续处理", "strong"), self.post_scope)
        post_heading.setSpacing(18)
        post_heading.addStretch()
        post_layout.addLayout(post_heading)
        stages = QHBoxLayout()
        stages.setSpacing(18)
        self.stage_labels = {}
        for index, key in enumerate(STAGES):
            if index:
                stages.addWidget(_line(vertical=True))
            stage = QWidget(self.post_band)
            stage.setObjectName("queuePostStep_" + key)
            stage.setMinimumHeight(28)
            stage_row = QHBoxLayout(stage)
            stage_row.setContentsMargins(0, 0, 0, 0)
            stage_row.setSpacing(8)
            dot, title, status = _label(str(index + 1), "muted"), _label(STAGE_LABELS[key], "secondary"), _label("未启用", "status")
            dot.setFixedSize(20, 20)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dot.setProperty("queueMark", "waiting")
            stage_row.addWidget(dot)
            stage_row.addWidget(title)
            stage_row.addStretch()
            stage_row.addWidget(status)
            stages.addWidget(stage, 1)
            self.stage_labels[key] = dot, status
        post_layout.addLayout(stages)
        root.addWidget(self.post_band)
        self.log_panel = QFrame(self)
        self.log_panel.setObjectName("queueLogPanel")
        self.log_panel.setProperty("queuePanel", True)
        log_layout = QVBoxLayout(self.log_panel)
        log_layout.setContentsMargins(10, 4, 10, 4)
        log_layout.setSpacing(0)
        self.log_toggle = queue_disclosure("队列运行日志 · 管理器事件")
        log_heading = _row(self.log_toggle)
        log_layout.addLayout(log_heading)
        self.output = owner.queue_output
        self.output.setProperty("legacyModernized", True)
        self.output.setObjectName("queueLogOutput")
        self.output.setFixedHeight(176)
        self.output.setPlaceholderText("队列运行、下载结果汇总和后续处理信息会显示在这里。")
        self.log_surface = SessionLogSurface(self.output, "queue", self.log_panel)
        log_heading.addWidget(self.log_surface.badge)
        log_heading.addStretch()
        log_layout.addWidget(self.log_surface)
        self.log_surface.title.hide()
        self.log_toggle.bind_body(self.log_surface, self._resize_log)
        self.log_toggle.toggled.connect(self.log_toggle.set_body_visible)
        self.pause_scroll = self.log_surface.pause
        self.copy_log = self.log_surface.copy
        self.open_log = self.log_surface.full
        root.addWidget(self.log_panel)
        self._paused = False
        self._scroll_position = 0
        self._restore_pending = False
        self.pause_scroll.clicked.connect(self.toggle_scroll)
        self.output.textChanged.connect(self._log_changed)
        self.output.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.copy_log.clicked.connect(self.copy_visible_log)
        theme = getattr(owner, "_modern_theme", None)
        if theme is not None:
            theme.theme_changed.connect(self._refresh_status_theme)

    def _resize_log(self):
        self.log_panel.layout().invalidate()
        self.log_panel.updateGeometry()
        self.account_progress._sync_progress_height()

    def toggle_scroll(self):
        self._paused = not self._paused
        channel = getattr(self.output, "_ui_session_log_channel", None)
        if isinstance(channel, SessionLogChannel) and isValid(channel):
            channel.set_paused(self._paused)
            return
        self._scroll_position = self.output.verticalScrollBar().value()
        self.pause_scroll.setText("恢复滚动" if self._paused else "暂停滚动")
        if not self._paused:
            bar = self.output.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _log_changed(self):
        channel = getattr(self.output, "_ui_session_log_channel", None)
        if isinstance(channel, SessionLogChannel) and isValid(channel):
            channel.external_change()
            return
        if self._paused and not self._restore_pending:
            self._restore_pending = True
            QTimer.singleShot(0, self._restore_scroll)

    def _scroll_changed(self, value):
        channel = getattr(self.output, "_ui_session_log_channel", None)
        if isinstance(channel, SessionLogChannel) and isValid(channel):
            channel.remember_scroll(value)
            return
        if self._paused and not self._restore_pending:
            self._scroll_position = value

    def _restore_scroll(self):
        if self._paused:
            self.output.verticalScrollBar().setValue(self._scroll_position)
        self._restore_pending = False

    def copy_visible_log(self):
        QApplication.clipboard().setText(self.output.toPlainText())

    @staticmethod
    def _state(widget, name, value):
        if widget.property(name) != value:
            widget.setProperty(name, value)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def _refresh_status_theme(self, *_args):
        if self.status.property("queueStatus") != "warning":
            if self.status.styleSheet():
                self.status.setStyleSheet("")
            return
        theme = getattr(self.owner, "_modern_theme", None)
        dark = getattr(getattr(theme, "mode", None), "value", "") == "dark"
        foreground = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        background = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        style = f"color: {foreground}; background-color: {background};"
        if self.status.styleSheet() != style:
            self.status.setStyleSheet(style)

    def _mark(self, label, text):
        if text != "✓":
            if label.text() != text:
                label.setText(text)
            return
        # Match the accepted tick without relying on optional symbol fonts.
        dark = getattr(getattr(self.owner, "_modern_theme", None), "mode", None)
        color = QColor(PageColors.SUCCESS_DARK_TEXT if getattr(dark, "value", "") == "dark" else PageColors.SUCCESS_TEXT)
        size = max(12, label.width() - 4)
        signature = (size, color.rgba())
        if getattr(label, "_queue_tick", None) == signature and not label.pixmap().isNull():
            return
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 20, size / 20)
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(4, 10, 8, 14)
        painter.drawLine(8, 14, 16, 5)
        painter.end()
        label.setPixmap(pixmap)
        label._queue_tick = signature

    def render(self, state, *, phase=-1, status="尚未启动", current="尚未启动队列",
               description="", position="", keep_console=True, shutdown_seconds=None, account_progress=None):
        account_interrupted = (phase == 0 and isinstance(account_progress, DownloadProgressSnapshot)
                               and account_progress.interrupted)
        if account_interrupted:
            status = "账号处理已中断"
            description = "本次下载已中断，保留已确认的处理记录。"
            if getattr(self.owner, "queue_paused", False):
                description += " 后续队列已暂停。"
        now = time.monotonic()
        timing = getattr(self.owner, "_queue_timing", None)
        stage = status if phase > 0 or (timing and timing.end is not None) or status in ("等待下一模板", "队列已暂停") else ""
        self.account_progress.render_progress(account_progress, now=now, stage=stage, sync_height=False)
        self.results.refresh(timing, account_progress, status, getattr(self.owner, "_queue_monitor_total", 0), now,
                             sync_monitor=False)
        if timing and timing.rows and timing.current.stopped is not None:
            keep_console = timing.current.review_enabled
        header_status = status
        header_tone = "failed" if account_interrupted else ""
        if phase in (0, 1) and isinstance(account_progress, DownloadProgressSnapshot):
            progress = account_progress
            if progress.mismatch:
                header_status, header_tone = "总数对账异常", "warning"
            elif progress.unavailable:
                header_status, header_tone = "日志暂不可用", "warning"
            elif progress.limited:
                header_status, header_tone = "日志解析受限", "warning"
            elif progress.finished:
                if phase == 1:
                    header_tone = "completed"
            elif progress.terminal_count is not None:
                if phase == 1:
                    header_status, header_tone = "部分完成", "warning"
            elif progress.interrupted:
                pass
            elif phase == 0 and progress.quiet(now):
                header_status, header_tone = "可能节流等待", "warning"
            elif phase == 0 and not progress.current and progress.logged_total is None and progress.last_activity is None:
                header_status, header_tone = "等待日志", "running"
            elif phase == 0:
                header_tone = "running"
        summary_failed = status in ("汇总失败", "汇总协议失败", "汇总已取消")
        if summary_failed or "失败" in status or status in ("已取消", "后续动作已取消", "异常中止", "中断待核对"):
            header_status, header_tone = status, "failed"
        elif phase == 4:
            needs_review = (not self.results.panel.isHidden() and not self.results.alert.isHidden()
                            or account_progress is not None and (account_progress.mismatch
                                or account_progress.limited or account_progress.unavailable))
            if needs_review:
                header_status, header_tone = f"{status} · 待核对", "warning"
            else:
                header_tone = "completed"
        elif status in ("等待汇总", "等待资源", "后续动作未启动", "后续动作待核对", "正在结束队列"):
            header_tone = "warning"
        elif status == "结果汇总中" and not header_tone:
            header_tone = "running"
        self._state(self.status, "queueStatus", header_tone)
        self._refresh_status_theme()
        set_label_text(self.status, header_status)
        if hasattr(self.owner, "queue_control_status"):
            set_label_text(self.owner.queue_control_status, status)
        set_label_text(self.current, current)
        set_label_text(self.description, description)
        set_label_text(self.position, position)
        finished = phase == 4
        subs = ["查看下载窗口" if phase == 0 else "账号处理", "复核当前任务结果",
                "按任意键继续" if keep_console else "本次未启用",
                ("未启用，已跳过" if finished else "未启用") if state.disabled else "按所选策略执行",
                "队列完成" if finished else "等待队列收尾"]
        if summary_failed or status in ("等待汇总", "结果汇总中", "结果已汇总"):
            subs[1] = status
        if header_tone == "failed":
            subs[4] = status
        if phase == 3 and not state.disabled:
            subs[3] = status
            if state.terminal:
                subs[4] = "队列未完成"
        if timing and timing.rows and timing.current.review_start is not None:
            subs[2] = "已结束等待" if timing.current.review_end is not None else "按任意键继续"
        elif timing and timing.rows and keep_console and (phase > 2 or timing.end is not None):
            subs[2] = "等待时长未确认"
        for i, (frame, dot, sub) in enumerate(self.flow_nodes):
            skipped = (i == 2 and not keep_console) or (i == 3 and state.disabled)
            kind = "disabled" if skipped else "completed" if phase > i or finished else "running" if phase == i else "waiting"
            if status in ("已取消", "异常中止", "中断待核对") and phase == -1:
                if i == 0:
                    kind = "failed"
                    subs[i] = status
                elif not skipped and i < 4:
                    subs[i] = "已汇总" if i == 1 and timing and timing.summary is not None else "已停止"
                    kind = "completed" if subs[i] == "已汇总" else "waiting"
            elif summary_failed:
                if i == 0:
                    kind = "completed"
                elif i == 1:
                    kind = "failed"
                elif not skipped:
                    kind = "waiting"
                    if i < 4:
                        subs[i] = "未执行"
            elif i == 1 and status == "等待汇总":
                kind = "waiting"
            elif i == 1 and status == "结果已汇总":
                kind = "completed"
            elif i == 3 and not skipped and "失败" in status:
                kind = "failed"
            elif i == 3 and not skipped and phase == 3 and (state.terminal or status in ("等待资源", "后续处理待执行")):
                kind = "waiting"
            if account_interrupted and i == 0:
                kind = "failed"
            self._state(frame, "queueFlow", kind)
            self._state(dot, "queueMark", kind)
            self._mark(dot, "—" if skipped else "✓" if kind == "completed" else "!" if kind == "failed" else str(i + 1))
            set_label_text(sub, "账号处理已中断" if account_interrupted and i == 0 else
                           "未执行" if account_interrupted and not skipped else subs[i])
            # Reserve the actual wrapped height before laying out the next band.
            frame.setMinimumHeight(frame.layout().totalHeightForWidth(frame.width()))
        for index, (key, (dot, label)) in enumerate(self.stage_labels.items()):
            value = state.states[key]
            tone = {"empty": "completed", "review": "failed", "resource_wait": "waiting"}.get(value, value)
            self._mark(dot, "✓" if tone == "completed" else "!" if tone == "failed" else
                       str(index + 1) if tone in ("waiting", "running") else "—")
            self._state(dot, "queueMark", tone)
            set_label_text(label, STATE_LABELS[value])
            self._state(label, "queueStatus", tone)
        self.post_scope.setText("未启用，已跳过" if state.disabled and finished else
                                "本次后续处理未启用" if state.disabled else
                                "本轮：每个任务完成后" if state.scope and state.scope.timing == "batch" else
                                "本轮：整个队列完成后；每批项目不在此重跑" if state.scope else "各项按策略执行")
        waiting = status == "等待查看结果"
        self.notice.setVisible(waiting)
        self.countdown_notice.setVisible(shutdown_seconds is not None)
        self.cancel_shutdown.setVisible(shutdown_seconds is not None)
        if waiting:
            self.notice.setText("黑框保留等待人工查看；在下载器黑框按任意键后继续。")
        elif shutdown_seconds is not None:
            self.countdown_remaining.setText(f"剩余 {shutdown_seconds} 秒")
        # Layout the monitor after all three sections have their latest content.
        self.account_progress._sync_progress_height()


class _QueueColumns(QObject):
    """Switch presentation direction without reparenting business controls."""
    def __init__(self, owner, holder, columns):
        super().__init__(holder)
        self.owner, self.columns = owner, columns
        owner.installEventFilter(self)
        self.update_direction()

    def update_direction(self):
        stacked = self.owner.width() < 1600
        direction = QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        if self.columns.direction() != direction:
            self.columns.setDirection(direction)
        self.columns.setStretch(0, 0 if stacked else 7)
        self.columns.setStretch(1, 0 if stacked else 5)

    def eventFilter(self, watched, event):
        if watched is self.owner and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.update_direction()
        return super().eventFilter(watched, event)


def arrange_queue_page(page, root, items):
    owner = page._queue_owner
    controls = owner._queue_page_controls
    # takeAt() hands layout-item ownership to Python. Keep the retired layout
    # wrappers alive until their original QObject parent is destroyed; their
    # widgets are moved below, but the old layouts still belong to that parent.
    page._queue_retired_layout_items = tuple(item for item in items if item.layout() is not None)
    # Old containers become empty as their original widgets are reparented below.
    for item in items:
        if item.widget() is not None: item.widget().hide()
    controls['order_box'].hide()
    controls['options'].hide()
    root.setAlignment(Qt.AlignmentFlag.AlignTop)
    root.setSpacing(16)
    top = QWidget(page)
    top.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    columns = QHBoxLayout(top)
    columns.setContentsMargins(0, 0, 0, 0)
    columns.setSpacing(16)
    left = QVBoxLayout()
    left.setSpacing(16)
    arrangement, layout = _card("queueArrangement", "队列编排", page, 1)
    arrangement.setProperty("legacyMatchRowHeight", True)
    arrangement.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    layout.itemAt(0).layout().addWidget(_compact(_icon(controls['refresh'], "refresh")))
    owner.queue_selected_count = _label("已选 0 / 0", "strong")
    owner.queue_selected_count.setProperty("queueAccent", True)
    owner.queue_highlight_count = _label("未高亮模板", "secondary")
    summary = _row(owner.queue_selected_count)
    divider = _line(vertical=True)
    divider.setFixedHeight(14)
    summary.addWidget(divider)
    summary.addWidget(owner.queue_highlight_count)
    summary.addStretch()
    summary_note = _label("勾选参与运行 · 高亮用于排序", "muted")
    summary_note.setWordWrap(False)
    summary.addWidget(summary_note)
    layout.addLayout(summary)
    owner.task_list.setProperty("queueFlexibleHeight", True)
    owner.task_list.setMinimumHeight(116)
    owner.task_list.setMaximumHeight(16777215)
    owner.task_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    layout.addWidget(owner.task_list, 1)
    layout.addWidget(_label("点整行同时高亮并切换勾选；拖动经过多行可批量勾选。", "muted"))
    layout.addWidget(_label("调整高亮项的位置", "strong"))
    sort = _row(_compact(owner.queue_move_target, 190), _label("第", "secondary"),
                _compact(owner.queue_move_position, 78), _compact(controls['move']))
    sort.addStretch()
    sort.addWidget(_compact(controls['restore']))
    layout.addLayout(sort)
    layout.addWidget(_label("也可用 Alt + ↑ / ↓ 调整顺序。文件拖放保持关闭。", "muted"))
    layout.addWidget(_line())
    batch = _row(_compact(controls['all']), _compact(controls['clear']))
    batch.addStretch()
    owner.queue_delete_hint = _label("删除仅影响已选模板", "muted")
    batch.addWidget(owner.queue_delete_hint)
    batch.addWidget(_compact(controls['delete']))
    layout.addLayout(batch)
    tools, tools_layout = _card("queueAuxiliary", "辅助工具", page)
    tools_layout.itemAt(0).layout().addWidget(_label("与本次队列运行分开", "muted"))
    controls['open_logs'].setText("打开管理器日志")
    tools_layout.addLayout(_row(_icon(controls['open_tasks'], "folder"),
                               _icon(controls['open_videos'], "folder"),
                               _icon(controls['open_logs'], "clipboard"),
                               _icon(controls['native_logs'], "clipboard")))
    tools_layout.addWidget(_line())
    listener_button = QueueListenerButton(tools)
    listener_button.setProperty("legacyModernized", True)
    listener_row = _row(_compact(listener_button), _label("展开启停入口", "muted"))
    listener_row.addStretch()
    tools_layout.addLayout(listener_row)
    listener = QWidget(tools)
    listener_layout = QVBoxLayout(listener)
    listener_layout.setContentsMargins(0, 0, 0, 0)
    listener_layout.addWidget(_label("启动后切换到下载器剪贴板监听；停止后恢复批量下载方式。", "muted"))
    listener_actions = _row(_compact(owner.monitor_start_button), _compact(owner.monitor_stop_button))
    listener_actions.addStretch()
    listener_layout.addLayout(listener_actions)
    listener.hide()
    listener_button.toggled.connect(listener.setVisible)
    tools_layout.addWidget(listener)
    left.addWidget(arrangement, 1)
    left.addWidget(tools)
    columns.addLayout(left, 7)
    control, layout = _card("queueControl", "运行控制", page, 2)
    control.setProperty("legacyMatchRowHeight", True)
    control.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    owner.queue_control_status = _label("尚未启动", "status")
    layout.itemAt(0).layout().addWidget(owner.queue_control_status)
    owner.queue_run_button.setProperty("legacyRole", "primary")
    owner.queue_activate_button.setProperty("legacyRole", "tertiary")
    owner.queue_activate_button.setObjectName("queueApplyTemplate")
    launch = _row(_icon(owner.queue_run_button, "play"), _compact(owner.queue_pause_button, 130))
    launch.setStretch(0, 1)
    layout.addLayout(launch)
    layout.addWidget(_label("按列表顺序逐个应用并运行已勾选的模板。", "muted"))
    secondary = QHBoxLayout()
    secondary.setSpacing(16)
    for button, hint in ((controls['run_current'], "使用当前正式配置，不重新选模板。"),
                         (owner.queue_activate_button, "只改正式配置，不启动下载；需只选一个模板。")):
        group = QVBoxLayout()
        group.setSpacing(6)
        group.addWidget(button)
        group.addWidget(_label(hint, "muted"))
        secondary.addLayout(group, 1)
    layout.addLayout(secondary)
    layout.addWidget(_line())
    interruption_group = QFrame(control)
    interruption_group.setObjectName("queueInterruptionGroup")
    interruption_layout = QVBoxLayout(interruption_group)
    interruption_layout.setContentsMargins(12, 12, 12, 12)
    interruption_layout.addWidget(_label("中断与续跑", "strong"))
    interruption_layout.addWidget(_label("先处理其他任务时，保存原队列并停止当前下载，稍后从所选快照继续。", "muted"))
    layout.addWidget(interruption_group)
    # Keep business controls on their established control card; only the
    # descriptive heading uses the inset surface.
    owner.queue_save_interruption_button = declare_button_role(QPushButton("保存并中断", control), 'secondary')
    owner.queue_save_interruption_button.setObjectName("queueSaveInterruption")
    def interruption_button_theme(*_args):
        from ..theme.tokens import LIGHT_THEME
        provider = getattr(owner, "_modern_theme", None)
        p = provider.palette if provider else LIGHT_THEME
        dark = provider is not None and provider.palette.surface.upper() != "#FFFFFF"
        fg = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        bg = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        interruption_group.setStyleSheet(f'QFrame#queueInterruptionGroup {{background:{p.surface_alt};border:1px solid {p.border_strong};border-radius:10px;}} QFrame#queueInterruptionGroup QLabel {{background:transparent;border:none;}}')
        owner.queue_save_interruption_button.setStyleSheet(f'QPushButton#queueSaveInterruption {{background:{p.surface};color:{fg};border:1px solid {fg};}} QPushButton#queueSaveInterruption:hover {{background:{bg};}} QPushButton#queueSaveInterruption:disabled {{background:{p.surface_alt};color:{p.text_muted};border-color:{p.border};}}')
        for name in ("queue_resume_saved_button", "queue_interruption_history_button"):
            entry = getattr(owner, name, None)
            if entry is not None:
                entry.setStyleSheet(f'QPushButton {{background:{p.surface};color:{p.text_primary};border:1px solid {p.border_strong};border-radius:8px;min-height:36px;padding:0 12px;}} QPushButton:hover {{background:{p.surface_hover};}} QPushButton:disabled {{background:{p.surface_alt};color:{p.text_muted};border-color:{p.border};}}')
    if getattr(owner, "_modern_theme", None) is not None:
        owner._modern_theme.theme_changed.connect(interruption_button_theme)
    owner.queue_resume_saved_button = declare_button_role(QPushButton("继续已保存任务", control), 'secondary')
    owner.queue_save_interruption_button.setEnabled(False)
    owner.queue_resume_saved_button.setEnabled(False)
    interruption_button_theme()
    owner.queue_save_interruption_button.setAccessibleName("保存原队列并中断当前下载")
    owner.queue_save_interruption_button.clicked.connect(owner._request_queue_interruption)
    owner.queue_resume_saved_button.clicked.connect(owner._open_saved_queue)
    layout.addLayout(_row(owner.queue_save_interruption_button, owner.queue_resume_saved_button))
    owner.queue_interruption_notice = _label("尚未保存本次中断记录。查看历史不会自动续跑。", "notice")
    layout.addWidget(owner.queue_interruption_notice)
    layout.addWidget(_line())
    layout.addWidget(_label("后续处理", "strong"))
    for title, widget in (("截图归档", owner.queue_screenshot_mode), ("索引刷新", owner.queue_index_mode)):
        caption = _label(title, "secondary")
        caption.setFixedWidth(100)
        widget.setMaximumWidth(590)
        row = _row(caption, widget)
        row.setStretch(1, 1)
        layout.addLayout(row)
    owner.queue_cleanup_gate = QWidget(control)
    cleanup_layout = QVBoxLayout(owner.queue_cleanup_gate)
    cleanup_layout.setContentsMargins(0, 0, 0, 0)
    cleanup_layout.addWidget(owner.queue_cleanup)
    layout.addWidget(owner.queue_cleanup_gate)
    owner.queue_cleanup_reason = _label("索引未启用，清理已关闭。", "muted")
    layout.addWidget(owner.queue_cleanup_reason)
    risk = QFrame(control)
    risk.setProperty("queueRisk", True)
    risk_layout = QVBoxLayout(risk)
    risk_layout.setContentsMargins(16, 14, 16, 14)
    risk_layout.setSpacing(8)
    risk_heading = _row(_IconLabel("warning", "warning"), _label("需要留意的运行选项", "warning"))
    risk_heading.addStretch()
    risk_layout.addLayout(risk_heading)
    owner.queue_pause_console.setText("下载结束后保留黑框，查看结果")
    risk_layout.addWidget(owner.queue_pause_console)
    risk_layout.addWidget(_label("每个任务需在下载器窗口按键，之后才会继续后续处理。", "secondary"))
    risk_layout.addWidget(_line())
    owner.queue_shutdown.setText("全部完成后正常关机")
    risk_layout.addWidget(owner.queue_shutdown)
    risk_layout.addWidget(_label("下载、汇总和后续处理均成功后，开始60秒倒计时，可取消。", "secondary"))
    layout.addWidget(risk)
    layout.addWidget(_line())
    cancel_hint = _label("结束当前下载，并停止剩余队列", "muted")
    cancel_hint.setWordWrap(False)
    cancel_row = _row(cancel_hint)
    cancel_row.addStretch()
    cancel_row.addWidget(_compact(owner.queue_cancel_button))
    layout.addLayout(cancel_row)
    columns.addWidget(control, 5)
    page._queue_columns = _QueueColumns(owner, top, columns)
    root.addWidget(top)
    owner.queue_monitor_widget = QueueMonitorWidget(owner, page)
    root.addWidget(owner.queue_monitor_widget)
    owner.queue_interruption_review = _label("中断作品复核：续跑结束后请核对原中断位置，运行结束不代表作品齐全。", "notice")
    root.addWidget(owner.queue_interruption_review)
    owner.queue_interruption_history_button = declare_button_role(QPushButton("查看已保存任务与人工复核记录", page), 'secondary')
    owner.queue_interruption_history_button.clicked.connect(owner._open_saved_queue)
    owner.queue_interruption_history_button.setEnabled(False)
    interruption_button_theme()
    root.addWidget(owner.queue_interruption_history_button)
    # Reparented originals were explicitly hidden in their old page by Qt.
    for widget in controls.values():
        if widget not in (controls['order_box'], controls['options']): widget.show()
    for widget in (owner.task_list, owner.queue_move_target, owner.queue_move_position,
                   owner.queue_cleanup, owner.queue_pause_console, owner.queue_shutdown,
                   owner.queue_screenshot_mode, owner.queue_index_mode,
                   owner.queue_elapsed_label, owner.task_elapsed_label, owner.queue_output,
                   owner.queue_pause_button, owner.queue_cancel_button, owner.queue_run_button,
                   owner.queue_activate_button): widget.show()
    def counts_changed(*_):
        from shiboken6 import isValid
        owner._queue_counts_changed()
        if isValid(owner.task_list) and isValid(owner.queue_delete_hint):
            count = sum(owner.task_list.item(i).checkState() == Qt.CheckState.Checked
                        for i in range(owner.task_list.count()))
            owner.queue_delete_hint.setText(f"已选 {count} 个模板" if count else "删除仅影响已选模板")
    owner.task_list.itemChanged.connect(counts_changed)
    owner.task_list.currentRowChanged.connect(counts_changed)
    for signal in (owner.task_list.model().rowsInserted, owner.task_list.model().rowsRemoved, owner.task_list.model().modelReset):
        signal.connect(counts_changed)
    for widget in (owner.queue_screenshot_mode, owner.queue_index_mode):
        widget.currentIndexChanged.connect(lambda *_: owner._queue_monitor_options_changed())
    owner.queue_cleanup.toggled.connect(lambda *_: owner._queue_monitor_options_changed())
    counts_changed()
    owner._queue_monitor_options_changed()


from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QFormLayout
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QGroupBox
from PySide6.QtGui import QKeySequence
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QSpinBox
from PySide6.QtWidgets import QTextEdit
from douk_manager.queue_monitor import QueueMonitorState

def build_queue_page(owner, *, task_list_factory) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    label = QLabel(
        "这里列出的是可反复使用的任务模板，不是历史记录。请勾选模板；激活或运行时，"
        "管理器会先备份，再将它复制为下载器唯一读取的正式 settings.json。任何时候只"
        "启动一个下载引擎主程序，共用唯一 DouK-Downloader.db。自动模式使用 "
        "run_command = 5 1 1 Q，会直接进入抖音批量账号下载。"
    )
    label.setWordWrap(True)
    layout.addWidget(label)
    task_row = QHBoxLayout()
    owner.task_list = task_list_factory()
    owner.task_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    owner.task_list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
    owner.task_list.setDragEnabled(False)
    owner.task_list.setAcceptDrops(False)
    owner.task_list.viewport().setAcceptDrops(False)
    owner.task_list.setDropIndicatorShown(False)
    owner.task_list.setDefaultDropAction(Qt.DropAction.IgnoreAction)
    owner.task_list.setToolTip(
        "勾选决定是否参加队列；高亮一项后使用右侧位置控制，"
        "或按 Alt+↑ / Alt+↓ 移动。列表拖放已完全关闭。"
    )
    owner.task_list.itemChanged.connect(owner._task_check_changed)
    task_row.addWidget(owner.task_list, 1)

    order_box = QGroupBox("调整队列顺序")
    order_box.setMinimumWidth(220)
    order_layout = QVBoxLayout(order_box)
    order_help = QLabel("先高亮一个任务，再选择位置；勾选状态不受影响。")
    order_help.setWordWrap(True)
    order_layout.addWidget(order_help)
    owner.queue_move_target = QComboBox()
    order_layout.addWidget(owner.queue_move_target)
    position_row = QHBoxLayout()
    position_row.addWidget(QLabel("指定第几位"))
    owner.queue_move_position = QSpinBox()
    owner.queue_move_position.setRange(1, 1)
    owner.queue_move_position.setSuffix(" 位")
    owner.queue_move_position.setKeyboardTracking(False)
    owner.queue_move_position.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    position_row.addWidget(owner.queue_move_position, 1)
    order_layout.addLayout(position_row)
    owner.queue_move_target.currentIndexChanged.connect(
        owner._update_move_position_enabled
    )
    owner.task_list.currentRowChanged.connect(owner._task_highlight_changed)
    move_button = declare_button_role(QPushButton("移动高亮任务"), 'secondary')
    move_button.clicked.connect(owner._move_highlighted_task)
    order_layout.addWidget(move_button)
    owner.queue_move_up_shortcut = QShortcut(QKeySequence("Alt+Up"), owner.task_list)
    owner.queue_move_up_shortcut.setContext(
        Qt.ShortcutContext.WidgetWithChildrenShortcut
    )
    owner.queue_move_up_shortcut.activated.connect(
        lambda: owner._move_highlighted_task_by_action("up")
    )
    owner.queue_move_down_shortcut = QShortcut(
        QKeySequence("Alt+Down"), owner.task_list
    )
    owner.queue_move_down_shortcut.setContext(
        Qt.ShortcutContext.WidgetWithChildrenShortcut
    )
    owner.queue_move_down_shortcut.activated.connect(
        lambda: owner._move_highlighted_task_by_action("down")
    )
    restore_button = declare_button_role(QPushButton("恢复按 A 编号排序"), 'secondary')
    restore_button.setToolTip("清除人工调整的槽位顺序，恢复按任务首个 A 编号自然排序。")
    restore_button.clicked.connect(owner._restore_task_order)
    order_layout.addWidget(restore_button)
    select_all = declare_button_role(QPushButton("全选模板"), 'secondary')
    select_all.setToolTip("勾选下载队列中的全部模板。")
    select_all.clicked.connect(lambda: owner._set_all_task_checks(True))
    clear_all = declare_button_role(QPushButton("取消全选"), 'secondary')
    clear_all.setToolTip("取消下载队列中全部模板的勾选。")
    clear_all.clicked.connect(lambda: owner._set_all_task_checks(False))
    delete = declare_button_role(QPushButton("删除已选模板"), 'danger')
    delete.setToolTip(
        "只删除 Data/Tasks 中勾选的模板，不删除排队任务、历史日志或数据库。"
    )
    delete.clicked.connect(owner._delete_selected_tasks)
    for button in (select_all, clear_all, delete):
        order_layout.addWidget(button)
    order_note = QLabel(
        "精确移动、Alt+↑ / Alt+↓ 和顺序执行共用同一顺序，重启后保留；"
        "列表不支持拖放。"
    )
    order_note.setWordWrap(True)
    order_layout.addWidget(order_note)
    order_layout.addStretch()
    task_row.addWidget(order_box)
    layout.addLayout(task_row, 1)
    options = QGroupBox("本次队列后续动作")
    form = QFormLayout(options)
    owner.queue_screenshot_mode = owner._post_combo(owner.controller.config.screenshot_post_mode)
    owner.queue_index_mode = owner._post_combo(owner.controller.config.index_post_mode)
    owner.queue_cleanup = QCheckBox("索引刷新后再次扫描并重试清理")
    owner.queue_cleanup.setChecked(owner.controller.config.cleanup_after_index)
    owner.queue_cleanup.setToolTip(
        "索引刷新本身已自动清理两类受管快捷方式；勾选后会再运行一次独立清理，"
        "用于复查或重试第一次删除失败的项目。"
    )
    owner.queue_pause_console = QCheckBox(
        "下载结束后保留黑框，查看统计后按任意键关闭（手动检查推荐）"
    )
    owner._queue_result_view_preference = QueueResultViewPreference(owner._window_state_store)
    owner.queue_pause_console.setChecked(owner._queue_result_view_preference.checked)
    owner.queue_pause_console.setToolTip(
        "当前任务完成后保留下载引擎黑框，按任意键才会进入后续队列；"
        "会影响暂停队列和完成后关机倒计时。完全无人值守时请取消勾选。"
    )
    owner.queue_pause_console.stateChanged.connect(
        lambda state: owner._result_view_option_changed("queue", state)
    )
    owner.queue_pause_console.toggled.connect(owner._remember_queue_result_view)
    owner.queue_pause_button = declare_button_role(QPushButton("暂停队列"), 'secondary')
    owner.queue_pause_button.setToolTip(
        "只暂停队列继续启动下一个模板，不会暂停当前已经运行的下载进程；"
        "用于和以后可能支持的“暂停当前下载”区分。"
    )
    owner.queue_pause_button.clicked.connect(owner._toggle_queue_pause)
    owner.queue_cancel_button = declare_button_role(QPushButton("取消全部下载任务"), 'danger')
    owner.queue_cancel_button.setToolTip(
        "立即结束当前由管理器启动的批量下载进程，并清空本次剩余模板队列；"
        "不会删除任务模板、历史日志、settings 或数据库。"
    )
    owner.queue_cancel_button.clicked.connect(owner._cancel_all_downloads)
    owner.queue_shutdown = QCheckBox("全部任务完成后正常关机（60秒倒计时，可取消）")
    owner.queue_shutdown.setToolTip(
        "仅在所有任务、结果汇总和后续动作成功后执行；采集服务启用/运行时不可勾选。"
        "完全无人值守下载并关机时，请取消结果查看；若同时勾选结果查看，"
        "必须按任意键确认后才会进入关机倒计时。使用 Windows 正常关机，"
        "不强制关闭其他应用。"
    )
    owner.queue_shutdown.stateChanged.connect(owner._shutdown_option_changed)
    form.addRow("截图归档", owner.queue_screenshot_mode)
    form.addRow("索引刷新", owner.queue_index_mode)
    form.addRow("清理复查", owner.queue_cleanup)
    form.addRow("结果查看", owner.queue_pause_console)
    form.addRow("队列控制", owner.queue_pause_button)
    form.addRow("终止任务", owner.queue_cancel_button)
    owner.queue_elapsed_label = QLabel("本次队列总时长：未开始")
    owner.task_elapsed_label = QLabel("本任务下载用时：未开始")
    form.addRow("耗时统计", owner.queue_elapsed_label)
    form.addRow("", owner.task_elapsed_label)
    form.addRow("完成后动作", owner.queue_shutdown)
    layout.addWidget(options)
    # Keep the action buttons in two predictable rows.  The queue page has
    # enough actions that a single horizontal row becomes unreadable at
    # the minimum window width.
    buttons = QGridLayout()
    refresh = declare_button_role(QPushButton("刷新任务列表"), 'secondary')
    owner.task_refresh_button = refresh
    refresh.clicked.connect(owner.refresh_tasks)
    activate = declare_button_role(QPushButton("应用为正式 setting"), 'secondary')
    owner.queue_activate_button = activate
    activate.setToolTip("只能勾选一个模板；将模板复制为下载器唯一读取的正式 setting。")
    activate.clicked.connect(owner._activate_selected_task)
    run_current = declare_button_role(QPushButton("运行当前 setting"), 'secondary')
    run_current.setToolTip("直接运行当前正式 setting，不重新选择模板。")
    run_current.clicked.connect(owner._start_current)
    run_queue = declare_button_role(QPushButton("按顺序运行已选"), 'secondary')
    owner.queue_run_button = run_queue
    run_queue.setToolTip("按列表当前顺序逐个激活并运行已勾选模板。")
    run_queue.clicked.connect(owner._start_queue)
    native_logs = declare_button_role(QPushButton("打开下载器日志"), 'secondary')
    native_logs.setToolTip("打开下载引擎 Volume/Log 原生日志目录。")
    native_logs.clicked.connect(
        lambda: owner._open_path(owner.controller.paths.volume / "log")
    )
    open_tasks = declare_button_role(QPushButton("打开任务目录"), 'secondary')
    open_tasks.setToolTip("打开 Data/Tasks 模板目录。")
    open_tasks.clicked.connect(lambda: owner._open_path(owner.controller.paths.tasks))
    open_videos = declare_button_role(QPushButton("打开视频目录"), 'secondary')
    open_videos.setToolTip("打开设置中配置的视频下载保存目录；目录不存在时提示，不创建目录。")
    open_videos.setAccessibleName("打开视频下载保存目录")
    open_videos.clicked.connect(owner._open_video_directory)
    owner.queue_open_video_directory_button = open_videos
    open_logs = declare_button_role(QPushButton("打开日志目录"), 'secondary')
    open_logs.setToolTip("打开管理器 Logs 目录，查看任务结果和管理器日志。")
    open_logs.clicked.connect(lambda: owner._open_path(owner.controller.paths.logs))
    owner.monitor_start_button = declare_button_role(QPushButton("启动后台监听"), 'secondary')
    owner.monitor_start_button.setToolTip(
        "把正式 setting 的 run_command 原子切换为 6，启动下载引擎剪贴板监听；"
        "停止监听后恢复为 5 1 1 Q。"
    )
    owner.monitor_start_button.clicked.connect(owner._start_monitor)
    owner.monitor_stop_button = declare_button_role(QPushButton("停止后台监听"), 'secondary')
    owner.monitor_stop_button.setToolTip(
        "向监听进程发送正常停止信号并等待退出；确认退出后才恢复批量下载命令。"
    )
    owner.monitor_stop_button.clicked.connect(owner._stop_monitor)
    queue_buttons = (
        refresh, activate, run_current, run_queue, open_tasks, open_videos, open_logs, native_logs,
        owner.monitor_start_button, owner.monitor_stop_button,
    )
    for index, button in enumerate(queue_buttons):
        buttons.addWidget(button, index // 5, index % 5)
    for column in range(5):
        buttons.setColumnStretch(column, 1)
    layout.addLayout(buttons)
    owner.queue_output = QTextEdit()
    owner.queue_output.setReadOnly(True)
    if owner._queue_result_view_preference.warning:
        owner._append_info(owner.queue_output, owner._queue_result_view_preference.warning)
    layout.addWidget(owner.queue_output, 1)
    owner._queue_monitor_state = QueueMonitorState()
    owner._queue_page_controls = {
        "order_box": order_box, "options": options, "refresh": refresh,
        "move": move_button, "restore": restore_button, "all": select_all,
        "clear": clear_all, "delete": delete, "run_current": run_current,
        "open_tasks": open_tasks, "open_videos": open_videos,
        "open_logs": open_logs, "native_logs": native_logs,
    }
    page._queue_owner = owner
    return page
