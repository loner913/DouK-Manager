"""Bounded search navigation, with UI-only log destination preference."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core.search_index import SearchIndex, SearchMatch
from ...ui_state import SearchLogPreference
from ..icons import vector_icon
from ..widgets.search_result_delegate import SearchResultDelegate, search_palette_colors, search_presentation_px
from ..theme.tokens import LIGHT_THEME, ThemePalette


class _DestinationCheckBox(QCheckBox):
    """Keep native checkbox semantics with the approved indicator/text column."""

    def __init__(self, parent=None):
        super().__init__("在统一日志定位页精确定位", parent)
        self.scale = 1.0
        self.indicator_size = 15
        self.colors = search_palette_colors(LIGHT_THEME)
        self.caption = QLabel(
            "首次默认勾选；同一配置重启恢复上次选择。取消勾选只到原页面入口，旧页可能自动读取日志。", self
        )
        self.caption.setObjectName("commandPalettePreferenceHelp")
        self.caption.setWordWrap(True)
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _px(self, value):
        return max(1, round(value * self.scale))

    def _title_height(self):
        return max(self._px(17), self.fontMetrics().height())

    def _indicator_rect(self):
        return QRectF(1, (self._title_height() - self.indicator_size) / 2,
                      self.indicator_size, self.indicator_size)

    def hasHeightForWidth(self):  # noqa: N802 - Qt API
        return True

    def heightForWidth(self, width):  # noqa: N802 - Qt API
        caption_width = max(1, width - self._px(28))
        caption_height = max(self.caption.fontMetrics().height(), self.caption.heightForWidth(caption_width))
        return self._title_height() + self._px(3) + caption_height

    def sizeHint(self):  # noqa: N802 - Qt API
        width = self.fontMetrics().horizontalAdvance(self.text()) + self._px(28)
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        # Qt may ask for this before the row has a real width. A height based on
        # the initial 100 px widget would become a cached, oversized minimum.
        return QSize(self._px(28) + self.fontMetrics().horizontalAdvance(self.text()),
                     self._title_height() + self._px(3) + self.caption.fontMetrics().height())

    def hitButton(self, point):  # noqa: N802 - Qt API
        return self.rect().contains(point)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        top = self._title_height() + self._px(3)
        self.caption.setGeometry(self._px(28), top, max(1, self.width() - self._px(28)), max(1, self.height() - top))

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self._indicator_rect()
        checked = self.isChecked()
        painter.setPen(QPen(QColor(self.colors.primary if checked else self.colors.border), self._px(1)))
        painter.setBrush(QColor(self.colors.primary if checked else self.colors.surface))
        painter.drawRoundedRect(rect, self._px(2), self._px(2))
        if checked:
            path = QPainterPath()
            path.moveTo(rect.left() + rect.width() * .20, rect.top() + rect.height() * .52)
            path.lineTo(rect.left() + rect.width() * .42, rect.top() + rect.height() * .74)
            path.lineTo(rect.left() + rect.width() * .81, rect.top() + rect.height() * .28)
            painter.setPen(QPen(QColor("#ffffff"), self._px(2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
        painter.setFont(self.font())
        painter.setPen(QColor(self.colors.text_primary))
        painter.drawText(QRect(self._px(28), 0, max(1, self.width() - self._px(28)), self._title_height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setPen(QPen(QColor(self.colors.primary), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), self._px(3), self._px(3))


class CommandPalette(QDialog):
    """Render search results after a bounded in-memory debounce."""

    entry_activated = Signal(object)

    DEBOUNCE_MS = 200

    def __init__(
        self,
        *,
        page_entries: tuple[SearchMatch, ...],
        search_index: SearchIndex,
        button_entries: tuple[SearchMatch, ...] = (),
        log_preference: SearchLogPreference | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("commandPalette")
        self.setModal(False)
        if parent is not None:
            # Keep the scrim inside the host's client area. A separate dialog
            # window blocks the native title bar even though the card is smaller.
            self.setWindowFlags(Qt.WindowType.Widget | Qt.WindowType.FramelessWindowHint)
        else:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(780, 680)
        self.setWindowTitle("全局搜索")
        self._page_entries = page_entries
        self._button_entries = button_entries
        self._search_index = search_index
        self._log_preference = log_preference or SearchLogPreference()
        self._initial_query = ""
        self._rendered_query: str | None = None
        self._activation_in_progress = False
        self._placing_surface = False
        self._application_filter_installed = False
        self._theme_palette = LIGHT_THEME
        self._presentation_scale = 0.0
        self._scrim_color = QColor("#101d30")
        self._scrim_color.setAlpha(107)
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._place_surface)

        self.surface = QFrame(self)
        self.surface.setObjectName("commandPaletteSurface")
        root = QVBoxLayout(self.surface)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        self._shadow = QGraphicsDropShadowEffect(self.surface)
        self._shadow.setBlurRadius(48)
        self._shadow.setOffset(0, 12)
        self._shadow.setColor(QColor(7, 23, 42, 140))
        self.surface.setGraphicsEffect(self._shadow)

        self._header = QFrame(self.surface)
        self._header.setObjectName("commandPaletteHeader")
        search_row = QHBoxLayout(self._header)
        search_row.setContentsMargins(18, 14, 18, 14)
        search_row.setSpacing(12)
        self._search_icon = QLabel(self._header)
        self._search_icon.setFixedSize(19, 19)
        search_row.addWidget(self._search_icon)
        self.search = QLineEdit(self)
        self.search.setObjectName("commandPaletteSearch")
        self.search.setPlaceholderText("搜索页面、功能、账号、任务或日志名称")
        self.search.setAccessibleName("全局搜索关键字")
        self.search.installEventFilter(self)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._schedule_filter)
        self.search.returnPressed.connect(self._activate_current)
        search_row.addWidget(self.search, 1)
        shortcut = QPushButton("Esc", self)
        shortcut.setObjectName("commandPaletteShortcut")
        shortcut.setAccessibleName("关闭全局搜索")
        shortcut.setAutoDefault(False)
        shortcut.installEventFilter(self)
        shortcut.clicked.connect(self.reject)
        search_row.addWidget(shortcut)
        root.addWidget(self._header)

        self._preference_block = QFrame(self.surface)
        self._preference_block.setObjectName("commandPalettePreferenceBlock")
        preferences = QVBoxLayout(self._preference_block)
        preferences.setContentsMargins(18, 11, 18, 11)
        preferences.setSpacing(3)
        preference_row = QHBoxLayout()
        preference_row.setSpacing(12)
        self.log_destination = _DestinationCheckBox(self)
        self.log_destination.setObjectName("commandPaletteLogDestination")
        self.log_destination.installEventFilter(self)
        self.log_destination.setChecked(self._log_preference.checked)
        self.log_destination.setAccessibleDescription(
            "仅改变日志搜索的跳转落点；首次默认勾选，同一配置重启恢复最后选择。"
        )
        preference_row.addWidget(self.log_destination, 1)
        self._destination_badge = QLabel(self._preference_block)
        self._destination_badge.setObjectName("commandPaletteDestinationBadge")
        preference_row.addWidget(self._destination_badge)
        preferences.addLayout(preference_row)
        self.preference_help = self.log_destination.caption
        self.preference_warning = QLabel(self)
        self.preference_warning.setObjectName("commandPalettePreferenceWarning")
        self.preference_warning.setWordWrap(True)
        preferences.addWidget(self.preference_warning)
        self._sync_preference_warning()
        root.addWidget(self._preference_block)

        self._note_block = QFrame(self.surface)
        self._note_block.setObjectName("commandPaletteNoteBlock")
        note_layout = QVBoxLayout(self._note_block)
        note_layout.setContentsMargins(18, 9, 18, 9)
        self._search_note = QLabel(
            "匹配字高亮 · 六来源固定归列 · 日志按文件名和来源搜索 · 时间未识别仅在来源列表标注并排后 · 不使用 mtime", self._note_block
        )
        self._search_note.setObjectName("commandPaletteSearchNote")
        self._search_note.setWordWrap(True)
        note_layout.addWidget(self._search_note)
        root.addWidget(self._note_block)

        self._body = QWidget(self.surface)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(10, 5, 10, 10)
        body.setSpacing(0)
        self.results = QListWidget(self)
        self.results.setObjectName("commandPaletteResults")
        self.results.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setAccessibleName("全局搜索结果；单击或 Enter 只跳转，不执行操作")
        self.results.installEventFilter(self)
        self.result_delegate = SearchResultDelegate(self.results, self._log_preference)
        self.results.setItemDelegate(self.result_delegate)
        self.results.itemClicked.connect(self._activate_item)
        self.results.itemActivated.connect(self._activate_item)
        body.addWidget(self.results, 1)

        self.status = QLabel("输入关键字开始搜索。", self)
        self.status.setObjectName("commandPaletteStatus")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.status, 1)
        root.addWidget(self._body)

        self._footer = QFrame(self.surface)
        self._footer.setObjectName("commandPaletteFooter")
        footer = QHBoxLayout(self._footer)
        footer.setContentsMargins(18, 10, 18, 10)
        footer.setSpacing(12)
        self._footer_hint = QLabel(self._footer)
        self._footer_hint.setWordWrap(True)
        self._footer_hint.setObjectName("commandPaletteFooterHint")
        footer.addWidget(self._footer_hint)
        self._footer_enter = QLabel("Enter / 单击跳转", self._footer)
        self._footer_escape = QLabel("Esc / Ctrl+K 关闭", self._footer)
        for label in (self._footer_enter, self._footer_escape):
            label.setObjectName("commandPaletteFooterHint")
            footer.addWidget(label)
        footer.addStretch(1)
        self._footer_note = QLabel(self._footer)
        self._footer_note.setObjectName("commandPaletteFooterNote")
        footer.addWidget(self._footer_note)
        root.addWidget(self._footer)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(self.DEBOUNCE_MS)
        self._filter_timer.timeout.connect(self._apply_query)
        self.log_destination.toggled.connect(self._change_log_destination)
        self._toggle_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self._toggle_shortcut.activated.connect(self.reject)
        self.apply_palette(LIGHT_THEME)

    @property
    def debounce_ms(self) -> int:
        return self._filter_timer.interval()

    def set_initial_query(self, query: str) -> None:
        self._initial_query = query.strip()

    @property
    def log_destination_checked(self) -> bool:
        return self._log_preference.checked

    def apply_palette(self, palette: ThemePalette) -> None:
        self._theme_palette = palette
        self.result_delegate.set_palette(palette)
        dark = QColor(palette.surface).lightness() < 128
        self._scrim_color = QColor("#000914" if dark else "#101d30")
        self._scrim_color.setAlpha(168 if dark else 107)
        self._presentation_scale = 0.0  # Re-apply search-local colors/metrics only.
        self.update()
        self._refresh_presentation()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._scrim_color)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self.surface.geometry().contains(event.position().toPoint()):
            # Dismiss on the scrim; do not forward this click to the host.
            event.accept()
            self.reject()
            return
        super().mousePressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if hasattr(self, "_footer"):
            self._place_surface()

    def _sync_host_geometry(self) -> None:
        host = self.parentWidget()
        if host is not None:
            origin = host.mapToGlobal(QPoint(0, 0)) if self.isWindow() else QPoint(0, 0)
            self.setGeometry(QRect(origin, host.size()))
        self._place_surface()

    def _refresh_presentation(self) -> None:
        has_rows = self.results.count() > 0
        self.results.setVisible(has_rows)
        self.status.setVisible(not has_rows)
        self._destination_badge.setText("日志：统一页" if self.log_destination_checked else "日志：原入口")
        self._footer_hint.setText("↑↓ 选择")
        self._footer.setToolTip(self.status.text())
        self._footer_note.setText("只读跳转" if self.search.text().strip() else "尚未输入关键字")
        self._place_surface()
        self._layout_timer.start(0)  # Settle wrapped labels after Qt repolishes.

    @staticmethod
    def _block_height(widget: QWidget, width: int) -> int:
        layout = widget.layout()
        layout.activate()
        wrapped = layout.heightForWidth(width) if layout.hasHeightForWidth() else -1
        # A word-wrapped label's unconstrained sizeHint may assume a much
        # narrower width. Do not inflate the approved compact chrome with it.
        preferred = wrapped if wrapped >= 0 else layout.sizeHint().height()
        return max(layout.minimumSize().height(), preferred)

    def _place_surface(self) -> None:
        if self._placing_surface or not hasattr(self, "_footer"):
            return
        self._placing_surface = True
        try:
            # HTML's 780 px card belongs to a 1600 px preview frame. Map that
            # frame proportionally, not literal tiny CSS pixels onto a 2560 host.
            scale = max(1.0, min(1.6, self.width() / 1600))
            self._apply_presentation_metrics(scale)
            width = max(1, min(round(780 * scale), int(self.width() * .79), self.width() - 64))
            top = int(self.height() * .11)
            maximum = max(1, min(int(self.height() * .78), self.height() - top - 32))
            self.surface.setFixedWidth(width)
            chrome = 2 + sum(self._block_height(block, width - 2)
                             for block in (self._header, self._preference_block, self._note_block, self._footer))
            desired = (search_presentation_px(104, 148, scale) if not self.search.text().strip()
                       else search_presentation_px(255, 600, scale))
            if self.results.count():
                self.results.doItemsLayout()
            body_height = max(1, min(desired, maximum - chrome))
            self._body.setFixedHeight(body_height)
            self.surface.setGeometry((self.width() - width) // 2, top, width, chrome + body_height)
            self.surface.layout().activate()
        finally:
            self._placing_surface = False

    def _apply_presentation_metrics(self, scale: float) -> None:
        if self._presentation_scale == scale:
            return
        self._presentation_scale = scale
        px = lambda base, wide: search_presentation_px(base, wide, scale)
        colors = search_palette_colors(self._theme_palette)
        self.setStyleSheet(command_palette_stylesheet(self._theme_palette, scale))
        for block, base, wide in (
            (self._header, (18, 14, 18, 14, 12), (24, 18, 24, 18, 16)),
            (self._preference_block, (18, 11, 18, 11, 3), (24, 15, 24, 15, 4)),
            (self._note_block, (18, 9, 18, 9, 0), (24, 12, 24, 12, 0)),
            (self._body, (10, 5, 10, 10, 0), (16, 10, 16, 14, 0)),
            (self._footer, (18, 10, 18, 10, 13), (24, 14, 24, 14, 17)),
        ):
            block.layout().setContentsMargins(*(px(a, b) for a, b in zip(base[:4], wide[:4])))
            block.layout().setSpacing(px(base[4], wide[4]) if base[4] else 0)
        self._preference_block.layout().itemAt(0).layout().setSpacing(px(11, 15))
        self.log_destination.scale = px(17, 22) / 17
        self.log_destination.indicator_size = px(15, 22)
        self.log_destination.colors = colors
        font = QFont("Segoe UI")
        font.setPixelSize(px(12, 16))
        font.setWeight(QFont.Weight.DemiBold)
        self.log_destination.setFont(font)
        self.log_destination.updateGeometry()
        self._search_icon.setFixedSize(px(19, 24), px(19, 24))
        self._search_icon.setPixmap(vector_icon("search", color=colors.primary).pixmap(px(19, 24), px(19, 24)))
        self._shadow.setBlurRadius(px(72, 82))
        self._shadow.setOffset(0, px(24, 30))
        self.result_delegate.set_presentation_scale(scale)
        self.results.doItemsLayout()

    def _sync_preference_warning(self) -> None:
        self.preference_warning.setText(self._log_preference.warning)
        self.preference_warning.setVisible(bool(self._log_preference.warning))

    def _change_log_destination(self, checked: bool) -> None:
        self._log_preference.set_checked(checked)
        self._sync_preference_warning()
        self._apply_query()  # Cached filtering only; counts and order stay unchanged.

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if not isinstance(watched, QObject):
            return False
        if (self.isVisible() and isinstance(watched, QWidget)
                and watched.window() is self.window()
                and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)):
            closes = event.key() == Qt.Key.Key_Escape or (
                event.key() == Qt.Key.Key_K
                and event.modifiers() == Qt.KeyboardModifier.ControlModifier
            )
            if closes:
                # An embedded dialog can lose input focus to any host child.
                # Scope dismissal to its window, including background controls,
                # while leaving separate dialogs and other windows alone.
                event.accept()
                if event.type() == QEvent.Type.KeyPress:
                    self.reject()
                return True
        if watched is self.parentWidget():
            if event.type() == QEvent.Type.WindowStateChange and watched.isMinimized():
                self.reject()
            elif event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange):
                self._sync_host_geometry()
            elif event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
                self.reject()
            return super().eventFilter(watched, event)
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._move_result(-1 if event.key() == Qt.Key.Key_Up else 1)
                return True
        return super().eventFilter(watched, event)

    def _move_result(self, delta: int) -> None:
        rows = [row for row in range(self.results.count())
                if self.results.item(row).data(Qt.ItemDataRole.UserRole) is not None]
        if not rows:
            return
        current = self.results.currentRow()
        position = rows.index(current) if current in rows else (-1 if delta > 0 else len(rows))
        row = rows[min(max(position + delta, 0), len(rows) - 1)]
        self.results.setCurrentRow(row)
        self.results.scrollToItem(self.results.item(row))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        QApplication.instance().installEventFilter(self)
        self._application_filter_installed = True
        self._sync_host_geometry()
        self._activation_in_progress = False
        self._search_index.rebuild()
        self.search.setText(self._initial_query)
        self._apply_query()
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
        self.search.selectAll()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._filter_timer.stop()
        self._layout_timer.stop()
        if self._application_filter_installed:
            QApplication.instance().removeEventFilter(self)
        self._application_filter_installed = False
        super().hideEvent(event)

    def _schedule_filter(self, _query: str) -> None:
        # Old rows are unsafe as soon as text changes, not 200 ms later.
        self._rendered_query = None
        self.results.clear()
        self._filter_timer.stop()
        if not self.search.text().strip():
            self.status.setText("输入关键字开始搜索。")
            self._refresh_presentation()
            return
        self.status.setText("正在匹配…")
        self._refresh_presentation()
        self._filter_timer.start()

    def _apply_query(self) -> None:
        self._filter_timer.stop()
        self._rendered_query = self.search.text()
        query = self.search.text().strip()
        self.results.clear()
        self.result_delegate.query = query
        if not query:
            self.status.setText("输入关键字开始搜索。")
            self._refresh_presentation()
            return

        page_matches = tuple(
            entry
            for entry in self._page_entries
            if query.casefold() in entry.title.casefold()
        )
        data = self._search_index.search(query)
        self._add_section("页面 / 功能", page_matches)
        buttons = tuple(entry for entry in self._button_entries
                        if query.casefold() in (entry.title + " " + entry.subtitle).casefold())
        self._add_section("按钮 / 操作", buttons)
        self._add_section("账号", data.account_matches, data.account_more)
        if not data.account_readable:
            self._add_notice("账号数据当前不可读；其它来源仍可搜索。")
        self._add_section("任务", data.task_matches, data.task_more)
        if not data.task_readable:
            self._add_notice("任务目录当前不可读；其它来源仍可搜索。")
        self._add_section("日志名称", data.log_matches, data.log_more)
        for snapshot in data.log_sources:
            if snapshot.status != "ready":
                explanation = {"missing": "目录不存在", "unreadable": "目录不可读",
                               "unsafe": "路径已变化或越出受控范围"}[snapshot.status]
                self._add_notice(f"{snapshot.source.title}日志来源：{explanation}；不会创建目录或阻断其它来源。")
            elif snapshot.omitted:
                self._add_notice(f"{snapshot.source.title}日志来源：{snapshot.omitted} 个目标已失效或不是受控普通文件。")

        if not any(self.results.item(row).data(Qt.ItemDataRole.UserRole) is not None
                   for row in range(self.results.count())):
            self.status.setText("没有匹配项。请修改关键字；不可读来源见面板内提示。")
            self._refresh_presentation()
            return
        self.status.setText("↑↓ 选择　Enter / 单击跳转　Esc / Ctrl+K 关闭；不会自动执行命中操作。")
        self._select_first_result()
        self._refresh_presentation()

    def _add_notice(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setToolTip(text)
        self.results.addItem(item)

    def _add_section(
        self,
        title: str,
        entries: tuple[SearchMatch, ...],
        remaining: int = 0,
    ) -> None:
        if not entries and not remaining:
            return
        header = QListWidgetItem(f"{title} · {len(entries) + remaining} 项")
        header.setData(int(Qt.ItemDataRole.UserRole) + 1, "header")
        if remaining:
            header.setText(header.text() + f"（只显示 {len(entries)} 项）")
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        self.results.addItem(header)
        for entry in entries:
            item = QListWidgetItem(f"{entry.title}    {entry.subtitle}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setIcon(vector_icon({"page": "home", "account": "users", "task": "clipboard",
                                      "log": "folder", "button": "info"}.get(entry.kind, "info")))
            item.setToolTip(f"{entry.title}\n{entry.subtitle}\n只跳转，不自动执行或打开文件。")
            self.results.addItem(item)
        if remaining:
            message = f"还有 {remaining} 条，请继续输入以缩小结果。"
            if title == "日志名称":
                message += "这里只限制搜索面板展示；剩余请到“日志定位”页切换对应来源查看，来源列表仍列出全部文件。"
            self._add_notice(message)

    def _select_first_result(self) -> None:
        for row in range(self.results.count()):
            if self.results.item(row).data(Qt.ItemDataRole.UserRole) is not None:
                self.results.setCurrentRow(row)
                return

    def _activate_current(self) -> None:
        item = self.results.currentItem()
        if item is not None:
            self._activate_item(item)

    def _activate_item(self, item: QListWidgetItem) -> None:
        if self._activation_in_progress or self._rendered_query != self.search.text():
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        if entry.kind in ("account", "task", "log") and not self._search_index.is_current(entry):
            name = {"account": "主档", "task": "任务", "log": "日志"}[entry.kind]
            self.results.clear()
            self._rendered_query = None
            self.status.setText(f"{name}目标已变化、移走或不可读。请关闭搜索后重新打开并搜索；未进行跳转。")
            self._refresh_presentation()
            return
        self._activation_in_progress = True
        self.entry_activated.emit(entry)
        self.accept()


def command_palette_stylesheet(p: ThemePalette, scale: float = 1.0) -> str:
    p = search_palette_colors(p)
    dark = QColor(p.surface).lightness() < 128
    type_px = lambda base, wide: search_presentation_px(base, wide, scale)
    warning_bg, warning_border, warning_text = (
        ("#392911", "#815f2e", "#f7dca3") if dark else ("#fff8e9", "#e5bf72", "#76520f")
    )
    sheet = f"""
QDialog#commandPalette {{
    background: transparent;
}}
QFrame#commandPaletteSurface {{
    background: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 12px;
}}
QLineEdit#commandPaletteSearch {{
    min-height: 20px;
    padding: 0;
    border: none;
    background: transparent;
    color: {p.text_primary};
    selection-background-color: {p.primary_selection};
    selection-color: white;
    font-size: {type_px(14, 18)}px;
}}
QFrame#commandPaletteHeader, QFrame#commandPalettePreferenceBlock {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {p.border};
}}
QFrame#commandPaletteFooter {{
    background: transparent;
    border: none;
    border-top: 1px solid {p.border};
}}
QPushButton#commandPaletteShortcut {{
    min-height: 0;
    min-width: 0;
    padding: 3px 6px;
    border: 1px solid {p.border};
    border-radius: 5px;
    color: {p.text_secondary};
    background: {p.surface};
    font-size: {type_px(10, 12)}px;
}}
QPushButton#commandPaletteShortcut:hover {{ background: {p.surface_hover}; }}
QPushButton#commandPaletteShortcut:focus {{ border-color: {p.primary}; }}
QCheckBox#commandPaletteLogDestination {{
    color: {p.text_primary};
    font-size: {type_px(12, 16)}px;
    font-weight: 600;
    padding: 0;
    border: 1px solid transparent;
}}
QCheckBox#commandPaletteLogDestination:focus {{ border-color: {p.primary}; }}
QLabel#commandPalettePreferenceHelp {{ color: {p.text_secondary}; font-size: {type_px(10, 13)}px; }}
QFrame#commandPaletteNoteBlock {{
    background: {p.surface_alt}; border: none; border-bottom: 1px solid {p.border};
}}
QLabel#commandPaletteSearchNote {{
    color: {p.text_secondary}; background: transparent; font-size: {type_px(11, 14)}px;
}}
QLabel#commandPaletteDestinationBadge {{
    color: {p.primary_fg}; font-size: {type_px(10, 12)}px;
    background: {p.surface};
}}
QLabel#commandPalettePreferenceWarning {{
    color: {warning_text};
    background: {warning_bg};
    border: 1px solid {warning_border};
    border-radius: 6px;
    padding: 8px 10px;
    font-size: {type_px(12, 15)}px;
}}
QListWidget#commandPaletteResults {{
    border: none;
    background: {p.surface};
    color: {p.text_primary};
    outline: none;
}}
QListWidget#commandPaletteResults::item {{ padding: 8px 10px; }}
QListWidget#commandPaletteResults::item:selected {{
    background: {p.surface_hover};
    color: {p.text_primary};
    border: 1px solid {p.primary};
    border-radius: 7px;
}}
QListWidget#commandPaletteResults QScrollBar:vertical {{
    background: {p.surface_alt}; border: none;
    width: 10px; margin: 2px 0; border-radius: 4px;
}}
QListWidget#commandPaletteResults QScrollBar::handle:vertical {{
    background: {p.border_strong}; min-height: 32px; border-radius: 4px;
}}
QListWidget#commandPaletteResults QScrollBar::handle:vertical:hover {{ background: {p.primary}; }}
QListWidget#commandPaletteResults QScrollBar::add-line:vertical,
QListWidget#commandPaletteResults QScrollBar::sub-line:vertical {{ height: 0; border: none; background: transparent; }}
QListWidget#commandPaletteResults QScrollBar::add-page:vertical,
QListWidget#commandPaletteResults QScrollBar::sub-page:vertical {{ background: transparent; }}
QLabel#commandPaletteStatus {{ color: {p.text_secondary}; font-size: {type_px(12, 15)}px; background: transparent; }}
QLabel#commandPaletteFooterHint {{ color: {p.text_secondary}; font-size: {type_px(10, 13)}px; background: transparent; }}
QLabel#commandPaletteFooterNote {{ color: {p.primary_fg}; font-size: {type_px(10, 13)}px; background: transparent; }}
""".strip()
    # Keep typography and component geometry on separate 1600-to-2560
    # interpolations. The 2560 endpoint is the approved v13 design.
    scaled = re.sub(
        r"(font-size:\s*\d+px)|(\d+)px",
        lambda match: match[1] or f"{max(1, round(int(match[2]) * scale))}px",
        sheet,
    )
    return scaled + f"""
QFrame#commandPaletteSurface {{ border-radius: {type_px(12, 14)}px; }}
QLineEdit#commandPaletteSearch {{ min-height: {type_px(20, 24)}px; }}
QPushButton#commandPaletteShortcut {{ padding: {type_px(3, 4)}px {type_px(6, 8)}px; }}
QLabel#commandPaletteDestinationBadge {{
    border: 1px solid {p.border}; border-radius: {type_px(4, 6)}px;
    padding: {type_px(4, 6)}px {type_px(7, 10)}px;
}}
QListWidget#commandPaletteResults::item {{ padding: {type_px(8, 8)}px {type_px(10, 12)}px; }}
"""


__all__ = ["CommandPalette", "command_palette_stylesheet"]
