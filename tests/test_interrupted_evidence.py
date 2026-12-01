import json
from types import SimpleNamespace as NS
from douk_manager.core.interrupted_evidence import final_evidence, evidence_position
from douk_manager.core.interrupted_queue import InterruptedQueueError
from test_resume_activation import C2Fixture


def summary(numbers=(1, 2, 3), count=20, segments=()):
    return NS(reliable=True, planned_count=count, pre_start_errors=(),
        started_outcomes=tuple(NS(task_index=i, a_number=n, status="error") for i, n in enumerate(numbers, 1)),
        located=NS(reliable=True, segments=segments))


class InterruptedEvidenceTests(C2Fixture):
    def final(self, **kwargs):
        return final_evidence(self.snapshot, current_template_id=self.snapshot.templates[0].template_id,
                              engine_stopped=True, **kwargs)

    def test_final_failed_account_is_a_position_not_removed_from_scope(self):
        value = self.final(summary=summary())
        self.assertEqual(evidence_position(self.snapshot, value).last_confirmed_a_number, 3)
        self.assertEqual(value["facts"][-1]["status"], "error")

    def test_actual_resume_order_maps_to_original_A_identity(self):
        value = self.final(summary=summary((12, 15, 18), 3), execution_numbers=(12, 15, 18))
        self.assertEqual(value["position"]["last_confirmed_a_number"], 18)

    def test_missing_or_unreliable_log_uses_current_first_not_displayed_progress(self):
        for item in (None, NS(reliable=False)):
            value = self.final(summary=item)
            self.assertIsNone(value["position"]["last_confirmed_a_number"])
            self.assertEqual(value["position"]["kind"], "within_template")

    def test_unknown_template_is_review_not_another_template(self):
        value = final_evidence(self.snapshot, current_template_id="unknown", engine_stopped=True)
        self.assertEqual(value["position"]["kind"], "unknown_template")

    def test_raw_credentials_and_links_are_never_archived(self):
        path = self.root / "native.log"
        path.write_bytes(b"Cookie=SYNTHETIC_SECRET https://synthetic.invalid/private\n")
        segment = NS(path=path, offset=0, length=path.stat().st_size)
        value = self.final(summary=summary(segments=(segment,)))
        raw = json.dumps(value)
        self.assertNotIn("SYNTHETIC_SECRET", raw)
        self.assertNotIn("synthetic.invalid", raw)
        self.assertEqual(value["sources"][0]["bytes"], path.stat().st_size)

    def test_truncated_rotation_does_not_keep_a_false_anchor(self):
        path = self.root / "rotated.log"; path.write_bytes(b"short")
        value = self.final(summary=summary(segments=(NS(path=path, offset=0, length=80),)))
        self.assertIsNone(value["position"]["last_confirmed_a_number"])
        self.assertIn("SOURCE_TRUNCATED", value["gaps"])

    def test_final_evidence_is_bound_and_publish_once(self):
        value = self.final(summary=summary())
        self.store.publish_final_evidence(self.snapshot.snapshot_id, value)
        self.assertEqual(self.store.read_final_evidence(self.snapshot.snapshot_id), value)
        with self.assertRaises(InterruptedQueueError): self.store.publish_final_evidence(self.snapshot.snapshot_id, value)
        value["snapshot_id"] = "other"
        with self.assertRaises(InterruptedQueueError): evidence_position(self.snapshot, value)

    def test_natural_finish_moves_to_next_template_and_all_done_is_finished(self):
        value = self.final(normally_finished=True)
        self.assertEqual(value["position"]["kind"], "between_templates")
        value = final_evidence(self.snapshot, current_template_id=self.snapshot.templates[-1].template_id,
            completed_template_ids=tuple(t.template_id for t in self.snapshot.templates[:-1]),
            normally_finished=True, engine_stopped=True)
        self.assertEqual(value["position"]["kind"], "finished")


class C3WorkTypeEvidenceTests(C2Fixture):
    def final(self, **kwargs):
        return final_evidence(self.snapshot, current_template_id=self.snapshot.templates[0].template_id,
                              engine_stopped=True, **kwargs)
    def test_trusted_type_requires_same_final_account_and_owned_run(self):
        from douk_manager.core.download_progress import DownloadProgressSnapshot
        progress=DownloadProgressSnapshot(20,current=3,work_type="图集")
        value=self.final(summary=summary(),progress=progress,progress_owned=True)
        self.assertEqual(value["work_type"],"图集")
        for kwargs in ({"progress_owned":False},{"progress":DownloadProgressSnapshot(20,current=2,work_type="视频")},
                       {"progress":DownloadProgressSnapshot(20,current=3,work_type="视频",unavailable=True)},
                       {"progress":DownloadProgressSnapshot(21,current=3,work_type="视频")}):
            inputs=dict(summary=summary(),progress=progress,progress_owned=True);inputs.update(kwargs)
            self.assertEqual(self.final(**inputs)["work_type"],"未知")

    def test_old_evidence_is_read_without_rewrite_and_unknown_type_is_rejected(self):
        value=self.final(summary=summary());value.pop("work_type")
        self.store.publish_final_evidence(self.snapshot.snapshot_id,value)
        self.assertEqual(self.store.read_final_evidence(self.snapshot.snapshot_id),value)
        value["work_type"]="synthetic-secret-invalid-type"
        with self.assertRaisesRegex(InterruptedQueueError,"INVALID_WORK_TYPE"):
            evidence_position(self.snapshot,value)
