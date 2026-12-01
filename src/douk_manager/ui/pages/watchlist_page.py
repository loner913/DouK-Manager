"""Watchlist v1 layout. Original widgets, model, handlers and persistent data are retained."""
from __future__ import annotations

from ..theme.tokens import PageColors
from ..widgets.buttons import declare_button_role
import weakref
from html import escape
from math import ceil

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QScrollArea, QSizePolicy,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QToolButton, QToolTip, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from ...startup import StartupState
from ..theme.tokens import LIGHT_THEME
from .watchlist_presentation import project_watchlist
from ..table_sorting import TableSelectionDelegate


def bind_watchlist_owner(page, owner):
    page._watchlist_owner = weakref.ref(owner)
    page.setProperty("watchlistPage", True)


def _label(text="", role="body", *, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("watchlistText", role)
    widget.setWordWrap(wrap)
    widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    return widget


def _row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
        widget.show()
    return layout


def _frame(name, parent, *, card=False, margins=(18, 16, 18, 16), spacing=12):
    frame = QFrame(parent)
    frame.setObjectName(name)
    frame.setProperty("watchlistFrame", True)
    if card:
        frame.setProperty("legacySectionCard", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


def _line(parent, *, vertical=False):
    line = QFrame(parent)
    line.setProperty("watchlistLine", True)
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


def _property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        # Ancestor-property selectors also affect the callout's title/marker.
        # Qt retains their old palette unless these existing labels re-polish.
        if isinstance(widget, QFrame):
            for label in widget.findChildren(QLabel):
                label.style().unpolish(label)
                label.style().polish(label)
                label.update()
        # A role re-polish must preserve the density controller's outer height.
        if widget.property("density") in ("dense", "comfortable"):
            widget.setFixedHeight(32 if widget.property("density") == "dense" else 40)
        widget.update()


def _single_line_name(text):
    return " ".join(text.splitlines()).replace("\t", " ")


def _plain_tooltip(text):
    # A name/note beginning with '<' must remain literal user text.
    return "<qt>" + escape(text).replace("\n", "<br>") + "</qt>"


def _name_widths(available, target):
    # Keep the original identity/status columns even at the narrow boundary.
    available = max(1227, available)
    name = min(available - 1027, target)
    extra = available - 1027 - name
    captured, douyin = extra * 35 // 100, extra * 40 // 100
    return (80, name, 180 + captured, 190 + douyin, 130, 132,
            160 + extra - captured - douyin, 65, 90)


class _NameSummary(QLabel):
    """Keep the existing single-line action title from expanding the page."""

    def __init__(self):
        super().__init__()
        self._full_text = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("watchlistText", "bodyStrong")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setText("尚未选中观察记录")

    def setText(self, text):
        self._full_text = text
        self.setToolTip(_plain_tooltip(text))
        self.setAccessibleName(text)
        self._elide()

    def _elide(self):
        if hasattr(self, "_full_text"):
            text = self.fontMetrics().elidedText(_single_line_name(self._full_text),
                Qt.TextElideMode.ElideRight, max(0, self.contentsRect().width()))
            super().setText(text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(_single_line_name(getattr(self, "_full_text", ""))),
                     super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._elide()


class WatchlistBadgeDelegate(TableSelectionDelegate):
    """Paint four columns without per-row widgets or changing the source model."""

    def __init__(self, owner, parent):
        super().__init__(parent)
        self._owner = weakref.ref(owner)

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), 48)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == 1:
            option.features &= ~QStyleOptionViewItem.ViewItemFeature.WrapText
            option.textElideMode = Qt.TextElideMode.ElideRight
            option.text = _single_line_name(option.text)

    def helpEvent(self, event, view, option, index):
        if event.type() == QEvent.Type.ToolTip and index.isValid() and index.column() == 1:
            name = str(index.data(Qt.ItemDataRole.DisplayRole) or "（未命名）")
            note = str(index.data(Qt.ItemDataRole.ToolTipRole) or "无备注")
            QToolTip.showText(event.globalPos(), _plain_tooltip(f"名称：{name}\n\n原备注：{note}"),
                              view.viewport(), option.rect)
            return True
        return super().helpEvent(event, view, option, index)

    def paint(self, painter, option, index):
        if index.column() not in (0, 4, 5, 8):
            return super().paint(painter, option, index)
        opt = self.selection_option(option, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        owner = self._owner()
        theme = getattr(owner, "_modern_theme", None)
        palette = theme.palette if theme is not None else LIGHT_THEME
        light = palette.surface.upper() == PageColors.LIGHT_SURFACE
        blue, success = palette.primary_on_selected, (palette.success_fg if light else PageColors.SUCCESS_DARK_TEXT)
        warning = palette.warning_fg if light else PageColors.WARNING_DARK_TEXT
        fg, bg, border = palette.text_secondary, palette.surface_alt, palette.border_strong
        if index.column() == 0:
            pass
        elif index.column() == 8 and text != "—":
            fg, bg, border = blue, (PageColors.INFORMATION_BACKGROUND_LIGHT if light else PageColors.INFORMATION_BACKGROUND_DARK), ""
        elif index.column() == 4:
            if text == "观察中":
                fg, bg = blue, (PageColors.INFORMATION_BACKGROUND_LIGHT if light else PageColors.INFORMATION_BACKGROUND_DARK)
            elif text == "已转正":
                fg, bg = success, (PageColors.SUCCESS_BACKGROUND_LIGHT if light else PageColors.SUCCESS_BACKGROUND_DARK)
            elif text == "转正待恢复":
                fg, bg = warning, (PageColors.WARNING_BACKGROUND_LIGHT if light else PageColors.WARNING_BACKGROUND_DARK)
            border = ""
        else:
            border = ""
        rect = QRectF(option.rect)
        font = QFont(option.font)
        font.setPixelSize(12)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(font)
        if index.column() == 5 and " · " in text:
            text, date = text.split(" · ", 1)
            if text in ("已到期", "已超期", "待补时间", "时间无效"):
                fg, bg = warning, (PageColors.WARNING_BACKGROUND_LIGHT if light else PageColors.WARNING_BACKGROUND_DARK)
            top = QRectF(rect.x(), rect.y() + 2, rect.width(), 23)
            self._badge(painter, top, text, fg, bg, border)
            painter.setPen(QColor(palette.text_secondary))
            painter.drawText(QRectF(rect.x() + 3, rect.y() + 25, rect.width() - 6, 20), Qt.AlignmentFlag.AlignCenter, date)
        else:
            self._badge(painter, rect, text, fg, bg, border)
        painter.restore()

    @staticmethod
    def _badge(painter, rect, text, fg, bg, border):
        width = min(rect.width() - 8, painter.fontMetrics().horizontalAdvance(text) + 16)
        box = QRectF(rect.center().x() - width / 2, rect.center().y() - 12, width, 24)
        painter.setBrush(QColor(bg))
        painter.setPen(QColor(border) if border else Qt.PenStyle.NoPen)
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(QColor(fg))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class WatchlistPagePresenter(QObject):
    def __init__(self, page, root, items, owner):
        super().__init__(page)
        self.page = page
        self._owner = weakref.ref(owner)
        self._syncing = False
        self._name_layout_busy = False
        self._name_cache_key = None
        self._name_target = 200
        self._sizing_output = False
        self._history_signature = None
        self._retained_items = list(items)
        self._retained_layouts = []
        for item in items:
            if item.layout() is not None:
                self._drain(item.layout())
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)
        intro = items[0].widget()
        if intro is not None:
            intro.setProperty("legacyBanner", True)
            intro.setProperty("legacyBannerKind", "info")
            root.addWidget(intro)
            intro.hide()
        self.filters, filters = _frame("modernWatchlistFilters", page, card=True)
        owner.watchlist_state_filter.setFixedWidth(156)
        owner.watchlist_due_filter.setFixedWidth(156)
        filter_row = _row(_label("状态", "secondary"), owner.watchlist_state_filter,
                          _label("复查", "secondary"), owner.watchlist_due_filter,
                          owner.watchlist_search_edit, owner.watchlist_refresh_button,
                          owner.watchlist_restore_order)
        filter_row.setStretch(4, 1)
        filters.addLayout(filter_row)
        owner.watchlist_reminder_label.setProperty("watchlistText", "secondary")
        filters.addWidget(owner.watchlist_reminder_label)
        owner.watchlist_reminder_label.show()
        root.addWidget(self.filters)

        self.body_scroll = QScrollArea(page)
        self.body_scroll.setObjectName("modernWatchlistBodyScroll")
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll.viewport().setObjectName("modernWatchlistBodyViewport")
        self.body_canvas = QWidget()
        self.body_canvas.setObjectName("modernWatchlistBodyCanvas")
        self.body_scroll.setWidget(self.body_canvas)
        body = QHBoxLayout(self.body_canvas)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)
        body.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        root.addWidget(self.body_scroll, 1)
        self.records, records = _frame("modernWatchlistRecords", self.body_canvas, card=True, margins=(0, 0, 0, 0), spacing=0)
        self.records.setMinimumWidth(1240)
        body.addWidget(self.records, 1)
        heading = _row(_label("观察记录", "title"))
        heading.setContentsMargins(20, 16, 20, 14)
        self.count = _label("", "secondary")
        heading.addWidget(self.count)
        heading.addStretch()
        heading.addWidget(_label("单击选择一条记录 · W 编号保持不变", "caption"))
        records.addLayout(heading)
        table = owner.watchlist_table
        table.setProperty("watchlistTable", True)
        table.setMinimumHeight(90)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        table.verticalHeader().setDefaultSectionSize(48)
        table.verticalHeader().setMinimumSectionSize(48)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        table.horizontalHeader().setStretchLastSection(False)
        from PySide6.QtWidgets import QHeaderView
        for column, width in enumerate((80, 200, 180, 190, 130, 132, 160, 65, 90)):
            table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        self.delegate = WatchlistBadgeDelegate(owner, table)
        table.setItemDelegate(self.delegate)
        records.addWidget(table, 1)
        table.show()
        self.actions = QFrame(self.records)
        self.actions.setObjectName("modernWatchlistActions")
        actions = QVBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(0)
        self.action_identity = QWidget(self.actions)
        self.action_identity.setObjectName("modernWatchlistActionIdentity")
        identity = QHBoxLayout(self.action_identity)
        identity.setContentsMargins(18, 8, 18, 8)
        identity.setSpacing(10)
        self.selection = _NameSummary()
        self.selection.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        identity.addWidget(self.selection, 0, Qt.AlignmentFlag.AlignVCenter)
        self.record_state = _label("", "caption")
        self.record_state.setObjectName("modernWatchlistRecordState")
        identity.addWidget(self.record_state, 0, Qt.AlignmentFlag.AlignVCenter)
        identity.addStretch(1)
        for name in ("open", "review", "preview", "confirm", "retry", "archive", "restore", "delete"):
            button = getattr(owner, f"watchlist_{name}_button")
            _property(button, "watchlistAction", True)
            if name == "delete":
                _property(button, "legacyRole", "danger")
            button.show()
        utilities = _row(owner.watchlist_open_button, owner.watchlist_review_button)
        utilities.setContentsMargins(0, 0, 0, 0)
        utilities.setSpacing(8)
        identity.addLayout(utilities)
        actions.addWidget(self.action_identity)
        self.operation_row = QWidget(self.actions)
        groups = QHBoxLayout(self.operation_row)
        groups.setContentsMargins(18, 8, 18, 0)
        groups.setSpacing(18)
        for group_index, (label, names) in enumerate((("转正", ("preview", "confirm", "retry")),
                ("归档 / 恢复", ("archive", "restore")), ("永久删除", ("delete",)))):
            if group_index:
                divider = _line(self.operation_row, vertical=True)
                divider.setFixedHeight(24)
                groups.addWidget(divider)
            group = QWidget(self.operation_row)
            group.setAccessibleName(label)
            group.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            buttons = QHBoxLayout(group)
            buttons.setContentsMargins(0, 0, 0, 0)
            buttons.setSpacing(8)
            for name in names:
                buttons.addWidget(getattr(owner, f"watchlist_{name}_button"))
            groups.addWidget(group)
        groups.addStretch(1)
        actions.addWidget(self.operation_row)
        self.gate_reason = _label("", "caption", wrap=True)
        self.gate_reason.setObjectName("modernWatchlistActionHint")
        self.gate_reason.setContentsMargins(18, 6, 18, 10)
        actions.addWidget(self.gate_reason)
        records.addWidget(self.actions)

        self.guide, guide = _frame("modernWatchlistGuide", self.body_canvas, card=True, margins=(0, 0, 0, 0), spacing=0)
        self.guide.setFixedWidth(760)
        body.addWidget(self.guide)
        header = QWidget(self.guide)
        header.setObjectName("modernWatchlistGuideHeader")
        guide_header = QVBoxLayout(header)
        guide_header.setContentsMargins(22, 18, 22, 14)
        line = _row(_label("转正向导", "title"))
        line.addStretch()
        line.addWidget(_label("预检与最终结果分开显示", "caption"))
        guide_header.addLayout(line)
        self.guide_record = _label("", "bodyStrong", wrap=True)
        guide_header.addWidget(self.guide_record)
        guide.addWidget(header)
        self.guide_scroll = QScrollArea(self.guide)
        self.guide_scroll.setObjectName("modernWatchlistGuideScroll")
        self.guide_scroll.viewport().setObjectName("modernWatchlistGuideViewport")
        self.guide_scroll.setWidgetResizable(True)
        self.guide_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.guide_content = QWidget()
        self.guide_content.setObjectName("modernWatchlistGuideContent")
        self.guide_scroll.setWidget(self.guide_content)
        content = QVBoxLayout(self.guide_content)
        content.setContentsMargins(22, 18, 22, 22)
        content.setSpacing(16)
        guide.addWidget(self.guide_scroll, 1)
        step_row = QHBoxLayout()
        step_row.setSpacing(10)
        self.steps = []
        self.step_marks = []
        for index, name in enumerate(("预检", "确认边界", "结果证据"), 1):
            group = QHBoxLayout()
            group.setSpacing(8)
            mark = _label(str(index), "stepIndex")
            mark.setFixedSize(26, 26)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label = _label(name, "step")
            self.steps.append(label)
            self.step_marks.append(mark)
            group.addWidget(mark)
            group.addWidget(label)
            group.addStretch()
            step_row.addLayout(group, 1)
            if index < 3:
                connector = _line(self.guide_content)
                connector.setFixedWidth(22)
                step_row.addWidget(connector)
        content.addLayout(step_row)
        self.callout, callout = _frame("modernWatchlistCallout", self.guide_content, margins=(16, 14, 16, 14), spacing=7)
        self.flow_title = _label("", "bodyStrong", wrap=True)
        self.flow_message = _label("", "secondary", wrap=True)
        callout_row = QHBoxLayout()
        callout_row.setSpacing(12)
        mark = _label("i", "calloutMark")
        mark.setFixedSize(24, 24)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        callout_row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        callout_body = QVBoxLayout()
        callout_body.setSpacing(7)
        callout_body.addWidget(self.flow_title)
        callout_body.addWidget(self.flow_message)
        callout_row.addLayout(callout_body, 1)
        callout.addLayout(callout_row)
        content.addWidget(self.callout)
        self.promotion = QWidget(self.guide_content)
        promotion = QVBoxLayout(self.promotion)
        promotion.setContentsMargins(0, 0, 0, 0)
        promotion.setSpacing(14)
        content.addWidget(self.promotion)
        self.precheck_tag = _label("", "caption")
        block, layout = self._block("身份与正式目标", promotion, tag=self.precheck_tag)
        facts = QGridLayout()
        facts.setHorizontalSpacing(14)
        facts.setVerticalSpacing(10)
        self.facts = []
        for i, title in enumerate(("采集昵称", "抖音号", "正式目标")):
            key = _label(title, "secondary")
            key.setFixedWidth(112)
            value = _label("", wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.facts.append(value)
            facts.addWidget(key, i, 0)
            facts.addWidget(value, i, 1)
        facts.setColumnStretch(1, 1)
        layout.addLayout(facts)
        block, layout = self._block("确认写入边界", promotion)
        self.boundary_title = _label("", "bodyStrong", wrap=True)
        self.boundary = _label("", "secondary", wrap=True)
        layout.addWidget(self.boundary_title)
        layout.addWidget(self.boundary)
        self.evidence_block, layout = self._block("结果证据", promotion)
        titles = QHBoxLayout()
        titles.setSpacing(14)
        for title, width in (("目标", 100), ("状态", 140), ("说明", None)):
            label = _label(title, "caption")
            if width is not None:
                label.setFixedWidth(width)
            titles.addWidget(label, 1 if width is None else 0)
        layout.addLayout(titles)
        self.evidence = []
        for i in range(3):
            layout.addWidget(_line(self.evidence_block))
            line = QHBoxLayout()
            line.setSpacing(14)
            target = _label("", "bodyStrong")
            target.setFixedWidth(100)
            status = _label("", "secondary", wrap=True)
            status.setFixedWidth(140)
            detail = _label("", "secondary", wrap=True)
            line.addWidget(target)
            line.addWidget(status)
            line.addWidget(detail, 1)
            layout.addLayout(line)
            self.evidence.append((target, status, detail))
        layout.addWidget(_line(self.evidence_block))
        layout.addWidget(_label("预检状态与最终执行结果分开；未确认的项目不会标为完成。", "caption", wrap=True))
        self.note_history = QWidget(self.guide_content)
        self.note_history.setObjectName("modernWatchlistNoteHistory")
        history = QVBoxLayout(self.note_history)
        history.setContentsMargins(0, 16, 0, 0)
        history.setSpacing(10)
        history.addWidget(_label("原观察备注", "bodyStrong"))
        self.note = _label("", "secondary", wrap=True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        history.addWidget(self.note)
        self.history_toggle = declare_button_role(QToolButton(), 'secondary')
        self.history_toggle.setObjectName("modernWatchlistHistoryToggle")
        self.history_toggle.setCheckable(True)
        self.history_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.history_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.history_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.history_toggle.setMinimumHeight(36)
        self.history_toggle.toggled.connect(self._toggle_history)
        history.addWidget(self.history_toggle)
        self.history = _label("", "secondary", wrap=True)
        self.history.setObjectName("modernWatchlistHistory")
        self.history.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.history.hide()
        history.addWidget(self.history)
        content.addWidget(self.note_history)
        content.addStretch()
        self.receipt, receipt = _frame("modernWatchlistReceipt", page, card=True, margins=(0, 0, 0, 0), spacing=0)
        self.receipt_header = QWidget(self.receipt)
        self.receipt_header.setObjectName("modernWatchlistReceiptHeader")
        receipt_heading = QVBoxLayout(self.receipt_header)
        receipt_heading.setContentsMargins(18, 12, 18, 12)
        self.receipt_title = _label("操作结果", "bodyStrong")
        receipt_heading.addWidget(self.receipt_title)
        receipt.addWidget(self.receipt_header)
        self.receipt_body = QFrame(self.receipt)
        self.receipt_body.setObjectName("modernWatchlistReceiptBody")
        receipt_body = QVBoxLayout(self.receipt_body)
        receipt_body.setContentsMargins(18, 12, 18, 12)
        receipt_body.setSpacing(0)
        receipt_body.addWidget(owner.watchlist_output)
        receipt.addWidget(self.receipt_body)
        owner.watchlist_output.setObjectName("modernWatchlistOutput")
        owner.watchlist_output.setPlaceholderText("尚无操作结果。刷新、预览或执行操作后，反馈会显示在这里。")
        root.addWidget(self.receipt)
        self._empty_tail_index = root.count()
        root.addStretch(0)
        page._watchlist_presenter = self
        owner._watchlist_page_presenter = self
        owner.watchlist_table.selectionModel().selectionChanged.connect(self.sync)
        owner.watchlist_model.modelReset.connect(self.sync)
        owner.watchlist_model.dataChanged.connect(self.sync)
        table.viewport().installEventFilter(self)
        self.body_canvas.installEventFilter(self)
        page.installEventFilter(self)
        owner.watchlist_output.viewport().installEventFilter(self)
        owner.watchlist_output.textChanged.connect(self._sync_result_geometry)
        owner.watchlist_output.document().documentLayout().documentSizeChanged.connect(self._sync_result_geometry)
        self.finish_geometry()
        self.sync()

    def _block(self, title, parent_layout, *, tag=None):
        frame, outer = _frame("modernWatchlistBlock", self.promotion, margins=(0, 0, 0, 0), spacing=0)
        header = QWidget(frame)
        header.setProperty("watchlistBlockHeading", True)
        heading = QHBoxLayout(header)
        heading.setContentsMargins(14, 12, 14, 12)
        heading.addWidget(_label(title, "bodyStrong"))
        heading.addStretch()
        if tag is not None:
            heading.addWidget(tag)
        outer.addWidget(header)
        layout = QVBoxLayout()
        layout.setContentsMargins(14, 13, 14, 13)
        layout.setSpacing(12)
        outer.addLayout(layout)
        parent_layout.addWidget(frame)
        return frame, layout

    def _drain(self, layout):
        self._retained_layouts.append(layout)
        while layout.count():
            item = layout.takeAt(0)
            self._retained_items.append(item)
            child = item.layout()
            if child is not None:
                self._drain(child)
            widget = item.widget()
            if widget is not None:
                widget.hide()

    def _toggle_history(self, checked):
        self.history.setVisible(checked)
        self.history_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)

    def _sync_name_geometry(self):
        owner = self._owner()
        if (not isValid(self) or self._name_layout_busy or owner is None or not isValid(owner)
                or not isValid(owner.watchlist_table)):
            return
        table = owner.watchlist_table
        snapshot = owner._watchlist_snapshot
        names = tuple(str(record.get("display_name") or "（未命名）")
                      for record in snapshot.records) if snapshot is not None else ()
        key = (names, table.font().toString())
        self._name_layout_busy = True
        try:
            if key != self._name_cache_key:
                metrics = QFontMetrics(table.font())
                measured = sorted(metrics.horizontalAdvance(_single_line_name(name)) for name in names)
                representative = measured[(len(measured) - 1) * 3 // 4] if measured else 0
                self._name_target = min(480, max(200, ceil(representative + 32)))
                self._name_cache_key = key
            for column, width in enumerate(_name_widths(table.viewport().width(), self._name_target)):
                if table.columnWidth(column) != width:
                    table.setColumnWidth(column, width)
        finally:
            self._name_layout_busy = False

    def eventFilter(self, watched, event):
        if (event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.FontChange)
                or watched is self.body_canvas and event.type() is QEvent.Type.LayoutRequest):
            self._sync_name_geometry()
            self._sync_empty_body_geometry()
            self._sync_result_geometry()
        return False

    def _sync_empty_body_geometry(self):
        owner = self._owner()
        if (getattr(self, '_density_body_sizing', False) or not isValid(self)
                or owner is None or not isValid(owner)
                or not all(isValid(w) for w in (self.page, self.body_scroll, self.body_canvas,
                                               self.records, self.guide, owner.watchlist_table))):
            return
        self._density_body_sizing = True
        try:
            empty = owner.watchlist_table.model().rowCount() == 0
            self.body_scroll.setWidgetResizable(not empty)
            if empty:
                natural = max(190, self.records.minimumSizeHint().height(), self.guide.minimumSizeHint().height())
                width = max(self.body_scroll.viewport().width(), self.body_canvas.minimumSizeHint().width())
                self.body_canvas.resize(width, natural)
                scrollbar = self.body_scroll.horizontalScrollBar()
                scrollbar_height = scrollbar.sizeHint().height() if width > self.body_scroll.viewport().width() else 0
                self.body_scroll.setFixedHeight(natural + 2 * self.body_scroll.frameWidth() + scrollbar_height)
            else:
                self.body_scroll.setMinimumHeight(190)
                self.body_scroll.setMaximumHeight(16777215)
            root = self.page.layout()
            root.setStretch(root.indexOf(self.body_scroll), 0 if empty else 1)
            root.setStretch(self._empty_tail_index, 1 if empty else 0)
            root.setAlignment(Qt.AlignmentFlag(0))
        finally:
            self._density_body_sizing = False

    def _sync_result_geometry(self, *_args):
        owner = self._owner()
        if (not isValid(self) or self._sizing_output or owner is None or not isValid(owner)
                or not hasattr(self, "receipt_body")):
            return
        output = owner.watchlist_output
        widgets = (self.page, self.receipt, self.receipt_header, self.receipt_body,
                   self.records, self.guide, self.filters, self.body_scroll, output)
        if not all(isValid(widget) for widget in widgets):
            return
        document = output.document()
        document_layout = document.documentLayout()
        if not isValid(document) or not isValid(document_layout):
            return
        self._sizing_output = True
        try:
            frame_height = max(0, output.height() - output.viewport().height())
            line_height = output.fontMetrics().height() + ceil(document.documentMargin() * 2) + frame_height
            natural_height = max(line_height, ceil(document_layout.documentSize().height()) + frame_height)
            root = self.page.layout()
            margins = root.contentsMargins()
            body_margins = self.receipt_body.layout().contentsMargins()
            chrome = self.receipt_header.sizeHint().height() + body_margins.top() + body_margins.bottom() + 2
            body_minimum = max(190, self.records.minimumSizeHint().height(), self.guide.minimumSizeHint().height())
            visible = [root.itemAt(i).widget() for i in range(root.count())
                       if root.itemAt(i).widget() is not None and not root.itemAt(i).widget().isHidden()]
            other_height = sum(widget.sizeHint().height() for widget in visible
                               if widget not in (self.body_scroll, self.receipt))
            budget = (self.page.height() - margins.top() - margins.bottom() - other_height
                      - max(0, len(visible) - 1) * root.spacing() - body_minimum - chrome)
            height = min(natural_height, 216, max(line_height, budget))
            if output.minimumHeight() != height or output.maximumHeight() != height:
                output.setFixedHeight(height)
                self.receipt.updateGeometry()
        finally:
            self._sizing_output = False

    def sync(self, *_args):
        owner = self._owner()
        if (self._syncing or not isValid(self) or owner is None or not isValid(owner)
                or not isValid(self.page) or not isValid(owner.watchlist_table)):
            return
        selection = owner.watchlist_table.selectionModel()
        if not isinstance(selection, QItemSelectionModel) or not isValid(selection):
            return
        self._syncing = True
        try:
            record = owner._selected_watchlist_record()
            revision = owner._watchlist_snapshot.revision if owner._watchlist_snapshot is not None else None
            session = owner._watchlist_display_session
            bindings = {key: value.generation_key for key, value in owner._background_bindings.items()}
            session.observe(bindings, record, revision)
            view = project_watchlist(record, revision, owner._watchlist_promotion_preview,
                                     ready=owner.controller.startup_state is StartupState.READY,
                                     busy=owner._watchlist_task_is_active(), session=session)
            self.view = view
            self.count.setText(f"显示 {owner.watchlist_model.visible_count} / {owner.watchlist_model.total_count} 条")
            name = (f"W{record['w_id']}   {record.get('display_name') or '（未命名）'}" if record else "尚未选中观察记录")
            self.selection.setText(name)
            self.guide_record.setText(name)
            state, tone = "观察中", "info"
            if view.phase == "not-ready":
                state, tone = "尚未就绪", "neutral"
            elif view.phase in {"busy", "writing"}:
                state = "操作进行中"
            elif record and record.get("promotion_recovery") is not None:
                state, tone = "转正待恢复", "warning"
            elif record and record.get("state") in {"archived", "promoted"}:
                state, tone = ("已归档" if record["state"] == "archived" else "已转正"), "neutral"
            self.record_state.setText(state)
            self.record_state.setVisible(record is not None)
            _property(self.record_state, "watchlistRecordTone", tone)
            self.flow_title.setText(view.title)
            self.flow_message.setText(view.message)
            _property(self.callout, "watchlistTone", view.tone)
            for label, mark, state in zip(self.steps, self.step_marks, view.steps):
                _property(label, "watchlistState", state)
                _property(mark, "watchlistState", state)
            self.promotion.setVisible(view.phase not in {"none", "archived"})
            self.note_history.setVisible(record is not None)
            if record is not None:
                self.facts[0].setText(str(record.get("captured_nickname") or "（空昵称已确认）"))
                self.facts[1].setText(str(record.get("douyin_id") or "未识别"))
                suffix = "本次结果" if view.phase == "success" else "历史关联" if view.phase == "history" else "预览编号，执行时重新核对"
                self.facts[2].setText(f"A{view.target_a} · {suffix}" if view.target_a else "尚未取得当前有效预览")
                self.precheck_tag.setText("当前有效预览" if view.phase in {"ready", "retry"} else "已接纳本次转正请求" if view.phase == "writing" else "最终结果" if view.phase == "success" else "历史记录" if view.phase == "history" else "尚无当前预检结果")
                if view.phase == "history":
                    boundary_title, boundary = "历史已转正，本次不执行写入", "正式两文件：本次未核验，不根据 W 历史推断文件现状。\nW 记录：保留原编号、A 关联与复查历史。"
                elif view.phase not in {"ready", "retry", "writing", "success"}:
                    boundary_title, boundary = "先取得有效预览，再确认写入边界", "当前尚不能确定新增或补 W；以有效预览为准。\n先重新预览，由程序核对，再显示适用动作。"
                elif view.existing:
                    boundary_title, boundary = "已有正式目标，本次只补 W 状态", "账号 JSON：核对原有目标，不追加记录。\n正式 Excel：核对原有目标，不追加记录。\nW 记录：原流程完成后更新为已转正，保留 W 和历史。"
                else:
                    boundary_title, boundary = "新增正式目标，按原事务完成转正", "正式两文件：按原事务新增并复读核对。\nW 记录：正式两文件满足条件后更新为已转正。\n执行入口：沿用原确认框；进入写入后不可取消。"
                self.boundary_title.setText(boundary_title)
                self.boundary.setText(boundary)
                for labels, row in zip(self.evidence, view.evidence):
                    for label, value in zip(labels, row):
                        label.setText(value)
                    _property(labels[1], "watchlistState", "done" if view.phase == "success" else "wait")
                self.note.setText(str(record.get("note") or "无观察备注"))
                events = record.get("review_history", ())
                signature = (record["w_id"], repr(events), record.get("state"))
                if signature != self._history_signature:
                    self._history_signature = signature
                    self.history_toggle.setText(f"归档 / 复查 / 恢复历史   {len(events)} 条，恢复观察后仍保留")
                    text = []
                    for event in events:
                        action = {"archive": "归档说明", "restore": "恢复观察", "review": "复查", "promote": "转正"}.get(event.get("action"), str(event.get("action") or "记录"))
                        text.append(f"{action}   {event.get('reviewed_at') or '时间未记录'}\n{event.get('note') or '无说明'}")
                    self.history.setText("\n\n".join(text) or "暂无历史记录")
                    self.history_toggle.setChecked(record.get("state") == "archived" or any(e.get("action") == "restore" for e in events))
            if view.phase in {"not-ready", "busy", "writing"}:
                self.gate_reason.setText(view.message)
            elif view.phase == "retry":
                self.gate_reason.setText("按当前预检结果明确重试，确认后仍会重新核验；恢复完成前不可归档。")
            elif view.phase == "ready":
                self.gate_reason.setText("当前预览有效；核对后再确认转正。" + (
                    "恢复完成前不可归档。" if record and record.get("promotion_recovery") is not None else ""))
            elif record and record.get("promotion_recovery") is not None:
                self.gate_reason.setText("存在待恢复转正记录，请先按向导重新核验；恢复完成前不可归档。")
            elif record and record.get("state") == "archived":
                self.gate_reason.setText("已归档记录可恢复观察或永久删除；恢复时重新安排复查时间。")
            elif record and record.get("state") == "promoted":
                self.gate_reason.setText("历史已转正记录保留 W 与 A 关联；本次不提供重复转正入口。")
            elif not record:
                self.gate_reason.setText("请先选择一条记录，再进行复查、转正或归档操作。")
            else:
                self.gate_reason.setText("先预览，核对后再确认转正。")
            self.finish_geometry()
        finally:
            self._syncing = False

    def finish_geometry(self):
        owner = self._owner()
        if owner is None or not isValid(owner):
            return
        self._sync_name_geometry()
        for card in (self.filters, self.receipt):
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.records.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.guide.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.body_scroll.setMinimumHeight(190)
        self.body_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        owner.watchlist_output.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._sync_empty_body_geometry()
        self._sync_result_geometry()


class _WatchlistViewport(QObject):
    def __init__(self, wrapper, canvas):
        super().__init__(wrapper)
        self.wrapper, self.canvas = wrapper, canvas
        wrapper.scroll.setWidgetResizable(False)
        wrapper.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        wrapper.scroll.viewport().installEventFilter(self)
        self.resize_canvas()

    def resize_canvas(self):
        if isValid(self.wrapper) and isValid(self.canvas):
            viewport = self.wrapper.scroll.viewport()
            self.canvas.resize(max(viewport.width(), 1), max(viewport.height(), 1))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.resize_canvas()
        return False


def reflow_watchlist_page(page, root, items):
    WatchlistPagePresenter(page, root, items, page._watchlist_owner())


def attach_watchlist_viewport(wrapper, canvas):
    presenter = getattr(wrapper.legacy_page, "_watchlist_presenter", None)
    if presenter is not None:
        presenter.finish_geometry()
        wrapper._watchlist_viewport = _WatchlistViewport(wrapper, canvas)


def sync_watchlist_page(owner):
    presenter = getattr(owner, "_watchlist_page_presenter", None)
    if presenter is not None and isValid(presenter):
        presenter.sync()


from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QTableView
from PySide6.QtWidgets import QTextEdit

def build_watchlist_page(owner, *, watchlist_model_factory) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)

    intro = QLabel(
        "观察名单保存需要后续复查的合成账号意图。页面不显示完整主页 URL；"
        "主页打开、复查、归档和 W→A 转正都经过当前管理器安全闸门。"
    )
    intro.setWordWrap(True)
    layout.addWidget(intro)

    filters = QWidget(page)
    filter_layout = QHBoxLayout(filters)
    filter_layout.setContentsMargins(0, 0, 0, 0)
    filter_layout.addWidget(QLabel("状态"))
    owner.watchlist_state_filter = QComboBox()
    for label, value in (
        ("全部", "all"),
        ("观察中", "watching"),
        ("已转正", "promoted"),
        ("已归档", "archived"),
    ):
        owner.watchlist_state_filter.addItem(label, value)
    owner._mark_safe_widget(owner.watchlist_state_filter)
    filter_layout.addWidget(owner.watchlist_state_filter)
    filter_layout.addWidget(QLabel("复查"))
    owner.watchlist_due_filter = QComboBox()
    for label, value in (
        ("全部", "all"),
        ("已到期", "due"),
        ("已超期", "overdue"),
        ("待复查", "upcoming"),
    ):
        owner.watchlist_due_filter.addItem(label, value)
    owner._mark_safe_widget(owner.watchlist_due_filter)
    filter_layout.addWidget(owner.watchlist_due_filter)
    owner.watchlist_search_edit = QLineEdit()
    owner.watchlist_search_edit.setPlaceholderText("搜索 W 编号、名称、采集昵称、抖音号、备注或原因")
    owner._mark_safe_widget(owner.watchlist_search_edit)
    filter_layout.addWidget(owner.watchlist_search_edit, 1)
    owner.watchlist_refresh_button = owner._mark_safe_widget(declare_button_role(QPushButton("刷新观察名单"), 'secondary'))
    owner.watchlist_refresh_button.clicked.connect(owner.refresh_watchlist)
    filter_layout.addWidget(owner.watchlist_refresh_button)
    owner.watchlist_restore_order = owner._mark_safe_widget(
        declare_button_role(QPushButton("恢复默认顺序"), 'tertiary'))
    filter_layout.addWidget(owner.watchlist_restore_order)
    layout.addWidget(filters)
    owner.watchlist_reminder_label = QLabel("观察提醒待加载")
    layout.addWidget(owner.watchlist_reminder_label)

    owner.watchlist_model = watchlist_model_factory(owner)
    owner.watchlist_table = QTableView()
    owner.watchlist_table.setObjectName("watchlistTable")
    owner.watchlist_table.setModel(owner.watchlist_model)
    owner.watchlist_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    owner.watchlist_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    owner.watchlist_table.setAlternatingRowColors(True)
    owner.watchlist_table.setSortingEnabled(False)
    owner.watchlist_table.verticalHeader().setVisible(False)
    owner.watchlist_table.horizontalHeader().setStretchLastSection(True)
    # Qt's default scans up to 1000 rows repeatedly on stylesheet changes.
    owner.watchlist_table.horizontalHeader().setResizeContentsPrecision(0)
    owner.watchlist_table.horizontalHeader().setSectionResizeMode(
        QHeaderView.ResizeMode.ResizeToContents
    )
    owner.watchlist_table.horizontalHeader().setSectionResizeMode(
        1, QHeaderView.ResizeMode.Stretch
    )
    owner.watchlist_table.horizontalHeader().setSectionResizeMode(
        6, QHeaderView.ResizeMode.Stretch
    )
    owner.watchlist_table.selectionModel().selectionChanged.connect(
        lambda *_args: owner._watchlist_selection_changed()
    )
    from douk_manager.ui.table_sorting import TableSortBinding
    owner._watchlist_sort_binding = TableSortBinding(
        owner.watchlist_table, owner.watchlist_model,
        owner.watchlist_restore_order, owner._watchlist_selection_changed)
    owner.watchlist_table.horizontalHeader().setToolTip(
        "W编号：编号升序起；复查：有效日期从早到晚。再次点击反向；其他列不排序。")
    layout.addWidget(owner.watchlist_table, 1)

    actions = QWidget(page)
    actions_layout = QHBoxLayout(actions)
    actions_layout.setContentsMargins(0, 0, 0, 0)
    owner.watchlist_open_button = declare_button_role(QPushButton("打开主页"), 'secondary')
    owner.watchlist_open_button.clicked.connect(owner._open_watchlist_profile)
    owner.watchlist_review_button = declare_button_role(QPushButton("复查/编辑"), 'secondary')
    owner.watchlist_review_button.clicked.connect(owner._review_watchlist)
    owner.watchlist_preview_button = declare_button_role(QPushButton("预览转正"), 'secondary')
    owner.watchlist_preview_button.clicked.connect(owner._preview_watchlist_promotion)
    owner.watchlist_confirm_button = declare_button_role(QPushButton("确认转正"), 'secondary')
    owner.watchlist_confirm_button.clicked.connect(owner._confirm_watchlist_promotion)
    owner.watchlist_retry_button = declare_button_role(QPushButton("明确重试转正"), 'secondary')
    owner.watchlist_retry_button.clicked.connect(owner._retry_watchlist_promotion)
    owner.watchlist_archive_button = declare_button_role(QPushButton("归档"), 'secondary')
    owner.watchlist_archive_button.clicked.connect(owner._archive_watchlist)
    owner.watchlist_restore_button = declare_button_role(QPushButton("恢复观察"), 'secondary')
    owner.watchlist_restore_button.clicked.connect(owner._restore_watchlist)
    owner.watchlist_delete_button = declare_button_role(QPushButton("永久删除归档"), 'danger')
    owner.watchlist_delete_button.clicked.connect(owner._delete_archived_watchlist)
    for button in (
        owner.watchlist_open_button,
        owner.watchlist_review_button,
        owner.watchlist_preview_button,
        owner.watchlist_confirm_button,
        owner.watchlist_retry_button,
        owner.watchlist_archive_button,
        owner.watchlist_restore_button,
        owner.watchlist_delete_button,
    ):
        actions_layout.addWidget(button)
    actions_layout.addStretch()
    layout.addWidget(actions)

    owner.watchlist_output = QTextEdit()
    owner.watchlist_output.setReadOnly(True)
    owner.watchlist_output.setPlaceholderText(
        "刷新、预览与写入结果会显示在这里；不会输出完整主页 URL。"
    )
    layout.addWidget(owner.watchlist_output, 0)

    owner.watchlist_state_filter.currentIndexChanged.connect(
        lambda _index: owner._apply_watchlist_filters()
    )
    owner.watchlist_due_filter.currentIndexChanged.connect(
        lambda _index: owner._apply_watchlist_filters()
    )
    owner.watchlist_search_edit.textChanged.connect(
        lambda _text: owner._apply_watchlist_filters()
    )
    owner._watchlist_selection_changed()
    return page
