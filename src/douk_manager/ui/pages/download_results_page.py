"""Download-results master/detail presentation; original controls and I/O retained."""
from __future__ import annotations

from ..theme.tokens import PageColors
from ..widgets.buttons import declare_button_role
import math
import weakref

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPalette, QShortcut, QTextDocument, QTextOption
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QToolButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

from ...core.result_history import AccountHistoryRow, ResultPageSnapshot
from .download_results_presentation import project_result_detail, result_detail_mode

RESULT_ROW_ROLE = int(Qt.ItemDataRole.UserRole) + 74
RESULT_EPOCH_ROLE = RESULT_ROW_ROLE + 1


class _ResultSelectionDelegate(QStyledItemDelegate):
    """Paint only selected result cells; all input and model handling stays native."""

    def paint(self, painter, option, index):
        if not option.state & QStyle.StateFlag.State_Selected:
            super().paint(painter, option, index)
            return
        view = self.parent()
        theme = getattr(view.window(), "_modern_theme", None)
        dark = (theme.mode.value == "dark" if theme is not None else
                view.palette().color(QPalette.ColorRole.Base).lightness() < 128)
        background = QColor(PageColors.RESULT_SELECTION_BACKGROUND_DARK if dark else PageColors.RESULT_SELECTION_BACKGROUND_LIGHT)
        foreground = QColor(PageColors.TEXT_DARK if dark else PageColors.TEXT_LIGHT)
        accent = QColor(PageColors.LINK_DARK if dark else PageColors.LINK_LIGHT)
        separator = QColor(PageColors.RESULT_SELECTION_SEPARATOR_DARK if dark else PageColors.RESULT_SELECTION_SEPARATOR_LIGHT)
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        styled.backgroundBrush = QBrush(background)
        styled.palette.setColor(QPalette.ColorRole.Text, foreground)
        painter.save()
        painter.setClipRect(option.rect)
        painter.fillRect(option.rect, background)
        view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, view)
        if index.column() < index.model().columnCount() - 1:
            painter.fillRect(option.rect.right(), option.rect.top(), 1, option.rect.height(), separator)
        if index.column() == 0:
            painter.fillRect(option.rect.left(), option.rect.top(), 4, option.rect.height(), accent)
        painter.restore()


class _WrappedValueLabel(QLabel):
    """Keep selectable plain text inside the available detail width."""

    def heightForWidth(self, width):
        fallback = super().heightForWidth(width)
        document = self.findChild(QTextDocument)
        if document is None:
            return fallback
        option = document.defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document.setDefaultTextOption(option)
        margins = self.contentsMargins()
        document.setTextWidth(max(1, width - margins.left() - margins.right()))
        return math.ceil(document.size().height()) + margins.top() + margins.bottom()

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(0)
        return size

    def paintEvent(self, event):
        self.heightForWidth(self.width())
        super().paintEvent(event)


def _label(text="", *, role="body", wrap=True, value=False):
    label = _WrappedValueLabel(text) if value else QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("downloadResultText", role)
    label.setWordWrap(wrap)
    label.setMinimumWidth(0)
    policy = QSizePolicy(QSizePolicy.Policy.Ignored if value else QSizePolicy.Policy.Expanding,
                         QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(wrap)
    label.setSizePolicy(policy)
    return label


def _button(text):
    button = declare_button_role(QPushButton(text), 'secondary')
    button.setProperty("legacyModernized", True)
    button.setProperty("legacyRole", "secondary")
    return button


def install_download_results(page, owner):
    page._download_results_owner = weakref.ref(owner)


def _presenter(owner):
    presenter = getattr(owner, "_download_results_presenter", None)
    return presenter if isinstance(presenter, DownloadResultsPresenter) and isValid(presenter) else None


def notify_result_details(owner, event, payload=None):
    presenter = _presenter(owner)
    if presenter is None:
        return None
    if event == "invalidate":
        return presenter.begin_request()
    if event == "snapshot":
        presenter.begin_snapshot(payload)
    elif event == "rendered":
        presenter.render_finished()
    elif event == "removed":
        presenter.request_removed(payload)
    elif event == "submitted":
        token, task_id = payload
        if token == presenter.request_epoch:
            presenter.waiting_task_id = task_id
    return presenter.request_epoch


def bind_result_item(owner, item, row):
    presenter = _presenter(owner)
    if presenter is not None:
        item.setData(RESULT_ROW_ROLE, row)
        item.setData(RESULT_EPOCH_ROLE, presenter.render_epoch)


class DownloadResultsPresenter(QObject):
    def __init__(self, page, root, items, owner):
        super().__init__(page)
        self.page, self.owner_ref = page, weakref.ref(owner)
        self.table = owner.result_table
        self.request_epoch = self.render_epoch = 0
        self.render_request_epoch = None
        self.waiting_task_id = None
        self.snapshot = None
        self.loading = False
        self.open = self.pinned = True
        self.mode = None
        self._last_open = None
        self._laying_out = self._selecting = False
        self.wrapper = None
        # Layout wrappers must outlive the relocated child widgets/layouts.
        self._retained_items = []
        def retain(item):
            self._retained_items.append(item)
            layout = item.layout()
            if layout is not None:
                for index in range(layout.count()):
                    retain(layout.itemAt(index))
        for item in items:
            retain(item)
        page._download_results_presenter = owner._download_results_presenter = self
        page.setProperty("downloadResultsPage", True)
        intro, filters, table, note, refreshed, *tail = items
        intro.widget().setProperty("legacyBanner", True)
        intro.widget().setProperty("legacyBannerKind", "info")
        root.addWidget(intro.widget())
        self.filters = QFrame(page)
        self.filters.setProperty("legacySectionCard", True)
        filter_layout = QVBoxLayout(self.filters)
        filter_layout.setContentsMargins(18, 12, 18, 12)
        filter_layout.setSpacing(8)
        title = _label("筛选条件", role="title")
        filter_layout.addWidget(title)
        filter_layout.addLayout(filters.layout())
        root.addWidget(self.filters)
        self.stage = QWidget(page)
        self.stage.setObjectName("downloadResultStage")
        self.grid = QGridLayout(self.stage)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(16)
        self.list_card = QFrame(self.stage)
        self.list_card.setProperty("legacySectionCard", True)
        list_layout = QVBoxLayout(self.list_card)
        list_layout.setContentsMargins(18, 12, 18, 12)
        list_layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(_label("账号结果", role="title"))
        self.count = _label("尚未加载", role="meta", wrap=False)
        heading.addWidget(self.count)
        heading.addStretch(1)
        self.reopen = _button("查看选中详情")
        self.reopen.clicked.connect(self.show_detail)
        heading.addWidget(self.reopen)
        list_layout.addLayout(heading)
        self.table.setProperty("legacyDataView", True)
        self.table.setItemDelegate(_ResultSelectionDelegate(self.table))
        self.table.setMinimumHeight(520)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        list_layout.addWidget(self.table, 1)
        self.grid.addWidget(self.list_card, 0, 0)
        self.grid.setColumnStretch(0, 1)
        root.addWidget(self.stage, 1)
        self.status = QFrame(page)
        self.status.setProperty("legacySectionCard", True)
        self.status.setProperty("legacyCompactCard", True)
        status_layout = QVBoxLayout(self.status)
        status_layout.setContentsMargins(18, 12, 18, 12)
        status_layout.setSpacing(6)
        status_layout.addWidget(note.widget())
        status_layout.addWidget(refreshed.widget())
        self.refresh_notice = _label("", role="meta")
        self.refresh_notice.hide()
        status_layout.addWidget(self.refresh_notice)
        root.addWidget(self.status)
        for item in tail:
            root.addItem(item)
        self.scrim = QFrame(self.stage)
        self.scrim.setObjectName("downloadResultScrim")
        self.scrim.installEventFilter(self)
        self.detail = QFrame(self.stage)
        self.detail.setObjectName("downloadResultDetail")
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(18, 12, 18, 12)
        dl.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_label("结果详情", role="title"), 1)
        self.pin = declare_button_role(QToolButton(), 'secondary')
        self.pin.setText("解除固定")
        self.pin.setToolTip("固定面板位置；选择其他账号结果时，详情仍会更新。仅本会话保留。")
        self.pin.clicked.connect(self.toggle_pin)
        self.close = declare_button_role(QToolButton(), 'secondary')
        self.close.setText("关闭")
        self.close.setToolTip("关闭详情；原表格选择保持。")
        self.close.clicked.connect(self.close_detail)
        header.addWidget(self.pin)
        header.addWidget(self.close)
        dl.addLayout(header)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(10)
        self.empty = _label("选择一条账号结果\n单击表格的一行，在这里核对本次结果与完整来源。")
        self.body_layout.addWidget(self.empty)
        self.content = QWidget()
        self.content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        fields = QVBoxLayout(self.content)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(14)
        identity_row = QHBoxLayout()
        self.identity = _label(role="identity")
        self.status_badge = _label(role="badge", wrap=False)
        self.status_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        identity_row.addWidget(self.identity, 1)
        identity_row.addWidget(self.status_badge)
        fields.addLayout(identity_row)
        self.extra = _label("附加异常\n处理时出现过异常记录，但随后形成了完整的作品统计。此标记不额外计入主状态合计。", role="notice")
        fields.addWidget(self.extra)
        self.values = {}
        self.facts = QGridLayout()
        self.facts.setHorizontalSpacing(14)
        self.facts.setVerticalSpacing(14)
        self.facts.setColumnStretch(1, 1)
        fields.addLayout(self.facts)
        for index, (key, caption) in enumerate((("ended", "结束时间"), ("template", "任务模板"),
                                                ("anomaly", "异常附加"))):
            caption_label = _label(caption, role="meta")
            caption_label.setFixedWidth(68)
            self.facts.addWidget(caption_label, index, 0, Qt.AlignmentFlag.AlignTop)
            value = _label(value=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.facts.addWidget(value, index, 1)
            self.values[key] = value
        fields.addWidget(_label("来源日志 · 完整路径", role="meta"))
        self.values['source'] = _label(value=True)
        self.values['source'].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fields.addWidget(self.values['source'])
        self.evidence_toggle = declare_button_role(QToolButton(), 'secondary')
        self.evidence_toggle.setText("关联任务证据（展开）")
        self.evidence_toggle.setCheckable(True)
        self.evidence_toggle.toggled.connect(self.toggle_evidence)
        fields.addWidget(self.evidence_toggle)
        self.evidence = _label()
        self.evidence.hide()
        fields.addWidget(self.evidence)
        self.body_layout.addWidget(self.content)
        self.body_layout.addStretch(1)
        self.detail_scroll.setWidget(self.body)
        self.detail_scroll.viewport().installEventFilter(self)
        dl.addWidget(self.detail_scroll, 1)
        self.source_button = _button("打开来源日志")
        self.source_button.clicked.connect(self.open_source)
        dl.addWidget(self.source_button)
        self.hint = _label("表格仍可双击“来源日志”打开原日志。\n上方“打开主页”按当前正式主档的 A 编号解析。", role="meta")
        dl.addWidget(self.hint)
        self.shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.stage)
        self.shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self.escape)
        self.stage.installEventFilter(self)
        self.page.installEventFilter(self)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.selected_detail = None
        self.sync_detail()
        self.finish_geometry()

    def owner(self):
        owner = self.owner_ref()
        return owner if isinstance(owner, QWidget) and isValid(owner) else None

    def selected_row(self):
        if self.loading or self.snapshot is None or not isValid(self.table):
            return None
        model = self.table.selectionModel()
        if not isinstance(model, QItemSelectionModel) or not isValid(model):
            return None
        rows = model.selectedRows()
        if len(rows) != 1:
            return None
        item = self.table.item(rows[0].row(), 1)
        if item is None or item.data(RESULT_EPOCH_ROLE) != self.render_epoch:
            return None
        row = item.data(RESULT_ROW_ROLE)
        return (rows[0].row(), row) if isinstance(row, AccountHistoryRow) and row in self.snapshot.rows else None

    def selection_changed(self):
        if self._selecting or not isValid(self.table):
            return
        if self.selected_row() is not None:
            self.open = True
        self.sync_detail()

    def sync_detail(self):
        selected = self.selected_row()
        self.selected_detail = None
        if selected is None:
            self.empty.setText("正在刷新结果\n新结果还在加载，暂不使用旧记录操作。" if self.loading else
                               "选择一条账号结果\n单击表格的一行，在这里核对本次结果与完整来源。")
        else:
            index, row = selected
            detail = project_result_detail(row, self.snapshot, self.table.item(index, 2).text())
            self.selected_detail = detail
            self.identity.setText(detail.account)
            self.status_badge.setText(f"●  {detail.status}")
            self.status_badge.setProperty("downloadResultStatus", str(getattr(row.status, "value", row.status)))
            self.status_badge.style().unpolish(self.status_badge)
            self.status_badge.style().polish(self.status_badge)
            self.extra.setVisible(detail.anomaly)
            self.values['ended'].setText(detail.ended)
            self.values['template'].setText(detail.template)
            self.values['anomaly'].setText("是" if detail.anomaly else "否")
            self.values['source'].setText(detail.source)
            complete = "完整" if detail.complete is True else "不完整" if detail.complete is False else "未知"
            reliable = "可靠" if detail.reliable is True else "未确认可靠" if detail.reliable is False else "未知"
            self.evidence.setText(f"完整性：{complete}\n可靠性：{reliable}\n退出码：{detail.exit_code if detail.exit_code is not None else '未知'}")
            if getattr(row, "work_note", ""):
                self.evidence.setText(self.evidence.text() + "\n" + row.work_note)
        self.empty.setVisible(selected is None)
        self.content.setVisible(selected is not None)
        self.source_button.setEnabled(selected is not None)
        self.reopen.setEnabled(selected is not None)
        self.hint.setVisible(selected is not None)
        self.source_button.setVisible(selected is not None)
        self.relayout()

    def begin_request(self):
        self.request_epoch += 1
        self.snapshot = None
        self.render_request_epoch = None
        self.loading = True
        self.table.clearSelection()
        self.table.setEnabled(False)
        self.refresh_notice.hide()
        self.count.setText("正在刷新")
        self.sync_detail()
        return self.request_epoch

    def begin_snapshot(self, snapshot):
        self.render_epoch += 1
        self.snapshot = snapshot
        self.render_request_epoch = self.request_epoch
        self.loading = True
        self.table.clearSelection()
        self.table.setEnabled(False)
        self.refresh_notice.hide()
        self.sync_detail()

    def render_finished(self):
        if self.render_request_epoch != self.request_epoch:
            return
        self.loading = False
        self.table.setEnabled(True)
        self.count.setText(f"{self.table.rowCount()} 条")
        self.sync_detail()

    def request_removed(self, payload):
        token, task_id = payload if isinstance(payload, tuple) else (payload, None)
        if token != self.request_epoch:
            owner = self.owner()
            if task_id is None or task_id != self.waiting_task_id or owner is None:
                return
            active = any(binding.generation_key == "result_page_snapshot"
                         for binding in owner._background_bindings.values())
            pending = "result_page_snapshot" in owner._background_pending
            debounced = owner.result_refresh_timer.isActive()
            if active or pending or debounced:
                return
            # The original coordinator tried the coalesced request, but it was
            # rejected and therefore has no binding/on_removed of its own.
            token = self.request_epoch
        if self.render_request_epoch == token:
            return
        self.loading = False
        self.table.setEnabled(True)
        self.count.setText(f"{self.table.rowCount()} 条 · 上次列表")
        self.refresh_notice.setText("本次未取得新结果；当前保留上次列表，请重新刷新后查看详情。")
        self.refresh_notice.show()
        self.sync_detail()

    def close_detail(self):
        self.open = False
        self.relayout()

    def show_detail(self):
        if self.selected_row() is not None:
            self.open = True
            self.relayout()

    def escape(self):
        if self.mode == "overlay":
            self.close_detail()

    def toggle_pin(self):
        self.pinned = not self.pinned
        self.pin.setText("解除固定" if self.pinned else "固定")
        self.relayout()

    def toggle_evidence(self, checked):
        self.evidence.setVisible(checked)
        self.evidence_toggle.setText("关联任务证据（收起）" if checked else "关联任务证据（展开）")
        self.relayout()

    def open_source(self):
        selected = self.selected_row()
        owner = self.owner()
        if selected is not None and owner is not None:
            owner._open_result_log(selected[0], 5)

    def finish_geometry(self):
        self.filters.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.stage.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.list_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.page.layout().setStretch(self.page.layout().indexOf(self.stage), 1)
        self.relayout()

    def attach(self, wrapper):
        self.wrapper = wrapper
        window = wrapper.window()
        window.installEventFilter(self)
        wrapper.scroll.viewport().installEventFilter(self)
        self.finish_geometry()

    def relayout(self):
        if self._laying_out or not isValid(self.stage):
            return
        self._laying_out = True
        try:
            owner = self.owner()
            width = owner.width() if owner is not None else self.page.window().width()
            mode = result_detail_mode(width, self.pinned)
            self.pin.setVisible(width >= 1920)
            if mode != self.mode or self.open != self._last_open:
                self.grid.removeWidget(self.detail)
                if self.open and mode == 'dock':
                    self.grid.addWidget(self.detail, 0, 1, Qt.AlignmentFlag.AlignTop)
                elif self.open and mode == 'stack':
                    self.grid.addWidget(self.detail, 1, 0)
                self.mode = mode
                self._last_open = self.open
            self.detail.setVisible(self.open)
            self.scrim.setVisible(self.open and mode == 'overlay')
            self.detail.setMinimumWidth(0 if mode == 'stack' else 380)
            self.detail.setMaximumWidth(16777215 if mode == 'stack' else 380)
            self.detail.setSizePolicy(QSizePolicy.Policy.Expanding if mode == 'stack' else QSizePolicy.Policy.Fixed,
                                      QSizePolicy.Policy.Fixed)
            detail_layout = self.detail.layout()
            margins = detail_layout.contentsMargins()
            detail_width = self.stage.width() if mode == 'stack' else 380
            body_width = max(160, detail_width - margins.left() - margins.right()
                             - self.detail.frameWidth() * 2)
            natural = self.body_layout.totalHeightForWidth(body_width)
            if natural < 0:
                natural = self.body_layout.sizeHint().height()
            # Header, buttons, explanation and spacing use their real themed
            # sizes. A constant footer undercounted them and caused a scrollbar
            # even when ordinary content fitted inside the available card.
            chrome = (detail_layout.minimumSize().height() - self.detail_scroll.minimumSizeHint().height()
                      + self.detail.frameWidth() * 2)
            available = max(260, min(760, self.stage.height()))
            height = min(max(180, natural + chrome), available)
            if self.detail.height() != height or self.detail.minimumHeight() != height:
                self.detail.setFixedHeight(height)
            if mode == 'overlay' and self.open:
                self.scrim.setGeometry(self.stage.rect())
                self.scrim.raise_()
                self.detail.setGeometry(max(0, self.stage.width() - 380), 0, 380, height)
                self.detail.raise_()
        finally:
            self._laying_out = False

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.scrim and kind == QEvent.Type.MouseButtonPress:
            self.close_detail()
            return True
        if kind in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self.relayout()
        return False


def reflow_download_results(page, root, items):
    owner_ref = getattr(page, "_download_results_owner", None)
    owner = owner_ref() if owner_ref is not None else None
    if owner is None:
        raise ValueError("download-results owner is unavailable")
    DownloadResultsPresenter(page, root, items, owner)


def attach_download_results_viewport(wrapper, canvas):
    presenter = getattr(wrapper.legacy_page, "_download_results_presenter", None)
    if isinstance(presenter, DownloadResultsPresenter) and isValid(presenter):
        presenter.attach(wrapper)


from douk_manager.core.download_summary import AccountStatus
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QTableWidget

def build_download_results_page(owner, *, status_label_factory) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    intro = QLabel(
        "这里读取已有 Logs\\DownloadTasks\\DownloadTask_*.log，不建立第二份结果数据库。"
        "V0.1.4 新日志可以按 A 编号追溯主状态；V0.1.3 旧日志只显示其中实际记录的状态。"
    )
    intro.setWordWrap(True)
    layout.addWidget(intro)
    filters = QHBoxLayout()
    owner.result_status_filter = QComboBox()
    owner._mark_safe_widget(owner.result_status_filter)
    owner.result_status_filter.addItem("全部状态", "")
    for status in AccountStatus:
        owner.result_status_filter.addItem(status_label_factory(status), status.value)
    owner.result_account_filter = QLineEdit()
    owner._mark_safe_widget(owner.result_account_filter)
    owner.result_account_filter.setPlaceholderText("A 编号，例如 55")
    owner.result_task_filter = QLineEdit()
    owner._mark_safe_widget(owner.result_task_filter)
    owner.result_task_filter.setPlaceholderText("任务名称关键字")
    owner.result_status_filter.currentIndexChanged.connect(
        owner._schedule_result_refresh
    )
    owner.result_account_filter.textChanged.connect(owner._schedule_result_refresh)
    owner.result_task_filter.textChanged.connect(owner._schedule_result_refresh)
    filters.addWidget(QLabel("状态"))
    filters.addWidget(owner.result_status_filter)
    filters.addWidget(owner.result_account_filter)
    filters.addWidget(owner.result_task_filter)
    refresh_button = declare_button_role(QPushButton("立即刷新结果"), 'primary')
    owner.result_refresh_button = refresh_button
    refresh_button.setToolTip("立即重新读取 Logs\\DownloadTasks 中的最新任务结果。")
    refresh_button.clicked.connect(owner.refresh_results)
    filters.addWidget(refresh_button)
    owner.result_open_home_button = declare_button_role(QPushButton("打开主页"), 'secondary')
    owner.result_open_home_button.setToolTip(
        "从当前正式主档按选中 A 编号读取并打开主页。"
    )
    owner.result_open_home_button.clicked.connect(owner._open_result_profile)
    owner.result_open_home_button.setEnabled(False)
    owner._homepage_buttons.append(owner.result_open_home_button)
    filters.addWidget(owner.result_open_home_button)
    layout.addLayout(filters)
    owner.result_table = QTableWidget(0, 6)
    owner.result_table.setHorizontalHeaderLabels(
        ("结束时间", "账号", "状态", "异常附加", "任务模板", "来源日志")
    )
    owner.result_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    owner.result_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    owner.result_table.setSelectionMode(
        QAbstractItemView.SelectionMode.SingleSelection
    )
    owner.result_table.setSortingEnabled(True)
    result_header = owner.result_table.horizontalHeader()
    result_header.setStretchLastSection(False)
    for column in (0, 1, 2, 3):
        result_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    result_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
    owner.result_table.setColumnWidth(4, 240)
    result_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    owner.result_table.cellDoubleClicked.connect(owner._open_result_log)
    owner.result_table.itemSelectionChanged.connect(
        owner._update_profile_button_states
    )
    owner.result_table.setToolTip("双击“来源日志”单元格可直接打开对应任务日志。")
    layout.addWidget(owner.result_table, 1)
    owner.result_note = QLabel()
    owner.result_note.setWordWrap(True)
    layout.addWidget(owner.result_note)
    owner.result_last_refresh = QLabel("最近刷新：未刷新")
    layout.addWidget(owner.result_last_refresh)
    install_download_results(page, owner)
    return page
