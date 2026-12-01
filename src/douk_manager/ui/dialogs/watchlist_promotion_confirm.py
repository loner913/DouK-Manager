"""C2 presents the original promotion preview without reading or writing data."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from douk_manager.core.selector import compact_numbers
from douk_manager.core.watchlist_promotion import PromotionPreview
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


class WatchlistPromotionConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, preview: PromotionPreview, master_path: Path, excel_path: Path):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("watchlistPromotionConfirmation")
        self.setWindowTitle("确认观察账号转正")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.preview = preview
        self.master_path = Path(master_path)
        self.excel_path = Path(excel_path)
        self.completes_existing = preview.formal_status in {"formal_exists", "recovery_ready"}
        self.w_identifier = f"W{preview.w_id}"
        target = preview.existing_a_number if self.completes_existing else preview.next_a_number
        self.a_identifier = compact_numbers([target]) if target is not None else "无"
        self.promotion_requested = False
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("watchlistPromotionConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("watchlistPromotionPanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "watchlistPromotionMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("确认观察账号转正", "watchlistPromotionTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("watchlistPromotionClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消转正")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        scroll = QScrollArea(panel)
        scroll.setObjectName("watchlistPromotionScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll = scroll
        content = QWidget(scroll)
        content.setObjectName("watchlistPromotionContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        target_box = QFrame(content)
        target_box.setObjectName("watchlistPromotionTarget")
        fields = QVBoxLayout(target_box)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(8)
        self.outcome = _label("将完成 1 个观察账号的转正" if self.completes_existing else "将转正 1 个观察账号", "watchlistPromotionOutcome", target_box)
        fields.addWidget(self.outcome)
        self.identity = _label(f"观察账号 {self.w_identifier}", "watchlistPromotionIdentity", target_box)
        fields.addWidget(self.identity)
        self.target_label = _label(("关联已有正式账号：" if self.completes_existing else "预览正式编号：") + self.a_identifier, "watchlistPromotionTargetNumber", target_box)
        fields.addWidget(self.target_label)
        fields.addWidget(_label("观察中 → 已转正", "watchlistPromotionState", target_box))
        self.files_caption = _label("已核对的正式文件" if self.completes_existing else "将写入的正式文件", "watchlistPromotionFilesCaption", target_box)
        fields.addWidget(self.files_caption)
        self.files_label = _label(f"{self.master_path.name}\n{self.excel_path.name}", "watchlistPromotionFiles", target_box)
        fields.addWidget(self.files_label)
        body.addWidget(target_box)

        self.notice = _label(
            "本次只补齐观察记录的转正状态，关联现有正式编号。" if self.completes_existing else
            "正式 JSON 与 Excel 写入并复读成功后，才更新观察状态。",
            "watchlistPromotionNotice", content)
        body.addWidget(self.notice)
        body.addWidget(_label(
            "现有正式文件和 A 编号保持；观察记录保留原 W 编号。" if self.completes_existing else
            "已有正式账号的 A 编号不变；当前观察记录保留原 W 编号。",
            "watchlistPromotionPreserved", content))
        self.backup_hint = _label(
            "正式记录已存在且一致，本次不重复新增正式账号。" if self.completes_existing else
            "写入前保存双文件 .bak 回滚副本；失败时程序尝试恢复。",
            "watchlistPromotionBackupHint", content)
        body.addWidget(self.backup_hint)
        self.details_button = QToolButton(content)
        self.details_button.setObjectName("watchlistPromotionDetailsButton")
        self.details_button.setText("查看文件详情" if self.completes_existing else "查看文件与回滚详情")
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.details_button.setCheckable(True)
        self.details_button.setFixedHeight(30)
        body.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.details = QTextEdit(content)
        self.details.setObjectName("watchlistPromotionDetails")
        self.details.setAccessibleName("正式文件和回滚副本的完整路径" if not self.completes_existing else "已核对的正式文件完整路径")
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.details.setFixedHeight(150)
        text = f"正式文件：\n{self.master_path}\n{self.excel_path}"
        if self.completes_existing:
            text += "\n\n本次只补齐观察记录状态，不新增正式记录。"
        else:
            backups = tuple(path.with_name(path.name + ".bak") for path in (self.master_path, self.excel_path))
            text += f"\n\n执行前将保存的回滚副本：\n{backups[0]}\n{backups[1]}"
            text += "\n\n恢复方式：若写入失败，程序会尝试使用这两个副本恢复正式文件；请以实际返回结果为准。"
        text += "\n\n后续入口：观察名单 → 刷新 → 预览转正，核对当前结果。"
        self.details.setPlainText(text)
        self.details.hide()
        self.details_button.toggled.connect(self._toggle_details)
        body.addWidget(self.details)
        body.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("watchlistPromotionFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消转正", footer)
        self.no_button.setObjectName("watchlistPromotionNo")
        self.no_button.setFixedSize(100, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.promote_button = QPushButton("完成 1 个账号转正" if self.completes_existing else "转正 1 个观察账号", footer)
        self.promote_button.setObjectName("watchlistPromotionYes")
        self.promote_button.setFixedHeight(40)
        self.promote_button.setMinimumWidth(190)
        self.promote_button.setAutoDefault(False)
        self.promote_button.clicked.connect(self._request_promotion)
        actions.addWidget(self.no_button)
        actions.addWidget(self.promote_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_promotion(self) -> None:
        self.promotion_requested = True
        self.accept()

    def _toggle_details(self, expanded: bool) -> None:
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.details.setVisible(expanded)

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(680, max(1, self._owner.width() - 48)), min(580, max(1, self._owner.height() - 80)))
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
QDialog#watchlistPromotionConfirmation {{ background:transparent; }}
QDialog#watchlistPromotionConfirmation QFrame#watchlistPromotionPanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#watchlistPromotionConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionTitle {{ font-size:20px;font-weight:700; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionMark {{ background:{soft};border-radius:9px; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionOutcome {{ font-size:16px;font-weight:600; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionIdentity {{ font-size:20px;font-weight:700; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionState,QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionFiles,QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionPreserved,QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionBackupHint {{ color:{p.text_secondary}; }}
QDialog#watchlistPromotionConfirmation QFrame#watchlistPromotionTarget {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#watchlistPromotionConfirmation QLabel#watchlistPromotionNotice {{ color:{warning};background:{soft};border:1px solid {border};border-radius:6px;padding:10px 12px;font-weight:600; }}
QDialog#watchlistPromotionConfirmation QScrollArea#watchlistPromotionScroll,QDialog#watchlistPromotionConfirmation QWidget#watchlistPromotionContent {{ background:{p.surface};border:none; }}
QDialog#watchlistPromotionConfirmation QTextEdit#watchlistPromotionDetails {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px;selection-background-color:{p.primary_selection}; }}
QDialog#watchlistPromotionConfirmation QToolButton#watchlistPromotionDetailsButton {{ background:transparent;color:{p.primary_fg};border:none;padding:0 4px;font-size:13px; }}
QDialog#watchlistPromotionConfirmation QToolButton#watchlistPromotionDetailsButton:focus {{ border:1px solid {p.primary};border-radius:4px; }}
QDialog#watchlistPromotionConfirmation QFrame#watchlistPromotionFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#watchlistPromotionConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#watchlistPromotionConfirmation QPushButton#watchlistPromotionClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#watchlistPromotionConfirmation QPushButton#watchlistPromotionNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#watchlistPromotionConfirmation QPushButton#watchlistPromotionNo:focus {{ border-color:{p.primary}; }}
QDialog#watchlistPromotionConfirmation QPushButton#watchlistPromotionYes {{ background:{p.surface};color:{warning};border:2px solid {border};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#watchlistPromotionConfirmation QPushButton#watchlistPromotionYes:hover {{ background:{soft}; }}
''')
