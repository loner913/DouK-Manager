"""Closed, per-template date rules; never reads files or selects accounts."""
from copy import deepcopy
from datetime import datetime
from math import isfinite
import re

from .interrupted_queue import freeze_json, parse_json, require

DATE_KEYS = ("earliest", "latest")


def explicit_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
        return False
    try:
        datetime.strptime(value, "%Y/%m/%d")
        return True
    except ValueError:
        return False


def normalize_date_rules(rules, template_ids):
    require(rules is None or isinstance(rules, dict), "INVALID_DATE_RULE")
    rules = parse_json(freeze_json({} if rules is None else rules))
    require(set(rules) <= set(template_ids), "INVALID_DATE_TEMPLATE")
    result = {}
    for tid, rule in rules.items():
        require(isinstance(rule, dict), "INVALID_DATE_RULE")
        source = rule.get("source")
        require(isinstance(source, str) and source in {"original", "current", "custom"}, "INVALID_DATE_RULE")
        if source != "custom":
            require(set(rule) == {"source"}, "INVALID_DATE_RULE")
        else:
            require(set(rule) == {"source", *DATE_KEYS}, "INVALID_DATE_RULE")
            for key in DATE_KEYS:
                field = rule[key]
                require(isinstance(field, dict), "INVALID_DATE_RULE")
                operation = field.get("operation")
                require(isinstance(operation, str) and operation in {"keep", "clear", "date"}, "INVALID_DATE_RULE")
                require(set(field) == ({"operation", "value"} if operation == "date" else {"operation"}),
                        "INVALID_DATE_RULE")
                if operation == "date":
                    require(explicit_date(field["value"]), "INVALID_DATE_VALUE")
            if all(rule[key]["operation"] == "keep" for key in DATE_KEYS):
                continue
            if all(rule[key]["operation"] == "date" for key in DATE_KEYS):
                require(rule["earliest"]["value"] <= rule["latest"]["value"], "DATE_RANGE_REVERSED")
        if source != "original":
            result[tid] = rule
    return result


def date_values(row):
    """Presence is significant: missing, empty string and null are different."""
    return {key: dict(present=key in row, value=deepcopy(row.get(key))) for key in DATE_KEYS}


def _known(value):
    if not value["present"] or value["value"] == "":
        return True
    raw = value["value"]
    try:
        return explicit_date(raw) or (type(raw) in (int, float) and isfinite(raw) and raw >= 0)
    except OverflowError:
        return False


def _validate_values(values):
    require(all(_known(values[key]) for key in DATE_KEYS), "DATE_SOURCE_UNCERTAIN")
    start, end = (values[key]["value"] for key in DATE_KEYS)
    if explicit_date(start) and explicit_date(end):
        require(start <= end, "DATE_RANGE_REVERSED")


def apply_template_dates(configuration, current_rows, template_id, ordinal, numbers, rule=None):
    """Only callers' already-eligible numbers can be patched, and only two keys."""
    rows = configuration["accounts_urls"]
    source = rule["source"] if rule else "original"
    details = []
    for number in numbers:
        row = rows[number - 1]
        before = date_values(row)
        after = deepcopy(before)
        if source == "current":
            after = date_values(current_rows[number - 1])
        elif source == "custom":
            for key in DATE_KEYS:
                field = rule[key]
                if field["operation"] != "keep":
                    after[key] = dict(present=True, value="" if field["operation"] == "clear" else field["value"])
        if source != "original":
            _validate_values(after)
            for key in DATE_KEYS:
                if after[key]["present"]:
                    row[key] = deepcopy(after[key]["value"])
                else:
                    row.pop(key, None)
        details.append(dict(template_id=template_id, ordinal=ordinal, a_number=number,
                            source=source, original=before, final=after, changed=before != after,
                            recognized=all(_known(after[key]) for key in DATE_KEYS)))
    return details


def date_value_text(value):
    if not value["present"]:
        return "未指定（缺键）"
    raw = value["value"]
    if raw == "":
        return "未指定（空值）"
    if explicit_date(raw):
        return raw
    if type(raw) in (int, float) and _known(value):
        return f"相对规则：{raw}天（运行时解析）"
    return "原日期值待核对"
