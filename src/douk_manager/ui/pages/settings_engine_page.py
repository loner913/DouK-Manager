"""Settings-only folds around the original engine maintenance controls.

No operation, preference, selection or output is owned by these containers.
"""

from __future__ import annotations

from ..widgets.buttons import declare_button_role
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QLayoutItem, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from douk_manager.core.engine_update import RollbackApplyGate, rollback_can_apply
from ..engine_style import EngineMark, HistoryDelegate
from .engine_version_card import EngineVersionCard, label as engine_label, separator


class _NoticeGlyph(QWidget):
    """Small vector mark: no dependency on installed icon-font glyphs."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.kind = "warning"
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().windowText().color(), 1.8,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        if self.kind == "locked":
            painter.drawRoundedRect(4, 9, 14, 11, 2, 2)
            painter.drawArc(7, 2, 8, 13, 0, 180 * 16)
            painter.drawLine(11, 13, 11, 16)
        else:
            painter.drawEllipse(2, 2, 18, 18)
            if self.kind == "success":
                painter.drawPolyline(QPolygonF([QPointF(6, 11), QPointF(10, 15), QPointF(16, 7)]))
            else:
                painter.drawLine(11, 6, 11, 12)
                painter.drawPoint(11, 16)


class SettingsResultNotice(QFrame):
    """A settings-only summary; the original QTextEdit remains the full output."""

    def __init__(self, output, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("settingsResultNotice")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._operation = None
        self._read_only_reason = None
        self._signature = None
        line = QHBoxLayout(self)
        line.setContentsMargins(14, 10, 14, 10)
        line.setSpacing(10)
        self.glyph = _NoticeGlyph(self)
        line.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(3)
        self.title_label = QLabel(self)
        self.reason_label = QLabel(self)
        for label, role in ((self.title_label, "title"), (self.reason_label, "reason")):
            label.setProperty("settingsNoticeText", role)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.addWidget(label)
        line.addLayout(text, 1)
        output._settings_result_notice = self
        output.textChanged.connect(self.clear_operation)
        self.hide()

    def clear_operation(self) -> None:
        self._operation = None
        self._render()

    def set_operation(self, tone: str, title: str, reason: str) -> None:
        self._operation = (tone, title, reason, "success" if tone == "success" else "warning")
        self._render()

    def set_read_only(self, blocked: bool, reason: str) -> None:
        if self._read_only_reason is not None and not blocked:
            self._operation = None
        self._read_only_reason = reason if blocked else None
        self._render()

    def _render(self) -> None:
        state = (("danger", "只读保护 · 写入与引擎维护操作受限",
                  self._read_only_reason, "locked")
                 if self._read_only_reason is not None else self._operation)
        if state == self._signature:
            return
        self._signature = state
        if state is None:
            self.hide()
            return
        tone, title, reason, kind = state
        self.setProperty("settingsNoticeTone", tone)
        self.title_label.setText(title)
        self.reason_label.setText(reason)
        self.setAccessibleName(title)
        self.setAccessibleDescription(reason)
        self.glyph.kind = kind
        for widget in (self, self.glyph, self.title_label, self.reason_label):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self.show()


def mount_settings_notice(card: QFrame, output) -> None:
    notice = SettingsResultNotice(output, card)
    card.layout().insertWidget(1, notice)


def show_settings_notice(output, tone: str, title: str, reason: str) -> None:
    notice = getattr(output, "_settings_result_notice", None)
    if notice is not None:
        notice.set_operation(tone, title, reason)


def sync_settings_read_only(output, state: str, summary: str) -> None:
    notice = getattr(output, "_settings_result_notice", None)
    if notice is not None:
        notice.set_read_only(state == "DEGRADED_READ_ONLY",
            summary or "启动安全检查未通过。请在总览诊断中查看检查明细，并按明细处理后重新检查。")


def show_settings_rollback_notice(output, point) -> None:
    decision = rollback_can_apply(point)
    if decision.gate is RollbackApplyGate.REJECTED:
        show_settings_notice(output, "danger", "禁止回退 · 此回退点不可执行",
                             decision.reason + " 任何确认都不能放行，请选择其它有效回退点。")
    elif decision.gate is RollbackApplyGate.ALLOWED_WITH_WARNING:
        show_settings_notice(output, "warning", "缺少安装清单 · 需要额外确认",
                             decision.reason + " 执行前仍需经过原二次确认。")
    else:
        show_settings_notice(output, "success", "回退点校验通过",
                             decision.reason + " 执行前仍会重新预检并确认。")


def _text(value: str, parent: QWidget, role: str = "meta", *, wrap: bool = False) -> QLabel:
    label = QLabel(value, parent)
    label.setProperty("settingsEngineText", role)
    label.setWordWrap(wrap)
    return label


class _FoldGlyph(QWidget):
    def __init__(self, kind: str, parent: QWidget):
        super().__init__(parent)
        self.kind = kind
        self.expanded = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if kind == "chevron":
            self.setFixedSize(14, 20)
            self.setProperty("settingsEngineGlyph", "chevron")
        elif kind in ("shield", "info"):
            self.setFixedSize(20, 20)
            self.setProperty("settingsEngineGlyph", "boundary")
        else:
            self.setFixedSize(38, 38)
            self.setProperty("settingsEngineGlyph", "icon")
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

    def paintEvent(self, event):
        if self.kind not in ("chevron", "shield", "info"):
            super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().windowText().color(), 1.7,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        if self.kind == "chevron":
            points = [(2, 12), (7, 7), (12, 12)] if self.expanded else [(2, 7), (7, 12), (12, 7)]
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        elif self.kind == "update":
            painter.drawLine(19, 9, 19, 22)
            painter.drawPolyline(QPolygonF([QPointF(14, 17), QPointF(19, 22), QPointF(24, 17)]))
            painter.drawPolyline(QPolygonF([QPointF(11, 22), QPointF(11, 28), QPointF(27, 28), QPointF(27, 22)]))
        elif self.kind == "rollback":
            painter.drawEllipse(10, 10, 18, 18)
            painter.drawPolyline(QPolygonF([QPointF(19, 14), QPointF(19, 19), QPointF(23, 21)]))
        elif self.kind == "shield":
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in
                ((10, 1), (17, 4), (17, 10), (14, 16), (10, 19), (6, 16), (3, 10), (3, 4))]))
            painter.drawPolyline(QPolygonF([QPointF(6, 10), QPointF(9, 13), QPointF(14, 7)]))
        else:
            painter.drawEllipse(2, 2, 16, 16)
            painter.drawLine(10, 9, 10, 14)
            painter.drawPoint(10, 6)


class _FoldHeader(QToolButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class EngineMaintenanceFold(QFrame):
    """A persistent page child: hiding its body never destroys its controls."""

    def __init__(self, parent: QWidget, original: QWidget, *, title: str,
                 subtitle: str, context: str, kind: str, boundary_title: str, boundary: str):
        super().__init__(parent)
        self.setObjectName("settingsEngineFold")
        self.setProperty("settingsEngineFold", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        root = QVBoxLayout(self)
        if kind == "rollback":
            root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = _FoldHeader(self)
        self.header.setObjectName("settingsEngineFoldHeader")
        self.header.setCheckable(True)
        self.header.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.header.setAccessibleName(title)
        self.header.setFixedHeight(68)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        line = QHBoxLayout(self.header)
        line.setContentsMargins(20, 8, 28, 8)
        line.setSpacing(14)
        self.arrow = _FoldGlyph("chevron", self.header)
        line.addWidget(_FoldGlyph(kind, self.header))
        caption = QWidget(self.header)
        caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        captions = QVBoxLayout(caption)
        captions.setContentsMargins(0, 0, 0, 0)
        captions.setSpacing(3)
        self.title_label = _text(title, caption, "title")
        self.subtitle_label = _text(subtitle, caption)
        captions.addWidget(self.title_label)
        captions.addWidget(self.subtitle_label)
        line.addWidget(caption, 1)
        self.header.setToolTip(context)
        line.addWidget(self.arrow)
        root.addWidget(self.header)

        self.body = QWidget(self)
        self.body.setObjectName("settingsEngineFoldBody")
        body = QVBoxLayout(self.body)
        if kind == "rollback":
            body.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        body.setContentsMargins(20, 20, 20, 20)
        body.setSpacing(16)
        original.setParent(self.body)
        original.setProperty("settingsEngineOriginal", True)
        original.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        body.addWidget(original)
        original.show()
        self.original = original

        boundary_frame = QFrame(self.body)
        boundary_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        boundary_frame.setObjectName("settingsEngineBoundary")
        boundary_layout = QHBoxLayout(boundary_frame)
        boundary_layout.setContentsMargins(14, 12, 14, 12)
        boundary_layout.setSpacing(10)
        self.boundary_glyph = _FoldGlyph("shield" if kind == "update" else "info", boundary_frame)
        boundary_layout.addWidget(self.boundary_glyph, 0, Qt.AlignmentFlag.AlignTop)
        boundary_text = QVBoxLayout()
        boundary_text.setSpacing(3)
        boundary_text.addWidget(_text(boundary_title, boundary_frame, "strong", wrap=True))
        boundary_text.addWidget(_text(boundary, boundary_frame, wrap=True))
        boundary_layout.addLayout(boundary_text, 1)
        body.addWidget(boundary_frame)
        root.addWidget(self.body)
        self.body.hide()
        self.header.toggled.connect(self.set_expanded)
        self.set_expanded(False)

    def set_expanded(self, expanded: bool) -> None:
        if self.header.isChecked() != expanded:
            self.header.setChecked(expanded)
            return
        self.body.setVisible(expanded)
        self.arrow.expanded = expanded
        self.arrow.update()
        self.header.setAccessibleDescription("已展开，按空格或回车收起" if expanded else "已收起，按空格或回车展开")
        self.updateGeometry()


def _arrange_update(original: QWidget) -> None:
    grid = original.layout()
    label, path, choose = (grid.itemAtPosition(0, column).widget() for column in range(3))
    preview, apply = (grid.itemAtPosition(1, column).widget() for column in (1, 2))
    retained = []
    while grid.count():
        retained.append(grid.takeAt(0))
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(16)
    grid.addWidget(label, 0, 0)
    grid.addWidget(path, 0, 1)
    grid.addWidget(choose, 0, 2)
    grid.setColumnStretch(1, 1)
    actions = QWidget(original)
    actions.setProperty("settingsEngineUpdateActions", True)
    line = QHBoxLayout(actions)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(10)
    line.addWidget(preview)
    line.addWidget(apply)
    line.addWidget(_text("点击安装仍会重新预检，并弹出原确认框。", actions, wrap=False))
    line.addStretch(1)
    apply.setProperty("engineAction", "primary")
    grid.addWidget(actions, 1, 1, 1, 2)
    grid.addWidget(original.version_card.candidate, 2, 1, 1, 2)
    original._settings_engine_inner_items = retained


def _arrange_rollback(original: QWidget) -> None:
    layout = original.layout()
    controls = layout.itemAt(0).layout()
    buttons = [controls.itemAt(index).widget() for index in range(4)]
    usage_item = layout.takeAt(1)
    usage = usage_item.widget()
    retained = [usage_item]
    while controls.count():
        retained.append(controls.takeAt(0))
    controls.setSpacing(10)
    controls.addWidget(buttons[0])
    controls.addWidget(buttons[1])
    usage.setAlignment(Qt.AlignmentFlag.AlignCenter)
    controls.addWidget(usage, 1)
    controls.addWidget(buttons[2])
    controls.addWidget(buttons[3])
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    table = layout.itemAt(1).widget()
    layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    table.setShowGrid(False)
    table.setMouseTracking(True)
    table.setItemDelegate(HistoryDelegate(table))
    table.horizontalHeader().setFixedHeight(40)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.verticalHeader().setDefaultSectionSize(60)
    table.verticalHeader().hide()
    table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    table.setFixedHeight(168)

    def adjust_height():
        table.setFixedHeight(48 + 60 * max(2, min(table.rowCount(), 5)))
        if usage.text() == "尚未统计磁盘占用" or usage.text().endswith(" 个回退点"):
            usage.setText(f"{table.rowCount()} 个回退点")

    table.model().rowsInserted.connect(adjust_height)
    table.model().rowsRemoved.connect(adjust_height)
    buttons[0].setMinimumWidth(110)
    buttons[2].setMinimumWidth(138)
    buttons[3].setMinimumWidth(144)
    buttons[3].setProperty("engineAction", "primary")
    usage.setProperty("enginePart", "normal")
    table.setProperty("settingsEngineRollbackTable", True)
    help_row = QWidget(original)
    help_line = QHBoxLayout(help_row)
    help_line.setContentsMargins(0, 0, 0, 0)
    help_line.setSpacing(20)
    help_line.addWidget(_text("单击选择回退点；备注仍可双击编辑。", help_row, wrap=False))
    help_line.addStretch(1)
    help_line.addWidget(_text("长哈希与原因保留完整悬浮说明。", help_row, wrap=False))
    layout.addWidget(help_row)
    card = original.version_card
    history = QHBoxLayout(card.history_bar)
    history.setContentsMargins(16, 10, 16, 10)
    history.setSpacing(14)
    history.addWidget(EngineMark("clock", 22))
    history.addWidget(engine_label("历史记录", "bold"))
    history.addSpacing(38)
    history.addWidget(card.history_summary, 1)
    history.addWidget(card.history_toggle)
    layout.addWidget(card.history_bar)
    layout.addWidget(card.events)
    selected = QGridLayout(card.selected_bar)
    selected.setContentsMargins(2, 4, 12, 0)
    selected.setVerticalSpacing(10)
    selected.setHorizontalSpacing(18)
    selected.addWidget(separator(), 0, 0, 1, 3)
    selected.addWidget(card.selected_title, 1, 0)
    selected.addWidget(card.selection, 1, 1, 1, 2)
    selected.addWidget(card.package_title, 2, 0)
    selected.addWidget(card.package_name, 2, 1)
    selected.addWidget(card.point_toggle, 2, 2)
    selected.setColumnStretch(1, 1)
    layout.addWidget(card.selected_bar)
    layout.addWidget(card.point_info)
    original._settings_engine_inner_items = retained


def add_engine_maintenance_folds(page: QWidget, root, update: QLayoutItem,
                                 rollback: QLayoutItem) -> None:
    """Move the two original groups once; business signals stay untouched."""
    if hasattr(page, "_settings_engine_folds"):
        raise ValueError("设置页引擎维护折叠区已安装")
    update_widget, rollback_widget = update.widget(), rollback.widget()
    if update_widget is None or rollback_widget is None:
        raise ValueError("设置页缺少原更新或回退控件")
    _arrange_update(update_widget)
    _arrange_rollback(rollback_widget)
    section = QWidget(page)
    section.setProperty("settingsEngineSection", True)
    heading_line = QHBoxLayout(section)
    heading_line.setContentsMargins(2, 4, 2, 0)
    heading_line.setSpacing(20)
    section.setToolTip("两个区域可同时展开。正式 Volume 仍沿用当前引擎所在目录。")
    heading_line.addWidget(_text("引擎维护", section, "section"), 1)
    location = engine_label("设置    /    已保存的引擎路径", "key")
    location.setWordWrap(False)
    heading_line.addWidget(location)
    update_widget.version_card.section_heading = section
    root.addWidget(section)
    root.addWidget(update_widget.version_card)
    update_fold = EngineMaintenanceFold(
        page, update_widget, title="下载引擎更新", kind="update",
        subtitle="选择 ZIP，预检后确认安装", context="保留当前正式数据",
        boundary_title="永久保留唯一正式 Volume",
        boundary="更新包内的 Volume 安装时丢弃，不覆盖当前正式数据。更新前数据备份与旧引擎回退目录分别保留。",
    )
    rollback_fold = EngineMaintenanceFold(
        page, rollback_widget, title="历史引擎回退", kind="rollback",
        subtitle="查看历史引擎、备注与可回退状态", context="仅替换程序文件",
        boundary_title="回退程序，不恢复旧数据",
        boundary="当前正式 Volume 保持。回退前的数据完整备份与被换下的引擎是不同类别，沿用原保留规则。",
    )
    root.addWidget(update_fold)
    root.addWidget(rollback_fold)
    root.addWidget(_text("收起仅隐藏控件，不清空 ZIP、当前选择或已有结果，也不取消后台任务；任务取消仍走原活动中心入口。", page, wrap=True))
    # Retain the original QWidgetItem wrappers and existing child layouts.
    page._settings_engine_items = (update, rollback)
    page._settings_engine_folds = (update_fold, rollback_fold)


from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QFormLayout
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QGroupBox
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QSpinBox
from PySide6.QtWidgets import QTextEdit

def build_settings_page(owner, *, rollback_table_factory) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    warning = QLabel(
        "正式 Volume 始终由所选下载引擎 EXE 推导：DouK-Downloader.exe 取同级 Volume，"
        "旧版 main.exe 取 _internal\\Volume；不能单独选择另一份数据库或主档。"
        "Startup 自动快照保存三个 Volume 文件和三个观察 Data 文件，最多保留 20 份；"
        "只有手动完整备份和下载引擎更新前才复制整个 Volume。"
    )
    warning.setWordWrap(True)
    layout.addWidget(warning)
    box = QGroupBox("正式路径")
    grid = QGridLayout(box)
    owner.engine_edit = QLineEdit(owner.controller.config.engine_exe)
    owner.video_edit = QLineEdit(owner.controller.config.video_root)
    owner.index_edit = QLineEdit(owner.controller.config.index_root)
    owner.old_screenshot_edit = QLineEdit(owner.controller.config.old_screenshot_dir)
    for edit in (
        owner.engine_edit,
        owner.video_edit,
        owner.index_edit,
        owner.old_screenshot_edit,
    ):
        owner._mark_path_widget(edit)
    entries = (
        ("下载引擎 EXE", owner.engine_edit, owner._browse_engine),
        ("视频账号目录", owner.video_edit, lambda: owner._browse_dir(owner.video_edit)),
        ("索引目录", owner.index_edit, lambda: owner._browse_dir(owner.index_edit)),
        ("旧截图目录（仅迁移）", owner.old_screenshot_edit, lambda: owner._browse_dir(owner.old_screenshot_edit)),
    )
    for row, (label, edit, callback) in enumerate(entries):
        grid.addWidget(QLabel(label), row, 0)
        grid.addWidget(edit, row, 1)
        button = declare_button_role(QPushButton("选择"), 'secondary')
        button.clicked.connect(callback)
        owner._mark_path_widget(button)
        grid.addWidget(button, row, 2)
    registration_hint = QLabel("第一次接入 5.8 时，核对原始 ZIP 和已解压的程序文件。")
    registration_hint.setWordWrap(True)
    owner.engine_registration_button = owner._mark_path_widget(
        declare_button_role(QPushButton("首次登记 5.8 引擎"), 'secondary')
    )
    owner.engine_registration_button.setAccessibleDescription(registration_hint.text())
    owner.engine_registration_button.clicked.connect(owner._register_engine_installation)
    grid.addWidget(registration_hint, len(entries), 0, 1, 2)
    grid.addWidget(owner.engine_registration_button, len(entries), 2)
    layout.addWidget(box)

    startup_box = QGroupBox("Startup 观察数据恢复")
    startup_layout = QGridLayout(startup_box)
    startup_note = QLabel(
        "仅恢复观察名单、高水位和控制收据；正式 Volume 的恢复仍使用独立入口。"
        "恢复完成后会保持 blocked，并自动重新执行完整启动安全检查。"
    )
    startup_note.setWordWrap(True)
    startup_layout.addWidget(startup_note, 0, 0, 1, 4)
    owner.startup_snapshot_edit = QLineEdit()
    owner.startup_snapshot_edit.setPlaceholderText(
        "选择 Backups\\Startup\\<timestamp> 快照目录"
    )
    owner._mark_path_widget(owner.startup_snapshot_edit)
    owner.startup_snapshot_edit.textChanged.connect(
        owner._update_startup_restore_button
    )
    startup_layout.addWidget(QLabel("Startup 快照"), 1, 0)
    startup_layout.addWidget(owner.startup_snapshot_edit, 1, 1)
    owner.startup_snapshot_browse_button = declare_button_role(QPushButton("选择快照目录"), 'secondary')
    owner._mark_path_widget(owner.startup_snapshot_browse_button)
    owner.startup_snapshot_browse_button.clicked.connect(
        owner._browse_startup_snapshot
    )
    startup_layout.addWidget(owner.startup_snapshot_browse_button, 1, 2)
    owner.startup_snapshot_open_button = declare_button_role(QPushButton("打开 Startup 目录"), 'secondary')
    owner._mark_path_widget(owner.startup_snapshot_open_button)
    owner.startup_snapshot_open_button.clicked.connect(
        lambda: owner._open_path(owner.controller.paths.backups / "Startup")
    )
    startup_layout.addWidget(owner.startup_snapshot_open_button, 1, 3)
    owner.startup_snapshot_restore_button = declare_button_role(QPushButton("恢复观察数据"), 'secondary')
    owner._mark_path_widget(owner.startup_snapshot_restore_button)
    owner.startup_snapshot_restore_button.clicked.connect(
        owner._restore_startup_snapshot
    )
    startup_layout.addWidget(owner.startup_snapshot_restore_button, 2, 1)
    layout.addWidget(startup_box)

    task_box = QGroupBox("下载与任务后续动作默认值")
    form = QFormLayout(task_box)
    form.setVerticalSpacing(12)
    form.setHorizontalSpacing(22)
    owner.setting_batch_accounts = owner._spin(1, 100000, owner.controller.config.batch_accounts)
    owner.setting_rest_seconds = owner._spin(0, 86400, owner.controller.config.rest_seconds)
    for spin in (owner.setting_batch_accounts, owner.setting_rest_seconds):
        spin.setProperty("engineDefault", True)
        spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    owner.setting_screenshot_mode = owner._post_combo(owner.controller.config.screenshot_post_mode)
    owner.setting_index_mode = owner._post_combo(owner.controller.config.index_post_mode)
    owner.setting_cleanup = QCheckBox("刷新索引后再次扫描并重试清理")
    owner.setting_cleanup.setChecked(owner.controller.config.cleanup_after_index)
    owner.setting_cleanup.setToolTip(
        "刷新已自动清理；此选项会额外运行独立清理，用于复查或重试失败项。"
    )
    for key, spin, hint in (("每批账号数", owner.setting_batch_accounts, "1 – 100,000"),
                            ("暂停秒数", owner.setting_rest_seconds, "0 – 86,400 秒")):
        line = QHBoxLayout()
        line.setSpacing(16)
        line.addWidget(spin, 1)
        limits = engine_label(hint)
        limits.setMinimumWidth(120)
        line.addWidget(limits)
        caption = engine_label(key, "strong")
        caption.setBuddy(spin)
        form.addRow(caption, line)
    form.addRow("默认截图归档", owner.setting_screenshot_mode)
    form.addRow("默认索引刷新", owner.setting_index_mode)
    form.addRow("默认清理复查", owner.setting_cleanup)
    layout.addWidget(task_box)
    note = QLabel(
        "兼容版下载引擎会读取这里的批次和暂停数值；旧版仍按自身内置值运行。"
    )
    note.setWordWrap(True)
    layout.addWidget(note)
    owner.path_save_button = owner._mark_path_widget(
        declare_button_role(QPushButton("仅保存正式路径并重新检查"), 'secondary')
    )
    owner.path_save_button.clicked.connect(owner._save_paths)
    layout.addWidget(owner.path_save_button)
    owner.settings_save_button = declare_button_role(QPushButton("保存全部设置并重新验证正式数据"), 'primary')
    owner.settings_save_button.clicked.connect(owner._save_settings)
    layout.addWidget(owner.settings_save_button)

    update_box = QGroupBox("下载引擎安全更新（永久保留唯一正式 Volume）")
    update_grid = QGridLayout(update_box)
    owner.engine_version_card = EngineVersionCard(owner)
    update_box.version_card = owner.engine_version_card
    owner.engine_update_zip = QLineEdit()
    owner.engine_update_zip.textChanged.connect(owner.engine_version_card.candidate.hide)
    owner.engine_update_zip.setPlaceholderText("选择 GitHub Actions 生成的 Windows X64 ZIP")
    update_grid.addWidget(QLabel("新下载引擎 ZIP"), 0, 0)
    update_grid.addWidget(owner.engine_update_zip, 0, 1)
    browse_update = declare_button_role(QPushButton("选择"), 'secondary')
    browse_update.clicked.connect(owner._browse_engine_update)
    update_grid.addWidget(browse_update, 0, 2)
    preview_update = declare_button_role(QPushButton("只读预检更新包"), 'secondary')
    owner.engine_update_preview_button = preview_update
    preview_update.clicked.connect(owner._preview_engine_update)
    apply_update = declare_button_role(QPushButton("备份并安全安装"), 'secondary')
    owner.engine_update_apply_button = apply_update
    apply_update.clicked.connect(owner._apply_engine_update)
    update_grid.addWidget(preview_update, 1, 1)
    update_grid.addWidget(apply_update, 1, 2)
    layout.addWidget(update_box)

    rollback_box = QGroupBox("回退到历史引擎")
    rollback_layout = QVBoxLayout(rollback_box)
    rollback_box.version_card = owner.engine_version_card
    rollback_controls = QHBoxLayout()
    owner.engine_rollback_refresh_button = declare_button_role(QPushButton("刷新列表"), 'secondary')
    owner.engine_rollback_refresh_button.clicked.connect(owner._refresh_engine_rollbacks)
    rollback_controls.addWidget(owner.engine_rollback_refresh_button)
    owner.engine_rollback_usage_cancel_button = declare_button_role(QPushButton("取消统计"), 'secondary')
    owner.engine_rollback_usage_cancel_button.clicked.connect(
        owner._cancel_engine_rollback_usage
    )
    owner.engine_rollback_usage_cancel_button.setEnabled(False)
    rollback_controls.addWidget(owner.engine_rollback_usage_cancel_button)
    owner.engine_rollback_preview_button = declare_button_role(QPushButton("预检回退点"), 'secondary')
    owner.engine_rollback_preview_button.clicked.connect(owner._preview_engine_rollback)
    rollback_controls.addWidget(owner.engine_rollback_preview_button)
    owner.engine_rollback_apply_button = declare_button_role(QPushButton("执行回退"), 'primary')
    owner.engine_rollback_apply_button.clicked.connect(owner._apply_engine_rollback)
    rollback_controls.addWidget(owner.engine_rollback_apply_button)
    rollback_controls.addStretch()
    rollback_layout.addLayout(rollback_controls)
    owner.engine_rollback_usage_label = QLabel("尚未统计磁盘占用")
    owner.engine_rollback_usage_label.setWordWrap(True)
    rollback_layout.addWidget(owner.engine_rollback_usage_label)
    owner.engine_rollback_table = rollback_table_factory(0, 7, owner)
    owner.engine_rollback_table.setObjectName("engineRollbackTable")
    owner.engine_rollback_table.setHorizontalHeaderLabels(
        (
            "换下时间",
            "操作结果",
            "回退目标",
            "主程序大小",
            "主程序 SHA-256",
            "备注",
            "状态",
        )
    )
    owner.engine_rollback_table.setEditTriggers(
        QAbstractItemView.EditTrigger.DoubleClicked
        | QAbstractItemView.EditTrigger.EditKeyPressed
    )
    owner.engine_rollback_table.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    owner.engine_rollback_table.setSelectionMode(
        QAbstractItemView.SelectionMode.SingleSelection
    )
    rollback_header = owner.engine_rollback_table.horizontalHeader()
    rollback_header.setStretchLastSection(False)
    rollback_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    rollback_header.setMinimumSectionSize(84)
    rollback_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    rollback_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    owner.engine_rollback_table.setColumnWidth(0, 124)
    owner.engine_rollback_table.setColumnWidth(1, 86)
    owner.engine_rollback_table.setColumnWidth(2, 120)
    owner.engine_rollback_table.setColumnWidth(3, 108)
    owner.engine_rollback_table.setColumnWidth(4, 124)
    owner.engine_rollback_table.setColumnWidth(6, 180)
    owner.engine_rollback_table.itemSelectionChanged.connect(
        owner._update_engine_rollback_buttons
    )
    owner.engine_rollback_table.currentCellChanged.connect(
        lambda row, *_: owner.engine_version_card.show_point(
            owner._engine_rollback_points[row] if 0 <= row < len(owner._engine_rollback_points) else None
        )
    )
    owner.engine_rollback_table.itemChanged.connect(
        owner._save_engine_rollback_note
    )
    rollback_layout.addWidget(owner.engine_rollback_table)
    layout.addWidget(rollback_box)
    owner.settings_output = QTextEdit()
    owner.settings_output.setReadOnly(True)
    layout.addWidget(owner.settings_output, 1)
    return page
