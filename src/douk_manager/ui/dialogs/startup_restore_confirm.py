"""C1 presents a captured Startup source without reading or restoring its files."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from douk_manager.core.backup import BackupService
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


class StartupRestoreConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, snapshot: Path):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("startupRestoreConfirmation")
        self.setWindowTitle("恢复 Startup 观察数据")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.snapshot = Path(snapshot)
        self.data_files = BackupService.STARTUP_DATA_FILES
        self.restore_requested = False
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("startupRestoreConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("startupRestorePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "startupRestoreMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("恢复 Startup 观察数据", "startupRestoreTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("startupRestoreClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消恢复")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        scroll = QScrollArea(panel)
        scroll.setObjectName("startupRestoreScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll = scroll
        content = QWidget(scroll)
        content.setObjectName("startupRestoreContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        target = QFrame(content)
        target.setObjectName("startupRestoreTarget")
        fields = QVBoxLayout(target)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(8)
        self.outcome = _label(f"将恢复 {len(self.data_files)} 个观察数据文件", "startupRestoreOutcome", target)
        fields.addWidget(self.outcome)
        self.files_label = _label("\n".join(self.data_files), "startupRestoreFiles", target)
        fields.addWidget(self.files_label)
        fields.addWidget(_label("来源快照", "startupRestoreSourceLabel", target))
        self.source_path = QTextEdit(target)
        self.source_path.setObjectName("startupRestoreSource")
        self.source_path.setAccessibleName("来源 Startup 快照的完整路径")
        self.source_path.setReadOnly(True)
        self.source_path.setAcceptRichText(False)
        self.source_path.setPlainText(str(self.snapshot))
        self.source_path.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.source_path.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.source_path.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.source_path.setFixedHeight(68)
        fields.addWidget(self.source_path)
        body.addWidget(target)
        self.notice = _label("不可回退项：W 高水位和请求收据按不可回退规则合并。", "startupRestoreNotice", content)
        body.addWidget(self.notice)
        body.addWidget(_label("正式 Volume、Excel、数据库和任务模板不会由此入口恢复。", "startupRestorePreserved", content))
        body.addWidget(_label("恢复期间阻止观察写入；完成后自动重新执行启动安全检查。", "startupRestoreProcess", content))
        body.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("startupRestoreFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消恢复", footer)
        self.no_button.setObjectName("startupRestoreNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.restore_button = QPushButton(f"恢复 {len(self.data_files)} 个数据文件", footer)
        self.restore_button.setObjectName("startupRestoreYes")
        self.restore_button.setFixedHeight(40)
        self.restore_button.setMinimumWidth(170)
        self.restore_button.setAutoDefault(False)
        self.restore_button.clicked.connect(self._request_restore)
        actions.addWidget(self.no_button)
        actions.addWidget(self.restore_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_restore(self) -> None:
        self.restore_requested = True
        self.accept()

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(680, max(1, self._owner.width() - 48)), min(560, max(1, self._owner.height() - 80)))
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
        warning = "#F4C76B" if dark else p.warning_fg
        border = "#D9A441" if dark else "#C97B06"
        soft = "#342B1C" if dark else "#FFF7E6"
        self._mark.setPixmap(vector_icon("warning", color=warning, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#startupRestoreConfirmation {{ background:transparent; }}
QDialog#startupRestoreConfirmation QFrame#startupRestorePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#startupRestoreConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#startupRestoreConfirmation QLabel#startupRestoreTitle {{ font-size:20px;font-weight:700; }}
QDialog#startupRestoreConfirmation QLabel#startupRestoreMark {{ background:{soft};border-radius:9px; }}
QDialog#startupRestoreConfirmation QLabel#startupRestoreOutcome {{ font-size:16px;font-weight:600; }}
QDialog#startupRestoreConfirmation QLabel#startupRestoreFiles,QDialog#startupRestoreConfirmation QLabel#startupRestoreSourceLabel,QDialog#startupRestoreConfirmation QLabel#startupRestorePreserved,QDialog#startupRestoreConfirmation QLabel#startupRestoreProcess {{ color:{p.text_secondary}; }}
QDialog#startupRestoreConfirmation QFrame#startupRestoreTarget {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#startupRestoreConfirmation QTextEdit#startupRestoreSource {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px;selection-background-color:{p.primary_selection}; }}
QDialog#startupRestoreConfirmation QLabel#startupRestoreNotice {{ color:{warning};background:{soft};border:1px solid {border};border-radius:6px;padding:10px 12px;font-weight:600; }}
QDialog#startupRestoreConfirmation QScrollArea#startupRestoreScroll,QDialog#startupRestoreConfirmation QWidget#startupRestoreContent {{ background:{p.surface};border:none; }}
QDialog#startupRestoreConfirmation QFrame#startupRestoreFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#startupRestoreConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#startupRestoreConfirmation QPushButton#startupRestoreClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#startupRestoreConfirmation QPushButton#startupRestoreNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#startupRestoreConfirmation QPushButton#startupRestoreNo:focus {{ border-color:{p.primary}; }}
QDialog#startupRestoreConfirmation QPushButton#startupRestoreYes {{ background:{p.surface};color:{warning};border:2px solid {border};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#startupRestoreConfirmation QPushButton#startupRestoreYes:hover {{ background:{soft}; }}
''')
