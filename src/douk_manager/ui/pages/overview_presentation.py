"""Read-only presentation of the existing completed-task evidence."""

from dataclasses import dataclass


STATUS_NAMES = (
    ("downloaded", "有新作品"), ("all_skipped", "全部跳过"),
    ("no_eligible_works", "无符合条件"), ("private", "私密账号"),
    ("error", "处理异常"), ("interrupted", "处理中断"),
)
METRIC_EXPLANATIONS = {
    "planned": ("计划账号", "上次任务日志汇总中的计划处理账号数。未开始、进入处理前异常等情况也可能占用计划数。", "依据：上次任务日志中的计划数。"),
    "started": ("成功账号", "主状态为“有新作品下载”的账号处理次数。一个账号下载多个作品，这里仍按一次账号处理计数。", "依据：上次任务中有新作品的账号处理次数。"),
    "complete": ("失败账号", "沿用当前程序口径：全部跳过、无符合条件、私密、处理异常、处理中断五个主状态之和。其中跳过或私密也计入此卡。", "依据：上次任务的六类主状态；分类证据不足时显示 —。"),
    "anomaly": ("下载文件", "只有任务结果实际提供文件计数证据时才显示数字。当前任务未提供文件计数时显示 —，不能用成功账号数推算。", "依据：任务结果明确提供的文件计数。"),
    "not_started": ("待处理观察", "当前 W 观察名单中到期、等待复查的记录数。它来自当前观察名单，不随所选任务变化。", "依据：当前观察名单的到期提醒。"),
    "reliable": ("可靠性", "按现有任务解析结果的证据可靠标记显示。它说明任务证据是否足以解释结果，不是成功率或预计下载效果。", "依据：同一次任务的日志证据可靠性结论。"),
}


def status_key(status):
    return str(getattr(status, "value", status))


@dataclass(frozen=True)
class LegendEntry:
    key: str
    name: str
    count: int | None
    ratio: str
    enabled: bool


@dataclass(frozen=True)
class Composition:
    rows: tuple[LegendEntry, ...]
    valid: bool
    total: int | None
    note: str


def composition(snapshot):
    if snapshot is None:
        return Composition((), False, None, "尚无可用任务结果")
    counts = {status_key(s): v for s, v in snapshot.main_status_counts}
    values = tuple(counts.get(key) for key, _ in STATUS_NAMES)
    total = snapshot.started_count
    valid = (all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values)
             and isinstance(total, int) and total >= 0 and sum(values) == total)
    complete = bool(snapshot.details_complete)
    rows = tuple(LegendEntry(key, name, value,
        f"{value / total:.1%}" if valid and total else "—",
        bool(valid and complete and value > 0))
        for (key, name), value in zip(STATUS_NAMES, values) if not valid or value > 0)
    note = ("点击一行，在结果看板查看同一次任务的对应账号。" if valid and complete
            else "分类或明细证据不足；暂不可按主状态跳转。")
    if valid and total == 0:
        note = "本任务没有已开始账号；主状态合计为 0 次。"
    return Composition(rows, valid, total if valid else None, note)


def attention_status(row):
    key = status_key(row.status)
    names = dict(STATUS_NAMES, pre_start_error="进入处理前异常", not_started="未开始")
    return key, names.get(key, "状态未知"), bool(row.completed_with_anomaly)
