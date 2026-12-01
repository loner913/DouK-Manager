"""C6 presents the existing audit preview without executing a write or backup."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from douk_manager.core.account_audit import AccountAuditReport, AuditApplyPreview
from douk_manager.core.selector import compact_numbers
from douk_manager.ui.dialogs.smart_skip_confirm import _NumberPreview
from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _details(text: str, name: str, parent: QWidget, height: int) -> QTextEdit:
    edit = QTextEdit(parent)
    edit.setObjectName(name)
    edit.setReadOnly(True)
    edit.setAcceptRichText(False)
    edit.setPlainText(text)
    edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
    edit.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
    edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    edit.setFixedHeight(height)
    return edit


class _AuditGroup(QFrame):
    def __init__(self, title: str, numbers: tuple[int, ...], parent: QWidget):
        super().__init__(parent)
        self.setObjectName("auditGroup")
        self.numbers = numbers
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)
        layout.addWidget(_label(title, "auditGroupTitle", self))
        identifiers = compact_numbers(numbers) or "无"
        self.preview = _NumberPreview(identifiers, len(numbers), self)
        self.preview.setObjectName("auditNumbers")
        layout.addWidget(self.preview)
        self.toggle = QToolButton(self)
        self.toggle.setObjectName("auditGroupToggle")
        self.toggle.setText("查看完整清单")
        self.toggle.setAccessibleName(title + "，查看完整清单")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.details = _details(identifiers, "auditGroupDetails", self, 110)
        self.details.setAccessibleName(title + "的完整 A 编号清单")
        self.details.hide()
        layout.addWidget(self.details)
        self.preview.elision_changed.connect(self._update_toggle)
        self.toggle.toggled.connect(self._expand)
        self._update_toggle()

    def _update_toggle(self, *_args) -> None:
        self.toggle.setVisible(self.preview.truncated or self.toggle.isChecked())

    def _expand(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.toggle.setText("收起完整清单" if expanded else "查看完整清单")
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self._update_toggle()


class AccountAuditApplyConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, report: AccountAuditReport, preview: AuditApplyPreview,
                 enabled_before: int, master_path: Path, audit_state_path: Path, backup_root: Path):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("accountAuditApplyConfirmation")
        self.setWindowTitle("确认写入账号主档")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.report, self.preview = report, preview
        self.apply_requested = False
        self.changed_count = len(preview.to_disable) + len(preview.to_enable) + len(preview.to_pending)
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("accountAuditApplyConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("auditApplyPanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "auditApplyMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("确认写入账号主档", "auditApplyTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("auditApplyClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消写入")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)
        self.body_scroll = QScrollArea(panel)
        self.body_scroll.setObjectName("auditApplyScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self.body_scroll)
        content.setObjectName("auditApplyContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        summary = QFrame(content)
        summary.setObjectName("auditApplySummary")
        summary_layout = QVBoxLayout(summary)
        summary_layout.setContentsMargins(16, 12, 16, 12)
        summary_layout.setSpacing(6)
        self.outcome = _label(f"将应用 {self.changed_count} 个账号审计决定", "auditApplyOutcome", summary)
        summary_layout.addWidget(self.outcome)
        self.enabled_summary = _label(f"应用后启用账号数：{enabled_before} → {preview.enabled_after}", "auditApplyEnabled", summary)
        summary_layout.addWidget(self.enabled_summary)
        summary_layout.addWidget(_label(f"主档数组长度保持 {preview.array_length_after} 项不变。", "auditApplyLength", summary))
        body.addWidget(summary)
        self.groups = {}
        for key, title_text, numbers in (
            ("disable", f"将永久停用 {len(preview.to_disable)} 个账号", preview.to_disable),
            ("enable", f"将恢复启用 {len(preview.to_enable)} 个账号", preview.to_enable),
            ("pending", f"标记待复核 {len(preview.to_pending)} 个账号（不改主档）", preview.to_pending),
        ):
            group = _AuditGroup(title_text, numbers, content)
            self.groups[key] = group
            body.addWidget(group)
        body.addWidget(_label("所有 A 编号保持不变。被停用的条目留在原位，不会被删除。", "auditApplyPreserved", content))
        self.warnings = _details("\n".join(report.warnings), "auditApplyWarnings", content, 86)
        self.warnings.setAccessibleName("审计报告的完整警告信息")
        if report.warnings:
            body.addWidget(_label("审计提示", "auditApplyWarningsTitle", content))
            body.addWidget(self.warnings)
        else:
            self.warnings.hide()
        body.addWidget(_label("管理器会先做完整备份。实际备份路径见成功后的执行回执。", "auditApplyBackupHint", content))
        self.details_button = QToolButton(content)
        self.details_button.setObjectName("auditApplyDetailsToggle")
        self.details_button.setText("查看备份与恢复说明")
        self.details_button.setCheckable(True)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        body.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)
        text = (f"账号主档：\n{master_path}\n\n审计记录：\n{audit_state_path}\n\n预计完整备份分类目录：\n{backup_root}\n"
                "执行时生成时间戳子目录；此确认框不会提前创建备份。\n\n"
                "恢复方式：写入失败时，程序会按原流程尝试恢复主档与审计记录；请以实际返回结果为准。\n"
                "成功后的实际完整备份路径，在本页执行结果中显示。")
        self.details = _details(text, "auditApplyDetails", content, 140)
        self.details.setAccessibleName("完整写入目标、预计备份目录与恢复方式")
        self.details.hide()
        body.addWidget(self.details)
        self.details_button.toggled.connect(self._toggle_details)
        body.addStretch(1)
        self.body_scroll.setWidget(content)
        root.addWidget(self.body_scroll, 1)
        footer = QFrame(panel)
        footer.setObjectName("auditApplyFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("不写入", footer)
        self.no_button.setObjectName("auditApplyNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.apply_button = QPushButton(f"应用 {self.changed_count} 个决定", footer)
        self.apply_button.setObjectName("auditApplyYes")
        self.apply_button.setFixedSize(200, 40)
        self.apply_button.setAutoDefault(False)
        self.apply_button.clicked.connect(self._request_apply)
        actions.addWidget(self.no_button)
        actions.addWidget(self.apply_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_apply(self) -> None:
        self.apply_requested = True
        self.accept()

    def _toggle_details(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(760, max(1, self._owner.width() - 48)), min(780, max(1, self._owner.height() - 80)))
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
        warning, border, soft = ("#F4C76B", "#D9A441", "#342B1C") if dark else (p.warning_fg, "#C97B06", "#FFF7E6")
        self._mark.setPixmap(vector_icon("warning", color=warning, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#accountAuditApplyConfirmation {{ background:transparent; }}
QDialog#accountAuditApplyConfirmation QFrame#auditApplyPanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#accountAuditApplyConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#accountAuditApplyConfirmation QLabel#auditApplyTitle {{ font-size:20px;font-weight:700; }}
QDialog#accountAuditApplyConfirmation QLabel#auditApplyMark {{ background:{soft};border-radius:9px; }}
QDialog#accountAuditApplyConfirmation QLabel#auditApplyOutcome {{ font-size:16px;font-weight:600; }}
QDialog#accountAuditApplyConfirmation QLabel#auditGroupTitle,QDialog#accountAuditApplyConfirmation QLabel#auditApplyWarningsTitle {{ font-weight:600; }}
QDialog#accountAuditApplyConfirmation QLabel#auditNumbers,QDialog#accountAuditApplyConfirmation QLabel#auditApplyLength,QDialog#accountAuditApplyConfirmation QLabel#auditApplyPreserved,QDialog#accountAuditApplyConfirmation QLabel#auditApplyBackupHint {{ color:{p.text_secondary}; }}
QDialog#accountAuditApplyConfirmation QFrame#auditApplySummary,QDialog#accountAuditApplyConfirmation QFrame#auditGroup {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#accountAuditApplyConfirmation QScrollArea#auditApplyScroll,QDialog#accountAuditApplyConfirmation QWidget#auditApplyContent {{ background:{p.surface};border:none; }}
QDialog#accountAuditApplyConfirmation QTextEdit {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px;selection-background-color:{p.primary_selection}; }}
QDialog#accountAuditApplyConfirmation QTextEdit#auditApplyWarnings {{ color:{warning};background:{soft};border-color:{border}; }}
QDialog#accountAuditApplyConfirmation QToolButton {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.primary_fg};background:transparent;border:none;padding:0 4px; }}
QDialog#accountAuditApplyConfirmation QFrame#auditApplyFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#accountAuditApplyConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#accountAuditApplyConfirmation QPushButton#auditApplyClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#accountAuditApplyConfirmation QPushButton#auditApplyNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#accountAuditApplyConfirmation QPushButton#auditApplyNo:focus {{ border-color:{p.primary}; }}
QDialog#accountAuditApplyConfirmation QPushButton#auditApplyYes {{ background:{p.surface};color:{warning};border:2px solid {border};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#accountAuditApplyConfirmation QPushButton#auditApplyYes:hover {{ background:{soft}; }}
''')
