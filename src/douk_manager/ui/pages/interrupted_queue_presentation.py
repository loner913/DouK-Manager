"""Pure, non-sensitive UI projections. No IO and no second resume planner."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

_BEIJING = timezone(timedelta(hours=8))


def snapshot_time_text(value):
    """Display only: a fixed Beijing clock, independent of the host timezone."""
    if not isinstance(value, str) or not value.strip():
        return "时间待核对"
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        local = parsed.replace(tzinfo=_BEIJING) if parsed.tzinfo is None else parsed.astimezone(_BEIJING)
        return f"{local.year}年{local.month}月{local.day}日 {local:%H:%M:%S}"
    except (ValueError, OverflowError):
        return "时间待核对"


def resume_headline(view):
    """Project the existing plan; do not recalculate rollback or eligibility."""
    if view.state == "HISTORICAL":
        return "历史记录，仅供复核"
    if view.plan.review_reason:
        return "暂不能确定续跑起点"
    if not view.plan.templates:
        return "没有可运行账号"
    first = view.plan.templates[0]
    return f"从 A{first.numbers[0]} 继续 · 模板 {first.ordinal}"


def resume_metrics(view):
    if view.plan.review_reason:
        return None, None, None
    return sum(len(t.numbers) for t in view.plan.templates), len(view.plan.pending), len(view.plan.templates)


@dataclass(frozen=True)
class PreviewChecks:
    """Display facts only; never a second planner or an admission decision."""
    title: str
    tone: str
    chips: tuple[tuple[str, str], ...] = ()
    rows: tuple[tuple[str, str], ...] = ()
    expand: bool = False


def preview_checks(view=None, *, phase="idle", parameter_mode="original", message="", runtime_reason=""):
    """Project an accepted preview, or explicitly show that no result exists yet.

    Successful service returns imply the snapshot reader's existing checks ran.
    Saved stop evidence is not a fresh process probe; parameters are a source,
    not a claim about Cookie, network, engine or all download settings.
    """
    if phase == "editing":
        result = PreviewChecks(message or "本次输入已变化，完成编辑后自动核对。", "muted",
            (("旧确认已失效", "muted"),),
            (("当前状态", "保留当前输入；新范围核对完成前不能确认续跑。"),))
    elif phase in {"checking", "listing"}:
        result = PreviewChecks(
            "正在刷新快照列表……" if phase == "listing" else "正在核对所选快照……", "muted",
            (("等待本次完整结果", "muted"),),
            (("当前状态", "结果尚未返回，不显示检查通过，也不沿用上一份快照的结果。"),))
    elif phase == "error":
        result = PreviewChecks(message or "核对未完成，请重新核对所选快照。", "danger",
            (("本次核对未完成", "danger"),),
            (("当前状态", "原错误与记录保留；尚未取得有效结果，不推测具体失败阶段。"),), True)
    elif phase in {"preparing", "reviewing"}:
        result = PreviewChecks(
            "正在确认并准备全部续跑模板……" if phase == "preparing" else "正在登记人工复核……", "info",
            (("等待本次操作完成", "muted"),),
            (("当前阶段", "只展示已有后台任务的整体状态，不提前标记子步骤完成或下载成功。"),))
    elif view is None:
        result = PreviewChecks(message, "muted")
    else:
        plan = view.plan
        historical = view.state == "HISTORICAL"
        problem = plan.review_reason
        conservative = getattr(plan, "conservative_reason", None)
        count = sum(len(t.numbers) for t in plan.templates)
        pending = len(plan.pending)
        reasons = {
            "STOP_NOT_CONFIRMED": "保存时的停止状态尚未确认。",
            "FINAL_EVIDENCE_NOT_FIXED": "停止后的最终证据尚未固定。",
            "TEMPLATE_UNKNOWN": "无法可靠确认当前中断模板。",
            "INCONSISTENT_COMPLETED_TEMPLATES": "已结束模板的顺序与原计划不一致。",
            "INCONSISTENT_FINISHED_QUEUE": "队列结束记录与原模板范围不一致。",
            "INCONSISTENT_POSITION": "中断位置记录不一致。",
        }
        if problem:
            title, tone = "中断位置或保存证据待核对", "warning"
            position = reasons.get(problem, "中断证据不足，尚不能确定本次续跑范围。")
            account = "范围尚未确定；空清单不能视为账号核对通过。"
            chips = (("快照资料已读取", "info"), ("中断证据待核对", "warning"), ("账号范围未确定", "muted"))
        else:
            position = ("仅确认当前模板，账号位置不可靠；按既定规则从该模板首项继续。"
                        if conservative else "已读取保存的最终位置证据；不是重新检测当前引擎进程。")
            account = f"按当前主档核对本次候选：{count}项可运行，{pending}项待处理；缺失、身份变化、永久停用原因另列。"
            title = f"预览核对完成 · {pending}项待处理" if pending else "预览核对完成"
            tone = "warning" if pending or conservative else "info"
            chips = (("快照资料可读", "info"),
                     ("从已确认模板首项恢复", "warning") if conservative else ("保存位置已核对", "info"),
                     (f"{pending}项账号待处理", "warning") if pending else ("账号范围已对照", "info"))
            if not plan.templates:
                title, tone = "本次没有可运行账号，不生成空任务", "warning"
                chips = (chips[0], chips[1], ("没有可运行账号", "warning"))
        if historical:
            title, tone = "历史资料读取完成 · 只供复核", "muted"
            chips = (("历史资料可读", "muted"), ("不能再次接续此记录", "muted"))
            account = "历史范围及当次未纳入项仅供查看；不能据此再次启用确认续跑。"
        source = {"original": "各模板原参数", "current": "当前两项批量运行参数", "custom": "本次两项参数草稿"}.get(parameter_mode, "参数来源待核对")
        rows = (("快照资料", "按当前选中的完整ID读取；文件、清单及结构由原读取链校验。"),
                ("中断证据", position), ("当前主档账号", account),
                ("参数来源", source + "；这表示来源，不代表全部下载参数、Cookie或网络有效。"),
                ("确认后的步骤", "仍会复查版本、主档与计划，再准备完整模板组；当前预览不代表真实下载通过。"))
        result = PreviewChecks(title, tone, chips, rows, bool(problem))
    if runtime_reason:
        return PreviewChecks(runtime_reason, "warning", result.chips,
            result.rows + (("当前操作限制", runtime_reason),), result.expand)
    return result

REASONS = {"PERMANENTLY_DISABLED": "主档已永久停用", "ACCOUNT_MISSING": "当前账号缺失", "IDENTITY_CHANGED": "账号身份已变化"}


RESULT_LABELS = {"private": "私密", "pre_start_error": "进入处理前异常", "no_eligible_works": "无符合条件作品"}


@dataclass(frozen=True)
class ResultTreatment:
    template_id: str
    ordinal: int
    a_number: int
    outcome: str
    treatment: str
    reason: str
    pending: bool = False


@dataclass(frozen=True)
class ResultTreatments:
    rows: tuple[ResultTreatment, ...] = ()
    counts: tuple[tuple[str, int], ...] = ()
    known: bool = False
    historical: bool = False
    note: str = "上次结果明细尚未确认，不推断账号结果；续跑范围仍以当前计划为准。"


def resume_result_treatments(view):
    """Join whitelisted saved facts to the existing plan, without selecting accounts.

    Facts belong to the evidence's current template, never to an ordinal or a
    template's display name. Task indices may be relative to a resumed subset;
    the stable identity here is (template_id, A number), not that row index.
    """
    historical = getattr(view, "state", None) == "HISTORICAL"
    unknown = ResultTreatments(historical=historical)
    if view is None or view.plan.review_reason:
        return unknown
    evidence, snapshot, plan = view.evidence, view.snapshot, view.plan
    if not isinstance(evidence, dict) or evidence.get("gaps") != []:
        return unknown
    owners = {"snapshot_id": snapshot.snapshot_id, "snapshot_digest": snapshot.fingerprint,
              "original_queue_id": snapshot.original_queue_id, "source_run_id": snapshot.source_run_id}
    if evidence.get("schema_version") != 1 or any(evidence.get(key) != value for key, value in owners.items()):
        return unknown
    point = evidence.get("position")
    if not isinstance(point, dict) or point != plan.position.to_dict() or plan.snapshot_id != snapshot.snapshot_id:
        return unknown
    tid = point.get("current_template_id")
    template = next((item for item in snapshot.templates if item.template_id == tid), None)
    if template is None or point.get("kind") != "within_template" or type(point.get("last_confirmed_a_number")) is not int:
        return unknown
    included = {number for item in plan.templates if item.template_id == tid for number in item.numbers}
    pending = {item.a_number: item.reason for item in plan.pending if item.template_id == tid}
    if included.intersection(pending):
        return unknown
    facts = evidence.get("facts")
    if not isinstance(facts, list) or not facts:
        return unknown
    statuses = {}
    supported = {"downloaded", "all_skipped", "no_eligible_works", "private", "error", "interrupted", "pre_start_error"}
    original = set(template.effective_numbers)
    for fact in facts:
        if (not isinstance(fact, dict) or set(fact) != {"task_index", "a_number", "status"}
                or type(fact["a_number"]) is not int or fact["a_number"] not in original
                or type(fact["task_index"]) is not int or fact["task_index"] < 1
                or not isinstance(fact["status"], str) or fact["status"] not in supported):
            return unknown
        statuses.setdefault(fact["a_number"], set()).add(fact["status"])
    if any(len(values) != 1 for values in statuses.values()):
        return ResultTreatments(historical=historical, note="同一账号有多条不同结果，暂不推断上次结果；续跑范围仍以当前计划为准。")
    rows = []
    for number in template.effective_numbers:
        status = next(iter(statuses[number])) if number in statuses else None
        if status not in RESULT_LABELS or number not in included and number not in pending:
            continue
        held = number in pending
        treatment = ("原待处理" if held else "原范围内") if historical else ("待处理" if held else "已纳入续跑")
        reason = REASONS.get(pending[number], "主档账号待核对") if held else "身份与主档核对一致；上次结果不单独排除账号。"
        if historical:
            reason += " 原记录仅供复核，不能再次接续。"
        rows.append(ResultTreatment(tid, template.ordinal, number, RESULT_LABELS[status], treatment, reason, held))
    counts = tuple((label, sum(row.outcome == label for row in rows)) for label in RESULT_LABELS.values()
                   if any(row.outcome == label for row in rows))
    note = ("历史记录仅供复核，不代表本次可执行范围。" if historical else
            "这里只列本次核对范围内的上述结果记录；已纳入表示进入计划，尚未执行。")
    if not rows:
        note = "本次核对范围内，未记录上述三类结果。" if not historical else "历史核对范围内，未记录上述三类结果。"
    return ResultTreatments(tuple(rows), counts, True, historical, note)


STATES = {"SAVED": "已保存，可核对", "HISTORICAL": "历史记录", "REVIEW_REQUIRED": "资料待核对",
          "PREPARED": "已准备", "RUNNING": "运行中", "FINISHED": "运行已结束", "FAILED": "运行失败", "INTERRUPTED": "再次中断"}
TIMINGS = {"off": "不执行", "batch": "每批完成后", "queue": "整队完成后"}
POST_ACTIONS = {"screenshots": "截图归档", "index": "索引刷新", "cleanup": "清理复查"}
POST_STATES = {"PENDING": "待执行", "RUNNING": "执行中", "COMPLETED": "已完成", "FAILED": "失败",
               "UNCERTAIN": "结果待核对", "DISABLED": "未启用"}


def post_text(timing, action, status):
    return f"{TIMINGS.get(timing, '时机待核对')} / {POST_ACTIONS.get(action, '动作待核对')} / {POST_STATES.get(status, '状态待核对')}"


@dataclass(frozen=True)
class SaveInterruptionPreview:
    generation: str
    template: str
    allowed: bool
    reason: str = ""


def resume_reason(view):
    if view.state == "HISTORICAL":
        return "这份记录已被接续，只供查看历史；请明确选择可继续的新快照。"
    if view.plan.review_reason:
        return "中断位置或停止证据待核对；不推断范围，不自动换用其他快照。"
    if not view.plan.templates:
        return "本次没有可运行账号；待处理清单保留，不生成空任务。"
    return ""


def position_text(view):
    point = view.plan.position
    template = next((t for t in view.snapshot.templates if t.template_id == point.current_template_id), None)
    if point.kind == "finished":
        return "原下载已结束；不生成空续跑任务。"
    if point.kind == "between_templates":
        return "处于模板之间，从下一待执行模板首项开始。"
    if template is None:
        return "原中断模板／账号待核对；作品类型：未知。"
    account = f"最后确认 A{point.last_confirmed_a_number}" if point.last_confirmed_a_number else "账号无法可靠确认，从本模板首项"
    return f"原模板 {template.ordinal} · {account} · 作品类型：{view.evidence.get('work_type', '未知')}"


class SnapshotSelection:
    """Identity survives reorder; a filtered/deleted item never selects its neighbour."""
    def __init__(self):
        self.selected_id = None
        self.request = 0

    def select(self, snapshot_id):
        self.selected_id = snapshot_id
        self.request += 1
        return self.request

    def reconcile(self, visible_ids):
        if self.selected_id not in visible_ids:
            self.select(None)

    def matches(self, request, snapshot_id):
        return self.request == request and self.selected_id == snapshot_id


DATE_SOURCES = {"original": "沿用原日期", "current": "使用当前主档日期", "custom": "本次统一设置"}
DATE_ERRORS = {
    "INVALID_DATE_VALUE": "日期无效，请输入有效的YYYY/MM/DD。",
    "DATE_RANGE_REVERSED": "最晚日期早于最早日期，请修正后重新核对。",
    "DATE_SOURCE_UNCERTAIN": "所选日期来源有无法识别的值，请核对或改用明确日期。",
    "INVALID_DATE_RULE": "日期规则待核对，请重新选择。",
    "INVALID_DATE_TEMPLATE": "日期所属模板已变化，请重新核对所选快照。",
}


def date_input_error(value):
    """Explain calendar input only; never infer an account's publication history."""
    import re
    from ...core.resume_dates import explicit_date
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return "日期格式无效，请改为 " + value.replace("-", "/") + "（YYYY/MM/DD）。"
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
        return "日期格式无效，请按 YYYY/MM/DD 填写，例如 2026/11/01。"
    if not explicit_date(value):
        return f"日期无效：{value} 不存在，请检查月份和天数。"
    return ""


def resume_date_rows(view):
    """Only project the planner's exact identity/range; no account selection IO."""
    from ...core.interrupted_queue import parse_json
    from ...core.resume_dates import date_values
    raw = parse_json(getattr(view.plan, "date_details_json", '{"accounts":[]}'))["accounts"]
    if raw:
        return tuple(raw)
    originals = {t.template_id: t for t in view.snapshot.templates}
    rows = []
    for template in view.plan.templates:
        original = originals[template.template_id].configuration()["accounts_urls"]
        final = template.configuration()["accounts_urls"]
        for number in template.numbers:
            before, after = date_values(original[number - 1]), date_values(final[number - 1])
            rows.append(dict(template_id=template.template_id, ordinal=template.ordinal, a_number=number,
                             source="original", original=before, final=after, changed=before != after))
    return tuple(rows)


def resume_date_text(values):
    from ...core.resume_dates import date_value_text
    return " → ".join(date_value_text(values[key]) for key in ("earliest", "latest"))
