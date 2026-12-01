"""C4 presents one selected W identity without performing the archive."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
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


class WatchlistArchiveConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, w_id: int, original_note: str = ""):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("watchlistArchiveConfirmation")
        self.setWindowTitle("归档观察账号")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.w_identifier = f"W{w_id}"
        self.archive_requested = False
        self._confirmed_archive_note = ""
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("watchlistArchiveConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("watchlistArchivePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "watchlistArchiveMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("归档观察账号", "watchlistArchiveTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("watchlistArchiveClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消归档")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        scroll = QScrollArea(panel)
        scroll.setObjectName("watchlistArchiveScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll = scroll
        content = QWidget(scroll)
        content.setObjectName("watchlistArchiveContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        target = QFrame(content)
        target.setObjectName("watchlistArchiveTarget")
        fields = QVBoxLayout(target)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(8)
        fields.addWidget(_label("将归档 1 个观察账号", "watchlistArchiveOutcome", target))
        self.identity = _label(f"观察账号 {self.w_identifier}", "watchlistArchiveIdentity", target)
        fields.addWidget(self.identity)
        fields.addWidget(_label("观察中 → 已归档", "watchlistArchiveState", target))
        fields.addWidget(_label("归档后不再安排复查提醒。", "watchlistArchiveEffect", target))
        body.addWidget(target)
        note_box = QFrame(content)
        note_box.setObjectName("watchlistArchiveNoteBox")
        notes = QVBoxLayout(note_box)
        notes.setContentsMargins(16, 12, 16, 12)
        notes.setSpacing(8)
        notes.addWidget(_label("本次归档备注（选填）", "watchlistArchiveNoteTitle", note_box))
        self.note_edit = QPlainTextEdit(note_box)
        self.note_edit.setObjectName("watchlistArchiveNoteInput")
        self.note_edit.setFixedHeight(82)
        self.note_edit.setTabChangesFocus(True)
        self.note_edit.setPlaceholderText("例如：近期不再关注，先归档；有需要时再恢复。")
        self.note_edit.setAccessibleName("本次归档备注，选填")
        notes.addWidget(self.note_edit)
        notes.addWidget(_label("只记入本次归档历史，不修改原观察备注。", "watchlistArchiveNoteHint", note_box))
        self.note_error = _label("", "watchlistArchiveNoteError", note_box)
        self.note_error.hide()
        notes.addWidget(self.note_error)
        self.original_note_button = QToolButton(note_box)
        self.original_note_button.setObjectName("watchlistArchiveOriginalToggle")
        self.original_note_button.setText("查看原观察备注")
        self.original_note_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.original_note_button.setArrowType(Qt.ArrowType.RightArrow)
        self.original_note_button.setCheckable(True)
        self.original_note_button.setFixedHeight(26)
        notes.addWidget(self.original_note_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.original_note_label = _label(original_note or "无观察备注", "watchlistArchiveOriginalNote", note_box)
        self.original_note_label.hide()
        notes.addWidget(self.original_note_label)
        self.original_note_button.toggled.connect(self._toggle_original_note)
        body.addWidget(note_box)
        body.addWidget(_label("保留原 W 编号、账号资料和历史记录；W 编号分配进度不回退。", "watchlistArchivePreserved", content))
        recovery = QFrame(content)
        recovery.setObjectName("watchlistArchiveRecovery")
        recovery_layout = QVBoxLayout(recovery)
        recovery_layout.setContentsMargins(16, 12, 16, 12)
        recovery_layout.setSpacing(8)
        recovery_layout.addWidget(_label("之后可以恢复观察", "watchlistArchiveRecoveryTitle", recovery))
        self.recovery_hint = _label(
            f"观察名单 → 状态选“已归档” → 选中 {self.w_identifier} → “恢复观察”。\n设置新的复查时间后，恢复为“观察中”。",
            "watchlistArchiveRecoveryHint", recovery)
        recovery_layout.addWidget(self.recovery_hint)
        body.addWidget(recovery)
        body.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("watchlistArchiveFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消归档", footer)
        self.no_button.setObjectName("watchlistArchiveNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.archive_button = QPushButton("归档 1 个账号", footer)
        self.archive_button.setObjectName("watchlistArchiveYes")
        self.archive_button.setFixedSize(160, 40)
        self.archive_button.setAutoDefault(False)
        self.archive_button.clicked.connect(self._request_archive)
        actions.addWidget(self.no_button)
        actions.addWidget(self.archive_button)
        root.addWidget(footer)
        self.note_edit.textChanged.connect(self._validate_note)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_archive(self) -> None:
        if not self._validate_note():
            return
        self._confirmed_archive_note = self.note_edit.toPlainText().strip()
        self.archive_requested = True
        self.accept()

    @property
    def archive_note(self) -> str:
        return self._confirmed_archive_note

    def _validate_note(self) -> bool:
        valid = len(self.note_edit.toPlainText().strip()) <= 4000
        self.note_error.setText("备注最多 4000 个字符，请缩短后再归档。" if not valid else "")
        self.note_error.setVisible(not valid)
        self.archive_button.setEnabled(valid)
        return valid

    def _toggle_original_note(self, expanded: bool) -> None:
        self.original_note_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.original_note_button.setText("收起原观察备注" if expanded else "查看原观察备注")
        self.original_note_label.setVisible(expanded)

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(680, max(1, self._owner.width() - 48)), min(700, max(1, self._owner.height() - 80)))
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
        danger = "#FF7182" if self._theme is not None and self._theme.mode is ThemeMode.DARK else p.danger_fg
        self._mark.setPixmap(vector_icon("folder", color=p.primary, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#watchlistArchiveConfirmation {{ background:transparent; }}
QDialog#watchlistArchiveConfirmation QFrame#watchlistArchivePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#watchlistArchiveConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveTitle {{ font-size:20px;font-weight:700; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveMark {{ background:{p.surface_alt};border-radius:9px; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveOutcome {{ font-size:16px;font-weight:600; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveIdentity {{ font-size:20px;font-weight:700; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveState,QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveEffect,QDialog#watchlistArchiveConfirmation QLabel#watchlistArchivePreserved,QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveRecoveryHint {{ color:{p.text_secondary}; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveRecoveryTitle {{ font-weight:600; }}
QDialog#watchlistArchiveConfirmation QFrame#watchlistArchiveNoteBox {{ background:{p.surface};border:1px solid {p.border};border-radius:10px; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveNoteTitle {{ font-size:14px;font-weight:600; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveNoteHint {{ font-size:12px;color:{p.text_secondary}; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveNoteError {{ font-size:12px;color:{danger}; }}
QDialog#watchlistArchiveConfirmation QPlainTextEdit#watchlistArchiveNoteInput {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface};border:1px solid {p.border_strong};border-radius:6px;padding:8px;selection-background-color:{p.primary_selection}; }}
QDialog#watchlistArchiveConfirmation QPlainTextEdit#watchlistArchiveNoteInput:focus {{ border-color:{p.primary}; }}
QDialog#watchlistArchiveConfirmation QToolButton#watchlistArchiveOriginalToggle {{ color:{p.primary_fg};background:transparent;border:none;font-family:"Microsoft YaHei UI";font-size:12px;padding:0; }}
QDialog#watchlistArchiveConfirmation QLabel#watchlistArchiveOriginalNote {{ color:{p.text_secondary};background:{p.surface_alt};border-radius:6px;padding:8px; }}
QDialog#watchlistArchiveConfirmation QFrame#watchlistArchiveTarget,QDialog#watchlistArchiveConfirmation QFrame#watchlistArchiveRecovery {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#watchlistArchiveConfirmation QScrollArea#watchlistArchiveScroll,QDialog#watchlistArchiveConfirmation QWidget#watchlistArchiveContent {{ background:{p.surface};border:none; }}
QDialog#watchlistArchiveConfirmation QFrame#watchlistArchiveFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#watchlistArchiveConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveNo:focus {{ border-color:{p.primary}; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveYes {{ background:{p.surface};color:{p.primary_fg};border:2px solid {p.primary};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveYes:hover {{ background:{p.surface_alt}; }}
QDialog#watchlistArchiveConfirmation QPushButton#watchlistArchiveYes:disabled {{ color:{p.text_muted};border-color:{p.border}; }}
''')
