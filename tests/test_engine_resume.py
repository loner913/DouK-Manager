from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from pathlib import Path

from douk_manager.config import AppConfig
from douk_manager.core.backup import BackupService
from douk_manager.core.engine import EngineService, ProcessProbeState
from douk_manager.core.json_store import write_json_atomic
from douk_manager.core.queue_interruption_service import QueueInterruptionService
from douk_manager.core.resume_activation import ResumeActivation
from douk_manager.core.interrupted_evidence import final_evidence, evidence_position
from douk_manager.core.queue_resume_plan import build_resume_plan, confirm_resume_plan
from tests.helpers import make_test_paths
from test_interrupted_queue import uid
from test_interrupted_evidence import summary
from test_resume_activation import C2Fixture


def prepared_service(case):
    value = final_evidence(case.snapshot, current_template_id=case.snapshot.templates[0].template_id,
                           summary=summary(), engine_stopped=True)
    case.store.publish_final_evidence(case.snapshot.snapshot_id, value)
    position = evidence_position(case.snapshot, value)
    plan = build_resume_plan(case.snapshot, position, case.master)
    confirmed = confirm_resume_plan(plan, case.snapshot, case.master, confirmation_id=uid(871), expected_revision=0)
    service = QueueInterruptionService(case.store, case.activation)
    service.prepare(confirmed, lambda:case.master)
    return service


class EngineResumeTests(C2Fixture):
    def setUp(self):
        super().setUp()
        self.paths = make_test_paths(self.root / "engine-env", 20)
        write_json_atomic(self.paths.master_settings, self.master)
        write_json_atomic(self.paths.active_settings, self.master)
        self.active = self.paths.active_settings
        self.before = self.active.read_bytes()
        self.activation = ResumeActivation(self.store, self.active)
        self.service = prepared_service(self)
        self.engine = EngineService(self.paths, AppConfig(batch_accounts=50, rest_seconds=150), BackupService(self.paths))
        self.engine.external_running = Mock(return_value=False)
        self.engine.probe_external_running = Mock(return_value=NS(state=ProcessProbeState.SAFE))
        self.process = NS(pid=98765, poll=Mock(return_value=None), returncode=None)
        self.mutex = Mock(); self.mutex.popen_options.return_value = {}
        self.addCleanup(patch.stopall)
        patch("douk_manager.core.engine._WindowsEngineMutex.acquire", return_value=self.mutex).start()
        self.popen = patch("douk_manager.core.engine.subprocess.Popen", return_value=self.process).start()

    def test_run_uses_snapshot_cookie_and_single_run_environment(self):
        run = self.engine.start(resume_service=self.service)
        self.assertEqual(self.popen.call_args.kwargs["env"]["DOUK_ACCOUNT_BATCH_SIZE"], "11")
        self.assertEqual(self.popen.call_args.kwargs["env"]["DOUK_ACCOUNT_REST_SECONDS"], "30")
        self.assertEqual(self.engine.config.batch_accounts, 50)
        self.assertEqual(run.resume_snapshot_id, self.snapshot.snapshot_id)
        self.assertIn(b"SYNTHETIC_COOKIE_OLD", self.active.read_bytes())
        self.assertIs(self.engine.current, run)

    def test_run_start_time_is_bound_to_spawn_not_preparation(self):
        from datetime import datetime
        observed = []
        def launch(*args, **kwargs):
            observed.append(datetime.now())
            return self.process
        self.popen.side_effect = launch
        run = self.engine.start(resume_service=self.service)
        self.assertGreaterEqual(run.started_at, observed[0])

    def test_failed_spawn_restores_active_and_never_leaves_a_running_claim(self):
        self.popen.side_effect = OSError("synthetic spawn failure")
        with self.assertRaises(Exception): self.engine.start(resume_service=self.service)
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertFalse(self.activation.pending())
        self.assertIsNone(self.engine.current)

    def test_post_spawn_task_log_failure_keeps_process_and_transaction_owned(self):
        original = Path.write_text
        def writing(path, *args, **kwargs):
            if path.parent == self.paths.download_task_logs: raise OSError("synthetic log failure")
            return original(path, *args, **kwargs)
        with patch.object(Path, "write_text", autospec=True, side_effect=writing):
            with self.assertRaises(OSError): self.engine.start(resume_service=self.service)
        self.assertIs(self.engine.current.process, self.process)
        self.assertIs(self.service.context.run, self.engine.current)
        self.assertTrue(self.activation.pending())

    def test_master_drift_is_checked_before_active_change_or_spawn(self):
        changed = self.master.copy(); changed["accounts_urls"] = [dict(r) for r in self.master["accounts_urls"]]
        changed["accounts_urls"][0]["enable"] = False
        write_json_atomic(self.paths.master_settings, changed)
        with self.assertRaises(Exception): self.engine.start(resume_service=self.service)
        self.popen.assert_not_called()
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_foreign_stop_and_unknown_probe_do_not_release_current(self):
        run = self.engine.start(resume_service=self.service)
        with self.assertRaises(Exception): self.engine.stop_for_snapshot(NS())
        self.process.poll.return_value = 0
        self.engine.probe_external_running.return_value = NS(state=ProcessProbeState.UNKNOWN)
        self.assertFalse(self.engine.snapshot_run_stopped(run))
        self.assertIs(self.engine.current, run)

    def test_owned_stop_uses_existing_tree_control_and_retains_reference(self):
        run = self.engine.start(resume_service=self.service)
        def stopped(*args, **kwargs): self.process.poll.return_value = 1
        with patch.object(self.engine, "_terminate_process_tree", side_effect=stopped) as stop:
            self.assertTrue(self.engine.stop_for_snapshot(run))
        self.assertIs(stop.call_args.args[0], self.process)
        self.assertIs(self.engine.current, run)
