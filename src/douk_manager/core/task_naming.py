"""Read-only, deterministic task-name formatting; the caller supplies live count."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def quick_task_name(master_total: int, days: int, *, now: datetime | date | None = None) -> str:
    if isinstance(master_total, bool) or not isinstance(master_total, int) or master_total < 1:
        raise ValueError('当前主档没有有效账号编号，无法生成快捷名称。')
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
        raise ValueError('私密参考期限必须是1至3650之间的整数天数。')
    local = timezone(timedelta(hours=8))
    when = now if now is not None else datetime.now(local)
    if isinstance(when, datetime):
        # Naive values supplied by tests/callers denote local wall time.
        when = when.replace(tzinfo=local) if when.tzinfo is None else when.astimezone(local)
    if not isinstance(when, date):
        raise ValueError('无法取得有效的当前日期。')
    return f'A1-A{master_total}_智能跳过{days}D_生成于{when:%Y%m%d}'
