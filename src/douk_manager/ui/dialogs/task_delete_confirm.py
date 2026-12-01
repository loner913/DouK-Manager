"""C7 confirms the captured template paths without performing any file operation."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QTextEdit, QVBoxLayout, QWidget,
)

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


class TaskDeleteConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, paths: tuple[Path, ...]):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("taskDeleteConfirmation")
        self.setWindowTitle("删除任务模板")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.paths = tuple(paths)
        self.delete_requested = False
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("taskDeleteConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("taskDeletePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "taskDeleteMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("删除任务模板", "taskDeleteTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("taskDeleteClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并保留模板")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        content = QWidget(panel)
        content.setObjectName("taskDeleteContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        target = QFrame(content)
        target.setObjectName("taskDeleteTarget")
        fields = QVBoxLayout(target)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(8)
        self.outcome = _label(f"将删除 {len(self.paths)} 个任务模板", "taskDeleteOutcome", target)
        fields.addWidget(self.outcome)
        fields.addWidget(_label("仅删除 Data\\Tasks 中下列 JSON 文件。", "taskDeleteScope", target))
        self.file_list = QTextEdit(target)
        self.file_list.setObjectName("taskDeleteFiles")
        self.file_list.setAccessibleName("将删除的完整模板文件名清单")
        self.file_list.setReadOnly(True)
        self.file_list.setAcceptRichText(False)
        self.file_list.setPlainText("\n".join(path.name for path in self.paths) or "无")
        self.file_list.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.file_list.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.file_list.setMinimumSize(0, 48)
        fields.addWidget(self.file_list, 1)
        body.addWidget(target, 1)
        body.addWidget(_label("历史日志、已排队任务、账号主档、当前设置和数据库不变。", "taskDeletePreserved", content))
        self.notice = _label("本次不创建备份，删除后无法在此处撤销。", "taskDeleteNotice", content)
        body.addWidget(self.notice)
        root.addWidget(content, 1)

        footer = QFrame(panel)
        footer.setObjectName("taskDeleteFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消删除", footer)
        self.no_button.setObjectName("taskDeleteNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.delete_button = QPushButton(f"删除 {len(self.paths)} 个模板", footer)
        self.delete_button.setObjectName("taskDeleteYes")
        self.delete_button.setFixedHeight(40)
        self.delete_button.setMinimumWidth(150)
        self.delete_button.setAutoDefault(False)
        self.delete_button.setEnabled(bool(self.paths))
        self.delete_button.clicked.connect(self._request_delete)
        actions.addWidget(self.no_button)
        actions.addWidget(self.delete_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_delete(self) -> None:
        if not self.paths:
            return
        self.delete_requested = True
        self.accept()

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(680, max(1, self._owner.width() - 48)), min(440, max(1, self._owner.height() - 80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))
        self._shade.setGeometry(self._owner.rect())

    def eventFilter(self, watched, event):
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit_to_owner()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        self._fit_to_owner()
        self._shade.show()
        self._shade.raise_()
        super().showEvent(event)
        self.no_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event) -> None:
        self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args) -> None:
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        danger = "#FF7182" if dark else p.danger_fg
        soft = "#3A1820" if dark else "#FFF1F3"
        self._mark.setPixmap(vector_icon("warning", color=danger, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#taskDeleteConfirmation {{ background:transparent; }}
QDialog#taskDeleteConfirmation QFrame#taskDeletePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#taskDeleteConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#taskDeleteConfirmation QLabel#taskDeleteTitle {{ font-size:20px;font-weight:700; }}
QDialog#taskDeleteConfirmation QLabel#taskDeleteMark {{ background:{soft};border-radius:9px; }}
QDialog#taskDeleteConfirmation QLabel#taskDeleteOutcome {{ font-size:16px;font-weight:600; }}
QDialog#taskDeleteConfirmation QLabel#taskDeleteScope,QDialog#taskDeleteConfirmation QLabel#taskDeletePreserved {{ color:{p.text_secondary}; }}
QDialog#taskDeleteConfirmation QFrame#taskDeleteTarget {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#taskDeleteConfirmation QTextEdit#taskDeleteFiles {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface_alt};border:none;padding:0;selection-background-color:{p.primary_selection}; }}
QDialog#taskDeleteConfirmation QLabel#taskDeleteNotice {{ color:{danger};background:{soft};border:1px solid {danger};border-radius:6px;padding:10px 12px;font-weight:600; }}
QDialog#taskDeleteConfirmation QWidget#taskDeleteContent {{ background:{p.surface}; }}
QDialog#taskDeleteConfirmation QFrame#taskDeleteFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#taskDeleteConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteNo:focus {{ border-color:{p.primary}; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteYes {{ background:{p.surface};color:{danger};border:2px solid {danger};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteYes:hover {{ background:{soft}; }}
QDialog#taskDeleteConfirmation QPushButton#taskDeleteYes:disabled {{ background:{p.surface_alt};color:{p.text_muted};border-color:{p.border}; }}
''')
