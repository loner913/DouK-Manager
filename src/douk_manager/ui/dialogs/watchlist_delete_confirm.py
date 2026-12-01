"""C5: require the target W identity before an irreversible archive deletion."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


def _label(value: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(value, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class WatchlistDeleteConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, w_id: int):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("watchlistDeleteConfirmation")
        self.setWindowTitle("永久删除归档观察账号")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        # C5's approved local exception: a single W identity is not an A-number list.
        self._expected_identifier = f"W{w_id}"
        self.delete_requested = False
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("watchlistDeleteConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("deletePanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 20)
        header.setSpacing(12)
        self._mark = _label("", "mark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        header.addWidget(_label("永久删除归档观察账号", "title", panel), 1)
        close = QPushButton("×", panel)
        close.setObjectName("close")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭永久删除确认")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        self.scroll = QScrollArea(panel)
        self.scroll.setObjectName("deleteScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("deleteContent")
        self.scroll.setWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)

        target = QFrame(content)
        target.setObjectName("target")
        target_rows = QVBoxLayout(target)
        target_rows.setContentsMargins(16, 12, 16, 12)
        target_rows.setSpacing(6)
        target_rows.addWidget(_label(f"将永久删除 {self._expected_identifier}", "targetTitle", target))
        target_rows.addWidget(_label("1 条观察记录 · 已归档 → 永久删除", "secondary", target))
        body.addWidget(target)
        body.addWidget(_label("其他观察记录与正式账号不变；W 编号高水位不会回退。", "secondary", content))
        body.addWidget(_label("此操作不生成备份点，删除后无法恢复。", "irreversible", content))
        prompt = _label(f"请输入 {self._expected_identifier} 以确认删除", "prompt", content)
        body.addWidget(prompt)
        self.identifier_edit = QLineEdit(content)
        self.identifier_edit.setObjectName("deleteIdentifier")
        self.identifier_edit.setPlaceholderText(self._expected_identifier)
        self.identifier_edit.setClearButtonEnabled(True)
        self.identifier_edit.setFixedHeight(40)
        self.identifier_edit.setAccessibleName(prompt.text())
        prompt.setBuddy(self.identifier_edit)
        body.addWidget(self.identifier_edit)
        body.addStretch(1)
        root.addWidget(self.scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("deleteFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("不删除", footer)
        self.no_button.setObjectName("noDelete")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.delete_button = QPushButton(f"永久删除 {self._expected_identifier}", footer)
        self.delete_button.setObjectName("deleteTarget")
        self.delete_button.setAutoDefault(False)
        self.delete_button.setFixedHeight(40)
        self.delete_button.setMinimumWidth(150)
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self._request_delete)
        actions.addWidget(self.no_button)
        actions.addWidget(self.delete_button)
        root.addWidget(footer)
        self.identifier_edit.textChanged.connect(self._update_gate)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _update_gate(self, *_args) -> None:
        self.delete_button.setEnabled(self.identifier_edit.text() == self._expected_identifier)

    def _request_delete(self) -> None:
        # Recheck at activation, even if the button was previously enabled.
        if self.identifier_edit.text() != self._expected_identifier:
            self._update_gate()
            return
        self.delete_requested = True
        self.accept()

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(640, max(1, self._owner.width() - 48)), min(500, max(1, self._owner.height() - 80)))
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
        # Reuse the current overview's readable danger pair locally.
        danger = "#FF7182" if dark else p.danger_fg
        soft = "#3A1820" if dark else "#FFF1F3"
        self._mark.setPixmap(vector_icon("warning", color=danger, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#watchlistDeleteConfirmation {{ background:transparent; }}
QFrame#deletePanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QFrame#deletePanel QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QFrame#deletePanel QLabel#title {{ font-size:20px;font-weight:700; }}
QFrame#deletePanel QLabel#mark {{ background:{soft};border-radius:9px; }}
QFrame#deletePanel QLabel#targetTitle {{ font-size:16px;font-weight:600; }}
QFrame#deletePanel QLabel#secondary {{ color:{p.text_secondary}; }}
QFrame#target {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QFrame#deletePanel QLabel#irreversible {{ color:{danger};background:{soft};border:1px solid {danger};border-radius:6px;padding:10px 12px;font-weight:600; }}
QFrame#deletePanel QLabel#prompt {{ font-weight:600; }}
QLineEdit#deleteIdentifier {{ background:{p.surface};color:{p.text_primary};border:1px solid {p.border_strong};border-radius:8px;padding:0 12px;selection-background-color:{p.primary_selection};font-family:"Microsoft YaHei UI";font-size:14px; }}
QLineEdit#deleteIdentifier:focus {{ border:2px solid {p.primary}; }}
QScrollArea#deleteScroll,QWidget#deleteContent {{ border:none;background:{p.surface}; }}
QFrame#deleteFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QFrame#deletePanel QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 14px;min-height:0; }}
QFrame#deletePanel QPushButton#close {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QFrame#deletePanel QPushButton#noDelete {{ background:{p.surface};color:{p.text_primary};min-height:36px;max-height:36px;border:2px solid {p.border_strong};padding:0; }}
QFrame#deletePanel QPushButton#noDelete:focus {{ border-color:{p.primary}; }}
QFrame#deletePanel QPushButton#deleteTarget {{ background:{p.surface};color:{danger};min-height:36px;max-height:36px;border:2px solid {danger};font-weight:600; }}
QFrame#deletePanel QPushButton#deleteTarget:hover {{ background:{soft}; }}
QFrame#deletePanel QPushButton#deleteTarget:disabled {{ background:{p.surface_alt};color:{p.text_muted};border-color:{p.border}; }}
''')
