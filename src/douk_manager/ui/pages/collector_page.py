"""Collector's approved three-card presentation using the original controls."""
from __future__ import annotations

from ..widgets.buttons import declare_button_role
import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QFileSystemWatcher, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from ...activity_reasons import GateReason
from ...startup import StartupState
from ..icons import vector_icon
from ..label_updates import set_label_text
from .collector_presentation import project_receipt, project_service


from ..widgets.session_log_view import SessionLogSurface

def bind_collector_owner(page, owner):
    page._collector_owner = weakref.ref(owner)
    page.setProperty("collectorPage", True)


def _property(widget, name, value):
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _label(text="", role="body", *, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("collectorText", role)
    widget.setWordWrap(wrap)
    widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    return widget


def _row(*widgets, spacing=8):
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    return holder


class _Mark(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("collectorMark", True)
        self.setFixedSize(24, 24)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.palette().color(QPalette.ColorRole.WindowText), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawEllipse(2, 2, 19, 19)
        tone = self.property("collectorTone")
        if tone == "success":
            painter.drawLine(QPointF(7, 12), QPointF(10, 15))
            painter.drawLine(QPointF(10, 15), QPointF(16, 8))
        elif tone in ("warning", "danger"):
            painter.drawLine(QPointF(12, 7), QPointF(12, 12))
            painter.drawPoint(QPointF(12, 16))
        else:
            painter.drawLine(QPointF(8, 12), QPointF(16, 12))


class _Fold(QWidget):
    def __init__(self, title, content, parent=None):
        super().__init__(parent)
        self.toggle = declare_button_role(QToolButton(self), 'secondary')
        self.toggle.setText(title)
        self.toggle.setProperty("collectorFold", True)
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.content = content
        self.content.setParent(self)
        self.content.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.toggle)
        layout.addWidget(self.content)
        self.toggle.toggled.connect(self._changed)

    def _changed(self, checked):
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.content.setVisible(checked)
        self.updateGeometry()


class CollectorPagePresenter(QObject):
    def __init__(self, page, root, items, owner):
        super().__init__(page)
        self.page = page
        self.owner = weakref.ref(owner)
        self._built = False
        self._binding = None
        self._manual_check = None
        self._last_receipt_view = None
        self._icon_color = None
        self._retained_items = list(items)
        self._watcher = QFileSystemWatcher(self)
        self._read_timer = QTimer(self)
        self._read_timer.setSingleShot(True)
        self._read_timer.timeout.connect(self._read_receipts)
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.timeout.connect(self.sync)
        self._watcher.fileChanged.connect(self._schedule_read)
        page.installEventFilter(self)
        intro, paths, actions, output, *tail = items
        self._old_items = []
        buttons = []
        action_layout = actions.layout()
        while action_layout.count():
            item = action_layout.takeAt(0)
            self._old_items.append(item)
            if isinstance(item.widget(), QPushButton):
                buttons.append(item.widget())
        if len(buttons) != 6:
            raise ValueError("collector original six-control contract changed")
        self.migrate, self.start, self.stop, self.export, self.open_data, self.open_inbox = buttons
        self.output = output.widget()
        self.paths = paths.widget()
        self.paths.setWordWrap(True)
        self.paths.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        page._collector_presenter = self
        owner._collector_page_presenter = self
        intro.widget().setProperty("legacyBanner", True)
        intro.widget().setProperty("legacyBannerKind", "info")
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        root.addWidget(intro.widget())
        self.notice = _label("", "notice", wrap=True)
        self.notice.setObjectName("modernCollectorPageNotice")
        self.notice.setProperty("collectorTone", "warning")
        root.addWidget(self.notice)
        top = QWidget(page)
        top.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        top.setObjectName("modernCollectorTop")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(18)
        top_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.service_card, service, header = self._card("采集服务", 1, "modernCollectorService")
        self.service_badge = _label("", "badge")
        header.addWidget(self.service_badge)
        overview = QWidget()
        overview_layout = QHBoxLayout(overview)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        text = QWidget()
        text_layout = QVBoxLayout(text)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(4)
        self.service_title = _label("", "strong")
        self.service_description = _label("", "secondary", wrap=True)
        text_layout.addWidget(self.service_title)
        text_layout.addWidget(self.service_description)
        overview_layout.addWidget(text, 1)
        self.endpoint = _label(f"127.0.0.1 : {owner.controller.config.collector_port}", "endpoint")
        overview_layout.addWidget(self.endpoint)
        service.addWidget(overview)
        self.check = self._button("检查服务状态", "tertiary")
        self.check.clicked.connect(owner._check_collector_page_service)
        owner.collector_check_button = self.check
        controls = _row(self.start, self.stop)
        controls.layout().addStretch(1)
        controls.layout().addWidget(self.check)
        service.addWidget(controls)
        self.health = _label("", "hint", wrap=True)
        service.addWidget(self.health)
        session_note = _label("服务由当前管理器会话持有，关闭管理器时按原流程停止。", "note", wrap=True)
        service.addWidget(session_note)
        self.path_fold = _Fold("正式写入位置", self.paths)
        service.addWidget(self.path_fold)
        directories = _row(self.open_data, self.open_inbox)
        directories.layout().addStretch(1)
        service.addWidget(directories)
        self.output.setObjectName("modernCollectorServiceOutput")
        self.output.setProperty("legacyFillAvailable", False)
        self.output.setProperty("legacyOutput", False)
        self.output.setMinimumHeight(72)
        self.output.setMaximumHeight(216)
        self.output.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.log_surface = SessionLogSurface(self.output, "collector")
        self.output_fold = _Fold("服务输出 · 本次会话反馈", self.log_surface)
        service.addWidget(self.output_fold)
        maintenance = QWidget()
        maintenance.setObjectName("modernCollectorMaintenance")
        maintenance_layout = QHBoxLayout(maintenance)
        maintenance_layout.setContentsMargins(0, 14, 0, 0)
        maintenance_text = QWidget()
        maintenance_text_layout = QVBoxLayout(maintenance_text)
        maintenance_text_layout.setContentsMargins(0, 0, 0, 0)
        maintenance_text_layout.setSpacing(3)
        maintenance_text_layout.addWidget(_label("旧资料迁移", "bodyStrong"))
        self.migration_hint = _label("", "hint", wrap=True)
        maintenance_text_layout.addWidget(self.migration_hint)
        maintenance_layout.addWidget(maintenance_text, 1)
        maintenance_layout.addWidget(self.migrate)
        service.addWidget(maintenance)
        self.script_card, script, script_header = self._card("浏览器脚本", 2, "modernCollectorScript")
        script_header.addWidget(_label("在浏览器中使用", "hint"))
        script.addWidget(_label("服务启动后，在抖音主页中使用油猴脚本采集。", "secondary", wrap=True))
        for number, title, description in (
            (1, "导出油猴脚本", "导出文件后，管理器按原流程打开所在目录。"),
            (2, "在浏览器油猴中安装", "使用导出的脚本文件安装或更新。"),
            (3, "打开账号主页，执行采集", "结果仍在浏览器反馈，管理器回执单独核对。"),
        ):
            step = QWidget()
            step_layout = QHBoxLayout(step)
            step_layout.setContentsMargins(0, 5, 0, 5)
            step_layout.setSpacing(12)
            marker = _label(str(number), "step")
            marker.setFixedSize(24, 24)
            marker.setAlignment(Qt.AlignmentFlag.AlignCenter)
            step_layout.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)
            words = QWidget()
            words_layout = QVBoxLayout(words)
            words_layout.setContentsMargins(0, 0, 0, 0)
            words_layout.setSpacing(4)
            words_layout.addWidget(_label(title, "bodyStrong"))
            words_layout.addWidget(_label(description, "secondary", wrap=True))
            step_layout.addWidget(words, 1)
            script.addWidget(step)
        script.addWidget(self.export, 0, Qt.AlignmentFlag.AlignLeft)
        script.addWidget(_label("管理器无法直接判断浏览器是否已安装脚本。", "hint", wrap=True))
        script_footer = QFrame()
        script_footer.setObjectName("modernCollectorScriptFooter")
        footer_layout = QVBoxLayout(script_footer)
        footer_layout.setContentsMargins(0, 16, 0, 0)
        footer_layout.setSpacing(6)
        footer_layout.addWidget(_label("采集结果在下方核对", "bodyStrong"))
        footer_layout.addWidget(_label("双文件写入与截图保存分别显示；服务运行中不代表账号已写入。", "secondary", wrap=True))
        script.addWidget(script_footer)
        top_layout.addWidget(self.service_card, 112)
        top_layout.addWidget(self.script_card, 100)
        root.addWidget(top)
        self.receipt_card, receipt, receipt_header = self._card("写入回执", 3, "modernCollectorReceipt")
        session_badge = _label("本会话", "badge")
        receipt_header.insertWidget(2, session_badge)
        self.log = self._button("打开采集日志", "tertiary")
        self.log.clicked.connect(owner._open_collector_page_log)
        owner.collector_log_button = self.log
        receipt_header.addWidget(self.log)
        self.empty = QWidget()
        empty_layout = QHBoxLayout(self.empty)
        empty_layout.setContentsMargins(0, 8, 0, 8)
        empty_layout.setSpacing(16)
        empty_mark = _label("i", "emptyMark")
        empty_mark.setFixedSize(36, 36)
        empty_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_mark, 0, Qt.AlignmentFlag.AlignTop)
        empty_text = QWidget()
        empty_text_layout = QVBoxLayout(empty_text)
        empty_text_layout.setContentsMargins(0, 0, 0, 0)
        empty_text_layout.setSpacing(6)
        empty_text_layout.addWidget(_label("本会话暂无回执", "strong"))
        empty_text_layout.addWidget(_label("采集后，在这里核对 JSON、Excel 的写入及复读结果，以及截图是否保存。", "secondary", wrap=True))
        empty_text_layout.addWidget(_label("暂无回执不能说明上次采集失败；需要核对历史结果时，可查看采集日志。", "hint", wrap=True))
        empty_layout.addWidget(empty_text, 1)
        receipt.addWidget(self.empty)
        self.receipt_content = QWidget()
        content = QVBoxLayout(self.receipt_content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(12)
        self.account = _label("", "badge")
        self.receipt_title = _label("", "strong")
        self.received = _label("", "hint")
        receipt_summary = _row(self.account, self.receipt_title, spacing=10)
        receipt_summary.layout().addStretch(1)
        receipt_summary.layout().addWidget(self.received)
        content.addWidget(receipt_summary)
        self.caption = _label("", "secondary", wrap=True)
        content.addWidget(self.caption)
        self.tiles = []
        tile_row = QWidget()
        tile_layout = QHBoxLayout(tile_row)
        tile_layout.setContentsMargins(0, 0, 0, 0)
        tile_layout.setSpacing(14)
        for _ in range(3):
            tile = QFrame()
            tile.setObjectName("modernCollectorResultTile")
            tile_box = QVBoxLayout(tile)
            tile_box.setContentsMargins(16, 16, 16, 16)
            tile_box.setSpacing(8)
            label = _label("", "bodyStrong")
            mark = _Mark(tile)
            label_row = _row(label)
            label_row.layout().addStretch(1)
            label_row.layout().addWidget(mark)
            title = _label("", "resultStrong", wrap=True)
            description = _label("", "secondary", wrap=True)
            tile_box.addWidget(label_row)
            tile_box.addWidget(title)
            tile_box.addWidget(description)
            self.tiles.append((label, mark, title, description))
            tile_layout.addWidget(tile, 1)
        content.addWidget(tile_row)
        self.receipt_notice = _label("", "notice", wrap=True)
        self.receipt_notice.setObjectName("modernCollectorReceiptNotice")
        content.addWidget(self.receipt_notice)
        detail_content = QWidget()
        detail_layout = QVBoxLayout(detail_content)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(8)
        self.positions = _label("", "body", wrap=True)
        self.positions.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.evidence = QTextEdit()
        self.evidence.setReadOnly(True)
        self.evidence.setObjectName("modernCollectorReceiptEvidence")
        self.evidence.setMinimumHeight(72)
        self.evidence.setMaximumHeight(216)
        detail_layout.addWidget(self.positions)
        detail_layout.addWidget(self.evidence)
        self.receipt_fold = _Fold("查看回执详情", detail_content)
        content.addWidget(self.receipt_fold)
        receipt.addWidget(self.receipt_content)
        root.addWidget(self.receipt_card)
        root.addWidget(_label("回执显示不会重新执行采集，也不会自动补截或归档截图。", "hint", wrap=True))
        for item in tail:
            if item.widget() is not None:
                root.addWidget(item.widget())
        self.output.textChanged.connect(self._schedule_sync)
        self._built = True
        self.sync()

    def _card(self, title, number, name):
        card = QFrame(self.page)
        card.setObjectName(name)
        card.setProperty("legacySectionCard", True)
        card.setProperty("collectorCard", True)
        if number in (1, 2):
            card.setProperty("legacyMatchRowHeight", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        if number in (1, 2):
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        header_frame = QFrame(card)
        header_frame.setObjectName("modernCollectorCardHeader")
        header = QHBoxLayout(header_frame)
        header.setContentsMargins(20, 18, 20, 18)
        header.setSpacing(10)
        marker = _label(str(number), "sectionNumber")
        marker.setFixedSize(24, 24)
        marker.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading = _label(title, "cardTitle")
        heading.setProperty("legacySectionTitle", True)
        header.addWidget(marker)
        header.addWidget(heading)
        header.addStretch(1)
        layout.addWidget(header_frame)
        body = QWidget(card)
        box = QVBoxLayout(body)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(12)
        if number in (1, 2):
            box.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(body)
        return card, box, header

    def _button(self, text, role):
        button = declare_button_role(QPushButton(text, self.page), role)
        button.setProperty("legacyModernized", True)
        button.setProperty("legacyRole", role)
        return button

    def finish_geometry(self):
        if not isValid(self.page):
            return
        self.page.setMinimumWidth(0)
        for card in (self.service_card, self.script_card, self.receipt_card):
            match_row = bool(card.property("legacyMatchRowHeight"))
            card.setSizePolicy(QSizePolicy.Policy.Expanding,
                               QSizePolicy.Policy.Expanding if match_row else QSizePolicy.Policy.Maximum)
            card.setProperty("legacyCompactGeometry", not match_row)
        self.sync()

    def _schedule_sync(self, *_):
        if isValid(self) and self._built and isValid(self.page):
            self._sync_timer.start(0)

    def _schedule_read(self, *_):
        if isValid(self) and self._built and isValid(self.page) and self._binding and not self._read_timer.isActive():
            self._read_timer.start(120)

    def _observation(self, read=False):
        if not isValid(self):
            return None
        owner = self.owner()
        if owner is None or not isValid(owner):
            return None
        method = getattr(owner.controller, "collector_observation_snapshot", None)
        value = method(read=read) if callable(method) else {}
        return value if isinstance(value, dict) else {}

    def stop_observing(self):
        if not isValid(self):
            return
        self._read_timer.stop()
        self._sync_timer.stop()
        paths = self._watcher.files()
        if paths:
            self._watcher.removePaths(paths)
        self._binding = None

    def _read_receipts(self):
        if not isValid(self):
            return
        owner = self.owner()
        if owner is None or not isValid(owner) or not isValid(self.page) or owner.controller.startup_state is StartupState.CLOSING:
            return
        old_binding = self._binding
        value = self._observation(read=True)
        if value is not None and old_binding == value.get("binding"):
            self.sync(value)
            # One read is capped at 64 KiB. Continue pending bytes on a later event.
            reader = getattr(owner.controller.collector, "_receipt_log", None)
            if reader is not None and old_binding == (reader.session, reader.path):
                try:
                    pending = reader.path.stat().st_size > reader.offset
                except OSError:
                    pending = False
                if pending:
                    self._schedule_read()

    def check_finished(self, value):
        if isValid(self) and isValid(self.page) and isinstance(value, dict):
            self._manual_check = value
            self.sync()

    def sync(self, observation=None):
        owner = self.owner()
        if not isValid(self) or not self._built or owner is None or not isValid(owner) or not isValid(self.page):
            return
        value = observation if isinstance(observation, dict) else self._observation()
        if value is None:
            return
        state = getattr(owner.controller.startup_state, "value", "")
        if state == "CLOSING":
            self.stop_observing()
        else:
            binding = value.get("binding")
            if binding != self._binding:
                self.stop_observing()
                self._binding = binding
                self._manual_check = None
                if binding and Path(binding[1]).is_file():
                    self._watcher.addPath(str(binding[1]))
                    self._schedule_read()
        bindings = getattr(owner, "_background_bindings", {}).values()
        resources, types = set(), []
        for binding in bindings:
            resources.update(binding.spec.resource_keys)
            types.append(binding.spec.task_type)
        view = project_service(value, state, busy_resources=resources, busy_types=types, check=self._manual_check)
        set_label_text(self.service_title, view["title"])
        set_label_text(self.service_description, view["description"])
        set_label_text(self.service_badge, view["badge"])
        _property(self.service_badge, "collectorTone", view["tone"])
        set_label_text(self.health, view["health"])
        set_label_text(self.migration_hint, view["migration_hint"])
        set_label_text(self.notice, view["notice"])
        self.notice.setVisible(bool(view["notice"]))
        for button, key, reason in ((self.start, "start", "当前服务状态、正式数据或相关资源不允许启动。"),
                                    (self.stop, "stop", "当前没有可停止的空闲受管采集服务。"),
                                    (self.migrate, "migrate", view["migration_hint"]),
                                    (self.check, "check", "当前状态不可检查，或服务操作尚未结束。")):
            owner._set_activity_gate(button, bool(view[key]), GateReason(reason, "请先完成前置操作，再回原入口手动重试。"))
        _property(self.start, "legacyRole", "primary" if view["start"] else "secondary")
        _property(self.stop, "legacyRole", "secondary")
        owner._set_activity_gate(self.log, state != "CLOSING", GateReason("管理器正在关闭。", "请等待关闭完成。"))
        color = self.page.palette().color(QPalette.ColorRole.WindowText).name()
        if color != self._icon_color:
            for button, icon in ((self.open_data, "folder"), (self.open_inbox, "image"),
                                 (self.export, "download"), (self.check, "refresh"), (self.log, "clipboard")):
                button.setIcon(vector_icon(icon, color=color, size=16))
            self._icon_color = color
        receipt = value.get("receipt")
        self.render_receipt(receipt if isinstance(receipt, dict) else dict(latest=None, problem=""))

    def render_receipt(self, snapshot):
        if not isValid(self) or not isValid(self.page):
            return
        view = project_receipt(snapshot)
        if view == self._last_receipt_view:
            return
        self._last_receipt_view = view
        self.empty.setVisible(view["empty"])
        self.receipt_content.setVisible(not view["empty"])
        if view["empty"]:
            return
        self.account.setText(view["number"])
        self.receipt_title.setText(view["title"])
        _property(self.receipt_title, "collectorTone", view["tone"])
        self.received.setText(view["received"])
        self.caption.setText(view["caption"])
        for widgets, result in zip(self.tiles, view["tiles"]):
            label, mark, title, description = widgets
            label.setText(result["label"])
            _property(mark, "collectorTone", result["tone"])
            title.setText(result["title"])
            description.setText(result["description"])
        self.receipt_notice.setText(view["notice"])
        self.receipt_notice.setVisible(bool(view["notice"]))
        _property(self.receipt_notice, "collectorTone", "warning" if view["tone"] == "success" else view["tone"])
        self.positions.setText(f"操作：正式采集\n记录位置：{view['position']}\nExcel位置：{view['excel']}\n恢复 / 备份说明：{view['recovery']}")
        self.evidence.setPlainText(view["evidence"])

    def eventFilter(self, watched, event):
        if self._built and event.type() in (QEvent.Type.PaletteChange, QEvent.Type.Show):
            self._schedule_sync()
        return False


def reflow_collector_page(page, root, items):
    if len(items) < 4:
        raise ValueError("collector original layout contract changed")
    owner_ref = getattr(page, "_collector_owner", None)
    owner = owner_ref() if callable(owner_ref) else None
    if owner is None:
        raise ValueError("collector page has no original owner")
    CollectorPagePresenter(page, root, items, owner)


def finish_collector_page(wrapper):
    presenter = getattr(wrapper.legacy_page, "_collector_presenter", None)
    if presenter is not None:
        presenter.finish_geometry()


def build_collector_page(owner) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    text = QLabel(
        "管理器内置原采集器服务并保持油猴接口、端口8765和固定令牌兼容。采集器直接写唯一正式主档，不复制第二份主档。"
    )
    text.setWordWrap(True)
    layout.addWidget(text)
    owner.collector_path_label = QLabel()
    owner.collector_path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(owner.collector_path_label)
    buttons = QHBoxLayout()
    for text, callback, role in (
        ("迁移旧Excel/分类/截图", owner._migrate_collector, 'secondary'),
        ("启动采集服务", owner._start_collector, 'primary'),
        ("停止采集服务", owner._stop_collector, 'danger'),
        ("导出油猴脚本", owner._export_userscript, 'secondary'),
        ("打开采集数据目录", lambda: owner._open_path(owner.controller.paths.collector_data), 'secondary'),
        ("打开截图收件箱", lambda: owner._open_path(owner.controller.paths.screenshot_inbox), 'secondary'),
    ):
        button = declare_button_role(QPushButton(text), role)
        button.clicked.connect(callback)
        if text == "迁移旧Excel/分类/截图":
            owner.collector_migrate_button = button
        elif text == "启动采集服务":
            owner.collector_start_button = button
        elif text == "停止采集服务":
            owner.collector_stop_button = button
        buttons.addWidget(button)
    buttons.addStretch()
    layout.addLayout(buttons)
    owner.collector_output = QTextEdit()
    owner.collector_output.setReadOnly(True)
    layout.addWidget(owner.collector_output, 1)
    return page
