"""Present ordinary messages without replacing Qt's message/result handling.

Only the exact single-OK message created during one of these calls is adapted.
Other QMessageBox instances, including confirmations and detailed errors, keep
their existing presentation. The application filter exists only for that call.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QPalette, QTextOption, Qt as GuiQt
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
    QMessageBox, QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode


class _MessageText(QTextBrowser):
    def __init__(self, text, text_format, parent):
        super().__init__(parent)
        self._source_text = text
        self.setObjectName("standardMessageText")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setOpenExternalLinks(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        if text_format == Qt.TextFormat.RichText or (text_format == Qt.TextFormat.AutoText and GuiQt.mightBeRichText(text)):
            self.setHtml(text)
        else:
            self.setPlainText(text)
        self.document().setDocumentMargin(0)
        self.setFixedWidth(318)

    def text(self):
        return self._source_text

    def wordWrap(self):
        return self.wordWrapMode() != QTextOption.WrapMode.NoWrap

    def heightForWidth(self, width):
        self.document().setTextWidth(width)
        return int(self.document().size().height() + .999)


class _MessagePresentation(QObject):
    def __init__(self, app, parent, title, text, icon, theme):
        super().__init__(app)
        self.setObjectName("standardMessagePresentationFilter")
        self._parent = parent
        self._title = title
        self._text = text
        self._icon = icon
        self._theme = theme
        self._box = None
        self._fit_pending = False

    def eventFilter(self, watched, event):
        if watched is self._box:
            if event.type() == QEvent.Type.LayoutRequest:
                return True
            if event.type() == QEvent.Type.Show:
                self._schedule_fit()
            if event.type() == QEvent.Type.Paint and not watched.property("standardMessageReady"):
                self._fit()
        if event.type() != QEvent.Type.Show or not isinstance(watched, QMessageBox):
            return False
        if (self._box is None and watched.parentWidget() is self._parent
                and watched.windowTitle() == self._title and watched.text() == self._text
                and watched.icon() == self._icon
                and watched.standardButtons() == QMessageBox.StandardButton.Ok
                and not watched.informativeText() and not watched.detailedText()
                and watched.checkBox() is None):
            self._present(watched)
        return False

    def _present(self, box):
        grid = box.layout()
        body = box.findChild(QLabel, "qt_msgbox_label")
        buttons = box.findChild(QDialogButtonBox)
        if not isinstance(grid, QGridLayout) or body is None or buttons is None:
            return
        self._box = box
        box.setProperty("standardMessageLayout", True)
        box.setProperty("standardMessageReady", False)
        was_visible = box.isVisible()
        box.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        box.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        handle = box.windowHandle()
        if handle is not None and handle.format().alphaBufferSize() < 8:
            # The static Qt call has already created an opaque native surface.
            # Recreate this box with alpha before showing its rounded panel.
            box.destroy()
            box.create()
        box.setFixedWidth(360)

        self._panel = QFrame(box)
        self._panel.setObjectName("standardMessagePanel")
        panel_layout = QVBoxLayout(self._panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        header = QWidget(self._panel)
        header.setObjectName("standardMessageHeader")
        heading = QHBoxLayout(header)
        heading.setContentsMargins(20, 18, 20, 10)
        heading.setSpacing(10)
        self._mark = QLabel(header)
        self._mark.setObjectName("standardMessageMark")
        self._mark.setFixedSize(28, 28)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.addWidget(self._mark)
        title = QLabel(box.windowTitle(), header)
        title.setObjectName("standardMessageTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        heading.addWidget(title, 1)
        close = QPushButton("×", header)
        close.setObjectName("standardMessageClose")
        close.setAccessibleName("关闭提示")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close.clicked.connect(box.close)
        heading.addWidget(close)

        content = QWidget(self._panel)
        content.setObjectName("standardMessageBody")
        paragraph = QVBoxLayout(content)
        paragraph.setContentsMargins(20, 0, 20, 16)
        paragraph.setSpacing(0)
        body.setMinimumWidth(0)
        body.setFixedWidth(318)
        body.setWordWrap(True)
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._display = _MessageText(box.text(), box.textFormat(), content)
        paragraph.addWidget(self._display)

        footer = QWidget(self._panel)
        footer.setObjectName("standardMessageFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(20, 0, 20, 18)
        actions.setSpacing(0)
        actions.addStretch(1)
        buttons.setCenterButtons(False)
        ok = box.button(QMessageBox.StandardButton.Ok)
        ok.setText("确定")
        ok.setFixedSize(76, 36)
        actions.addWidget(buttons)
        self._header, self._content, self._footer = header, content, footer
        self._body, self._buttons = body, buttons
        for widget in (header, content, footer):
            panel_layout.addWidget(widget)
        self._apply_theme()
        self._theme.theme_changed.connect(self._apply_theme)
        self._schedule_fit()
        if was_visible:
            box.show()

    def _schedule_fit(self):
        if not self._fit_pending:
            self._fit_pending = True
            QTimer.singleShot(0, self, self._fit)

    def _fit(self):
        self._fit_pending = False
        box = self._box
        if box is None or not box.isVisible():
            return
        self._display.setFixedHeight(self._display.heightForWidth(318))
        self._box.button(QMessageBox.StandardButton.Ok).setFixedSize(76, 36)
        self._header.findChild(QPushButton, "standardMessageClose").setFixedSize(28, 28)
        for child in (self._header, self._content, self._footer, self._panel):
            child.layout().invalidate()
            child.layout().activate()
        layout = box.layout()
        layout.invalidate()
        height = layout.totalHeightForWidth(360)
        if height < 0:
            height = layout.totalSizeHint().height()
        box.setFixedSize(360, height)
        layout.activate()
        box.setProperty("standardMessageReady", True)

    def _arrange(self):
        # QMessageBox rebuilds its native grid on StyleChange. Reuse its text
        # and button objects, then restore our three rows after that rebuild.
        grid = self._box.layout()
        parts = (self._panel, self._body, self._buttons)
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None and widget not in parts:
                widget.hide()
        for column in range(grid.columnCount()):
            grid.setColumnStretch(column, 0)
            grid.setColumnMinimumWidth(column, 0)
        for row in range(grid.rowCount()):
            grid.setRowStretch(row, 0)
            grid.setRowMinimumHeight(row, 0)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._footer.layout().addWidget(self._buttons)
        self._body.hide()
        ok = self._box.button(QMessageBox.StandardButton.Ok)
        ok.setText("确定")
        ok.setFixedSize(76, 36)
        self._header.findChild(QPushButton, "standardMessageClose").setFixedSize(28, 28)
        self._buttons.setCenterButtons(False)
        grid.addWidget(self._panel, 0, 0)
        self._panel.show()
        for widget in (self._header, self._content, self._footer):
            widget.show()
        self._display.show()
        self._buttons.show()

    def _apply_theme(self, *_args):
        box = self._box
        box.setProperty("standardMessageReady", False)
        p = self._theme.palette
        dark = self._theme.mode is ThemeMode.DARK
        warning = self._icon == QMessageBox.Icon.Warning
        colour = ("#E5AD65" if dark else "#8A5A00") if warning else ("#75B7FF" if dark else "#125A96")
        soft = ("#332A1C" if dark else "#FFF6E5") if warning else ("#152D47" if dark else "#EFF6FF")
        focus = "#75B7FF" if dark else "#246BDB"
        self._mark.setPixmap(vector_icon("warning" if warning else "info", color=colour, size=20).pixmap(20, 20))
        box.setStyleSheet(f'''
QMessageBox[standardMessageLayout="true"] {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:12px; }}
QMessageBox[standardMessageLayout="true"] QFrame#standardMessagePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:12px; }}
QMessageBox[standardMessageLayout="true"] QWidget#standardMessageHeader,
QMessageBox[standardMessageLayout="true"] QWidget#standardMessageBody,
QMessageBox[standardMessageLayout="true"] QWidget#standardMessageFooter,
QMessageBox[standardMessageLayout="true"] QDialogButtonBox {{ background:transparent;border:none; }}
QMessageBox[standardMessageLayout="true"] QLabel {{ font-family:"Microsoft YaHei UI";font-size:14px;color:{p.text_secondary};background:transparent;border:none;padding:0; }}
QMessageBox[standardMessageLayout="true"] QLabel#standardMessageTitle {{ font-size:16px;font-weight:700;color:{p.text_primary}; }}
QMessageBox[standardMessageLayout="true"] QLabel#standardMessageMark {{ color:{colour};background:{soft};border-radius:7px; }}
QMessageBox[standardMessageLayout="true"] QTextBrowser#standardMessageText {{ font-family:"Microsoft YaHei UI";font-size:14px;color:{p.text_secondary};background:transparent;border:none;padding:0; }}
QMessageBox[standardMessageLayout="true"] QPushButton {{ font-family:"Microsoft YaHei UI";font-size:14px;color:{p.text_primary};background:{p.surface_alt};border:1px solid {p.border_strong};border-radius:8px;padding:0;min-height:0;min-width:0; }}
QMessageBox[standardMessageLayout="true"] QPushButton:hover {{ background:{p.surface_hover}; }}
QMessageBox[standardMessageLayout="true"] QPushButton:focus {{ border-color:{focus}; }}
QMessageBox[standardMessageLayout="true"] QPushButton#standardMessageClose {{ color:{p.text_secondary};background:transparent;border:none;font-size:21px; }}
''')
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        display_palette = self._display.palette()
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText):
            display_palette.setColor(role, QColor(p.text_secondary))
        self._display.setPalette(display_palette)
        self._arrange()
        self._schedule_fit()

    def detach(self):
        if self._box is not None:
            self._theme.theme_changed.disconnect(self._apply_theme)
        self._box = None


def _show(parent, title, text, kind):
    native = getattr(QMessageBox, kind)
    if not isinstance(parent, QWidget):
        return native(parent, title, text)
    ancestor = parent
    while ancestor is not None and getattr(ancestor, "_modern_theme", None) is None:
        ancestor = ancestor.parentWidget()
    if ancestor is None:
        return native(parent, title, text)
    app = QApplication.instance()
    icon = QMessageBox.Icon.Information if kind == "information" else QMessageBox.Icon.Warning
    presentation = _MessagePresentation(app, parent, title, text, icon, ancestor._modern_theme)
    app.installEventFilter(presentation)
    try:
        return native(parent, title, text)
    finally:
        app.removeEventFilter(presentation)
        presentation.detach()
        presentation.deleteLater()


def information(parent: QWidget, title: str, text: str) -> QMessageBox.StandardButton:
    return _show(parent, title, text, "information")


def warning(parent: QWidget, title: str, text: str) -> QMessageBox.StandardButton:
    return _show(parent, title, text, "warning")
