from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from douk_manager.core.queue_interruption_service import QueueInterruptionService
from douk_manager.core.interrupted_queue import InterruptedQueueError
from douk_manager.core.queue_resume_plan import build_resume_plan, confirm_resume_plan
from douk_manager.core.interrupted_evidence import evidence_position
from test_interrupted_queue import uid
from test_interrupted_evidence import summary
from test_resume_activation import C2Fixture


class SavedQueueReasonServiceTests(C2Fixture):
    def reason_service(self, reason=None, state="REVIEW_REQUIRED"):
        from douk_manager.core.interrupted_snapshot_store import SnapshotListing
        store = Mock()
        row = SnapshotListing(uid(501), state, "SYNTHETIC_PRIVATE_ENTRY", reason)
        snapshot = NS(templates=(NS(name="safe-template"),), created_at="2026-11-28T10:00:00+08:00",
                      source_run_id=uid(700))
        store.root = self.store.root
        store.iter_snapshot_listings.return_value = ((row, snapshot if state == "SAVED" else None),)
        store._read_snapshot_events.return_value = ()
        store.read_preview_lineage.side_effect = InterruptedQueueError("SNAPSHOT_MISSING")
        return QueueInterruptionService(store, Mock())

    def test_known_reason_codes_are_forwarded_without_reading_invalid_records(self):
        for code in ("ORIGINAL_TEMPLATE_MISSING", "GROUP_CONTENT_CHANGED", "DUPLICATE_SNAPSHOT_ID"):
            with self.subTest(code=code):
                service = self.reason_service(code)
                row = service.list_saved()[0]
                self.assertEqual(row.review_reason_code, code)
                self.assertEqual((row.name, row.created_at, row.state), ("待核对记录", "", "REVIEW_REQUIRED"))
                service.store.load_snapshot.assert_not_called()
                service.store._read_snapshot_events.assert_not_called()

    def test_unknown_or_non_string_reason_never_leaks_and_still_refuses_preview(self):
        for code in ("SYNTHETIC_PRIVATE_PATH", {"raw": "SYNTHETIC_PRIVATE_PATH"}, None):
            with self.subTest(code=code):
                service = self.reason_service(code)
                row = service.list_saved()[0]
                self.assertIsNone(row.review_reason_code)
                self.assertNotIn("SYNTHETIC_PRIVATE", repr(row))
                with self.assertRaisesRegex(InterruptedQueueError, "SNAPSHOT_REQUIRES_REVIEW"):
                    service.preview_saved(uid(501), {})
                service.store.load_snapshot.assert_not_called()

    def test_normal_and_legacy_summaries_do_not_inherit_a_rejection_reason(self):
        from douk_manager.core.queue_interruption_service import SavedQueueSummary
        service = self.reason_service("DUPLICATE_SNAPSHOT_ID", "SAVED")
        row = service.list_saved()[0]
        self.assertEqual(row.name, "safe-template")
        self.assertEqual(row.state, "SAVED")
        self.assertIsNone(row.review_reason_code)
        self.assertIsNone(SavedQueueSummary(uid(501), "old", "", "SAVED").review_reason_code)

    def test_failure_between_list_and_read_falls_back_without_inventing_a_cause(self):
        service = self.reason_service(None, "SAVED")
        service.store._read_snapshot_events.side_effect = OSError("SYNTHETIC_PRIVATE")
        row = service.list_saved()[0]
        self.assertEqual(row.state, "REVIEW_REQUIRED")
        self.assertIsNone(row.review_reason_code)
        self.assertNotIn("SYNTHETIC_PRIVATE", repr(row))


class ResumeDateServiceTests(C2Fixture):
    def ready(self):
        from douk_manager.core.interrupted_evidence import final_evidence
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        for row in self.master["accounts_urls"]: row.update(earliest="2026/10/01", latest="")
        return QueueInterruptionService(self.store, self.activation)

    def test_current_date_recheck_rejects_only_relevant_drift_before_any_preparation(self):
        service = self.ready(); tid = self.snapshot.templates[0].template_id
        view = service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules={tid: dict(source="current")})
        self.master["accounts_urls"].append(dict(url="synthetic-outside", earliest="2026/01/01", enable=True))
        confirmed = service.confirm_saved(view, self.master, accepted_pending=False)
        self.assertEqual(confirmed.plan.fingerprint, view.plan.fingerprint)
        number = view.plan.templates[0].numbers[0]
        self.master["accounts_urls"][number - 1]["earliest"] = "2026/10/02"
        with self.assertRaisesRegex(InterruptedQueueError, "PREVIEW_CHANGED"):
            service.confirm_saved(view, self.master, accepted_pending=False)
        self.assertIsNone(service.context)
        self.assertFalse(self.activation.pending())

    def test_preview_loads_only_relevant_originals_and_confirmation_detects_new_child(self):
        service = self.ready()
        sid = self.snapshot.snapshot_id
        unrelated = replace(self.snapshot, snapshot_id=uid(502))
        self.store.capture_snapshot(unrelated)

        with patch.object(self.store, "_load_directory", wraps=self.store._load_directory) as load:
            listing = service.list_saved()
            self.assertEqual(len(listing), 2)
            self.assertEqual(load.call_count, 2)
            load.reset_mock()
            preview = service.preview_saved(sid, self.master)
            self.assertEqual(preview.state, "SAVED")
            self.assertEqual([call.args[1] for call in load.call_args_list], [sid])

        child = replace(self.snapshot, snapshot_id=uid(503), source_run_id=uid(504), parent_snapshot_id=sid)
        child_path = self.store.capture_snapshot(child)
        self.assertEqual(service.preview_saved(sid, self.master).state, "HISTORICAL")
        with self.assertRaisesRegex(InterruptedQueueError, "SNAPSHOT_SUPERSEDED"):
            service.confirm_saved(preview, self.master, accepted_pending=False)

        template_path = child_path / "original/templates" / (child.templates[0].template_id + ".json")
        template_path.write_bytes(template_path.read_bytes() + b" ")
        rows = {row.snapshot_id: row for row in service.list_saved()}
        self.assertEqual((rows[child.snapshot_id].state, rows[child.snapshot_id].review_reason_code),
                         ("REVIEW_REQUIRED", "GROUP_CONTENT_CHANGED"))
        self.assertEqual(rows[sid].state, service.preview_saved(sid, self.master).state)
        self.assertEqual(rows[sid].state, "SAVED")
        with self.assertRaisesRegex(InterruptedQueueError, "SNAPSHOT_REQUIRES_REVIEW"):
            service.preview_saved(child.snapshot_id, self.master)

    def test_dated_run_records_history_and_reinterruption_defaults_to_original_dates(self):
        from test_resume_dates import custom_dates
        service = self.ready(); tid = self.snapshot.templates[0].template_id
        self.master["accounts_urls"][-1]["enable"] = False
        view = service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules={tid: custom_dates()})
        confirmed = service.confirm_saved(view, self.master, accepted_pending=True)
        service.prepare(confirmed, lambda: self.master)
        configuration, options = service.resume_inputs_locked(self.master)
        run = NS(planned_accounts=tuple(NS(a_number=n) for n in confirmed.plan.templates[0].numbers), _summary_result=None)
        service.bind_run(run, configuration, "synthetic-date-generation"); service.resume_started(run)
        service.begin_capture(uid(920), "synthetic-date-generation", Mock())
        service.save_and_request_stop(uid(920), Mock(return_value=True))
        service.finalize(uid(920), stopped=True)
        child = service.saved
        fresh = service.preview_saved(child.snapshot_id, self.master)
        self.assertEqual(fresh.plan.templates[0].configuration()["accounts_urls"][0]["earliest"],
                         self.snapshot.templates[0].configuration()["accounts_urls"][0]["earliest"])
        self.assertNotIn("date_rules", fresh.plan.to_dict())
        self.assertEqual(fresh.history[0]["run_id"], confirmed.resume_run_id)
        self.assertEqual(fresh.history[0]["status"], "INTERRUPTED")
        self.assertEqual(fresh.history[0]["pending"], tuple((p.ordinal, p.a_number, p.reason) for p in confirmed.plan.pending))
        self.assertEqual(len(fresh.history[0]["options"]), len(confirmed.plan.templates))
        self.assertEqual(fresh.history[0]["dates"][0]["final"]["earliest"]["value"], "2026/10/01")



class QueueInterruptionServiceTests(C2Fixture):
    def archive_after_skipping_first_template(self, *, normally_finished):
        from douk_manager.core.interrupted_evidence import final_evidence
        from douk_manager.core.interrupted_queue import QueueTemplate
        from test_interrupted_queue import make_master

        groups = ((1, 2), tuple(range(3, 17)), tuple(range(17, 21)))
        templates = []
        for template, numbers in zip(self.snapshot.templates, groups):
            configuration = template.configuration()
            for number, row in enumerate(configuration["accounts_urls"], 1):
                row["enable"] = number in numbers
            templates.append(QueueTemplate.capture(template.template_id, template.ordinal, template.name,
                                                   configuration, numbers, template.run_options()))
        snapshot = replace(self.snapshot, snapshot_id=uid(601), templates=tuple(templates))
        first, second, third = snapshot.templates
        master = make_master(snapshot)
        for row in master["accounts_urls"]:
            row["enable"] = True
        master["accounts_urls"][0]["enable"] = False
        master["accounts_urls"][1]["url"] = "synthetic-changed-profile"
        self.store.capture_snapshot(snapshot)
        self.store.publish_final_evidence(snapshot.snapshot_id, final_evidence(
            snapshot, current_template_id=first.template_id, engine_stopped=True))
        service = QueueInterruptionService(self.store, self.activation)
        preview = service.preview_saved(snapshot.snapshot_id, master)
        expected_pending = [(first.template_id, 1, "PERMANENTLY_DISABLED"),
                            (first.template_id, 2, "IDENTITY_CHANGED")]
        pending = lambda plan: [(p.template_id, p.a_number, p.reason) for p in plan.pending]
        self.assertEqual(pending(preview.plan), expected_pending)
        self.assertEqual([t.template_id for t in preview.plan.templates], [second.template_id, third.template_id])
        confirmed = service.confirm_saved(preview, master, accepted_pending=True)
        service.prepare(confirmed, lambda: master)
        configuration, _ = service.resume_inputs_locked(master)
        run = NS(planned_accounts=tuple(NS(a_number=n) for n in groups[1]),
                 _summary_result=summary(tuple(range(3, 15)), count=len(groups[1])))
        service.bind_run(run, configuration, "skip-first")
        service.resume_started(run)
        self.assertEqual(run.interrupted_template_id, second.template_id)
        operation_id = uid(602)
        child_id = service.begin_capture(operation_id, "skip-first", Mock())
        self.assertEqual(service.save_and_request_stop(operation_id, Mock(return_value=True)), "WAIT_EXIT")
        assessment = NS(normal_exit=normally_finished)
        self.assertEqual(service.completion_mode(run, assessment), "archive")
        self.assertEqual(service.finalize(operation_id, stopped=True, normally_finished=normally_finished),
                         "READY_TO_RESUME")

        # A later master correction cannot relabel or silently run an account the user already skipped.
        corrected = make_master(snapshot)
        for row in corrected["accounts_urls"]:
            row["enable"] = True
        reopened = QueueInterruptionService(self.store, self.activation)
        successor = reopened.preview_saved(child_id, corrected)
        self.assertIsNone(successor.plan.review_reason)
        self.assertEqual(pending(successor.plan), expected_pending)
        self.assertEqual(successor.plan.position.skipped_pending, tuple(expected_pending))
        self.assertEqual(successor.snapshot.parent_snapshot_id, snapshot.snapshot_id)
        self.assertEqual(reopened.confirm_saved(successor, corrected, accepted_pending=True).plan.fingerprint,
                         successor.plan.fingerprint)
        return successor, second, third

    def test_all_pending_first_template_and_second_finishes_during_save(self):
        view, second, third = self.archive_after_skipping_first_template(normally_finished=True)
        position = view.plan.position
        self.assertEqual(position.kind, "between_templates")
        self.assertIsNone(position.current_template_id)
        self.assertEqual(position.completed_template_ids, (second.template_id,))
        self.assertEqual([(t.template_id, t.numbers) for t in view.plan.templates],
                         [(third.template_id, third.effective_numbers)])

    def test_all_pending_first_template_and_second_is_interrupted_during_resume(self):
        view, second, third = self.archive_after_skipping_first_template(normally_finished=False)
        position = view.plan.position
        self.assertEqual(position.kind, "within_template")
        self.assertEqual(position.current_template_id, second.template_id)
        self.assertEqual(position.last_confirmed_a_number, 14)
        self.assertEqual(position.completed_template_ids, ())
        self.assertEqual([(t.template_id, t.numbers) for t in view.plan.templates],
                         [(second.template_id, tuple(range(5, 17))), (third.template_id, third.effective_numbers)])

    def setUp(self):
        super().setUp()
        self.service = QueueInterruptionService(self.store, self.activation)
        self.service.bind(self.snapshot.templates)
        self.run = NS(planned_accounts=tuple(NS(a_number=i) for i in range(1,21)), _summary_result=summary())
        self.service.bind_run(self.run, self.snapshot.templates[0].configuration(), "generation-one")

    def begin(self):
        self.shutdown = Mock()
        return self.service.begin_capture(uid(850), "generation-one", self.shutdown)

    def save(self, stopped=True):
        self.begin()
        self.service.save_and_request_stop(uid(850), Mock(return_value=stopped))

    def test_shutdown_cancel_precedes_save_and_stop_only_after_durable_plan(self):
        self.begin()
        self.shutdown.assert_called_once()
        def stop(run):
            self.assertIs(run, self.run)
            self.store.load_snapshot(self.service.saved.snapshot_id)
            return True
        self.service.save_and_request_stop(uid(850), stop)
        self.assertEqual(self.service.phase, "WAIT_EXIT")

    def test_failed_save_does_not_stop_and_deferred_completion_is_consumed_once(self):
        self.begin(); stop = Mock()
        self.assertEqual(self.service.completion_mode(self.run, "assessment"), "defer")
        with patch.object(self.store, "capture_snapshot", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError): self.service.save_and_request_stop(uid(850), stop)
        stop.assert_not_called()
        self.assertFalse(self.service.blocking)
        self.assertEqual(self.service.take_deferred(), (self.run, "assessment"))
        self.assertIsNone(self.service.take_deferred())

    def test_unknown_stop_retains_barrier_and_blocks_new_queue(self):
        self.save(False)
        self.assertTrue(self.service.blocking)
        with self.assertRaises(InterruptedQueueError): self.service.bind(self.snapshot.templates)
        with self.assertRaises(InterruptedQueueError): self.service.finalize(uid(850), stopped=False)

    def test_active_context_is_not_rebound_by_another_queue_request(self):
        original = self.service.context
        with self.assertRaisesRegex(InterruptedQueueError, "QUEUE_CONTEXT_ACTIVE"):
            self.service.bind(self.snapshot.templates)
        self.assertIs(self.service.context, original)
        self.assertIs(self.service.context.run, self.run)

    def test_stale_generation_duplicate_and_foreign_completion_do_not_take_over(self):
        with self.assertRaises(InterruptedQueueError): self.service.begin_capture(uid(850), "old", Mock())
        self.begin()
        with self.assertRaises(InterruptedQueueError): self.service.begin_capture(uid(851), "generation-one", Mock())
        self.assertIsNone(self.service.completion_mode(object(), "late"))

    def test_final_anchor_is_taken_after_stop_not_at_click(self):
        self.save(); self.run._summary_result = summary(tuple(range(1, 15)))
        self.service.finalize(uid(850), stopped=True)
        value = self.store.read_final_evidence(self.service.saved.snapshot_id)
        self.assertEqual(value["position"]["last_confirmed_a_number"], 14)

    def test_natural_completion_during_save_does_not_replay_completed_template(self):
        self.save()
        self.service.finalize(uid(850), stopped=True, normally_finished=True)
        snapshot = self.service.saved
        position = evidence_position(snapshot, self.store.read_final_evidence(snapshot.snapshot_id))
        plan = build_resume_plan(snapshot, position, self.master)
        self.assertEqual(plan.templates[0].template_id, snapshot.templates[1].template_id)
        self.assertEqual(plan.templates[0].numbers[0], 1)

    def test_saved_without_final_evidence_cannot_be_prepared(self):
        self.save()
        from test_interrupted_queue import within
        snap = self.service.saved
        confirmed = confirm_resume_plan(build_resume_plan(snap, within(snap, 12), self.master), snap, self.master,
            confirmation_id=uid(853), expected_revision=0)
        other = QueueInterruptionService(self.store, self.activation)
        with self.assertRaises(InterruptedQueueError): other.prepare(confirmed, lambda:self.master)

    def test_final_evidence_failure_remains_non_ready(self):
        self.save()
        with patch.object(self.store, "publish_final_evidence", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError): self.service.finalize(uid(850), stopped=True)
        self.assertTrue(self.service.blocking)

    def test_post_history_saved_and_late_new_queue_is_independent(self):
        self.service.post_event("batch", "index", "RUNNING")
        with self.assertRaisesRegex(InterruptedQueueError, "POST_ACTION_BUSY"): self.begin()
        self.service.post_event("batch", "index", "COMPLETED")
        self.save(); self.service.finalize(uid(850), stopped=True)
        states = self.store.post_states(self.service.saved.snapshot_id)
        self.assertEqual(states[("batch", self.snapshot.templates[0].template_id, "index")], "COMPLETED")
        queue_id = self.service.context.baseline.original_queue_id
        self.service.release(); self.service.bind(self.snapshot.templates)
        self.assertNotEqual(self.service.context.baseline.original_queue_id, queue_id)
        self.assertEqual(self.service.post_states(), {})
