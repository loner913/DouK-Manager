"""C13: present the existing private-reference decisions without reclassifying them."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from douk_manager.core.selector import compact_numbers
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


GROUP_LABELS = {
    "recent_private": "近期有私密提示 · 将跳过",
    "recent_non_private": "近期明确非私密 · 纳入",
    "recent_uncertain": "近期不确定 · 纳入",
    "expired_private": "历史私密但已过期 · 纳入",
    "expired_non_private": "历史非私密但已过期 · 纳入",
    "expired_uncertain": "历史仅有不确定状态 · 纳入",
    "no_record": "没有可靠历史记录 · 纳入",
}


class SmartSkipChoice:
    SKIP = "skip"
    FORCE_ALL = "force_all"
    CANCEL = "cancel"


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _fit_number_preview(identifiers: str, count: int, width: int, metrics, *, prefix="", suffix="") -> str:
    """Fit complete compact-number segments, reserving the count when elided."""
    width = max(0, width - 2)
    def fits(text):
        return max(metrics.horizontalAdvance(text), metrics.boundingRect(text).width()) <= width
    full = prefix + identifiers + suffix
    if fits(full):
        return full
    tail = "…" + (suffix if suffix else f" 共 {count} 个")
    segments = identifiers.split(",")
    low, high = 0, len(segments)
    while low < high:
        middle = (low + high + 1) // 2
        if fits(prefix + ",".join(segments[:middle]) + tail):
            low = middle
        else:
            high = middle - 1
    text = prefix + ",".join(segments[:low]) + tail
    if fits(text):
        return text
    # A very narrow/transient layout must not show half of an A identifier.
    total = f"共 {count} 个"
    return total if fits(total) else metrics.elidedText(total, Qt.TextElideMode.ElideRight, width)


class _NumberPreview(QLabel):
    elision_changed = Signal(bool)

    def __init__(self, identifiers: str, count: int, parent: QWidget, *, prefix="", suffix=""):
        super().__init__(parent)
        self.identifiers = identifiers
        self.count = count
        self.prefix = prefix
        self.suffix = suffix
        self.truncated = False
        self.setObjectName("skipSecondary")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._refresh()

    def _refresh(self):
        text = _fit_number_preview(self.identifiers, self.count, self.contentsRect().width(),
                                   self.fontMetrics(), prefix=self.prefix, suffix=self.suffix)
        self.setText(text)
        truncated = text != self.prefix + self.identifiers + self.suffix
        if truncated != self.truncated:
            self.truncated = truncated
            self.elision_changed.emit(truncated)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()

    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.ContentsRectChange) and hasattr(self, "identifiers"):
            self._refresh()
        return result


class _SelectionLine(QWidget):
    def __init__(self, prefix: str, identifiers: str, suffix: str, count: int, parent: QWidget):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.preview = _NumberPreview(identifiers, count, self, prefix=prefix, suffix=suffix)
        layout.addWidget(self.preview)
        toggle = QToolButton(self)
        toggle.setObjectName("selectionToggle")
        toggle.setText("查看完整清单")
        toggle.setCheckable(True)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        toggle.setAccessibleName(prefix + "查看完整清单")
        details = QTextEdit(self)
        details.setReadOnly(True)
        details.setPlainText(identifiers)
        details.setFixedHeight(120)
        details.hide()
        def update_visibility(*_args):
            toggle.setVisible(self.preview.truncated or toggle.isChecked())
        def expand(checked):
            details.setVisible(checked)
            toggle.setText("收起完整清单" if checked else "查看完整清单")
            toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
            update_visibility()
        toggle.toggled.connect(expand)
        self.preview.elision_changed.connect(update_visibility)
        layout.addWidget(toggle)
        layout.addWidget(details)
        update_visibility()


class _DecisionGroup(QFrame):
    def __init__(self, category: str, decisions: tuple, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("skipGroup" if category == "recent_private" else "includedGroup")
        self.category = category
        self.numbers = tuple(decision.a_number for decision in decisions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        self.toggle = QToolButton(self)
        self.toggle.setObjectName("groupToggle")
        self.toggle.setText(f"{GROUP_LABELS[category]}（{len(decisions)} 个）")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleName(self.toggle.text() + "，展开账号清单")
        layout.addWidget(self.toggle)
        # One selectable text viewport per category, regardless of account volume.
        self.details = QTextEdit(self)
        self.details.setObjectName("groupDetails")
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        text = compact_numbers(self.numbers)
        self.preview = _NumberPreview(text, len(decisions), self)
        layout.addWidget(self.preview)
        if len(text) > 60:
            self.toggle.setText(self.toggle.text() + " · 查看完整清单")
        if category == "recent_uncertain":
            text += "\n仅有未开始、错误或中断记录，不能据此判断为私密。"
        if category == "recent_private":
            text += "\n\n近期私密依据：\n" + "\n".join(
                f"{compact_numbers((decision.a_number,))}：{decision.source_text}"
                for decision in decisions
            )
        self.details.setPlainText(text)
        self.details.setAccessibleName(GROUP_LABELS[category] + "完整编号与依据")
        self.details.setMinimumHeight(120)
        self.details.setMaximumHeight(180)
        self.details.hide()
        layout.addWidget(self.details)
        self.toggle.toggled.connect(self._expand)

    def _expand(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleName(self.toggle.text() + ("，收起账号清单" if expanded else "，展开账号清单"))


class SmartSkipPreviewDialog(QDialog):
    """Use set_preview for grouped data; retain the original complete text API."""

    SCREEN_MARGIN = 48

    def __init__(self, text: str, *, can_skip: bool, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("smartSkipConfirmation")
        self.setWindowTitle("智能跳过预览")
        self.setModal(True)
        self.setSizeGripEnabled(True)
        self._choice = SmartSkipChoice.CANCEL
        self._owner = parent.window() if parent is not None else None
        self._theme = getattr(parent, "_modern_theme", None)
        self.groups: dict[str, _DecisionGroup] = {}
        self._shade = None
        if self._owner is not None:
            self._shade = QFrame(self._owner)
            self._shade.setObjectName("smartSkipConfirmationShade")
            self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
            self._shade.hide()
            self.destroyed.connect(self._shade.deleteLater)
            self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("smartSkipPanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.addWidget(_label("智能跳过预览", "skipTitle", panel), 1)
        close = QPushButton("×", panel)
        close.setObjectName("skipClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭预览并取消创建")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        self.details = QTextEdit(self)
        self.details.setObjectName("smartSkipPreviewDetails")
        self.details.setReadOnly(True)
        self.details.setPlainText(text)
        self.details.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        root.addWidget(self.details, 1)
        self.scroll = QScrollArea(panel)
        self.scroll.setObjectName("smartSkipScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.hide()
        root.addWidget(self.scroll, 1)

        self.buttons = QFrame(panel)
        self.buttons.setObjectName("smartSkipFooter")
        actions = QHBoxLayout(self.buttons)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.cancel_button = QPushButton("取消创建", self.buttons)
        self.skip_button = QPushButton("按预览跳过", self.buttons)
        self.force_button = QPushButton("强制包含全部", self.buttons)
        for button, name in [(self.cancel_button, "smartSkipCancelButton"),
                             (self.skip_button, "smartSkipAcceptButton"),
                             (self.force_button, "smartSkipForceButton")]:
            button.setObjectName(name)
            button.setFixedHeight(40)
            button.setMinimumWidth(108)
            button.setAutoDefault(False)
            actions.addWidget(button)
        self.skip_button.setEnabled(can_skip)
        self.cancel_button.setDefault(True)
        self.skip_button.clicked.connect(self._choose_skip)
        self.force_button.clicked.connect(self._choose_force_all)
        self.cancel_button.clicked.connect(self.reject)
        root.addWidget(self.buttons)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_screen()

    def set_preview(self, preview) -> None:
        """Render only this already-computed preview; never rescan or mutate it."""
        content = QWidget()
        content.setObjectName("smartSkipContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        summary = QFrame(content)
        summary.setObjectName("smartSkipSummary")
        rows = QVBoxLayout(summary)
        rows.setContentsMargins(16, 12, 16, 12)
        rows.setSpacing(8)
        rows.addWidget(_label(f"扫描窗口：最近 {preview.validity_days} 天内全部可解析任务日志", "skipSecondary", summary))
        rows.addWidget(_SelectionLine("输入账号：", preview.requested.compact,
                       f"（共 {preview.requested.selected_positions} 个，有效 URL {preview.requested.selected_valid_urls} 个）",
                       preview.requested.selected_positions, summary))
        effective = preview.effective.compact if preview.effective is not None else "跳过后为空，无法按预览创建"
        outcome = _SelectionLine("最终纳入：", effective, "",
                                 preview.effective.selected_positions if preview.effective is not None else 0, summary)
        outcome.findChild(QLabel).setObjectName("skipOutcome")
        rows.addWidget(outcome)
        body.addWidget(summary)
        groups = {category: [] for category in GROUP_LABELS}
        for decision in preview.decisions:
            groups[decision.category].append(decision)
        self.groups = {}
        for category, decisions in groups.items():
            if decisions:
                group = _DecisionGroup(category, tuple(decisions), content)
                self.groups[category] = group
                body.addWidget(group)
        body.addStretch(1)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(content)
        self.details.hide()
        self.scroll.show()
        self.skip_button.setEnabled(preview.effective is not None)

    @property
    def choice(self) -> str:
        return self._choice

    def reject(self) -> None:
        self._choice = SmartSkipChoice.CANCEL
        super().reject()

    def _choose_skip(self) -> None:
        if self.skip_button.isEnabled():
            self._choice = SmartSkipChoice.SKIP
            self.accept()

    def _choose_force_all(self) -> None:
        self._choice = SmartSkipChoice.FORCE_ALL
        self.accept()

    def _fit_to_screen(self) -> None:
        if self._owner is not None:
            maximum_width = max(1, self._owner.width() - 48)
            maximum_height = max(1, self._owner.height() - 80)
        else:
            screen = self.screen() or QApplication.primaryScreen()
            available = screen.availableGeometry() if screen is not None else None
            maximum_width = max(1, available.width() - self.SCREEN_MARGIN * 2) if available else 900
            maximum_height = max(1, available.height() - self.SCREEN_MARGIN * 2) if available else 680
        self.setMinimumSize(min(560, maximum_width), min(360, maximum_height))
        self.setMaximumSize(maximum_width, maximum_height)
        self.resize(min(880, maximum_width), min(720, maximum_height))
        if self._owner is not None:
            self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))
            self._shade.setGeometry(self._owner.rect())
        elif available is not None:
            self.move(available.center() - self.rect().center())

    def eventFilter(self, watched, event):
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit_to_screen()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        self._fit_to_screen()
        if self._shade is not None:
            self._shade.show()
            self._shade.raise_()
        super().showEvent(event)
        self.cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event) -> None:
        if self._shade is not None:
            self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args) -> None:
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        danger = "#FF7182" if dark else p.danger_fg
        warning = "#E5AD65" if dark else "#8A5A00"
        soft = "#2F281D" if dark else "#FFF6E6"
        self.setStyleSheet(f'''
QDialog#smartSkipConfirmation {{ background:{p.surface};border:0; }}
QDialog#smartSkipConfirmation QFrame#smartSkipPanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#smartSkipConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:transparent;border:none; }}
QDialog#smartSkipConfirmation QLabel#skipTitle {{ font-size:20px;font-weight:700; }}
QDialog#smartSkipConfirmation QLabel#skipSecondary {{ color:{p.text_secondary}; }}
QDialog#smartSkipConfirmation QLabel#skipOutcome {{ font-size:15px;font-weight:600; }}
QDialog#smartSkipConfirmation QFrame#smartSkipSummary,QDialog#smartSkipConfirmation QFrame#includedGroup {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#smartSkipConfirmation QFrame#skipGroup {{ background:{soft};border:1px solid {warning};border-radius:10px; }}
QDialog#smartSkipConfirmation QToolButton#groupToggle {{ font-family:"Microsoft YaHei UI";font-size:13px;font-weight:600;color:{p.text_primary};background:transparent;border:none;padding:4px 0;text-align:left; }}
QDialog#smartSkipConfirmation QFrame#skipGroup QToolButton#groupToggle {{ color:{warning}; }}
QDialog#smartSkipConfirmation QToolButton#groupToggle:focus {{ border:1px solid {p.primary};border-radius:4px; }}
QDialog#smartSkipConfirmation QToolButton#selectionToggle {{ color:{p.primary_fg};background:transparent;border:none;padding:2px 0;font-size:12px; }}
QDialog#smartSkipConfirmation QTextEdit {{ font-family:"Microsoft YaHei UI";font-size:13px;background:{p.surface};color:{p.text_primary};border:1px solid {p.border};border-radius:6px;padding:8px;selection-background-color:{p.primary_selection}; }}
QDialog#smartSkipConfirmation QScrollArea#smartSkipScroll,QDialog#smartSkipConfirmation QWidget#smartSkipContent {{ background:{p.surface};border:none; }}
QDialog#smartSkipConfirmation QFrame#smartSkipFooter {{ background:{p.surface};border-top:1px solid {p.border}; }}
QDialog#smartSkipConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#smartSkipConfirmation QPushButton#skipClose {{ color:{p.text_muted};background:transparent;border:none;font-size:22px;padding:0; }}
QDialog#smartSkipConfirmation QPushButton#smartSkipCancelButton {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#smartSkipConfirmation QPushButton#smartSkipCancelButton:focus {{ border-color:{p.primary}; }}
QDialog#smartSkipConfirmation QPushButton#smartSkipAcceptButton {{ background:#0B5FD8;color:#FFFFFF;border:1px solid #0B5FD8;min-height:38px;max-height:38px;font-weight:600; }}
QDialog#smartSkipConfirmation QPushButton#smartSkipForceButton {{ background:{p.surface};color:{danger};border:2px solid {danger};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#smartSkipConfirmation QPushButton#smartSkipAcceptButton:disabled {{ background:{p.surface_alt};color:{p.text_muted};border-color:{p.border}; }}
''')
