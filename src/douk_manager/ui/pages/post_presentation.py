"""Session-only, I/O-free projections for screenshot and index maintenance."""
from __future__ import annotations

from dataclasses import dataclass, field

SCREENSHOT_ROWS = (
    "识别账号目录（个）", "识别截图（张）", "可归档截图（张）",
    "缺少账号目录（张）", "目标已有同名图片（张）", "忽略非规范目录（个）",
)
_PREVIEW_FIELDS = ("recognized_folders", "recognized_images", "movable", "missing_account_folder", "already_existing", "unmatched_folders")
_INDEX_COUNTS = ("SourceFoldersScanned", "IgnoredSourceFolders", "EmptySourceFolders", "MovedOrDeletedTargetFolders", "EmptySourceShortcutsDetected", "MissingTargetShortcutsDetected", "PlannedShortcutDeletions", "DeletedEmptySourceShortcuts", "DeletedMissingTargetShortcuts", "DeletedShortcutsTotal", "ShortcutDeleteFailures", "RemainingEmptySourceShortcuts", "RemainingMissingTargetShortcuts", "ShortcutReadFailures")
_REFRESH_COUNTS = ("Created", "Updated", "Unchanged", "IndexFailures")
_PREMOVE_ERROR = "两次预检期间截图或账号文件夹发生变化，本次没有移动图片。"


def preview_values(value):
    values = tuple(getattr(value, name, None) for name in _PREVIEW_FIELDS)
    if not all(type(n) is int and n >= 0 for n in values):
        return None
    return values


def archive_counts(value):
    messages = getattr(value, "messages", None)
    total = getattr(value, "moved", None)
    if not isinstance(messages, (tuple, list)) or type(total) is not int or total < 0 or total != len(messages):
        return None, None
    archived = retained = 0
    for message in messages:
        if not isinstance(message, str):
            return None, None
        if message.startswith("已归档："):
            archived += 1
        elif message.startswith("已复制但源图删除失败，两处均保留："):
            retained += 1
        else:
            return None, None
    return archived, retained


def index_summary(value):
    raw = getattr(value, "summary", None)
    if not isinstance(raw, dict) or raw.get("Mode") not in ("Refresh", "ManualCleanup"):
        return None
    fields = _INDEX_COUNTS + (_REFRESH_COUNTS if raw["Mode"] == "Refresh" else ())
    if not all(type(raw.get(k)) is int and raw[k] >= 0 for k in fields):
        return None
    if raw["PlannedShortcutDeletions"] != raw["EmptySourceShortcutsDetected"] + raw["MissingTargetShortcutsDetected"]:
        return None
    if raw["DeletedShortcutsTotal"] != raw["DeletedEmptySourceShortcuts"] + raw["DeletedMissingTargetShortcuts"]:
        return None
    if (raw["DeletedEmptySourceShortcuts"] > raw["EmptySourceShortcutsDetected"]
            or raw["DeletedMissingTargetShortcuts"] > raw["MissingTargetShortcutsDetected"]):
        return None
    return {k: raw[k] for k in ("Mode",) + fields}


def _message(value):
    message = getattr(value, "message", None)
    return message if isinstance(message, str) else str(value) if isinstance(value, (str, Exception)) else "未返回可识别的错误详情。"


@dataclass
class _Area:
    phase: str = "empty"
    kind: str = ""
    output: str = ""
    received: str = ""
    summary: dict | None = None
    counts: tuple | None = None
    context: tuple = ()


@dataclass
class PostState:
    paths: tuple = ()
    before: tuple | None = None
    before_received: str = ""
    current: tuple | None = None
    current_received: str = ""
    archive: _Area = field(default_factory=_Area)
    index: _Area = field(default_factory=_Area)
    selftest: _Area = field(default_factory=_Area)
    active: dict = field(default_factory=dict)

    @staticmethod
    def area_for(kind):
        return "archive" if kind in ("preview", "archive") else "selftest" if kind == "selftest" else "index"

    def context(self, kind):
        if len(self.paths) != 3:
            return ()
        return self.paths[:2] if self.area_for(kind) == "archive" else self.paths[1:] if self.area_for(kind) == "index" else ("isolated-selftest",)

    def set_paths(self, paths):
        paths = tuple(str(p) for p in paths)
        if len(paths) != 3 or paths == self.paths:
            return
        previous = self.paths
        self.paths = paths
        if not previous:
            return
        for area, changed in (("archive", previous[:2] != paths[:2]), ("index", previous[1:] != paths[1:])):
            if not changed:
                continue
            old = getattr(self, area)
            if old.phase != "empty":
                old.output = "【旧路径结果，当前不可比】\n" + old.output
                old.phase, old.summary, old.counts = "invalidated", None, None
            self.active.pop(area, None)
            if area == "archive":
                self.before = self.current = None
                self.before_received = self.current_received = ""

    def begin(self, kind, task_id, context):
        if not task_id or context != self.context(kind):
            return False
        area = self.area_for(kind)
        self.active[area] = (task_id, context)
        setattr(self, area, _Area(phase="running", kind=kind, context=context))
        if area == "archive":
            self.current, self.current_received = None, ""
        return True

    def refused(self, kind, message):
        area = self.area_for(kind)
        old = getattr(self, area)
        if area in self.active:
            # A second rejected click must not replace an admitted task's state.
            return
        old.output = "【未启动】" + message + ("\n\n上次结果：\n" + old.output if old.output else "")
        old.phase = "refused"

    def finish(self, kind, task_id, context, outcome, payload, received=""):
        area = self.area_for(kind)
        if self.active.get(area) != (task_id, context) or context != self.context(kind):
            return False
        self.active.pop(area, None)
        state = _Area(phase=outcome, kind=kind, received=received, context=context)
        setattr(self, area, state)
        if outcome != "success":
            state.output = _message(payload)
            if kind == "archive" and outcome == "failure" and getattr(payload, "error_type", "") == "OrganizerError" and state.output == _PREMOVE_ERROR:
                state.phase, state.counts = "blocked", (0, 0)
            elif kind == "archive":
                state.counts = (None, None)
            return True
        if kind == "preview":
            self.before = preview_values(payload)
            self.before_received = received
            state.phase = "preview" if self.before else "unconfirmed"
            state.output = "\n".join(f"{label}：{n}" for label, n in zip(SCREENSHOT_ROWS, self.before)) if self.before else "未返回完整的六项预览数量。"
        elif kind == "archive":
            self.current = preview_values(getattr(payload, "preview", None))
            self.current_received = received
            state.counts = archive_counts(payload)
            messages = getattr(payload, "messages", ())
            state.output = "\n".join(m for m in messages if isinstance(m, str)) if isinstance(messages, (tuple, list)) else "未返回逐项归档消息。"
            if None in state.counts:
                state.phase = "unconfirmed"
                state.output = "归档结果计数待核对。\n" + state.output
            elif state.counts[1]:
                state.phase = "retained"
            elif self.current is None:
                state.phase = "unconfirmed"
            if self.current is not None:
                state.output = "本次归档前检查：\n" + "\n".join(f"{label}：{n}" for label, n in zip(SCREENSHOT_ROWS, self.current)) + "\n\n逐项结果：\n" + state.output
        else:
            state.output = getattr(payload, "output", "")
            if not isinstance(state.output, str):
                state.output = "未返回可显示的原输出。"
            if kind != "selftest":
                state.summary = index_summary(payload)
                if state.summary is None:
                    state.phase = "unconfirmed"
                elif any(state.summary.get(k, 0) for k in ("IndexFailures", "ShortcutDeleteFailures", "ShortcutReadFailures", "RemainingEmptySourceShortcuts", "RemainingMissingTargetShortcuts")):
                    state.phase = "partial"
            elif getattr(payload, "return_code", None) != 0:
                state.phase = "unconfirmed"
        return True

    def removed(self, kind, task_id, context):
        area = self.area_for(kind)
        if self.active.get(area) == (task_id, context):
            self.active.pop(area, None)
            state = getattr(self, area)
            state.phase = "unconfirmed"
            state.output = "任务已结束，但未取得当前完整结果。"

    def comparison(self):
        return tuple((label, self.before[i] if self.before else None, self.current[i] if self.current else None,
                      self.current[i] - self.before[i] if self.current and self.before else None)
                     for i, label in enumerate(SCREENSHOT_ROWS))

    def view(self, area):
        state = getattr(self, area)
        phase = state.phase
        if phase == "invalidated":
            return dict(badge="路径已变化", tone="warning", title="旧路径结果不参与当前对照", description="请按当前路径重新操作；原结果保留在详情中。")
        if phase == "refused":
            return dict(badge="未启动", tone="warning", title="本次操作未启动", description="请查看原入口反馈；上次结果不代表本次已执行。")
        if phase == "running":
            return dict(badge="进行中", tone="info", title="正在预览截图" if state.kind == "preview" else "正在归档截图" if area == "archive" else "正在隔离自检" if area == "selftest" else "正在维护索引", description="请等待当前任务结果；完成前不更新成功数量。")
        if phase == "cancelled":
            return dict(badge="已取消", tone="warning", title="操作已取消", description="未取得完整结果，请按原输出核对。" if state.kind != "preview" else "未形成新的预览结果。")
        if area == "archive":
            if phase == "blocked":
                return dict(badge="已停止", tone="warning", title="两次内部预检不一致，移动前已停止", description="本次没有移动图片。请核对目录变化后重新操作。")
            if phase == "failure":
                return dict(badge="需核对", tone="danger", title="归档未完成，已处理数量待核对" if state.kind == "archive" else "截图预览失败", description="停止前可能已有截图移动，未取得完整结果；请查看错误详情。" if state.kind == "archive" else "未形成新的完整预览，请查看错误详情。")
            if phase == "empty":
                return dict(badge="尚无结果", tone="info", title="本会话尚无截图归档结果", description="可先只读预览数量，再按需要归档；归档会重新检查当前目录。")
            if phase == "preview":
                return dict(badge="已预览", tone="info", title="预览完成，尚未归档", description="上次预览仅供对照，归档按当次检查执行；同名目标不覆盖。")
            if phase == "retained":
                return dict(badge="需核对", tone="warning", title=f"{state.counts[1]:,}张截图已复制，源图未能删除", description="成功归档与两处保留分别计数，请查看逐项结果。")
            if phase == "unconfirmed":
                return dict(badge="待核对", tone="warning", title="未取得可确认的完整归档结果", description="缺少或不一致的字段不能作为成功证据；请核对原输出。")
            changed = self.before is not None and self.current is not None and self.before != self.current
            return dict(badge="有变化" if changed else "无可比预览" if self.before is None else "无需移动" if state.counts == (0, 0) else "已完成",
                        tone="warning" if changed else "info" if self.before is None else "success",
                        title="上次预览有变化，本次归档已完成" if changed else "归档已完成，没有可比的单独预览" if self.before is None else "没有可归档截图" if state.counts == (0, 0) else "截图归档已完成",
                        description="本次按归档前检查执行，变化仅供核对，不是按旧预览自动拦截。" if changed else "没有旧预览时不计算差异；请按本次结果核对。" if self.before is None else "缺目录和同名目标的截图保留在收件箱。")
        if area == "index":
            if phase == "failure":
                return dict(badge="执行失败", tone="danger", title="索引维护未正常完成", description="未取得本次有效汇总，已处理数量待核对；请查看原输出。")
            if phase == "unconfirmed":
                return dict(badge="待核对", tone="warning", title="未返回可用的数字汇总", description="请查看完整输出；未知数量不显示为0。")
            if phase == "partial":
                return dict(badge="部分失败", tone="warning", title="索引维护存在失败或剩余项目", description="请核对本次数字与原输出，可按原流程独立清理重试。")
            if phase == "success":
                return dict(badge="已完成", tone="success", title="独立清理已完成" if state.kind == "index_cleanup" else "索引刷新已完成", description="已完成本轮受管快捷方式维护；视频源文件未修改。")
            return dict(badge="尚无结果", tone="neutral", title="本会话尚无索引维护结果", description="刷新创建和更新索引；独立清理用于重新扫描或重试失败项。")
        if phase == "success":
            return dict(badge="隔离自检通过", tone="success", title="清理规则隔离自检通过", description="自检不读取或修改正式目录，也不代表正式索引已完成维护。")
        if phase in ("failure", "unconfirmed"):
            return dict(badge="自检失败" if phase == "failure" else "待核对", tone="danger" if phase == "failure" else "warning", title="未形成隔离自检通过结论", description="请查看原输出；正式目录没有参与这项自检。")
        return dict(badge="尚未自检", tone="neutral", title="在隔离夹具中检查清理规则", description="不读取或修改正式视频目录和索引目录；自检通过不代表正式索引已完成维护。")
