"""C10 update confirmation; visibility preferences never authorize an update."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QScrollArea, QVBoxLayout, QWidget,
)

from douk_manager.config import EngineLayout
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME
from douk_manager.ui_state import EngineUpdateDetailsPreference
from .engine_comparison import add_heading, comparison_css, version_rows


def _text(value: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(value, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if name in {"filename", "outcome", "detailText", "path", "notice"}:
        # Long paths and hashes must wrap within the scroll area's viewport.
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class EngineUpdateConfirmDialog(QDialog):
    def __init__(self, parent, preview, paths, *, preference: EngineUpdateDetailsPreference):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("engineUpdateConfirmation")
        self.setWindowTitle("更新下载引擎")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.preference = preference
        self.update_requested = False
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("engineUpdateConfirmationShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("panel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 20)
        header.setSpacing(12)
        self._mark = add_heading(header, panel)
        close = QPushButton("×", panel)
        close.setObjectName("close")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭更新确认")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)

        self.scroll = QScrollArea(panel)
        self.scroll.setObjectName("scroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("content")
        self.scroll.setWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 16)
        body.setSpacing(12)
        package = QFrame(content)
        package.setObjectName("package")
        package_rows = QVBoxLayout(package)
        package_rows.setContentsMargins(16, 12, 16, 12)
        package_rows.setSpacing(6)
        package_rows.addWidget(_text(preview.archive.name, "filename", package))
        package_rows.addWidget(_text(
            f"更新包包含 {preview.file_count} 个文件 · 解压后 {preview.uncompressed_bytes / 1024 / 1024:.1f} MB",
            "muted", package,
        ))
        comparison = version_rows(body, content, preview)
        layout = getattr(preview, "layout", EngineLayout.LEGACY_INTERNAL)
        sibling = getattr(layout, "value", layout) == EngineLayout.SIBLING_VOLUME.value
        exe_name = str(getattr(preview, "exe_name", None) or "main.exe")
        entries = tuple(getattr(preview, "program_entries", ()) or ())
        if sibling:
            outcome_rows = [
                ("本次替换", f"{exe_name} 与同级程序文件"),
                ("替换范围", f"共 {len(entries)} 项：{'、'.join(entries)}"),
                ("保留数据", "同级 Volume 原地保留；主档、设置、数据库和 A 编号不变"),
            ]
        else:
            outcome_rows = [
                ("本次替换", "main.exe 与 _internal 程序文件"),
                ("保留数据", "主档、设置、数据库和 A 编号不变"),
            ]
        engine_exe = getattr(paths, "engine_exe", None)
        volume = getattr(paths, "volume", None)
        if engine_exe is not None:
            outcome_rows.append(("当前引擎", str(engine_exe)))
        if volume is not None:
            outcome_rows.append(("正式 Volume", str(volume)))
        outcome_rows.append(("备份保障", "先完整备份 Volume，旧引擎可回退"))

        outcomes = QGridLayout()
        outcomes.setHorizontalSpacing(18)
        outcomes.setVerticalSpacing(14)
        for row, (key, value) in enumerate(outcome_rows):
            caption = _text(key, "key", content)
            detail = _text(value, "outcome", content)
            if key in ("本次替换", "替换范围"):
                caption.setProperty("importance", "replace")
            if key == "本次替换":
                detail.setProperty("importance", "replace")
            if key == "保留数据":
                caption.setProperty("importance", "keep")
                detail.setProperty("importance", "keep")
            outcomes.addWidget(caption, row, 0)
            outcomes.addWidget(detail, row, 1)
        outcomes.setColumnStretch(1, 1)
        volume = (
            "包内 Volume 将丢弃，不会覆盖当前正式数据。"
            if preview.contains_packaged_volume
            else "更新包不包含 Volume，当前正式数据保留。"
        )
        self.toggle = QPushButton("查看详情", content)
        self.toggle.setObjectName("toggle")
        self.toggle.setCheckable(True)
        self.toggle.setAutoDefault(False)
        body.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.warning = _text(preference.warning, "notice", content)
        self.warning.setProperty("importance", "risk")
        self.warning.setVisible(bool(preference.warning))
        body.addWidget(self.warning)

        self.details = QFrame(content)
        self.details.setObjectName("details")
        rows = QVBoxLayout(self.details)
        rows.setContentsMargins(16, 14, 16, 14)
        rows.setSpacing(9)
        rows.addWidget(comparison)
        rows.addWidget(package)
        rows.addLayout(outcomes)
        notice = _text(volume, "notice", self.details)
        if not preview.contains_packaged_volume:
            notice.setProperty("importance", "keep")
        rows.addWidget(notice)
        rows.addWidget(_text("恢复入口：设置 → 历史引擎回退", "muted", self.details))
        rows.addWidget(_text("更新包校验", "section", self.details))
        fields = QGridLayout()
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(7)
        for row, (key, value) in enumerate((
            ("归档 SHA-256", preview.archive_sha256),
            ("包内根目录", preview.package_prefix),
            (f"{exe_name} 大小", f"{preview.main_exe_bytes / 1024 / 1024:.1f} MB"),
        )):
            fields.addWidget(_text(key, "caption", self.details), row, 0)
            fields.addWidget(_text(value, "detailText", self.details), row, 1)
        fields.setColumnMinimumWidth(0, 186)
        fields.setColumnStretch(1, 1)
        rows.addLayout(fields)
        rows.addWidget(_text("数据保护说明", "section", self.details))
        rows.addWidget(_text(
            (
                "settings_master.json、settings.json、DouK-Downloader.db 留在同级 Volume，不移动、不覆盖；"
                "A 编号与账号主档内容不变，更新前后校验 SHA-256 与数据库一致性。"
            )
            if sibling
            else (
                "settings_master.json、settings.json、DouK-Downloader.db 通过移动保留；"
                "A 编号与账号主档内容不变，更新前后校验 SHA-256 与数据库一致性。"
            ),
            "detailText", self.details,
        ))
        for title, path in (
            ("完整 Volume 备份 · 保留最近 2 份", paths.backups / "BeforeEngineUpdate"),
            ("旧引擎回退点 · 与数据备份分开保留", paths.updates / "EngineRollback"),
        ):
            rows.addWidget(_text(title, "section", self.details))
            rows.addWidget(_text(str(path.resolve()), "path", self.details))
        rows.addWidget(_text(
            "以上为预计目录，实际备份与回退路径将在执行后给出。", "caption", self.details,
        ))
        body.addWidget(self.details)
        body.addStretch(1)
        root.addWidget(self.scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("footer")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("不更新", footer)
        self.no_button.setObjectName("no")
        self.no_button.setFixedSize(110, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.yes_button = QPushButton("更新引擎", footer)
        self.yes_button.setObjectName("yes")
        self.yes_button.setFixedSize(153, 40)
        self.yes_button.setAutoDefault(False)
        self.yes_button.clicked.connect(self._request_update)
        actions.addWidget(self.no_button)
        actions.addWidget(self.yes_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self.toggle.setChecked(preference.expanded)
        self._display_details(preference.expanded)
        self.toggle.toggled.connect(self._change_details)

    def _request_update(self) -> None:
        self.update_requested = True
        self.accept()

    def _change_details(self, expanded: bool) -> None:
        self.preference.set_expanded(expanded)
        self.warning.setText(self.preference.warning)
        self.warning.setVisible(bool(self.preference.warning))
        self._display_details(expanded)

    def _display_details(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.toggle.setText("收起详情" if expanded else "核对完整摘要、替换范围与路径  ﹀")
        self.toggle.setAccessibleName("收起校验信息和完整备份路径" if expanded else "展开校验信息和完整备份路径")
        self._fit_to_owner()

    def _fit_to_owner(self) -> None:
        width = min(1076, max(1, self._owner.width() - 48))
        requested_height = 852 if self.toggle.isChecked() else 642
        height = min(requested_height, max(1, self._owner.height() - 80))
        self.setFixedSize(width, height)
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
        fg = "#E5AD65" if dark else "#8A5A00"
        soft = "#2F281D" if dark else "#FFF6E6"
        self.setStyleSheet(f'''
QDialog#engineUpdateConfirmation {{ background:transparent; }}
QFrame#panel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
QFrame#panel QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:transparent;border:none; }}
QFrame#panel QLabel#title {{ font-size:20px;font-weight:700; }}
QFrame#panel QLabel#filename {{ font-size:15px;font-weight:600; }}
QFrame#panel QLabel#outcome {{ font-size:14px;font-weight:600; }}
QFrame#panel QLabel#key,QFrame#panel QLabel#muted {{ color:{p.text_secondary};font-size:13px; }}
QFrame#panel QLabel#caption {{ color:{p.text_muted};font-size:12px; }}
QFrame#panel QLabel#detailText {{ color:{p.text_secondary};font-size:12px; }}
QFrame#panel QLabel#section {{ font-size:13px;font-weight:600; }}
QFrame#panel QLabel#mark {{ background:{soft};border-radius:9px; }}
QFrame#package {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QFrame#panel QLabel#notice {{ background:{soft};color:{fg};padding:8px 10px;border-radius:6px;font-size:12px; }}
QFrame#details {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
QFrame#panel QLabel#path {{ color:{p.text_secondary};background:{p.surface};border:1px solid {p.border};border-radius:6px;padding:8px 10px;font-size:12px; }}
QScrollArea#scroll,QWidget#content {{ border:none;background:{p.surface}; }}
QFrame#footer {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
QFrame#panel QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0;min-height:0; }}
QFrame#panel QPushButton#close {{ background:transparent;border:none;color:{p.text_muted};font-size:22px; }}
QFrame#panel QPushButton#toggle {{ background:transparent;border:none;color:{p.primary_fg};min-height:28px;max-height:28px;text-align:left; }}
QFrame#panel QPushButton#no {{ background:{p.surface};color:{p.text_primary};min-height:36px;max-height:36px;border:2px solid {p.border_strong}; }}
QFrame#panel QPushButton#no:focus {{ border-color:{p.primary}; }}
QFrame#panel QPushButton#yes {{ background:#AD6400;color:#FFFFFF;min-height:38px;max-height:38px;border:1px solid #AD6400;font-weight:600; }}
''' + comparison_css(dark))
