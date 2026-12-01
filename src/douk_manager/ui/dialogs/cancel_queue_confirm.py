"""C8 confirmation reads the live queue; it never cancels or changes it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


@dataclass(frozen=True)
class CancelQueuePreview:
    pending_count: int
    current_template: str
    can_cancel: bool
    account_progress: str = field(default="", compare=False)


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


class CancelQueueConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, read_preview: Callable[[], CancelQueuePreview]):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("cancelQueueConfirmation")
        self.setWindowTitle("取消全部下载任务")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.cancel_requested = False
        self._read_preview = read_preview
        self._preview = None
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("cancelQueueConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("cancelQueuePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "cancelQueueMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("取消全部下载任务", "cancelQueueTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("cancelQueueClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并保留下载")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        self.scroll = QScrollArea(panel)
        self.scroll.setObjectName("cancelQueueScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("cancelQueueContent")
        self.scroll.setWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        target = QFrame(content)
        target.setObjectName("cancelQueueTarget")
        fields = QVBoxLayout(target)
        fields.setContentsMargins(16, 14, 16, 14)
        fields.setSpacing(10)
        self.outcome = _label("", "cancelQueueOutcome", target)
        self.current_template = _label("", "cancelQueueTemplate", target)
        fields.addWidget(self.outcome)
        fields.addWidget(self.current_template)
        self.account_progress = _label("", "cancelQueueProgress", target)
        fields.addWidget(self.account_progress)
        body.addWidget(target)
        body.addWidget(_label("任务模板、历史日志、设置和数据库不会被删除。", "cancelQueuePreserved", content))
        body.addWidget(_label("本次完成后关机将关闭；保留的模板可稍后重新启动。", "cancelQueueSecondary", content))
        self.notice = _label("", "cancelQueueNotice", content)
        self.notice.hide()
        body.addWidget(self.notice)
        body.addStretch(1)
        root.addWidget(self.scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("cancelQueueFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("不取消", footer)
        self.no_button.setObjectName("cancelQueueNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.cancel_button = QPushButton("取消全部下载", footer)
        self.cancel_button.setObjectName("cancelQueueYes")
        self.cancel_button.setFixedSize(160, 40)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self._request_cancel)
        actions.addWidget(self.no_button)
        actions.addWidget(self.cancel_button)
        root.addWidget(footer)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)
        self._refresh()
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _render(self, preview: CancelQueuePreview) -> None:
        previous = self._preview
        self._preview = preview
        self.outcome.setText(f"将请求结束当前下载，并取消 {preview.pending_count} 个尚未开始的模板。")
        self.current_template.setText(f"当前模板：{preview.current_template or '无'}")
        self.account_progress.setText(preview.account_progress)
        self.account_progress.setVisible(bool(preview.account_progress))
        self.cancel_button.setEnabled(preview.can_cancel)
        if not preview.can_cancel:
            self.notice.setText("本次下载已结束或已在取消处理中，无需再次取消。")
            self.notice.show()
        elif previous is not None and not previous.can_cancel:
            self.notice.setText("队列状态已变化，请核对后再次点击取消。")
            self.notice.show()

    def _refresh(self) -> None:
        self._render(self._read_preview())

    def _request_cancel(self) -> None:
        latest = self._read_preview()
        if latest != self._preview:
            self._render(latest)
            if latest.can_cancel:
                self.notice.setText("队列状态已变化，请核对后再次点击取消。")
                self.notice.show()
            return
        if not latest.can_cancel:
            return
        self.cancel_requested = True
        self.accept()

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(680, max(1, self._owner.width() - 48)), min(360, max(1, self._owner.height() - 80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))
        self._shade.setGeometry(self._owner.rect())

    def eventFilter(self, watched, event):
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit_to_owner()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        self._refresh()
        self._fit_to_owner()
        self._shade.show()
        self._shade.raise_()
        self._timer.start()
        super().showEvent(event)
        self.no_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args) -> None:
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        danger = "#FF7182" if dark else p.danger_fg
        soft = "#3A1820" if dark else "#FFF1F3"
        warning = "#E5AD65" if dark else "#8A5A00"
        self._mark.setPixmap(vector_icon("warning", color=danger, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#cancelQueueConfirmation {{ background:transparent; }}
QDialog#cancelQueueConfirmation QFrame#cancelQueuePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#cancelQueueConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#cancelQueueConfirmation QLabel#cancelQueueTitle {{ font-size:20px;font-weight:700; }}
QDialog#cancelQueueConfirmation QLabel#cancelQueueMark {{ background:{soft};border-radius:9px; }}
QDialog#cancelQueueConfirmation QFrame#cancelQueueTarget {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#cancelQueueConfirmation QLabel#cancelQueueOutcome {{ font-size:16px;font-weight:600; }}
QDialog#cancelQueueConfirmation QLabel#cancelQueueTemplate,QDialog#cancelQueueConfirmation QLabel#cancelQueueSecondary {{ color:{p.text_secondary}; }}
QDialog#cancelQueueConfirmation QLabel#cancelQueueNotice {{ color:{warning}; }}
QDialog#cancelQueueConfirmation QScrollArea#cancelQueueScroll,QDialog#cancelQueueConfirmation QWidget#cancelQueueContent {{ border:none;background:{p.surface}; }}
QDialog#cancelQueueConfirmation QFrame#cancelQueueFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#cancelQueueConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueNo:focus {{ border-color:{p.primary}; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueYes {{ background:{p.surface};color:{danger};border:2px solid {danger};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueYes:hover {{ background:{soft}; }}
QDialog#cancelQueueConfirmation QPushButton#cancelQueueYes:disabled {{ background:{p.surface_alt};color:{p.text_muted};border-color:{p.border}; }}
''')
