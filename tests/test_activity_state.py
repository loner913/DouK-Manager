from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError, fields
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer
from PySide6.QtWidgets import QApplication

from douk_manager.activity_state import ActivitySnapshot, HistoryRecord, ProgressSnapshot
from douk_manager.background import (
    BackgroundTaskCoordinator, CancellationToken, ClosePolicy, TaskFailure,
    TaskRecord, TaskRejectedError, TaskSpec, TaskState,
)
from douk_manager.operation import OperationContext, OperationProgress


def record(task_id: str = 'task', generation: int = 3, **options: object) -> TaskRecord:
    return TaskRecord(
        task_id=task_id, generation=generation, token=CancellationToken(),
        thread=None, worker=None,
        spec=TaskSpec('synthetic', '合成检查', resource_keys=frozenset({'volume', 'settings'})),
        started_at=datetime(2026, 10, 17, tzinfo=timezone.utc), **options,
    )


class ActivitySnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.coordinator = BackgroundTaskCoordinator()
        self.item = record(state=TaskState.RUNNING)
        self.coordinator._records[self.item.task_id] = self.item

    def entry(self):
        return self.coordinator.activity_snapshot().tasks[0]

    def finish(self, outcome=TaskState.SUCCEEDED, payload=None) -> None:
        self.coordinator._on_worker_settled(self.item.task_id, self.item.generation, outcome, payload)

    def test_data_module_does_not_import_ui_or_qt(self) -> None:
        path = Path(__file__).resolve().parents[1] / 'src/douk_manager/activity_state.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imports = [node.module or '' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        imports += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
        self.assertFalse(any(name.startswith(('PySide', 'douk_manager.ui', 'ui')) for name in imports))

    def test_snapshot_is_deeply_immutable_and_detached_from_records(self) -> None:
        value = self.coordinator.activity_snapshot()
        self.assertIsInstance(value, ActivitySnapshot)
        self.assertEqual(value.tasks[0].resource_keys, ('settings', 'volume'))
        with self.assertRaises(FrozenInstanceError):
            value.is_closing = True
        with self.assertRaises(FrozenInstanceError):
            value.tasks[0].title = 'changed'
        self.item.spec = TaskSpec('other', '其他任务')
        self.item.state = TaskState.CANCELLING
        self.assertEqual(value.tasks[0].title, '合成检查')
        self.assertEqual(value.tasks[0].state, 'RUNNING')
        self.assertEqual(value.tasks[0].started_at.tzinfo, timezone.utc)

    def test_query_does_not_admit_cancel_or_remove_tasks(self) -> None:
        self.coordinator._validate_start = Mock(side_effect=AssertionError('admission'))
        self.coordinator.request_cancel = Mock(side_effect=AssertionError('cancel'))
        self.coordinator._maybe_remove = Mock(side_effect=AssertionError('remove'))
        self.assertTrue(self.entry().can_cancel)
        self.assertIs(self.coordinator._records['task'], self.item)
        self.assertFalse(self.item.token.is_cancelled())

    def test_queued_is_not_exposed_as_waiting_work(self) -> None:
        self.item.state = TaskState.QUEUED
        self.assertEqual(self.coordinator.activity_snapshot().tasks, ())
        self.assertTrue(self.coordinator.has_active_tasks())
        self.assertEqual(self.item.state, TaskState.QUEUED)

    def test_cancellation_snapshot_tracks_static_gates_without_changing_them(self) -> None:
        self.assertTrue(self.entry().can_cancel)
        self.item.spec = TaskSpec('synthetic', '合成检查', cancellable=False)
        self.assertFalse(self.entry().can_cancel)
        self.assertFalse(self.coordinator.request_cancel('task'))
        self.item.spec = TaskSpec('synthetic', '合成检查', critical_write_started=True)
        self.assertFalse(self.entry().can_cancel)
        self.assertFalse(self.coordinator.request_cancel('task'))
        self.item.spec = TaskSpec('synthetic', '合成检查')
        self.assertTrue(self.coordinator.request_cancel('task'))
        self.assertEqual(self.entry().state, 'CANCELLING')
        self.assertFalse(self.entry().can_cancel)

    def test_dynamic_critical_phase_and_terminal_seal_are_not_cancellable(self) -> None:
        self.item.operation_context = OperationContext()
        self.assertTrue(self.entry().can_cancel)
        self.item.operation_context.enter_critical_phase()
        self.assertFalse(self.entry().can_cancel)
        self.assertFalse(self.coordinator.request_cancel('task'))
        self.item.operation_context = OperationContext()
        self.item.operation_context.seal_terminal()
        self.assertFalse(self.entry().can_cancel)

    def test_snapshot_eligibility_does_not_bypass_later_critical_phase(self) -> None:
        self.item.operation_context = OperationContext()
        self.assertTrue(self.entry().can_cancel)
        self.item.operation_context.enter_critical_phase()
        self.assertFalse(self.coordinator.request_cancel('task'))
        self.assertEqual(self.item.state, TaskState.RUNNING)

    def test_snapshot_and_completion_history_do_not_write_files(self) -> None:
        with patch('builtins.open', side_effect=AssertionError('no history files')):
            self.coordinator._on_worker_progress('task', 3, OperationProgress('scan', '检查中', 1, 2))
            self.finish()
            self.item.observe_thread_finished()
            self.coordinator._maybe_remove(self.item)
            self.assertEqual(len(self.coordinator.activity_snapshot().recent), 1)

    def test_progress_is_copied_and_stale_or_late_progress_is_ignored(self) -> None:
        events = []
        self.coordinator.task_progress.connect(lambda *args: events.append(args))
        self.coordinator._on_worker_progress('task', 2, OperationProgress('old', 'old', 99, 99))
        self.assertIsNone(self.entry().progress)
        progress = OperationProgress('scan', '检查中', 2, 5)
        self.coordinator._on_worker_progress('task', 3, progress)
        before = self.entry().progress
        self.assertIsInstance(before, ProgressSnapshot)
        self.assertIsNot(before, progress)
        with self.assertRaises(FrozenInstanceError):
            before.current = 99
        self.coordinator._on_worker_progress('task', 3, OperationProgress('scan', '检查中', 3, 5))
        self.assertEqual(before.current, 2)
        self.assertEqual(self.entry().progress.current, 3)
        self.finish()
        self.coordinator._on_worker_progress('task', 3, OperationProgress('late', 'late', 5, 5))
        self.assertEqual(self.entry().progress.current, 3)
        self.assertEqual(len(events), 2)

    def test_other_ordinary_progress_preserves_existing_dispatch(self) -> None:
        values = []
        self.coordinator.task_progress.connect(lambda _id, _generation, value: values.append(value))
        payload = {'custom': [1, 2]}
        self.coordinator._on_worker_progress('task', 3, payload)
        self.assertIs(values[0], payload)
        self.assertIsNone(self.entry().progress)

    def test_projection_does_not_copy_mutable_or_mistyped_progress_fields(self) -> None:
        for value in (
            {'phase': 'scan'}, OperationProgress('scan', 'text', [1], 2),
            OperationProgress('scan', 'text', True, 2), OperationProgress([], 'text'),
            OperationProgress('scan', 'text', 1, 2, 'yes'),
        ):
            with self.subTest(value=value):
                self.assertIsNone(ProgressSnapshot.from_progress(value))
        self.assertEqual(ProgressSnapshot.from_progress(OperationProgress('scan', 'text')).current, None)

    def test_normal_terminal_is_visible_before_signals_and_removed_once(self) -> None:
        observed = []
        self.coordinator.task_settled.connect(lambda *_: observed.append(('settled', self.coordinator.activity_snapshot())))
        self.coordinator.task_removed.connect(lambda *_: observed.append(('removed', self.coordinator.activity_snapshot())))
        self.coordinator.idle.connect(lambda: observed.append(('idle', self.coordinator.activity_snapshot())))
        self.coordinator._idle_emitted = False
        self.finish(payload={'private_result': 'not in history'})
        value = observed[0][1]
        self.assertEqual(len(value.tasks), 1)  # The original thread cleanup gate remains.
        self.assertEqual(len(value.recent), 1)
        self.assertFalse(value.tasks[0].can_cancel)
        self.item.observe_thread_finished()
        self.coordinator._maybe_remove(self.item)
        self.coordinator._maybe_remove(self.item)
        self.assertEqual([name for name, _ in observed], ['settled', 'removed', 'idle'])
        self.assertEqual(observed[-1][1].tasks, ())
        self.assertEqual(observed[-1][1].recent, value.recent)

    def test_history_never_copies_payload_error_or_live_objects(self) -> None:
        self.finish(TaskState.FAILED, TaskFailure('SyntheticError', 'secret path/token', 'private trace'))
        value = self.coordinator.activity_snapshot().recent[0]
        self.assertIsInstance(value, HistoryRecord)
        self.assertEqual(value.result, 'FAILED')
        self.assertIsNone(value.target_count)
        self.assertIsNone(value.evidence_ref)
        self.assertNotIn('secret', repr(value))
        self.assertNotIn('private', repr(value))
        names = {field.name for field in fields(value)}
        self.assertFalse(names.intersection({'payload', 'traceback', 'token', 'callback', 'thread', 'worker'}))
        with self.assertRaises(FrozenInstanceError):
            value.result = 'SUCCEEDED'

    def test_late_terminal_does_not_rewrite_first_result_or_timestamp(self) -> None:
        self.finish(TaskState.CANCELLED, 'cancelled')
        first = self.coordinator.activity_snapshot().recent[0]
        self.finish(TaskState.SUCCEEDED, {'late': True})
        self.assertEqual(self.coordinator.activity_snapshot().recent, (first,))
        self.assertEqual(first.finished_at, self.item.finished_at)
        self.assertEqual(first.result, 'CANCELLED')

    def test_finished_without_terminal_keeps_existing_internal_only_failure(self) -> None:
        marker = object()
        self.item.thread = marker
        settled, removed = [], []
        self.coordinator.task_settled.connect(lambda *args: settled.append(args))
        self.coordinator.task_removed.connect(removed.append)
        self.coordinator._observe_thread_finished('task', marker)
        self.coordinator._observe_thread_finished('task', marker)
        value = self.coordinator.activity_snapshot()
        self.assertEqual(value.tasks, ())
        self.assertEqual(len(value.recent), 1)
        self.assertEqual(value.recent[0].result, 'FAILED')
        self.assertEqual(settled, [])
        self.assertEqual(removed, ['task'])

    def test_invalid_terminal_protocol_is_still_failed_and_not_exposed_raw(self) -> None:
        self.finish(TaskState.RUNNING, QObject())
        self.assertEqual(self.coordinator.activity_snapshot().recent[0].result, 'FAILED')
        self.assertIsInstance(self.item.payload, TaskFailure)
        self.assertEqual(self.item.payload.error_type, 'InternalTaskProtocolError')

    def test_history_is_session_local_newest_first_and_keeps_generation(self) -> None:
        self.finish()
        self.item.observe_thread_finished()
        self.coordinator._maybe_remove(self.item)
        second = record('task', 4, state=TaskState.RUNNING)
        self.coordinator._records['task'] = second
        self.coordinator._on_worker_settled('task', 4, TaskState.SUCCEEDED, None)
        recent = self.coordinator.activity_snapshot().recent
        self.assertEqual([entry.generation for entry in recent], [4, 3])
        self.assertEqual(BackgroundTaskCoordinator().activity_snapshot().recent, ())

    def test_snapshot_does_not_change_close_or_resource_rejection(self) -> None:
        self.item.spec = TaskSpec('synthetic', '合成检查', resource_keys=frozenset({'settings'}), close_policy=ClosePolicy.REJECT)
        before = self.coordinator.activity_snapshot()
        with self.assertRaises(TaskRejectedError):
            self.coordinator._validate_start(TaskSpec('other', '其他', resource_keys=frozenset({'settings'})))
        self.assertFalse(self.coordinator.begin_closing())
        self.assertEqual(self.coordinator.activity_snapshot(), before)
        self.item.spec = TaskSpec('synthetic', '合成检查', close_policy=ClosePolicy.WAIT, cancellable=False)
        self.assertFalse(self.coordinator.begin_closing())
        self.assertTrue(self.coordinator.activity_snapshot().is_closing)
        self.assertFalse(self.entry().can_cancel)


class ActivityThreadLifecycleTests(unittest.TestCase):
    def test_real_thread_progress_terminal_and_removal_preserve_order(self) -> None:
        app = QApplication.instance() or QApplication([])
        coordinator = BackgroundTaskCoordinator()
        loop = QEventLoop()
        events = []
        progress_values = []
        coordinator.task_progress.connect(lambda *_: progress_values.append(coordinator.activity_snapshot()))
        coordinator.task_settled.connect(lambda *_: events.append('settled'))
        coordinator.task_removed.connect(lambda *_: events.append('removed'))
        coordinator.idle.connect(lambda: (events.append('idle'), loop.quit()))
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)

        def action(context):
            context.report_progress(OperationProgress('scan', '合成进度', 1, 2))
            return {'private_receipt': ['not copied']}

        task_id = coordinator.start(TaskSpec('synthetic', '合成线程', dynamic_cancellation=True), 17, action)
        timeout.start(5000)
        loop.exec()
        timeout.stop()
        self.assertFalse(coordinator.has_active_tasks())
        self.assertEqual(events, ['settled', 'removed', 'idle'])
        value = coordinator.activity_snapshot()
        self.assertEqual(value.tasks, ())
        self.assertEqual([(item.task_id, item.generation, item.result) for item in value.recent], [(task_id, 17, 'SUCCEEDED')])
        self.assertEqual(progress_values[0].tasks[0].progress.current, 1)
        self.assertGreaterEqual(value.recent[0].finished_at, value.recent[0].started_at)
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
