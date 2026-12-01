"""Keyboard-only focus indication, independent of control styles and actions."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QRegion
from PySide6.QtWidgets import (
    QAbstractScrollArea, QAbstractSpinBox, QApplication, QCheckBox, QComboBox,
    QFileDialog, QLineEdit, QMenu, QRadioButton, QWidget,
)
from shiboken6 import isValid

from ..theme.theme_manager import ThemeMode


class _FocusRing(QWidget):
    """A sibling overlay can paint outside nested controls without resizing them."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setObjectName("keyboardFocusRing")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.colour = QColor("#1677FF")
        self.radius = 12.0

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(self.colour, 2.0))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1),
                                self.radius, self.radius)


class KeyboardFocusController(QObject):
    """Observe owned Qt input; never consume events or change focus/selection.

    The remembered input modality also covers default focus in dialogs and
    restoration after they close. Mouse presses clear it, even when focus stays
    on the same widget. Native pickers and popup menus keep their own rendering.
    """

    def __init__(self, owner: QWidget, theme) -> None:
        super().__init__(owner)
        self._owner = owner
        self._theme = theme
        self._keyboard = False
        self._active = False
        self._target: QWidget | None = None
        self._ring: _FocusRing | None = None
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.timeout.connect(self._refresh)
        owner.installEventFilter(self)
        theme.theme_changed.connect(self._schedule)
        if owner.isVisible():
            self._activate()

    def _activate(self) -> None:
        if self._active:
            return
        self._active = True
        app = QApplication.instance()
        app.installEventFilter(self)
        app.focusChanged.connect(self._schedule)
        app.focusWindowChanged.connect(self._schedule)
        self._schedule()

    def _deactivate(self) -> None:
        if self._active:
            self._active = False
            app = QApplication.instance()
            app.removeEventFilter(self)
            app.focusChanged.disconnect(self._schedule)
            app.focusWindowChanged.disconnect(self._schedule)
        self._pending.stop()
        self._hide()

    def _belongs(self, obj: QObject | None) -> bool:
        while isinstance(obj, QObject) and isValid(obj):
            if obj is self._owner:
                return True
            obj = obj.parent()
        return False

    def _schedule(self, *_args) -> None:
        if self._active and not self._pending.isActive():
            self._pending.start(0)

    def _hide(self) -> None:
        if self._ring is not None and isValid(self._ring):
            self._ring.hide()
        self._target = None

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self._owner and kind in (QEvent.Type.Show, QEvent.Type.Hide):
            if kind == QEvent.Type.Show:
                self._activate()
            else:
                self._deactivate()
            return False
        if kind not in (
                QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                QEvent.Type.ShortcutOverride, QEvent.Type.Shortcut,
                QEvent.Type.FocusIn, QEvent.Type.FocusOut,
                QEvent.Type.ActivationChange, QEvent.Type.WindowActivate,
                QEvent.Type.WindowDeactivate, QEvent.Type.Show, QEvent.Type.Hide,
                QEvent.Type.Close, QEvent.Type.Move, QEvent.Type.Resize,
                QEvent.Type.ParentChange, QEvent.Type.LayoutRequest):
            return False
        if not self._active or (not isinstance(watched, QWidget) and kind != QEvent.Type.Shortcut):
            return False
        if isinstance(watched, _FocusRing) or not self._belongs(watched):
            return False
        if kind == QEvent.Type.MouseButtonPress:
            self._keyboard = False
            self._hide()
        elif kind in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                self._keyboard = True
                self._schedule()
        elif kind == QEvent.Type.Shortcut:
            self._keyboard = True
            self._schedule()
        elif kind == QEvent.Type.FocusIn:
            # Qt also uses TabFocusReason for programmatic show/style restores;
            # only the observed key/shortcut events above establish modality.
            if event.reason() == Qt.FocusReason.MouseFocusReason:
                self._keyboard = False
            self._schedule()
        elif kind in (QEvent.Type.FocusOut, QEvent.Type.ActivationChange, QEvent.Type.WindowActivate,
                      QEvent.Type.WindowDeactivate, QEvent.Type.Show,
                      QEvent.Type.Hide, QEvent.Type.Close,
                      QEvent.Type.Move, QEvent.Type.Resize,
                      QEvent.Type.ParentChange, QEvent.Type.LayoutRequest):
            # Coalesce layout/scroll changes. Overlay events are excluded above.
            if self._keyboard or self._target is not None:
                self._schedule()
        return False

    @staticmethod
    def _control(widget: QWidget) -> QWidget:
        parent = widget.parentWidget()
        if isinstance(widget, QLineEdit) and isinstance(parent, (QComboBox, QAbstractSpinBox)):
            return parent
        if isinstance(parent, QAbstractScrollArea) and parent.viewport() is widget:
            return parent
        return widget

    def _refresh(self) -> None:
        if not self._active:
            self._hide()
            return
        app = QApplication.instance()
        focus = app.focusWidget()
        if not self._keyboard or focus is None or not self._belongs(focus):
            self._hide()
            return
        target = self._control(focus)
        host = target.window()
        if (not target.isVisible() or not target.isEnabled()
                or not host.isActiveWindow()
                or target.focusPolicy() == Qt.FocusPolicy.NoFocus
                or host.windowType() in (Qt.WindowType.Popup, Qt.WindowType.ToolTip)
                or isinstance(host, (QFileDialog, QMenu))
                or app.activePopupWidget() is not None
                or (app.activeModalWidget() is not None and app.activeModalWidget() is not host)):
            self._hide()
            return

        rect = QRect(target.mapTo(host, QPoint()), target.size()).adjusted(-4, -4, 4, 4)
        clip = QRegion(host.rect())
        ancestor = target.parentWidget()
        while ancestor is not None and ancestor is not host:
            bounds = QRect(ancestor.mapTo(host, QPoint()), ancestor.size())
            # Permit the outer four pixels at a viewport edge, but never reveal
            # an offscreen control's outline across the surrounding page.
            clip &= QRegion(bounds.adjusted(-4, -4, 4, 4))
            ancestor = ancestor.parentWidget()
        clip &= QRegion(rect)
        if clip.isEmpty():
            self._hide()
            return
        if self._ring is None or not isValid(self._ring):
            self._ring = _FocusRing(host)
        elif self._ring.parentWidget() is not host:
            self._ring.setParent(host)
        self._ring.setGeometry(rect)
        self._ring.setMask(clip.translated(-rect.x(), -rect.y()))
        self._ring.colour = QColor("#3287FF" if self._theme.mode is ThemeMode.DARK else "#1677FF")
        self._ring.radius = 10.0 if isinstance(target, (QCheckBox, QRadioButton)) else 12.0
        self._target = target
        self._ring.show()
        self._ring.raise_()
        self._ring.update()
