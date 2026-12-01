from __future__ import annotations

import copy
import unittest
from dataclasses import replace

from douk_manager.core.interrupted_queue import InterruptionPosition, InterruptedQueueError, freeze_json
from douk_manager.core.queue_resume_plan import build_resume_plan, confirm_resume_plan, validate_confirmation
from test_interrupted_queue import make_master, make_snapshot, uid, within


class QueueResumePlanTests(unittest.TestCase):
    def confirm(self, plan, snapshot, master, **kwargs):
        return confirm_resume_plan(plan, snapshot, master, confirmation_id=uid(500), expected_revision=0, **kwargs)

    def test_A138_rolls_back_to_A129_and_keeps_following_templates(self):
        snapshot = make_snapshot()
        plan = build_resume_plan(snapshot, within(snapshot), make_master(snapshot))
        self.assertEqual(plan.templates[0].numbers, tuple(range(129, 181)))
        self.assertEqual(plan.templates[1].numbers, tuple(range(1, 181)))
        self.assertEqual(tuple(t.template_id for t in plan.templates), tuple(t.template_id for t in snapshot.templates))

    def test_no_rollback_into_a_normally_completed_template(self):
        snapshot = make_snapshot()
        plan = build_resume_plan(snapshot, within(snapshot, 3, ordinal=2), make_master(snapshot))
        self.assertEqual(tuple(t.ordinal for t in plan.templates), (2, 3))
        self.assertEqual(plan.templates[0].numbers, tuple(range(1, 181)))

    def test_noncontiguous_A_numbers_are_counted_by_execution_order(self):
        numbers = tuple(range(10, 151, 10))
        snapshot = make_snapshot(count=150, groups=1, effective=numbers)
        plan = build_resume_plan(snapshot, within(snapshot, 140), make_master(snapshot))
        self.assertEqual(plan.templates[0].numbers, tuple(range(50, 151, 10)))

    def test_fewer_than_ten_accounts_start_at_first_effective_item(self):
        snapshot = make_snapshot(count=90, groups=1, effective=(2, 17, 90))
        plan = build_resume_plan(snapshot, within(snapshot, 90), make_master(snapshot))
        self.assertEqual(plan.templates[0].numbers, (2, 17, 90))

    def test_between_templates_starts_next_template_without_replaying_previous(self):
        snapshot = make_snapshot()
        point = InterruptionPosition("between_templates", (snapshot.templates[0].template_id,),
                                     engine_stopped=True, evidence_final=True)
        plan = build_resume_plan(snapshot, point, make_master(snapshot))
        self.assertEqual(tuple(t.ordinal for t in plan.templates), (2, 3))

    def test_known_template_with_unknown_or_unmappable_anchor_is_conservative(self):
        snapshot = make_snapshot(count=20, groups=1)
        for number in (None, 999):
            plan = build_resume_plan(snapshot, within(snapshot, number), make_master(snapshot))
            self.assertEqual(plan.templates[0].numbers, tuple(range(1, 21)))
            self.assertEqual(plan.conservative_reason, "CURRENT_TEMPLATE_FROM_FIRST_ACCOUNT")

    def test_unknown_template_stop_or_final_evidence_blocks_confirmation(self):
        snapshot = make_snapshot()
        master = make_master(snapshot)
        points = (InterruptionPosition("unknown_template", engine_stopped=True, evidence_final=True),
                  within(snapshot, engine_stopped=False), within(snapshot, evidence_final=False))
        for point in points:
            plan = build_resume_plan(snapshot, point, master)
            self.assertIsNotNone(plan.review_reason)
            self.assertFalse(plan.templates)
            with self.assertRaises(InterruptedQueueError):
                self.confirm(plan, snapshot, master)

    def test_inconsistent_completed_order_is_not_silently_repaired(self):
        snapshot = make_snapshot()
        point = within(snapshot, completed_template_ids=(snapshot.templates[1].template_id,))
        plan = build_resume_plan(snapshot, point, make_master(snapshot))
        self.assertEqual(plan.review_reason, "INCONSISTENT_COMPLETED_TEMPLATES")

    def test_finished_queue_has_no_empty_runnable_group(self):
        snapshot = make_snapshot()
        point = InterruptionPosition("finished", tuple(t.template_id for t in snapshot.templates),
                                     engine_stopped=True, evidence_final=True)
        master = make_master(snapshot)
        plan = build_resume_plan(snapshot, point, master)
        self.assertIsNone(plan.review_reason)
        self.assertEqual(plan.templates, ())
        with self.assertRaises(InterruptedQueueError):
            self.confirm(plan, snapshot, master)

    def test_disabled_changed_and_missing_accounts_are_explicit_pending_items(self):
        snapshot = make_snapshot(count=4, groups=1)
        master = make_master(snapshot)
        master["accounts_urls"][0]["enable"] = False
        master["accounts_urls"][1]["url"] = "synthetic-other-identity"
        master["accounts_urls"].pop()
        plan = build_resume_plan(snapshot, within(snapshot, 2), master)
        self.assertEqual([(p.a_number, p.reason) for p in plan.pending],
                         [(1, "PERMANENTLY_DISABLED"), (2, "IDENTITY_CHANGED"), (4, "ACCOUNT_MISSING")])
        self.assertEqual(plan.templates[0].numbers, (3,))
        rows = plan.templates[0].configuration()["accounts_urls"]
        self.assertEqual([row["enable"] for row in rows], [False, False, True, False])

    def test_pending_requires_explicit_confirmation_of_the_remaining_accounts(self):
        snapshot = make_snapshot(count=3, groups=1)
        master = make_master(snapshot)
        master["accounts_urls"][0]["enable"] = False
        plan = build_resume_plan(snapshot, within(snapshot, 2), master)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.confirm(plan, snapshot, master)
        self.assertEqual(caught.exception.code, "PENDING_ACCOUNTS_REQUIRE_CONFIRMATION")
        confirmed = self.confirm(plan, snapshot, master, accept_pending=True)
        self.assertEqual(confirmed.plan.templates[0].numbers, (2, 3))

    def test_all_pending_cannot_create_an_empty_group_even_when_accepted(self):
        snapshot = make_snapshot(count=2, groups=1)
        master = make_master(snapshot)
        for row in master["accounts_urls"]:
            row["enable"] = False
        plan = build_resume_plan(snapshot, within(snapshot, 2), master)
        self.assertEqual(len(plan.pending), 2)
        with self.assertRaises(InterruptedQueueError):
            self.confirm(plan, snapshot, master, accept_pending=True)

    def test_failed_profile_retrieval_does_not_remove_unchanged_url_inputs(self):
        snapshot = make_snapshot(count=3, groups=1)
        master = make_master(snapshot)
        master["accounts_urls"][1]["mark"] = "synthetic retrieval failed"
        plan = build_resume_plan(snapshot, within(snapshot, 2), master)
        self.assertEqual(plan.templates[0].numbers, (1, 2, 3))
        self.assertEqual(plan.pending, ())

    def test_original_cookie_and_rows_remain_attached_to_original_A_identity(self):
        snapshot = make_snapshot(count=20, groups=1)
        master = make_master(snapshot)
        original = snapshot.templates[0].configuration()
        plan = build_resume_plan(snapshot, within(snapshot, 19), master)
        result = plan.templates[0].configuration()
        self.assertEqual(result["cookie"], "SYNTHETIC_COOKIE_OLD")
        self.assertEqual(len(result["accounts_urls"]), 20)
        for n, row in enumerate(result["accounts_urls"], start=1):
            self.assertEqual({k: v for k, v in row.items() if k != "enable"},
                             {k: v for k, v in original["accounts_urls"][n - 1].items() if k != "enable"})

    def test_original_parameters_per_template_and_default_shutdown_off(self):
        snapshot = make_snapshot(count=4)
        plan = build_resume_plan(snapshot, within(snapshot, 3), make_master(snapshot))
        self.assertEqual([t.run_options()["rest_seconds"] for t in plan.templates], [30, 60, 90])
        self.assertTrue(all(t.run_options()["shutdown_after"] is False for t in plan.templates))
        self.assertTrue(all(t.run_options()["shutdown_after"] is True for t in snapshot.templates))
        self.assertEqual(plan.original_post_options_json, snapshot.original_post_options_json)

    def test_temporary_overrides_do_not_change_originals_or_another_template(self):
        snapshot = make_snapshot(count=4)
        master = make_master(snapshot)
        before = copy.deepcopy(master), snapshot.to_dict()
        tid = snapshot.templates[0].template_id
        plan = build_resume_plan(snapshot, within(snapshot, 3), master,
                                 configuration_overrides={tid: {"quality": "temporary"}},
                                 run_option_overrides={tid: {"rest_seconds": 5, "batch_accounts": 7}})
        self.assertEqual(plan.templates[0].configuration()["quality"], "temporary")
        self.assertEqual(plan.templates[1].configuration()["quality"], "original")
        self.assertEqual(plan.templates[0].run_options()["rest_seconds"], 5)
        self.assertEqual((master, snapshot.to_dict()), before)
        again = build_resume_plan(snapshot, within(snapshot, 3), master)
        self.assertEqual(again.templates[0].run_options()["rest_seconds"], 30)

    def test_cookie_and_account_table_cannot_be_changed_as_parameter_overrides(self):
        snapshot = make_snapshot(count=4, groups=1)
        master = make_master(snapshot)
        tid = snapshot.templates[0].template_id
        for value in ({"cookie": "SYNTHETIC_REPLACEMENT"}, {"accounts_urls": []}, {"run_command": "other"}):
            with self.subTest(field=next(iter(value))), self.assertRaises(InterruptedQueueError):
                build_resume_plan(snapshot, within(snapshot, 3), master, configuration_overrides={tid: value})

    def test_relevant_master_change_invalidates_confirmation(self):
        snapshot = make_snapshot(count=20, groups=1)
        master = make_master(snapshot)
        plan = build_resume_plan(snapshot, within(snapshot, 19), master)
        confirmed = self.confirm(plan, snapshot, master)
        master["accounts_urls"][15]["enable"] = False
        with self.assertRaises(InterruptedQueueError) as caught:
            validate_confirmation(confirmed, snapshot, master)
        self.assertEqual(caught.exception.code, "MASTER_CHANGED")

    def test_unrelated_accounts_and_current_cookie_do_not_invalidate_preview(self):
        snapshot = make_snapshot(count=20, groups=1)
        master = make_master(snapshot)
        plan = build_resume_plan(snapshot, within(snapshot, 19), master)
        confirmed = self.confirm(plan, snapshot, master)
        master["accounts_urls"][0]["url"] = "synthetic-unrelated-replacement"
        master["accounts_urls"].append(dict(url="synthetic-inserted-later", enable=True))
        master["cookie"] = "SYNTHETIC_LATER_COOKIE"
        validate_confirmation(confirmed, snapshot, master)

    def test_same_name_snapshot_or_changed_snapshot_cannot_replace_selected_ID(self):
        snapshot = make_snapshot(count=4, groups=1)
        master = make_master(snapshot)
        confirmed = self.confirm(build_resume_plan(snapshot, within(snapshot, 3), master), snapshot, master)
        another = replace(snapshot, snapshot_id=uid(20))
        with self.assertRaises(InterruptedQueueError) as caught:
            validate_confirmation(confirmed, another, master)
        self.assertEqual(caught.exception.code, "SNAPSHOT_CHANGED")

    def test_changed_plan_content_is_rejected_even_with_a_recomputed_digest(self):
        snapshot = make_snapshot(count=4, groups=1)
        master = make_master(snapshot)
        plan = build_resume_plan(snapshot, within(snapshot, 3), master)
        document = plan.templates[0].configuration()
        document["cookie"] = "SYNTHETIC_FORGED"
        forged = replace(plan, templates=(replace(plan.templates[0], configuration_json=freeze_json(document)),))
        with self.assertRaises(InterruptedQueueError) as caught:
            self.confirm(forged, snapshot, master)
        self.assertEqual(caught.exception.code, "PLAN_CHANGED")


class ResumeDatePlanTests(unittest.TestCase):
    def test_default_dates_are_byte_compatible_and_each_original_is_preserved(self):
        from test_resume_dates import dated_snapshot
        snapshot = dated_snapshot(count=20)
        master = make_master(snapshot)
        old = build_resume_plan(snapshot, within(snapshot, 19), master)
        empty = build_resume_plan(snapshot, within(snapshot, 19), master, date_rules={})
        original = build_resume_plan(snapshot, within(snapshot, 19), master,
            date_rules={t.template_id: dict(source="original") for t in snapshot.templates})
        self.assertEqual(old.to_dict(), empty.to_dict())
        self.assertEqual(old.fingerprint, original.fingerprint)
        self.assertNotIn("date_rules", old.to_dict())
        for original_template, prepared in zip(snapshot.templates, old.templates):
            for n in prepared.numbers:
                self.assertEqual(prepared.configuration()["accounts_urls"][n - 1]["earliest"],
                                 original_template.configuration()["accounts_urls"][n - 1]["earliest"])

    def test_dates_do_not_touch_rollback_completed_pending_or_other_templates(self):
        from test_resume_dates import dated_snapshot, custom_dates
        snapshot = dated_snapshot(count=20)
        master = make_master(snapshot); master["accounts_urls"][14]["enable"] = False
        tid = snapshot.templates[1].template_id
        before = copy.deepcopy(master), snapshot.to_dict()
        plan = build_resume_plan(snapshot, within(snapshot, 19, ordinal=2), master,
                                 date_rules={tid: custom_dates()})
        self.assertEqual(plan.templates[0].numbers, tuple(n for n in range(10, 21) if n != 15))
        self.assertEqual([t.ordinal for t in plan.templates], [2, 3])
        for template in plan.templates:
            original = snapshot.templates[template.ordinal - 1].configuration()
            for n, row in enumerate(template.configuration()["accounts_urls"], 1):
                expected = copy.deepcopy(original["accounts_urls"][n - 1]); expected["enable"] = n in template.numbers
                if template.template_id == tid and n in template.numbers:
                    expected.update(earliest="2026/10/01", latest="2026/11/25")
                self.assertEqual(row, expected)
        self.assertEqual((master, snapshot.to_dict()), before)

    def test_current_date_drift_scopes_to_eligible_accounts_and_exact_confirmation(self):
        from test_resume_dates import dated_snapshot
        snapshot = dated_snapshot(count=20, groups=1)
        master = make_master(snapshot); tid = snapshot.templates[0].template_id
        plan = build_resume_plan(snapshot, within(snapshot, 19), master, date_rules={tid: dict(source="current")})
        confirmed = confirm_resume_plan(plan, snapshot, master, confirmation_id=uid(901), expected_revision=0)
        master["accounts_urls"][0]["earliest"] = "2026/01/01"
        validate_confirmation(confirmed, snapshot, master)
        master["accounts_urls"][10]["earliest"] = "2026/10/01"
        with self.assertRaisesRegex(InterruptedQueueError, "PLAN_CHANGED"):
            validate_confirmation(confirmed, snapshot, master)


if __name__ == "__main__":
    unittest.main()
