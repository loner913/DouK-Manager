"""Window-width density for ordinary page controls; no state or action changes."""

from PySide6.QtCore import QObject
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QComboBox, QDialog, QLineEdit,
    QPlainTextEdit, QPushButton, QTextEdit, QWidget,
)

from ..theme.tokens import UiMetrics


def density_stylesheet() -> str:
    selectors = [
        f'QWidget[legacyRoot="true"] {kind}[legacyModernized="true"][density]'
        for kind in ('QLineEdit', 'QComboBox', 'QAbstractSpinBox', 'QPushButton')
    ]
    # Size comes from setFixedHeight, so inherited content-box minimums cannot
    # turn40px into42px. Horizontal padding, fonts and all colour rules survive.
    # No QSS maximum: its content size gains borders before QWidget checks the
    # outer-size limit. setFixedHeight already owns both height bounds.
    return ',\n'.join(selectors) + ''' {
    min-height: 0px;
    padding-top: 0px; padding-bottom: 0px;
}'''


class ControlDensity(QObject):
    def __init__(self, owner: QWidget, roots: tuple[QWidget, ...]) -> None:
        super().__init__(owner)
        self.roots = roots
        self.mode = None
        self.controls: tuple[QWidget, ...] = ()

    @staticmethod
    def _ordinary(widget: QWidget, root: QWidget) -> bool:
        if not isinstance(widget, (QLineEdit, QComboBox, QAbstractSpinBox, QPushButton)):
            return False
        if isinstance(widget, QPushButton) and (widget.property('logSource')
                or '\n' in widget.text() or not widget.text().strip()):
            return False
        parent = widget.parentWidget()
        while parent is not None and parent is not root:
            if isinstance(parent, (QDialog, QAbstractItemView, QTextEdit, QPlainTextEdit)):
                return False
            if isinstance(widget, QLineEdit) and isinstance(parent, (QComboBox, QAbstractSpinBox)):
                return False
            parent = parent.parentWidget()
        return parent is root

    def set_width(self, width: int, *, force: bool = False) -> bool:
        mode = 'dense' if width < 1280 else 'comfortable'
        if mode == self.mode and not force:
            return False
        self.mode = mode
        height = (UiMetrics.DENSITY_DENSE_HEIGHT if mode == 'dense'
                  else UiMetrics.DENSITY_COMFORTABLE_HEIGHT)
        self.controls = tuple(widget for root in self.roots
                              for widget in root.findChildren(QWidget)
                              if self._ordinary(widget, root))
        for widget in self.controls:
            widget.setProperty('density', mode)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.setFixedHeight(height)
        return True
