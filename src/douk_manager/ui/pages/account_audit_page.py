"""Audit v1.1 presentation. Existing model, gates and business widgets stay owned by the page."""
from __future__ import annotations

from ..theme.tokens import PageColors
from ..widgets.buttons import declare_button_role
import math
import weakref

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from ...core.account_audit import Disposition


def bind_audit_owner(page, owner):
    page._audit_owner = weakref.ref(owner)


def _label(text="", role="secondary", parent=None):
    widget = QLabel(text, parent)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("auditText", role)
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
    frame.setProperty("auditFrame", True)
    if card:
        frame.setProperty("legacySectionCard", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


def _line():
    line = QFrame()
    line.setObjectName("modernAuditDivider")
    line.setFixedHeight(1)
    return line


def _button(text, name):
    button = declare_button_role(QPushButton(text), 'secondary')
    button.setObjectName(name)
    button.setProperty("legacyModernized", True)
    button.setProperty("legacyRole", "secondary")
    return button


class AuditPagePresenter(QObject):
    """Projects current UI/model facts; never dispatches tasks or sets business gates."""

    def __init__(self, page, root, items, owner):
        super().__init__(page)
        self._owner = weakref.ref(owner)
        self.page = page
        self._syncing = False
        self._selected = ()
        self._drawer_open = True
        self._fitting_details = False
        # Keep old nested layout/item wrappers alive until the page dies. Widgets
        # are moved, but still-owned Qt layouts must not lose their Python wrappers.
        self._retained_items = list(items)
        self._retained_layouts = []
        for item in items:
            child = item.layout()
            if child is not None:
                self._drain(child)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        self.execution, execution = _frame("modernAuditExecution", page, card=True)
        parameters = _row(owner.account_master_refresh_button,
                          _label("连续错误阈值"), owner.account_audit_error_threshold,
                          _label("最少证据轮次"), owner.account_audit_minimum_runs,
                          owner.account_audit_native_logs)
        for spin in (owner.account_audit_error_threshold, owner.account_audit_minimum_runs):
            spin.setFixedWidth(72)
        parameters.addStretch()
        parameters.addWidget(owner.account_audit_refresh_button)
        parameters.addWidget(owner.account_audit_cancel_button)
        owner.account_audit_refresh_button.show()
        owner.account_audit_cancel_button.show()
        execution.addLayout(parameters)
        execution.addWidget(_line())
        self.status = _label("尚未审计", "status")
        self.status.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        owner.account_audit_summary.setProperty("auditText", "secondary")
        owner.account_audit_progress.setProperty("auditText", "muted")
        status_row = _row(self.status, owner.account_audit_summary)
        status_row.setStretch(1, 3)
        status_row.addWidget(owner.account_audit_progress, 1)
        owner.account_audit_summary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        owner.account_audit_progress.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        execution.addLayout(status_row)
        execution.addWidget(owner.account_audit_warnings)
        owner.account_audit_warnings.show()
        owner.account_audit_warnings.setProperty("auditText", "warning")
        root.addWidget(self.execution)
        owner.account_audit_notice.setObjectName("modernAuditNotice")
        root.addWidget(owner.account_audit_notice)
        owner.account_audit_notice.show()

        self.results, results = _frame("modernAuditResults", page, card=True, margins=(0, 0, 0, 0), spacing=0)
        self.results.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.body_scroll = QScrollArea(self.results)
        self.body_scroll.setObjectName("modernAuditBodyScroll")
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll.viewport().setObjectName("modernAuditBodyViewport")
        self.body_scroll.viewport().setAutoFillBackground(False)
        self.body_canvas = QWidget()
        self.body_canvas.setObjectName("modernAuditBodyCanvas")
        self.body_canvas.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.body_scroll.setWidget(self.body_canvas)
        self.body_canvas.setAutoFillBackground(False)
        body = QHBoxLayout(self.body_canvas)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        results.addWidget(self.body_scroll, 1)
        self.main = QWidget(self.results)
        self.main.setObjectName("modernAuditMain")
        self.main.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        main = QVBoxLayout(self.main)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(18, 14, 18, 10)
        toolbar.setSpacing(7)
        self.filters = []
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        for index in range(owner.account_audit_filter.count()):
            button = _button(owner.account_audit_filter.itemText(index), f"modernAuditFilter{index}")
            button.setProperty("auditFilter", True)
            button.setCheckable(True)
            self.filter_group.addButton(button, index)
            self.filters.append(button)
            toolbar.addWidget(button)
        self.filter_group.idClicked.connect(owner.account_audit_filter.setCurrentIndex)
        owner.account_audit_filter.currentIndexChanged.connect(self.sync)
        owner.account_audit_filter.hide()
        toolbar.addSpacing(12)
        toolbar.addWidget(_label("查找A编号"))
        owner.account_audit_search.setFixedWidth(180)
        toolbar.addWidget(owner.account_audit_search)
        owner.account_audit_search.show()
        toolbar.addStretch()
        self.reopen = _button("查看选中详情", "modernAuditReopenDetails")
        self.reopen.clicked.connect(self.open_details)
        toolbar.addWidget(self.reopen)
        main.addLayout(toolbar)
        caption = _row(owner.account_audit_visible_count, _label("单击选择 · Ctrl / Shift 多选；建议与个人决定分开保留。", "muted"))
        caption.setContentsMargins(18, 0, 18, 10)
        caption.addStretch()
        main.addLayout(caption)
        owner.account_audit_table.setMinimumHeight(80)
        owner.account_audit_table.setProperty("legacyDataView", True)
        owner.account_audit_table.setObjectName("modernAuditTable")
        owner.account_audit_table.verticalHeader().setDefaultSectionSize(48)
        owner.account_audit_table.setColumnWidth(0, 70)
        for column, width in ((2, 90), (3, 85), (4, 90), (5, 90), (6, 100), (7, 110)):
            owner.account_audit_table.setColumnWidth(column, width)
        main.addWidget(owner.account_audit_table, 1)
        owner.account_audit_table.show()
        body.addWidget(self.main, 1)

        self.drawer, drawer = _frame("modernAuditDetailsCard", self.results, margins=(20, 18, 20, 16))
        self.drawer.setFixedWidth(430)
        title = _row(_label("选中账号详情", "title"))
        title.addStretch()
        self.close_button = declare_button_role(QToolButton(), 'secondary')
        self.close_button.setObjectName("modernAuditCloseDetails")
        self.close_button.setText("×")
        self.close_button.setAccessibleName("关闭账号详情")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.close_button.setFixedSize(32, 32)
        self.close_button.clicked.connect(self.close_details)
        title.addWidget(self.close_button)
        drawer.addLayout(title)
        self.context = _label("", "muted")
        self.context.setWordWrap(True)
        drawer.addWidget(self.context)
        self.details_scroll = QScrollArea(self.drawer)
        self.details_scroll.setObjectName("modernAuditDetailsScroll")
        self.details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.details_scroll.setWidgetResizable(True)
        self.details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.details_scroll.viewport().setObjectName("modernAuditDetailsViewport")
        self.details_scroll.viewport().setAutoFillBackground(False)
        self.details_content = QWidget()
        self.details_content.setObjectName("modernAuditDetailsContent")
        self.details_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.details_scroll.setWidget(self.details_content)
        self.details_content.setAutoFillBackground(False)
        detail_blocks = QVBoxLayout(self.details_content)
        detail_blocks.setContentsMargins(0, 0, 0, 0)
        detail_blocks.setSpacing(12)
        drawer.addWidget(self.details_scroll, 1)
        self.detail_number = _label("", "number")
        self.detail_master = _label("", "status")
        self.detail_number.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.detail_master.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        account_row = _row(self.detail_number, self.detail_master)
        account_row.addStretch()
        detail_blocks.addLayout(account_row)
        self.reason_title = _label("建议理由", "muted")
        # Keep the original read-only editor as the reason/evidence text surface.
        self.reason_card, reason = _frame("modernAuditReasonBlock", self.details_content, margins=(14, 12, 14, 12), spacing=8)
        reason.addWidget(self.reason_title)
        owner.account_audit_details.setObjectName("modernAuditReasonText")
        owner.account_audit_details.setMinimumHeight(0)
        owner.account_audit_details.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        owner.account_audit_details.viewport().installEventFilter(self)
        owner.account_audit_details.document().contentsChanged.connect(self._fit_details_content)
        reason.addWidget(owner.account_audit_details)
        owner.account_audit_details.show()
        detail_blocks.addWidget(self.reason_card)
        self.decision_title = _label("当前决定", "muted")
        self.decision_value = _label("", "body")
        self.decision_value.setWordWrap(True)
        decision_card, decision = _frame("modernAuditDecisionBlock", self.details_content, margins=(14, 12, 14, 12), spacing=8)
        decision.addWidget(self.decision_title)
        decision.addWidget(self.decision_value)
        detail_blocks.addWidget(decision_card)
        self.evidence_title = _label("连续ERROR轮次", "muted")
        self.evidence = _label("", "body")
        self.evidence.setObjectName("modernAuditEvidenceText")
        self.evidence.setWordWrap(True)
        self.evidence.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        evidence_card, evidence = _frame("modernAuditEvidenceBlock", self.details_content, margins=(14, 12, 14, 12), spacing=8)
        evidence.addWidget(self.evidence_title)
        # Evidence can be arbitrarily long without growing the footer off-screen.
        self.evidence_scroll = QScrollArea()
        self.evidence_scroll.setObjectName("modernAuditEvidenceScroll")
        self.evidence_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.evidence_scroll.setWidgetResizable(True)
        self.evidence_scroll.viewport().setObjectName("modernAuditEvidenceViewport")
        self.evidence_scroll.viewport().setAutoFillBackground(False)
        self.evidence_scroll.viewport().installEventFilter(self)
        self.evidence_scroll.setWidget(self.evidence)
        self.evidence.setAutoFillBackground(False)
        evidence.addWidget(self.evidence_scroll)
        detail_blocks.addWidget(evidence_card)
        for card in (self.reason_card, decision_card, evidence_card):
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        detail_blocks.addStretch()
        drawer.addWidget(_line())
        drawer.addWidget(owner.account_audit_open_home_button)
        owner.account_audit_open_home_button.show()
        body.addWidget(self.drawer)
        root.addWidget(self.results, 1)

        self.footer, footer = _frame("modernAuditDecisionCard", page, card=True)
        self.selection_count = _label("当前选中 0 行", "selected")
        self.pending_total = _label("待应用 0 项", "bodyStrong")
        self.pending_detail = owner.account_audit_pending
        counts = _row(self.selection_count, self.pending_total, self.pending_detail)
        counts.addStretch()
        counts.addWidget(_label("所选行与待应用决定分别计数；切换筛选不会丢失待应用决定。", "muted"))
        footer.addLayout(counts)
        footer.addWidget(_line())
        actions = _row(_label("我的决定（对当前选中行）"), *owner.account_audit_decision_buttons)
        actions.addStretch()
        actions.addWidget(_label("确认预览后才写入主档", "muted"))
        actions.addWidget(owner.account_audit_apply_button)
        actions.addSpacing(12)
        actions.addWidget(owner.account_audit_clear_button)
        owner.account_audit_apply_button.show()
        owner.account_audit_clear_button.show()
        owner.account_audit_apply_button.setObjectName("modernAuditApply")
        owner.account_audit_apply_button.setProperty("legacyRole", "protected")
        owner.account_audit_clear_button.setObjectName("modernAuditClear")
        footer.addLayout(actions)
        root.addWidget(self.footer)

        self.receipt, receipt = _frame("modernAuditReceipt", page, card=True, margins=(16, 8, 16, 8))
        self.receipt_empty = _label("尚无操作结果。")
        receipt_row = _row(_label("操作结果", "bodyStrong"), self.receipt_empty, owner.account_audit_output)
        receipt_row.setStretch(1, 1)
        receipt_row.setStretch(2, 1)
        receipt.setSpacing(0)
        receipt.addLayout(receipt_row)
        owner.account_audit_output.setObjectName("modernAuditOutput")
        owner.account_audit_output.setMinimumHeight(44)
        owner.account_audit_output.setMaximumHeight(70)
        root.addWidget(self.receipt)
        page._audit_presenter = self
        owner._audit_page_presenter = self
        owner.account_audit_table.selectionModel().selectionChanged.connect(self.sync)
        owner._account_audit_model.modelReset.connect(self.sync)
        owner.account_audit_output.textChanged.connect(self.sync)
        self.page.installEventFilter(self)
        self.sync()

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

    def close_details(self):
        self._drawer_open = False
        self.sync()

    def open_details(self):
        self._drawer_open = True
        self.sync()

    def sync(self, *_args):
        owner = self._owner()
        if self._syncing or not isValid(self) or owner is None or not isValid(owner) or not isValid(self.page):
            return
        if not self.page.isVisible():
            return  # Show projects the latest model, including changes while hidden.
        self._syncing = True
        try:
            model = owner._account_audit_model
            if not all(isValid(widget) for widget in (model, owner.account_audit_table,
                       owner.account_audit_details, owner.account_audit_progress, owner.account_audit_warnings,
                       owner.account_audit_output, self.receipt_empty)):
                return
            has_output = bool(owner.account_audit_output.toPlainText().strip())
            self.receipt_empty.setVisible(not has_output)
            owner.account_audit_output.setVisible(has_output)
            selection = owner.account_audit_table.selectionModel()
            if not isinstance(selection, QItemSelectionModel) or not isValid(selection):
                return
            rows = sorted(selection.selectedRows(0), key=lambda i: i.row())
            selected = tuple(model.master_at(i.row()).a_number for i in rows if model.master_at(i.row()) is not None)
            if selected != self._selected:
                self._drawer_open = bool(selected)
                self._selected = selected
            self.selection_count.setText(f"当前选中 {len(selected)} 行")
            self.pending_total.setText(f"待应用 {len(owner._account_audit_decisions)} 项")
            decisions = tuple(owner._account_audit_decisions.values())
            self.pending_detail.setText(
                f"停用 {decisions.count(Disposition.PERMANENTLY_DISABLED)} · "
                f"恢复 {decisions.count(Disposition.ENABLED)} · 待复核 {decisions.count(Disposition.PENDING_REVIEW)}")
            self.reopen.setEnabled(bool(selected))
            self.drawer.setVisible(bool(selected) and self._drawer_open)
            self.filters[owner.account_audit_filter.currentIndex()].setChecked(True)
            for label in (owner.account_audit_progress, owner.account_audit_warnings):
                label.setVisible(bool(label.text().strip()))
            busy = any(b.generation_key in ("account_audit_scan", "account_audit_apply")
                       for b in getattr(owner, "_background_bindings", {}).values())
            progress = owner.account_audit_progress.text()
            status = ("进行中" if busy else "主档不可读" if model.read_error else
                      "审计过期" if model.report and not model.audit_current else
                      "尚未审计" if not model.report else "已完成")
            if not busy and ("失败" in progress or "取消" in progress):
                status = "失败" if "失败" in progress else "已取消"
            if self.status.text() != status:
                self.status.setText(status)
            state = "busy" if busy else "warning" if status != "已完成" else "success"
            if self.status.property("auditState") != state:
                self.status.setProperty("auditState", state)
                self.status.style().unpolish(self.status)
                self.status.style().polish(self.status)
                self.status.update()
            if rows and selected:
                self._sync_details(owner, model, rows[0].row(), len(selected))
        finally:
            self._syncing = False

    def _sync_details(self, owner, model, row, count):
        from ...gui import _audit_disposition_label
        master = model.master_at(row)
        entry = model.entry_at(row)
        self.context.setText("显示当前选中账号；设置决定仍须审计结果有效。" if count == 1 else
                             f"当前选中 {count} 行，以下展示 A{master.a_number} 的详情；底部决定作用于所有选中行。")
        self.detail_number.setText(f"A{master.a_number}")
        self.detail_master.setText("主档启用" if master.master_enable else "主档停用")
        if entry is not None:
            self.reason_title.setText("建议理由")
            reason = entry.suggestion_reason
            self.decision_title.setText("当前决定")
            value = owner._account_audit_decisions.get(master.a_number, entry.disposition)
            self.decision_value.setText(_audit_disposition_label(value) + ("（待应用）" if master.a_number in owner._account_audit_decisions else ""))
            self.evidence_title.setText("连续ERROR轮次")
            self.evidence.setText("\n".join(entry.evidence.consecutive_error_run_ids) or "无连续ERROR轮次。")
        else:
            self.reason_title.setText("主档备注")
            reason = master.mark
            self.decision_title.setText("主页URL")
            self.decision_value.setText(master.url)
            self.evidence_title.setText("审计状态")
            self.evidence.setText("审计过期，请手动重新审计。" if model.report else "尚未审计；这是只读主档信息。")
        if owner.account_audit_details.toPlainText() != reason:
            owner.account_audit_details.setPlainText(reason)
        self._fit_details_content()

    def _fit_details_content(self):
        """Use natural short-text heights; retain internal scrolling for long text."""
        owner = self._owner()
        if self._fitting_details or not isValid(self) or owner is None or not isValid(owner):
            return
        editor = owner.account_audit_details
        if (not isValid(editor) or not hasattr(self, "evidence_scroll")
                or not isValid(self.evidence_scroll) or not isValid(self.evidence)):
            return
        self._fitting_details = True
        try:
            editor.document().setTextWidth(max(editor.viewport().width(), 1))
            height = math.ceil(editor.document().size().height()) + 2 * editor.frameWidth() + 4
            editor.setFixedHeight(max(editor.fontMetrics().lineSpacing() + 8, min(height, 180)))
            width = max(self.evidence_scroll.viewport().width(), 1)
            height = self.evidence.heightForWidth(width)
            self.evidence_scroll.setFixedHeight(max(self.evidence.fontMetrics().lineSpacing() + 4, min(height, 110)))
        finally:
            self._fitting_details = False

    def eventFilter(self, watched, event):
        if watched is self.page:
            if event.type() == QEvent.Type.Show:
                self.sync()
        elif event.type() == QEvent.Type.Resize:
            self._fit_details_content()
        return False

    def finish_geometry(self):
        """Audit-only geometry after common card polish; no shared policy changes."""
        owner = self._owner()
        self.drawer.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.results.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.page.layout().setStretch(self.page.layout().indexOf(self.results), 1)
        owner.account_audit_details.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        owner.account_audit_output.setMinimumHeight(44)
        owner.account_audit_output.setMaximumHeight(70)
        for card in (self.execution, self.footer, self.receipt):
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.sync()
        self._fit_details_content()


class _AuditViewport(QObject):
    """The audit's table scrolls internally while actions remain in the viewport."""
    def __init__(self, wrapper, canvas):
        super().__init__(wrapper)
        self.wrapper = wrapper
        self.canvas = canvas
        wrapper.scroll.setWidgetResizable(False)
        wrapper.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        wrapper.scroll.viewport().installEventFilter(self)
        self.resize_canvas()

    def resize_canvas(self):
        if not isValid(self.wrapper) or not isValid(self.canvas):
            return
        viewport = self.wrapper.scroll.viewport()
        self.canvas.resize(max(viewport.width(), 1), max(viewport.height(), 1))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.resize_canvas()
        return False


def reflow_audit_page(page, root, items):
    owner = page._audit_owner()
    AuditPagePresenter(page, root, items, owner)


def attach_audit_viewport(wrapper, canvas):
    presenter = getattr(wrapper.legacy_page, "_audit_presenter", None)
    if presenter is not None:
        presenter.finish_geometry()
        wrapper._audit_viewport = _AuditViewport(wrapper, canvas)


from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QSpinBox
from PySide6.QtWidgets import QTableView
from PySide6.QtWidgets import QTextEdit

def build_account_audit_page(owner, *, account_model_factory) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)

    controls = QHBoxLayout()
    owner.account_audit_refresh_button = declare_button_role(QPushButton("重新审计"), 'primary')
    owner.account_audit_refresh_button.clicked.connect(
        owner._start_account_audit_scan
    )
    controls.addWidget(owner.account_audit_refresh_button)
    controls.addWidget(QLabel("连续错误阈值"))
    owner.account_audit_error_threshold = owner._spin(1, 100, 5)
    owner.account_audit_error_threshold.setButtonSymbols(
        QSpinBox.ButtonSymbols.NoButtons
    )
    controls.addWidget(owner.account_audit_error_threshold)
    controls.addWidget(QLabel("最少证据轮次"))
    owner.account_audit_minimum_runs = owner._spin(1, 100, 3)
    owner.account_audit_minimum_runs.setButtonSymbols(
        QSpinBox.ButtonSymbols.NoButtons
    )
    controls.addWidget(owner.account_audit_minimum_runs)
    owner.account_audit_native_logs = QCheckBox("含原生日志分析（慢）")
    owner.account_audit_native_logs.setChecked(False)
    owner.account_audit_native_logs.setToolTip(
        "默认关闭。日常查看、筛选和查重时只读取任务汇总，速度更快。\n"
        "准备永久停用账号，或需要核查 403、私密和异常原因时再勾选；"
        "开启后会读取历史任务记录的精确原生日志区间，耗时更长。\n"
        "这不是实时联网检测；分析结果仍只是建议，不会自动修改账号状态。"
    )
    controls.addWidget(owner.account_audit_native_logs)
    owner.account_audit_open_home_button = declare_button_role(QPushButton("打开主页"), 'secondary')
    owner.account_audit_open_home_button.setToolTip(
        "从当前正式主档按选中 A 编号读取并打开主页。"
    )
    owner.account_audit_open_home_button.clicked.connect(
        owner._open_account_audit_profile
    )
    owner.account_audit_open_home_button.setEnabled(False)
    owner._homepage_buttons.append(owner.account_audit_open_home_button)
    controls.addWidget(owner.account_audit_open_home_button)
    controls.addStretch()
    owner.account_audit_cancel_button = declare_button_role(QPushButton("取消当前审计操作"), 'danger')
    owner.account_audit_cancel_button.setEnabled(False)
    owner.account_audit_cancel_button.clicked.connect(
        owner._cancel_account_audit_task
    )
    controls.addWidget(owner.account_audit_cancel_button)
    layout.addLayout(controls)

    owner.account_audit_notice = QLabel(
        "这里的建议不会自动生效。永久停用只在你选择并确认应用后才写入主档。"
    )
    owner.account_audit_notice.setWordWrap(True)
    owner.account_audit_notice.setStyleSheet(
        f'color:{PageColors.AUDIT_WARNING_TEXT}; background:{PageColors.AUDIT_WARNING_BACKGROUND}; padding:6px; border:1px solid {PageColors.AUDIT_WARNING_BORDER};'
    )
    layout.addWidget(owner.account_audit_notice)
    owner.account_audit_summary = QLabel("尚未审计。")
    owner.account_audit_summary.setWordWrap(True)
    layout.addWidget(owner.account_audit_summary)
    owner.account_audit_progress = QLabel("")
    owner.account_audit_progress.setWordWrap(True)
    layout.addWidget(owner.account_audit_progress)
    owner.account_audit_warnings = QLabel("")
    owner.account_audit_warnings.setWordWrap(True)
    owner.account_audit_warnings.setStyleSheet(f'color:{PageColors.AUDIT_WARNING_ACCENT};')
    layout.addWidget(owner.account_audit_warnings)

    filters = QHBoxLayout()
    filters.addWidget(QLabel("筛选"))
    owner.account_audit_filter = QComboBox()
    for label, value in (
        ("全部", "all"),
        ("建议停用", "suggest_disable"),
        ("建议恢复", "suggest_reenable"),
        ("需复核", "review"),
        ("重复", "duplicate"),
        ("已停用", "disabled"),
    ):
        owner.account_audit_filter.addItem(label, value)
    owner.account_audit_filter.currentIndexChanged.connect(
        owner._apply_account_audit_filter
    )
    filters.addWidget(owner.account_audit_filter)
    filters.addWidget(QLabel("查找 A 编号"))
    owner.account_audit_search = QLineEdit()
    owner.account_audit_search.setPlaceholderText("例如 A912")
    owner.account_audit_search.textChanged.connect(
        owner._apply_account_audit_filter
    )
    filters.addWidget(owner.account_audit_search)
    filters.addStretch()
    owner.account_audit_visible_count = QLabel("显示 0 / 0")
    filters.addWidget(owner.account_audit_visible_count)
    layout.addLayout(filters)

    owner._account_audit_model = account_model_factory(page)
    owner.account_audit_table = QTableView()
    owner.account_audit_table.setModel(owner._account_audit_model)
    owner.account_audit_table.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    owner.account_audit_table.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
    )
    owner.account_audit_table.setEditTriggers(
        QAbstractItemView.EditTrigger.NoEditTriggers
    )
    owner.account_audit_table.setAlternatingRowColors(True)
    owner.account_audit_table.setSortingEnabled(False)
    header = owner.account_audit_table.horizontalHeader()
    header.setStretchLastSection(False)
    for column in range(7):
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
    header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
    owner.account_audit_table.setColumnWidth(2, 48)
    owner.account_audit_table.selectionModel().selectionChanged.connect(
        owner._show_account_audit_selection_details
    )
    owner.account_audit_table.selectionModel().selectionChanged.connect(
        owner._update_profile_button_states
    )
    layout.addWidget(owner.account_audit_table, 1)

    owner.account_audit_details = QTextEdit()
    owner.account_audit_details.setReadOnly(True)
    owner.account_audit_details.setMinimumHeight(180)
    owner.account_audit_details.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Expanding,
    )
    owner.account_audit_details.setPlaceholderText(
        "选择一行查看建议理由及连续错误轮次。"
    )
    layout.addWidget(owner.account_audit_details)

    decisions = QHBoxLayout()
    decisions.addWidget(QLabel("我的决定（对选中行）"))
    owner.account_audit_decision_buttons: list[QPushButton] = []
    for label, disposition, role in (
        ("继续启用", Disposition.ENABLED, 'secondary'),
        ("永久停用", Disposition.PERMANENTLY_DISABLED, 'secondary'),
        ("待复核", Disposition.PENDING_REVIEW, 'secondary'),
    ):
        button = declare_button_role(QPushButton(label), role)
        button.clicked.connect(
            lambda _checked=False, value=disposition: owner._set_account_audit_disposition(
                value
            )
        )
        owner.account_audit_decision_buttons.append(button)
        decisions.addWidget(button)
    decisions.addStretch()
    owner.account_audit_pending = QLabel("待应用：停用 0 · 恢复 0 · 待复核 0")
    decisions.addWidget(owner.account_audit_pending)
    layout.addLayout(decisions)

    actions = QHBoxLayout()
    owner.account_audit_apply_button = declare_button_role(QPushButton("预览并应用决定"), 'primary')
    owner.account_audit_apply_button.clicked.connect(
        owner._preview_and_apply_account_audit
    )
    actions.addWidget(owner.account_audit_apply_button)
    owner.account_audit_clear_button = declare_button_role(QPushButton("清空未应用的决定"), 'danger')
    owner.account_audit_clear_button.clicked.connect(
        owner._clear_account_audit_decisions
    )
    actions.addWidget(owner.account_audit_clear_button)
    actions.addStretch()
    layout.addLayout(actions)

    owner.account_audit_output = QTextEdit()
    owner.account_audit_output.setReadOnly(True)
    owner.account_audit_output.setMaximumHeight(90)
    layout.addWidget(owner.account_audit_output)
    return page
