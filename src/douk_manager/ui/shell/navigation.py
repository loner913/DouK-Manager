"""Left-side navigation shell for the modern interface."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QSize, Signal, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..icons import vector_icon
from ..theme.tokens import UiMetrics


@dataclass(frozen=True, slots=True)
class NavigationItem:
    route: str
    label: str
    icon_text: str = ""
    placement: str = "main"
    section: str = ""


class _NavigationButton(QPushButton):
    """Navigation button with a separate, state-aware badge surface."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._badge_count = 0
        self._badge_kind = "none"
        self._collapsed = False
        self.badge = QLabel(self)
        self.badge.setObjectName("modernNavigationBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.hide()
        self.toggled.connect(self._sync_badge)

    def set_badge(self, count: int, kind: str) -> None:
        self._badge_count = max(0, int(count))
        self._badge_kind = kind if self._badge_count else "none"
        self._sync_badge()
        self._position_badge()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self._sync_badge()
        self._position_badge()

    def _sync_badge(self, _checked: bool = False) -> None:
        visible = bool(self._badge_count) and not self._collapsed
        self.badge.setText(str(self._badge_count))
        self.badge.setVisible(visible)
        self.badge.setProperty("badgeKind", self._badge_kind)
        self.badge.setProperty("selected", self.isChecked())
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _position_badge(self) -> None:
        if not self.badge.isVisible():
            return
        width = max(18, self.badge.sizeHint().width() + 6)
        height = 18
        self.badge.setFixedSize(width, height)
        self.badge.move(self.width() - width - 12, (self.height() - height) // 2)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._position_badge()


_ICON_BY_LABEL = {
    "总览": "home",
    "账号任务": "clipboard",
    "账号审计": "shield",
    "批次生成": "plus-square",
    "下载队列": "download",
    "账号采集": "users",
    "观察名单": "watchlist",
    "截图与索引": "image",
    "下载结果": "folder",
    "结果看板": "chart",
    "设置": "settings",
    "日志定位": "folder",
}


class NavigationSidebar(QWidget):
    """Pure navigation view with font-independent vector icons."""

    SECTION_TITLES = {
        "overview": "概览",
        "production": "生产",
        "account-data": "账号数据",
        "assets": "资产",
        "locate-maintenance": "定位与维护",
    }

    route_requested = Signal(str)
    activity_requested = Signal()

    def __init__(
        self,
        items: tuple[NavigationItem, ...],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setObjectName("modernSidebar")
        self.setFixedWidth(UiMetrics.SIDEBAR_WIDTH)
        self._collapsed = False
        self._badges = {}
        self._items = {item.route: item for item in items}
        self._section_labels: list[QLabel] = []

        self._buttons: dict[str, _NavigationButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 12, 11, 12)
        layout.setSpacing(2)

        self._main_scroll = QScrollArea(self)
        self._main_scroll.setObjectName("modernSidebarScroll")
        self._main_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._main_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._main_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._main_scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("modernSidebarScrollContent")
        content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(layout.spacing())

        main_items = tuple(item for item in items if item.placement != "bottom")
        bottom_items = tuple(item for item in items if item.placement == "bottom")
        previous_section = None
        for item in main_items:
            section = item.section or None
            if section != previous_section:
                if section is not None:
                    section_label = QLabel(self.SECTION_TITLES.get(section, section), content)
                    section_label.setObjectName("modernNavSectionTitle")
                    section_label.setProperty("navigationSection", section)
                    main_layout.addWidget(section_label)
                    self._section_labels.append(section_label)
                previous_section = section
            button = self._make_button(item, content)
            button.installEventFilter(self)
            main_layout.addWidget(button)

        main_layout.addStretch(1)
        self._main_scroll.setWidget(content)
        layout.addWidget(self._main_scroll, 1)
        self.activity_button = _NavigationButton("活动中心", self)
        self.activity_button.setProperty("navigationItem", True)
        self.activity_button.setIcon(vector_icon("clipboard", color="#60738E", size=UiMetrics.NAV_ICON_SIZE))
        self.activity_button.setIconSize(QSize(UiMetrics.NAV_ICON_SIZE, UiMetrics.NAV_ICON_SIZE))
        self.activity_button.setAccessibleName("打开活动中心")
        self.activity_button.clicked.connect(self.activity_requested.emit)
        self._activity_count = None
        self.set_activity_count(0)
        layout.addWidget(self.activity_button)
        if bottom_items:
            divider = QFrame(self)
            divider.setObjectName("modernSidebarDivider")
            divider.setFrameShape(QFrame.Shape.HLine)
            layout.addWidget(divider)
            layout.addSpacing(5)
            for item in bottom_items:
                layout.addWidget(self._make_button(item, self))

    def _make_button(self, item: NavigationItem, parent: QWidget) -> _NavigationButton:
        button = _NavigationButton(item.label, parent)
        button.setCheckable(True)
        button.setProperty("navigationItem", True)
        button.setProperty("placement", item.placement)
        button.setProperty("navigationSection", item.section or "none")
        button.setProperty("navBadgeKind", "none")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(item.label)
        button.setAccessibleName(item.label)
        icon_name = _ICON_BY_LABEL.get(item.label, "home")
        button.setIcon(
            vector_icon(
                icon_name,
                color="#60738E",
                checked_color="#1677FF",
                size=UiMetrics.NAV_ICON_SIZE,
            )
        )
        button.setIconSize(QSize(UiMetrics.NAV_ICON_SIZE, UiMetrics.NAV_ICON_SIZE))
        button.clicked.connect(
            lambda checked=False, route=item.route: self.route_requested.emit(route)
        )
        self._group.addButton(button)
        self._buttons[item.route] = button
        return button

    @property
    def items(self) -> tuple[NavigationItem, ...]:
        return tuple(self._items.values())

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if (
            isinstance(watched, _NavigationButton)
            and event.type() == QEvent.Type.FocusIn
            and event.reason() != Qt.FocusReason.MouseFocusReason
        ):
            self._main_scroll.ensureWidgetVisible(watched, 0, 0)
        return super().eventFilter(watched, event)

    def set_collapsed(self, collapsed: bool) -> None:
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        for route, button in self._buttons.items():
            item = self._items[route]
            count = self._badges.get(route, 0)
            button.setText(str(count) if collapsed and count else "" if collapsed else item.label)
            button.setIconSize(
                QSize(
                    23 if collapsed else UiMetrics.NAV_ICON_SIZE,
                    23 if collapsed else UiMetrics.NAV_ICON_SIZE,
                )
            )
            button.set_collapsed(collapsed)
            button.setProperty("collapsed", collapsed)
            button.style().unpolish(button)
            button.style().polish(button)
        for section_label in self._section_labels:
            section_label.setVisible(not collapsed)
        self.activity_button.set_collapsed(collapsed)
        self.activity_button.setText(str(self._activity_count) if collapsed and self._activity_count else "" if collapsed else "活动中心")
        self.activity_button.setProperty("collapsed", collapsed)
        self._main_scroll.widget().layout().activate()
        self.setFixedWidth(
            UiMetrics.SIDEBAR_COLLAPSED_WIDTH
            if collapsed
            else UiMetrics.SIDEBAR_WIDTH
        )

    def set_activity_count(self, count: int) -> None:
        if self._activity_count == count:
            return
        self._activity_count = count
        self.activity_button.set_badge(count, "activity")
        self.activity_button.setText(str(count) if self._collapsed and count else "" if self._collapsed else "活动中心")
        self.activity_button.setToolTip(f"活动中心 · {count} 项进行中；查看任务与不可用原因")

    def apply_activity_palette(self, palette) -> None:
        self.activity_button.setIcon(vector_icon("clipboard", color=palette.text_muted, size=UiMetrics.NAV_ICON_SIZE))

    def set_current_route(self, route: str) -> None:
        button = self._buttons.get(route)
        if button is not None:
            button.setChecked(True)
            if self._main_scroll.isAncestorOf(button):
                self._main_scroll.ensureWidgetVisible(button, 0, 0)

    def set_badge(self, label: str, count: int, urgent: bool = False) -> None:
        for route, item in self._items.items():
            if item.label != label:
                continue
            button = self._buttons[route]
            kind = "alert" if urgent else "pending" if count else "none"
            if self._badges.get(route) == count and button.property("navBadgeKind") == kind:
                return
            self._badges[route] = count
            button.setText(str(count) if self._collapsed and count else "" if self._collapsed else label)
            button.setToolTip(f"{label} · 待处理 {count}")
            button.set_badge(count, kind)
            if button.property("navBadgeKind") != kind:
                button.setProperty("navBadgeKind", kind)
                button.style().unpolish(button)
                button.style().polish(button)

    def route_for_query(self, query: str) -> str | None:
        needle = query.strip().casefold()
        if not needle:
            return None
        exact = next(
            (
                item.route
                for item in self._items.values()
                if item.label.casefold() == needle
            ),
            None,
        )
        if exact is not None:
            return exact
        return next(
            (
                item.route
                for item in self._items.values()
                if needle in item.label.casefold()
            ),
            None,
        )
