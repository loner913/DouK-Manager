"""Queue summary and results dashboard presentation for current-run diagnostics."""
from dataclasses import dataclass

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ...core.download_diagnostics import Diagnosis
from ..engine_style import DARK, LIGHT
from .engine_version_card import InstallationToggle


@dataclass(frozen=True)
class Advice:
    status: str
    tone: str
    title: str
    next_step: str
    notes: tuple = ()
    action: str = ""


def advice(d: Diagnosis, *, queue_available=False, log_available=False, busy=False, later=0):
    check = "请先核对这个任务的下载结果，暂时不用整批重下。"
    if d.state == "pending":
        if busy:
            return Advice("暂未分析", "blue", f"已优先启动第 {later} 个模板" if later else "队列优先运行",
                          "本模板的下载结果已保留，队列空闲后可再分析。")
        return Advice("暂未分析", "blue", "可分析这个模板的日志", "只读取本次运行中新增的日志片段。", action="开始分析")
    if d.state == "running":
        return Advice("分析中", "blue", "正在分析本模板新增的日志",
                      "可以继续其他操作。取消只停止本次诊断，不影响下载。", action="取消分析")
    if d.state in ("cancelled", "error"):
        error = d.state == "error"
        return Advice("分析失败" if error else "已取消", "bad" if error else "muted",
                      "未能读取本次任务的日志片段" if error else "本次诊断已取消",
                      "原下载结果保持不变，队列空闲后可重新分析。" if busy else
                      "可以点“重新分析”，无需重新下载。原下载结果保持不变。",
                      action="" if busy else "重新分析")
    if d.state == "not_applicable":
        media = "、".join(d.non_video_downloads)
        return Advice("本次无适用记录", "muted", "本次无适用记录",
                      f"日志记录了{media}文件下载成功。本次没有可用于统计的视频恢复或换址记录。")
    if d.state != "done":
        title = f"仅确认 {d.anomalies:,} 个账号异常后完成" if d.anomalies else "日志不足以统计视频恢复和换址情况"
        if d.errors:
            title = f"先核对 {d.errors:,} 个处理异常的账号"
        return Advice("部分可用" if d.state == "partial" else "无法统计", "gold", title,
                      "日志不完整或格式无法识别。" + check)
    notes = []
    if d.errors and d.failed:
        notes.append(("账号异常", f"另有 {d.errors:,} 个账号处理异常，请核对原任务的账号分类。", "gold"))
    if d.unknown and (d.failed or d.errors):
        notes.append((f"另外 {d.unknown:,} 个作品", "缺少能对应的结果记录。先别把它们当作失败，也不用整批重下。", "gold"))
    if d.incomplete or d.ambiguous_files:
        notes.append(("信息不足", "部分记录无法核实，请同时核对原任务结果。", "gold"))
    if d.recovered and not d.failed:
        notes.append(("无需重下", f"有 {d.recovered:,} 个视频曾经中断，后来都下载成功了。这些视频不用重复下载。", "ok"))
    if d.succeeded:
        if d.succeeded == d.attempted:
            notes.append(("关于画质", f"{d.succeeded:,} 个作品换了下载地址后成功下载。换地址不一定会降低画质。", "muted"))
        else:
            notes.append(("已下载成功", f"{d.attempted:,} 个作品尝试换用其他下载地址，其中 {d.succeeded:,} 个已确认下载成功。", "ok"))
    if d.failed:
        return Advice("有下载失败", "bad", f"先核对 {d.failed:,} 个下载失败的作品",
                      "在结果看板选中这个任务，点“打开任务日志”，查找失败提示。" if log_available else check, tuple(notes[:2]))
    if d.errors:
        return Advice("建议核对", "gold", f"先核对 {d.errors:,} 个处理异常的账号",
                      "回到下载队列，在这个模板的结果里点“查看核对详情”，先看标为“处理异常”的账号。"
                      if queue_available else check, tuple(notes[:2]))
    if d.unknown:
        return Advice("建议核对", "gold", f"有 {d.unknown:,} 个作品暂时无法确认下载结果", check, tuple(notes[:2]))
    if d.incomplete or d.ambiguous_files:
        return Advice("信息不足", "gold", "部分记录无法核实，暂时无法判断是否有遗漏", check, tuple(notes[1:3]))
    if d.zero:
        return Advice("没有匹配", "blue", "这次筛选后没有符合条件的作品", "如果原本预计会有下载，先核对任务的日期范围和筛选条件。")
    if d.recovered:
        return Advice("无需处理", "ok", f"这次中断的 {d.recovered:,} 个视频文件都已下载成功",
                      "这些视频无需重复下载。", tuple(notes[1:3]))
    if d.succeeded:
        return Advice("画质说明", "blue", "文件已下载，最终画质还不能确认",
                      "换用其他候选地址不一定会降低画质。如果在意清晰度，可以播放已下载的视频看看。")
    return Advice("已分析", "blue", "没有发现需要处理的回退失败记录", "下载情况请以该任务的结果为准。")


def _box(parent=None, *, row=False, pad=0, gap=0, role=""):
    widget = QFrame()
    widget.setObjectName("diag" + role)
    layout = (QHBoxLayout if row else QVBoxLayout)(widget)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    if parent is not None:
        parent.layout().addWidget(widget)
    return widget


def _text(box, text="", size=14, *, bold=False, tone="ink", wrap=False, stretch=0):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setProperty("tone", tone)
    label.setProperty("px", size)
    label.setProperty("strong", bold)
    label.setWordWrap(wrap)
    if wrap:
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    box.layout().addWidget(label, stretch)
    return label


class _Pulse(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("diagPulse")
        self.setFixedSize(40, 40)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(self.palette().windowText().color(), 2))
            p.drawPolyline([QPointF(x, y) for x, y in ((9,21),(14,21),(18,11),(23,29),(26,21),(32,21))])


class _Breakdown(QWidget):
    def __init__(self):
        super().__init__()
        self.parts = (0, 0, 0)
        self.colors = ()
        self.setFixedHeight(14)
        self.setAccessibleName("仅刷新、刷新并回退、仅回退的作品占比")

    def paintEvent(self, event):
        total = sum(self.parts)
        if not total:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            x = 0
            width = self.width() - 4 * (sum(bool(n) for n in self.parts) - 1)
            for n, color in zip(self.parts, self.colors):
                if n:
                    size = width*n/total
                    p.setBrush(QColor(color))
                    p.drawRoundedRect(QRectF(x, 0, size, 14), 4, 4)
                    x += size+4


class DiagnosticPanel(QFrame):
    def __init__(self, owner, *, compact=False):
        super().__init__()
        self.owner = owner
        self.compact = compact
        self.setObjectName("diagRoot")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root = QVBoxLayout(self)
        root.setSpacing(14)
        root.setContentsMargins(0, 0, 0, 0)
        if not compact:
            heading = _box(self, row=True)
            _text(heading, "下载诊断", 22, bold=True, stretch=1)
            _text(heading, "结果看板    /    本次运行日志统计", tone="muted")
        self.card = _box(self, pad=20, gap=12, role="Card")
        line = _box(self.card, row=True, gap=14)
        line.layout().addWidget(_Pulse())
        if compact:
            _text(line, "下载诊断", 17, bold=True)
        else:
            head = _box(line, gap=4)
            line.layout().setStretch(1, 1)
            self.position = _text(head, size=13, tone="muted")
            self.template = _text(head, size=18, bold=True, wrap=True)
        self.badge = _text(line, size=13, bold=True)
        self.badge.setObjectName("diagBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedHeight(28)
        if compact:
            line.layout().addStretch()
            self.jump = InstallationToggle("查看下载诊断")
            self.jump.direction = "right"
            self.jump.setObjectName("diagLink")
            line.layout().addWidget(self.jump)
            self.brief = _text(self.card, size=15, bold=True, wrap=True)
        else:
            self._build_body()
        if hasattr(owner, "_mark_safe_widget"):
            for button in ([self.jump] if compact else [self.toggle, self.action]):
                owner._mark_safe_widget(button)
        self._key = None
        self._value = None
        theme = getattr(owner, "_modern_theme", None)
        if theme is not None:
            theme.theme_changed.connect(self.restyle)
        # Install the ordinary pending/running palette before this card is
        # mounted in the dashboard's much larger style and layout tree.
        self.restyle()
        self.hide()

    def _build_body(self):
        self.body = _box(self, pad=18, gap=20, role="Card")
        callout = _box(self.body, row=True, pad=21, gap=14, role="Advice")
        self.icon = _text(callout, "!", 14, bold=True)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon.setObjectName("diagIcon")
        self.icon.setFixedSize(20, 20)
        callout.layout().setAlignment(self.icon, Qt.AlignmentFlag.AlignTop)
        copy = _box(callout, gap=10)
        callout.layout().setStretch(1, 1)
        self.title = _text(copy, size=19, bold=True, wrap=True)
        self.step = _text(copy, size=15, wrap=True)
        self.action = QPushButton()
        self.action.setObjectName("diagAction")
        callout.layout().addWidget(self.action)
        self.notes = []
        for _ in range(2):
            row = _box(self.body, row=True, gap=12)
            label = _text(row, bold=True)
            label.setMinimumWidth(116)
            self.notes.append((row, label, _text(row, wrap=True, stretch=1)))
        self.footer = _box(self.body, row=True)
        self.footer.setObjectName("diagFooter")
        self.footer.layout().setContentsMargins(0, 12, 0, 0)
        self.toggle = InstallationToggle("展开统计明细")
        self.toggle.setObjectName("diagLink")
        self.toggle.setCheckable(True)
        self.footer.layout().addWidget(self.toggle)
        self.footer.layout().addStretch()
        self.hint = _text(self.footer, "账号与文件   /   刷新与回退   /   画质说明", 13, tone="muted")
        self.details = _box(self, gap=14)
        self.toggle.toggled.connect(self._fold)
        self._fold(False)
        self._metrics()

    def _fold(self, opened):
        self.details.setVisible(opened)
        self.toggle.setText("收起统计明细" if opened else "展开统计明细")
        self.toggle.direction = "up" if opened else "down"
        self.toggle.update()
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.compact and event.size().width() != event.oldSize().width():
            narrow = event.size().width() < 740
            self.hint.setVisible(not narrow)
            for row, _, _ in self.notes:
                row.layout().setDirection(QBoxLayout.Direction.TopToBottom if narrow
                                          else QBoxLayout.Direction.LeftToRight)
                row.layout().setSpacing(6 if narrow else 12)
            self._fit()

    def _fit(self):
        box = self.layout()
        box.invalidate()
        height = box.totalMinimumSize().height()
        if box.hasHeightForWidth():
            height = max(height, box.totalHeightForWidth(max(400, self.width())))
        self.setMinimumHeight(height)
        self.updateGeometry()

    def _metrics(self):
        top = _box(self.details, row=True, gap=16)
        self.counts = []
        for title, note in (("异常后完成", "已计入原账号分类"), ("传输中断后恢复", "同一文件多次中断只计一次")):
            card = _box(top, pad=18, gap=4, role="Card")
            top.layout().setStretch(len(self.counts), 1)
            _text(card, title, 15, bold=True, tone="sub")
            self.counts.append(_text(card, size=23, bold=True, wrap=True))
            _text(card, note, 13, tone="muted", wrap=True)
        changes = _box(self.details, pad=20, gap=14, role="Card")
        row = _box(changes, row=True, gap=16)
        _text(row, "刷新或回退", 17, bold=True)
        self.union = _text(row, size=16, tone="blue", bold=True)
        self.caption = _text(row, tone="sub", stretch=1, wrap=True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.bar = _Breakdown()
        changes.layout().addWidget(self.bar)
        legend = _box(changes, row=True)
        self.legend = []
        for name in ("仅刷新", "刷新并回退", "仅回退"):
            mark = _text(legend, "■", 14)
            _text(legend, "  "+name+"   ", tone="sub")
            self.legend.append((mark, _text(legend, size=16, bold=True, stretch=1, wrap=True)))
        self.overlap = _text(changes, tone="muted", wrap=True)
        outcomes = _box(self.details, pad=18, gap=13, role="Card")
        row = _box(outcomes, row=True)
        _text(row, "画质回退结果", 17, bold=True, stretch=1)
        _text(row, "按作品计数", 13, tone="muted")
        grid = _box(outcomes, row=True, gap=10)
        self.values = []
        for i, label in enumerate(("尝试回退", "确认成功", "结果未确认", "明确失败")):
            cell = _box(grid, pad=12, gap=3)
            grid.layout().setStretch(i, 1)
            self.values.append((cell, _text(cell, label, bold=True), _text(cell, size=22, bold=True)))
        self.unknown = _text(outcomes, tone="gold", bold=True, wrap=True)
        self.failure = _text(outcomes, tone="sub", wrap=True)
        self.quality = _box(self.details, pad=16, gap=6, role="Card")
        _text(self.quality, "画质来源未确认", tone="gold", bold=True)
        self.explain = _text(self.quality, wrap=True, tone="sub")

    def render(self, key, number, name, d, a):
        value = (key, number, name, d, a)
        if self._value == value:
            self.show()
            return
        if not self.compact and (key != self._key or d.state != "done"):
            self.toggle.setChecked(False)
        self._key = key
        self._value = value
        self.badge.setText("●   " + a.status)
        if self.compact:
            brief = a.title
            if d.state == "done" and d.failed:
                brief += f"。另有 {d.unknown:,} 个结果未确认，先别整批重下。" if d.unknown else "，请查看下载诊断。"
            elif d.state == "done" and d.errors:
                brief = f"先点上方“查看核对详情”，检查 {d.errors:,} 个处理异常的账号。"
                if d.recovered:
                    brief += "已恢复的视频无需重下。"
            self.brief.setText(brief)
        else:
            self.template.setText(name)
            self.position.setText(f"本次运行   /   第 {number} 个模板")
            self.title.setText(a.title)
            self.step.setText(a.next_step)
            self.icon.setText("!" if a.tone in ("gold","bad") else "i")
            self.action.setVisible(bool(a.action))
            self.action.setText(a.action)
            self.action.setAccessibleName(a.action + "下载诊断")
            self.footer.setVisible(d.state == "done")
            for i,(row,label,body) in enumerate(self.notes):
                row.setVisible(i < len(a.notes))
                if i < len(a.notes):
                    caption, text, tone = a.notes[i]
                    label.setText(caption)
                    label.setProperty("tone", tone)
                    body.setText(text)
            if d.state == "done":
                self._numbers(d)
        self.restyle()
        self.show()
        self._fit()

    def _numbers(self, d):
        self.counts[0].setText(f"{d.anomalies:,} 个账号")
        self.counts[1].setText(("已确认 " if d.ambiguous_files else "") + f"{d.recovered:,} 个视频文件")
        self.union.setText(f"共 {d.unique:,} 个作品")
        self.caption.setText(f"刷新原画地址 {d.refreshed:,} 个作品    ·    尝试画质回退 {d.attempted:,} 个作品")
        self.bar.parts = d.refreshed-d.both, d.both, d.attempted-d.both
        self.bar.setVisible(bool(d.unique))
        for (_,label),num in zip(self.legend,self.bar.parts):
            label.setText(f"{num:,} 个作品")
        self.overlap.setText(f"其中 {d.both:,} 个作品既刷新过地址又尝试过回退，合计时只算一次。")
        self.overlap.setVisible(bool(d.both))
        for (cell, label, value),n,tone in zip(self.values,
                (d.attempted, d.succeeded, d.unknown, d.failed), ("blue","ok","gold","bad")):
            role = tone if n else "muted"
            if cell.objectName() != "diag" + role:
                cell.setObjectName("diag" + role)
                # The parent stylesheet may be unchanged. Re-evaluate only
                # the cell whose selector has just changed.
                cell.style().unpolish(cell)
                cell.style().polish(cell)
                cell.update()
            for item in (label,value):
                if item.property("tone") != role:
                    item.setProperty("tone", role)
            value.setText(f"{n:,}")
        self.unknown.setVisible(bool(d.unknown))
        self.unknown.setText(f"{d.unknown:,} 个作品缺少能唯一对应的结果记录，暂不计入成功或失败。")
        self.failure.setVisible(bool(d.attempted))
        self.failure.setText(f"{d.failed:,} 个作品有最终下载失败记录。仅地址探测失败不计入下载失败。"
                             if d.failed else "回退后下载成功仅表示文件已下载，无法据此认定为最高画质。")
        self.quality.setVisible(bool(d.backup or d.unique))
        self.explain.setText((f"有 {d.backup:,} 个作品尝试同画质备用地址，单独记录。" if d.backup else "")
                             + "无法从这些记录确认文件最终使用的画质。")

    def restyle(self, *_):
        tone = self._value[-1].tone if self._value else "blue"
        theme = getattr(self.owner, "_modern_theme", None)
        dark = getattr(getattr(theme, "mode", None), "value", "") == "dark"
        c = DARK if dark else LIGHT
        bg = dict(blue=c.pale, gold=c.sand, bad=c.pink, ok=c.mint, muted=c.alt)
        fg = getattr(c, tone)
        css = f"""
        #diagRoot, QFrame#diag, #diagRoot QLabel {{background:transparent; border:none; padding:0; margin:0;}}
        #diagRoot QFrame#diagCard {{background:{c.surface}; border:1px solid {c.edge}; border-radius:12px;}}
        #diagRoot QFrame#diagFooter {{border:none;border-top:1px solid {c.edge};}}
        #diagRoot QFrame#diagPulse {{background:{c.pale}; color:{c.blue};border-radius:10px;}}
        #diagRoot QFrame#diagAdvice {{background:{bg[tone]};border-radius:9px;}}
        #diagRoot QLabel#diagBadge {{background:{bg[tone]};color:{fg};border-radius:14px;padding:0 14px;}}
        #diagRoot QLabel#diagIcon {{background:{fg};color:{c.surface};border-radius:10px;}}
        #diagRoot QPushButton#diagLink {{color:{c.blue};font-size:14px;font-weight:700;min-height:38px;
                  border:1px solid transparent;background:transparent;padding:0 26px 0 4px;}}
        #diagRoot QPushButton#diagLink:hover {{background:{c.pale};}}
        #diagRoot QPushButton#diagLink:focus {{border:1px solid {c.blue};border-radius:7px;}}
        #diagRoot QPushButton#diagAction {{min-height:38px; padding:0 14px; color:{c.ink};
                 background:{c.surface};border:1px solid {c.border}; border-radius:8px;}}
        #diagRoot QPushButton#diagAction:focus, #diagRoot QPushButton#diagAction:hover {{border-color:{c.blue};}}
        """
        for key,color in bg.items():
            css += f"#diagRoot QFrame#diag{key} {{background:{color};border-radius:8px;}}\n"
        # Each setStyleSheet triggers Qt style work even for unchanged text.
        # Compute overrides first so badges and legend marks are set once.
        overrides = {self.badge: f"font-size:13px; font-weight:700; color:{fg};"}
        if not self.compact:
            overrides[self.icon] = f"font-size:14px; font-weight:700; color:{c.surface};"
            self.bar.colors = ("#639aff","#41c7b4","#b1a1f8") if dark else ("#3275e3","#13a18f","#8b76d4")
            self.bar.update()
            for (mark,_),color in zip(self.legend,self.bar.colors):
                overrides[mark] = f"color:{color};font-size:15px;"
        for label in self.findChildren(QLabel):
            style = overrides.get(label)
            if style is None:
                color = fg if not self.compact and label is self.title else getattr(c, label.property("tone"))
                weight = 700 if label.property("strong") else 400
                style = f"color:{color};font-size:{label.property('px')}px;font-weight:{weight};"
            if label.styleSheet() != style:
                label.setStyleSheet(style)
        if self.styleSheet() != css:
            self.setStyleSheet(css)

