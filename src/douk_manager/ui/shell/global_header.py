"""Top application bar for the modern DouK Manager shell."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Signal, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOption,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ..icons import vector_icon
from ..theme.tokens import UiMetrics
from ..widgets.centered_action import CenteredIconToolButton
from ..widgets.status_pill import StatusKind, StatusPill


class _StatusSummaryButton(CenteredIconToolButton):
    """Size the painted icon/text group without extra native button gutters."""

    def sizeHint(self) -> QSize:
        group_width = self.fontMetrics().horizontalAdvance(self.text())
        if not self.icon().isNull():
            group_width += self.iconSize().width() + 6
        return QSize(group_width + 20, 28)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class _StatusActionButton(QPushButton):
    """Fit the action label while keeping the original button behavior."""

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 18, 24)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class _StatusMenuRow(QFrame):
    """Stable, design-aligned row used inside the status detail panel."""

    action_requested = Signal(str)

    _STATE_LABELS = {
        StatusKind.SUCCESS.value: "正常",
        StatusKind.INFO.value: "运行中",
        StatusKind.WARNING.value: "告警",
        StatusKind.DANGER.value: "异常",
        StatusKind.NEUTRAL.value: "检查中",
    }

    def __init__(
        self,
        key: str,
        label: str,
        value: str,
        kind: StatusKind,
        action_label: str,
        action_enabled: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("modernStatusMenuRow")
        self.setFixedHeight(42)

        root = QHBoxLayout(self)
        root.setContentsMargins(13, 4, 13, 4)
        root.setSpacing(9)

        self.state_slot = QWidget(self)
        self.state_slot.setFixedSize(58, 24)
        state_slot_layout = QHBoxLayout(self.state_slot)
        state_slot_layout.setContentsMargins(0, 0, 0, 0)
        state_slot_layout.setSpacing(0)
        self.state = QFrame(self.state_slot)
        self.state.setObjectName("modernStatusMenuState")
        state_layout = QHBoxLayout(self.state)
        state_layout.setContentsMargins(8, 0, 8, 0)
        state_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state.setFixedHeight(24)
        self.state.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.state_text = QLabel(self.state)
        self.state_text.setObjectName("modernStatusMenuStateText")
        self.state_text.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.state_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        state_layout.addWidget(self.state_text)
        state_slot_layout.addWidget(self.state, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        state_slot_layout.addStretch(1)

        self.name = QLabel(label, self)
        self.name.setObjectName("modernStatusMenuName")
        self.name.setFixedWidth(66)
        self.value = QLabel(value, self)
        self.value.setObjectName("modernStatusMenuValue")
        self.value.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.action = _StatusActionButton(action_label, self)
        self.action.setObjectName("modernStatusMenuAction")
        self.action.setFixedHeight(24)
        self.action.setMinimumWidth(0)
        self.action.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.action.setEnabled(action_enabled)
        if action_enabled:
            self.action.setCursor(Qt.CursorShape.PointingHandCursor)
            self.action.clicked.connect(lambda: self.action_requested.emit(self.key))

        self.action_slot = QWidget(self)
        self.action_slot.setFixedSize(82, 24)
        action_slot_layout = QHBoxLayout(self.action_slot)
        action_slot_layout.setContentsMargins(0, 0, 0, 0)
        action_slot_layout.setSpacing(0)
        action_slot_layout.addWidget(self.action, 0, Qt.AlignmentFlag.AlignCenter)

        root.addWidget(self.state_slot, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.name)
        root.addWidget(self.value, 1)
        root.addWidget(self.action_slot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_status(value=value, kind=kind)

    def set_status(self, *, value: str, kind: StatusKind) -> None:
        kind_value = kind.value
        state_text = self._STATE_LABELS.get(kind_value, "检查中")
        if value == "未运行" and kind is StatusKind.SUCCESS:
            state_text = "空闲"
        if self.value.text() != value:
            self.value.setText(value)
        if self.state_text.text() == state_text and self.state.property("statusKind") == kind_value:
            return
        self.state_text.setText(state_text)
        for widget in (self.state, self.state_text):
            if widget.property("statusKind") == kind_value:
                continue
            widget.setProperty("statusKind", kind_value)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.state.setFixedWidth(self.state_text.fontMetrics().horizontalAdvance(state_text) + 18)

    def set_content(
        self,
        *,
        label: str,
        value: str,
        kind: StatusKind,
        action_label: str,
        action_enabled: bool,
    ) -> None:
        """Update a row in place without changing the visible panel widget."""
        self.name.setText(label)
        self.action.setText(action_label)
        self.action.setEnabled(action_enabled)
        self.set_status(value=value, kind=kind)


class _StatusMenuSurface(QFrame):
    """Paint the stylesheet surface while leaving rounded corners transparent."""

    def paintEvent(self, event) -> None:
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(
            QStyle.PrimitiveElement.PE_Widget,
            option,
            painter,
            self,
        )
        painter.end()


class _StatusMenuPanel(_StatusMenuSurface):
    """Fixed-width status detail surface matching the design reference."""

    action_requested = Signal(str)
    settings_requested = Signal()

    def __init__(
        self,
        rows: tuple[_StatusMenuRow, ...],
        summary_note: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("modernStatusMenuPanel")
        self.setFixedWidth(UiMetrics.STATUS_MENU_WIDTH)
        # Let the stylesheet own the rounded surface.  QFrame's native
        # StyledPanel frame is rectangular and can paint over the QSS corner
        # pixels when child surfaces are laid out inside this widget.
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # A stylesheet rounded rect must expose the parent surface outside its
        # arc.  Without translucency Qt backs the child widget with an opaque
        # rectangle, which makes the four outer corners look squared off.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.rows = rows

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(7)

        detail_card = _StatusMenuSurface(self)
        detail_card.setObjectName("modernStatusMenuDetail")
        detail_card.setFrameShape(QFrame.Shape.NoFrame)
        detail_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        detail_card.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(0)

        title = QLabel("系统状态明细", detail_card)
        title.setObjectName("modernStatusMenuTitle")
        detail_layout.addWidget(title)
        for row in rows:
            row.setParent(detail_card)
            detail_layout.addWidget(row)
            row.action_requested.connect(self.action_requested.emit)
        root.addWidget(detail_card)
        self.detail_card = detail_card

        note = QLabel(summary_note, self)
        note.setObjectName("modernStatusMenuNote")
        note.setWordWrap(True)
        self.note = note
        root.addWidget(note)


class GlobalHeader(QWidget):
    """Presentation-only header with real page-navigation search."""

    search_submitted = Signal(str)
    command_requested = Signal()
    settings_requested = Signal()
    status_action_requested = Signal(str)

    def __init__(
        self,
        *,
        product_name: str = "DouK Manager",
        workspace_label: str = f"全流程工作区 · V{__version__}",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setObjectName("modernHeader")
        self.setFixedHeight(UiMetrics.HEADER_HEIGHT)
        self._compact = False

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 8, 16, 8)
        root.setSpacing(12)

        self.brand_icon = QLabel("D", self)
        self.brand_icon.setObjectName("modernBrandIcon")
        self.brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.brand_icon.setFixedSize(36, 36)
        root.addWidget(self.brand_icon)

        self.brand_block = QWidget(self)
        self.brand_block.setMinimumWidth(176)
        brand = QVBoxLayout(self.brand_block)
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setSpacing(1)
        self.product_label = QLabel(product_name, self.brand_block)
        self.product_label.setObjectName("modernProductName")
        self.workspace_label = QLabel(workspace_label, self.brand_block)
        self.workspace_label.setObjectName("modernWorkspaceLabel")
        brand.addWidget(self.product_label)
        brand.addWidget(self.workspace_label)
        root.addWidget(self.brand_block)

        self.search = QLineEdit(self)
        self.search.setProperty("modernControl", True)
        self.search.setObjectName("modernGlobalSearch")
        self.search.setPlaceholderText("搜索页面、功能、账号或任务")
        self.search.setMinimumWidth(UiMetrics.HEADER_SEARCH_MIN_WIDTH)
        self.search.setMaximumWidth(UiMetrics.HEADER_SEARCH_MAX_WIDTH)
        self.search.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.search.addAction(
            vector_icon("search", color="#8A9AAF", size=18),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.returnPressed.connect(
            lambda: self.search_submitted.emit(self.search.text().strip())
        )
        self.search_slot = QWidget(self)
        self.search_slot.setObjectName("modernGlobalSearchSlot")
        search_slot_layout = QHBoxLayout(self.search_slot)
        search_slot_layout.setContentsMargins(0, 0, 0, 0)
        search_slot_layout.setSpacing(0)
        search_slot_layout.addStretch(1)
        search_slot_layout.addWidget(self.search, 1)
        search_slot_layout.addStretch(1)
        root.addWidget(self.search_slot, 1)
        self.search_button = QToolButton(self)
        self.search_button.setObjectName("modernSearchButton")
        self.search_button.setIcon(vector_icon("search", color="#60738E", size=18))
        self.search_button.setAccessibleName("打开命令面板")
        self.search_button.setToolTip("打开命令面板（Ctrl+K）")
        self.search_button.setVisible(False)
        self.search_button.clicked.connect(self.command_requested.emit)
        root.addWidget(self.search_button)

        self.collector_status = StatusPill(
            "采集服务", "未知", kind=StatusKind.NEUTRAL, parent=self
        )
        self.download_status = StatusPill(
            "下载进程", "未知", kind=StatusKind.NEUTRAL, parent=self
        )
        self.database_status = StatusPill(
            "数据库", "未知", kind=StatusKind.NEUTRAL, parent=self
        )
        self.volume_status = StatusPill(
            "Volume", "未知", kind=StatusKind.NEUTRAL, parent=self
        )
        self.status_pills = (
            self.collector_status,
            self.download_status,
            self.database_status,
            self.volume_status,
        )
        self.status_summary = _StatusSummaryButton(self)
        self.status_summary.setObjectName("modernStatusSummary")
        self.status_summary.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.status_summary.setIconSize(QSize(13, 13))
        self.status_summary.setFixedHeight(28)
        self.status_summary.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.status_summary.setToolTip("查看采集、下载、数据库和 Volume 状态")
        # Keep a hidden compatibility menu for the existing settings action
        # contract.  The visible detail surface is a stable tool window, not a
        # transient QMenu: losing focus while taking a screenshot must not hide
        # the four status rows.
        self.status_menu = QMenu(self)
        self.status_menu.setObjectName("modernStatusMenu")
        self._status_menu_action = self.status_menu.addAction("前往设置")
        self._status_menu_action.triggered.connect(self._handle_settings_request)
        self.status_summary.clicked.connect(self._toggle_status_panel)
        self._summary_signature: tuple[str, str] | None = None
        self._startup_state = "BOOTSTRAPPING"
        self._status_menu_panel: _StatusMenuPanel | None = None
        for pill in self.status_pills:
            pill.hide()
        self._status_summary_slot = QWidget(self)
        self._status_summary_slot.setFixedWidth(108)
        summary_slot_layout = QHBoxLayout(self._status_summary_slot)
        summary_slot_layout.setContentsMargins(0, 0, 0, 0)
        summary_slot_layout.setSpacing(0)
        summary_slot_layout.addStretch(1)
        summary_slot_layout.addWidget(self.status_summary, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self._status_summary_slot)
        self.theme_button = QPushButton(self)
        self.theme_button.setObjectName("modernThemeToggle")
        self.theme_button.setFixedSize(28, 28)
        self.theme_button.setStyleSheet(
            "QPushButton#modernThemeToggle { min-width: 26px; min-height: 26px; padding: 0px; }"
        )
        self.theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        root.addWidget(self.theme_button)

        self._refresh_status_menu()

    def set_compact(self, compact: bool) -> None:
        if self._compact == compact:
            return
        self._compact = compact
        self.workspace_label.setVisible(not compact)
        self.product_label.setVisible(not compact)
        self.brand_block.setVisible(not compact)
        self.search_slot.setVisible(not compact)
        self.search.setVisible(not compact)
        self.search_button.setVisible(compact)
        for pill in self.status_pills:
            pill.set_compact(compact)

    def sync_status_summary(self, *, startup_state: str | None = None) -> None:
        """Mirror existing status sources and the original startup result."""
        if startup_state is not None:
            self._startup_state = startup_state
        kinds = [pill.property("statusKind") or StatusKind.NEUTRAL.value for pill in self.status_pills]
        if self._startup_state == "DEGRADED_READ_ONLY":
            kind, value = StatusKind.DANGER.value, "只读保护"
        elif StatusKind.DANGER.value in kinds:
            kind, value = StatusKind.DANGER.value, "异常"
        elif StatusKind.WARNING.value in kinds:
            kind, value = StatusKind.WARNING.value, "待处理"
        elif self._startup_state != "READY" or StatusKind.NEUTRAL.value in kinds:
            kind, value = StatusKind.NEUTRAL.value, "检查中"
        elif StatusKind.INFO.value in kinds:
            kind, value = StatusKind.INFO.value, "运行中"
        else:
            kind, value = StatusKind.SUCCESS.value, "就绪"
        signature = (kind, value)
        if self._summary_signature == signature:
            return
        self._summary_signature = signature
        self.status_summary.setText(value)
        self.status_summary.setIcon(vector_icon(
            "status-dot",
            color={
                StatusKind.DANGER.value: "#FF7182",
                StatusKind.WARNING.value: "#E6A63A",
                StatusKind.INFO.value: "#4DB5E3",
                StatusKind.SUCCESS.value: "#2BC18D",
                StatusKind.NEUTRAL.value: "#CF8B16",
            }[kind],
            size=13,
        ))
        self.status_summary.setProperty("statusKind", kind)
        self.status_summary.style().unpolish(self.status_summary)
        self.status_summary.style().polish(self.status_summary)

    def _status_row_specs(self):
        specs = (
            ("collector", self.collector_status, "打开", True),
            ("download", self.download_status, "—", False),
            ("database", self.database_status, None, None),
            ("volume", self.volume_status, None, None),
        )
        rows = []
        for key, pill, default_action, default_enabled in specs:
            kind_value = pill.property("statusKind") or StatusKind.NEUTRAL.value
            kind = StatusKind(kind_value)
            action_label = default_action
            action_enabled = default_enabled
            if action_label is None:
                needs_settings = kind in {StatusKind.WARNING, StatusKind.DANGER}
                action_label = "前往设置" if needs_settings else "—"
                action_enabled = needs_settings
            rows.append(
                (
                    key,
                    pill.label.text(),
                    pill.value.text(),
                    kind,
                    action_label,
                    action_enabled,
                )
            )
        return tuple(rows)

    def _refresh_status_menu(self) -> None:
        """Refresh the stable detail surface without destroying its rows."""
        self.sync_status_summary()
        summary_kind = (
            StatusKind(self._summary_signature[0])
            if self._summary_signature is not None
            else StatusKind.NEUTRAL
        )
        note = {
            StatusKind.SUCCESS: "就绪 · 启动检查完成，4 项状态均正常",
            StatusKind.INFO: "状态正常 · 当前有服务正在运行",
            StatusKind.WARNING: "有告警 · 请按明细中的动作处理",
            StatusKind.DANGER: "异常或只读保护 · 请按明细中的动作处理",
            StatusKind.NEUTRAL: "正在检查 · 状态完成后会自动更新",
        }.get(summary_kind, "状态明细")
        rows = self._status_row_specs()
        panel = self._status_menu_panel
        if panel is None:
            panel_host = self.parentWidget() or self
            panel = _StatusMenuPanel(
                tuple(
                    _StatusMenuRow(
                        key=key,
                        label=label,
                        value=value,
                        kind=kind,
                        action_label=action_label,
                        action_enabled=action_enabled,
                    )
                    for key, label, value, kind, action_label, action_enabled in rows
                ),
                note,
                panel_host,
            )
            # Keep the detail surface inside the modern shell. A top-level
            # Qt.Tool window is treated as transient by Windows and may close
            # when a screenshot or another foreground action takes focus.
            panel.setWindowFlags(Qt.WindowType.Widget)
            panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            panel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            panel.action_requested.connect(self._handle_status_action)
            panel.settings_requested.connect(self._handle_settings_request)
            panel.hide()
            self._status_menu_panel = panel
        else:
            for existing, current in zip(panel.rows, rows):
                existing.set_content(
                    label=current[1],
                    value=current[2],
                    kind=current[3],
                    action_label=current[4],
                    action_enabled=current[5],
                )
        panel.note.setText(note)
        panel.adjustSize()

    def _toggle_status_panel(self) -> None:
        panel = self._status_menu_panel
        if panel is not None and panel.isVisible():
            panel.hide()
            return
        self._refresh_status_menu()
        panel = self._status_menu_panel
        if panel is None:
            return
        panel_host = self.parentWidget() or self
        summary_top_left = self.status_summary.mapTo(panel_host, QPoint(0, 0))
        x = summary_top_left.x() + self.status_summary.width() - panel.width()
        y = self.mapTo(panel_host, QPoint(0, self.height() + 8)).y()
        margin = 8
        x = max(margin, min(x, panel_host.width() - panel.width() - margin))
        y = max(margin, min(y, panel_host.height() - panel.height() - margin))
        panel.show()
        panel.move(x, y)
        panel.raise_()

    def _handle_status_action(self, key: str) -> None:
        if self._status_menu_panel is not None:
            self._status_menu_panel.hide()
        if key in {"database", "volume"}:
            self._handle_settings_request()
            return
        self.status_action_requested.emit(key)

    def _handle_settings_request(self) -> None:
        if self._status_menu_panel is not None:
            self._status_menu_panel.hide()
        self.status_menu.hide()
        self.settings_requested.emit()
