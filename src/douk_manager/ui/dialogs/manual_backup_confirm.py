"""C9 confirmation and cancellable, metadata-only footprint information."""

from __future__ import annotations

import os
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME


@dataclass(frozen=True)
class BackupEstimate:
    volume_bytes: int | None
    free_bytes: int | None
    issues: tuple[str, ...] = ()


def estimate_backup(volume: Path, destination: Path, cancelled: threading.Event) -> BackupEstimate | None:
    """Read file metadata only; incomplete totals are unknown, not zero."""
    free = None
    issues = []
    if cancelled.is_set():
        return None
    try:
        existing = Path(destination)
        while not existing.exists() and existing.parent != existing:
            existing = existing.parent
        free = shutil.disk_usage(existing).free
    except (OSError, ValueError):
        issues.append("无法读取备份盘可用空间。")
    total = 0
    try:
        if not Path(volume).is_dir():
            raise OSError("Volume unavailable")
        pending = [Path(volume)]
        while pending:
            if cancelled.is_set():
                return None
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if cancelled.is_set():
                        return None
                    path = Path(entry.path)
                    # Do not traverse links or report an incomplete total as complete.
                    if entry.is_symlink() or path.is_junction():
                        raise OSError("Linked path cannot be completely estimated")
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(path)
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
    except OSError:
        total = None
        issues.append("未能完整统计 Volume 大小。")
    if cancelled.is_set():
        return None
    return BackupEstimate(total, free, tuple(issues))


class _EstimateSignals(QObject):
    completed = Signal(object)


class _EstimateTask(QRunnable):
    def __init__(self, volume: Path, destination: Path, cancelled: threading.Event):
        super().__init__()
        self.volume = volume
        self.destination = destination
        self.cancelled = cancelled
        self.signals = _EstimateSignals()

    def run(self) -> None:
        try:
            result = estimate_backup(self.volume, self.destination, self.cancelled)
        except Exception:
            result = BackupEstimate(None, None, ("空间统计暂不可用。",))
        if result is not None and not self.cancelled.is_set():
            self.signals.completed.emit(result)


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


def _format_bytes(value: int | None) -> str:
    if value is None:
        return "未知"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            return f"{int(size)} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1000
    raise AssertionError("unreachable")


class ManualBackupConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, volume: Path, backup_root: Path):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("manualBackupConfirmation")
        self.setWindowTitle("完整备份 Volume")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.volume = Path(volume)
        self.backup_root = Path(backup_root)
        self.backup_requested = False
        self.estimate: BackupEstimate | None = None
        self._cancelled = threading.Event()
        self._estimate_started = False
        self._active = False
        self._worker = None
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("manualBackupShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("manualBackupPanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        self._mark = _label("", "manualBackupMark", panel)
        self._mark.setFixedSize(36, 36)
        self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._mark)
        title = _label("完整备份 Volume", "manualBackupTitle", panel)
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        header.addWidget(title, 1)
        close = QPushButton("×", panel)
        close.setObjectName("manualBackupClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消备份")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)
        self.body_scroll = QScrollArea(panel)
        self.body_scroll.setObjectName("manualBackupScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self.body_scroll)
        content.setObjectName("manualBackupContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        summary = QFrame(content)
        summary.setObjectName("manualBackupSummary")
        fields = QVBoxLayout(summary)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(6)
        fields.addWidget(_label("将创建 1 份 Volume 完整副本", "manualBackupOutcome", summary))
        fields.addWidget(_label("包含 Volume 内的全部文件，包括数据库、缓存和日志。", "manualBackupScope", summary))
        body.addWidget(summary)
        metrics = QFrame(content)
        metrics.setObjectName("manualBackupMetrics")
        metrics.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid = QGridLayout(metrics)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.size_label = _label("正在统计…", "manualBackupSize", metrics)
        self.free_label = _label("正在读取…", "manualBackupFree", metrics)
        self.size_label.setAccessibleName("预计新增占用空间")
        self.free_label.setAccessibleName("备份盘可用空间")
        for row,(text,value) in enumerate((("预计新增占用",self.size_label),("备份盘可用空间",self.free_label))):
            caption = _label(text, "manualBackupMetricLabel", metrics)
            caption.setWordWrap(False)
            caption.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            grid.addWidget(caption,row,0)
            grid.addWidget(value,row,1)
        body.addWidget(metrics)
        self.notice = _label("占用按文件大小合计估算；实际副本及磁盘开销可能不同，空间也可能变化。", "manualBackupNotice", content)
        body.addWidget(self.notice)
        body.addWidget(_label("本操作只新增副本，不改写当前账号、设置和数据库，也不删除旧手动备份。", "manualBackupPreserved", content))
        body.addWidget(_label("与 Startup 快照不同：Startup 保存 3 个 Volume 文件和 3 个观察数据文件；此处复制整个 Volume，不包含管理器 Data 中的观察名单等文件。", "manualBackupStartup", content))
        self.details_button = QToolButton(content)
        self.details_button.setObjectName("manualBackupDetailsToggle")
        self.details_button.setText("查看来源与保存位置")
        self.details_button.setCheckable(True)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        body.addWidget(self.details_button,0,Qt.AlignmentFlag.AlignLeft)
        self.details = QTextEdit(content)
        self.details.setObjectName("manualBackupDetails")
        self.details.setAccessibleName("完整备份来源与预计保存位置")
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.details.setFixedHeight(140)
        self.details.setPlainText(f"来源 Volume：\n{self.volume}\n\n预计备份分类目录：\n{self.backup_root}\n"
                                  "执行时创建时间戳子目录；确认前不会创建备份。成功后的实际路径见执行结果。\n\n"
                                  "本操作不替换当前数据，无需回滚；此处不设置手动备份的自动保留数量。")
        self.details.hide()
        self.details_button.toggled.connect(self._toggle_details)
        body.addWidget(self.details)
        body.addStretch(1)
        self.body_scroll.setWidget(content)
        root.addWidget(self.body_scroll,1)
        footer = QFrame(panel)
        footer.setObjectName("manualBackupFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24,18,24,20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消备份",footer)
        self.no_button.setObjectName("manualBackupNo")
        self.no_button.setFixedSize(100,40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.backup_button = QPushButton("备份 1 份 Volume",footer)
        self.backup_button.setObjectName("manualBackupYes")
        self.backup_button.setFixedSize(190,40)
        self.backup_button.setAutoDefault(False)
        self.backup_button.clicked.connect(self._request_backup)
        actions.addWidget(self.no_button)
        actions.addWidget(self.backup_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _toggle_details(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _request_backup(self) -> None:
        self.backup_requested = True
        self.accept()

    def _start_estimate(self) -> None:
        if self._estimate_started or not self._active or self._cancelled.is_set():
            return
        self._estimate_started = True
        self._worker = _EstimateTask(self.volume,self.backup_root,self._cancelled)
        self._worker.signals.completed.connect(self._show_estimate)
        QThreadPool.globalInstance().start(self._worker)

    @Slot(object)
    def _show_estimate(self, estimate: BackupEstimate) -> None:
        if not self._active or self._cancelled.is_set():
            return
        self.estimate = estimate
        self.size_label.setText(_format_bytes(estimate.volume_bytes))
        self.free_label.setText(_format_bytes(estimate.free_bytes))
        parts = list(estimate.issues)
        if estimate.volume_bytes is not None and estimate.free_bytes is not None and estimate.free_bytes < estimate.volume_bytes:
            parts.append("当前可用空间小于文件大小估算，备份可能失败。")
        parts.append("占用按文件大小合计估算；实际副本及磁盘开销可能不同，空间也可能变化。")
        self.notice.setText("\n".join(parts))

    def _fit_to_owner(self) -> None:
        self.setFixedSize(min(740,max(1,self._owner.width()-48)),min(620,max(1,self._owner.height()-80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center()-self.rect().center()))
        self._shade.setGeometry(self._owner.rect())

    def eventFilter(self, watched, event):
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize,QEvent.Type.Move):
            self._fit_to_owner()
        return super().eventFilter(watched,event)

    def showEvent(self,event) -> None:
        self._active = True
        self._fit_to_owner()
        self._shade.show()
        self._shade.raise_()
        super().showEvent(event)
        self.no_button.setFocus(Qt.FocusReason.OtherFocusReason)
        QTimer.singleShot(0,self._start_estimate)

    def hideEvent(self,event) -> None:
        self._active = False
        self._cancelled.set()
        self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self,*_args) -> None:
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        warning = "#F4C76B" if dark else p.warning_fg
        border = "#D9A441" if dark else "#C97B06"
        soft = "#342B1C" if dark else "#FFF7E6"
        self._mark.setPixmap(vector_icon("warning",color=warning,size=22).pixmap(22,22))
        self.setStyleSheet(f'''
QDialog#manualBackupConfirmation {{ background:transparent; }}
QDialog#manualBackupConfirmation QFrame#manualBackupPanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QDialog#manualBackupConfirmation QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#manualBackupConfirmation QLabel#manualBackupTitle {{ font-size:20px;font-weight:700; }}
QDialog#manualBackupConfirmation QLabel#manualBackupMark {{ background:{soft};border-radius:9px; }}
QDialog#manualBackupConfirmation QLabel#manualBackupOutcome,QDialog#manualBackupConfirmation QLabel#manualBackupSize,QDialog#manualBackupConfirmation QLabel#manualBackupFree {{ font-size:16px;font-weight:600; }}
QDialog#manualBackupConfirmation QLabel#manualBackupScope,QDialog#manualBackupConfirmation QLabel#manualBackupMetricLabel,QDialog#manualBackupConfirmation QLabel#manualBackupPreserved,QDialog#manualBackupConfirmation QLabel#manualBackupStartup {{ color:{p.text_secondary}; }}
QDialog#manualBackupConfirmation QFrame#manualBackupSummary,QDialog#manualBackupConfirmation QFrame#manualBackupMetrics {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QDialog#manualBackupConfirmation QLabel#manualBackupNotice {{ color:{warning};background:{soft};border:1px solid {border};border-radius:6px;padding:10px 12px; }}
QDialog#manualBackupConfirmation QScrollArea#manualBackupScroll,QDialog#manualBackupConfirmation QWidget#manualBackupContent {{ background:{p.surface};border:none; }}
QDialog#manualBackupConfirmation QToolButton#manualBackupDetailsToggle {{ border:none;color:{p.primary_fg};background:transparent;font-family:"Microsoft YaHei UI";font-size:13px;padding:2px 0; }}
QDialog#manualBackupConfirmation QTextEdit#manualBackupDetails {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_secondary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px;selection-background-color:{p.primary_selection}; }}
QDialog#manualBackupConfirmation QFrame#manualBackupFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QDialog#manualBackupConfirmation QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
QDialog#manualBackupConfirmation QPushButton#manualBackupClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#manualBackupConfirmation QPushButton#manualBackupNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
QDialog#manualBackupConfirmation QPushButton#manualBackupNo:focus {{ border-color:{p.primary}; }}
QDialog#manualBackupConfirmation QPushButton#manualBackupYes {{ background:{p.surface};color:{warning};border:2px solid {border};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#manualBackupConfirmation QPushButton#manualBackupYes:hover {{ background:{soft}; }}
''')
