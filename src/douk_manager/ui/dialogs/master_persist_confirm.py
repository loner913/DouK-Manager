"""C14 presents one immutable master preview; it never writes or backs up data."""
from __future__ import annotations

import json
import math
import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QTextDocument, QTextOption
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from douk_manager.core.selector import compact_numbers
from douk_manager.core.settings_tasks import MasterEarliestPreview
from douk_manager.ui.icons import vector_icon
from douk_manager.ui.theme.tokens import LIGHT_THEME
from douk_manager.ui.theme.theme_manager import ThemeMode


class ContentSizedLabel(QLabel):
    """Feature-local wrapped text with a real content-height floor."""

    def __init__(self, text, parent=None, *, height_owner=None):
        super().__init__(str(text), parent)
        self._content_owner = weakref.ref(height_owner) if height_owner is not None else None
        self._syncing_content = False
        self._height_measurement = None
        if height_owner is not None:
            height_owner.installEventFilter(self)
        self.setWordWrap(True)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        policy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(0)

    def heightForWidth(self, width):
        # QLabel's native result can include the previous minimum height. Measure
        # text independently so a shorter value can release that old floor.
        margins = self.contentsMargins()
        inset = 2 * self.margin()
        text_width = max(1, width - margins.left() - margins.right() - inset)
        text = self.text()
        key = (text_width, text, self.font(), self.logicalDpiX(), self.logicalDpiY(),
               self.devicePixelRatioF())
        # Cache just the last text measurement. Margins and owner constraints
        # still need to be read on every layout request.
        cached = getattr(self, '_height_measurement', None)
        if cached is None or cached[0] != key:
            cached = (key, self._measure_wrapped_height(text, text_width))
            self._height_measurement = cached
        return cached[1] + margins.top() + margins.bottom() + inset

    def _measure_wrapped_height(self, text, text_width):
        metrics = self.fontMetrics()
        text_height = metrics.boundingRect(
            QRect(0, 0, text_width, 16777215), Qt.TextFlag.TextWordWrap, text
        ).height()
        return max(metrics.lineSpacing(), text_height)

    def sync_content_geometry(self):
        if getattr(self, '_syncing_content', False) or self.width() <= 0:
            return
        self._syncing_content = True
        try:
            height = max(self.fontMetrics().lineSpacing(), self.heightForWidth(self.width()))
            if self.minimumHeight() != height:
                self.setMinimumHeight(height)
                self.updateGeometry()
            if self.maximumHeight() != height:
                self.setMaximumHeight(height)
                self.updateGeometry()
            reference = getattr(self, '_content_owner', None)
            owner = reference() if reference is not None else None
            if owner is not None and isValid(owner) and owner.layout() is not None:
                owner_layout = owner.layout()
                minimum = owner_layout.totalMinimumSize().height()
                if owner_layout.hasHeightForWidth():
                    minimum = max(minimum, owner_layout.totalHeightForWidth(owner.width()))
                if owner.minimumHeight() != minimum:
                    owner.setMinimumHeight(minimum)
                    owner.updateGeometry()
                card = owner.parentWidget()
                # The page's canvas sync owns the height once it fixes the card's
                # bounds. Replacing just its minimum queues another layout request.
                if (card is not None and isValid(card) and card.property('legacySectionCard')
                        and card.minimumHeight() != card.maximumHeight()
                        and card.layout() is not None):
                    card_layout = card.layout()
                    card_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
                    height = card_layout.minimumSize().height()
                    if card_layout.hasHeightForWidth():
                        height = max(height, card_layout.totalHeightForWidth(card.width()))
                    if card.minimumHeight() != height:
                        card.setMinimumHeight(height)
                        card.updateGeometry()
        finally:
            self._syncing_content = False

    def setText(self, text):
        super().setText(text)
        if self.isVisible():
            self.sync_content_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_content_geometry()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_content_geometry()

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange,
                            QEvent.Type.ApplicationFontChange):
            self._height_measurement = None
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and self.isVisible():
            self.sync_content_geometry()

    def eventFilter(self, watched, event):
        reference = getattr(self, '_content_owner', None)
        owner = reference() if reference is not None else None
        if watched is owner and event.type() is QEvent.Type.LayoutRequest:
            self.sync_content_geometry()
        return super().eventFilter(watched, event)


class WrappedExpression(QTextEdit):
    """Read-only, selectable expression that wraps even without word spaces."""

    def __init__(self, text, parent):
        super().__init__(parent)
        self.setObjectName('masterPersistExpression')
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)
        self.setAccessibleName('账号表达式')
        self._measure_document = QTextDocument(self)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(0)

    def heightForWidth(self, width):
        document = getattr(self, '_measure_document', None)
        if document is None:
            return self.fontMetrics().lineSpacing()
        document.setDefaultFont(self.font())
        document.setDefaultTextOption(self.document().defaultTextOption())
        document.setDocumentMargin(0)
        document.setPlainText(self.toPlainText())
        document.setTextWidth(max(1, width - 2 * self.frameWidth()))
        return math.ceil(document.size().height()) + 2 * self.frameWidth()

    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().lineSpacing())

    def sizeHint(self):
        return QSize(400, self.heightForWidth(max(1, self.width())))

    def _sync_height(self):
        height = self.heightForWidth(self.width())
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_height()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_height()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and self.isVisible():
            self._sync_height()


def _text(text, name, parent):
    widget = ContentSizedLabel(str(text), parent)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setMinimumWidth(0)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def _value(value):
    if value == '':
        return '空字符串'
    if value is None:
        return '未设置'
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def format_before_after(preview: MasterEarliestPreview) -> str:
    if not preview.change:
        return '保持各账号当前值（不写入）'
    if not preview.changed_numbers:
        return f'当前均为{_value(preview.after_value)}（无需写入）'
    if len(preview.before_values) > 3:
        before = f'原值各异（共{len(preview.before_values)}种）'
    elif len(preview.before_values) == 1:
        before = str(_value(preview.before_values[0][0]))
    else:
        before = ' · '.join(f'{_value(value)}（{count}个）' for value, count in preview.before_values)
    return f'{before} → {_value(preview.after_value)}'


class _NumberGroup(QWidget):
    def __init__(self, title, numbers, parent, *, warning=False):
        super().__init__(parent)
        self.numbers = numbers
        self.full_text = compact_numbers(numbers)
        self.setProperty('masterNumberWarning', warning)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        row = QGridLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(12)
        row.setColumnMinimumWidth(0, 138)
        row.setColumnMinimumWidth(2, 60)
        row.setColumnStretch(1, 1)
        label = _text(title, 'masterGroupName', self)
        label.setFixedWidth(138)
        row.addWidget(label, 0, 0)
        summary = self.full_text or '无'
        long = len(self.full_text) > 60
        if long:
            summary = ','.join(self.full_text.split(',')[:3]) + f' … 共{len(numbers)}个'
        self.summary = _text(summary, 'masterNumbers', self)
        row.addWidget(self.summary, 0, 1)
        count = _text(f'{len(numbers)}个', 'masterGroupCount', self)
        count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        count.setFixedWidth(60)
        row.addWidget(count, 0, 2)
        layout.addLayout(row)
        self.toggle = QToolButton(self)
        self.toggle.setText('查看完整清单')
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details = QTextEdit(self)
        self.details.setObjectName('masterFullNumbers')
        self.details.setReadOnly(True)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.details.setPlainText(self.full_text)
        self.details.setAccessibleName(f'{title}完整账号清单')
        self.details.setMinimumWidth(0)
        self.details.setFixedHeight(140)
        self.details.hide()
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.details)
        self.toggle.setVisible(long)
        self.toggle.toggled.connect(self._toggle)

    def _toggle(self, expanded):
        self.details.setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)


class MasterPersistConfirmDialog(QDialog):
    open_backup_requested = Signal()

    def __init__(self, parent: QWidget, preview: MasterEarliestPreview, backup_root: Path):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName('masterPersistConfirmDialog')
        self.setWindowTitle('写入主档 earliest')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.preview = preview
        self.write_requested = False
        self._owner = parent.window()
        self._theme = getattr(self._owner, '_modern_theme', None)
        self._shade = QFrame(self._owner)
        self._shade.setObjectName('masterPersistShade')
        self._shade.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._shade.setStyleSheet('background:rgba(8,19,33,95);border:none;')
        self._shade.hide()
        self.destroyed.connect(self._shade.deleteLater)
        self._owner.installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName('masterPersistPanel')
        outer.addWidget(panel)
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        title = QHBoxLayout()
        title.setContentsMargins(20, 16, 20, 16)
        self.mark = QLabel(panel)
        self.mark.setFixedSize(22, 22)
        title.addWidget(self.mark)
        title.addWidget(_text('写入主档 earliest', 'masterPersistTitle', panel), 1)
        close = QPushButton('×', panel)
        close.setObjectName('masterPersistClose')
        close.setAccessibleName('关闭，不写入')
        close.setFixedSize(32, 32)
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        title.addWidget(close)
        root.addLayout(title)
        self.body_scroll = QScrollArea(panel)
        self.body_scroll.setObjectName('masterPersistScroll')
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName('masterPersistContent')
        body = QVBoxLayout(content)
        body.setContentsMargins(22, 0, 22, 18)
        body.setSpacing(14)
        self.outcome = _text(
            f'将写入 {len(preview.changed_numbers)} 个 · 已是最新 {len(preview.unchanged_numbers)} 个 · 命中合计 {len(preview.requested_numbers)} 个',
            'masterPersistOutcome', content,
        )
        body.addWidget(self.outcome)
        body.addWidget(_text('earliest：' + format_before_after(preview), 'masterBeforeAfter', content))
        body.addWidget(WrappedExpression('账号表达式：' + preview.expression, content))
        self.groups = {}
        for axis_title, entries in (
            ('按状态', (('enabled', '启用中', preview.enabled_numbers, False),
                        ('disabled', '已停用', preview.disabled_numbers, True))),
            ('按 URL', (('valid', '有 URL', preview.valid_url_numbers, False),
                         ('blank', '空 URL', preview.blank_url_numbers, True))),
        ):
            body.addWidget(_text(f'{axis_title}（合计{len(preview.changed_numbers)}个）', 'masterAxisTitle', content))
            for key, label, numbers, warning in entries:
                group = _NumberGroup(label, numbers, content, warning=warning)
                self.groups[key] = group
                body.addWidget(group)
        same = _NumberGroup('已是最新（不写入）', preview.unchanged_numbers, content)
        self.groups['unchanged'] = same
        body.addWidget(same)
        body.addWidget(_text(
            'enable 与 url 一律不改\n'
            f'A 编号与数组位置不变，主档数组长度不变（{preview.master_total} → {preview.master_total}）\n'
            '不新建任务模板，不写 settings.json', 'masterPersistInvariant', content))
        body.addWidget(_text('备份与回滚', 'masterAxisTitle', content))
        body.addWidget(_text(f'预计备份位置：{backup_root / "BeforeChange"}\n'
            '确认后生成时间戳目录；真实路径与前后SHA见完成回执。'
            '写后校验失败时尝试恢复主档，并报告实际恢复结果。', 'masterPersistMuted', content))
        self.backup_button = QPushButton('打开备份目录', content)
        self.backup_button.setObjectName('masterPersistBackup')
        self.backup_button.setAutoDefault(False)
        self.backup_button.setFixedHeight(32)
        self.backup_button.clicked.connect(lambda _checked=False: self.open_backup_requested.emit())
        body.addWidget(self.backup_button, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(_text('只改主档。当前生效的 settings.json 不变，需重新激活模板才会生效。',
            'masterPersistScope', content))
        body.addStretch(1)
        self.body_scroll.setWidget(content)
        root.addWidget(self.body_scroll, 1)
        footer = QFrame(panel)
        footer.setObjectName('masterPersistFooter')
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(20, 16, 20, 18)
        actions.setSpacing(12)
        actions.addWidget(_text('默认焦点在“不写入”', 'masterPersistMuted', footer), 1)
        self.no_button = QPushButton('不写入', footer)
        self.no_button.setObjectName('masterPersistNo')
        self.no_button.setAutoDefault(False)
        self.no_button.setDefault(True)
        self.no_button.setFixedSize(100, 40)
        self.no_button.clicked.connect(self.reject)
        self.write_button = QPushButton(f'写入主档（改 {len(preview.changed_numbers)} 个账号）', footer)
        self.write_button.setObjectName('masterPersistYes')
        self.write_button.setAutoDefault(False)
        self.write_button.setFixedHeight(40)
        self.write_button.setEnabled(preview.change and bool(preview.changed_numbers))
        self.write_button.clicked.connect(self._request_write)
        actions.addWidget(self.no_button)
        actions.addWidget(self.write_button)
        root.addWidget(footer)
        self._apply_theme()
        if self._theme is not None:
            self._theme.theme_changed.connect(self._apply_theme)
        self._fit_to_owner()

    def _request_write(self):
        if self.write_button.isEnabled():
            self.write_requested = True
            self.accept()

    def _fit_to_owner(self):
        if not isValid(self._owner) or not isValid(self._shade):
            return
        self.setFixedSize(min(860, max(1, self._owner.width() - 48)), min(980, max(1, self._owner.height() - 80)))
        self.move(self._owner.mapToGlobal(self._owner.rect().center() - self.rect().center()))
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
        if isValid(self._shade):
            self._shade.hide()
        super().hideEvent(event)

    def _apply_theme(self, *_args):
        p = self._theme.palette if self._theme is not None else LIGHT_THEME
        dark = self._theme is not None and self._theme.mode is ThemeMode.DARK
        warning = '#F4C76B' if dark else p.warning_fg
        self.mark.setPixmap(vector_icon('warning', color=warning, size=22).pixmap(22, 22))
        self.setStyleSheet(f'''
QDialog#masterPersistConfirmDialog {{ background:transparent; }}
QDialog#masterPersistConfirmDialog QFrame#masterPersistPanel {{ background:{p.surface};border:1px solid {warning};border-radius:12px; }}
QDialog#masterPersistConfirmDialog QLabel {{ font-family:"Microsoft YaHei UI";font-size:14px;color:{p.text_primary};border:none;background:transparent; }}
QDialog#masterPersistConfirmDialog QLabel#masterPersistTitle,QDialog#masterPersistConfirmDialog QLabel#masterPersistOutcome {{ font-size:16px;font-weight:700; }}
QDialog#masterPersistConfirmDialog QLabel#masterAxisTitle {{ font-size:13px;font-weight:700;color:{p.text_secondary}; }}
QDialog#masterPersistConfirmDialog QLabel#masterPersistMuted,QDialog#masterPersistConfirmDialog QLabel#masterPersistInvariant {{ font-size:13px;color:{p.text_secondary}; }}
QDialog#masterPersistConfirmDialog QWidget[masterNumberWarning="true"] QLabel {{ color:{warning}; }}
QDialog#masterPersistConfirmDialog QScrollArea,QDialog#masterPersistConfirmDialog QWidget#masterPersistContent {{ background:{p.surface};border:none; }}
QDialog#masterPersistConfirmDialog QLabel#masterPersistScope {{ background:{p.surface_alt};color:{p.text_secondary};border:1px solid {p.border};border-radius:8px;padding:12px;font-size:13px; }}
QDialog#masterPersistConfirmDialog QTextEdit {{ font-family:"Microsoft YaHei UI";font-size:13px;color:{p.text_primary};background:{p.surface_alt};border:1px solid {p.border};border-radius:6px; }}
QDialog#masterPersistConfirmDialog QTextEdit#masterPersistExpression {{ color:{p.text_secondary};background:transparent;border:none;border-radius:0;padding:0; }}
QDialog#masterPersistConfirmDialog QToolButton {{ color:{p.primary_fg};background:transparent;border:none;font-size:13px; }}
QDialog#masterPersistConfirmDialog QFrame#masterPersistFooter {{ border-top:1px solid {p.border}; }}
QDialog#masterPersistConfirmDialog QPushButton {{ background:{p.surface_alt};color:{p.text_primary};border:1px solid {p.border_strong};border-radius:8px;font-family:"Microsoft YaHei UI";font-size:13px;padding:0 12px;min-height:0; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistClose {{ border:none;background:transparent;color:{p.text_muted};font-size:22px;padding:0; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistNo {{ border-width:2px;min-height:36px;max-height:36px; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistYes {{ color:{warning};border:2px solid {warning};min-height:36px;max-height:36px;font-weight:600; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistBackup {{ min-height:30px;max-height:30px; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistBackup:focus {{ border-width:1px;border-color:{p.primary}; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistYes:hover {{ border-width:2px; }}
QDialog#masterPersistConfirmDialog QPushButton#masterPersistYes:disabled {{ color:{p.text_muted};border-color:{p.border}; }}
QDialog#masterPersistConfirmDialog QPushButton:focus {{ border:2px solid {p.primary}; }}
''')
        # Local QSS changes QWidget's minimums; restore the declared outer sizes last.
        self.no_button.setFixedSize(100, 40)
        self.write_button.setFixedHeight(40)
        self.backup_button.setFixedHeight(32)
        for group in self.groups.values():
            group.details.setFixedHeight(140)
        for label in self.findChildren(ContentSizedLabel):
            if label.isVisible():
                label.sync_content_geometry()
