"""Read-only presentation of the current run and per-template observations."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (
    QAbstractTableModel, QCoreApplication, QEasingCurve, QEvent, QModelIndex, QRect, Qt, QTimer,
)
from PySide6.QtGui import QBrush, QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QSizePolicy,
    QScrollArea, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTableView, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout,
)

from ...core.download_summary import AccountStatus, DownloadSummary, _has_traceable_partial_details
from ...queue_timing import clock_text, template_metrics
from ..dialogs.master_persist_confirm import ContentSizedLabel
from ..theme.tokens import LIGHT_THEME, PageColors


CATEGORIES = {
    AccountStatus.DOWNLOADED: "有新下载", AccountStatus.ALL_SKIPPED: "全部跳过",
    AccountStatus.NO_ELIGIBLE_WORKS: "无符合条件作品", AccountStatus.PRIVATE: "私密提示",
    AccountStatus.ERROR: "处理异常", AccountStatus.INTERRUPTED: "中断",
}


def _caption(text="", role="secondary"):
    label = ContentSizedLabel(text)
    label.setProperty("queueText", role)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class _QueueDisclosure(QToolButton):
    _COLLAPSE_STEPS = 14

    def __init__(self):
        super().__init__()
        self._activating = False
        self._body_limits = None
        self._collapse = QTimer(self)
        self._collapse.setTimerType(Qt.TimerType.PreciseTimer)
        self._collapse.setInterval(16)
        self._collapse.timeout.connect(self._advance_collapse)
        self._easing = QEasingCurve(QEasingCurve.Type.InOutSine)

    def bind_body(self, body, relayout):
        self._body = body
        self._relayout = relayout
        body.hide()

    def nextCheckState(self):  # noqa: N802
        # Mouse and keyboard activation can animate. A render/reset still
        # applies programmatic setChecked changes immediately.
        self._activating = True
        try:
            super().nextCheckState()
        finally:
            self._activating = False

    def set_body_visible(self, visible):
        self.finish_collapse()
        scroll = None if visible else self._collapse_scroll_area()
        if scroll is not None:
            self._collapse_height = self._body.height()
            self._collapse_step = 0
            self._body_limits = self._body.minimumHeight(), self._body.maximumHeight()
            self._collapse_scroll = scroll
            # Clip the open body as it shrinks without moving its rows,
            # footer, or log controls into each other during the transition.
            self._body.layout().setEnabled(False)
            self._collapse.start()
            return
        self._body.setVisible(visible)
        self._relayout()

    def _collapse_scroll_area(self):
        if not self._activating or not self._body.isVisible() or self._body.height() <= 1:
            return None
        preference = getattr(self.window(), "_reduced_motion_preference", None)
        if preference is not None and preference.enabled:
            return None
        scroll = self.parentWidget()
        while scroll is not None and not isinstance(scroll, QScrollArea):
            scroll = scroll.parentWidget()
        return scroll

    def _advance_collapse(self):
        # Advance one step per layout update, even if painting a large table
        # delays the next frame.
        self._collapse_step += 1
        if self._collapse_step >= self._COLLAPSE_STEPS:
            self.finish_collapse()
            return
        progress = self._easing.valueForProgress(self._collapse_step / self._COLLAPSE_STEPS)
        self._body.setFixedHeight(max(1, round(self._collapse_height * (1 - progress))))
        self._relayout()
        self._sync_scroll_layout(self._collapse_scroll)

    def _sync_scroll_layout(self, scroll):
        # Propagate each height through the queue layouts before Qt recomputes
        # the scroll range. Queued layout requests can combine several steps.
        widget = self._body.parentWidget()
        viewport = scroll.viewport()
        while widget is not None and widget is not viewport:
            layout = widget.layout()
            if layout is not None:
                layout.activate()
            widget = widget.parentWidget()
        QCoreApplication.sendEvent(scroll, QEvent(QEvent.Type.LayoutRequest))

    def finish_collapse(self):
        if self._body_limits is None:
            return
        self._collapse.stop()
        self._body.hide()
        minimum, maximum = self._body_limits
        scroll = self._collapse_scroll
        self._body_limits = None
        self._collapse_scroll = None
        self._body.setMaximumHeight(maximum)
        self._body.setMinimumHeight(minimum)
        self._body.layout().setEnabled(True)
        self._body.layout().invalidate()
        self._relayout()
        if not self.isChecked():
            self._sync_scroll_layout(scroll)


def queue_disclosure(title):
    button = _QueueDisclosure()
    button.setText(title)
    button.setCheckable(True)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setArrowType(Qt.ArrowType.RightArrow)
    button.setProperty("queueDisclosure", True)
    button.setAccessibleName(title)
    button.toggled.connect(lambda checked: button.setArrowType(
        Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
    return button


DETAIL_COLUMNS = ("账号", "处理情况", "筛选", "下载", "跳过", "明确失败", "待核对")
WORK_LABELS = ("筛选作品", "下载作品", "跳过作品", "新增文件")
SEQUENCE_ROLE = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class ResultPresentation:
    warning: str
    counts: tuple[int, ...] = ()
    metrics: tuple[int | None, ...] = ()
    partial_metrics: tuple[bool, ...] = ()
    coverage: str = ""
    notes: tuple[str, ...] = ()
    identity: str = ""
    details: tuple[tuple[str, ...], ...] = ()


def present_result(summary, progress):
    """Keep identity, primary status, work coverage and file evidence separate."""
    statistics = template_metrics(summary, progress)
    metrics = tuple(metric.value for metric in statistics)
    partial = tuple(metric.value is not None and not metric.complete for metric in statistics)
    if not summary.located.reliable or (
        not (summary.complete and summary.reliable) and not _has_traceable_partial_details(summary)
    ):
        return ResultPresentation("汇总来源未确认，请查看本任务日志", identity="无法可靠定位本轮日志。")
    issues = []
    primary = summary.primary_status_counts
    counts = tuple(primary[k] for k in CATEGORIES)
    for label, numbers in (
        ("处理异常", summary.numbers_for(AccountStatus.ERROR)),
        ("处理中断", summary.numbers_for(AccountStatus.INTERRUPTED)),
        ("进入处理前异常", summary.pre_start_errors),
        ("未开始", summary.not_started),
    ):
        if numbers:
            issues.append(f"{len(numbers)} 个{label}")
    if summary.unidentified:
        issues.append(f"{summary.unidentified} 个身份待核对")
    if summary.unclassified:
        issues.append(f"{summary.unclassified} 个统计冲突")
    if not summary.started_count and (summary.lower_bound or summary.unidentified or summary.unclassified):
        counts = ()
    works = [a.works for a in summary.started_outcomes if a.works and a.works.gap is not None]
    gaps = [w for w in works if w.gap]
    if gaps:
        failed = sum(w.failed for w in gaps)
        pending = sum(w.gap for w in gaps) - failed
        items = [f"{len(gaps)} 个账号有作品缺口"]
        if failed:
            items.append(f"{failed} 个明确失败")
        if pending:
            items.append(f"{pending} 个作品待核对")
        issues.insert(0, "，".join(items))
    if not summary.complete or not summary.reliable:
        issues.append("结果不完整，建议复核")
    if summary.lower_bound:
        issues.append("仅列已确认部分")
    identity = (f"实际开始 {summary.started_text} 个　·　已确认身份 "
                f"{summary.started_count + summary.unclassified:,} 个　·　身份待核对 {summary.unidentified:,} 个")
    coverage = f"作品统计覆盖 {len(works):,} 个有完整作品计数的账号" if works else "无完整的账号作品计数"
    notes = []
    partial_downloads = sum(a.status != AccountStatus.DOWNLOADED and bool(a.works and a.works.downloaded)
                            for a in summary.started_outcomes)
    if partial_downloads:
        uncertain = summary.lower_bound or summary.actual_started != summary.started_count or any(
            a.status in (AccountStatus.ERROR, AccountStatus.INTERRUPTED)
            and (not a.works or a.works.downloaded is None) for a in summary.started_outcomes
        )
        number = primary[AccountStatus.DOWNLOADED] + partial_downloads
        notes.append(f"有新增的账号（含部分下载）{'至少 ' if uncertain else ''}{number:,} 个，"
                     f"其中 {partial_downloads:,} 个属于其他主状态。")
    if summary.completed_with_anomaly:
        notes.append(f"{len(summary.completed_with_anomaly):,} 个账号异常后完成，已计入上方分类。")
    if summary.unclassified:
        identity += f"　·　统计冲突 {summary.unclassified:,} 个"
    return ResultPresentation(" · ".join(issues), counts, metrics, partial, coverage, tuple(notes),
                              identity, _detail_rows(summary))


def _detail_rows(summary):
    def readable(value):
        return "未确认" if value is None else f"{value:,}"

    rows = []
    for outcome in summary.started_outcomes:
        works = outcome.works
        gap = works.gap if works is not None else None
        status = CATEGORIES[outcome.status]
        qualifiers = []
        if gap:
            qualifiers.append("有作品缺口")
        if outcome.completed_with_anomaly:
            qualifiers.append("异常后完成")
        if outcome.private_conflict:
            qualifiers.append("曾有私密提示")
        if not qualifiers and outcome.status not in (AccountStatus.ERROR, AccountStatus.INTERRUPTED):
            continue
        if qualifiers:
            status += " · " + "、".join(qualifiers)
        values = (None,) * 5
        if works is not None:
            values = (works.filtered, works.downloaded, works.skipped, works.failed,
                      gap - works.failed if gap is not None else None)
        rows.append((f"A{outcome.a_number}", status, *(readable(v) for v in values)))
    for label, numbers in (("进入处理前异常", summary.pre_start_errors), ("未开始", summary.not_started)):
        rows.extend((f"A{number}", label, *("—",) * 5) for number in numbers)
    return tuple(rows)


class _DetailModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(DETAIL_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return DETAIL_COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None


class _TimingDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        sequence = index.data(SEQUENCE_ROLE)
        value = index.data()
        source = ""
        column = index.column()
        if value and column not in (0, 3) and value.endswith("）") and "（" in value:
            value, source = value[:-1].split("（", 1)
        elif value == "— 未等待":
            value, source = "—", "未等待"
        if not sequence and not source:
            super().paint(painter, option, index)
            return

        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        item.text = ""
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, item, painter, option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = option.rect.adjusted(7, 0, -7, 0)
        palette = self.parent().result_palette
        foreground = item.palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setFont(item.font)
        painter.setPen(foreground)
        if sequence:
            width = max(26, item.fontMetrics.horizontalAdvance(str(sequence)) + 10)
            badge = QRect(rect.left(), rect.center().y() - 11, width, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(item.palette.color(QPalette.ColorRole.Base) if selected else self.parent().tint)
            painter.drawRoundedRect(badge, 5, 5)
            painter.setPen(QColor(palette.primary_on_selected))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(sequence))
            rect.adjust(width + 7, 0, 0, 0)
            painter.setPen(foreground)
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             item.fontMetrics.elidedText(value, Qt.TextElideMode.ElideMiddle, max(0, rect.width())))
        else:
            half = item.fontMetrics.height() + 2
            head = QRect(rect.left(), rect.center().y() - half, rect.width(), half)
            tail = head.translated(0, half)
            painter.drawText(head, Qt.AlignmentFlag.AlignCenter,
                             item.fontMetrics.elidedText(value, Qt.TextElideMode.ElideRight, rect.width()))
            if not selected:
                painter.setPen(QColor(palette.text_secondary))
            painter.drawText(tail, Qt.AlignmentFlag.AlignCenter,
                             item.fontMetrics.elidedText(source, Qt.TextElideMode.ElideRight, rect.width()))
        painter.restore()


class _MetricGrid(QFrame):
    def __init__(self, labels, *, large=False):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self.slots = []
        self.dividers = []
        self.values = []
        self._columns = 0
        for title in labels:
            cell = QFrame()
            band = QHBoxLayout(cell)
            band.setContentsMargins(0, 0, 0, 0)
            band.setSpacing(0)
            divider = QFrame()
            divider.setObjectName("queueMetricDivider")
            divider.setFixedWidth(1)
            band.addWidget(divider)
            body = QVBoxLayout()
            body.setContentsMargins(12, 3, 6, 3)
            body.setSpacing(4)
            value = _caption(role="resultNumber" if large else "workNumber")
            value.setAccessibleName(title)
            body.addWidget(_caption(title))
            body.addWidget(value)
            band.addLayout(body, 1)
            self.slots.append(cell)
            self.dividers.append(divider)
            self.values.append(value)
        self.reflow(len(labels))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        count = len(self.slots)
        threshold = 800 if count == 6 else 520
        self.reflow(count if event.size().width() >= threshold else count // 2)

    def reflow(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for i, cell in enumerate(self.slots):
            self.grid.removeWidget(cell)
            self.grid.setColumnStretch(i, int(i < columns))
        for i, cell in enumerate(self.slots):
            row, col = divmod(i, columns)
            self.dividers[i].setVisible(col != 0)
            self.grid.addWidget(cell, row, col)

    def set_values(self, values, partial=()):
        for index, (label, value) in enumerate(zip(self.values, values)):
            text = "未确认" if value is None else f"{value:,} 个"
            if index < len(partial) and partial[index]:
                text += "（部分）"
            label.setText(text)
        self.setVisible(bool(values))


class QueueResults(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self._clock = self._shown = self._progress = None
        self._status = ""
        self._table_key = None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.timing_card = QFrame()
        self.timing_card.setObjectName("queueTimingCard")
        # Follow the visible contents after a fold, even while the page still
        # offers the space allocated to the expanded table.
        self.timing_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.timing_card)
        timing_layout = QVBoxLayout(self.timing_card)
        timing_layout.setContentsMargins(12, 6, 12, 10)
        timing_layout.setSpacing(9)
        self.toggle = queue_disclosure("本次队列明细")
        timing_layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.timing_body = QFrame()
        timing_layout.addWidget(self.timing_body)
        timing_body = QVBoxLayout(self.timing_body)
        timing_body.setContentsMargins(0, 0, 0, 2)
        timing_body.setSpacing(10)
        headers = ("执行顺序 / 模板名称", "下载用时", "等待查看", "状态", *WORK_LABELS)
        self.table = QTableWidget(0, len(headers))
        self.table.setAccessibleName("本次队列各模板耗时、作品及文件统计")
        self.table.setHorizontalHeaderLabels(headers)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table_header = self.table.horizontalHeader()
        table_header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table_header.setMinimumSectionSize(82)
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table_header.resizeSection(0, 176)
        self.table.setMinimumWidth(0)
        self.table.setMinimumHeight(0)
        self.table.setWordWrap(False)
        self.table.setObjectName("queueDurations")
        self.table.result_palette = LIGHT_THEME
        self.table.tint = QColor(PageColors.INFORMATION_BACKGROUND_LIGHT)
        self.table.setItemDelegate(_TimingDelegate(self.table))
        timing_body.addWidget(self.table)
        self.total = _caption(role="strong")
        timing_body.addWidget(self.total)
        timing_body.addWidget(_caption("按本轮已启动模板累计。未等待按零计，统计有缺项时显示已知小计。"))
        self.panel = QFrame()
        self.panel.setObjectName("queueResultCard")
        self.panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.panel)
        card = QVBoxLayout(self.panel)
        card.setContentsMargins(19, 16, 17, 15)
        card.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(16)
        self.title = _caption(role="resultTitle")
        self.alert = _caption(role="resultWarning")
        self.alert.setContentsMargins(9, 8, 9, 8)
        header.addWidget(self.title, 1)
        header.addWidget(_caption("当前模板结果"), 0, Qt.AlignmentFlag.AlignTop)
        card.addLayout(header)
        card.addWidget(self.alert)
        self.scope = _caption(role="strong")
        card.addWidget(self.scope)
        self.accounts = _MetricGrid(CATEGORIES.values(), large=True)
        card.addWidget(self.accounts)
        self.work_section = QFrame()
        self.work_section.setObjectName("queueWorkSection")
        card.addWidget(self.work_section)
        work_layout = QVBoxLayout(self.work_section)
        work_layout.setContentsMargins(0, 12, 0, 0)
        work_layout.setSpacing(8)
        self.work_coverage = _caption()
        self.works = _MetricGrid(WORK_LABELS)
        self.notes = _caption()
        work_layout.addWidget(self.works)
        work_layout.addWidget(self.work_coverage)
        work_layout.addWidget(self.notes)
        self.expand = queue_disclosure("查看核对详情")
        card.addWidget(self.expand, 0, Qt.AlignmentFlag.AlignLeft)
        self.detail = QFrame()
        self.detail.setObjectName("queueResultDetails")
        card.addWidget(self.detail)
        details = QVBoxLayout(self.detail)
        details.setContentsMargins(12, 12, 12, 12)
        details.setSpacing(10)
        self.identity = _caption(role="strong")
        details.addWidget(self.identity)
        self.detail_table = QTableView()
        self.detail_table.setObjectName("queueDetailTable")
        self.detail_table.setAccessibleName("需核对的账号及作品明细")
        self.detail_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.detail_table.setWordWrap(False)
        self.detail_table.verticalHeader().hide()
        self.detail_table.verticalHeader().setDefaultSectionSize(35)
        self.detail_table.setMinimumWidth(0)
        self.detail_model = _DetailModel(self.detail_table)
        self.detail_table.setModel(self.detail_model)
        self.detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.detail_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.detail_table.horizontalHeader().resizeSection(1, 246)
        details.addWidget(self.detail_table)
        self.detail_empty = _caption("暂无可逐账号列出的核对条目。")
        details.addWidget(self.detail_empty)
        details.addWidget(_caption("完整记录可在下载结果和结果看板中查看。"))
        from .download_diagnostics import DiagnosticPanel
        self.diagnostic = DiagnosticPanel(parent.owner, compact=True)
        self.diagnostic.jump.clicked.connect(self._open_diagnosis)
        layout.addWidget(self.diagnostic)
        self.people = _caption(role="strong")
        self.people.setObjectName("queuePeople")
        self.people.setContentsMargins(13, 10, 13, 10)
        layout.addWidget(self.people)
        self.toggle.toggled.connect(self._fold)
        theme = getattr(parent.owner, "_modern_theme", None)
        if theme is not None:
            theme.theme_changed.connect(self._theme_changed)
        self.expand.toggled.connect(self._detail)
        self.toggle.bind_body(self.timing_body, lambda: self._resize_parent(self.timing_card))
        self.expand.bind_body(self.detail, lambda: self._resize_parent(self.panel))
        self.panel.hide()
        self._apply_theme()
        self.hide()

    def _open_diagnosis(self):
        session = getattr(self.parentWidget().owner, "diagnostics", None)
        if session is not None:
            session.open()

    def _theme_changed(self, *_):
        self._apply_theme()
        self._color_totals()
        self._resize_parent()

    def _apply_theme(self):
        theme = getattr(self.parentWidget().owner, "_modern_theme", None)
        p = theme.palette if theme else LIGHT_THEME
        dark = getattr(getattr(theme, "mode", None), "value", None) == "dark"
        warning = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        warning_bg = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        tint = PageColors.INFORMATION_BACKGROUND_DARK if dark else PageColors.INFORMATION_BACKGROUND_LIGHT
        self.table.result_palette = p
        self.table.tint = QColor(tint)
        self.setStyleSheet(f"""
            QFrame#queueTimingCard, QFrame#queueResultDetails {{
                background:{p.surface_alt}; border:1px solid {p.border}; border-radius:9px;
            }}
            QFrame#queueResultCard {{
                background:{p.surface}; border:1px solid {p.border}; border-radius:10px;
                border-left:3px solid {p.primary_solid};
            }}
            QFrame#queueResultCard[resultWarning="true"] {{ border-left:3px solid {warning}; }}
            QFrame#queueWorkSection {{ border-top:1px solid {p.border}; }}
            QFrame#queueMetricDivider {{ background:{p.border_strong}; border:none; }}
            QLabel[queueText="resultTitle"] {{
                color:{p.text_primary}; font-size:16px; font-weight:700; background:transparent;
            }}
            QLabel[queueText="resultWarning"] {{
                color:{warning}; background:{warning_bg}; border-radius:6px;
                font-size:14px; font-weight:600;
            }}
            QLabel[queueText="resultNumber"], QLabel[queueText="workNumber"] {{
                color:{p.text_primary}; background:transparent; font-weight:700; font-size:21px;
            }}
            QLabel[queueText="workNumber"] {{ font-size:16px; }}
            QLabel#queuePeople {{
                color:{p.primary_on_selected}; background:{tint}; border:1px solid {p.border};
                border-radius:8px;
            }}
            QTableWidget#queueDurations, QTableView#queueDetailTable {{
                background:{p.surface}; color:{p.text_primary}; gridline-color:{p.border};
                border:1px solid {p.border}; font-size:13px;
                selection-background-color:{p.primary_selection}; selection-color:white;
            }}
            QTableWidget#queueDurations QHeaderView::section, QTableView#queueDetailTable QHeaderView::section {{
                background:{p.surface_alt}; color:{p.text_secondary}; padding:7px;
                border:none; border-bottom:1px solid {p.border};
            }}
        """)

    def _resize_parent(self, changed_card=None, *, sync_monitor=True):
        if changed_card is not None:
            # Refresh the card's cached size before the outer layouts read it.
            changed_card.layout().invalidate()
            changed_card.updateGeometry()
        self.layout().invalidate()
        minimum = self.layout().totalMinimumSize().height()
        if self.layout().hasHeightForWidth():
            minimum = max(minimum, self.layout().totalHeightForWidth(self.width()))
        self.setMinimumHeight(minimum)
        self.updateGeometry()
        self.parentWidget().layout().invalidate()
        if sync_monitor:
            self.parentWidget().account_progress._sync_progress_height()

    def _update_toggle(self):
        action = "收起" if self.toggle.isChecked() else "展开"
        self.toggle.setText(f"{action}本次队列明细　·　已启动 {len(self._clock.rows)} 个模板")

    def _fold(self, checked):
        self._update_toggle()
        if checked and self._clock:
            self._render_table()
        self.toggle.set_body_visible(checked)

    def _detail(self, checked):
        self.expand.setText("收起核对详情" if checked else "查看核对详情")
        self.expand.set_body_visible(checked)

    def _render_table(self):
        timing = self._clock
        now = timing.end if timing.end is not None else self._now
        key = (len(timing.rows), timing.current.values(now), self._status, timing.end,
               timing.current.outcome, timing.current.metrics, int(now - timing.start))
        if self._table_key == key:
            return
        self._table_key = key
        rows = timing.rows
        self.table.setRowCount(len(rows) + 1)
        for i, row in enumerate(rows):
            metrics = ["未确认" if m.value is None else f"{m.value:,}" + ("（部分）" if not m.complete else "")
                       for m in row.metrics]
            self._line(i, (row.name, *row.values(now), row.outcome or self._status, *metrics), sequence=i + 1)
        totals = [f"未确认（{n} 项）" if value is None else f"{value:,}" + (f"（{n} 项未确认）" if n else "")
                  for value, n in timing.metric_totals()]
        self._line(len(rows), ("累计", *timing.totals(now), timing.reason or "进行中", *totals))
        self._color_totals()
        row_height = max(46, 2 * self.table.fontMetrics().height() + 12)
        self.table.verticalHeader().setDefaultSectionSize(row_height)
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height()
                                  + row_height * min(7, len(rows) + 1) + 4)
        self.total.setText(f"本次队列总时长　{clock_text(now - timing.start)}")

    def _color_totals(self):
        p = self.table.result_palette
        i = self.table.rowCount() - 1
        if i < 0:
            return
        for col in range(self.table.columnCount()):
            item = self.table.item(i, col)
            if item is not None:
                item.setBackground(self.table.tint)
                item.setForeground(QColor(p.primary_on_selected))

    def _line(self, index, values, *, sequence=None):
        for col, text in enumerate(values):
            item = self.table.item(index, col)
            if item is None:
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(index, col, item)
            bold = index == self.table.rowCount() - 1
            font = item.font()
            if font.bold() != bold:
                font.setBold(bold)
                item.setFont(font)
                if not bold:
                    item.setBackground(QBrush())
                    item.setForeground(QBrush())
            if col == 0:
                item.setData(SEQUENCE_ROLE, sequence)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"第 {sequence} 项　{text}" if sequence else text)
            if item.text() != text:
                item.setText(text)
                item.setToolTip(text)

    def refresh(self, timing, progress, status, planned, now, *, sync_monitor=True):
        if not timing or not timing.rows:
            self.hide()
            return
        self._now = now
        self._status = status
        if timing is not self._clock:
            self.toggle.finish_collapse()
            self.toggle.setChecked(False)
            self._clock = timing
            self._table_key = None
        first_show = self.isHidden()
        self.show()
        n = len(timing.rows)
        self._update_toggle()
        if self.toggle.isChecked():
            self._render_table()
        multi = max(n, planned) > 1
        changed = self.people.isHidden() == multi
        self.people.setVisible(multi)
        if max(n, planned) > 1:
            self.people.setText(timing.queue_text(max(n, planned)))
        summary = timing.summary
        if summary is self._shown and (summary is None or progress == self._progress):
            if first_show or changed:
                self._resize_parent(sync_monitor=sync_monitor)
            return
        if summary is not self._shown:
            self.expand.finish_collapse()
            self.expand.setChecked(False)
        self._shown = summary
        self._progress = progress
        if not isinstance(summary, DownloadSummary):
            self.panel.hide()
            self._resize_parent(sync_monitor=sync_monitor)
            return
        model = present_result(summary, progress)
        issue = model.warning
        if bool(issue) != bool(self.panel.property("resultWarning")):
            self.panel.setProperty("resultWarning", bool(issue))
            self.panel.style().unpolish(self.panel)
            self.panel.style().polish(self.panel)
        self.alert.setVisible(bool(issue))
        self.alert.setText(issue + ("，建议复核" if issue and "复核" not in issue and model.counts else ""))
        self.title.setText(f"第 {n} 个模板 · {timing.current.name}")
        if model.counts:
            scope = "已归类" if summary.unidentified or summary.unclassified or summary.lower_bound else "共"
            self.scope.setText(f"当前模板账号分类　·　{scope} {sum(model.counts):,} 个账号")
        self.scope.setVisible(bool(model.counts))
        self.accounts.set_values(model.counts)
        self.work_section.setVisible(bool(model.metrics))
        self.works.set_values(model.metrics, model.partial_metrics)
        self.work_coverage.setText(model.coverage)
        self.notes.setText("\n".join(model.notes))
        self.notes.setVisible(bool(model.notes))
        self.identity.setText(model.identity)
        if self.detail_model.rows != model.details:
            self.detail_model.replace(model.details)
        self.detail_table.setVisible(bool(model.details))
        self.detail_empty.setVisible(not model.details and bool(model.metrics))
        header_height = self.detail_table.horizontalHeader().sizeHint().height()
        self.detail_table.setFixedHeight(header_height + 35 * min(8, len(model.details)) + 4)
        self.panel.show()
        self._resize_parent(sync_monitor=sync_monitor)

