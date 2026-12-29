"""Explicit adapters for the two UI log documents, retaining their QTextEdits."""
from __future__ import annotations

from pathlib import Path
import uuid
import weakref

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap, QPalette, QTextCursor
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from ..session_log import DISPLAY_BLOCK_LIMIT, SessionLog


class _LogButton(QPushButton):
    def __init__(self, text, symbol, parent=None):
        super().__init__(text, parent)
        self.symbol = symbol
        self.setProperty("legacyModernized", True)
        self.setProperty("sessionLogButton", "link")
        self.refresh_icon()

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "symbol"):
            self.refresh_icon()

    def refresh_icon(self):
        pix = QPixmap(32, 32)
        pix.setDevicePixelRatio(2)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.ButtonText), 1.4))
        if self.symbol == "copy":
            painter.drawRoundedRect(QRectF(6, 6, 8, 9), 1, 1)
            painter.drawLine(3, 11, 3, 2); painter.drawLine(3, 2, 11, 2)
        elif self.symbol == "file":
            painter.drawRect(QRectF(3, 1.5, 10, 13))
            painter.drawLine(5, 6, 11, 6); painter.drawLine(5, 10, 11, 10)
        elif self.symbol == "play":
            painter.drawLine(5, 3, 13, 8); painter.drawLine(13, 8, 5, 13); painter.drawLine(5, 13, 5, 3)
        else:
            painter.drawLine(5, 3, 5, 13); painter.drawLine(11, 3, 11, 13)
        painter.end()
        self.setIcon(QIcon(pix))


class SessionLogChannel(QObject):
    changed = Signal()

    def __init__(self, output: QTextEdit, model: SessionLog, owner):
        super().__init__(owner)
        self.output = weakref.ref(output)
        self.owner = weakref.ref(owner)
        self.model = model
        self.paused = False
        self.inserting = False
        self._position = 0
        self._restore_pending = False
        self._follow_generation = 0
        self.open_error = ""
        output._ui_session_log_channel = self
        # Registration occurs once after shell installation, before user actions.
        initial = output.toPlainText()
        if initial:
            self.model.record(initial, replace=True)
            output.document().setMaximumBlockCount(0 if self.model.failed else DISPLAY_BLOCK_LIMIT)

    def editor(self):
        output = self.output()
        return output if output is not None and isValid(output) else None

    def set_paused(self, paused):
        self.paused = bool(paused)
        output = self.editor()
        if output is not None:
            self._position = output.verticalScrollBar().value()
            if not self.paused:
                output.verticalScrollBar().setValue(output.verticalScrollBar().maximum())
                self.queue_follow()
        self.changed.emit()

    def queue_follow(self):
        self._follow_generation += 1
        generation = self._follow_generation
        ref = weakref.ref(self)
        def follow():
            channel = ref()
            if channel is None or not isValid(channel) or channel.paused or channel._follow_generation != generation:
                return
            editor = channel.editor()
            if editor is None or getattr(editor, "_ui_session_log_channel", None) is not channel:
                return
            # QTextEdit lays out a large capped insertion lazily. Resolve the
            # document after geometry changes before using the final scroll range.
            cursor = QTextCursor(editor.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            editor.setTextCursor(cursor)
            editor.ensureCursorVisible()
            editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
        QTimer.singleShot(0, follow)

    def remember_scroll(self, value):
        if self.paused and not self.inserting and not self._restore_pending:
            self._position = value

    def external_change(self):
        # Non-production direct QTextEdit writes (e.g. the old UI fixtures) are
        # never mistaken for new transcript events or recursively recorded.
        if self.paused and not self.inserting and not self._restore_pending:
            self._restore_pending = True
            ref = weakref.ref(self)
            def restore():
                channel = ref()
                if channel is not None and isValid(channel):
                    editor = channel.editor()
                    if editor is not None and channel.paused and getattr(editor, "_ui_session_log_channel", None) is channel:
                        editor.verticalScrollBar().setValue(channel._position)
                    channel._restore_pending = False
            QTimer.singleShot(0, restore)

    def receive(self, text, *, replace=False):
        output = self.editor()
        if output is None:
            return
        previous = self.model.snapshot()
        preserve_anchor = self.paused and not replace
        if preserve_anchor:
            anchor = output.cursorForPosition(QPoint(2, 2))
            anchor_block = anchor.blockNumber()
            anchor_offset = anchor.positionInBlock()
            anchor_y = output.cursorRect(anchor).top()
        snapshot = self.model.record(text, replace=replace)
        self.inserting = True
        try:
            # Disable the cap BEFORE inserting any message that could not be saved.
            output.document().setMaximumBlockCount(0 if snapshot.failed else DISPLAY_BLOCK_LIMIT)
            if replace:
                output.setPlainText(text)
            elif text:
                cursor = QTextCursor(output.document())
                cursor.movePosition(QTextCursor.MoveOperation.End)
                if not output.document().isEmpty():
                    cursor.insertBlock()
                cursor.insertText(text)
            if not snapshot.failed and previous.kept + snapshot.current - previous.current > snapshot.kept:
                # Head eviction during a large cursor insertion can leave Qt's
                # retained blocks with stale, zero-height layout entries.
                output.document().markContentsDirty(0, output.document().characterCount())
            bar = output.verticalScrollBar()
            if not self.paused:
                bar.setValue(bar.maximum())
            elif preserve_anchor:
                lost = max(0, previous.kept + (snapshot.current-previous.current) - snapshot.kept)
                block = output.document().findBlockByNumber(max(0, anchor_block-lost))
                if block.isValid():
                    cursor = QTextCursor(block)
                    cursor.setPosition(block.position()+min(anchor_offset,max(0,block.length()-1)))
                    bar.setValue(bar.value()+output.cursorRect(cursor).top()-anchor_y)
                self._position = bar.value()
        finally:
            self.inserting = False
        self.changed.emit()
        if not self.paused:
            self.queue_follow()

    def request_open(self):
        owner = self.owner()
        if owner is not None and isValid(owner):
            owner._open_ui_session_log(self.model.kind)


def route_session_text(output, text, *, replace=False):
    """Only explicit, real registered Qt editors use the new channel."""
    if not isinstance(output, QTextEdit) or not isValid(output):
        return False
    channel = getattr(output, "_ui_session_log_channel", None)
    if not isinstance(channel, SessionLogChannel) or not isValid(channel) or channel.editor() is not output:
        return False
    channel.receive(text, replace=replace)
    return True


class _NoticeMark(QWidget):
    def __init__(self, label, parent):
        super().__init__(parent)
        self.label = weakref.ref(label)
        self.setFixedSize(16, 16)

    def paintEvent(self, event):
        label = self.label()
        if label is None or not isValid(label):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(label.palette().color(QPalette.ColorRole.WindowText), 1.4))
        if label.property("sessionLogTone") == "danger":
            painter.drawLine(8, 1, 15, 14);painter.drawLine(15, 14, 1, 14);painter.drawLine(1, 14, 8, 1)
            painter.drawLine(8, 5, 8, 9);painter.drawPoint(8, 12)
        else:
            painter.drawEllipse(QRectF(1, 1, 14, 14));painter.drawPoint(8, 5);painter.drawLine(8, 8, 8, 12)
        painter.end()


class SessionLogSurface(QFrame):
    def __init__(self, output, kind, parent=None):
        super().__init__(parent)
        self.setProperty("sessionLogSurface", True)
        self.kind, self.output, self.channel = kind, output, None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        toolbar = QWidget(self)
        toolbar.setProperty("sessionLogToolbar", True)
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(12)
        self.title = QLabel("队列运行日志" if kind == "queue" else "服务输出")
        self.title.setProperty("sessionLogText", "strong")
        self.badge = QLabel()
        self.badge.setProperty("sessionLogText", "badge")
        row.addWidget(self.title); row.addWidget(self.badge); row.addStretch()
        self.pause = _LogButton("暂停滚动", "pause")
        self.copy = _LogButton("复制显示内容", "copy")
        self.full = _LogButton("打开会话全文", "file")
        self.full.setProperty("sessionLogButton", "file")
        for button in (self.pause, self.copy, self.full):
            row.addWidget(button)
        self.pause.setVisible(kind == "queue")
        root.addWidget(toolbar)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setProperty("sessionLogText", "notice")
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.notice_box = QFrame(self)
        self.notice_box.setProperty("sessionLogNotice", True)
        notice_layout = QHBoxLayout(self.notice_box)
        notice_layout.setContentsMargins(16, 8, 16, 8)
        notice_layout.setSpacing(8)
        self.notice_mark = _NoticeMark(self.notice, self.notice_box)
        notice_layout.addWidget(self.notice_mark, 0, Qt.AlignmentFlag.AlignTop)
        notice_layout.addWidget(self.notice, 1)
        root.addWidget(self.notice_box)
        root.addWidget(output)
        footer = QWidget(self)
        footer.setProperty("sessionLogFooter", True)
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(16, 9, 16, 9)
        self.range = QLabel()
        self.range.setProperty("sessionLogText", "meta")
        footer_row.addWidget(self.range, 1)
        self.location = QToolButton()
        self.location.setText("保存位置")
        self.location.setCheckable(True)
        self.location.setArrowType(Qt.ArrowType.RightArrow)
        self.location.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.location.setProperty("sessionLogLocation", True)
        footer_row.addWidget(self.location)
        root.addWidget(footer)
        self.path = QLabel()
        self.path.setProperty("sessionLogText", "path")
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path.hide()
        root.addWidget(self.path)
        self.location.toggled.connect(self._show_path)
        self.full.clicked.connect(self._open)
        if kind == "collector":
            self.copy.clicked.connect(self.copy_display)
        self.refresh()

    def bind(self, channel):
        self.channel = channel
        channel.changed.connect(self.refresh)
        self.refresh()

    def _show_path(self, checked):
        self.path.setVisible(checked)
        self.location.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)

    def _open(self):
        if self.channel is not None and isValid(self.channel):
            self.channel.request_open()

    def copy_display(self):
        if isValid(self.output):
            QApplication.clipboard().setText(self.output.toPlainText())

    @staticmethod
    def _tone(widget, tone):
        if widget.property("sessionLogTone") != tone:
            widget.setProperty("sessionLogTone", tone)
            widget.style().unpolish(widget); widget.style().polish(widget); widget.update()

    def refresh(self):
        if not isValid(self):
            return
        channel = self.channel if self.channel is not None and isValid(self.channel) else None
        snapshot = channel.model.snapshot() if channel is not None else None
        total = snapshot.total if snapshot else 0
        failed = bool(snapshot and snapshot.failed)
        paused = bool(channel and channel.paused)
        self.badge.setText("全文未完整保存" if failed else "全文已保存" if total else "暂无输出")
        self._tone(self.badge, "danger" if failed else "success")
        self.pause.setEnabled(bool(total))
        self.copy.setEnabled(bool(total) or not self.output.document().isEmpty())
        self.full.setEnabled(bool(snapshot and snapshot.saved))
        self.full.setText("打开已保存部分" if failed else "打开会话全文")
        self.pause.setText("恢复滚动" if paused else "暂停滚动")
        self.pause.symbol = "play" if paused else "pause"
        self.pause.refresh_icon()
        tone = "normal"
        if failed:
            text = f"全文保存失败，已暂停界面截断。当前{snapshot.kept}段仍保留，已确认完整保存{snapshot.saved}段。"
            tone = "danger"
        elif not total:
            text = "本次会话暂无输出，暂没有可打开的全文。"
        elif paused:
            text = "已暂停自动跟随，新消息继续记录。界面保留最近5000段，较早内容可从会话全文查看。"
            tone = "warning"
        elif snapshot.prior:
            text = f"当前显示最近一次结果的{snapshot.kept}段反馈；先前{snapshot.prior}段已保留在会话全文中。"
        elif snapshot.clipped:
            text = f"界面显示最近5000段；较早{snapshot.clipped}段已保存在本次会话全文中。"
            tone = "info"
        else:
            text = f"当前{snapshot.kept}段均已显示；本次会话全文同步保存。"
        if channel and channel.open_error:
            text += " " + channel.open_error
            tone = "warning" if not failed else "danger"
        self.notice.setText(text)
        self.notice.setToolTip(snapshot.error if failed else "")
        self._tone(self.notice, tone)
        self._tone(self.notice_box, tone)
        self.notice_mark.update()
        if snapshot and total:
            self.range.setText((f"当前片段 {snapshot.kept}段" if snapshot.prior else f"当前显示 第{snapshot.first}–{snapshot.total}段")
                               + f" · 本次会话累计{snapshot.total}段")
            self.path.setText(str(snapshot.path))
        else:
            self.range.setText("当前显示 0段")
        self.location.setVisible(bool(total))


def install_session_logs(owner):
    if getattr(owner, "_ui_session_logs", None) is not None:
        return
    identity = uuid.uuid4().hex
    registry = {}
    owner._ui_session_logs = registry
    for kind, output, surface in (
        ("queue", owner.queue_output, owner.queue_monitor_widget.log_surface),
        ("collector", owner.collector_output, owner._collector_page_presenter.log_surface),
    ):
        model = SessionLog(owner.controller.paths.manager_logs, owner.controller.paths.root, kind, session_id=identity)
        channel = SessionLogChannel(output, model, owner)
        registry[kind] = channel
        surface.bind(channel)
