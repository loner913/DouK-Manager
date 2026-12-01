"""Dashboard metric card used by the V0.1.7 overview."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..icons import icon_pixmap
from ..theme.tokens import UiMetrics
from .overview_details import OverviewHelpButton


_METRIC_ICONS = {
    "计划账号": "users",
    "成功账号": "check",
    "失败账号": "warning",
    "下载文件": "download",
    "待处理观察": "clock",
    "可靠性": "shield",
}
_METRIC_ICON_COLOURS = {
    "primary": "#1677FF",
    "success": "#128A57",
    "info": "#1288BB",
    "violet": "#64748B",
    "danger": "#D23A4C",
    "warning": "#C97B06",
}


class MetricCard(QFrame):
    """Read-only KPI card with a crisp vector icon tile."""

    def __init__(
        self,
        title: str,
        *,
        value: str = "—",
        note: str = "",
        icon_text: str = "",
        tone: str = "primary",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setProperty("modernCard", True)
        self.setProperty("metricCard", True)
        self.setMinimumHeight(96)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 13, 14, 13)
        root.setSpacing(12)

        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("modernMetricIcon")
        self.icon_label.setProperty("tone", tone)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setFixedSize(44, 44)
        icon_name = _METRIC_ICONS.get(title, "chart")
        self.icon_label.setPixmap(
            icon_pixmap(icon_name, _METRIC_ICON_COLOURS.get(tone, _METRIC_ICON_COLOURS["primary"]), 20)
        )
        root.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        content = QVBoxLayout()
        content.setSpacing(3)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("modernMetricTitle")
        self.value_label = QLabel(value, self)
        self.value_label.setObjectName("modernMetricValue")
        self.value_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.note_label = QLabel(note, self)
        self.note_label.setObjectName("modernMetricNote")
        self.note_label.setWordWrap(True)

        content.addStretch(1)
        headline = QHBoxLayout()
        headline.setSpacing(4)
        headline.addWidget(self.title_label)
        self.help_button = OverviewHelpButton(self)
        self.help_button.hide()
        headline.addWidget(self.help_button)
        headline.addStretch(1)
        content.addLayout(headline)
        content.addWidget(self.value_label)
        content.addWidget(self.note_label)
        content.addStretch(1)
        root.addLayout(content, 1)

    def set_explanation(self, title: str, body: str, source: str) -> None:
        self.help_button.set_explanation(title, body, source)
        self.help_button.show()

    def set_metric(self, value: object, *, note: str = "") -> None:
        self.value_label.setText("—" if value is None else str(value))
        self.note_label.setText(note)
