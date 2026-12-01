from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from douk_manager.core.interrupted_queue import (
    InterruptedQueueError, PostStatus, RuntimeEvent, freeze_json, parse_json,
)
from douk_manager.core.interrupted_snapshot_store import InterruptedSnapshotStore
from douk_manager.core.queue_resume_plan import build_resume_plan, confirm_resume_plan
from test_interrupted_queue import make_master, make_snapshot, uid, within


class SnapshotListingReasonTests(unittest.TestCase):
    def setUp(self):
        InterruptedSnapshotStoreTests.setUp(self)

    def test_real_missing_template_keeps_original_error_and_explains_only_listing(self):
        target = self.saved / "original/templates" / (self.snapshot.templates[0].template_id + ".json")
        target.unlink()
        with self.assertRaisesRegex(InterruptedQueueError, "IO_READ_FAILED"):
            self.store.load_snapshot(self.snapshot.snapshot_id)
        before = InterruptedSnapshotStoreTests.original_bytes(self)
        rows = self.store.list_snapshots()
        self.assertEqual((rows[0].state, rows[0].review_reason_code), ("REVIEW_REQUIRED", "ORIGINAL_TEMPLATE_MISSING"))
        self.assertFalse(target.exists())
        self.assertEqual(InterruptedSnapshotStoreTests.original_bytes(self), before)

    def test_changed_template_keeps_original_error_without_accepting_or_rewriting(self):
        target = self.saved / "original/templates" / (self.snapshot.templates[0].template_id + ".json")
        document = json.loads(target.read_text(encoding="utf-8")); document["folder_name"] = "synthetic-changed"
        target.write_text(json.dumps(document), encoding="utf-8")
        before = target.read_bytes()
        with self.assertRaisesRegex(InterruptedQueueError, "GROUP_CONTENT_CHANGED"):
            self.store.load_snapshot(self.snapshot.snapshot_id)
        self.assertEqual(self.store.list_snapshots()[0].review_reason_code, "GROUP_CONTENT_CHANGED")
        self.assertEqual(target.read_bytes(), before)

    def test_both_duplicate_directories_keep_same_refusal_and_safe_reason(self):
        shutil.copytree(self.saved, self.store.root / ("another-" + self.snapshot.snapshot_id))
        rows = self.store.list_snapshots()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.state == "REVIEW_REQUIRED" and row.review_reason_code == "DUPLICATE_SNAPSHOT_ID" for row in rows))
        with self.assertRaisesRegex(InterruptedQueueError, "DUPLICATE_SNAPSHOT_ID"):
            self.store.load_snapshot(self.snapshot.snapshot_id)

    def test_permission_error_is_not_reported_as_missing_and_does_not_leak_path(self):
        import errno
        target = self.saved / "original/templates" / (self.snapshot.templates[0].template_id + ".json")
        read_bytes = Path.read_bytes
        def read(path):
            if path == target:
                raise PermissionError(errno.EACCES, "SYNTHETIC_PRIVATE", str(path))
            return read_bytes(path)
        with patch.object(Path, "read_bytes", read):
            with self.assertRaisesRegex(InterruptedQueueError, "IO_READ_FAILED"):
                self.store.load_snapshot(self.snapshot.snapshot_id)
            row = self.store.list_snapshots()[0]
        self.assertEqual(row.state, "REVIEW_REQUIRED")
        self.assertIsNone(row.review_reason_code)
        self.assertNotIn("SYNTHETIC_PRIVATE", repr(row))
        self.assertTrue(target.is_file())

    def test_other_missing_metadata_is_not_claimed_to_be_a_template(self):
        (self.saved / "original/queue.json").unlink()
        row = self.store.list_snapshots()[0]
        self.assertEqual(row.state, "REVIEW_REQUIRED")
        self.assertIsNone(row.review_reason_code)

    def test_unclassified_failure_and_legacy_constructor_have_no_diagnostic_text(self):
        from douk_manager.core.interrupted_snapshot_store import SnapshotListing
        with patch.object(self.store, "_load_directory", side_effect=InterruptedQueueError("UNSAFE_PATH")):
            row = self.store.list_snapshots()[0]
        self.assertIsNone(row.review_reason_code)
        legacy = SnapshotListing(self.snapshot.snapshot_id, "SAVED", "entry")
        self.assertIsNone(legacy.review_reason_code)
        self.assertIsNone(self.store.list_snapshots()[0].review_reason_code)


class InterruptedSnapshotStoreTests(unittest.TestCase):
    def test_optional_date_plan_roundtrips_without_rewriting_original_or_old_schema(self):
        from test_resume_dates import custom_dates
        before = self.original_bytes()
        tid = self.snapshot.templates[0].template_id
        plan = build_resume_plan(self.snapshot, within(self.snapshot, 18), self.master, date_rules={tid: custom_dates()})
        confirmed = confirm_resume_plan(plan, self.snapshot, self.master, confirmation_id=uid(940),
                                        expected_revision=0, resume_run_id=uid(941))
        group = self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        stored = self.store._read_json(group.directory / 'plan.json')
        self.assertEqual(stored['date_rules'], {tid: custom_dates()})
        self.assertTrue(stored['date_details'])
        self.assertEqual(self.original_bytes(), before)
        reopened = self.store.load_prepared_group(self.snapshot.snapshot_id, confirmed.resume_run_id)
        document, options = self.store.read_prepared_template(self.snapshot.snapshot_id, reopened.resume_run_id, tid)
        self.assertEqual(document, plan.templates[0].configuration())
        self.assertEqual(options, plan.templates[0].run_options())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="interrupted-core-")
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name)
        self.store = InterruptedSnapshotStore(self.parent / "InterruptedSnapshots")
        self.snapshot = make_snapshot(count=20)
        self.saved = self.store.capture_snapshot(self.snapshot)
        self.master = make_master(self.snapshot)

    def confirmation(self, *, snapshot=None, master=None, cid=500, rid=600, revision=0, overrides=None):
        snapshot = snapshot or self.snapshot
        master = self.master if master is None else master
        plan = build_resume_plan(snapshot, within(snapshot, 18), master, configuration_overrides=overrides)
        return confirm_resume_plan(plan, snapshot, master, confirmation_id=uid(cid),
                                   expected_revision=revision, resume_run_id=uid(rid))

    def original_bytes(self):
        return {p.relative_to(self.saved).as_posix(): p.read_bytes()
                for p in (self.saved / "original").rglob("*") if p.is_file()}

    def test_constructor_is_explicit_and_does_not_create_files(self):
        unused = self.parent / "not-created"
        InterruptedSnapshotStore(unused)
        self.assertFalse(unused.exists())
        with self.assertRaises(InterruptedQueueError):
            InterruptedSnapshotStore(Path("relative-default"))

    def test_snapshot_loads_after_reopening_without_touching_original_bytes(self):
        before = self.original_bytes()
        reopened = InterruptedSnapshotStore(self.store.root)
        self.assertEqual(reopened.load_snapshot(self.snapshot.snapshot_id), self.snapshot)
        self.assertEqual(self.original_bytes(), before)

    def test_same_names_and_newer_snapshots_do_not_change_selected_ID(self):
        newer = replace(self.snapshot, snapshot_id=uid(20), created_at="2026-11-19T01:00:00+00:00")
        self.store.capture_snapshot(newer)
        self.assertEqual(self.store.load_snapshot(self.snapshot.snapshot_id), self.snapshot)
        self.assertEqual(self.store.load_snapshot(newer.snapshot_id), newer)
        self.assertEqual({i.snapshot_id for i in self.store.list_snapshots()}, {self.snapshot.snapshot_id, newer.snapshot_id})

    def test_duplicate_ID_is_review_required_not_latest_wins(self):
        duplicate = self.store.root / ("another-" + self.snapshot.snapshot_id)
        shutil.copytree(self.saved, duplicate)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.load_snapshot(self.snapshot.snapshot_id)
        self.assertEqual(caught.exception.code, "DUPLICATE_SNAPSHOT_ID")
        self.assertTrue(all(i.state == "REVIEW_REQUIRED" for i in self.store.list_snapshots()))

    def test_capture_never_overwrites_an_existing_snapshot(self):
        before = self.original_bytes()
        with self.assertRaises(InterruptedQueueError):
            self.store.capture_snapshot(self.snapshot)
        self.assertEqual(self.original_bytes(), before)

    def test_changed_or_missing_template_is_visible_as_review_required(self):
        target = self.saved / "original/templates" / (self.snapshot.templates[0].template_id + ".json")
        target.write_text('{"cookie":"SYNTHETIC_DAMAGED"}', encoding="utf-8")
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.load_snapshot(self.snapshot.snapshot_id)
        self.assertNotIn("SYNTHETIC", str(caught.exception))
        self.assertEqual(self.store.list_snapshots()[0].state, "REVIEW_REQUIRED")

    def test_manifest_cannot_escape_the_store(self):
        outside = self.parent / "outside.json"
        outside.write_text("synthetic sentinel", encoding="utf-8")
        path = self.saved / "original/manifest.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["files"][0]["path"] = "../../../../outside.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.load_snapshot(self.snapshot.snapshot_id)
        self.assertEqual(caught.exception.code, "UNSAFE_PATH")
        self.assertEqual(outside.read_text(encoding="utf-8"), "synthetic sentinel")

    def test_reparse_path_detection_refuses_before_read_or_write(self):
        original = Path.is_symlink
        target = self.parent / "mocked-reparse-root"
        target.mkdir()
        with patch.object(Path, "is_symlink", lambda p: p == target or original(p)):
            with self.assertRaises(InterruptedQueueError) as caught:
                InterruptedSnapshotStore(target)
        self.assertEqual(caught.exception.code, "UNSAFE_PATH")
        self.assertTrue(target.is_dir())
        self.assertEqual(list(target.iterdir()), [])

    def test_windows_reparse_attribute_is_refused_without_native_link_privileges(self):
        target = self.parent / "mocked-junction-root"
        target.mkdir()
        original = Path.lstat

        def reparse(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if path == target:
                return SimpleNamespace(st_mode=value.st_mode,
                                       st_file_attributes=getattr(value, "st_file_attributes", 0) | 0x400)
            return value

        with patch.object(Path, "lstat", reparse), self.assertRaises(InterruptedQueueError) as caught:
            InterruptedSnapshotStore(target)
        self.assertEqual(caught.exception.code, "UNSAFE_PATH")
        self.assertEqual(list(target.iterdir()), [])

    def test_snapshot_write_failure_keeps_incomplete_material_and_old_snapshot(self):
        before = self.original_bytes()
        original_write = self.store._write_json
        count = 0

        def fail_third(path, value):
            nonlocal count
            if path.parent.name == "templates":
                count += 1
                if count == 3:
                    raise InterruptedQueueError("SYNTHETIC_WRITE_FAILURE")
            return original_write(path, value)

        with patch.object(self.store, "_write_json", side_effect=fail_third):
            with self.assertRaises(InterruptedQueueError):
                self.store.capture_snapshot(replace(self.snapshot, snapshot_id=uid(21)))
        self.assertEqual(self.original_bytes(), before)
        entries = self.store.list_snapshots()
        self.assertEqual(sum(i.state == "SAVED" for i in entries), 1)
        self.assertEqual(sum(i.state == "REVIEW_REQUIRED" for i in entries), 1)
        with self.assertRaises(InterruptedQueueError):
            self.store.load_snapshot(uid(21))
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.capture_snapshot(replace(self.snapshot, snapshot_id=uid(21)))
        self.assertEqual(caught.exception.code, "DUPLICATE_SNAPSHOT_ID")

    def test_child_snapshot_preserves_root_parameters_and_historical_parent(self):
        child = replace(self.snapshot, snapshot_id=uid(22), source_run_id=uid(60), parent_snapshot_id=self.snapshot.snapshot_id)
        self.store.capture_snapshot(child)
        loaded = self.store.load_snapshot(child.snapshot_id)
        self.assertEqual(loaded.templates[0].run_options()["rest_seconds"], 30)
        self.assertEqual(loaded.original_queue_id, self.snapshot.original_queue_id)
        self.assertEqual({i.snapshot_id: i.state for i in self.store.list_snapshots()}[self.snapshot.snapshot_id], "HISTORICAL")
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        self.assertEqual(caught.exception.code, "SNAPSHOT_SUPERSEDED")

    def test_listing_checks_each_original_once_and_preserves_lineage_status(self):
        child = replace(self.snapshot, snapshot_id=uid(22), source_run_id=uid(60),
                        parent_snapshot_id=self.snapshot.snapshot_id)
        self.store.capture_snapshot(child)
        unrelated = replace(self.snapshot, snapshot_id=uid(23))
        self.store.capture_snapshot(unrelated)

        with patch.object(self.store, "_load_directory", wraps=self.store._load_directory) as load:
            rows = self.store.list_snapshots()

        self.assertEqual(load.call_count, 3)
        self.assertEqual({row.snapshot_id: row.state for row in rows}, {
            self.snapshot.snapshot_id: "HISTORICAL", child.snapshot_id: "SAVED", unrelated.snapshot_id: "SAVED",
        })

    def test_temporary_parameters_cannot_become_child_original_baseline(self):
        changed = replace(self.snapshot.templates[0], run_options_json=freeze_json(dict(rest_seconds=5)))
        child = replace(self.snapshot, snapshot_id=uid(23), parent_snapshot_id=self.snapshot.snapshot_id,
                        templates=(changed,) + self.snapshot.templates[1:])
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.capture_snapshot(child)
        self.assertEqual(caught.exception.code, "ORIGINAL_BASELINE_CHANGED")
        self.assertEqual(self.store.load_snapshot(self.snapshot.snapshot_id), self.snapshot)

    def test_complete_group_preserves_cookie_order_pending_metadata_and_originals(self):
        before = self.original_bytes()
        confirmed = self.confirmation()
        prepared = self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        self.assertEqual(prepared.snapshot_id, self.snapshot.snapshot_id)
        self.assertEqual(prepared.template_ids, tuple(t.template_id for t in self.snapshot.templates))
        self.assertFalse(hasattr(prepared, "start"))
        for template in confirmed.plan.templates:
            document = parse_json((prepared.directory / "templates" / (template.template_id + ".json")).read_bytes())
            self.assertEqual(document["cookie"], "SYNTHETIC_COOKIE_OLD")
            self.assertEqual([n for n, row in enumerate(document["accounts_urls"], 1) if row["enable"]], list(template.numbers))
        self.assertEqual(self.original_bytes(), before)
        self.assertEqual(InterruptedSnapshotStore(self.store.root).load_prepared_group(self.snapshot.snapshot_id, prepared.resume_run_id), prepared)

    def test_pending_accounts_are_kept_in_the_published_plan(self):
        self.master["accounts_urls"][15]["enable"] = False
        plan = build_resume_plan(self.snapshot, within(self.snapshot, 18), self.master)
        confirmed = confirm_resume_plan(plan, self.snapshot, self.master, confirmation_id=uid(500),
                                        expected_revision=0, resume_run_id=uid(600), accept_pending=True)
        group = self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        value = parse_json((group.directory / "plan.json").read_bytes())
        self.assertEqual({p["a_number"] for p in value["pending"]}, {16})

    def test_third_template_failure_publishes_no_runnable_group(self):
        original_write = self.store._write_json
        count = 0

        def fail(path, value):
            nonlocal count
            if path.parent.name == "templates":
                count += 1
                if count == 3:
                    raise InterruptedQueueError("SYNTHETIC_WRITE_FAILURE")
            return original_write(path, value)

        confirmed = self.confirmation()
        with patch.object(self.store, "_write_json", side_effect=fail), self.assertRaises(InterruptedQueueError):
            self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        self.assertFalse((self.saved / "resumptions" / confirmed.resume_run_id).exists())
        self.assertTrue(list((self.saved / "resumptions").glob(".*.preparing-*")))
        with self.assertRaises(InterruptedQueueError):
            InterruptedSnapshotStore(self.store.root).load_prepared_group(self.snapshot.snapshot_id, confirmed.resume_run_id)

    def test_readback_failure_publishes_no_group(self):
        confirmed = self.confirmation()
        with patch.object(self.store, "_load_resume_directory", side_effect=InterruptedQueueError("READBACK_FAILED")):
            with self.assertRaises(InterruptedQueueError):
                self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        self.assertFalse((self.saved / "resumptions" / confirmed.resume_run_id).exists())

    def test_publish_failure_preserves_staging_without_consuming_snapshot(self):
        confirmed = self.confirmation()
        with patch.object(self.store, "_publish", side_effect=InterruptedQueueError("IO_PUBLISH_FAILED")):
            with self.assertRaises(InterruptedQueueError):
                self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        self.assertFalse((self.saved / "resumptions" / confirmed.resume_run_id).exists())
        self.assertEqual(self.store.load_snapshot(self.snapshot.snapshot_id), self.snapshot)

    def test_master_drift_after_generation_prevents_publish(self):
        changed = copy.deepcopy(self.master)
        changed["accounts_urls"][15]["url"] = "synthetic-changed-after-preview"
        values = iter((self.master, changed))
        confirmed = self.confirmation()
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(confirmed, master_provider=lambda: next(values))
        self.assertEqual(caught.exception.code, "MASTER_CHANGED")
        self.assertFalse((self.saved / "resumptions" / confirmed.resume_run_id).exists())

    def test_stale_event_revision_prevents_preparing_a_new_group(self):
        confirmed = self.confirmation()
        self.store.append_event(self.snapshot.snapshot_id, RuntimeEvent("MANUAL_REVIEW", uid(600), "CHECKED"), expected_revision=0)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(confirmed, master_provider=lambda: self.master)
        self.assertEqual(caught.exception.code, "STALE_REVISION")

    def test_same_confirmation_is_idempotent_across_reopen_and_new_proposed_run_ID(self):
        one = self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        reopened = InterruptedSnapshotStore(self.store.root)
        two = reopened.prepare_resume_group(self.confirmation(rid=601), master_provider=lambda: self.master)
        self.assertEqual(one, two)
        published = [p for p in (self.saved / "resumptions").iterdir() if not p.name.startswith(".")]
        self.assertEqual(len(published), 1)

    def test_concurrent_same_confirmation_commits_one_group(self):
        def prepare(rid):
            return InterruptedSnapshotStore(self.store.root).prepare_resume_group(self.confirmation(rid=rid), master_provider=lambda: self.master)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(prepare, (600, 601)))
        self.assertEqual(values[0], values[1])
        self.assertEqual(len([p for p in (self.saved / "resumptions").iterdir() if not p.name.startswith(".")]), 1)

    def test_same_confirmation_with_changed_content_is_not_reused(self):
        self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        overrides = {self.snapshot.templates[0].template_id: {"quality": "different"}}
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(self.confirmation(rid=601, overrides=overrides), master_provider=lambda: self.master)
        self.assertEqual(caught.exception.code, "CONFIRMATION_CONFLICT")

    def test_started_request_cannot_be_prepared_as_another_launch(self):
        self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        self.store.append_event(self.snapshot.snapshot_id, RuntimeEvent("RUN_STATUS", uid(600), "RUNNING"), expected_revision=0)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        self.assertEqual(caught.exception.code, "CONFIRMATION_ALREADY_USED")
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.prepare_resume_group(self.confirmation(cid=501, rid=601, revision=1), master_provider=lambda: self.master)
        self.assertEqual(caught.exception.code, "SNAPSHOT_ALREADY_CLAIMED")

    def test_failed_run_requires_a_fresh_confirmation_and_preserves_old_group(self):
        first = self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        self.store.append_event(self.snapshot.snapshot_id, RuntimeEvent("RUN_STATUS", uid(600), "FAILED"), expected_revision=0)
        second = self.store.prepare_resume_group(self.confirmation(cid=501, rid=601, revision=1), master_provider=lambda: self.master)
        self.assertNotEqual(first.resume_run_id, second.resume_run_id)
        self.assertTrue(first.directory.is_dir())

    def test_group_directory_and_internal_run_ID_must_match(self):
        prepared = self.store.prepare_resume_group(self.confirmation(), master_provider=lambda: self.master)
        shutil.copytree(prepared.directory, prepared.directory.parent / uid(999))
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.load_prepared_group(self.snapshot.snapshot_id, uid(999))
        self.assertEqual(caught.exception.code, "RUN_ID_MISMATCH")

    def test_event_history_CAS_and_reopen(self):
        event = RuntimeEvent("MANUAL_REVIEW", uid(600), "CHECKED")
        self.assertEqual(self.store.append_event(self.snapshot.snapshot_id, event, expected_revision=0), 1)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.append_event(self.snapshot.snapshot_id, event, expected_revision=0)
        self.assertEqual(caught.exception.code, "STALE_REVISION")
        reopened = InterruptedSnapshotStore(self.store.root)
        self.assertEqual(reopened.revision(self.snapshot.snapshot_id), 1)
        self.assertEqual(reopened.read_events(self.snapshot.snapshot_id), (event,))

    def test_concurrent_event_append_with_same_revision_has_one_winner(self):
        def append(rid):
            try:
                return self.store.append_event(self.snapshot.snapshot_id, RuntimeEvent("MANUAL_REVIEW", uid(rid), "CHECKED"), expected_revision=0)
            except InterruptedQueueError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(append, (600, 601)))
        self.assertCountEqual(results, [1, "STALE_REVISION"])

    def test_post_completion_is_inherited_by_child_and_not_reset_by_new_run(self):
        for revision, status in enumerate(("RUNNING", "COMPLETED")):
            event = RuntimeEvent("POST_STATUS", uid(600), status, timing="queue", action="index")
            self.store.append_event(self.snapshot.snapshot_id, event, expected_revision=revision)
        child = replace(self.snapshot, snapshot_id=uid(22), parent_snapshot_id=self.snapshot.snapshot_id)
        self.store.capture_snapshot(child)
        key = ("queue", None, "index")
        self.assertEqual(self.store.post_states(child.snapshot_id)[key], PostStatus.COMPLETED)
        with self.assertRaises(InterruptedQueueError) as caught:
            self.store.append_event(child.snapshot_id, RuntimeEvent("POST_STATUS", uid(601), "PENDING", timing="queue", action="index"), expected_revision=0)
        self.assertEqual(caught.exception.code, "POST_ALREADY_COMPLETED")

    def test_running_post_action_is_uncertain_on_reopen(self):
        self.store.append_event(self.snapshot.snapshot_id, RuntimeEvent("POST_STATUS", uid(600), "RUNNING", timing="queue", action="cleanup"), expected_revision=0)
        reopened = InterruptedSnapshotStore(self.store.root)
        self.assertEqual(reopened.post_states(self.snapshot.snapshot_id)[("queue", None, "cleanup")], PostStatus.UNCERTAIN)
        self.assertEqual(reopened.post_states(self.snapshot.snapshot_id, recovering=False)[("queue", None, "cleanup")], PostStatus.RUNNING)

    def test_public_IO_error_does_not_contain_the_underlying_sensitive_message(self):
        with patch.object(Path, "open", side_effect=OSError("SYNTHETIC_SECRET_LOCATION")):
            with self.assertRaises(InterruptedQueueError) as caught:
                self.store._write_json(self.store.root / "new.json", {})
        self.assertEqual(str(caught.exception), "IO_WRITE_FAILED")


if __name__ == "__main__":
    unittest.main()

class C2StoreSidecarTests(unittest.TestCase):
    def test_runtime_location_does_not_create_files_or_change_original_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = InterruptedSnapshotStore(Path(directory))
            snapshot = make_snapshot(count=5)
            store.capture_snapshot(snapshot)
            before = {p.relative_to(store.root).as_posix(): p.read_bytes() for p in store.root.rglob('*') if p.is_file()}
            path = store.runtime_directory(snapshot.snapshot_id, uid(990))
            self.assertFalse(path.exists())
            self.assertEqual({p.relative_to(store.root).as_posix(): p.read_bytes() for p in store.root.rglob('*') if p.is_file()}, before)

    def test_reserved_pointer_name_does_not_hide_other_incomplete_material(self):
        with tempfile.TemporaryDirectory() as directory:
            store = InterruptedSnapshotStore(Path(directory))
            snapshot = make_snapshot(count=5)
            store.capture_snapshot(snapshot)
            (store.root / '.active-transaction.json').write_text('{}', encoding='utf-8')
            (store.root / '.unrelated-failure').mkdir()
            rows = store.list_snapshots()
            self.assertEqual(len(rows), 2)
            self.assertIn('REVIEW_REQUIRED', [r.state for r in rows])
class C2AtomicPublicationTests(unittest.TestCase):
    def scenario(self, root):
        store = InterruptedSnapshotStore(root)
        source, target = root / 'ready', root / 'published'
        source.mkdir(); (source / 'manifest.json').write_text('{}', encoding='utf-8')
        error = PermissionError('synthetic transient publication')
        error.winerror = 5
        return store, source, target, error

    def test_transient_directory_denial_is_bounded_and_still_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            store, source, target, error = self.scenario(Path(directory))
            original = Path.rename
            calls = []
            def rename(path, destination):
                calls.append(1)
                if len(calls) == 1: raise error
                return original(path, destination)
            with patch('douk_manager.core.interrupted_snapshot_store._windows_publication_error', return_value=True), patch.object(Path, 'rename', autospec=True, side_effect=rename), patch('douk_manager.core.interrupted_snapshot_store.time.sleep') as wait:
                store._publish(source, target)
            self.assertEqual(len(calls), 2)
            self.assertFalse(source.exists())
            self.assertTrue((target / 'manifest.json').is_file())
            wait.assert_called_once_with(0.05)

    def test_persistent_denial_preserves_source_and_never_publishes(self):
        with tempfile.TemporaryDirectory() as directory:
            store, source, target, error = self.scenario(Path(directory))
            with patch('douk_manager.core.interrupted_snapshot_store._windows_publication_error', return_value=True), patch.object(Path, 'rename', side_effect=error) as rename, patch('douk_manager.core.interrupted_snapshot_store.time.sleep') as wait:
                with self.assertRaisesRegex(InterruptedQueueError, 'IO_PUBLISH_FAILED'):
                    store._publish(source, target)
            self.assertEqual(rename.call_count, 3)
            self.assertEqual(wait.call_count, 2)
            self.assertTrue(source.is_dir())
            self.assertFalse(target.exists())

    def test_collision_never_overwrites_target(self):
        with tempfile.TemporaryDirectory() as directory:
            store, source, target, error = self.scenario(Path(directory))
            target.mkdir(); marker = target / 'existing'; marker.write_bytes(b'preserve')
            with self.assertRaisesRegex(InterruptedQueueError, 'DESTINATION_EXISTS'):
                store._publish(source, target)
            self.assertEqual(marker.read_bytes(), b'preserve')
            self.assertTrue(source.exists())
