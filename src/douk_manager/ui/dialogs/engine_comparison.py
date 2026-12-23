"""Read-only version and safety summary inside the original modal dialogs."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QLabel, QSizePolicy

from douk_manager.core.engine_versions import archive_build, target_build
from ..engine_style import EngineMark, DARK, LIGHT


def text(value, role, parent):
    item = QLabel(value, parent)
    item.setObjectName(role)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    item.setWordWrap(True)
    item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return item


def add_heading(header, panel, *, rollback=False):
    header.setContentsMargins(26, 17, 26, 17)
    header.setSpacing(16)
    mark = EngineMark("switch", 44, panel)
    header.addWidget(mark)
    title = QVBoxLayout()
    title.setSpacing(3)
    title.addWidget(text("确认回退下载引擎" if rollback else "确认更新下载引擎",
                         "rollbackTitle" if rollback else "title", panel))
    title.addWidget(text("将应用 1 个回退点，仅替换程序文件。" if rollback else
                         "将安装预检通过的 ZIP，保留当前正式数据。", "intro", panel))
    header.addLayout(title, 1)
    return mark


def build_details(parent, current, target, comparison, rollback):
    """Both dialogs display the same preflight evidence, without parsing rendered text."""
    panel = QFrame(parent)
    panel.setObjectName("buildDetails")
    rows = QVBoxLayout(panel)
    rows.setContentsMargins(16, 13, 16, 13)
    rows.setSpacing(10)
    if comparison and comparison.different is not None:
        facts = QHBoxLayout()
        facts.setSpacing(10)
        if comparison.same_exe is not None:
            same = comparison.same_exe
            facts.addWidget(text("主 EXE 相同" if same else "主 EXE 不同",
                                 "matchFact" if same else "changeFact", panel))
        count = comparison.different
        facts.addWidget(text(f"{count:,} 个文件有差异" if count else "程序文件全部一致",
                             "changeFact" if count else "matchFact", panel))
        rows.addLayout(facts)
    goal = "回退目标" if rollback else "更新目标"
    for name, build, is_target in (("当前安装", current, False), (goal, target, True)):
        row = QFrame(panel)
        row.setObjectName("targetBuild" if is_target else "currentBuild")
        fields = QGridLayout(row)
        fields.setContentsMargins(12, 9, 12, 9)
        fields.setVerticalSpacing(6)
        fields.setHorizontalSpacing(12)
        fields.setColumnMinimumWidth(0, 108)
        fields.setColumnStretch(1, 1)
        title = f"{name}   #{build.number}" if build else name
        fields.addWidget(text(title, "buildTitle", row), 0, 0)
        if build:
            fields.addWidget(text(f"运行 {build.run}     /     提交 {build.commit}", "buildRun", row), 0, 1)
            fields.addWidget(text("原包 SHA-256", "digestKey", row), 1, 0)
            fields.addWidget(text(build.archive, "buildDigest", row), 1, 1)
        else:
            fields.addWidget(text("版本来源未知", "digestKey", row), 0, 1)
        rows.addWidget(row)
    return panel


def version_rows(body, parent, preview, *, rollback=False):
    comparison = getattr(preview, "comparison", None)
    current = comparison.current if comparison else None
    target = target_build(preview.point) if rollback else archive_build(preview.archive_sha256)
    frame = QFrame(parent)
    frame.setObjectName("versionGrid")
    rows = QVBoxLayout(frame)
    rows.setContentsMargins(1, 1, 1, 1)
    rows.setSpacing(0)

    def add_row(key, left, right, *, heading=False, verified=False):
        row = QFrame(frame)
        row.setObjectName("comparisonHead" if heading else "comparisonLine")
        grid = QGridLayout(row)
        grid.setContentsMargins(21, 5, 21, 5)
        grid.setHorizontalSpacing(14)
        for col, stretch in enumerate((22, 31, 8, 35)):
            grid.setColumnStretch(col, stretch)
        grid.addWidget(text(key, "comparisonKey" if heading else "intro", row), 0, 0)
        for col, value in ((1, left), (3, right)):
            role = "verified" if verified and value != "未确认" else "comparisonValue"
            if heading:
                role = "fromVersion" if col == 1 else "toVersion"
            grid.addWidget(text(value, role, row), 0, col)
        if heading:
            grid.addWidget(EngineMark("direction", 36, row), 0, 2, Qt.AlignmentFlag.AlignCenter)
        row.setMinimumHeight(60 if heading else 47)
        rows.addWidget(row)

    def number(build):
        return f"#{build.number}" if build else "版本未知"

    add_row("版本对比", "当前安装   " + number(current),
            ("回退目标   " if rollback else "更新目标   ") + number(target), heading=True)
    for key, formatter in (
        ("引擎与改动", lambda b: "5.8 定制版  ·  " + b.summary),
        ("提交 / 运行号", lambda b: f"{b.commit[:7]}  /  {b.run}"),
        ("原包 SHA-256", lambda b: f"{b.archive[:8]}…{b.archive[-8:]}"),
        ("程序文件核验", lambda b: f"{b.count:,} / {b.count:,} 一致"),
    ):
        verified = key == "程序文件核验"
        values = [formatter(b) if b else "未确认" for b in (current, target)]
        if verified and not rollback and (not comparison or comparison.different is None):
            values[1] = "未确认"
        add_row(key, *values, verified=verified)
    body.addWidget(frame)
    if comparison and comparison.different is not None:
        exe = "相同" if comparison.same_exe else "不同"
        difference = f"主 EXE {exe}。两个构建有 {comparison.different:,} 个文件不同。"
        if comparison.same_exe and comparison.different:
            difference = f"主 EXE 相同，程序库不同。两个构建有 {comparison.different:,} 个文件的内容不同。"
        alert = QFrame(parent)
        alert.setObjectName("comparisonAlert")
        band = QHBoxLayout(alert)
        band.setContentsMargins(16, 13, 16, 13)
        band.setSpacing(12)
        sign = text("!", "alertSign", alert)
        sign.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sign.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        sign.setFixedSize(18, 18)
        band.addWidget(sign)
        band.addWidget(text(difference, "alertText", alert), 1)
        body.addWidget(alert)

    if rollback:
        point = preview.point
        incoming = archive_build(point.archive_sha256)
        stamp = point.installed_at.strftime("%Y-%m-%d  %H:%M") if point.installed_at else point.stamp
        action = "更新时换下" if point.origin.value == "ROLLBACK" else "回退时换下"
        identity = f"{stamp}    {action} {number(target)}"
        if incoming:
            identity += f"    ·    当时装入 #{incoming.number}"
    else:
        identity = preview.archive.name
    summary = QGridLayout()
    summary.setHorizontalSpacing(26)
    summary.setVerticalSpacing(15)
    summary.setContentsMargins(0, 4, 0, 0)
    for row, (key, value) in enumerate((
        ("回退点" if rollback else "更新包", identity),
        ("数据备份", "先完整备份 Volume，同类保留最近 2 份。当前数据不会随程序回退。"),
        ("程序历史", "换下的程序另存为回退点。" + ("所选点的程序将移至安装目录。" if rollback else
                                         "包内 Volume 不覆盖当前数据。")),
    )):
        summary.addWidget(text(key, "summaryKey", parent), row, 0)
        summary.addWidget(text(value, "summaryMain" if not row else "summaryValue", parent), row, 1)
    summary.setColumnMinimumWidth(0, 74)
    summary.setColumnStretch(1, 1)
    body.addLayout(summary)
    return build_details(parent, current, target, comparison, rollback)


def comparison_css(dark):
    c = DARK if dark else LIGHT
    return f"""
QFrame#panel, QFrame#rollbackPanel {{background:{c.surface};border:1px solid {c.border};border-radius:14px;}}
QFrame#panel QWidget[engineMark], QFrame#rollbackPanel QWidget[engineMark] {{
    background:{c.pale};color:{c.blue};border:none;border-radius:10px;
}}
QFrame#panel QLabel#title, QFrame#rollbackPanel QLabel#rollbackTitle {{
    color:{c.ink};font-size:22px;font-weight:700;
}}
QFrame#panel QLabel#intro, QFrame#rollbackPanel QLabel#intro {{color:{c.sub};font-size:14px;}}
QFrame#versionGrid {{background:{c.alt};border:1px solid {c.edge};border-radius:10px;}}
QFrame#comparisonHead {{background:{c.pale};border:none;border-radius:8px;}}
QFrame#comparisonLine {{background:transparent;border:none;border-top:1px solid {c.edge};}}
QFrame#versionGrid QLabel#comparisonKey {{color:{c.sub};font-size:15px;font-weight:700;}}
QFrame#versionGrid QLabel#fromVersion {{color:{c.ink};font-size:18px;font-weight:700;}}
QFrame#versionGrid QLabel#toVersion {{color:{c.blue};font-size:18px;font-weight:700;}}
QFrame#versionGrid QLabel#comparisonValue {{color:{c.ink};font-size:15px;}}
QFrame#versionGrid QLabel#verified {{color:{c.ok};font-size:15px;}}
QFrame#buildDetails {{background:{c.surface};border:1px solid {c.edge};border-radius:10px;}}
QFrame#buildDetails QFrame#currentBuild {{background:{c.alt};border:none;border-radius:7px;}}
QFrame#buildDetails QFrame#targetBuild {{background:{c.pale};border:none;border-radius:7px;}}
QFrame#buildDetails QLabel#buildTitle {{color:{c.ink};font-size:15px;font-weight:700;}}
QFrame#buildDetails QLabel#buildRun {{color:{c.sub};font-size:14px;}}
QFrame#buildDetails QFrame#targetBuild QLabel#buildTitle,
QFrame#buildDetails QFrame#targetBuild QLabel#buildRun {{color:{c.blue};font-weight:700;}}
QFrame#buildDetails QLabel#digestKey {{color:{c.muted};font-size:13px;}}
QFrame#buildDetails QLabel#buildDigest {{color:{c.sub};font-family:Consolas;font-size:15px;}}
QFrame#buildDetails QLabel#matchFact, QFrame#buildDetails QLabel#changeFact {{
    border-radius:7px;padding:8px 12px;font-size:15px;font-weight:700;
}}
QFrame#buildDetails QLabel#matchFact {{background:{c.mint};color:{c.ok};}}
QFrame#buildDetails QLabel#changeFact {{background:{c.sand};color:{c.gold};}}
QFrame#panel QLabel#outcome {{color:{c.sub};font-weight:400;}}
QFrame#panel QLabel#key[importance="replace"], QFrame#panel QLabel#outcome[importance="replace"],
QFrame#rollbackPanel QLabel#rollbackOutcome[importance="replace"] {{color:{c.gold};font-weight:700;}}
QFrame#panel QLabel#key[importance="keep"], QFrame#panel QLabel#outcome[importance="keep"],
QFrame#panel QLabel#notice[importance="keep"], QFrame#rollbackPanel QLabel#rollbackNotice {{
    color:{c.ok};font-weight:700;
}}
QFrame#panel QLabel#notice[importance="keep"], QFrame#rollbackPanel QLabel#rollbackNotice {{
    background:{c.mint};border:none;border-radius:7px;padding:9px 12px;font-size:14px;
}}
QFrame#rollbackPanel QLabel#rollbackRisk {{color:{c.bad};background:{c.pink};padding:9px 12px;font-weight:700;}}
QFrame#panel QLabel#notice[importance="risk"] {{color:{c.bad};background:{c.pink};font-weight:700;}}
QFrame#comparisonAlert {{ background:{c.sand};border:none;border-radius:8px; }}
QFrame#comparisonAlert QLabel#alertText {{ color:{c.gold};font-size:15px;font-weight:700; }}
QFrame#comparisonAlert QLabel#alertSign {{ background:{c.gold};color:{c.sand};font-size:13px;font-weight:700;border-radius:9px; }}
QFrame#panel QLabel#summaryKey, QFrame#rollbackPanel QLabel#summaryKey {{font-size:14px;color:{c.muted};}}
QFrame#panel QLabel#summaryMain, QFrame#rollbackPanel QLabel#summaryMain {{font-size:15px;color:{c.ink};font-weight:700;}}
QFrame#panel QLabel#summaryValue, QFrame#rollbackPanel QLabel#summaryValue {{font-size:14px;color:{c.ink};}}
QFrame#panel QPushButton#toggle, QFrame#rollbackPanel QToolButton#rollbackDetailsToggle {{
    color:{c.blue};background:transparent;border:1px solid transparent;font-size:14px;font-weight:700;padding:2px;
}}
QFrame#panel QPushButton#toggle:focus, QFrame#rollbackPanel QToolButton#rollbackDetailsToggle:focus {{border-color:{c.blue};}}
QFrame#footer QPushButton#no, QFrame#rollbackFooter QPushButton#rollbackNo {{
    background:{c.surface};border:2px solid {c.border};color:{c.ink};font-size:14px;font-weight:700;
}}
QFrame#footer QPushButton#no:focus, QFrame#rollbackFooter QPushButton#rollbackNo:focus {{border:2px solid {c.blue};}}
QFrame#footer QPushButton#yes, QFrame#rollbackFooter QPushButton#rollbackYes {{
    background:{c.solid};border:1px solid {c.solid};min-height:38px;max-height:38px;color:white;font-size:14px;font-weight:700;
}}
QFrame#footer QPushButton#yes:hover, QFrame#rollbackFooter QPushButton#rollbackYes:hover,
QFrame#footer QPushButton#no:hover, QFrame#rollbackFooter QPushButton#rollbackNo:hover {{
    background:{c.pale};border-color:{c.blue};color:{c.blue};
}}
QFrame#footer QPushButton#yes:pressed, QFrame#rollbackFooter QPushButton#rollbackYes:pressed,
QFrame#footer QPushButton#no:pressed, QFrame#rollbackFooter QPushButton#rollbackNo:pressed {{background:{c.border};color:{c.ink};}}
"""

