"""C11/C12 present one captured rollback preview; they perform no IO."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from douk_manager.config import EngineLayout
from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME
from .engine_comparison import add_heading, comparison_css, version_rows


def _label(text, name, parent):
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


class EngineRollbackConfirmDialog(QDialog):
    def __init__(self, parent, preview, paths, *, unverified=False):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.preview = preview
        self.unverified = unverified
        self.rollback_requested = False
        self.setObjectName("engineRollbackUnverifiedConfirmation" if unverified else "engineRollbackConfirmation")
        title_text = "确认回退（无清单 · 不建议）" if unverified else "确认回退下载引擎"
        self.setWindowTitle(title_text)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self._owner = parent.window()
        self._theme = getattr(parent, "_modern_theme", None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName("rollbackShade")
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet("background:rgba(8,19,33,95);border:none;")
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("rollbackPanel")
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(24, 20, 24, 18)
        header.setSpacing(12)
        if unverified:
            self._mark = _label("", "rollbackMark", panel)
            self._mark.setFixedSize(36, 36)
            self._mark.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            header.addWidget(self._mark)
            title = _label(title_text, "rollbackTitle", panel)
            title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            header.addWidget(title, 1)
        else:
            self._mark = add_heading(header, panel, rollback=True)
        close = QPushButton("×", panel)
        close.setObjectName("rollbackClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭确认并取消回退")
        close.clicked.connect(self.reject)
        header.addWidget(close)
        root.addLayout(header)
        self.body_scroll = QScrollArea(panel)
        self.body_scroll.setObjectName("rollbackScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self.body_scroll)
        content.setObjectName("rollbackContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        self.details_button = None
        self.details = None
        item = preview.point
        exe_name = str(getattr(item, "exe_name", None) or "main.exe")
        layout = getattr(item, "layout", EngineLayout.LEGACY_INTERNAL)
        sibling = getattr(layout, "value", layout) == EngineLayout.SIBLING_VOLUME.value
        if unverified:
            warning_card = QFrame(content)
            warning_card.setObjectName("rollbackUnverifiedWarning")
            warning_fields = QVBoxLayout(warning_card)
            warning_fields.setContentsMargins(16, 14, 16, 14)
            warning_fields.setSpacing(8)
            warning_fields.addWidget(_label("不建议回退", "rollbackWarningHeading", warning_card))
            warning_fields.addWidget(_label("该回退点缺少安装清单，无法核对与已安装版本的一致性。", "rollbackWarningReason", warning_card))
            body.addWidget(warning_card)
            if sibling:
                self._card(body, content, "程序预检结果", f"已确认 {exe_name} 存在、同级程序项不含 Volume。")
            else:
                self._card(body, content, "程序预检结果", "已确认 main.exe、_internal 存在且 _internal 内不含 Volume。")
            body.addWidget(_label("回退记录将保存本次实际读取的哈希、大小与来源目录。", "rollbackMuted", content))
            body.addWidget(_label("仍然回退？（不建议）", "rollbackOutcome", content))
        else:
            installation = item.installed_at.isoformat(sep=" ") if item.installed_at else item.stamp
            comparison = version_rows(body, content, preview, rollback=True)
            self.explanation = QFrame(content)
            explanation = QVBoxLayout(self.explanation)
            explanation.setContentsMargins(0, 0, 0, 0)
            explanation.setSpacing(10)
            explanation.addWidget(comparison)
            if not item.main_exe_sha256:
                explanation.addWidget(_label("无清单，未核对目标主程序摘要。", "rollbackRisk", self.explanation))
            self._card(explanation, self.explanation, "将应用 1 个回退点，替换引擎程序",
                       f"换下时间 / 目录标记：{installation}\n当时更新包来源：{item.archive_name or '无记录'}")
            explanation.addWidget(_label("正式 Volume 不会被替换，也不会回到旧状态。", "rollbackNotice", content))
            if sibling:
                replace = tuple(getattr(preview, "replace_entries", ()) or ())
                restore = tuple(getattr(preview, "restore_entries", ()) or ())
                self._card(explanation, self.explanation, "替换范围 · 仅程序文件",
                           f"换下 {len(replace)} 项：{'、'.join(replace) or '无'}\n恢复 {len(restore)} 项：{'、'.join(restore) or '无'}", replacing=True)
            else:
                self._card(explanation, self.explanation, "替换范围 · 仅程序文件", "main.exe 与 _internal；正式 Volume 不参与替换。", replacing=True)
            actual = []
            engine_exe = getattr(paths, "engine_exe", None)
            if engine_exe is not None:
                actual.append(f"当前引擎：{engine_exe}")
            actual.append(f"正式 Volume：{preview.volume_path}")
            self._card(explanation, self.explanation, "实际路径", "\n".join(actual))
            self._card(explanation, self.explanation, "数据快照不随回退恢复",
                       "回退只替换程序文件，不写回任何数据备份；恢复数据须另行单独确认，不在本回退内进行。")
            self._card(explanation, self.explanation, "数据备份 · 完整 Volume", "回退前创建完整备份；BeforeEngineRollback 类别保留最近 2 份。")
            self._card(explanation, self.explanation, "引擎历史 · 被换下的程序", "保存在 EngineSuperseded，不受上述两份数据备份轮换规则影响。")
            self.details_button = QToolButton(content)
            self.details_button.setObjectName("rollbackDetailsToggle")
            self.details_button.setText("核对完整摘要、替换范围与路径")
            self.details_button.setCheckable(True)
            self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.details_button.setArrowType(Qt.ArrowType.RightArrow)
            body.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)
            self.details = QTextEdit(content)
            self.details.setObjectName("rollbackDetails")
            self.details.setAccessibleName("完整版本哈希、回退来源及两类独立保存路径")
            self.details.setReadOnly(True)
            self.details.setAcceptRichText(False)
            self.details.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
            self.details.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
            self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.details.setFixedHeight(168)
            self.details.setPlainText(
                f"当时更新包 SHA-256：{item.archive_sha256 or '无记录'}\n\n"
                f"所选回退点：\n{item.directory}\n\n"
                f"目标 {exe_name} SHA-256：\n{item.main_exe_sha256 or '无清单，未核对'}\n\n"
                f"当前 {exe_name} SHA-256：\n{preview.current_main_sha256}\n\n"
                + (f"当前引擎：\n{engine_exe}\n" if engine_exe is not None else "")
                + f"正式 Volume：\n{preview.volume_path}\n\n"
                + f"预计数据备份分类目录（保留最近 2 份）：\n{paths.backups / 'BeforeEngineRollback'}\n\n"
                f"预计被换下引擎的保存目录（与数据备份独立）：\n{paths.updates / 'EngineSuperseded'}\n\n"
                "执行时创建时间戳子目录；本确认框不会提前创建备份。实际路径见成功回执。\n\n"
                "正式 Volume 保持当前状态，不留在成功后的引擎历史目录中。历史程序可在设置 → 历史引擎回退中选择并预检；"
                "后续选作回退来源时，其程序文件会被移出原历史点。\n\n"
                "回退失败时沿用原自动恢复流程，以实际执行结果为准。"
            )
            self.details.hide()
            self.details_button.toggled.connect(self._toggle_details)
            body.addWidget(self.explanation)
            body.addWidget(self.details)
            self.explanation.hide()
        body.addStretch(1)
        self.body_scroll.setWidget(content)
        root.addWidget(self.body_scroll, 1)
        footer = QFrame(panel)
        footer.setObjectName("rollbackFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(24, 18, 24, 20)
        actions.setSpacing(12)
        actions.addStretch(1)
        self.no_button = QPushButton("取消回退", footer)
        self.no_button.setObjectName("rollbackNo")
        self.no_button.setFixedSize(110, 40)
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.clicked.connect(self.reject)
        self.rollback_button = QPushButton("仍应用 1 个回退点（不建议）" if unverified else "应用 1 个回退点", footer)
        self.rollback_button.setObjectName("rollbackYes")
        self.rollback_button.setFixedSize(270 if unverified else 153, 40)
        self.rollback_button.setAutoDefault(False)
        self.rollback_button.clicked.connect(self._request_rollback)
        actions.addWidget(self.no_button)
        actions.addWidget(self.rollback_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _card(self, body, parent, title, text, *, replacing=False):
        card = QFrame(parent)
        card.setObjectName("rollbackCard")
        fields = QVBoxLayout(card)
        fields.setContentsMargins(16, 12, 16, 12)
        fields.setSpacing(6)
        heading = _label(title, "rollbackOutcome", card)
        if replacing:
            heading.setProperty("importance", "replace")
        fields.addWidget(heading)
        fields.addWidget(_label(text, "rollbackMuted", card))
        body.addWidget(card)

    def _toggle_details(self, expanded):
        self.details.setVisible(expanded)
        self.explanation.setVisible(expanded)
        self._fit_to_owner()
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _request_rollback(self):
        self.rollback_requested = True
        self.accept()

    def _fit_to_owner(self):
        self.setFixedSize(min(740 if self.unverified else 1076, max(1, self._owner.width()-48)), min(440 if self.unverified else (852 if self.details_button.isChecked() else 642), max(1, self._owner.height()-80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center()-self.rect().center()))
        self._shade.setGeometry(self._owner.rect())

    def eventFilter(self, watched, event):
        if watched is self._owner and self.isVisible() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit_to_owner()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        self._fit_to_owner()
        self._shade.show()
        self._shade.raise_()
        super().showEvent(event)
        self.no_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event):
        self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args):
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        warning = "#F4C76B" if dark else p.warning_fg
        border = "#D9A441" if dark else "#C97B06"
        soft = "#342B1C" if dark else "#FFF7E6"
        if self.unverified:
            self._mark.setPixmap(vector_icon("warning", color=warning, size=22).pixmap(22,22))
        r = "QDialog#"+self.objectName()
        self.setStyleSheet(f'''
{r} {{ background:transparent; }}
{r} QFrame#rollbackPanel {{ background:{p.surface};border:1px solid {p.border_strong};border-radius:16px; }}
{r} QLabel {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};border:none;background:transparent; }}
{r} QLabel#rollbackTitle {{ font-size:20px;font-weight:700; }}
{r} QLabel#rollbackMark {{ background:{soft};border-radius:9px; }}
{r} QLabel#rollbackOutcome {{ font-size:16px;font-weight:600; }}
{r} QLabel#rollbackMuted {{ color:{p.text_secondary}; }}
{r} QFrame#rollbackCard {{ background:{p.surface_alt};border:1px solid {p.border};border-radius:10px; }}
{r} QLabel#rollbackNotice {{ color:{warning};background:{soft};border:1px solid {border};border-radius:6px;padding:10px 12px; }}
{r} QScrollArea#rollbackScroll,{r} QWidget#rollbackContent {{ background:{p.surface};border:none; }}
{r} QToolButton#rollbackDetailsToggle {{ border:none;color:{p.primary_fg};background:transparent;font-family:"Microsoft YaHei UI";font-size:13px;padding:2px 0; }}
{r} QTextEdit#rollbackDetails {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_secondary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px;padding:6px;selection-background-color:{p.primary_selection}; }}
{r} QFrame#rollbackFooter {{ background:{p.surface};border-top:1px solid {p.border};border-bottom-left-radius:16px;border-bottom-right-radius:16px; }}
{r} QPushButton {{ font-family:"Microsoft YaHei UI";font-size:13px;border-radius:8px;padding:0 12px;min-height:0; }}
{r} QPushButton#rollbackClose {{ background:transparent;border:none;color:{p.text_muted};font-size:22px;padding:0; }}
{r} QPushButton#rollbackNo {{ background:{p.surface};color:{p.text_primary};border:2px solid {p.border_strong};min-height:36px;max-height:36px; }}
{r} QPushButton#rollbackNo:focus {{ border-color:{p.primary}; }}
{r} QPushButton#rollbackYes {{ background:{p.surface};color:{warning};border:2px solid {border};min-height:36px;max-height:36px;font-weight:600; }}
{r} QPushButton#rollbackYes:hover {{ background:{soft}; }}
''' + (f'''
{r} QFrame#rollbackUnverifiedWarning {{ background:{soft};border:2px solid {border};border-radius:10px; }}
{r} QLabel#rollbackWarningHeading {{ font-size:20px;font-weight:700;color:{warning}; }}
{r} QLabel#rollbackWarningReason {{ font-size:14px;font-weight:600;color:{warning}; }}
''' if self.unverified else comparison_css(dark)))
