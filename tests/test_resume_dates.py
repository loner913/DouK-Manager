import copy
import unittest
from dataclasses import replace

from douk_manager.core.interrupted_queue import InterruptedQueueError, freeze_json
from douk_manager.core.resume_dates import (apply_template_dates, date_values, date_value_text,
                                           explicit_date, normalize_date_rules)
from test_interrupted_queue import make_snapshot, uid


def custom_dates(earliest="2026/10/01", latest="2026/11/25"):
    return dict(source="custom", earliest=dict(operation="date", value=earliest),
                latest=dict(operation="date", value=latest))


def dated_snapshot(count=20, groups=3):
    snapshot = make_snapshot(count=count, groups=groups)
    templates = []
    for template in snapshot.templates:
        document = template.configuration()
        for index, row in enumerate(document["accounts_urls"]):
            row.update(earliest=f"2020/0{template.ordinal}/0{index % 8 + 1}", latest="")
            row["synthetic_identity_marker"] = f"T{template.ordinal}-A{index + 1}"
        templates.append(replace(template, configuration_json=freeze_json(document)))
    return replace(snapshot, templates=tuple(templates))


class ResumeDateRuleTests(unittest.TestCase):
    def test_non_scalar_source_or_operation_is_rejected_with_fixed_public_error(self):
        tid = uid(101)
        for rule in (dict(source=[]), dict(source={}),
                     dict(source="custom", earliest=dict(operation=[]), latest=dict(operation="keep"))):
            with self.subTest(rule=rule), self.assertRaisesRegex(InterruptedQueueError, "INVALID_DATE_RULE"):
                normalize_date_rules({tid: rule}, (tid,))

    def test_explicit_calendar_leap_and_rejected_formats(self):
        for value in ("2024/02/29", "2000/02/29", "2026/11/25"):
            self.assertTrue(explicit_date(value))
        for value in ("2026/02/29", "1900/02/29", "2026/02/30", "2026-11-25", "2026/1/01", "今天", 30, None):
            self.assertFalse(explicit_date(value))

    def test_closed_template_source_and_fields_reject_account_or_identity_override(self):
        tid = uid(101)
        for rules in ({uid(999): dict(source="current")}, {tid: dict(source="other")},
                      {tid: dict(source="current", accounts_urls=[])},
                      {tid: dict(source="custom", earliest=dict(operation="date", value="2026/02/30"), latest=dict(operation="keep"))},
                      {tid: dict(source="custom", earliest=dict(operation="keep", url="synthetic"), latest=dict(operation="keep"))}):
            with self.subTest(rules=rules), self.assertRaises(InterruptedQueueError):
                normalize_date_rules(rules, (tid,))

    def test_empty_original_and_keep_keep_remain_empty_compatible_rules(self):
        tid = uid(101)
        for rules in (None, {}, {tid: dict(source="original")},
                      {tid: dict(source="custom", earliest=dict(operation="keep"), latest=dict(operation="keep"))}):
            self.assertEqual(normalize_date_rules(rules, (tid,)), {})

    def test_patch_changes_only_two_fields_of_selected_rows(self):
        snapshot = dated_snapshot(count=5, groups=1)
        doc = snapshot.templates[0].configuration(); before = copy.deepcopy(doc)
        rows = copy.deepcopy(doc["accounts_urls"])
        details = apply_template_dates(doc, rows, uid(101), 1, (2, 4), custom_dates())
        for number, row in enumerate(doc["accounts_urls"], 1):
            expected = copy.deepcopy(before["accounts_urls"][number - 1])
            if number in (2, 4): expected.update(earliest="2026/10/01", latest="2026/11/25")
            self.assertEqual(row, expected)
        self.assertEqual(doc["cookie"], before["cookie"])
        self.assertEqual([d["a_number"] for d in details], [2, 4])
        self.assertTrue(all(d["changed"] for d in details))

    def test_current_preserves_per_account_presence_empty_and_relative_types(self):
        doc = dict(accounts_urls=[dict(earliest="2020/01/01"), dict(earliest="2020/01/01"), dict(earliest="2020/01/01")])
        current = [{}, dict(earliest="", latest=7), dict(earliest=2.5, latest="2026/11/25")]
        details = apply_template_dates(doc, current, uid(101), 1, (1, 2, 3), dict(source="current"))
        self.assertEqual(doc["accounts_urls"], current)
        self.assertFalse(details[0]["final"]["earliest"]["present"])
        self.assertIn("缺键", date_value_text(details[0]["final"]["earliest"]))
        self.assertIn("相对规则", date_value_text(details[2]["final"]["earliest"]))
        self.assertIs(type(doc["accounts_urls"][2]["earliest"]), float)

    def test_custom_keep_and_clear_do_not_coerce_original_relative(self):
        doc = dict(accounts_urls=[dict(earliest=30, latest="2026/11/25")])
        rule = dict(source="custom", earliest=dict(operation="keep"), latest=dict(operation="clear"))
        apply_template_dates(doc, [], uid(101), 1, (1,), rule)
        self.assertEqual(doc["accounts_urls"], [dict(earliest=30, latest="")])

    def test_reverse_range_and_uncertain_current_are_not_silently_accepted(self):
        for current, rule in (([], custom_dates("2026/11/25", "2026/10/01")),
                              ([dict(earliest=None)], dict(source="current")),
                              ([dict(earliest="unrecognized")], dict(source="current")),
                              ([dict(earliest=True)], dict(source="current"))):
            with self.subTest(current=current), self.assertRaises(InterruptedQueueError):
                apply_template_dates(dict(accounts_urls=[{}]), current, uid(101), 1, (1,), rule)

    def test_original_unknown_is_retained_without_claiming_validity_or_leaking_value(self):
        doc = dict(accounts_urls=[dict(earliest="SYNTHETIC_UNKNOWN_DATE")])
        detail = apply_template_dates(doc, [], uid(101), 1, (1,))[0]
        self.assertFalse(detail["recognized"])
        self.assertFalse(detail["changed"])
        self.assertEqual(doc["accounts_urls"][0]["earliest"], "SYNTHETIC_UNKNOWN_DATE")
        self.assertNotIn("SYNTHETIC", date_value_text(date_values(doc["accounts_urls"][0])["earliest"]))
