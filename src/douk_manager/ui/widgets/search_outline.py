"""Transient, mouse-transparent search indication, never a business selection."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QModelIndex, QPersistentModelIndex, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QAbstractItemView, QLabel, QWidget


class SearchOutline(QWidget):
    cleared = Signal()
    def __init__(self, target: QWidget, *, index: QModelIndex | None = None,
                 duration: int = 5000) -> None:
        host = target.viewport() if isinstance(target, QAbstractItemView) else target
        super().__init__(host)
        self.target = target
        self.index = QPersistentModelIndex(index) if index is not None else None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAccessibleName("搜索定位描边，不改变选择")
        host.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clear)
        if isinstance(target, QAbstractItemView):
            target.verticalScrollBar().valueChanged.connect(self.reposition)
            target.horizontalScrollBar().valueChanged.connect(self.reposition)
            model = target.model()
            for signal in (model.modelAboutToBeReset, model.rowsAboutToBeRemoved,
                           model.rowsAboutToBeMoved, model.layoutAboutToBeChanged,
                           model.dataChanged):
                signal.connect(self.clear)
        self.reposition()
        self.show()
        self.raise_()
        self.timer.start(duration)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        return False

    def reposition(self, *_args):
        host = self.parentWidget()
        if self.index is not None:
            if not self.index.isValid():
                self.clear()
                return
            rect = self.target.visualRect(QModelIndex(self.index))
            rect.setLeft(1)
            rect.setRight(host.width() - 2)
            self.setGeometry(rect)
        else:
            self.setGeometry(host.rect())
        self.update()

    def clear(self, *_args):
        self.timer.stop()
        self.hide()
        self.cleared.emit()
        self.deleteLater()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor("#e78b16"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.rect().adjusted(1, 1, -2, -2))


def outline(target: QWidget, index: QModelIndex | None = None) -> SearchOutline:
    previous = getattr(target, "_search_outline", None)
    if previous is not None:
        try:
            previous.clear()
        except RuntimeError:
            pass
    result = SearchOutline(target, index=index)
    target._search_outline = result
    return result


class SearchLocationFeedback(QLabel):
    """Brief feedback beside a target, without taking focus or intercepting input."""

    cleared = Signal()

    def __init__(self, target: QWidget, message: str, *, duration: int = 7000) -> None:
        super().__init__(message, target.window())
        self.target = target
        self._cleared = False
        self._watched = []
        self.setObjectName("searchLocationFeedback")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setIndent(0)
        self.setFont(target.font())
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName(message)
        self._apply_appearance()
        ancestor = target
        while ancestor is not None:
            ancestor.installEventFilter(self)
            self._watched.append(ancestor)
            if ancestor is self.parentWidget():
                break
            ancestor = ancestor.parentWidget()
        target.destroyed.connect(self.clear)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clear)
        self.reposition()
        if not self._cleared:
            self.show()
            self.raise_()
            self.timer.start(duration)

    def _apply_appearance(self):
        palette = self.target.palette()
        group = QPalette.ColorGroup.Active
        font = self.target.font()
        self.setFont(font)
        size = f"{font.pixelSize()}px" if font.pixelSize() > 0 else f"{font.pointSizeF()}pt"
        self.setStyleSheet(
            "QLabel#searchLocationFeedback {"
            f"font-size: {size};"
            f"color: {palette.color(group, QPalette.ColorRole.Text).name()};"
            f"background: {palette.color(group, QPalette.ColorRole.Base).name()};"
            f"border: 1px solid {palette.color(group, QPalette.ColorRole.Highlight).name()};"
            "border-radius: 4px; padding: 6px 10px; }"
        )

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
            self.clear()
        elif event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        elif watched is self.target and event.type() in (QEvent.Type.PaletteChange, QEvent.Type.FontChange):
            self._apply_appearance()
            self.reposition()
        return False

    def reposition(self):
        if self._cleared:
            return
        if not self.target.isVisible():
            self.clear()
            return
        host = self.parentWidget()
        self.ensurePolished()
        bounds = host.rect().adjusted(8, 8, -8, -8)
        width = max(1, min(self.fontMetrics().horizontalAdvance(self.text()) + 24, bounds.width()))
        text_rect = self.fontMetrics().boundingRect(
            QRect(0, 0, max(1, width - 22), bounds.height()),
            Qt.TextFlag.TextWordWrap, self.text(),
        )
        height = min(text_rect.height() + 16, bounds.height())
        top_left = self.target.mapTo(host, QPoint(0, 0))
        x = max(bounds.left(), min(top_left.x(), bounds.right() - width + 1))
        y = top_left.y() + self.target.height() + 6
        if y + height > bounds.bottom() + 1:
            y = top_left.y() - height - 6
        y = max(bounds.top(), min(y, bounds.bottom() - height + 1))
        self.setGeometry(x, y, width, height)

    def clear(self, *_args):
        if self._cleared:
            return
        self._cleared = True
        self.timer.stop()
        for watched in self._watched:
            try:
                watched.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched.clear()
        self.hide()
        self.cleared.emit()
        self.deleteLater()


def show_location_feedback(target: QWidget, message: str) -> SearchLocationFeedback:
    host = target.window()
    previous = getattr(host, "_search_location_feedback", None)
    if previous is not None:
        try:
            previous.clear()
        except RuntimeError:
            pass
    result = SearchLocationFeedback(target, message)
    host._search_location_feedback = result
    return result
