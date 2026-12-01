"""Approved screenshot/index page; existing action controls and services are reused."""
from __future__ import annotations

from ..theme.tokens import PageColors
from ..widgets.buttons import declare_button_role
from datetime import datetime
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QTextEdit, QToolButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

from ...startup import StartupState
from .post_presentation import PostState


def bind_post_owner(page, owner):
    page._post_owner = weakref.ref(owner)
    page.setProperty("postPage", True)


def _property(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
        if key == "postTone" and widget.property("postPanel") == "notice":
            for label in widget.findChildren(QLabel):
                label.style().unpolish(label)
                label.style().polish(label)
                label.update()


def _label(text="", role="body", wrap=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("postText", role)
    label.setWordWrap(wrap)
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    return label


def _row(*widgets):
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    return holder


class _Fold(QWidget):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.toggle = declare_button_role(QToolButton(self), 'secondary')
        self.toggle.setText(title)
        self.toggle.setProperty("postFold", True)
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.output = QTextEdit(self)
        self.output.setReadOnly(True)
        self.output.setProperty("postOutput", True)
        self.output.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.toggle)
        layout.addWidget(self.output)
        self.toggle.toggled.connect(self._changed)

    def _changed(self, checked):
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.output.setVisible(checked)
        self.updateGeometry()


class PostPagePresenter(QObject):
    def __init__(self, page, root, items, owner):
        super().__init__(page)
        self.page, self.owner = page, weakref.ref(owner)
        self.state = PostState()
        self._built = self._geometry_queued = False
        self._retained_items = list(items)
        self._old_items = []
        self.root_widgets = []
        paths, actions, output, *tail = items
        self.compat_output = output.widget()
        self.compat_output.setParent(page)
        self.compat_output.hide()
        original_paths = paths.widget()
        original_paths.hide()
        self._drain(original_paths.layout())
        self._drain(actions.layout())
        original_paths.setParent(page)
        self.original_path_box = original_paths
        page._post_presenter = self
        owner._post_page_presenter = self
        self.preview, self.archive = owner.screenshot_preview_button, owner.screenshot_archive_button
        self.refresh, self.cleanup, self.test = owner.refresh_index_button, owner.cleanup_index_button, owner.cleanup_test_button
        self.path_labels = (owner.screenshot_path_label, owner.video_path_label, owner.index_path_label)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.paths_card = QFrame(page)
        self.paths_card.setProperty("postPanel", "paths")
        path_layout = QHBoxLayout(self.paths_card)
        path_layout.setContentsMargins(20, 16, 20, 16)
        path_layout.setSpacing(24)
        self.path_rows = []
        for index, (title, label) in enumerate(zip(("截图收件箱", "视频账号目录", "快捷方式索引"), self.path_labels)):
            if index:
                separator = QFrame()
                separator.setProperty("postPanel", "pathSeparator")
                separator.setFixedWidth(1)
                path_layout.addWidget(separator)
            title_label = _label(title, "secondary")
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setProperty("postText", "path")
            label.setMinimumWidth(0)
            row = _row(title_label, label)
            row.layout().setSpacing(16)
            self.path_rows.append((row, title_label, label))
            path_layout.addWidget(row, 135 if index == 0 else 100)
        self.top = QWidget(page)
        self.top.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        top_layout = QHBoxLayout(self.top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(18)
        top_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.archive_card, archive, self.archive_badge = self._card("截图归档", 1)
        archive_actions = _row(self.preview)
        archive_actions.layout().addStretch(1)
        archive_actions.layout().addWidget(self.archive)
        archive.addWidget(archive_actions)
        archive.addWidget(_label("上次预览仅供对照，归档按当次检查执行；同名目标不覆盖。", "secondary", True))
        self.archive_notice, self.archive_title, self.archive_description = self._notice()
        archive.addWidget(self.archive_notice)
        self.comparison_content = QWidget()
        comparison_layout = QVBoxLayout(self.comparison_content)
        comparison_layout.setContentsMargins(0, 0, 0, 0)
        comparison_layout.setSpacing(10)
        caption = _row(_label("截图数量对照", "strong"))
        caption.layout().addStretch(1)
        self.comparison_times = _label("", "caption")
        caption.layout().addWidget(self.comparison_times)
        comparison_layout.addWidget(caption)
        self.comparison = self._table(("项目", "上次预览", "本次归档前检查", "变化"), 6)
        comparison_layout.addWidget(self.comparison)
        self.comparison_note = _label("", "caption", True)
        comparison_layout.addWidget(self.comparison_note)
        archive.addWidget(self.comparison_content)
        self.results = QWidget()
        results_layout = QHBoxLayout(self.results)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(14)
        self.tiles = []
        for title in ("成功归档", "已复制 · 两处保留"):
            tile = QFrame()
            tile.setProperty("postPanel", "tile")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(16, 12, 16, 12)
            tile_layout.setSpacing(4)
            number = _label("", "number")
            row = _row(_label(title, "strong"))
            row.layout().addStretch(1)
            row.layout().addWidget(number)
            note = _label("", "caption", True)
            tile_layout.addWidget(row)
            tile_layout.addWidget(note)
            results_layout.addWidget(tile, 1)
            self.tiles.append((tile, number, note))
        archive.addWidget(self.results)
        self.archive_fold = _Fold("查看本次截图完整结果")
        archive.addWidget(self.archive_fold)
        self.index_card, index, self.index_badge = self._card("快捷方式索引", 2)
        self.index_boundary = _label("视频账号目录只读\n删除仅限索引目录顶层、带管理器标记的 .lnk 快捷方式。", "boundary", True)
        index.addWidget(self.index_boundary)
        index.addWidget(_row(self.refresh, self.cleanup))
        index.addWidget(_label("刷新会一并清理两类受管失效项；独立清理可用于维护或重试。", "caption", True))
        self.index_notice, self.index_title, self.index_description = self._notice()
        index.addWidget(self.index_notice)
        self.index_summary = QWidget()
        index_layout = QVBoxLayout(self.index_summary)
        index_layout.setContentsMargins(0, 0, 0, 0)
        index_layout.setSpacing(12)
        metrics = QWidget()
        metrics_layout = QHBoxLayout(metrics)
        metrics_layout.setContentsMargins(0, 0, 0, 0)
        metrics_layout.setSpacing(10)
        self.index_metrics = []
        for title in ("新建", "更新", "保持不变", "创建／更新失败"):
            frame = QFrame()
            frame.setProperty("postPanel", "metric")
            box = QVBoxLayout(frame)
            box.setContentsMargins(12, 10, 12, 10)
            box.setSpacing(4)
            number = _label("", "metric")
            box.addWidget(_label(title, "caption"))
            box.addWidget(number)
            metrics_layout.addWidget(frame, 1)
            self.index_metrics.append((frame, number))
        index_layout.addWidget(metrics)
        caption = _row(_label("受管快捷方式清理", "strong"))
        caption.layout().addStretch(1)
        caption.layout().addWidget(_label("不删除源文件夹", "caption"))
        index_layout.addWidget(caption)
        self.cleanup_table = self._table(("清理来源", "发现", "已删除", "剩余"), 2)
        self.comparison.installEventFilter(self)
        self.cleanup_table.installEventFilter(self)
        index_layout.addWidget(self.cleanup_table)
        self.cleanup_total = _label("", "body", True)
        self.source_summary = _label("", "caption", True)
        index_layout.addWidget(self.cleanup_total)
        index_layout.addWidget(self.source_summary)
        index.addWidget(self.index_summary)
        self.index_fold = _Fold("查看本次索引完整输出")
        index.addWidget(self.index_fold)
        top_layout.addWidget(self.archive_card, 59)
        top_layout.addWidget(self.index_card, 50)
        self.test_card, test, self.test_badge = self._card("清理规则自检", 3, self.test)
        self.test_title = _label("", "strong", True)
        self.test_description = _label("", "secondary", True)
        test.addWidget(self.test_title)
        test.addWidget(self.test_description)
        self.test_fold = _Fold("查看自检完整输出")
        test.addWidget(self.test_fold)
        self.footnote = _label("截图归档会向账号目录写入图片；索引维护只读视频源文件。各区域分别保留本会话最近一次结果。", "caption", True)
        self.root_widgets = [self.paths_card, self.top, self.test_card, self.footnote]
        for item in tail:
            if item.widget() is not None:
                self.root_widgets.append(item.widget())
        self.restore(root, ())
        self._built = True
        page.installEventFilter(self)
        self.sync_paths()
        self.sync()
        self._schedule_geometry()

    def _drain(self, layout):
        while layout is not None and layout.count():
            item = layout.takeAt(0)
            self._old_items.append(item)
            if item.layout() is not None:
                self._drain(item.layout())

    def restore(self, root, items):
        self._retained_items.extend(items)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        for widget in self.root_widgets:
            root.addWidget(widget)

    def _card(self, title, number, action=None):
        card = QFrame(self.page)
        card.setProperty("postCard", True)
        card.setProperty("legacySectionCard", True)
        if number in (1, 2):
            card.setProperty("legacyMatchRowHeight", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        if number in (1, 2):
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        heading = QWidget()
        heading.setProperty("postPanel", "header")
        row = QHBoxLayout(heading)
        row.setContentsMargins(20, 16, 20, 16)
        marker = _label(str(number), "sectionNumber")
        marker.setFixedSize(24, 24)
        marker.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(marker)
        row.addWidget(_label(title, "heading"))
        row.addStretch(1)
        badge = _label("", "badge")
        row.addWidget(badge)
        if action is not None:
            row.addWidget(action)
        layout.addWidget(heading)
        body = QWidget()
        box = QVBoxLayout(body)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(14)
        if number in (1, 2):
            box.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(body)
        return card, box, badge

    @staticmethod
    def _notice():
        frame = QFrame()
        frame.setProperty("postPanel", "notice")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)
        title, description = _label("", "noticeTitle", True), _label("", "secondary", True)
        layout.addWidget(title)
        layout.addWidget(description)
        return frame, title, description

    @staticmethod
    def _table(headers, rows):
        table = QTableWidget(rows, len(headers))
        table.setProperty("postTable", True)
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for r in range(rows):
            for c in range(len(headers)):
                table.setItem(r, c, QTableWidgetItem())
        return table

    def _alive(self):
        owner = self.owner()
        return isValid(self) and isValid(self.page) and owner is not None and isValid(owner)

    def sync_paths(self):
        if not self._alive():
            return
        paths = self.owner().controller.paths
        self.state.set_paths((paths.screenshot_inbox, paths.video_root, paths.index_root))
        if self._built:
            self.render()

    def begin(self, kind, task_id, context):
        if self._alive() and self.state.begin(kind, task_id, context):
            self.render()

    def refused(self, kind, message):
        if self._alive():
            self.state.refused(kind, message)
            self.render()

    def finish(self, kind, task_id, context, outcome, payload):
        if not self._alive() or self.owner().controller.startup_state is StartupState.CLOSING:
            return
        self.sync_paths()
        received = datetime.now().astimezone().strftime("%H:%M:%S")
        if self.state.finish(kind, task_id, context, outcome, payload, received):
            self.render()

    def removed(self, kind, task_id, context):
        if self._alive():
            self.state.removed(kind, task_id, context)
            self.render()

    def sync(self):
        if not self._alive() or not self._built:
            return
        self.sync_paths()
        self._schedule_geometry()

    def reveal_index_output(self):
        if not self._alive():
            return None
        self.index_fold.show()
        self.index_fold.toggle.setChecked(True)
        return self.index_fold.output

    def render(self):
        if not self._alive() or not self._built:
            return
        for area, badge, frame, title, description in (
                ("archive", self.archive_badge, self.archive_notice, self.archive_title, self.archive_description),
                ("index", self.index_badge, self.index_notice, self.index_title, self.index_description),
                ("selftest", self.test_badge, None, self.test_title, self.test_description)):
            view = self.state.view(area)
            badge.setText(view["badge"])
            _property(badge, "postTone", view["tone"])
            if frame is not None:
                _property(frame, "postTone", view["tone"])
            title.setText(view["title"])
            description.setText(view["description"])
        state = self.state
        self.comparison_content.setVisible(state.before is not None or state.current is not None)
        stamps = []
        if state.before is not None:
            stamps.append("预览接收 " + state.before_received)
        if state.current is not None:
            stamps.append("归档结果接收 " + state.current_received)
        self.comparison_times.setText(" · ".join(stamps))
        for row, (label, before, current, delta) in enumerate(state.comparison()):
            values = (label, self._number(before), self._number(current), "—" if delta in (None, 0) else f"{'+' if delta > 0 else '−'}{abs(delta):,}")
            for col, value in enumerate(values):
                self.comparison.item(row, col).setText(value)
            self.comparison.item(row, 3).setData(Qt.ItemDataRole.UserRole, delta not in (None, 0))
        self.comparison_note.setText("无可比预览，变化列不填0；右列为本次归档前检查。" if state.before is None else "尚无本次归档前的完整结果，变化列暂不计算。" if state.current is None else "变化＝本次归档前检查 − 上次预览；只供核对，不是归档后的目录数量。")
        counts = state.archive.counts
        self.results.setVisible(counts is not None)
        for i, (tile, number, note) in enumerate(self.tiles):
            unknown = counts is not None and counts[i] is None
            number.setText("待核对" if unknown else self._number(counts[i]) + " 张" if counts else "—")
            _property(number, "postText", "unknown" if unknown else "number")
            _property(tile, "postTone", "warning" if i == 1 and counts and counts[1] else "neutral")
            note.setText("完整结果未返回，数量待核对。" if unknown else "仅计入目标校验通过、源图已移除的结果" if i == 0 else "源图删除失败，两处均保留")
        summary = state.index.summary
        self.index_summary.setVisible(summary is not None)
        if summary is not None:
            refresh = summary["Mode"] == "Refresh"
            for (frame, number), key in zip(self.index_metrics, ("Created", "Updated", "Unchanged", "IndexFailures")):
                number.setText(self._number(summary[key]) if refresh else "未执行")
                _property(number, "postText", "metric" if refresh else "body")
                _property(frame, "postTone", "warning" if refresh and key == "IndexFailures" and summary[key] else "neutral")
            for row, (label, found, deleted, remaining) in enumerate((
                    ("空源目录对应快捷方式", "EmptySourceShortcutsDetected", "DeletedEmptySourceShortcuts", "RemainingEmptySourceShortcuts"),
                    ("目标不存在的快捷方式", "MissingTargetShortcutsDetected", "DeletedMissingTargetShortcuts", "RemainingMissingTargetShortcuts"))):
                for col, value in enumerate((label, summary[found], summary[deleted], summary[remaining])):
                    self.cleanup_table.item(row, col).setText(value if col == 0 else self._number(value))
                self.cleanup_table.item(row, 3).setData(Qt.ItemDataRole.UserRole, summary[remaining] > 0)
            self.cleanup_total.setText(f"计划删除 {summary['PlannedShortcutDeletions']:,} · 实际删除 {summary['DeletedShortcutsTotal']:,}    删除失败 {summary['ShortcutDeleteFailures']:,} · 读取失败 {summary['ShortcutReadFailures']:,}")
            self.source_summary.setText(f"扫描账号目录 {summary['SourceFoldersScanned']:,} · 空源目录 {summary['EmptySourceFolders']:,} · 忽略非规范目录 {summary['IgnoredSourceFolders']:,}；空源目录仅提示，需手动处理。")
        for area, fold in (("archive", self.archive_fold), ("index", self.index_fold), ("selftest", self.test_fold)):
            content = getattr(state, area).output
            if fold.output.toPlainText() != content:
                fold.output.setPlainText(content)
            fold.setVisible(bool(content) or fold.toggle.isChecked())
        self._schedule_geometry()

    @staticmethod
    def _number(value):
        return "—" if value is None else f"{value:,}"

    def _schedule_geometry(self):
        if not self._alive() or self._geometry_queued:
            return
        self._geometry_queued = True
        ref = weakref.ref(self)
        def apply():
            presenter = ref()
            if presenter is not None and presenter._alive():
                presenter._geometry_queued = False
                presenter.finish_geometry()
        QTimer.singleShot(0, apply)

    def finish_geometry(self):
        if not self._alive():
            return
        self.top.layout().setAlignment(self.archive_card, Qt.AlignmentFlag(0))
        self.top.layout().setAlignment(self.index_card, Qt.AlignmentFlag(0))
        for card in (self.archive_card, self.index_card, self.test_card, self.paths_card):
            card.setMinimumSize(0, 0)
            card.setSizePolicy(QSizePolicy.Policy.Expanding,
                               QSizePolicy.Policy.Expanding if card.property("legacyMatchRowHeight") else QSizePolicy.Policy.Maximum)
        for button, role in ((self.preview, "secondary"), (self.archive, "primary"), (self.refresh, "primary"), (self.cleanup, "danger"), (self.test, "tertiary")):
            _property(button, "legacyRole", role)
        for fold in (self.archive_fold, self.index_fold, self.test_fold):
            fold.output.setMinimumHeight(80)
            fold.output.setMaximumHeight(216)
            fold.output.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        for row, title_label, path_label in self.path_rows:
            title_label.setFixedWidth(title_label.fontMetrics().horizontalAdvance(title_label.text()))
            row.layout().setStretch(0, 0)
            row.layout().setStretch(1, 1)
            row.layout().setAlignment(title_label, Qt.AlignmentFlag.AlignTop)
            row.layout().setAlignment(path_label, Qt.AlignmentFlag.AlignTop)
        theme = getattr(self.owner(), "_modern_theme", None)
        mode = getattr(getattr(theme, "mode", None), "value", None)
        dark = mode == "dark" if mode in ("light", "dark") else self.page.palette().color(self.page.backgroundRole()).lightness() < 128
        warning = QColor(PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT)
        warning_bg = QColor(PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT)
        normal = self.page.palette().color(self.page.foregroundRole())
        for table, widths in ((self.comparison, (.36, .23, .24, .17)), (self.cleanup_table, (.46, .18, .18, .18))):
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
            table.horizontalHeader().setFixedHeight(40)
            table.horizontalHeader().setStretchLastSection(False)
            table.verticalHeader().setDefaultSectionSize(46)
            table.setFixedHeight(42 + table.rowCount() * 46)
            available, assigned = table.viewport().width(), 0
            for col, share in enumerate(widths):
                width = max(55, int(available * share)) if col < len(widths) - 1 else max(55, available - assigned)
                table.setColumnWidth(col, width)
                assigned += width
                table.horizontalHeaderItem(col).setTextAlignment((Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter)
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    item = table.item(row, col)
                    changed = bool(item.data(Qt.ItemDataRole.UserRole))
                    item.setForeground(warning if changed else normal)
                    item.setBackground(warning_bg if changed else QColor("transparent"))
                    item.setTextAlignment((Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter)
        self.page.updateGeometry()

    def eventFilter(self, watched, event):
        if self._built and event.type() in (QEvent.Type.Show, QEvent.Type.PaletteChange, QEvent.Type.Resize):
            self._schedule_geometry()
        return False


def reflow_post_page(page, root, items):
    existing = getattr(page, "_post_presenter", None)
    if existing is not None and isValid(existing):
        existing.restore(root, items)
        return
    owner_ref = getattr(page, "_post_owner", None)
    owner = owner_ref() if callable(owner_ref) else None
    if owner is None:
        raise ValueError("screenshot/index page has no original owner")
    PostPagePresenter(page, root, items, owner)


def build_post_page(owner) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    paths_box = QGroupBox("当前路径")
    form = QFormLayout(paths_box)
    owner.screenshot_path_label = QLabel()
    owner.video_path_label = QLabel()
    owner.index_path_label = QLabel()
    for label in (owner.screenshot_path_label, owner.video_path_label, owner.index_path_label):
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    form.addRow("截图收件箱", owner.screenshot_path_label)
    form.addRow("视频账号目录", owner.video_path_label)
    form.addRow("快捷方式索引", owner.index_path_label)
    layout.addWidget(paths_box)
    buttons = QHBoxLayout()
    for text, callback, role in (
        ("预览截图归档", owner._preview_screenshots, 'secondary'),
        ("立即安全归档截图", owner._organize_screenshots, 'primary'),
    ):
        button = declare_button_role(QPushButton(text), role)
        button.clicked.connect(callback)
        if text == "预览截图归档":
            owner.screenshot_preview_button = button
        else:
            owner.screenshot_archive_button = button
        buttons.addWidget(button)
    owner.refresh_index_button = declare_button_role(QPushButton("立即刷新索引"), 'primary')
    owner.refresh_index_button.clicked.connect(owner._refresh_index)
    buttons.addWidget(owner.refresh_index_button)
    owner.cleanup_index_button = declare_button_role(QPushButton("立即重新扫描并清理快捷方式"), 'secondary')
    owner.cleanup_index_button.setToolTip(
        "独立扫描并清理两类受管快捷方式，可用于不刷新索引时的维护，"
        "或重试上次删除失败的项目。"
    )
    owner.cleanup_index_button.clicked.connect(owner._cleanup_index)
    buttons.addWidget(owner.cleanup_index_button)
    owner.cleanup_test_button = declare_button_role(QPushButton("安全自检清理功能"), 'secondary')
    owner.cleanup_test_button.setToolTip(
        "仅在 Windows 临时目录测试清理规则，不读取或修改正式视频目录和索引目录。"
    )
    owner.cleanup_test_button.clicked.connect(owner._cleanup_index_self_test)
    buttons.addWidget(owner.cleanup_test_button)
    buttons.addStretch()
    layout.addLayout(buttons)
    owner.post_output = QTextEdit()
    owner.post_output.setReadOnly(True)
    layout.addWidget(owner.post_output, 1)
    bind_post_owner(page, owner)
    return page
