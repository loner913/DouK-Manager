from __future__ import annotations

import copy
import unittest
from dataclasses import replace

from douk_manager.core.interrupted_queue import (
    InterruptedQueueError, InterruptionPosition, PostStatus, QueueSnapshot,
    QueueTemplate, RuntimeEvent, freeze_json, identifier, parse_json, project_post_states,
)


def uid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def make_snapshot(count=180, groups=3, effective=None, sid=2, parent=None):
    numbers = tuple(range(1, count + 1)) if effective is None else tuple(effective)
    templates = []
    for ordinal in range(1, groups + 1):
        document = dict(cookie="SYNTHETIC_COOKIE_OLD", quality="original", run_command="5 1 1 Q",
                        accounts_urls=[dict(mark=f"合成A{n}", url=f"synthetic-profile-{n}",
                                            enable=n in numbers, earliest="2020-01-01") for n in range(1, count + 1)])
        templates.append(QueueTemplate.capture(uid(100 + ordinal), ordinal, "同名合成模板.json", document, numbers,
                         dict(batch_accounts=10 + ordinal, rest_seconds=30 * ordinal, shutdown_after=True)))
    return QueueSnapshot(uid(sid), uid(1), uid(3), "2026-11-19T00:00:00+00:00", tuple(templates),
                         freeze_json(dict(screenshot_post_mode="queue", index_post_mode="batch", cleanup_after_index=True)),
                         uid(parent) if parent is not None else None)


def make_master(snapshot):
    master = snapshot.templates[0].configuration()
    master["cookie"] = "SYNTHETIC_COOKIE_CURRENT"
    return master


def within(snapshot, number=138, ordinal=1, **changes):
    values = dict(kind="within_template", completed_template_ids=tuple(t.template_id for t in snapshot.templates[:ordinal - 1]),
                  current_template_id=snapshot.templates[ordinal - 1].template_id,
                  last_confirmed_a_number=number, engine_stopped=True, evidence_final=True)
    values.update(changes)
    return InterruptionPosition(**values)


class InterruptedQueueModelTests(unittest.TestCase):
    def test_snapshot_round_trip_preserves_cookie_and_original_parameters(self):
        snapshot = make_snapshot()
        restored = QueueSnapshot.from_dict(parse_json(freeze_json(snapshot.to_dict())))
        self.assertEqual(restored, snapshot)
        self.assertEqual(restored.templates[1].run_options()["rest_seconds"], 60)
        self.assertEqual(restored.templates[0].configuration()["cookie"], "SYNTHETIC_COOKIE_OLD")

    def test_capture_and_returned_documents_do_not_alias_inputs(self):
        source = make_snapshot(count=3).templates[0].configuration()
        original = copy.deepcopy(source)
        template = QueueTemplate.capture(uid(100), 1, "合成.json", source, (1, 2, 3))
        source["cookie"] = "CHANGED_SYNTHETIC"
        returned = template.configuration()
        returned["accounts_urls"][0]["url"] = "CHANGED"
        self.assertEqual(template.configuration(), original)

    def test_repr_and_public_errors_do_not_expose_cookie_values(self):
        snapshot = make_snapshot()
        self.assertNotIn("SYNTHETIC_COOKIE_OLD", repr(snapshot))
        document = snapshot.templates[0].configuration()
        document["Token"] = "SYNTHETIC_OTHER_CREDENTIAL"
        with self.assertRaises(InterruptedQueueError) as caught:
            QueueTemplate.capture(uid(100), 1, "合成.json", document, tuple(range(1, 181)))
        self.assertEqual(str(caught.exception), "UNARCHIVABLE_CREDENTIAL")
        self.assertNotIn("SYNTHETIC", str(caught.exception))

    def test_cookie_object_is_preserved_as_a_whole(self):
        template = make_snapshot(count=2).templates[0]
        document = template.configuration()
        document["cookie"] = {"token": "SYNTHETIC_COOKIE_PART", "ordinary": "value"}
        frozen = QueueTemplate.capture(template.template_id, 1, "合成.json", document, (1, 2))
        self.assertEqual(frozen.configuration()["cookie"], document["cookie"])

    def test_nested_non_cookie_credentials_are_rejected_without_echoing_values(self):
        document = make_snapshot(count=2).templates[0].configuration()
        document["headers"] = {"Authorization": "SYNTHETIC_NON_COOKIE_SECRET"}
        with self.assertRaises(InterruptedQueueError) as caught:
            QueueTemplate.capture(uid(100), 1, "合成.json", document, (1, 2))
        self.assertEqual(str(caught.exception), "UNARCHIVABLE_CREDENTIAL")

    def test_effective_numbers_must_match_the_actual_enabled_order(self):
        source = make_snapshot(count=5, effective=(2, 5)).templates[0].configuration()
        for numbers in ((5, 2), (2,), (2, 5, 5), (2, 9), (True, 5)):
            with self.subTest(numbers=numbers), self.assertRaises(InterruptedQueueError):
                QueueTemplate.capture(uid(100), 1, "合成.json", source, numbers)

    def test_group_order_and_template_ids_are_checked(self):
        snapshot = make_snapshot()
        with self.assertRaises(InterruptedQueueError):
            replace(snapshot, templates=tuple(reversed(snapshot.templates)))
        with self.assertRaises(InterruptedQueueError):
            replace(snapshot, templates=(snapshot.templates[0], replace(snapshot.templates[1], template_id=snapshot.templates[0].template_id)))

    def test_full_ids_cannot_be_paths_or_short_display_labels(self):
        for value in ("../other", "A17", "", uid(1).upper().replace("0000", "ABCD", 1), None):
            with self.subTest(value=value), self.assertRaises(InterruptedQueueError):
                identifier(value)

    def test_unknown_schema_and_duplicate_json_fields_are_rejected(self):
        value = make_snapshot().to_dict()
        value["schema_version"] = True
        with self.assertRaises(InterruptedQueueError):
            QueueSnapshot.from_dict(value)
        for raw in ('{"x":1,"x":2}', '{"x":NaN}', '[]', '{invalid'):
            with self.subTest(raw=raw), self.assertRaises(InterruptedQueueError):
                parse_json(raw)

    def test_snapshot_time_and_lineage_are_validated(self):
        snapshot = make_snapshot()
        for changes in (dict(created_at="2026-11-19T12:00:00"), dict(parent_snapshot_id=snapshot.snapshot_id)):
            with self.subTest(changes=changes), self.assertRaises(InterruptedQueueError):
                replace(snapshot, **changes)

    def test_position_requires_typed_stop_evidence(self):
        snapshot = make_snapshot()
        for changes in (dict(kind=[]), dict(engine_stopped="yes"), dict(last_confirmed_a_number=True)):
            with self.subTest(changes=changes), self.assertRaises(InterruptedQueueError):
                replace(within(snapshot), **changes)

    def test_nonfinite_and_nonserialisable_values_are_not_archived(self):
        for value in (dict(value=float("inf")), dict(value=object())):
            with self.subTest(value_type=type(value["value"]).__name__), self.assertRaises(InterruptedQueueError):
                freeze_json(value)

    def test_running_post_action_recovers_as_uncertain_without_mutating_event(self):
        event = RuntimeEvent("POST_STATUS", uid(5), "RUNNING", timing="queue", action="index")
        key = event.post_key
        self.assertEqual(project_post_states((event,))[key], PostStatus.UNCERTAIN)
        self.assertEqual(project_post_states((event,), recovering=False)[key], PostStatus.RUNNING)
        self.assertEqual(event.status, "RUNNING")

    def test_completed_post_action_cannot_be_reset_by_another_run(self):
        events = (RuntimeEvent("POST_STATUS", uid(5), "RUNNING", timing="queue", action="index"),
                  RuntimeEvent("POST_STATUS", uid(5), "COMPLETED", timing="queue", action="index"))
        self.assertEqual(project_post_states(events)[events[0].post_key], PostStatus.COMPLETED)
        with self.assertRaises(InterruptedQueueError):
            project_post_states(events + (RuntimeEvent("POST_STATUS", uid(6), "PENDING", timing="queue", action="index"),))

    def test_uncertain_post_retry_requires_explicit_review(self):
        events = (RuntimeEvent("POST_STATUS", uid(5), "RUNNING", timing="queue", action="index"),
                  RuntimeEvent("POST_STATUS", uid(5), "UNCERTAIN", timing="queue", action="index"))
        with self.assertRaises(InterruptedQueueError):
            project_post_states(events + (RuntimeEvent("POST_STATUS", uid(6), "RUNNING", timing="queue", action="index"),))
        reviewed = RuntimeEvent("POST_STATUS", uid(6), "RUNNING", timing="queue", action="index", reviewed=True)
        self.assertEqual(project_post_states(events + (reviewed,))[reviewed.post_key], PostStatus.UNCERTAIN)

    def test_post_actions_are_scoped_by_template_and_step(self):
        one = RuntimeEvent("POST_STATUS", uid(5), "RUNNING", template_id=uid(101), timing="batch", action="index")
        two = RuntimeEvent("POST_STATUS", uid(5), "RUNNING", template_id=uid(102), timing="batch", action="index")
        self.assertEqual(len(project_post_states((one, two))), 2)

    def test_invalid_event_shape_does_not_accept_arbitrary_payload(self):
        for changes in (dict(status=[]), dict(timing="batch"), dict(action="SYNTHETIC_SECRET")):
            base = dict(kind="POST_STATUS", run_id=uid(5), status="RUNNING", timing="queue", action="index")
            base.update(changes)
            with self.subTest(changes=changes), self.assertRaises(InterruptedQueueError):
                RuntimeEvent(**base)


if __name__ == "__main__":
    unittest.main()
