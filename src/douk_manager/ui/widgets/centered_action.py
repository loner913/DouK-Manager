"""Paint an icon and its label as one centered group without changing clicks."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QIcon, QPalette
from PySide6.QtWidgets import (
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStyleOptionToolButton,
    QStylePainter,
    QToolButton,
)


def _content_rects(button: QPushButton | QToolButton) -> tuple[QRect, QRect]:
    """Return icon/text rects whose combined width is centered in the button."""
    icon_size = button.iconSize()
    text_width = button.fontMetrics().horizontalAdvance(button.text())
    gap = 6
    group_width = icon_size.width() + gap + text_width
    left = (button.width() - group_width) // 2
    icon_rect = QRect(left, (button.height() - icon_size.height()) // 2,
                      icon_size.width(), icon_size.height())
    text_rect = QRect(left + icon_size.width() + gap, 0,
                      text_width, button.height())
    return icon_rect, text_rect


def _paint_content(painter: QStylePainter, button: QPushButton | QToolButton,
                   palette: QPalette) -> None:
    icon_rect, text_rect = _content_rects(button)
    button.icon().paint(painter, icon_rect, Qt.AlignmentFlag.AlignCenter,
                        QIcon.Mode.Normal if button.isEnabled() else QIcon.Mode.Disabled)
    painter.drawItemText(text_rect,
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         palette, button.isEnabled(), button.text(),
                         QPalette.ColorRole.ButtonText)


class CenteredIconToolButton(QToolButton):
    """Status entry: preserve the QToolButton API and center icon plus text."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.center_icon_text = True

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self.center_icon_text or self.icon().isNull() or not self.text():
            super().paintEvent(event)
            return
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.icon = QIcon()
        option.text = ""
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        _paint_content(painter, self, option.palette)


class CenteredIconPushButton(QPushButton):
    """Page action with an opt-out for the unchanged expanded diagnosis state."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.center_icon_text = True

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self.center_icon_text or self.icon().isNull() or not self.text():
            super().paintEvent(event)
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.icon = QIcon()
        option.text = ""
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        _paint_content(painter, self, option.palette)


__all__ = ["CenteredIconPushButton", "CenteredIconToolButton"]
