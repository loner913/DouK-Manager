from __future__ import annotations

import ast
from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from PySide6.QtWidgets import QApplication

from douk_manager.activity_reasons import (
    Conflict, GateReason, RejectedAction, rejection_conflict, resource_labels, startup_reason,
)
from douk_manager.activity_state import ActivitySnapshot, TaskEntry
from douk_manager.background import TaskRejectedError, TaskSpec
from douk_manager.startup import StartupState
from douk_manager.core.watchlist_promotion import PromotionPreview
import test_modern_ui_shell as shell_fixture


def task(task_id='blocker', *, resources=('settings', 'task_logs'), state='RUNNING'):
    return TaskEntry(task_id, 4, 'synthetic', '合成日志分析', state, resources,
                     datetime(2026, 10, 17, tzinfo=timezone.utc), None, True)


class ActivityReasonDataTests(unittest.TestCase):
    def test_projection_module_has_no_ui_or_qt_imports(self):
        path = Path(__file__).resolve().parents[1] / 'src/douk_manager/activity_reasons.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imports = [node.module or '' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        imports += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
        self.assertFalse(any(name.startswith(('PySide', 'ui', 'douk_manager.ui')) for name in imports))

    def test_explanations_are_frozen_data_without_business_actions(self):
        reason = GateReason('正在检查。', '请等待。', ('task',))
        conflict = Conflict('scan', '审计', reason.reason_text, reason.unlock_hint, reason.blocking_task_ids)
        with self.assertRaises(FrozenInstanceError):
            conflict.reason_text = 'changed'
        with self.assertRaises(FrozenInstanceError):
            reason.blocking_task_ids = ()
        self.assertFalse(hasattr(conflict, '__dict__'))
        self.assertTrue(all(not callable(value) for value in (
            conflict.action_id, conflict.blocked_action, conflict.reason_text, conflict.unlock_hint)))

    def test_resource_names_cover_current_keys_and_hide_unknown_internal_names(self):
        keys = ('collector_data', 'collector_process', 'diagnostics_dir', 'engine_files',
                'engine_process', 'index', 'result_logs', 'screenshots', 'settings',
                'startup_safety', 'task_logs', 'task_templates', 'video_tree', 'volume', 'watchlist')
        labels = resource_labels(keys)
        self.assertEqual(len(labels), len(keys))
        self.assertNotIn('其他受保护资源', labels)
        self.assertIn('原生日志', labels)
        self.assertEqual(resource_labels(('unknown_secret_key', 'another_key')), ('其他受保护资源',))
        self.assertNotIn('unknown_secret_key', str(resource_labels(('unknown_secret_key',))))

    def test_resource_refusal_names_every_actual_blocker_and_only_shared_resources(self):
        request = RejectedAction('audit', '账号审计', ('task_logs', 'settings'), None, 'resource')
        tasks = (task('one', resources=('task_logs', 'video_tree')),
                 task('two', resources=('settings',), state='CANCELLING'),
                 task('done', state='SUCCEEDED'), task('unrelated', resources=('index',)))
        result = rejection_conflict(request, ActivitySnapshot(tasks, (), False))
        self.assertEqual(result.blocking_task_ids, ('one', 'two'))
        self.assertIn('原生日志', result.reason_text)
        self.assertIn('正式主档', result.reason_text)
        self.assertNotIn('视频目录', result.reason_text)
        self.assertNotIn('task_logs', result.reason_text)
        self.assertIn('手动重试', result.unlock_hint)

    def test_released_or_terminal_conflicts_disappear_without_waiting_work(self):
        request = RejectedAction('audit', '账号审计', ('task_logs',), None, 'resource')
        for tasks in ((), (task(state='FAILED'),), (task(state='CANCELLED'),),
                      (task(state='QUEUED'),), (task(resources=('index',)),)):
            self.assertIsNone(rejection_conflict(request, ActivitySnapshot(tasks, (), False)))

    def test_duplicate_reason_uses_the_original_deduplication_match(self):
        request = RejectedAction('refresh', '刷新观察名单', (), 'one-dedup-key', 'duplicate')
        result = rejection_conflict(request, ActivitySnapshot((task('one'), task('two')), (), False),
                                    duplicate_task_ids=('two',))
        self.assertEqual(result.blocking_task_ids, ('two',))
        self.assertIn('无需重复启动', result.reason_text)
        self.assertIsNone(rejection_conflict(request, ActivitySnapshot((task(),), (), False)))

    def test_closing_refusal_is_not_kept_as_a_current_gate_after_closing_is_revoked(self):
        request = RejectedAction('scan', '扫描', (), None, 'closing')
        self.assertIsNone(rejection_conflict(request, ActivitySnapshot((), (), False)))
        self.assertIn('正在关闭', rejection_conflict(request, ActivitySnapshot((), (), True)).reason_text)

    def test_unknown_refusal_uses_a_safe_past_event_description(self):
        result = rejection_conflict(RejectedAction('scan', '扫描', (), None, 'internal-error'),
                                    ActivitySnapshot((), (), False))
        self.assertEqual(result.reason_text, '上次操作暂未启动。')
        self.assertNotIn('internal-error', result.reason_text)

    def test_read_only_uses_the_existing_reason_instead_of_claiming_startup_is_running(self):
        result = startup_reason('DEGRADED_READ_ONLY', '合成锁已被占用。')
        self.assertEqual(result.reason_text, '合成锁已被占用。')
        self.assertIn('重新检查', result.unlock_hint)
        self.assertIn('尚未完成', startup_reason('SAFETY_CHECKING').reason_text)


class ActivityGateProjectionTests(unittest.TestCase):
    _window = shell_fixture.ModernUiShellTests._window
    _dispose_window = shell_fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                yield window
            finally:
                window._background_bindings.clear()
                self._dispose_window(window)

    def reasons(self, window):
        return {item.action_id: item for item in window.activity_conflicts_snapshot()}

    def test_startup_and_read_only_reasons_follow_existing_button_groups(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.SAFETY_CHECKING
            window._apply_action_gate()
            self.assertFalse(window.watchlist_preview_button.isEnabled())
            self.assertIn('尚未完成', self.reasons(window)['watchlist_preview_button'].reason_text)
            window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
            window.controller.read_only_reason = '合成会话已失效。'
            window._apply_action_gate()
            self.assertFalse(window.watchlist_preview_button.isEnabled())
            self.assertEqual(self.reasons(window)['watchlist_preview_button'].reason_text, '合成会话已失效。')
            self.assertTrue(window.refresh_status_button.isEnabled())

    def test_watchlist_selection_and_record_state_keep_existing_available_actions(self):
        names = ('open', 'review', 'preview', 'confirm', 'retry', 'archive', 'restore', 'delete')
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            with patch.object(window, '_selected_watchlist_record', return_value=None):
                window._update_watchlist_button_states()
            self.assertIn('先选择', self.reasons(window)['watchlist_preview_button'].reason_text)
            for state, expected in (
                ('watching', {'open', 'review', 'preview', 'archive'}),
                ('archived', {'open', 'restore', 'delete'}),
                ('promoted', {'open'}),
            ):
                with patch.object(window, '_selected_watchlist_record', return_value={'w_id': 1, 'state': state}):
                    window._update_watchlist_button_states()
                enabled = {name for name in names if getattr(window, f'watchlist_{name}_button').isEnabled()}
                self.assertEqual(enabled, expected)
                reasons = self.reasons(window)
                for name in expected:
                    self.assertNotIn(f'watchlist_{name}_button', reasons)

    def test_watchlist_join_and_retry_still_require_the_matching_original_preview(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            record = {'w_id': 1, 'state': 'watching', 'promotion_recovery': {}}
            with patch.object(window, '_selected_watchlist_record', return_value=record):
                for status, confirm, retry in (('available', True, False), ('retry_required', False, True)):
                    window._watchlist_promotion_preview = PromotionPreview(
                        1, 2, '合成账号', '', '', True, status, '', None, None, None, None)
                    window._update_watchlist_button_states()
                    self.assertEqual(window.watchlist_confirm_button.isEnabled(), confirm)
                    self.assertEqual(window.watchlist_retry_button.isEnabled(), retry)

    def test_profile_busy_reason_retains_the_blocking_identity_then_clears_on_release(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            window._background_bindings['profile-task'] = SimpleNamespace(generation_key='profile_url_resolve')
            window._update_profile_button_states()
            # Gate snapshots do not require a task to be submitted again.
            window.coordinator.activity_snapshot = Mock(return_value=ActivitySnapshot((), (), False))
            reason = self.reasons(window)['result_open_home_button']
            self.assertEqual(reason.blocking_task_ids, ('profile-task',))
            window._background_bindings.clear()
            with patch.object(window, '_selected_result_a_number', return_value=1):
                window._update_profile_button_states()
            self.assertTrue(window.result_open_home_button.isEnabled())
            self.assertNotIn('result_open_home_button', self.reasons(window))

    def test_search_audit_stale_and_no_decisions_are_distinct_reasons(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            model = window._account_audit_model
            selection = Mock(selectedRows=Mock(return_value=[object()]))
            with patch.object(window.account_audit_table, 'selectionModel', return_value=selection):
                with patch.object(type(model), 'audit_current', new_callable=PropertyMock, return_value=False):
                    window._sync_account_search_gates()
                    self.assertFalse(window.account_audit_apply_button.isEnabled())
                    self.assertIn('审计', self.reasons(window)['account_audit_apply_button'].reason_text)
                with patch.object(type(model), 'audit_current', new_callable=PropertyMock, return_value=True):
                    window._account_audit_decisions.clear()
                    window._sync_account_search_gates()
                    self.assertIn('没有待应用', self.reasons(window)['account_audit_apply_button'].reason_text)
                    self.assertTrue(all(button.isEnabled() for button in window.account_audit_decision_buttons))

    def test_query_is_side_effect_free_and_never_runs_safety_checks_or_task_actions(self):
        with self.window() as window:
            window._apply_action_gate()
            with patch.object(window.coordinator, 'start') as start, \
                    patch.object(window.coordinator, 'request_cancel') as cancel, \
                    patch.object(window.controller, 'require_safe_write') as require, \
                    patch.object(window, '_apply_action_gate') as gates:
                first = window.activity_conflicts_snapshot()
                self.assertEqual(first, window.activity_conflicts_snapshot())
                self.assertTrue(first)
                for call in (start, cancel, require, gates):
                    call.assert_not_called()
                self.assertTrue(all(isinstance(item, Conflict) for item in first))

    def test_actual_resource_refusal_does_not_execute_or_automatically_retry(self):
        with self.window() as window:
            spec = TaskSpec('synthetic_scan', '合成审计', resource_keys=frozenset({'task_logs'}))
            action = Mock()
            with patch.object(window.coordinator, 'start', side_effect=TaskRejectedError(
                    'background task resource conflict: task_logs')) as start, \
                    patch.object(window.coordinator, 'activity_snapshot', return_value=ActivitySnapshot((task(),), (), False)) as snapshot:
                self.assertIsNone(window._submit_background(spec, action))
                conflicts = [item for item in window.activity_conflicts_snapshot() if item.source == 'rejection']
                self.assertEqual(len(conflicts), 1)
                self.assertEqual(conflicts[0].blocking_task_ids, ('blocker',))
                self.assertNotIn('task_logs', conflicts[0].reason_text)
                snapshot.return_value = ActivitySnapshot((), (), False)
                self.assertFalse(any(item.source == 'rejection' for item in window.activity_conflicts_snapshot()))
                start.assert_called_once()
                action.assert_not_called()

    def test_click_validation_is_a_past_message_not_a_fresh_safety_verdict(self):
        with self.window() as window:
            window._remember_activity_validation('audit', '审计', '合成会话失效。')
            result = [item for item in window.activity_conflicts_snapshot() if item.source == 'validation']
            self.assertEqual(len(result), 1)
            self.assertIn('上次校验未通过', result[0].reason_text)
            self.assertIn('不表示已重新校验', result[0].unlock_hint)
            self.assertIsInstance(result[0].reason_text, str)


if __name__ == '__main__':
    unittest.main()
