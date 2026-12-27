"""Validate effective account dates before any configuration is committed."""
from __future__ import annotations

import re
from datetime import date, timedelta
from functools import lru_cache
from math import isfinite

from .resume_dates import explicit_date
from .selector import compact_numbers

DEFAULT_START = date(2016, 9, 20)


class TaskDateError(ValueError):
    pass


@lru_cache(maxsize=256)
def _calendar(value: str) -> date:
    if value == "0":
        raise TaskDateError("请改填具体日期或明确选择“清空”，不能用 0 代替。")
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise TaskDateError("日期应使用斜杠，请改为 " + value.replace("-", "/") + "。")
    if not explicit_date(value):
        raise TaskDateError("请填写有效日期 YYYY/MM/DD，例如 2026/11/16。")
    return date.fromisoformat(value.replace("/", "-"))


def custom_start(text: str) -> int | str:
    value = text.strip()
    if not value:
        raise TaskDateError("请输入正整数天数或 YYYY/MM/DD。取消起始限制请选择“清空”。")
    if re.fullmatch("[0-9]+", value):
        significant = value.lstrip("0")
        if not significant:
            raise TaskDateError("0 会从 2016/09/20 开始。只下当天请填写当天日期，放开限制请选择“清空”。")
        if len(significant) > 7 or int(significant) >= date.max.toordinal():
            raise TaskDateError("天数超出日期范围，请减少天数。")
        return int(significant)
    if value.startswith("-") or "." in value:
        raise TaskDateError("天数必须为正整数，例如 7。")
    _calendar(value)
    return value


def _resolve(value, base: date, *, earliest: bool) -> date:
    if value == "":
        return DEFAULT_START if earliest else base
    if isinstance(value, str):
        return _calendar(value)
    if type(value) not in (int, float) or not 0 <= value < base.toordinal() or not isfinite(value):
        raise TaskDateError("日期或天数无效，请使用正整数天数或 YYYY/MM/DD。")
    if earliest and value == 0:
        raise TaskDateError("0 会从 2016/09/20 开始，请改填具体日期或明确选择“清空”。")
    # Match the engine: date subtraction uses the day component of timedelta.
    return base - timedelta(days=value)


def date_groups(accounts, numbers, *, rule=None, today=None, source="任务"):
    today = today or date.today()
    groups = {}
    for number in numbers:
        row = accounts[number - 1]
        key = "最晚日期"
        try:
            end = _resolve(row.get("latest", ""), today, earliest=False)
            key = "最早日期"
            start_value = rule.value if rule and rule.change else row.get("earliest", "")
            start = _resolve(start_value, end, earliest=True)
            if start > end:
                raise TaskDateError(f"最早日期 {start:%Y/%m/%d} 晚于最晚日期 {end:%Y/%m/%d}。")
        except TaskDateError as exc:
            raise TaskDateError(f"{source} A{number} {key} · {exc}") from exc
        if start_value == "":
            origin = "明确清空" if rule and rule.change else "默认起点"
        elif isinstance(start_value, str):
            origin = "指定日期"
        else:
            origin = f"倒推 {start_value} 天"
        if rule and not rule.change:
            origin = "保持原值 · " + origin
        groups.setdefault((origin, start, end), []).append(number)
    return tuple(
        f"{origin} · {start:%Y/%m/%d} 至 {end:%Y/%m/%d} · {len(ids)} 个账号（{compact_numbers(ids)}）"
        for (origin, start, end), ids in groups.items()
    )


def validate_active(document, source):
    rows = document["accounts_urls"]
    enabled = (n for n, row in enumerate(rows, 1)
               if isinstance(row, dict) and row.get("enable", True)
               and isinstance(row.get("url"), str) and row["url"].strip())
    return date_groups(rows, enabled, source=source)

