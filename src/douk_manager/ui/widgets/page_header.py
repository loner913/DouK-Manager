"""Fixed page-level header shared by the modern feature surfaces."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..theme.tokens import UiMetrics


class PageHeader(QWidget):
    """Keep page identity and page-level actions outside the scrolling surface."""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setObjectName("modernPageHeader")
        self.setFixedHeight(UiMetrics.PAGE_HEADER_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QHBoxLayout(self)
        root.setContentsMargins(
            UiMetrics.CONTENT_GUTTER,
            0,
            UiMetrics.CONTENT_GUTTER,
            0,
        )
        root.setSpacing(UiMetrics.SPACE_L)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        self.title = QLabel(title, self)
        self.title.setObjectName("modernPageHeaderTitle")
        self.subtitle = QLabel(subtitle, self)
        self.subtitle.setObjectName("modernPageHeaderSubtitle")
        self.subtitle.setWordWrap(True)
        text.addWidget(self.title)
        text.addWidget(self.subtitle)
        root.addLayout(text, 1)

        self.actions = QWidget(self)
        self.actions.setObjectName("modernPageHeaderActions")
        actions_layout = QHBoxLayout(self.actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(UiMetrics.SPACE_S)
        root.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignVCenter)

    def add_action(self, widget: QWidget) -> None:
        """Add an existing page action without changing its signal wiring."""
        widget.setParent(self.actions)
        self.actions.layout().addWidget(widget)


__all__ = ["PageHeader"]
