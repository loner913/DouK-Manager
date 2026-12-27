"""Settings-only presentation and lifecycle of installation verification."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QProgressBar,
)
from douk_manager.background import TaskSpec
from douk_manager.core.engine_update import RollbackApplyGate, rollback_can_apply
from douk_manager.core.engine_versions import (
    Verification, archive_build, target_build, verify,
)
from douk_manager.startup import StartupState
from ..engine_style import EngineMark
from ..widgets.buttons import declare_button_role


def separator(vertical=False):
    rule = QFrame()
    rule.setProperty("engineLine", True)
    if vertical:
        rule.setFixedSize(1, 46)
    else:
        rule.setFixedHeight(1)
    return rule


def part(item, role):
    item.setProperty("enginePart", role)
    item.style().unpolish(item)
    item.style().polish(item)


def label(text="", role="normal"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setProperty("enginePart", role)
    item.setWordWrap(True)
    item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return item


def details(build):
    if not build:
        return "版本来源未知"
    return (f"构建 {build.label}    运行 {build.run}\n提交 {build.commit}\n"
            f"原包 SHA-256  {build.archive}")


def describe_point(point):
    target = target_build(point)
    incoming = archive_build(point.archive_sha256)
    source = "更新时换下" if point.origin.value == "ROLLBACK" else "回退时换下"
    info = [f"回退目标  {target.label if target else '版本未知'}    ·    {source}    {point.stamp}"]
    if target:
        info.append(details(target))
    if point.archive_name or point.archive_sha256:
        info.append(f"当时的更新包  {incoming.label if incoming else '版本未知'}    "
                    f"{point.archive_name or '无记录'}\n更新包 SHA-256  {point.archive_sha256 or '无记录'}")
    info.append(f"主程序 SHA-256  {point.observed_main_sha256 or '不可用'}")
    return "\n".join(info)


def disclosure(title, content):
    button = declare_button_role(QPushButton(title), "tertiary")
    # A mouse click here must not clear the rollback table's focused selection.
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    button.setProperty("engineAction", "link")
    button.setCheckable(True)
    button.toggled.connect(content.setVisible)
    button.toggled.connect(lambda opened: button.setText("收起详情  ︿" if opened else title))
    button.hide()
    return button


class InstallationToggle(QPushButton):
    """The compact status cards and the installed build use different chevrons."""
    direction = "down"

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(self.width() - 11, self.height() / 2)
            painter.rotate({"right": 0, "down": 90, "up": -90}[self.direction])
            painter.setPen(QPen(self.palette().buttonText().color(), 1.8, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawLine(-2, -5, 3, 0)
            painter.drawLine(3, 0, -2, 5)


class EngineVersionCard(QFrame):
    def __init__(self, owner):
        super().__init__()
        self.setObjectName("engineVersionCard")
        self.owner = owner
        self.service = None
        self.pending = False
        self.refresh_history = False
        self.running = False
        self.current = None
        self.last_check = ""
        self.dispatch = QTimer(self)
        self.dispatch.setSingleShot(True)
        self.dispatch.timeout.connect(self.start)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 19, 23, 19)
        layout.setSpacing(16)
        head = QHBoxLayout()
        head.setSpacing(16)
        self.compact_badge = label("", "bold")
        self.compact_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.compact_badge.setFixedSize(126, 28)
        head.addWidget(self.compact_badge)
        self.compact = QFrame()
        self.compact.setMinimumHeight(56)
        info = QVBoxLayout(self.compact)
        info.setContentsMargins(8, 2, 0, 2)
        info.setSpacing(5)
        self.reason = label("", "value")
        self.hint = label()
        info.addWidget(self.reason)
        info.addWidget(self.hint)
        head.addWidget(self.compact, 1)
        self.progress = QProgressBar()
        self.progress.setObjectName("engineCheckProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(152, 6)
        self.progress.hide()
        head.addWidget(self.progress)
        self.icon = EngineMark("chip", 48)
        head.addWidget(self.icon)
        self.identity = QFrame()
        title = QVBoxLayout(self.identity)
        title.setContentsMargins(0, 0, 0, 0)
        title.setSpacing(3)
        title.addWidget(label("当前安装", "key"))
        product_line = QHBoxLayout()
        self.product = label("下载引擎", "product")
        self.product.setWordWrap(False)
        product_line.addWidget(self.product)
        self.state = label("未核验", "bold")
        self.state.setWordWrap(False)
        self.state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state.setFixedHeight(28)
        self.state.setMinimumWidth(104)
        product_line.addSpacing(10)
        product_line.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        product_line.addStretch(1)
        title.addLayout(product_line)
        head.addWidget(self.identity, 1)
        side = QVBoxLayout()
        side.setSpacing(0)
        self.when = label("最近核验  暂无", "key")
        self.when.setWordWrap(False)
        side.addWidget(self.when)
        self.toggle = declare_button_role(InstallationToggle("查看详情"), "tertiary")
        self.toggle.setObjectName("installationToggle")
        self.toggle.setFixedWidth(100)
        self.toggle.setProperty("engineAction", "link")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.expand)
        side.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignRight)
        head.addLayout(side)
        self.check = declare_button_role(QPushButton("重新核验"), "secondary")
        self.check.setProperty("engineAction", "outline")
        self.check.setAccessibleName("重新核验当前安装的引擎")
        self.check.setFixedWidth(126)
        self.check.clicked.connect(self.request)
        self.check.setEnabled(False)
        head.addWidget(self.check)
        layout.addLayout(head)
        self.rule = separator()
        layout.addWidget(self.rule)
        self.fields = QFrame()
        grid = QGridLayout(self.fields)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(6)
        grid.setContentsMargins(0, 3, 0, 4)
        self.values = []
        for i, key in enumerate(("发布版本", "构建  /  提交", "程序文件", "安装时间")):
            col = 2*i
            if i:
                grid.addWidget(separator(True), 0, col-1, 2, 1)
            grid.addWidget(label(key, "key"), 0, col)
            value = label("未知", "value")
            self.values.append(value)
            grid.addWidget(value, 1, col)
            grid.setColumnStretch(col, (28, 20, 25, 23)[i])
        layout.addWidget(self.fields)
        self.inset = inset = QFrame()
        inset.setProperty("engineInset", True)
        line = QHBoxLayout(inset)
        line.setContentsMargins(15, 9, 15, 9)
        line.setSpacing(26)
        self.topic = label("核验说明", "bold")
        self.topic.setWordWrap(False)
        line.addWidget(self.topic)
        self.message = label("等待启动安全检查。")
        line.addWidget(self.message, 1)

        layout.addWidget(inset)
        self.extra = QFrame()
        detail_grid = QGridLayout(self.extra)
        detail_grid.setContentsMargins(3, 0, 0, 0)
        detail_grid.setSpacing(0)
        detail_grid.setColumnMinimumWidth(0, 147)
        detail_grid.setColumnStretch(1, 1)
        self.run_value = label("", "mono")
        self.archive_value = label("", "mono")
        self.run_key = label("构建运行", "key")
        self.archive_key = label("原包 SHA-256", "key")
        for row, (key, value) in enumerate(((self.run_key, self.run_value),
                                             (self.archive_key, self.archive_value))):
            value.setMinimumHeight(34)
            detail_grid.addWidget(key, row, 0)
            detail_grid.addWidget(value, row, 1)
        self.status_detail = label()
        detail_grid.addWidget(self.status_detail, 2, 0, 1, 2)
        self.extra.hide()
        layout.addWidget(self.extra)
        self.candidate = label("", "bold")
        self.candidate.hide()
        self.point_info = label()
        self.point_info.hide()
        self.events = label()
        self.events.hide()
        self.selected_title = label("", "strong")
        self.selected_title.setMinimumWidth(128)
        self.package_title = label("当时的更新包", "key")
        self.package_name = label()
        self.selection = label()
        self.selection.hide()
        self.history_summary = label()
        self.history_bar = QFrame()
        self.history_bar.setProperty("engineInset", True)
        self.history_bar.hide()
        self.selected_bar = QFrame()
        self.selected_bar.hide()
        self.history_summary.hide()
        self.point_toggle = disclosure("回退点详情  〉", self.point_info)
        self.history_toggle = disclosure("查看记录", self.events)

        self.set_status("未核验")
        self.reason.setText("等待启动安全检查。")

    def expand(self, opened):
        self.toggle.setText("收起详情" if opened else "查看详情")
        self.toggle.direction = "up" if opened else self.closed_direction
        self.toggle.update()
        self.extra.setVisible(opened)

    def preview(self, result):
        build = archive_build(result.archive_sha256)
        self.candidate.setText(f"候选包  {build.label if build else '版本未知'}    ·    尚未安装"
                               f"    ·    SHA-256  {result.archive_sha256}")
        self.candidate.show()

    def show_point(self, point, *, preflight=False):
        self.point_toggle.setChecked(False)
        self.selected_bar.setVisible(point is not None)
        self.selection.setVisible(point is not None)
        self.point_toggle.setVisible(point is not None)
        self.point_info.setText(describe_point(point) if point else "")
        if point is None:
            return
        target = target_build(point)
        incoming = archive_build(point.archive_sha256)
        status = rollback_can_apply(point)
        result = status.reason
        if target:
            result = f"程序文件完整    {target.count:,} / {target.count:,}"
        if preflight and status.gate is RollbackApplyGate.ALLOWED:
            result = "回退预检通过    ·    " + result
        self.selected_title.setText(f"已选中  #{target.number}" if target else "已选中  版本未知")
        part(self.selection, "smallGood" if status.gate is RollbackApplyGate.ALLOWED else "normal")
        self.selection.setText(result)
        self.package_title.setText("当时的更新包" if point.archive_name else "换下时间")
        self.package_name.setText(
            f"{('#' + str(incoming.number)) if incoming else '版本未知'}   ·   {point.archive_name}"
            if point.archive_name else point.stamp
        )

    def render(self, result):
        build = result.build
        self.current = build
        self.set_status(result.state)
        self.product.setText("DouK-Downloader 5.8 Stable 定制版" if build else "下载引擎")
        if result.checked and result.state == "已核验":
            self.last_check = result.checked
        stamp = result.checked or self.last_check
        self.when.setText("最近核验  " + (stamp[5:16] if len(stamp) >= 16 else stamp or "暂无"))
        self.when.setToolTip(stamp)
        self.progress.hide()
        self.topic.setText("本版改进" if build else "核验说明")
        part(self.values[2], "good" if build else "value")
        count = f"{result.count:,} / {result.count:,} 一致" if result.count else "未确认"
        for item, text in zip(self.values, (
            (build.release or "无发布标签") if build else "未知",
            build.label if build else "未知", count, result.installed[:16] or "未知",
        )):
            item.setText(text)
        self.message.setText(result.message)
        if result.state == "文件有变化" and self.last_check:
            self.message.setText(f"{result.message}    上次核验通过  {self.last_check}")
        self.run_value.setText(f"{build.run}     /     {build.commit}" if build else "")
        self.archive_value.setText(build.archive if build else "")
        for field in (self.run_key, self.run_value, self.archive_key, self.archive_value):
            field.setVisible(bool(build))
        self.status_detail.setVisible(not build)
        if not build:
            self.reason.setText(result.message)
            hint = "未取得本次完整结果。可在空闲时重新核验。"
            if result.state == "文件有变化":
                hint = ("上次核验通过  " + self.last_check if self.last_check else "本次未确认安装版本。")
            elif result.state == "来源未知":
                hint = (f"{result.count:,} 个文件与登记一致。" if result.count else "") + "版本、提交与安装时间未知。"
            self.hint.setText(hint)
            self.status_detail.setText("最近核验  " + (stamp or "暂无") + "    ·    " + result.message)
        self.events.setText("\n".join(result.events))
        self.history_summary.setText(f"另有 {len(result.events)} 条操作记录    ·    仅供查看，不能从记录回退")
        if not result.events:
            self.history_toggle.setChecked(False)
        self.history_bar.setVisible(bool(result.events))
        self.history_summary.setVisible(bool(result.events))
        self.history_toggle.setVisible(bool(result.events))
        if getattr(self.owner, "_engine_rollback_points", ()):
            self.show_point(self.owner._selected_engine_rollback_point())

    def invalidate(self):
        self.last_check = ""
        self.candidate.hide()
        if getattr(self.owner, "_engine_rollback_points", ()):
            self.refresh_history = True
            self.owner._render_engine_rollback_points(())
        self.owner.engine_rollback_usage_label.setText("尚未统计磁盘占用")
        self.show_point(None)
        self.render(Verification("未核验", "等待当前安装通过安全检查并重新核验。"))

    def set_status(self, text):
        full = text == "已核验"
        for widget in (self.identity, self.icon, self.rule, self.fields, self.inset, self.when):
            widget.setVisible(full)
        self.compact_badge.setVisible(not full)
        self.compact.setVisible(not full)
        can_expand = text not in ("未核验", "核验中")
        self.closed_direction = "down" if full else "right"
        self.toggle.setVisible(can_expand)
        self.expand(can_expand and self.toggle.isChecked())
        for badge in (self.state, self.compact_badge):
            badge.setText("●   " + text)
            badge.setAccessibleName(text)
            badge.setProperty("verification", text)
            badge.style().unpolish(badge)
            badge.style().polish(badge)

    def sync(self):
        service = getattr(self.owner.controller, "engine_updates", None)
        if self.service is not service:
            self.service = service
            self.invalidate()
        ready = self.owner.controller.startup_state is StartupState.READY
        self.check.setEnabled(ready and service is not None and not self.running)
        self.check.setText("核验中…" if self.running else "重新核验")
        if ready and self.pending and not self.running and not self.dispatch.isActive():
            self.dispatch.start(0)

    def request(self):
        self.pending = True
        self.sync()

    def start(self):
        owner, service = self.owner, self.service
        if not self.pending or self.running or owner.controller.startup_state is not StartupState.READY:
            return
        if service is None or service is not getattr(owner.controller, "engine_updates", None):
            return
        if any("engine_files" in b.spec.resource_keys for b in owner._background_bindings.values()):
            return  # Removal of the blocking task calls sync again.
        self.pending = False
        self.running = True
        self.sync()
        self.set_status("核验中")
        part(self.values[2], "value")
        self.topic.setText("正在核验")
        self.values[2].setText("正在核对…")
        previous = (f"上次核验通过    {self.current.label}    ·    {self.last_check}。"
                    if self.current and self.last_check else "")
        self.reason.setText("正在核对程序文件")
        self.hint.setText(previous + "本次结果待确认。")
        self.message.setText(self.hint.text())

        def valid():
            return (service is getattr(owner.controller, "engine_updates", None)
                    and owner.controller.startup_state is StartupState.READY)

        def progress(value):
            if valid() and value.total:
                self.progress.setRange(0, value.total)
                self.progress.setValue(value.current)
                self.reason.setText(f"正在核对程序文件    {value.current:,} / {value.total:,}")
                self.progress.show()
                self.values[2].setText(f"{value.current:,} / {value.total:,} 核验中")

        def finish(result):
            if valid():
                self.render(result)

        def removed():
            self.running = False
            self.sync()
            if valid() and self.refresh_history and not self.pending:
                self.refresh_history = False
                owner._refresh_engine_rollbacks()

        spec = TaskSpec("engine_verification", "核验当前引擎", frozenset({"engine_files"}),
                        deduplicate_key="engine_verification", dynamic_cancellation=True)
        task = owner._submit_background(
            spec, lambda context: verify(service, context),
            on_progress=progress, on_success=finish, on_removed=removed,
            on_failure=lambda _: finish(Verification("未核验", "核验失败，请重新核验。")),
            on_cancelled=lambda _: finish(Verification("未核验", "核验已取消。")),
        )
        if task is None:
            finish(Verification("未核验", "当前无法核验，请稍后重试。"))
            removed()

