"""Read-only projection of the existing watchlist preview and final-result contracts."""
from __future__ import annotations

from dataclasses import dataclass

from ...core.watchlist_promotion import PromotionPreview, PromotionResult


@dataclass(frozen=True)
class WatchlistView:
    phase: str
    title: str
    message: str
    tone: str = "info"
    steps: tuple[str, str, str] = ("wait", "wait", "wait")
    target_a: int | None = None
    existing: bool = False
    evidence: tuple[tuple[str, str, str], ...] = ()


class WatchlistDisplaySession:
    """In-memory display provenance. It neither dispatches nor completes business work."""

    def __init__(self):
        self.pending = None
        self.result = None
        self.error = None
        self.preview_request = None
        self._observed = set()

    def observe(self, bindings, record, revision):
        current = set(bindings)
        for task_id, key in bindings.items():
            if task_id not in self._observed and key == "watchlist_promotion_preview" and record is not None:
                self.preview_request = (int(record["w_id"]), revision, task_id)
                self.error = None
            if self.pending is not None and key == "watchlist_promotion_write":
                self.pending["task_id"] = task_id
        self._observed = current
        if self.pending and self.pending.get("task_id") and self.pending["task_id"] not in current:
            self.error = (self.pending["w"], self.pending["revision"], "本次结果尚未确认，请刷新并重新预览。", True)
            self.pending = None

    def begin(self, w_id, revision, preview):
        self.pending = dict(w=w_id, revision=revision, preview=preview, task_id=None)
        self.result = self.error = None

    def rejected(self):
        if self.pending and self.pending["task_id"] is None:
            self.pending = None

    def previewed(self, preview):
        if isinstance(preview, PromotionPreview):
            self.error = None
            self.preview_request = None

    def succeeded(self, result):
        pending = self.pending
        if (not isinstance(result, PromotionResult) or pending is None
                or result.w_id != pending["w"] or result.revision <= pending["revision"]):
            return False
        self.result = (result, pending["revision"])
        self.pending = self.error = None
        return True

    def failed(self, message, *, writing=False):
        if writing and self.pending is not None:
            self.error = (self.pending["w"], self.pending["revision"], str(message), True)
            self.pending = None
        elif not writing and self.preview_request is not None:
            w_id, revision, _ = self.preview_request
            self.error = (w_id, revision, str(message), False)
            self.preview_request = None


def valid_preview(record, revision, preview):
    return (preview if isinstance(record, dict) and isinstance(preview, PromotionPreview)
            and preview.w_id == int(record["w_id"]) and preview.revision == revision else None)


def project_watchlist(record, revision, preview, *, ready, busy, session):
    if not isinstance(record, dict):
        return WatchlistView("none", "选择一条观察记录", "单击左侧一行，查看这条 W 记录的转正步骤与备注历史。")
    w_id = int(record["w_id"])
    state = record.get("state")
    recovery = record.get("promotion_recovery") is not None
    preview = valid_preview(record, revision, preview)
    result = None
    if session.result is not None:
        candidate, original_revision = session.result
        if candidate.w_id == w_id and revision in (original_revision, candidate.revision):
            result = candidate
    existing = bool(preview and preview.formal_status in {"formal_exists", "recovery_ready"})
    if result is not None:
        existing = result.recovered_existing or result.formal_status in {"formal_exists", "recovery_ready"}
    a = (result.a_number if result else (preview.existing_a_number or preview.next_a_number)
         if preview else record.get("promoted_a_number"))
    phase, tone, steps = "initial", "info", ("current", "wait", "wait")
    title, message = "尚未预览转正", "先做只读预览，核对身份与正式重复状态；预览不会自动加入正式账号。"
    if state == "archived":
        phase, steps = "archived", ("wait", "wait", "wait")
        title = "已归档记录"
        message = "归档停止复查安排，W 编号和原历史保留。恢复观察时需重新设置复查时间。"
    elif result is not None:
        phase, tone, steps = "success", "success", ("done", "done", "done")
        title = "恢复完成，未重复追加" if existing else "转正完成"
        message = ("正式两文件已有目标，本次未追加；W 状态已更新为已转正。" if existing
                   else "正式两文件写入并复读完成，W 状态已更新为已转正。")
    elif state == "promoted":
        phase, steps = "history", ("wait", "wait", "wait")
        title, message = "历史转正记录", "当前 W 记录显示已转正。本次会话未重新核验正式两文件，不把历史状态当作本次校验结果。"
    elif session.pending and session.pending["w"] == w_id and busy:
        phase, steps = "writing", ("done", "done", "current")
        admitted = session.pending["preview"]
        existing = isinstance(admitted, PromotionPreview) and admitted.formal_status in {"formal_exists", "recovery_ready"}
        a = (admitted.existing_a_number or admitted.next_a_number) if isinstance(admitted, PromotionPreview) else None
        title = "正在完成 W 状态" if existing else "正在执行转正"
        message = "请等待本次最终结果。进入写入后不可取消，请保持程序打开；不显示推测的逐项进度。"
    elif not ready:
        phase, steps = "not-ready", ("wait", "wait", "wait")
        title, message = "当前管理器尚未就绪", "仅展示已载入的记录；当前不可刷新或执行观察名单操作。"
    elif busy:
        phase = "busy"
        title, message = "观察名单操作进行中", "当前观察名单操作尚未结束，相关动作暂不可用。"
    elif session.error and session.error[0] == w_id and session.error[1] == revision:
        writing_failure = session.error[3]
        phase, tone = "failed", "danger"
        steps = ("wait", "wait", "error") if writing_failure else ("error", "wait", "wait")
        title = "本次结果尚未确认" if writing_failure else "本次预检未通过"
        message = session.error[2] + " 请查看下方操作结果；未确认的项目不会标为成功。"
    elif preview is not None:
        if preview.formal_status in {"available", "formal_exists", "recovery_ready"}:
            phase, steps = "ready", ("done", "current", "wait")
            title = "正式目标已存在" if existing else "可新增正式账号"
            message = ("正式 JSON 与 Excel 的目标记录已核对一致；本次只补 W 状态，不重复加入正式账号。" if existing
                       else "当前预览可新增正式账号；目标编号仅供预览，执行前仍会按原规则再次检查。")
        elif preview.formal_status == "retry_required" and recovery:
            phase, tone, steps = "retry", "warning", ("done", "current", "wait")
            title = "需要明确重试一次"
            message = "程序本次预览已核对正式 JSON 与 Excel，均未发现该账号。不会自动重试；执行前还会再次检查。"
        else:
            phase, tone, steps = "blocked", "danger", ("error", "wait", "wait")
            title, message = "当前预览未通过", f"预览状态：{preview.formal_status}；消息代码：{preview.message_code}。请核对操作结果后重新预览。"
    elif recovery:
        phase, tone = "recovery", "warning"
        title, message = "请先重新预览核验", "有未完成转正记录，但当前尚无有效预览。先由程序重新核验，再显示原确认或明确重试入口。"
    rows = (
        ("账号 JSON", "预检已核对" if existing else "待执行", "原有目标，本次不追加" if existing else "确认后追加并复读"),
        ("正式 Excel", "预检已核对" if existing else "待执行", "原有目标，本次不追加" if existing else "确认后写入并复读"),
        ("W 状态", "待执行", "正式两文件满足条件后，更新为已转正"),
    )
    if phase == "writing":
        rows = tuple((target, "等待最终结果", detail) for target, _, detail in rows)
    elif phase == "success":
        rows = (("账号 JSON", "已核对" if existing else "完成", "原有目标已核对，本次未追加" if existing else "已追加并通过复读"),
                ("正式 Excel", "已核对" if existing else "完成", "原有目标已核对，本次未追加" if existing else "已写入并通过复读"),
                ("W 状态", "已转正", f"W{w_id} → A{result.a_number}，W 记录和历史保留"))
    elif phase == "history":
        rows = (("账号 JSON", "本次未核验", "不据历史 W 状态推断当前正式文件"),
                ("正式 Excel", "本次未核验", "不据历史 W 状态推断当前正式文件"),
                ("W 状态", "历史已转正", f"记录关联 A{a}"))
    elif phase == "retry":
        rows = (("账号 JSON", "预检未发现目标", "明确重试前，程序会再次自动核对"),
                ("正式 Excel", "预检未发现目标", "明确重试前，程序会再次自动核对"),
                ("W 状态", "待恢复", "仅显式重试一次，不自动循环"))
    elif phase == "failed" and session.error[3]:
        rows = (("账号 JSON", "待核对", "以重新预览和最终结果为准"),
                ("正式 Excel", "待核对", "以重新预览和最终结果为准"),
                ("W 状态", "待核对", "转正待恢复，未完成" if recovery else "本次结果尚未确认"))
    elif phase != "ready":
        rows = tuple((target, "尚无结果", "以有效预览和最终结果为准") for target, _, _ in rows)
    return WatchlistView(phase, title, message, tone, steps, a, existing, rows)
