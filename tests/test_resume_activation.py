import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from douk_manager.core.interrupted_queue import InterruptedQueueError
from douk_manager.core.interrupted_snapshot_store import InterruptedSnapshotStore
from douk_manager.core.resume_activation import ResumeActivation
from douk_manager.core.json_store import write_json_atomic
from test_interrupted_queue import make_snapshot, make_master, uid


class C2Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="resume-c2-", delete=False)
        self.addCleanup(self.cleanup_fixture)
        self.root = Path(self.temp.name)
        self.snapshot = make_snapshot(count=20)
        self.master = make_master(self.snapshot)
        self.store = InterruptedSnapshotStore(self.root / "Data/InterruptedSnapshots")
        self.store.capture_snapshot(self.snapshot)
        self.active = self.root / "Volume/settings.json"
        write_json_atomic(self.active, self.master)
        self.before = self.active.read_bytes()
        self.activation = ResumeActivation(self.store, self.active)

    def cleanup_fixture(self):
        result = self._outcome.result
        failed = any(test is self for test, _ in result.failures + result.errors)
        if not failed:
            self.temp.cleanup()

    def activate(self):
        return self.activation.activate_locked(self.snapshot.snapshot_id, uid(800),
            self.snapshot.templates[0].template_id, self.snapshot.templates[0].configuration())


class ResumeActivationTests(C2Fixture):
    def test_dated_task_copy_restores_original_active_bytes_and_keeps_master(self):
        import copy
        from douk_manager.core.queue_resume_plan import build_resume_plan
        from test_interrupted_queue import within
        from test_resume_dates import custom_dates
        master = copy.deepcopy(self.master)
        tid = self.snapshot.templates[0].template_id
        plan = build_resume_plan(self.snapshot, within(self.snapshot, 18), self.master, date_rules={tid: custom_dates()})
        self.activation.activate_locked(self.snapshot.snapshot_id, uid(930), tid, plan.templates[0].configuration())
        self.assertIn(b'2026/10/01', self.active.read_bytes())
        self.assertTrue(self.activation.recover_locked(engine_safe=True))
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertEqual(self.master, master)

    def test_reopen_restores_exact_bytes_without_master_or_database_rollback(self):
        master_path, database = self.root / "Volume/settings_master.json", self.root / "Volume/dup.db"
        master_path.write_bytes(b"new master"); database.write_bytes(b"new downloads")
        self.activate()
        self.assertNotEqual(self.active.read_bytes(), self.before)
        reopened = ResumeActivation(self.store, self.active)
        self.assertTrue(reopened.pending())
        self.assertTrue(reopened.recover_locked(engine_safe=True))
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertFalse(reopened.pending())
        self.assertFalse(reopened.recover_locked(engine_safe=True))
        self.assertEqual(master_path.read_bytes(), b"new master")
        self.assertEqual(database.read_bytes(), b"new downloads")

    def test_changed_active_is_preserved_and_transaction_remains_pending(self):
        self.activate(); self.active.write_bytes(b'{"external":"new"}')
        with self.assertRaisesRegex(InterruptedQueueError, "OWNER_CHANGED"):
            self.activation.recover_locked(engine_safe=True)
        self.assertEqual(self.active.read_bytes(), b'{"external":"new"}')
        self.assertTrue(self.activation.pending())

    def test_unknown_process_prevents_restoration(self):
        self.activate(); current = self.active.read_bytes()
        with self.assertRaisesRegex(InterruptedQueueError, "PROCESS_UNCONFIRMED"):
            self.activation.recover_locked(engine_safe=False)
        self.assertEqual(self.active.read_bytes(), current)

    def test_pointer_failure_occurs_before_active_replacement(self):
        with patch.object(self.activation, "_atomic", side_effect=OSError("synthetic write failure")):
            with self.assertRaises(OSError): self.activate()
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_crash_after_intent_before_active_is_recoverable(self):
        original = self.activation._atomic
        def writing(path, raw):
            if path == self.active: raise OSError("synthetic crash")
            return original(path, raw)
        with patch.object(self.activation, "_atomic", side_effect=writing):
            with self.assertRaises(OSError): self.activate()
        self.assertTrue(self.activation.pending())
        self.assertTrue(self.activation.recover_locked(engine_safe=True))
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_crash_after_active_before_published_marker_is_recoverable(self):
        original = self.store._write_json
        def writing(path, value):
            if path.name == "published.json": raise OSError("synthetic crash")
            return original(path, value)
        with patch.object(self.store, "_write_json", side_effect=writing):
            with self.assertRaises(OSError): self.activate()
        self.assertNotEqual(self.active.read_bytes(), self.before)
        self.activation.recover_locked(engine_safe=True)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_second_transaction_and_corrupt_pointer_are_rejected(self):
        self.activate()
        with self.assertRaisesRegex(InterruptedQueueError, "UNRESOLVED"): self.activate()
        self.activation.pointer.write_text("{}", encoding="utf-8")
        with self.assertRaises(InterruptedQueueError): self.activation.pending()

    def test_closed_pointer_is_not_a_spurious_snapshot(self):
        self.activate(); self.activation.recover_locked(engine_safe=True)
        listing = self.store.list_snapshots()
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0].state, "SAVED")

    def test_before_copy_tamper_is_not_restored(self):
        self.activate()
        before = next(self.store.root.rglob("before-settings.json"))
        before.write_bytes(b"bad")
        with self.assertRaisesRegex(InterruptedQueueError, "BEFORE_CHANGED"):
            self.activation.recover_locked(engine_safe=True)

    def test_failed_restore_keeps_pointer_for_next_recovery(self):
        self.activate()
        with patch.object(self.activation, "_atomic", side_effect=OSError("synthetic restore failure")):
            with self.assertRaises(OSError): self.activation.recover_locked(engine_safe=True)
        self.assertTrue(self.activation.pending())
        self.activation.recover_locked(engine_safe=True)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_corrupt_closed_restoration_proof_is_rejected_on_recovery(self):
        self.activate(); self.activation.recover_locked(engine_safe=True)
        marker = next(self.store.root.rglob("restored.json"))
        marker.write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(InterruptedQueueError, "RESTORE_UNCONFIRMED"):
            ResumeActivation(self.store, self.active).recover_locked(engine_safe=True)
        self.assertEqual(self.active.read_bytes(), self.before)

    def open_restore_proof(self, content):
        self.activate()
        directory = self.activation._directory(self.activation._pointer_value())
        marker = directory / "restored.json"
        marker.write_bytes(content)
        return marker

    def test_valid_open_restoration_proof_closes_transaction(self):
        import hashlib
        proof = b'{"before_sha256":"' + hashlib.sha256(self.before).hexdigest().encode("ascii") + b'"}'
        marker = self.open_restore_proof(proof)
        self.active.write_bytes(self.before)  # Previous recovery wrote the proof and stopped before closing.
        marker_time = marker.stat().st_mtime_ns
        self.assertTrue(self.activation.recover_locked(engine_safe=True))
        self.assertFalse(self.activation.pending())
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertEqual((marker.read_bytes(), marker.stat().st_mtime_ns), (proof, marker_time))
        self.assertFalse(self.activation.recover_locked(engine_safe=True))

    def assert_bad_open_proof_is_preserved(self, proof):
        marker = self.open_restore_proof(proof)
        paths = (self.active, self.activation.pointer, marker)
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in paths]
        with self.assertRaises(InterruptedQueueError):
            self.activation.recover_locked(engine_safe=True)
        self.assertTrue(self.activation.pending())
        self.assertEqual([(path.read_bytes(), path.stat().st_mtime_ns) for path in paths], before)

    def test_corrupt_open_restoration_proof_is_preserved(self):
        self.assert_bad_open_proof_is_preserved(b'{"before_sha256":')

    def test_wrong_digest_in_open_restoration_proof_is_preserved(self):
        self.assert_bad_open_proof_is_preserved(b'{"before_sha256":"' + b'0' * 64 + b'"}')
