"""Filename-only source browser. External opening requires explicit user action."""
from __future__ import annotations

from ..theme.tokens import PageColors
from ..widgets.buttons import declare_button_role
import subprocess
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFrame, QGridLayout,
                              QHBoxLayout, QHeaderView, QLabel, QPushButton,
                              QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from douk_manager.core.log_file_index import LogFile, LogFileIndex, LogSourceSnapshot, log_sources
from ..widgets.search_outline import outline
from .legacy_page import mark_legacy_descendants


class LogExternalActions:
    """Never create a missing directory or read a log body."""
    def __init__(self, opener=None, explorer=None):
        self.opener = opener or QDesktopServices.openUrl
        self.explorer = explorer or subprocess.Popen

    def open_directory(self, snapshot):
        identity, source = snapshot.directory_identity, snapshot.source
        if identity is None or not identity.is_current(source.directory, source.boundary):
            raise ValueError("来源目录已移走、不可读或越界；未打开。")
        if not self.opener(QUrl.fromLocalFile(str(source.directory))):
            raise OSError("系统未接受打开目录请求。")

    @staticmethod
    def validate_file(entry):
        identity = entry.identity
        if not identity.is_current(identity.directory.configured, identity.directory.boundary):
            raise ValueError("日志已移走、替换或不可读；未打开。")

    def open_file(self, entry):
        self.validate_file(entry)
        if not self.opener(QUrl.fromLocalFile(str(entry.identity.path))):
            raise OSError("系统未接受打开日志请求。")

    def show_in_folder(self, entry):
        self.validate_file(entry)
        # A direct argv, no cmd.exe, shell interpolation or PowerShell command.
        self.explorer(["explorer.exe", "/select," + str(entry.identity.path)], shell=False)


class LogLocatorPage(QWidget):
    search_requested = Signal()

    def __init__(self, paths, parent=None, *, actions=None):
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setProperty("legacyRoot", True)
        self.setObjectName("logLocatorPage")
        self.index = LogFileIndex(paths)
        self.actions = actions or LogExternalActions()
        self.source_id = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel("日志定位")
        title.setObjectName("modernPageTitle")
        header.addWidget(title, 1)
        self.refresh_button = declare_button_role(QPushButton("刷新文件名列表"), 'secondary')
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button)
        self.back_button = declare_button_role(QPushButton("返回搜索"), 'secondary')
        self.back_button.clicked.connect(self.search_requested)
        header.addWidget(self.back_button)
        layout.addLayout(header)
        self.notice = QLabel("只读文件名索引；单击只选中，双击由用户主动打开目录或日志。")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.source_host = QWidget()
        self.source_grid = QGridLayout(self.source_host)
        self.source_grid.setContentsMargins(0, 0, 0, 0)
        self.source_grid.setSpacing(8)
        self.source_group = QButtonGroup(self)
        self.source_buttons = []
        for source_id, label in [(None, "全部来源"), *((s.id, s.title) for s in log_sources(paths))]:
            button = declare_button_role(QPushButton(label), 'secondary')
            button.setCheckable(True)
            button.setProperty("logSource", True)
            button.setAccessibleName(label)
            button.setMinimumHeight(52)
            button.clicked.connect(lambda _checked=False, value=source_id: self.select_source(value))
            self.source_group.addButton(button)
            self.source_buttons.append((source_id, button))
        layout.addWidget(self.source_host)
        self.list_title = QLabel("来源目录列表")
        self.list_title.setProperty("legacySectionTitle", True)
        layout.addWidget(self.list_title)
        self.table = QTableWidget(0, 4)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(self._double_click)
        layout.addWidget(self.table, 1)
        detail = QFrame()
        detail.setObjectName("logLocatorDetail")
        detail.setProperty("legacySectionCard", True)
        detail_layout = QVBoxLayout(detail)
        detail_title = QLabel("当前定位")
        detail_title.setProperty("legacySectionTitle", True)
        detail_layout.addWidget(detail_title)
        self.detail = QLabel("未选择；不会自动打开或读取正文。")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.detail)
        self.feedback = QLabel("未执行外部操作")
        self.feedback.setWordWrap(True)
        detail_layout.addWidget(self.feedback)
        self.show_button = declare_button_role(QPushButton("在文件夹中显示"), 'secondary')
        self.show_button.setEnabled(False)
        self.show_button.clicked.connect(self._show_selected_in_folder)
        detail_layout.addWidget(self.show_button, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(detail)
        mark_legacy_descendants(self)
        self._arrange_sources()

    def apply_palette(self, palette):
        # Reuse the existing modern control/table tokens, with a distinct source
        # selection. Do not fall back to the legacy global blue-button stylesheet.
        selected = PageColors.INFORMATION_BACKGROUND_LIGHT if palette.surface == PageColors.LIGHT_SURFACE else PageColors.INFORMATION_BACKGROUND_DARK
        self.setStyleSheet(f"""
QWidget#logLocatorPage QPushButton[logSource="true"] {{
    min-height: 52px; background: {palette.surface};
    color: {palette.text_primary}; border: 1px solid {palette.border};
    border-radius: 9px; font-weight: 500;
}}
QWidget#logLocatorPage QPushButton[logSource="true"]:hover {{
    background: {palette.surface_hover}; border-color: {palette.border_strong};
}}
QWidget#logLocatorPage QPushButton[logSource="true"]:checked {{
    background: {selected}; color: {palette.primary_fg}; border-color: {palette.primary};
}}
QWidget#logLocatorPage QPushButton:focus {{ border: 2px solid {palette.primary}; }}
""")

    def _arrange_sources(self):
        columns = 7 if self.width() >= 1050 else 4 if self.width() >= 650 else 2
        for i, (_id, button) in enumerate(self.source_buttons):
            self.source_grid.addWidget(button, i // columns, i % columns)
        for i in range(7):
            self.source_grid.setColumnStretch(i, 1 if i < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_sources()

    def refresh(self):
        self.index.rebuild()
        self.select_source(self.source_id)

    def select_source(self, source_id):
        self.source_id = source_id
        for value, button in self.source_buttons:
            button.setChecked(value == source_id)
            snapshot = next((s for s in self.index.snapshots if s.source.id == value), None)
            if snapshot:
                button.setText(f"{snapshot.source.title}\n{len(snapshot.files)} 个日志")
            elif value is None:
                button.setText("全部来源\n六个目录")
        entries = (self.index.snapshots if source_id is None else self.index.files_for_source(source_id))
        self.table.setRowCount(0)
        self.table.setHorizontalHeaderLabels(("来源目录", "目录路径", "日志数", "状态") if source_id is None
                                            else ("文件名", "来源目录", "文件名时间", "状态"))
        self.list_title.setText("来源目录列表 · 六个目录" if source_id is None else
                               f"{next(s.title for s in log_sources(self.index.paths) if s.id == source_id)} · 全部文件（文件名时间新在前）")
        for row, entry in enumerate(entries):
            self.table.insertRow(row)
            if isinstance(entry, LogSourceSnapshot):
                state = {"ready": "可打开" if entry.files else "空目录", "missing": "目录不存在",
                         "unreadable": "目录不可读", "unsafe": "路径不安全"}.get(entry.status, entry.status)
                values = (entry.source.title, entry.source.display_path, str(len(entry.files)), state)
            else:
                values = (entry.name, entry.display_path, entry.time_label, "可定位")
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(str(entry.source.directory) if isinstance(entry, LogSourceSnapshot) else str(entry.identity.path))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, entry)
                self.table.setItem(row, col, item)
            self.table.setRowHeight(row, 42)
        if source_id is not None:
            snapshot = next(s for s in self.index.snapshots if s.source.id == source_id)
            self.notice.setText("仅显示文件名，不加载正文。" + (
                "此来源目录不存在／不可读／不安全，未创建目录。" if snapshot.status != "ready" else
                "此来源为空。" if not snapshot.files else
                f"有 {snapshot.omitted} 个失效或不安全候选未列入。" if snapshot.omitted else ""))
        else:
            self.notice.setText("全部来源显示六个目录；双击直接打开 Windows 来源文件夹，不切换管理程序的来源列表。")
        self._selection_changed()

    def selected(self):
        rows = self.table.selectionModel().selectedRows(0)
        return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None

    def _selection_changed(self):
        entry = self.selected()
        self.show_button.setEnabled(isinstance(entry, LogFile))
        self.detail.setText(str(entry.identity.path) if isinstance(entry, LogFile) else
                            str(entry.source.directory) if isinstance(entry, LogSourceSnapshot) else
                            "未选择；不会自动打开或读取正文。")
        self.feedback.setText("未执行外部操作")

    def _perform(self, action, entry):
        try:
            action(entry)
            self.feedback.setText("已向 Windows 提交打开请求；实际显示请在外部窗口确认。")
        except (OSError, ValueError, RuntimeError) as exc:
            self.feedback.setText(str(exc))

    def _double_click(self, row, _column):
        entry = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        self._perform(self.actions.open_file if isinstance(entry, LogFile) else self.actions.open_directory, entry)

    def _show_selected_in_folder(self):
        entry = self.selected()
        if isinstance(entry, LogFile):
            self._perform(self.actions.show_in_folder, entry)

    def locate(self, entry):
        self.refresh()
        if not self.index.is_current(entry):
            self.feedback.setText("日志已移走、替换或不可读。请重新搜索；未定位。")
            return False
        self.select_source(entry.source_id)
        for row in range(self.table.rowCount()):
            candidate = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            if candidate.key == entry.key:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                outline(self.table, self.table.model().index(row, 0))
                return True
        self.feedback.setText("该日志不在当前来源列表，请刷新后重新搜索。")
        return False
