"""Avoid rebuilding unchanged Qt text layouts and dynamic-property styles."""

from PySide6.QtWidgets import QLabel, QWidget


def set_label_text(label: QLabel, text: str) -> None:
    if label.text() != text:
        label.setText(text)


def set_style_property(widget: QWidget, name: str, value: str | bool) -> None:
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
