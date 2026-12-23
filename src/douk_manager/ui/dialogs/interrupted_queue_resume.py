"""ID-bound snapshot selection and one preview; IO stays in existing workers."""
from copy import deepcopy
from html import escape
from json import dumps
from PySide6.QtCore import Qt, Signal, QEvent, QRect, QSize, QPointF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPen, QPainter
from PySide6.QtWidgets import (QDialog, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QListWidget, QListWidgetItem, QSplitter, QWidget, QScrollArea, QTabWidget,
    QCheckBox, QComboBox, QTreeWidget, QTreeWidgetItem, QHeaderView, QPlainTextEdit, QSizePolicy,
    QStyledItemDelegate, QStyle, QToolButton, QAbstractItemView)
from ..pages.interrupted_queue_presentation import (SnapshotSelection, REASONS, STATES, TIMINGS,
    post_text, position_text, resume_reason, snapshot_time_text, resume_headline, resume_metrics, preview_checks,
    resume_date_rows, resume_date_text, date_input_error, DATE_SOURCES, DATE_ERRORS, resume_result_treatments)
from ...core.interrupted_queue import InterruptedQueueError, identifier
from ...core.resume_dates import normalize_date_rules, date_value_text, explicit_date
from ...core.task_dates import TaskDateError, date_groups
from ..theme.tokens import LIGHT_THEME, PageColors
from ..icons import vector_icon
from ..widgets.buttons import declare_button_role
from .cancel_queue_confirm import _label


class _ComboChevron(QWidget):
    """A local vector chevron; the original combo owns all input and popup behavior."""
    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo
        self.foreground, self.muted = "#475569", "#5F6B7C"
        self.setObjectName("resumeModeChevron")
        self.setFixedSize(14, 14)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        combo.installEventFilter(self)
        self._place()

    def _place(self):
        self.move(max(0, self.combo.width() - 23), max(0, (self.combo.height() - self.height()) // 2))
        self.raise_()
        self.update()

    def eventFilter(self, watched, event):
        if watched is self.combo and event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.EnabledChange):
            self._place()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.foreground if self.combo.isEnabled() else self.muted
        painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(QPointF(3, 5), QPointF(7, 9))
        painter.drawLine(QPointF(7, 9), QPointF(11, 5))


class _SnapshotDelegate(QStyledItemDelegate):
    """Paint one complete identity-bound record, including its separator."""
    def __init__(self, dialog):
        super().__init__(dialog.snapshots)
        self.dialog = dialog

    def sizeHint(self, option, index):
        font = QFont(option.font); font.setPixelSize(13); font.setBold(True)
        fm = QFontMetrics(font)
        width = max(120, self.parent().viewport().width() - 36)
        name = index.data(Qt.ItemDataRole.UserRole + 2) or ""
        height = min(fm.boundingRect(QRect(0, 0, width, 1000), int(Qt.TextFlag.TextWordWrap), name).height(), fm.lineSpacing() * 2)
        return QSize(240, max(150, height + 118))

    def paint(self, painter, option, index):
        p = self.dialog._theme.palette if self.dialog._theme else LIGHT_THEME
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        info = PageColors.INFORMATION_BACKGROUND_DARK if p.surface.upper() != "#FFFFFF" else PageColors.INFORMATION_BACKGROUND_LIGHT
        card = option.rect.adjusted(5, 4, -5, -14)
        painter.save(); painter.setClipRect(option.rect)
        painter.setPen(QPen(QColor(p.primary_on_selected if selected else p.border), 1))
        painter.setBrush(QColor(info if selected else p.surface_hover if hovered else p.surface))
        painter.drawRoundedRect(card, 8, 8)
        if selected:
            painter.setPen(QPen(QColor(p.primary_on_selected), 3))
            painter.drawLine(card.left() + 2, card.top() + 11, card.left() + 2, card.bottom() - 11)
        text = card.adjusted(12, 10, -10, -8)
        font = QFont(option.font); font.setPixelSize(13); font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        painter.setPen(QColor(p.primary_on_selected if selected else p.text_primary))
        name_rect = QRect(text.left(), text.top(), text.width(), fm.lineSpacing() * 2)
        painter.drawText(name_rect, int(Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap), index.data(Qt.ItemDataRole.UserRole + 2) or "")
        display_time = index.data(Qt.ItemDataRole.UserRole + 3) or "时间待核对"
        date, _, clock = display_time.partition(" ")
        font.setPixelSize(12); font.setBold(False); painter.setFont(font); painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRect(text.left(), name_rect.bottom() + 3, text.width(), 20), Qt.AlignmentFlag.AlignVCenter, date)
        font.setPixelSize(18); font.setBold(True); painter.setFont(font); painter.setPen(QColor(p.text_primary))
        painter.drawText(QRect(text.left(), name_rect.bottom() + 22, text.width(), 26), Qt.AlignmentFlag.AlignVCenter, clock)
        font.setPixelSize(12); font.setBold(False); painter.setFont(font)
        painter.setPen(QColor(p.text_secondary))
        status = STATES.get(index.data(Qt.ItemDataRole.UserRole + 1), "待核对")
        sid = index.data(Qt.ItemDataRole.UserRole)
        short_id = '…' + sid[-12:] if sid else ''
        id_width = QFontMetrics(font).horizontalAdvance(short_id)
        status_width = max(0, text.width() - id_width - 10)
        status = QFontMetrics(font).elidedText(status, Qt.TextElideMode.ElideRight, status_width)
        painter.drawText(QRect(text.left(), card.bottom() - 29, status_width, 22), Qt.AlignmentFlag.AlignVCenter, status)
        painter.setPen(QColor(p.text_muted))
        painter.drawText(QRect(text.left(), card.bottom() - 29, text.width(), 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         short_id)
        painter.setPen(QPen(QColor(p.border_strong), 1))
        painter.drawLine(option.rect.left() + 8, option.rect.bottom() - 3, option.rect.right() - 8, option.rect.bottom() - 3)
        painter.restore()


class InterruptedQueueResumeDialog(QDialog):
    list_requested = Signal()
    preview_requested = Signal(str, str, object, bool, int)
    date_preview_requested = Signal(str, str, object, bool, object, int)
    resume_requested = Signal(object, bool)
    review_requested = Signal(str, str, str, int)
    review_status_changed = Signal(object)

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("interruptedQueueResume")
        self.setWindowTitle("继续已保存任务")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self.selection = SnapshotSelection()
        self._listings = ()
        self._view = None
        self._blocked_record = None
        self._draft = {}
        self._date_draft = {}
        self._date_dirty = False
        self._date_editor_recovery = False
        self._date_message = ""
        self._date_rows = ()
        self._date_basis = None
        self._editor_pending = False
        self._parameter_dirty = False
        self._parameter_text = {}
        self._preview_request_key = None
        self._preview_request_token = None
        self.date_cards = {}
        self._busy = False
        self._writable = False
        self._runtime_reason = "启动安全检查尚未完成。"
        self._check_phase = "idle"
        self._check_message = ""
        self._check_key = None
        self._shade = QFrame(self._owner)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("interruptedQueuePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(20, 16, 20, 16)
        header = QHBoxLayout()
        self.title_mark = _label("", "resumeTitleMark", panel)
        self.title_mark.setFixedSize(40, 40)
        self.title_mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.title_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.title_mark)
        title = _label("继续已保存任务", "resumeTitle", self)
        title.setWordWrap(False)
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        self.close_button = QPushButton("关闭", self)
        self.close_button.setAccessibleName("关闭并返回下载队列")
        self.close_button.setFixedSize(64, 36)
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button)
        root.addLayout(header)
        root.addWidget(_label("选择快照，核对同一个预览，再明确确认。不会默认选择最新记录。", "resumeSubtitle", self))
        split = QSplitter(self)
        split.setChildrenCollapsible(False)
        left = QWidget(split)
        left.setMinimumWidth(230)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(10, 10, 10, 10)
        self.refresh_button = QPushButton("刷新快照列表", left)
        self.refresh_button.clicked.connect(self._refresh)
        ll.addWidget(self.refresh_button)
        self.search = QLineEdit(left)
        self.search.setPlaceholderText("搜索名称、时间或完整ID")
        self.search.setAccessibleName("搜索已保存快照")
        self.search.textChanged.connect(self._filter)
        ll.addWidget(self.search)
        self.snapshots = QListWidget(left)
        self.snapshots.setItemDelegate(_SnapshotDelegate(self))
        self.snapshots.setMouseTracking(True)
        self.snapshots.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.snapshots.setAccessibleName("已保存快照；同名不代表相同任务")
        self.snapshots.currentItemChanged.connect(self._selected)
        ll.addWidget(self.snapshots)
        ll.addWidget(_label("同名请核对时间和完整ID。\n筛选隐藏选择后，不会改选另一条。", "resumeHint", left))
        right = QWidget(split)
        right.setMinimumWidth(360)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 10, 10, 10)
        self.selected_name = _label("先选择一份快照", "resumeSelectedName", right)
        rl.addWidget(self.selected_name)
        self.identity = _label("", "resumeIdentity", right)
        rl.addWidget(self.identity)
        self.check_panel = QFrame(right); self.check_panel.setObjectName("resumeCheckPanel")
        check_layout = QVBoxLayout(self.check_panel); check_layout.setContentsMargins(11, 8, 11, 8); check_layout.setSpacing(5)
        check_header = QHBoxLayout(); check_header.setSpacing(8)
        self.notice = _label("", "resumeNotice", self.check_panel)
        check_header.addWidget(self.notice, 1)
        self.check_toggle = QToolButton(self.check_panel)
        self.check_toggle.setText("核对详情"); self.check_toggle.setCheckable(True)
        self.check_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.check_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.check_toggle.setAccessibleName("展开所选快照的核对详情")
        check_header.addWidget(self.check_toggle)
        check_layout.addLayout(check_header)
        chip_row = QHBoxLayout(); chip_row.setSpacing(8)
        self.check_chips = []
        for _ in range(3):
            chip = _label("", "resumeCheckChip", self.check_panel)
            chip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            chip_row.addWidget(chip, 1); self.check_chips.append(chip)
        check_layout.addLayout(chip_row)
        self.check_details = QPlainTextEdit(self.check_panel); self.check_details.setObjectName("resumeCheckDetails")
        self.check_details.setReadOnly(True)
        self.check_details.setMinimumHeight(40); self.check_details.setMaximumHeight(132)
        self.check_details.installEventFilter(self)
        self.check_details.setAccessibleName("快照资料、中断证据、主档账号及参数来源核对详情")
        self.check_details.hide(); check_layout.addWidget(self.check_details)
        self.check_toggle.toggled.connect(self.check_details.setVisible)
        self.check_toggle.toggled.connect(lambda checked: self.check_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        rl.addWidget(self.check_panel)
        self.tabs = QTabWidget(right)
        rl.addWidget(self.tabs, 1)
        self.empty_state = QFrame(right)
        empty = QVBoxLayout(self.empty_state); empty.addStretch()
        self.empty_mark = _label("", "resumeEmptyMark", self.empty_state)
        self.empty_mark.setFixedSize(76, 76); self.empty_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        empty.addWidget(self.empty_mark, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_title = _label("选择要继续的那次任务", "resumeEmptyTitle", self.empty_state)
        self.empty_title = empty_title
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter); empty.addWidget(empty_title)
        empty_hint = _label("请从左侧明确选择一份快照。\n核对保存时间和完整ID后再确认，不会自动选择最新记录。", "resumeHint", self.empty_state)
        self.empty_hint = empty_hint
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter); empty.addWidget(empty_hint)
        steps = _label("1 选择快照　›　2 核对范围　›　3 明确确认", "resumeHint", self.empty_state)
        self.empty_steps = steps
        steps.setAlignment(Qt.AlignmentFlag.AlignCenter); empty.addWidget(steps); empty.addStretch()
        rl.addWidget(self.empty_state, 1)
        self.blocked_scroll = QScrollArea(right)
        self.blocked_scroll.setWidgetResizable(True)
        self.blocked_scroll.setFrameShape(QFrame.Shape.NoFrame)
        blocked_body = QWidget(self.blocked_scroll)
        blocked_layout = QVBoxLayout(blocked_body)
        blocked_layout.setContentsMargins(0, 18, 0, 12); blocked_layout.setSpacing(14)
        blocked_content = QWidget(blocked_body); blocked_content.setMaximumWidth(690)
        content_layout = QVBoxLayout(blocked_content); content_layout.setContentsMargins(0, 0, 0, 0); content_layout.setSpacing(14)
        self.blocked_card = QFrame(blocked_content); self.blocked_card.setObjectName("resumeBlockedCard")
        self.blocked_card.setMaximumWidth(690)
        self.blocked_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card_layout = QVBoxLayout(self.blocked_card); card_layout.setContentsMargins(0, 0, 0, 0); card_layout.setSpacing(0)
        reason_row = QHBoxLayout(); reason_row.setContentsMargins(22, 22, 22, 20); reason_row.setSpacing(16)
        self.blocked_mark = _label("", "resumeBlockedMark", self.blocked_card)
        self.blocked_mark.setFixedSize(48, 48); self.blocked_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.blocked_mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        reason_row.addWidget(self.blocked_mark, 0, Qt.AlignmentFlag.AlignTop)
        reason_column = QVBoxLayout(); reason_column.setSpacing(9)
        self.blocked_title = _label("", "resumeBlockedTitle", self.blocked_card)
        self.blocked_description = _label("", "resumeBlockedDescription", self.blocked_card)
        self.blocked_identity = _label("", "resumeHint", self.blocked_card)
        for label in (self.blocked_title, self.blocked_description, self.blocked_identity):
            label.setTextFormat(Qt.TextFormat.PlainText)
            policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            label.setSizePolicy(policy)
            reason_column.addWidget(label)
        reason_row.addLayout(reason_column, 1); card_layout.addLayout(reason_row)
        protection = QFrame(self.blocked_card); protection.setObjectName("resumeBlockedProtection")
        protection_layout = QVBoxLayout(protection); protection_layout.setContentsMargins(22, 12, 22, 14); protection_layout.setSpacing(3)
        protection_layout.addWidget(_label("已禁止续跑", "resumeBlockedStatus", protection))
        self.blocked_explanation = _label("", "resumeHint", protection)
        protection_layout.addWidget(self.blocked_explanation); card_layout.addWidget(protection)
        content_layout.addWidget(self.blocked_card)
        self.blocked_next = _label("", "resumeBlockedNext", blocked_content)
        self.blocked_next.setTextFormat(Qt.TextFormat.PlainText)
        content_layout.addWidget(self.blocked_next)
        content_layout.addWidget(_label("原记录已保留，不会自动修复或改选其他快照。", "resumeHint", blocked_content))
        content_row = QHBoxLayout(); content_row.setContentsMargins(0, 0, 0, 0); content_row.setSpacing(0)
        content_row.addStretch(0); content_row.addWidget(blocked_content, 1); content_row.addStretch(0)
        blocked_layout.addLayout(content_row)
        blocked_layout.addStretch()
        self.blocked_scroll.setWidget(blocked_body); self.blocked_scroll.hide()
        rl.addWidget(self.blocked_scroll, 1)
        scroll = QScrollArea(self.tabs)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(scroll)
        bl = QVBoxLayout(body)
        self.hero = QFrame(body); self.hero.setObjectName("resumeHero")
        hero_layout = QVBoxLayout(self.hero); hero_layout.setContentsMargins(16, 12, 16, 12)
        self.headline = _label("", "resumeHeadline", self.hero)
        self.headline.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.review_status = _label("", "resumeReviewStatus", self.hero)
        self.review_status.setWordWrap(False)
        self.review_status.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.headline_row = QHBoxLayout(); self.headline_row.setSpacing(12)
        self.headline_row.addWidget(self.headline, 0, Qt.AlignmentFlag.AlignBaseline)
        self.headline_row.addWidget(self.review_status, 0, Qt.AlignmentFlag.AlignBaseline)
        self.headline_row.addStretch()
        hero_layout.addLayout(self.headline_row)
        self.position = _label("", "resumePosition", self.hero)
        hero_layout.addWidget(self.position); bl.addWidget(self.hero)
        self.counts = QFrame(body)
        metrics = QHBoxLayout(self.counts); metrics.setContentsMargins(0, 0, 0, 0); metrics.setSpacing(10)
        self.metric_cards, self.metric_titles, self.metric_values, self.metric_marks = [], [], [], []
        for caption in ("本次可运行", "待处理", "剩余模板"):
            card = QFrame(self.counts); card.setObjectName("resumeMetric")
            column = QVBoxLayout(card); column.setContentsMargins(13, 10, 13, 10)
            label = _label(caption, "resumeMetricTitle", card)
            value = _label("—", "resumeMetricValue", card)
            mark = _label("", "resumeMetricMark", card); mark.setFixedSize(24, 24)
            mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            metric_header = QHBoxLayout(); metric_header.addWidget(label, 1); metric_header.addWidget(mark)
            column.addLayout(metric_header); column.addWidget(value)
            metrics.addWidget(card, 1)
            self.metric_cards.append(card); self.metric_titles.append(label); self.metric_values.append(value)
            self.metric_marks.append(mark)
        bl.addWidget(self.counts)
        range_header = QWidget(body)
        range_header.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        range_heading = QHBoxLayout(range_header)
        range_heading.setContentsMargins(0, 0, 0, 0)
        range_title = _label("本次续跑范围", "resumeSectionTitle", body)
        range_title.setWordWrap(False)
        range_title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        range_heading.addWidget(range_title, 1)
        self.parameter_change_legend = _label("与原模板一致", "resumeParameterChangeLegend", body)
        self.parameter_change_legend.setWordWrap(False)
        self.parameter_change_legend.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.parameter_change_legend.hide()
        range_heading.addWidget(self.parameter_change_legend)
        bl.addWidget(range_header)
        self._build_result_treatments(body, bl)
        self.range_table = QTreeWidget(body)
        self.range_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.range_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.range_table.setHeaderLabels(["原模板／本次范围", "每批账号数", "批间休息（秒）"])
        self.range_table.setRootIsDecorated(False)
        self.range_table.setAlternatingRowColors(True)
        self.range_table.setMinimumHeight(145)
        self.range_table.setMaximumHeight(180)
        self.range_table.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        bl.addWidget(self.range_table)
        self.mode = QComboBox(body)
        self.mode.addItem("各模板原参数", "original")
        self.mode.addItem("当前运行参数（仅批大小／休息时长）", "current")
        self.mode.addItem("本次调整", "custom")
        self.mode.setAccessibleName("本次续跑参数来源，仅批大小与休息时长")
        self._mode_chevron = _ComboChevron(self.mode)
        self.mode.currentIndexChanged.connect(self._request_editor_preview)
        bl.addWidget(self.mode)
        self._build_date_section(body, bl)
        self.rules_toggle = QToolButton(body)
        self.rules_toggle.setText("参数说明"); self.rules_toggle.setCheckable(True)
        self.rules_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.rules_toggle.setArrowType(Qt.ArrowType.RightArrow)
        bl.addWidget(self.rules_toggle)
        self.parameter_hint = _label("其他下载配置、Cookie沿用原快照；本次调整不写默认设置。", "resumeHint", body)
        self.parameter_hint.hide()
        self.rules_toggle.toggled.connect(self.parameter_hint.setVisible)
        self.rules_toggle.toggled.connect(lambda checked: self.rules_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        bl.addWidget(self.parameter_hint)
        self.pending = QTreeWidget(body)
        self.pending.setHeaderLabels(["原模板", "A编号", "留待处理的原因"])
        self.pending.setRootIsDecorated(False)
        self.pending.setMinimumHeight(100)
        self.pending.setMaximumHeight(180)
        self.pending.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        bl.addWidget(self.pending)
        self.accept_pending = QCheckBox("我确认将这些账号留待之后人工处理，只续跑其余账号", body)
        self.accept_pending.toggled.connect(self._update_actions)
        bl.addWidget(self.accept_pending)
        self.post = _label("", "resumePost", body)
        bl.addWidget(self.post)
        self.shutdown = QCheckBox("本次完成后正常关机（默认关闭）", body)
        self.shutdown.toggled.connect(self._request_editor_preview)
        bl.addWidget(self.shutdown)
        bl.addStretch()
        scroll.setWidget(body)
        self.tabs.addTab(scroll, "续跑预览")
        scroll.verticalScrollBar().valueChanged.connect(lambda *_: self.date_help_popup.hide())
        hist = QFrame(self.tabs)
        hist.setObjectName("resumeHistoryPage")
        hl = QVBoxLayout(hist)
        self.history_title = _label("所选快照历史", "resumeHistoryTitle", hist)
        hl.addWidget(self.history_title)
        self.history_position = _label("", "resumeHint", hist); hl.addWidget(self.history_position)
        self.history_current = _label("", "resumeHistoryCurrent", hist); hl.addWidget(self.history_current)
        hl.addWidget(_label("最近历史事件", "resumeHint", hist))
        self.history_slots = []
        for _ in range(4):
            row = QFrame(hist); row.setObjectName("resumeHistoryEvent")
            row_layout = QVBoxLayout(row); row_layout.setContentsMargins(13, 9, 13, 9)
            text = _label("", "resumeSectionTitle", row); meta = _label("", "resumeHint", row)
            row_layout.addWidget(text); row_layout.addWidget(meta); hl.addWidget(row)
            self.history_slots.append((row, text, meta)); row.hide()
        self.history_toggle = QToolButton(hist); self.history_toggle.setText("完整事件、参数及后处理明细")
        self.history_toggle.setCheckable(True); hl.addWidget(self.history_toggle)
        self.history = QPlainTextEdit(hist)
        self.history.setReadOnly(True)
        self.history.setAccessibleName("所选快照的运行、待处理及人工复核历史")
        hl.addWidget(self.history)
        self.history.hide(); self.history_toggle.toggled.connect(self.history.setVisible)
        self.review_button = QPushButton("标记原中断作品已人工复核", hist)
        self.review_button.clicked.connect(self._review)
        hl.addWidget(self.review_button)
        hl.addStretch()
        history_scroll = QScrollArea(self.tabs)
        history_scroll.setWidgetResizable(True); history_scroll.setFrameShape(QFrame.Shape.NoFrame)
        history_scroll.setWidget(hist)
        self.tabs.addTab(history_scroll, "历史与人工复核")
        self.tabs.currentChanged.connect(self._update_actions)
        self.tabs.currentChanged.connect(lambda *_: self.date_help_popup.hide())
        split.setSizes([280, 820])
        root.addWidget(split, 1)
        footer = QHBoxLayout()
        self.recheck_button = QPushButton("重新核对所选快照", self)
        self.recheck_button.clicked.connect(self._request_editor_preview)
        footer.addWidget(self.recheck_button)
        footer.addStretch()
        self.blocked_footer = _label("当前快照不可续跑", "resumeBlockedStatus", self)
        self.blocked_footer.setWordWrap(False)
        self.blocked_footer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.blocked_footer.hide(); footer.addWidget(self.blocked_footer)
        self.no_button = QPushButton("暂不续跑", self)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        footer.addWidget(self.no_button)
        self.confirm_button = declare_button_role(QPushButton("确认续跑", self), "primary")
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.clicked.connect(self._confirm)
        footer.addWidget(self.confirm_button)
        root.addLayout(footer)
        self._apply_theme()
        if self._theme:
            self._theme.theme_changed.connect(self._apply_theme)
        self._update_actions()

    def _build_result_treatments(self, body, layout):
        self._result_treatments = None
        self._resizing_result_details = False
        self.result_panel = QFrame(body); self.result_panel.setObjectName("resumeResultPanel")
        column = QVBoxLayout(self.result_panel); column.setContentsMargins(12, 10, 12, 10); column.setSpacing(5)
        title_row = QHBoxLayout(); title_row.setSpacing(7)
        self.result_mark = QLabel(self.result_panel); self.result_mark.setFixedSize(18, 18)
        title_row.addWidget(self.result_mark)
        title_row.addWidget(_label("上次结果与本次处理", "resumeResultTitle", self.result_panel), 1)
        column.addLayout(title_row)
        self.result_rule = _label("", "resumeResultRule", self.result_panel)
        self.result_rule.setTextFormat(Qt.TextFormat.RichText); column.addWidget(self.result_rule)
        self.result_master_rule = _label("", "resumeResultMasterRule", self.result_panel)
        self.result_master_rule.setTextFormat(Qt.TextFormat.RichText); column.addWidget(self.result_master_rule)
        summary_row = QHBoxLayout(); summary_row.setSpacing(12)
        summary = QVBoxLayout(); summary.setSpacing(2)
        self.result_counts = _label("", "resumeResultCaption", self.result_panel); summary.addWidget(self.result_counts)
        self.result_summary = _label("", "resumeResultCaption", self.result_panel)
        self.result_summary.setTextFormat(Qt.TextFormat.RichText); summary.addWidget(self.result_summary)
        summary_row.addLayout(summary, 1)
        self.result_toggle = QToolButton(self.result_panel); self.result_toggle.setCheckable(True)
        self.result_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.result_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.result_toggle.setAccessibleName("展开或收起上次结果与本次处理明细")
        summary_row.addWidget(self.result_toggle); column.addLayout(summary_row)
        self.result_details = QFrame(self.result_panel)
        detail = QVBoxLayout(self.result_details); detail.setContentsMargins(0, 5, 0, 0); detail.setSpacing(6)
        self.result_caption = _label("", "resumeResultCaption", self.result_details); detail.addWidget(self.result_caption)
        self.result_table = QTreeWidget(self.result_details); self.result_table.setObjectName("resumeResultTable")
        self.result_table.setHeaderLabels(["原模板／A编号", "上次记录", "本次处理", "原因"])
        self.result_table.setRootIsDecorated(False); self.result_table.setAlternatingRowColors(True)
        self.result_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.result_table.setFocusPolicy(Qt.FocusPolicy.NoFocus); self.result_table.setWordWrap(True)
        self.result_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.result_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.result_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.result_table.setAccessibleName("只读账号处理明细；随右侧预览内容上下滚动")
        for index, width in enumerate((145, 155, 110)):
            self.result_table.header().setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
            self.result_table.setColumnWidth(index, width)
        self.result_table.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        detail.addWidget(self.result_table)
        column.addWidget(self.result_details)
        self.result_toggle.toggled.connect(self._toggle_result_treatments)
        self.result_table.header().geometriesChanged.connect(self._resize_result_details)
        self.result_panel.hide(); self.result_details.hide()
        layout.addWidget(self.result_panel)

    def _clear_result_treatments(self):
        self._result_treatments = None
        self.result_panel.hide(); self.result_table.clear()
        self.result_counts.clear(); self.result_summary.clear(); self.result_caption.clear()
        self.result_toggle.blockSignals(True); self.result_toggle.setChecked(False); self.result_toggle.blockSignals(False)
        self.result_toggle.setArrowType(Qt.ArrowType.RightArrow); self.result_details.hide()

    def _populate_result_treatments(self, view):
        self._clear_result_treatments()
        result = self._result_treatments = resume_result_treatments(view)
        self.result_counts.setText(" · ".join(f"{label} {count}" for label, count in result.counts) if result.known else result.note)
        if result.known and not result.rows:
            self.result_counts.setText(result.note)
        self.result_caption.setText(result.note)
        self.result_toggle.setText(f"查看 {len(result.rows)} 条处理明细")
        self.result_toggle.setVisible(bool(result.rows))
        for item in result.rows:
            row = QTreeWidgetItem([f"模板{item.ordinal} / A{item.a_number}", item.outcome, item.treatment, item.reason])
            row.setSizeHint(0, QSize(0, self.result_table.fontMetrics().height() + 12))
            row.setData(0, Qt.ItemDataRole.UserRole, (item.template_id, item.a_number))
            for column in range(4): row.setToolTip(column, row.text(column))
            self.result_table.addTopLevelItem(row)
        self._apply_result_theme()
        self.result_panel.setVisible(not view.plan.review_reason)
        self._resize_result_details()

    def _toggle_result_treatments(self, checked):
        self.result_details.setVisible(bool(checked) and self._result_treatments is not None)
        self.result_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        count = len(self._result_treatments.rows) if self._result_treatments else 0
        self.result_toggle.setText(f"{'收起' if checked else '查看'} {count} 条处理明细")
        if checked: self._resize_result_details()
        self.result_panel.layout().activate()
        self.result_panel.parentWidget().layout().activate()
        self.result_panel.parentWidget().updateGeometry()

    def _resize_result_details(self):
        if self._resizing_result_details:
            return
        self._resizing_result_details = True
        try:
            metrics = self.result_table.fontMetrics()
            for index in range(self.result_table.topLevelItemCount()):
                row = self.result_table.topLevelItem(index)
                text_height = max(metrics.boundingRect(
                    QRect(0, 0, max(30, self.result_table.columnWidth(column) - 16), 100000),
                    int(Qt.TextFlag.TextWordWrap), row.text(column)).height() for column in range(4))
                hint = QSize(0, max(metrics.height(), text_height) + 12)
                if row.sizeHint(0) != hint:
                    row.setSizeHint(0, hint)
            self.result_table.doItemsLayout()
            height = self.result_table.header().sizeHint().height() + 2 * self.result_table.frameWidth() + 4
            height += sum(max(self.result_table.sizeHintForRow(i), self.result_table.fontMetrics().height() + 12)
                          for i in range(self.result_table.topLevelItemCount()))
            if self.result_table.horizontalScrollBar().maximum():
                height += self.result_table.horizontalScrollBar().sizeHint().height()
            self.result_table.setFixedHeight(height)
        finally:
            self._resizing_result_details = False

    def _apply_result_theme(self):
        p = self._theme.palette if self._theme else LIGHT_THEME
        dark = p.surface.upper() != "#FFFFFF"
        warning = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        warning_bg = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        self.result_mark.setPixmap(vector_icon("info", color=p.primary_on_selected, size=17).pixmap(17, 17))
        self.result_rule.setText('上次为私密、进入处理前异常或无符合条件作品，'
            f'<b style="color:{p.primary_on_selected}">不会仅因此移出续跑</b>。')
        self.result_master_rule.setText('仍核对身份与主档启用状态；'
            f'<b style="color:{warning}">永久停用、身份变化 → 留待处理</b>。')
        result = self._result_treatments
        if result is None or not result.rows:
            self.result_summary.clear(); self.result_summary.hide()
            return
        held = sum(item.pending for item in result.rows)
        kept_label, held_label = ("原范围内", "原待处理") if result.historical else ("已纳入续跑", "待处理")
        self.result_summary.setText(f'以上 {len(result.rows)} 条{"历史" if result.historical else ""}记录：'
            f'<b style="color:{p.primary_on_selected}">{kept_label} {len(result.rows) - held}</b> · '
            f'<b style="color:{warning if held else p.text_secondary}">{held_label} {held}</b>')
        self.result_summary.show()
        for index, item in enumerate(result.rows):
            row = self.result_table.topLevelItem(index)
            color = warning if item.pending else p.text_secondary if result.historical else p.primary_on_selected
            row.setData(2, Qt.ItemDataRole.ForegroundRole, QColor(color))
            row.setData(2, Qt.ItemDataRole.BackgroundRole, QColor(warning_bg if item.pending else p.surface_alt))
            font = row.font(2); font.setWeight(QFont.Weight.DemiBold); row.setFont(2, font)
        self._resize_result_details()

    def _build_date_section(self, body, layout):
        self.date_section = QFrame(body); self.date_section.setObjectName("resumeDateSection")
        column = QVBoxLayout(self.date_section); column.setContentsMargins(12, 9, 12, 10); column.setSpacing(8)
        heading = QHBoxLayout(); heading.setSpacing(7)
        self.date_toggle = QToolButton(self.date_section)
        self.date_toggle.setText("作品发布日期筛选"); self.date_toggle.setCheckable(True)
        self.date_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.date_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.date_help = QToolButton(self.date_section); self.date_help.setAccessibleName("日期筛选用途与应用范围说明")
        self.date_help.setFixedSize(28, 28)
        for widget in (self.date_toggle, self.date_help):
            widget.installEventFilter(self)
            widget.setToolTip("查看日期筛选的用途、对象与批量范围")
        self.date_help.clicked.connect(self._show_date_help)
        heading.addWidget(self.date_toggle); heading.addWidget(self.date_help)
        self.date_brief = _label("筛作品发布日期 · 非账号创建日期", "resumeDateBrief", self.date_section)
        self.date_brief.setTextFormat(Qt.TextFormat.RichText)
        heading.addWidget(self.date_brief, 1)
        self.date_summary = _label("日期不变", "resumeDateSummary", self.date_section)
        self.date_summary.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        heading.addWidget(self.date_summary)
        column.addLayout(heading)
        self.date_body = QWidget(self.date_section); content = QVBoxLayout(self.date_body)
        content.setContentsMargins(0, 3, 0, 0); content.setSpacing(10)
        content.addWidget(_label("仅校验日期是否合法及起止顺序，不预判该期间是否有作品。", "resumeHint", self.date_body))
        self.date_cards_host = QWidget(self.date_body); self.date_cards_layout = QVBoxLayout(self.date_cards_host)
        self.date_cards_layout.setContentsMargins(0, 0, 0, 0); self.date_cards_layout.setSpacing(10)
        content.addWidget(self.date_cards_host)
        self.date_details_toggle = QToolButton(self.date_body); self.date_details_toggle.setText("查看完整日期应用清单（只读）")
        self.date_details_toggle.setCheckable(True); self.date_details_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.date_details_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        content.addWidget(self.date_details_toggle)
        self.date_details_body = QWidget(self.date_body); detail_layout = QVBoxLayout(self.date_details_body)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.date_list_filter = QComboBox(self.date_details_body); self.date_list_filter.setAccessibleName("日期明细显示筛选，不改变应用范围")
        self._decorate_date_combo(self.date_list_filter)
        self.date_list_filter.currentIndexChanged.connect(self._fill_date_list)
        detail_layout.addWidget(self.date_list_filter)
        self.date_list_count = _label("", "resumeHint", self.date_details_body); detail_layout.addWidget(self.date_list_count)
        self.date_table = QTreeWidget(self.date_details_body)
        self.date_table.setHeaderLabels(["模板／账号", "原筛选日期（最早→最晚）", "本次筛选日期（最早→最晚）", "来源", "变化"])
        self.date_table.setRootIsDecorated(False); self.date_table.setAlternatingRowColors(True)
        self.date_table.setMinimumHeight(160); self.date_table.setMaximumHeight(260)
        self.date_table.setAccessibleName("本次日期应用完整只读清单，不支持选择账号或单独编辑")
        self.date_table.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        detail_layout.addWidget(self.date_table)
        detail_layout.addWidget(_label("仅筛选清单显示，不改变应用范围。已结束、待处理和范围外账号不纳入。", "resumeHint", self.date_details_body))
        content.addWidget(self.date_details_body); self.date_details_body.hide()
        self.date_details_toggle.toggled.connect(self.date_details_body.setVisible)
        self.date_details_toggle.toggled.connect(lambda checked: self.date_details_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        self.date_details_toggle.toggled.connect(self._fill_date_list)
        column.addWidget(self.date_body); self.date_body.hide()
        self.date_toggle.toggled.connect(self.date_body.setVisible)
        self.date_toggle.toggled.connect(lambda checked: self.date_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow))
        self.date_help_popup = QFrame(self)
        self.date_help_popup.setObjectName("resumeDateHelp")
        self.date_help_popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.date_help_popup.installEventFilter(self)
        help_layout = QVBoxLayout(self.date_help_popup); help_layout.setContentsMargins(14, 12, 14, 12)
        self.date_help_text = _label("", "resumeDateHelpText", self.date_help_popup)
        self.date_help_text.setTextFormat(Qt.TextFormat.RichText)
        self.date_help_text.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.date_help_text.setMaximumWidth(410); help_layout.addWidget(self.date_help_text)
        self.date_help_popup.hide(); layout.addWidget(self.date_section)

    def _show_date_help(self):
        if not self.date_section.isVisible():
            return
        width = min(450, max(220, self.width() - 32))
        self.date_help_popup.setFixedWidth(width)
        height = self.date_help_popup.layout().totalHeightForWidth(width)
        self.date_help_popup.resize(width, max(self.date_help_popup.minimumSizeHint().height(), height))
        point = self.date_toggle.mapTo(self, self.date_toggle.rect().bottomLeft())
        bounds = self.rect().adjusted(8, 8, -8, -8)
        x = max(bounds.left(), min(point.x(), bounds.right() - self.date_help_popup.width()))
        y = point.y() + 7
        if y + self.date_help_popup.height() > bounds.bottom():
            y = max(bounds.top(), self.date_toggle.mapTo(self, self.date_toggle.rect().topLeft()).y() - self.date_help_popup.height() - 7)
        self.date_help_popup.move(x, y); self.date_help_popup.show(); self.date_help_popup.raise_()

    def _decorate_date_combo(self, combo):
        combo._date_chevron = _ComboChevron(combo)
        p = self._theme.palette if self._theme else LIGHT_THEME
        combo._date_chevron.foreground, combo._date_chevron.muted = p.text_secondary, p.text_muted
        combo._date_chevron.update()

    def _hide_date_help_unless_hovered(self):
        if not any(widget.underMouse() for widget in (self.date_help_popup, self.date_help, self.date_toggle)):
            self.date_help_popup.hide()

    def _clear_date_cards(self):
        for card in self.date_cards.values():
            for control in card["widget"].findChildren(QWidget): control.blockSignals(True)
            self.date_cards_layout.removeWidget(card["widget"]); card["widget"].hide(); card["widget"].deleteLater()
        self.date_cards = {}; self._date_rows = ()
        self.date_table.clear()
        self.date_summary.setText("等待本次核对")
        self.date_section.hide()

    @staticmethod
    def _date_impact(template, entries):
        changed = sum(bool(row["changed"]) for row in entries)
        header = f"适用 {len(entries)} 个账号 · 日期筛选拟变更 {changed} 个"
        try:
            groups = date_groups(template.configuration()["accounts_urls"], template.numbers,
                                 source=f"续跑模板 {template.ordinal}")
        except TaskDateError as exc:
            groups = (str(exc),)
        return "\n".join((header, *groups))

    def _populate_dates(self, view, *, retain_editor=False):
        if retain_editor and list(self.date_cards) == [t.template_id for t in view.plan.templates]:
            self._refresh_date_cards(view)
            return
        self._clear_date_cards()
        self._date_basis = view
        self._date_rows = resume_date_rows(view)
        from ...core.interrupted_queue import parse_json
        confirmed_rules = parse_json(view.plan.date_rules_json)
        self.date_section.setVisible(bool(view.plan.templates) and not view.plan.review_reason and view.state != "HISTORICAL")
        self.date_list_filter.blockSignals(True); self.date_list_filter.clear()
        self.date_list_filter.addItem("全部模板（仅显示）", None)
        for template in view.plan.templates:
            tid = template.template_id
            entries = [row for row in self._date_rows if row["template_id"] == tid]
            self.date_list_filter.addItem(f"只看模板{template.ordinal}", tid)
            rule = self._date_draft.setdefault(tid, deepcopy(confirmed_rules.get(tid, dict(source="original"))))
            widget = QFrame(self.date_cards_host); widget.setObjectName("resumeDateCard")
            column = QVBoxLayout(widget); column.setContentsMargins(12, 10, 12, 10); column.setSpacing(7)
            title = QHBoxLayout(); title.addWidget(_label(f"模板{template.ordinal}", "resumeSectionTitle", widget), 1)
            source = QComboBox(widget)
            self._decorate_date_combo(source)
            for key, caption in DATE_SOURCES.items(): source.addItem(caption, key)
            source.setCurrentIndex(max(0, source.findData(rule["source"])))
            source.setAccessibleName(f"模板{template.ordinal}日期来源，按模板批量")
            title.addWidget(source); column.addLayout(title)
            impact = _label(self._date_impact(template, entries), "resumeDateImpact", widget)
            column.addWidget(impact)
            scope_label = _label(f"A{template.numbers[0]}…A{template.numbers[-1]}，仅本模板确认范围；其他模板独立设置。", "resumeHint", widget)
            column.addWidget(scope_label)
            fields = {}
            for key, caption in (("earliest", "最早日期"), ("latest", "最晚日期")):
                line = QHBoxLayout()
                caption_label = _label(caption, "resumeDateFieldLabel", widget)
                caption_label.setWordWrap(False)
                caption_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
                caption_label.setMinimumWidth(caption_label.fontMetrics().horizontalAdvance(caption))
                line.addWidget(caption_label)
                operation = QComboBox(widget)
                self._decorate_date_combo(operation)
                for code, text in (("keep", "保留各账号原值"), ("clear", "不设限制"), ("date", "指定日期")): operation.addItem(text, code)
                field_rule = rule.get(key, dict(operation="keep"))
                operation.setCurrentIndex(max(0, operation.findData(field_rule["operation"])))
                operation.setVisible(rule["source"] == "custom")
                value = QLineEdit(widget); value.setPlaceholderText("YYYY/MM/DD，如 2026/11/01")
                value.setAccessibleName(f"模板{template.ordinal}{caption}，作品发布日期")
                value.setProperty("explicitDateDraft", field_rule.get("value", ""))
                custom_date = rule["source"] == "custom" and field_rule["operation"] == "date"
                value.setReadOnly(not custom_date)
                samples = {date_value_text(entry["final"][key]) for entry in entries}
                display = next(iter(samples)) if len(samples) == 1 else "各账号不同（展开明细核对）"
                if rule["source"] == "custom":
                    display = field_rule.get("value", "") if custom_date else "保留各账号原值" if field_rule["operation"] == "keep" else "未指定（空值）"
                value.setText(display)
                originals = {date_value_text(entry["original"][key]) for entry in entries}
                value.setToolTip("原值：" + (next(iter(originals)) if len(originals) == 1 else "各账号不同，请展开明细"))
                value.setProperty("dateChanged", any(entry["original"][key] != entry["final"][key] for entry in entries))
                value.setAccessibleDescription(value.toolTip())
                line.addWidget(operation); line.addWidget(value, 1); column.addLayout(line)
                error_label = _label("", "resumeDateFieldError", widget)
                error_label.setTextFormat(Qt.TextFormat.PlainText)
                error_label.hide(); column.addWidget(error_label)
                fields[key] = dict(operation=operation, value=value, label=caption_label, error=error_label)
                operation.currentIndexChanged.connect(lambda _index, identity=tid, name=key: self._date_operation_changed(identity, name))
                value.textEdited.connect(lambda _text, identity=tid: self._date_controls_changed(identity, commit=False))
                value.editingFinished.connect(self._commit_dates)
            column.addWidget(_label("逐账号明细只读；不改主档启用状态、账号名单或默认设置。", "resumeHint", widget))
            self.date_cards_layout.addWidget(widget)
            self.date_cards[tid] = dict(widget=widget, source=source, fields=fields, impact=impact, scope=scope_label)
            source.currentIndexChanged.connect(lambda _index, identity=tid: self._date_controls_changed(identity))
        self.date_list_filter.blockSignals(False)
        self.date_summary.setText(f"本次 {len(self._date_rows)} 个账号 · 拟变更 {sum(bool(row['changed']) for row in self._date_rows)} 个")
        self._fill_date_list()

    def _refresh_date_cards(self, view):
        self._date_basis = view
        self._date_rows = resume_date_rows(view)
        for template in view.plan.templates:
            tid = template.template_id
            card, rule = self.date_cards[tid], self._date_draft.get(tid, dict(source="original"))
            entries = [entry for entry in self._date_rows if entry["template_id"] == tid]
            card["impact"].setText(self._date_impact(template, entries))
            card["impact"].setProperty("datePending", False)
            card["impact"].style().unpolish(card["impact"]); card["impact"].style().polish(card["impact"])
            card["scope"].setText(f"A{template.numbers[0]}…A{template.numbers[-1]}，仅本模板确认范围；其他模板独立设置。")
            for key, controls in card["fields"].items():
                field_rule = rule.get(key, dict(operation="keep"))
                operation, value = controls["operation"], controls["value"]
                operation.blockSignals(True)
                operation.setCurrentIndex(max(0, operation.findData(field_rule["operation"])))
                operation.setVisible(rule["source"] == "custom"); operation.blockSignals(False)
                custom_date = rule["source"] == "custom" and field_rule["operation"] == "date"
                samples = {date_value_text(entry["final"][key]) for entry in entries}
                display = next(iter(samples)) if len(samples) == 1 else "各账号不同（展开明细核对）"
                if rule["source"] == "custom":
                    display = field_rule.get("value", "") if custom_date else "保留各账号原值" if field_rule["operation"] == "keep" else "未指定（空值）"
                value.blockSignals(True); value.setReadOnly(not custom_date)
                if value.text() != display: value.setText(display)
                value.setProperty("explicitDateDraft", field_rule.get("value", ""))
                originals = {date_value_text(entry["original"][key]) for entry in entries}
                value.setToolTip("原值：" + (next(iter(originals)) if len(originals) == 1 else "各账号不同，请展开明细"))
                value.setAccessibleDescription(value.toolTip())
                value.setProperty("dateChanged", any(entry["original"][key] != entry["final"][key] for entry in entries))
                value.blockSignals(False); value.style().unpolish(value); value.style().polish(value)
        self.date_summary.setText(f"本次 {len(self._date_rows)} 个账号 · 拟变更 {sum(bool(e['changed']) for e in self._date_rows)} 个")
        self._show_date_errors()
        self._fill_date_list()

    def _show_date_errors(self):
        first_error = ""
        for tid, card in self.date_cards.items():
            rule = self._date_draft.get(tid, dict(source="original"))
            errors = {}
            if rule["source"] == "custom":
                for key in ("earliest", "latest"):
                    field = rule.get(key, dict(operation="keep"))
                    if field["operation"] == "date": errors[key] = date_input_error(field.get("value", ""))
                if all(rule.get(key, {}).get("operation") == "date" for key in ("earliest", "latest")) and not any(errors.values()):
                    if rule["earliest"]["value"] > rule["latest"]["value"]:
                        errors["latest"] = "最晚日期不能早于最早日期，请调整起止顺序。"
            for key, controls in card["fields"].items():
                error = errors.get(key, "")
                controls["error"].setText(error); controls["error"].setVisible(bool(error))
                controls["value"].setProperty("dateInvalid", bool(error))
                controls["value"].style().unpolish(controls["value"]); controls["value"].style().polish(controls["value"])
                first_error = first_error or error
        return first_error

    def _date_operation_changed(self, tid, key):
        controls = self.date_cards[tid]["fields"][key]
        value, operation = controls["value"], controls["operation"].currentData()
        value.blockSignals(True)
        value.setReadOnly(operation != "date")
        value.setText((value.property("explicitDateDraft") or "") if operation == "date" else
                      "保留各账号原值" if operation == "keep" else "未指定（空值）")
        value.blockSignals(False)
        self._date_controls_changed(tid)

    def _date_controls_changed(self, tid, *, commit=True):
        card = self.date_cards[tid]; rule = dict(source=card["source"].currentData())
        previous = self._date_draft.get(tid, dict(source="original"))
        if previous["source"] != rule["source"]:
            for controls in card["fields"].values():
                operation, value = controls["operation"], controls["value"]
                if rule["source"] == "custom":
                    operation.blockSignals(True); operation.setCurrentIndex(0); operation.blockSignals(False)
                operation.setVisible(rule["source"] == "custom")
                value.blockSignals(True); value.setReadOnly(True)
                value.setText("保留各账号原值" if rule["source"] == "custom" else "等待所选日期来源核对")
                value.blockSignals(False)
        if rule["source"] == "custom":
            for key, controls in card["fields"].items():
                operation = controls["operation"].currentData(); value = controls["value"]
                field = dict(operation=operation)
                if operation == "date":
                    field["value"] = value.text().strip(); value.setProperty("explicitDateDraft", field["value"])
                rule[key] = field
                value.setProperty("dateInvalid", operation == "date" and not explicit_date(field["value"]))
                value.style().unpolish(value); value.style().polish(value)
        if rule == previous:
            return
        self._date_draft[tid] = rule
        error = self._show_date_errors()
        self._invalidate_dates(error or "日期草稿已变化，完成编辑后自动核对；旧确认已失效。", phase="error" if error else "editing")
        if commit: self._request_editor_preview()

    def _invalidate_dates(self, message, *, phase="error"):
        self._date_dirty, self._date_message = True, message
        self.selection.select(self.selection.selected_id)
        self._clear(message, phase=phase, retain_editor=self._can_retain_editor())

    def _commit_dates(self):
        if self._date_dirty and not self._busy and self.selection.selected_id:
            self._request_editor_preview()

    def _fill_date_list(self, *_args):
        if not self.date_details_toggle.isChecked(): return
        selected = self.date_list_filter.currentData()
        rows = [entry for entry in self._date_rows if selected is None or entry["template_id"] == selected]
        self.date_table.clear()
        for entry in rows:
            item = QTreeWidgetItem([f"模板{entry['ordinal']} / A{entry['a_number']}", resume_date_text(entry["original"]),
                resume_date_text(entry["final"]), DATE_SOURCES.get(entry["source"], "来源待核对"), "有变化" if entry["changed"] else "未变化"])
            item.setData(0, Qt.ItemDataRole.UserRole, (entry["template_id"], entry["a_number"]))
            item.setToolTip(2, resume_date_text(entry["original"]) + " → 本次 " + resume_date_text(entry["final"]))
            if entry["changed"]:
                p = self._theme.palette if self._theme else LIGHT_THEME
                item.setForeground(2, QColor(PageColors.WARNING_DARK_TEXT if p.surface.upper() != "#FFFFFF" else PageColors.WARNING_TEXT))
            self.date_table.addTopLevelItem(item)
        self.date_table.setColumnWidth(0, 110); self.date_table.setColumnWidth(1, 240)
        self.date_table.setColumnWidth(3, 140); self.date_table.setColumnWidth(4, 70)
        self.date_list_count.setText(f"当前显示 {len(rows)} / {len(self._date_rows)} 个账号；显示筛选不改变应用范围。")

    def _apply_date_theme(self, palette, warning_fg, warning_bg, info_bg):
        p = palette
        invalid_fg = "#FF7182" if p.surface.upper() != "#FFFFFF" else "#B3261E"
        self.date_help.setIcon(vector_icon("info", color=p.primary_on_selected, size=16))
        self.date_brief.setText(f'<span style="color:{p.primary_on_selected}">筛作品发布日期</span> · 非账号创建日期')
        self.date_help_text.setText(f'<b>日期筛选的用途与范围</b><p>筛选什么：<b style="color:{p.primary_on_selected}">作品发布日期</b>，限制本次处理哪些作品。</p>'
            f'<p>影响谁：<b style="color:{p.primary_on_selected}">当前模板、本次确认续跑的合格账号</b>发布的作品。</p>'
            f'<p><b style="color:{warning_fg}">不需要账号创建日期</b>；只检查日期是否合法及起止顺序，不预判该期间是否有作品。</p>'
            f'<p>应用方式：<b style="color:{p.primary_on_selected}">按模板批量</b>，各模板独立；<b style="color:{warning_fg}">不提供单账号日期编辑</b>。</p>'
            f'<p><b style="color:{warning_fg}">不改主档启用状态、账号名单及默认设置</b>，只进入本次任务副本。</p>'
            '<p>例：模板2确认50个账号，规则只用于这50个；账号数不是预计作品数。已结束、待处理和范围外账号不纳入。当前主档来源按各账号已有日期只读取值。</p>')
        self.date_help_popup.setStyleSheet(f'QFrame#resumeDateHelp{{background:{p.surface};border:1px solid {p.border_strong};border-left:3px solid {p.primary_on_selected};border-radius:9px;}} QLabel{{color:{p.text_primary};background:transparent;font-family:"Microsoft YaHei UI";font-size:13px;}}')
        self.setStyleSheet(self.styleSheet() + f'''
QDialog#interruptedQueueResume QFrame#resumeDateSection {{background:{p.surface_alt};border:1px solid {p.border};border-radius:9px;}}
QDialog#interruptedQueueResume QFrame#resumeDateCard {{background:{p.surface};border:1px solid {p.border};border-radius:8px;}}
QDialog#interruptedQueueResume QLabel#resumeDateBrief,QDialog#interruptedQueueResume QLabel#resumeDateSummary {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QLabel#resumeDateImpact {{font-size:15px;font-weight:600;color:{p.primary_on_selected};}}
QDialog#interruptedQueueResume QLabel#resumeDateImpact[datePending="true"] {{color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeDateFieldLabel {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QLabel#resumeDateFieldError {{font-size:12px;color:{invalid_fg};}}
QDialog#interruptedQueueResume QLineEdit[dateChanged="true"] {{color:{warning_fg};background:{warning_bg};border-color:{warning_fg};font-weight:600;}}
QDialog#interruptedQueueResume QLineEdit[dateInvalid="true"] {{color:{invalid_fg};border-color:{invalid_fg};}}
QDialog#interruptedQueueResume QLineEdit[dateChanged="true"]:focus,QDialog#interruptedQueueResume QLineEdit[dateInvalid="true"]:focus {{border:2px solid {p.primary_on_selected};}}
''')
        for combo in self.date_section.findChildren(QComboBox):
            chevron = getattr(combo, "_date_chevron", None)
            if chevron:
                chevron.foreground, chevron.muted = p.text_secondary, p.text_muted
                chevron.update()
        self._fill_date_list()

    def set_listings(self, listings):
        self._listings = tuple(listings)
        self._filter()
        if self.selection.selected_id:
            self._request_preview()

    def _refresh(self):
        self.selection.select(self.selection.selected_id)
        self._clear("正在刷新快照列表……", phase="listing")
        self.list_requested.emit()

    def _filter(self, *_args):
        if self._blocked_record is not None:
            self.selection.select(None)
            self._clear()
        query = self.search.text().strip().casefold()
        visible = [r for r in self._listings if query in f"{r.name} {r.created_at} {snapshot_time_text(r.created_at)} {r.snapshot_id or ''}".casefold()]
        previous = self.selection.selected_id
        self.selection.reconcile([r.snapshot_id for r in visible if r.state != "REVIEW_REQUIRED"])
        self.snapshots.blockSignals(True)
        self.snapshots.clear()
        for row in visible:
            short_id = '…' + row.snapshot_id[-12:] if row.snapshot_id else 'ID待核对'
            display_time = snapshot_time_text(row.created_at)
            item = QListWidgetItem(f"{row.name}\n{display_time}\n{short_id}\n{STATES.get(row.state, '待核对')}")
            item.setToolTip(f"{row.name}\n{display_time}\n{row.snapshot_id or 'ID待核对'}")
            item.setData(Qt.ItemDataRole.UserRole, row.snapshot_id)
            item.setData(Qt.ItemDataRole.UserRole + 1, row.state)
            item.setData(Qt.ItemDataRole.UserRole + 2, row.name)
            item.setData(Qt.ItemDataRole.UserRole + 3, display_time)
            item.setData(Qt.ItemDataRole.UserRole + 4, getattr(row, "review_reason_code", None))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, item.text())
            self.snapshots.addItem(item)
            if row.snapshot_id == self.selection.selected_id and row.snapshot_id:
                self.snapshots.setCurrentItem(item)
        self.snapshots.blockSignals(False)
        if previous != self.selection.selected_id:
            self._clear("选择已隐藏或不存在，请重新明确选择。")

    def _selected(self, item, previous):
        if self._busy:
            return
        sid = item.data(Qt.ItemDataRole.UserRole) if item else None
        if item and item.data(Qt.ItemDataRole.UserRole + 1) == "REVIEW_REQUIRED":
            sid = None
        self.selection.select(sid)
        self._draft = {}
        self._date_draft = {}
        self._date_basis = None
        self._date_dirty, self._date_message = False, ""
        for control, value in ((self.mode, 0), (self.shutdown, False)):
            control.blockSignals(True)
            control.setCurrentIndex(value) if control is self.mode else control.setChecked(value)
            control.blockSignals(False)
        self.tabs.setCurrentIndex(0)
        self._request_preview()
        if item and item.data(Qt.ItemDataRole.UserRole + 1) == "REVIEW_REQUIRED":
            self._show_blocked_record(item)

    def _show_blocked_record(self, item):
        sid = item.data(Qt.ItemDataRole.UserRole)
        try:
            sid = identifier(sid)
        except InterruptedQueueError:
            sid = None
        code = item.data(Qt.ItemDataRole.UserRole + 4)
        messages = {
            "ORIGINAL_TEMPLATE_MISSING": ("原模板文件缺失", "缺少核对原计划所需的模板文件，暂不能生成续跑范围。",
                "当前记录的原计划资料不完整。"),
            "GROUP_CONTENT_CHANGED": ("原模板内容与保存记录不一致", "原模板内容发生了变化，与保存时的记录不一致，暂不能使用这份计划续跑。",
                "不会自动接受变化或修补原记录。"),
            "DUPLICATE_SNAPSHOT_ID": ("快照 ID 重复", "有多条记录使用同一个快照 ID，无法确定唯一记录。",
                "同 ID 记录均不能用于续跑，不会任选其中一条。"),
        }
        title, description, explanation = messages.get(code if isinstance(code, str) else None,
            ("资料待核对，暂不能确定原因", "这份记录尚不能完成核对，具体原因暂未确认。", "不使用未确认的资料生成续跑范围。"))
        if code == "DUPLICATE_SNAPSHOT_ID" and sid:
            count = sum(row.snapshot_id == sid for row in self._listings)
            if count >= 2:
                description = f"有 {count} 条记录使用同一个快照 ID，无法确定唯一记录。"
        self._blocked_record = (sid, title, description, explanation)
        self.selected_name.setText("待核对记录")
        self.identity.setText("快照 ID：" + (sid or "待核对"))
        self.blocked_title.setText(title); self.blocked_description.setText(description)
        self.blocked_identity.setText("快照 ID：" + (sid or "待核对"))
        self.blocked_explanation.setText(explanation)
        self.blocked_next.setText("接下来　可在左侧选择另一份可核对的快照。")
        self._update_actions()

    def _can_retain_editor(self):
        basis = self._date_basis
        return bool(basis and basis.snapshot.snapshot_id == self.selection.selected_id
                    and basis.state != "HISTORICAL" and self.range_table.topLevelItemCount())

    def _clear(self, message="请选择一份快照；不会自动选择最新记录。", *, phase="idle", retain_editor=False):
        self._view = None
        self._clear_result_treatments()
        self._blocked_record = None
        self._date_editor_recovery = False
        self._editor_pending = bool(retain_editor)
        if not retain_editor:
            self._clear_date_cards()
            self._parameter_dirty = False
            self._parameter_text = {}
            self._preview_request_key = self._preview_request_token = None
        else:
            self.date_help_popup.hide()
            self._date_rows = (); self.date_table.clear()
            self.date_summary.setText("日期待核对")
            self.date_list_count.setText("没有有效的当前日期清单，等待本次核对。")
            for card in self.date_cards.values():
                card["impact"].setText("当前输入待核对，不沿用旧变更数量")
                card["impact"].setProperty("datePending", True)
                card["impact"].style().unpolish(card["impact"]); card["impact"].style().polish(card["impact"])
        if not self.selection.selected_id:
            self._date_draft = {}
            self._date_basis = None
            self._date_dirty, self._date_message = False, ""
        self.date_help_popup.hide()
        self._check_phase, self._check_message = phase, message
        self.accept_pending.setChecked(False)
        if not retain_editor:
            self.identity.setText(self.selection.selected_id or "先选择一份快照")
            self.selected_name.setText("先选择一份快照")
        self.notice.setText(message)
        self.headline.setText("本次输入待核对" if retain_editor else "")
        self.position.setText("保留当前草稿；以本次核对完成后的范围为准。" if retain_editor else "")
        for value in self.metric_values:
            value.setText("—")
        for field in self.range_table.findChildren(QLineEdit):
            if retain_editor:
                field.blockSignals(True); field.setReadOnly(self.mode.currentData() != "custom"); field.blockSignals(False)
            else:
                field.blockSignals(True)
        if not retain_editor:
            self.range_table.clear()
        elif self.mode.currentData() == "original":
            originals = {t.template_id: t.run_options() for t in self._date_basis.snapshot.templates}
            for index in range(self.range_table.topLevelItemCount()):
                row = self.range_table.topLevelItem(index); tid = row.data(0, Qt.ItemDataRole.UserRole)
                for col, key in ((1, "batch_accounts"), (2, "rest_seconds")):
                    field = self.range_table.itemWidget(row, col); original = originals[tid][key]
                    field.blockSignals(True); field.setText(str(original)); field.blockSignals(False)
                    self._draft[tid][key] = original; self._parameter_text[tid, key] = field.text()
                    self._update_parameter_highlight(field, original, 1 if key == "batch_accounts" else 0)
        elif self.mode.currentData() == "current":
            for field in self.range_table.findChildren(QLineEdit):
                field.setProperty("parameterChanged", False)
                field.style().unpolish(field); field.style().polish(field)
        self._update_parameter_change_legend()
        if retain_editor and self.mode.currentData() == "current":
            self.parameter_change_legend.setText("当前参数待核对")
        self.pending.clear()
        self.history.clear()
        self.history_title.setText("所选快照历史")
        self.history_position.clear()
        self.history_current.clear(); self.history_current.hide()
        for row, text, meta in self.history_slots:
            text.clear(); meta.clear(); row.hide()
        self.post.clear()
        self._update_actions()
        self.apply_review_emphasis(self.review_status, "unknown", self._theme.palette if self._theme else LIGHT_THEME)
        self.review_status_changed.emit(None)

    def _parameter_error(self):
        if self.mode.currentData() != "custom":
            return ""
        for index in range(self.range_table.topLevelItemCount()):
            row = self.range_table.topLevelItem(index)
            tid = row.data(0, Qt.ItemDataRole.UserRole)
            for col, key in ((1, "batch_accounts"), (2, "rest_seconds")):
                control = self.range_table.itemWidget(row, col)
                text = control.text().strip()
                if not text.isascii() or not text.isdecimal() or len(text) > 200 or int(text) < (1 if key == "batch_accounts" else 0):
                    return "批大小需为正整数，休息时长需为非负整数；请修正当前输入后重新核对。"
                self._draft[tid][key] = int(text)
        return ""

    def _parameter_input_changed(self, tid, key, control):
        if self._busy or control.isReadOnly() or not self.selection.selected_id:
            return
        text = control.text()
        if self._parameter_text.get((tid, key)) == text:
            return
        self._parameter_text[tid, key] = text
        self._parameter_dirty = True
        self.selection.select(self.selection.selected_id)
        error = self._parameter_error()
        self._clear(error or "参数草稿已变化，完成编辑后自动核对；旧确认已失效。",
                    phase="error" if error else "editing", retain_editor=self._can_retain_editor())

    def _commit_parameter(self, tid, key, control):
        if self._busy or control.isReadOnly():
            return
        self._parameter_input_changed(tid, key, control)
        if self._parameter_dirty:
            self._request_editor_preview()

    def _request_editor_preview(self, *_args):
        self._request_preview(retain_editor=True)

    def _request_preview(self, *_args, retain_editor=False):
        if self._busy:
            return
        try:
            dates = normalize_date_rules(self._date_draft, self._date_draft)
        except InterruptedQueueError as error:
            self._invalidate_dates(self._show_date_errors() or DATE_ERRORS.get(error.code, "日期规则待核对。"))
            return
        sid = self.selection.selected_id
        error = self._parameter_error() if retain_editor else ""
        if error:
            self.selection.select(sid)
            self._clear(error, phase="error", retain_editor=self._can_retain_editor())
            return
        key = dumps((sid, self.mode.currentData(), self._draft if self.mode.currentData() == "custom" else {},
                     self.shutdown.isChecked(), dates), sort_keys=True)
        if (key == self._preview_request_key and self.selection.request == self._preview_request_token
                and self._check_phase == "checking"):
            return
        token = self.selection.select(sid)
        self._date_message = ""
        self._clear("正在核对所选快照……" if sid else "请选择一份快照；不会默认选择最新记录。",
                    phase="checking" if sid else "idle", retain_editor=bool(retain_editor and self._can_retain_editor()))
        self._preview_request_key, self._preview_request_token = key, token
        if sid:
            if dates:
                self.date_preview_requested.emit(sid, self.mode.currentData(), deepcopy(self._draft),
                    self.shutdown.isChecked(), deepcopy(dates), token)
            else:
                self.preview_requested.emit(sid, self.mode.currentData(), dict(self._draft), self.shutdown.isChecked(), token)

    def show_error(self, message):
        basis = self._date_basis
        date_failure = bool(basis and self.selection.selected_id == basis.snapshot.snapshot_id and
                            any(rule.get("source") != "original" for rule in self._date_draft.values()))
        self.set_busy(False)
        self.selection.select(self.selection.selected_id)
        self._clear(message, phase="error")
        if date_failure:
            self._populate_dates(basis)
            self._date_rows = (); self.date_table.clear()
            self._date_dirty, self._date_message = True, message
            self._date_editor_recovery = True
            self._update_actions()
            self.tabs.show(); self.empty_state.hide(); self.date_section.show()
            self.date_summary.setText("旧范围仅供修改草稿，需重新核对")
            for card in self.date_cards.values():
                card["impact"].setText("当前来源未通过核对，变更数量未知")
                if card["source"].currentData() == "current":
                    for controls in card["fields"].values(): controls["value"].setText("当前主档日期待核对")

    def set_preview(self, view, token, snapshot_id):
        if not self.selection.matches(token, snapshot_id) or self._busy or self._blocked_record is not None:
            return False
        retain_editor = self._editor_pending and list(self.date_cards) == [t.template_id for t in view.plan.templates]
        retain_parameters = retain_editor and [self.range_table.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(self.range_table.topLevelItemCount())] == [t.template_id for t in view.plan.templates]
        self._view = view
        self._editor_pending = False
        self._parameter_dirty = False
        self._date_dirty, self._date_message = False, ""
        self._check_phase, self._check_message = "complete", ""
        selected = next((r for r in self._listings if r.snapshot_id == snapshot_id), None)
        self.selected_name.setText(selected.name if selected else "所选快照")
        self.identity.setText(f"{snapshot_time_text(view.snapshot.created_at)}\n快照ID：{view.snapshot.snapshot_id}\n原队列ID：{view.snapshot.original_queue_id}")
        self.headline.setText(resume_headline(view))
        review_note = ("原中断作品已登记人工复核；不代表作品齐全。" if self.manual_review_checked(view)
                       else "中断作品需人工复核；运行结束不代表作品齐全。")
        self.position.setText(position_text(view) + "\n" + review_note)
        self.apply_review_emphasis(self.review_status, "checked" if self.manual_review_checked(view) else "pending",
                                   self._theme.palette if self._theme else LIGHT_THEME)
        self.notice.setText(resume_reason(view) or ("有待处理账号，请明确确认其余范围。" if view.plan.pending else "所选范围核对一致，仍需明确确认。"))
        self.metric_titles[0].setText("原核对范围" if view.state == "HISTORICAL" else "本次可运行")
        for label, value in zip(self.metric_values, resume_metrics(view)):
            label.setText("—" if value is None else str(value))
        self.metric_cards[1].setProperty("tone", "warning" if view.plan.pending else "neutral")
        self.hero.setProperty("tone", "warning" if view.plan.review_reason else "info")
        self._apply_metric_icons()
        for widget in (self.hero, self.metric_cards[1]):
            widget.style().unpolish(widget); widget.style().polish(widget)
            for label in widget.findChildren(QLabel):
                label.style().unpolish(label); label.style().polish(label)
        if not retain_parameters:
            for control in self.range_table.findChildren(QLineEdit): control.blockSignals(True)
            self.range_table.clear()
        self._draft = {}
        originals = {template.template_id: template for template in view.snapshot.templates}
        for index, template in enumerate(view.plan.templates):
            options = template.run_options()
            original_template = originals[template.template_id]
            original_options = original_template.run_options()
            first, last = template.numbers[0], template.numbers[-1]
            row = self.range_table.topLevelItem(index) if retain_parameters else QTreeWidgetItem()
            label = f"模板{template.ordinal} · {original_template.name} · A{first}…A{last}（{len(template.numbers)}项）"
            row.setText(0, label)
            row.setToolTip(0, label)
            row.setData(0, Qt.ItemDataRole.UserRole, template.template_id)
            if not retain_parameters: self.range_table.addTopLevelItem(row)
            draft = self._draft[template.template_id] = {"batch_accounts": options["batch_accounts"], "rest_seconds": options["rest_seconds"]}
            for col, key in ((1, "batch_accounts"), (2, "rest_seconds")):
                field = self.range_table.itemWidget(row, col) if retain_parameters else QLineEdit(str(options[key]), self.range_table)
                field.blockSignals(True)
                if field.text() != str(options[key]): field.setText(str(options[key]))
                field.setAccessibleName(f"模板{template.ordinal} {key}")
                field.setReadOnly(self.mode.currentData() != "custom")
                field.blockSignals(False)
                self._parameter_text[template.template_id, key] = field.text()
                original = original_options.get(key)
                minimum = 1 if key == "batch_accounts" else 0
                if not retain_parameters:
                    field.textEdited.connect(lambda _text, tid=template.template_id, name=key, control=field:
                                             self._parameter_input_changed(tid, name, control))
                    field.editingFinished.connect(lambda tid=template.template_id, name=key, control=field:
                                                 self._commit_parameter(tid, name, control))
                    self.range_table.setItemWidget(row, col, field)
                self._update_parameter_highlight(field, original, minimum)
                if not retain_parameters:
                    field.textChanged.connect(lambda _text, control=field, before=original, lower=minimum:
                                              self._update_parameter_highlight(control, before, lower))
        self._update_parameter_change_legend()
        self._populate_dates(view, retain_editor=retain_editor)
        self._populate_result_treatments(view)
        self.range_table.doItemsLayout()
        range_height = self.range_table.header().sizeHint().height() + sum(self.range_table.sizeHintForRow(i) for i in range(self.range_table.topLevelItemCount())) + 6
        self.range_table.setFixedHeight(min(180, max(90, range_height)))
        self.pending.clear()
        for p in view.plan.pending:
            self.pending.addTopLevelItem(QTreeWidgetItem([f"模板{p.ordinal}", f"A{p.a_number}", REASONS.get(p.reason, "待核对")]))
        self.pending.doItemsLayout()
        pending_height = self.pending.header().sizeHint().height() + sum(self.pending.sizeHintForRow(i) for i in range(min(8, self.pending.topLevelItemCount()))) + 6
        self.pending.setFixedHeight(min(180, max(100, pending_height)))
        self.accept_pending.setVisible(bool(view.plan.pending) and bool(view.plan.templates))
        self.pending.setVisible(bool(view.plan.pending))
        for widget in (self.range_table, self.mode, self.rules_toggle, self.shutdown):
            widget.setVisible(bool(view.plan.templates) and not view.plan.review_reason and view.state != "HISTORICAL")
        self.parameter_hint.setVisible(bool(view.plan.templates) and not view.plan.review_reason and view.state != "HISTORICAL" and self.rules_toggle.isChecked())
        from ...core.interrupted_queue import parse_json
        opts = parse_json(view.snapshot.original_post_options_json)
        self.post.setText(f"原队列后处理：截图归档 {TIMINGS.get(opts.get('screenshot_post_mode', 'off'), '待核对')}；索引刷新 {TIMINGS.get(opts.get('index_post_mode', 'off'), '待核对')}；清理 {'启用' if opts.get('cleanup_after_index', False) else '不执行'}。已有完成记录不重复，未知结果不盲目重跑。")
        lines = [position_text(view), "人工复核只记录用户确认，不证明下载完整。", "", "运行事件："]
        lines += [f"{STATES.get(e.status, e.status)} · {e.run_id}" for e in view.events if e.kind == "RUN_STATUS"]
        lines += [f"人工复核：{'已登记' if e.status == 'CHECKED' else '尚未复核'} · {e.run_id} · {e.template_id}" for e in view.events if e.kind == "MANUAL_REVIEW"]
        for run in view.history:
            lines += ["", f"续跑 {run['run_id']} · {STATES.get(run['status'], run['status'])}", f"本次未纳入 {len(run['pending'])} 项"]
            lines += [f"模板{o} / A{a} / {REASONS.get(reason, '待核对')}" for o, a, reason in run['pending']]
            lines += [f"模板{o}：每批{batch}项，休息{rest}秒" for o, batch, rest in run['options']]
            for entry in run.get("dates", ()):
                lines.append(f"模板{entry['ordinal']} / A{entry['a_number']} / {DATE_SOURCES.get(entry['source'], '来源待核对')}："
                             f"{resume_date_text(entry['original'])} → 本次 {resume_date_text(entry['final'])}")
        lines += ["", "后处理事件（不等于下载结果）："]
        lines += [post_text(e.timing,e.action,e.status) for e in view.events if e.kind == "POST_STATUS"]
        lines += ["当前后处理判定（中断时尚在执行的记为不确定，不自动重放）："]
        lines += [post_text(key[0],key[2],status) for key, status in view.post_states]
        self.history.setPlainText("\n".join(lines))
        run_events = [e for e in view.events if e.kind == "RUN_STATUS"]
        self.history_title.setText(STATES.get(run_events[-1].status, "运行状态待核对") if run_events else "尚无运行事件")
        self.history_position.setText(position_text(view) + "\n人工复核只记录用户确认，不证明作品完整。")
        self.history_current.setText("后处理当前判定：" + "；".join(post_text(key[0],key[2],status) for key,status in view.post_states))
        self.history_current.setVisible(bool(view.post_states))
        for index, (row, text, meta) in enumerate(self.history_slots):
            events = view.events[-4:]
            if index >= len(events):
                row.hide(); continue
            event = events[index]
            if event.kind == "POST_STATUS":
                title = post_text(event.timing, event.action, event.status)
            elif event.kind == "MANUAL_REVIEW":
                title = "人工复核：" + ("已登记" if event.status == "CHECKED" else "尚未复核")
            else:
                title = STATES.get(event.status, "状态待核对")
            text.setText(title)
            meta.setText("关联运行 …" + event.run_id[-12:])
            row.setToolTip(f"运行ID：{event.run_id}\n模板ID：{event.template_id or '不适用'}")
            row.show()
        self._update_actions()
        self.review_status_changed.emit(view)
        return True

    def set_runtime_state(self, writable, reason=""):
        self._writable, self._runtime_reason = bool(writable), reason
        if not writable and not self._busy:
            self.notice.setText(reason)
        self._update_actions()

    def _update_parameter_highlight(self, field, original, minimum):
        text = field.text().strip()
        valid = text.isascii() and text.isdecimal() and len(text) <= 200 and int(text) >= minimum
        known = type(original) is int and original >= minimum
        changed = bool(valid and known and int(text) != original)
        if field.property("parameterChanged") != changed:
            field.setProperty("parameterChanged", changed)
            field.style().unpolish(field); field.style().polish(field); field.update()
        if not known:
            description = "原模板参数待核对；不标记差异。"
        elif not valid:
            description = f"原值 {original}；当前输入待核对。"
        elif changed:
            description = f"原值 {original} → 本次 {int(text)}"
        else:
            description = f"与原模板一致：{original}"
        field.setToolTip(description)
        field.setAccessibleDescription(description)
        self._update_parameter_change_legend()

    def _update_parameter_change_legend(self):
        changed = any(self.range_table.itemWidget(self.range_table.topLevelItem(row), column).property("parameterChanged")
                      for row in range(self.range_table.topLevelItemCount()) for column in (1, 2)
                      if self.range_table.itemWidget(self.range_table.topLevelItem(row), column) is not None)
        self.parameter_change_legend.setText("已调整 · 相对原模板" if changed else "与原模板一致")
        self.parameter_change_legend.setProperty("parameterChanged", changed)
        self.parameter_change_legend.setVisible(self.range_table.topLevelItemCount() > 0)
        self.parameter_change_legend.style().unpolish(self.parameter_change_legend)
        self.parameter_change_legend.style().polish(self.parameter_change_legend)

    def set_busy(self, busy):
        self._busy = bool(busy)
        for widget in (self.snapshots, self.search, self.refresh_button, self.mode, self.shutdown,
                       self.range_table, self.accept_pending, self.close_button, self.no_button, self.date_section):
            widget.setEnabled(not self._busy)
        if busy:
            self._check_phase = "preparing" if self.tabs.currentIndex() == 0 else "reviewing"
            self.headline.setText("正在准备续跑模板" if self._check_phase == "preparing" else "正在登记人工复核")
        elif self._view:
            self._check_phase = "complete"
            self.headline.setText(resume_headline(self._view))
        self._update_actions()

    def _render_checks(self):
        self.result_panel.setVisible(self._view is not None and self._check_phase == "complete"
                                     and self._blocked_record is None and not self._view.plan.review_reason)
        if self._blocked_record is not None:
            _, title, description, explanation = self._blocked_record
            self.notice.setText((self._runtime_reason if not self._writable else "") or "此快照暂不能续跑")
            self.check_panel.setProperty("tone", "warning")
            for index, chip in enumerate(self.check_chips):
                chip.setText("当前没有可确认的续跑范围" if index == 0 else "")
                chip.setProperty("tone", "warning"); chip.setVisible(index == 0)
                chip.style().unpolish(chip); chip.style().polish(chip)
            details = f"{title}：{description}\n{explanation}\n原记录保持不变，未执行修复、删除或下载。"
            if self.check_details.toPlainText() != details:
                self.check_details.setPlainText(details)
            key = ("blocked", self.selection.request)
            if self._check_key != key:
                self._check_key = key; self.check_toggle.setChecked(False)
            self.check_toggle.show(); self.check_details.setVisible(self.check_toggle.isChecked())
            self.check_panel.show()
            for widget in (self.check_panel, self.notice):
                widget.style().unpolish(widget); widget.style().polish(widget)
            self._fit_check_details()
            return
        result = preview_checks(self._view, phase=self._check_phase, parameter_mode=self.mode.currentData(),
            message=self._check_message, runtime_reason=self._runtime_reason if not self._writable else self._date_message)
        # Retain existing blocking explanations, including the no-empty-task rule.
        message = resume_reason(self._view) if self._view and self._check_phase == "complete" else ""
        self.notice.setText((self._runtime_reason if not self._writable else "") or self._date_message or message or result.title)
        self.notice.setVisible(bool(self.notice.text()))
        self.check_panel.setProperty("tone", result.tone)
        for index, chip in enumerate(self.check_chips):
            text, tone = result.chips[index] if index < len(result.chips) else ("", "muted")
            chip.setText(text); chip.setProperty("tone", tone); chip.setVisible(bool(text))
            chip.style().unpolish(chip); chip.style().polish(chip)
        details = "\n".join(f"{name}：{text}" for name, text in result.rows)
        if self.check_details.toPlainText() != details:
            self.check_details.setPlainText(details)
        self.check_toggle.setVisible(bool(result.rows))
        key = (self.selection.selected_id, self.selection.request, self._check_phase)
        if key != self._check_key:
            self._check_key = key
            self.check_toggle.setChecked(result.expand)
        self.check_details.setVisible(bool(result.rows) and self.check_toggle.isChecked())
        self.check_panel.setVisible(bool(self.notice.text() or result.chips))
        self.check_panel.style().unpolish(self.check_panel); self.check_panel.style().polish(self.check_panel)
        self.notice.style().unpolish(self.notice); self.notice.style().polish(self.notice)
        if self._view is None:
            if self._check_phase in ("checking", "listing"):
                self.empty_title.setText("正在核对所选快照" if self._check_phase == "checking" else "正在读取快照列表")
                self.empty_hint.setText("等待本次完整结果，确认续跑保持禁用；不会沿用旧预览的通过标记。")
            elif self._check_phase == "error":
                self.empty_title.setText("暂时不能展示续跑范围")
                self.empty_hint.setText("本次核对未完成，原记录保留。请重新核对当前选中的快照。" if self.selection.selected_id
                                        else "本次读取未完成，原记录保留。可刷新列表后重新选择。")
            else:
                self.empty_title.setText("选择要继续的那次任务")
                self.empty_hint.setText("请从左侧明确选择一份快照。\n核对保存时间和完整ID后再确认，不会自动选择最新记录。")
            self.empty_steps.setVisible(self._check_phase == "idle")
        self._fit_check_details()

    def _fit_check_details(self):
        width = max(80, self.check_details.width() - 24)
        text = self.check_details.toPlainText()
        bounds = self.check_details.fontMetrics().boundingRect(QRect(0, 0, width, 10000), int(Qt.TextFlag.TextWordWrap), text)
        height = min(132, max(40, bounds.height() + 18))
        if self.check_details.minimumHeight() != height or self.check_details.maximumHeight() != height:
            self.check_details.setFixedHeight(height)

    @staticmethod
    def manual_review_checked(view):
        return bool(view and any(e.kind == "MANUAL_REVIEW" and e.run_id == view.snapshot.source_run_id and
            e.template_id == view.plan.position.current_template_id and e.status == "CHECKED" for e in view.events))

    @staticmethod
    def apply_review_emphasis(label, state, palette):
        dark = palette.surface.upper() != "#FFFFFF"
        if state == "checked":
            foreground = PageColors.SUCCESS_DARK_TEXT if dark else PageColors.SUCCESS_TEXT
        elif state == "pending":
            foreground = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        else:
            state = "unknown"
            foreground = palette.text_secondary
        label.setProperty("manualReviewState", state)
        label.setText({"pending": "待登记", "checked": "已登记", "unknown": "待核对"}[state])
        label.setTextFormat(Qt.TextFormat.PlainText)
        size, weight = (12, 400) if state == "unknown" else (20, 600)
        label.setStyleSheet(f"QLabel {{color:{foreground};background:transparent;font-size:{size}px;"
                           f"font-weight:{weight};border:none;padding:0;margin:0;}}")
        label.ensurePolished()

    @staticmethod
    def apply_queue_review_style(label, state, palette):
        if not hasattr(label, "_compact_review_row"):
            parent = label.parentWidget()
            layout = parent.layout() if parent is not None else None
            index = layout.indexOf(label) if layout is not None else -1
            row = QWidget(parent); row.setObjectName("queueReviewSummary")
            row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            row.setStyleSheet("QWidget#queueReviewSummary {background:transparent;border:none;padding:0;margin:0;}")
            contents = QHBoxLayout(row); contents.setContentsMargins(0, 0, 0, 0); contents.setSpacing(6)
            caption = QLabel("人工复核：", row)
            status = QLabel("", row); status.setObjectName("queueReviewStatus")
            for widget in (caption, status):
                widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
                widget.setWordWrap(False)
            if index >= 0:
                layout.removeWidget(label)
            contents.addWidget(caption, 0, Qt.AlignmentFlag.AlignBaseline)
            contents.addWidget(status, 0, Qt.AlignmentFlag.AlignBaseline)
            contents.addWidget(label, 1, Qt.AlignmentFlag.AlignBaseline)
            if index >= 0:
                layout.insertWidget(index, row)
            label._compact_review_row, label._compact_review_caption, label._compact_review_status = row, caption, status
            if parent is not None and parent.isVisible():
                row.show()
        state = state if state in ("pending", "checked") else "unknown"
        label.setProperty("manualReviewState", state)
        plain_style = (f"QLabel {{color:{palette.text_secondary};background:transparent;font-size:12px;"
                       "font-weight:400;border:none;padding:0;margin:0;}")
        label.setStyleSheet(plain_style); label.setTextFormat(Qt.TextFormat.PlainText)
        label._compact_review_caption.setStyleSheet(plain_style)
        label.ensurePolished(); label._compact_review_caption.ensurePolished()
        label.setText("所选快照人工复核状态待核对。" if state == "unknown" else "· " + (label.property("manualReviewPosition") or ""))
        InterruptedQueueResumeDialog.apply_review_emphasis(label._compact_review_status, state, palette)

    def _update_actions(self, *_args):
        self._render_checks()
        view = self._view
        blocked = self._blocked_record is not None
        self.selected_name.setVisible(view is not None or self._editor_pending or blocked)
        self.identity.setVisible(view is not None or self._editor_pending or blocked)
        self.tabs.setVisible(view is not None or self._date_editor_recovery or self._editor_pending)
        self.empty_state.setVisible(view is None and not self._date_editor_recovery and not self._editor_pending and not blocked)
        self.blocked_scroll.setVisible(blocked)
        self.blocked_footer.setVisible(blocked)
        self.notice.setVisible(bool(self.notice.text()))
        allowed = bool(view and not resume_reason(view) and self._writable and not self._busy and not self._date_dirty)
        self.confirm_button.setText("确认续跑其余账号" if view and view.plan.pending else "确认续跑")
        self.confirm_button.setEnabled(allowed and self.tabs.currentIndex() == 0 and (not view.plan.pending or self.accept_pending.isChecked()))
        self.confirm_button.setToolTip(self._runtime_reason if not self._writable else "")
        self.recheck_button.setEnabled(bool(self.selection.selected_id) and not self._busy)
        checked = self.manual_review_checked(view)
        self.review_button.setEnabled(bool(view and view.plan.position.current_template_id and self._writable and not self._busy and not self._date_dirty and not checked))

    def _confirm(self):
        if self.confirm_button.isEnabled():
            view, accepted = self._view, self.accept_pending.isChecked()
            self.set_busy(True)
            self.resume_requested.emit(view, accepted)

    def _review(self):
        if self.review_button.isEnabled():
            view = self._view
            self.set_busy(True)
            self.review_requested.emit(view.snapshot.snapshot_id, view.snapshot.source_run_id,
                                       view.plan.position.current_template_id, view.revision)

    def reject(self):
        if not self._busy:
            self.selection.select(None)
            self._view = None
            super().reject()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def _fit(self):
        self.resize(min(1280, max(1, self._owner.width() - 48)), min(840, max(1, self._owner.height() - 80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))
        self._shade.setGeometry(self._owner.rect())

    def eventFilter(self, watched, event):
        if hasattr(self, "date_help_popup") and watched is self.date_help_popup and event.type() == QEvent.Type.Leave:
            QTimer.singleShot(250, self._hide_date_help_unless_hovered)
        if hasattr(self, "date_toggle") and watched in (self.date_toggle, self.date_help):
            if event.type() in (QEvent.Type.ToolTip, QEvent.Type.FocusIn):
                self._show_date_help()
                if event.type() == QEvent.Type.ToolTip:
                    return True
            elif event.type() == QEvent.Type.Leave:
                QTimer.singleShot(250, self._hide_date_help_unless_hovered)
            elif event.type() == QEvent.Type.FocusOut:
                QTimer.singleShot(250, self._hide_date_help_unless_hovered)
            elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.date_help_popup.hide()
                return True
        if watched is self.check_details and event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.FontChange):
            self._fit_check_details()
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit()
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.date_help_popup.isVisible():
            self.date_help_popup.hide(); event.accept(); return
        super().keyPressEvent(event)

    def showEvent(self, event):
        self._fit()
        self._shade.show()
        self._shade.raise_()
        super().showEvent(event)
        self.no_button.setFocus()

    def hideEvent(self, event):
        self.date_help_popup.hide()
        self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args):
        p = self._theme.palette if self._theme else LIGHT_THEME
        dark = p.surface.upper() != "#FFFFFF"
        warning_bg = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
        warning_fg = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
        info_bg = PageColors.INFORMATION_BACKGROUND_DARK if dark else PageColors.INFORMATION_BACKGROUND_LIGHT
        danger_fg, danger_bg = ("#FF7182", "#381B23") if dark else (p.danger_fg, "#FFF1F2")
        self.setStyleSheet(f'''
QDialog#interruptedQueueResume {{background:transparent;color:{p.text_primary};}}
QDialog#interruptedQueueResume QFrame#interruptedQueuePanel {{background:{p.surface};border:1px solid {p.border_strong};border-radius:12px;}}
QDialog#interruptedQueueResume QWidget {{font-family:"Microsoft YaHei UI";font-size:14px;color:{p.text_primary};}}
QDialog#interruptedQueueResume QLabel {{background:transparent;}}
QDialog#interruptedQueueResume QLabel#resumeTitle {{font-size:20px;font-weight:700;padding:12px;}}
QDialog#interruptedQueueResume QLabel#resumeNotice,QDialog#interruptedQueueResume QLabel#resumePosition {{color:{warning_fg};background:{warning_bg};padding:10px;border-radius:8px;}}
QDialog#interruptedQueueResume QLabel#resumeHint,QDialog#interruptedQueueResume QLabel#resumeSubtitle {{color:{p.text_secondary};}}
QDialog#interruptedQueueResume QPushButton {{min-height:36px;padding:0 12px;border:1px solid {p.border_strong};border-radius:8px;background:{p.surface};}}
QDialog#interruptedQueueResume QPushButton:focus,QDialog#interruptedQueueResume QLineEdit:focus {{border:2px solid {p.primary};}}
QDialog#interruptedQueueResume QPushButton[legacyRole="primary"] {{background:{p.primary_solid};color:#FFFFFF;border-color:{p.primary_solid};}}
QDialog#interruptedQueueResume QPushButton:disabled {{color:{p.text_muted};background:{p.surface_alt};border-color:{p.border};}}
QDialog#interruptedQueueResume QLineEdit,QDialog#interruptedQueueResume QComboBox {{min-height:36px;padding:0 8px;background:{p.surface};border:1px solid {p.border_strong};border-radius:8px;}}
QDialog#interruptedQueueResume QListWidget,QDialog#interruptedQueueResume QTreeWidget,QDialog#interruptedQueueResume QPlainTextEdit {{background:{p.surface};border:1px solid {p.border};border-radius:8px;}}
QDialog#interruptedQueueResume QListWidget::item {{padding:12px;border-bottom:1px solid {p.border};}}
QDialog#interruptedQueueResume QListWidget::item:selected {{background:{info_bg};color:{p.text_primary};}}
QDialog#interruptedQueueResume QHeaderView::section {{background:{p.surface_alt};color:{p.text_secondary};padding:6px;border:1px solid {p.border};}}
QDialog#interruptedQueueResume QScrollArea,QDialog#interruptedQueueResume QScrollArea>QWidget>QWidget {{background:{p.surface};border:none;}}
QDialog#interruptedQueueResume QTabWidget::pane {{background:{p.surface};border:1px solid {p.border};}}
QDialog#interruptedQueueResume QFrame#resumeHistoryPage {{background:{p.surface};border:none;}}
QDialog#interruptedQueueResume QTabBar::tab {{background:{p.surface_alt};padding:10px 16px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QTabBar::tab:selected {{background:{info_bg};color:{p.text_primary};}}
''')
        self.setStyleSheet(self.styleSheet() + f'''
QDialog#interruptedQueueResume QComboBox {{padding-right:30px;}}
QDialog#interruptedQueueResume QComboBox::drop-down {{width:28px;border:none;background:transparent;}}
QDialog#interruptedQueueResume QComboBox::down-arrow {{image:none;width:0px;height:0px;}}
QDialog#interruptedQueueResume QComboBox:focus {{border-color:{p.primary};}}
QDialog#interruptedQueueResume QComboBox:disabled {{color:{p.text_muted};background:{p.surface_alt};}}
QDialog#interruptedQueueResume QComboBox QAbstractItemView {{background:{p.surface};color:{p.text_primary};border:1px solid {p.border_strong};selection-background-color:{info_bg};selection-color:{p.text_primary};outline:0;}}
QDialog#interruptedQueueResume QScrollBar:vertical {{width:11px;margin:2px;background:transparent;}}
QDialog#interruptedQueueResume QScrollBar:horizontal {{height:11px;margin:2px;background:transparent;}}
QDialog#interruptedQueueResume QScrollBar::handle:vertical {{min-height:32px;border-radius:4px;background:{p.border_strong};}}
QDialog#interruptedQueueResume QScrollBar::handle:horizontal {{min-width:32px;border-radius:4px;background:{p.border_strong};}}
QDialog#interruptedQueueResume QScrollBar::handle:hover {{background:{p.text_muted};}}
QDialog#interruptedQueueResume QScrollBar::add-line:vertical,QDialog#interruptedQueueResume QScrollBar::sub-line:vertical {{height:0px;border:none;background:transparent;}}
QDialog#interruptedQueueResume QScrollBar::add-line:horizontal,QDialog#interruptedQueueResume QScrollBar::sub-line:horizontal {{width:0px;border:none;background:transparent;}}
QDialog#interruptedQueueResume QScrollBar::add-page,QDialog#interruptedQueueResume QScrollBar::sub-page {{background:transparent;}}
QDialog#interruptedQueueResume QScrollBar::up-arrow,QDialog#interruptedQueueResume QScrollBar::down-arrow,QDialog#interruptedQueueResume QScrollBar::left-arrow,QDialog#interruptedQueueResume QScrollBar::right-arrow {{width:0px;height:0px;background:transparent;}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel {{background:{p.surface_alt};border:1px solid {p.border};border-radius:8px;}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel[tone="warning"] {{background:{warning_bg};border-color:{p.border_strong};}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel[tone="danger"] {{background:{danger_bg};border-color:{danger_fg};}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel QLabel#resumeNotice {{background:transparent;color:{p.text_primary};padding:0;border:none;font-size:13px;font-weight:600;}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel[tone="warning"] QLabel#resumeNotice {{color:{warning_fg};}}
QDialog#interruptedQueueResume QFrame#resumeCheckPanel[tone="danger"] QLabel#resumeNotice {{color:{danger_fg};}}
QDialog#interruptedQueueResume QLabel#resumeCheckChip {{background:transparent;color:{p.text_secondary};font-size:12px;padding:1px 0;}}
QDialog#interruptedQueueResume QLabel#resumeCheckChip[tone="info"] {{color:{p.primary_on_selected};}}
QDialog#interruptedQueueResume QLabel#resumeCheckChip[tone="warning"] {{color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeCheckChip[tone="danger"] {{color:{danger_fg};}}
QDialog#interruptedQueueResume QPlainTextEdit#resumeCheckDetails {{background:transparent;color:{p.text_secondary};font-size:12px;padding:6px 0 0;border:none;}}
QDialog#interruptedQueueResume QLabel#resumeTitle {{font-size:21px;padding:4px 0;}}
QDialog#interruptedQueueResume QLabel#resumeTitleMark,QDialog#interruptedQueueResume QLabel#resumeEmptyMark {{background:{info_bg};border:1px solid {p.border};border-radius:11px;}}
QDialog#interruptedQueueResume QLabel#resumeSelectedName {{font-size:15px;font-weight:600;}}
QDialog#interruptedQueueResume QLabel#resumeIdentity,QDialog#interruptedQueueResume QLabel#resumeHint,QDialog#interruptedQueueResume QLabel#resumeSubtitle {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QLabel#resumeEmptyTitle {{font-size:21px;font-weight:600;}}
QDialog#interruptedQueueResume QFrame#resumeHero {{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {info_bg},stop:1 {p.surface});border:1px solid {p.border};border-left:4px solid {p.primary_on_selected};border-radius:9px;}}
QDialog#interruptedQueueResume QFrame#resumeHero[tone="warning"] {{background:{warning_bg};border-left-color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeHeadline {{font-size:25px;font-weight:600;}}
QDialog#interruptedQueueResume QLabel#resumePosition {{font-size:12px;font-weight:400;color:{p.text_secondary};background:transparent;padding:0;border:none;}}
QDialog#interruptedQueueResume QFrame#resumeMetric {{background:{p.surface_alt};border:1px solid {p.border};border-radius:8px;}}
QDialog#interruptedQueueResume QFrame#resumeMetric[tone="warning"] {{background:{warning_bg};border-color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeMetricTitle {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QLabel#resumeMetricValue {{font-size:30px;font-weight:600;color:{p.primary_on_selected};}}
QDialog#interruptedQueueResume QLabel#resumeMetricMark {{background:{p.surface};border-radius:6px;}}
QDialog#interruptedQueueResume QFrame#resumeMetric[tone="warning"] QLabel#resumeMetricValue {{color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeSectionTitle {{font-size:14px;font-weight:600;}}
QDialog#interruptedQueueResume QFrame#resumeResultPanel {{background:{info_bg};border:1px solid {p.border_strong};border-radius:9px;}}
QDialog#interruptedQueueResume QLabel#resumeResultTitle {{font-size:14px;font-weight:600;}}
QDialog#interruptedQueueResume QLabel#resumeResultRule {{font-size:13px;}}
QDialog#interruptedQueueResume QLabel#resumeResultMasterRule,QDialog#interruptedQueueResume QLabel#resumeResultCaption {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QTreeWidget#resumeResultTable {{background:{p.surface};border:1px solid {p.border};border-radius:7px;}}
QDialog#interruptedQueueResume QLabel#resumeHistoryTitle {{font-size:23px;font-weight:600;}}
QDialog#interruptedQueueResume QLabel#resumeHistoryCurrent {{background:{warning_bg};color:{warning_fg};font-size:12px;padding:10px;border-radius:8px;}}
QDialog#interruptedQueueResume QFrame#resumeHistoryEvent {{background:{p.surface_alt};border:1px solid {p.border};border-left:3px solid {p.primary_on_selected};border-radius:8px;}}
QDialog#interruptedQueueResume QTreeWidget {{alternate-background-color:{p.surface_alt};}}
QDialog#interruptedQueueResume QTreeWidget QLineEdit[readOnly="true"] {{background:transparent;border:1px solid transparent;}}
QDialog#interruptedQueueResume QTreeWidget QLineEdit[readOnly="true"]:focus {{border:2px solid {p.primary_on_selected};}}
QDialog#interruptedQueueResume QTreeWidget QLineEdit[parameterChanged="true"] {{color:{warning_fg};background:{warning_bg};border:1px solid {warning_fg};font-weight:600;}}
QDialog#interruptedQueueResume QTreeWidget QLineEdit[parameterChanged="true"]:focus {{border:2px solid {p.primary_on_selected};}}
QDialog#interruptedQueueResume QLabel#resumeParameterChangeLegend {{font-size:12px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QLabel#resumeParameterChangeLegend[parameterChanged="true"] {{color:{warning_fg};}}
QDialog#interruptedQueueResume QListWidget {{background:{p.surface_alt};padding:3px;}}
QDialog#interruptedQueueResume QToolButton {{background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px 9px;color:{p.text_secondary};font-size:12px;}}
QDialog#interruptedQueueResume QToolButton:focus {{border:2px solid {p.primary_on_selected};}}
QDialog#interruptedQueueResume QPushButton:hover {{background:{p.surface_hover};}}
QDialog#interruptedQueueResume QPushButton[legacyRole="primary"]:hover {{background:{p.primary_solid_hover};}}
QDialog#interruptedQueueResume QFrame#resumeBlockedCard {{background:{p.surface};border:1px solid {p.border};border-radius:12px;}}
QDialog#interruptedQueueResume QLabel#resumeBlockedMark {{background:{warning_bg};border:1px solid {p.border_strong};border-radius:12px;}}
QDialog#interruptedQueueResume QLabel#resumeBlockedTitle {{font-size:22px;font-weight:600;}}
QDialog#interruptedQueueResume QLabel#resumeBlockedDescription {{font-size:14px;color:{p.text_secondary};}}
QDialog#interruptedQueueResume QFrame#resumeBlockedProtection {{background:{p.surface_alt};border-top:1px solid {p.border};border-bottom-left-radius:12px;border-bottom-right-radius:12px;}}
QDialog#interruptedQueueResume QLabel#resumeBlockedStatus {{font-size:13px;font-weight:600;color:{warning_fg};}}
QDialog#interruptedQueueResume QLabel#resumeBlockedNext {{font-size:13px;color:{p.text_secondary};}}
''')
        self._mode_chevron.foreground, self._mode_chevron.muted = p.text_secondary, p.text_muted
        self._mode_chevron.update()
        self._apply_date_theme(p, warning_fg, warning_bg, info_bg)
        self._apply_result_theme()
        self.title_mark.setPixmap(vector_icon("refresh", color=p.primary_on_selected, size=23).pixmap(23, 23))
        self.empty_mark.setPixmap(vector_icon("refresh", color=p.primary_on_selected, size=32).pixmap(32, 32))
        self.blocked_mark.setPixmap(vector_icon("warning", color=warning_fg, size=26).pixmap(26, 26))
        self._apply_metric_icons()
        self.snapshots.viewport().update()
        self.apply_review_emphasis(self.review_status, self.review_status.property("manualReviewState"), p)

    def _apply_metric_icons(self):
        p = self._theme.palette if self._theme else LIGHT_THEME
        pending = bool(self._view and self._view.plan.pending)
        warning = PageColors.WARNING_DARK_TEXT if p.surface.upper() != "#FFFFFF" else PageColors.WARNING_TEXT
        for label, name, color in zip(self.metric_marks, ("play", "warning" if pending else "clipboard", "folder"),
                                      (p.primary_on_selected, warning if pending else p.text_muted, p.text_muted)):
            label.setPixmap(vector_icon(name, color=color, size=16).pixmap(16, 16))
