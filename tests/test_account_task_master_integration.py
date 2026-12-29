from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from douk_manager.background import TaskState
from douk_manager.core.engine import ENGINE_MODE_BATCH
from douk_manager.core.settings_tasks import EarliestRule, MasterEarliestResult
from douk_manager.core.task_naming import quick_task_name
from douk_manager.startup import StartupState
from tests.test_master_earliest_service import master_fixture
from tests.test_overview_local_integration import overview_window, settle


def preview():
    with master_fixture() as (_paths, service):
        return service.preview_master_earliest('A1-A5,A8-A90', EarliestRule.from_text('7'))


def populate(window, value):
    window.master_expression.setText(value.expression)
    window.master_earliest_mode.setCurrentIndex(window.master_earliest_mode.findData('custom'))
    window.master_earliest_value.setText('7')
    window.controller.preview_master_earliest = Mock(return_value=value)
    window._preview_master_earliest()


class AccountTaskMasterIntegrationTests(unittest.TestCase):
    def test_original_four_buttons_use_synthetic_templates_activation_and_fake_engine(self):
        with master_fixture() as (paths, service), overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            window.task_expression.setText('A4,A5')
            window.task_name.setText('manual synthetic task')
            window.task_smart_private.setChecked(False)
            before = paths.master_settings.read_bytes()
            active_before = paths.active_settings.read_bytes()
            engine_service = window.controller.engine
            fake_run = SimpleNamespace(
                process=SimpleNamespace(pid=12345), task_log=paths.logs / 'synthetic.log',
                running=True, mode=ENGINE_MODE_BATCH,
            )
            templates = []

            def start(pause_after_exit, *, task_template):
                # The launch worker hands ownership back through engine.current.
                engine_service.current = fake_run
                return fake_run

            def create(expression, rule, persist_master, name, activate, excluded):
                self.assertFalse(persist_master)
                self.assertEqual(excluded, ())
                result = service.create_task(expression, task_earliest=rule,
                    persist_master_earliest=persist_master, task_name=name, activate=activate)
                templates.append(result.task_path)
                return result

            # Keep the engine stub installed during window teardown even if an assertion fails.
            engine = self.enterContext(patch.object(window.controller, 'start_current_download', side_effect=start))
            with patch.object(window, '_run', side_effect=lambda action, _output: action()), \
                    patch.object(window, '_queue_state_locked', return_value=False), \
                    patch.object(window, '_mark_download_started') as started, \
                    patch.object(window.controller, 'paths', paths), \
                    patch.object(window.controller, 'preview_selection', side_effect=service.preview) as selection, \
                    patch.object(window.controller, 'create_task', side_effect=create) as created, \
                    patch.object(engine_service, 'current', None), \
                    patch.object(window.controller, 'bind_started_run') as bound:
                window.task_form_buttons[0].click()
                selection.assert_called_once_with('A4,A5')
                self.assertEqual(list(paths.tasks.iterdir()), [])
                window.task_form_buttons[1].click()
                self.assertEqual(len(list(paths.tasks.glob('*.json'))), 1)
                self.assertEqual(paths.active_settings.read_bytes(), active_before)
                window.task_form_buttons[2].click()
                self.assertEqual(len(list(paths.tasks.glob('*.json'))), 2)
                self.assertNotEqual(paths.active_settings.read_bytes(), active_before)
                engine.assert_not_called()
                try:
                    window.task_form_buttons[3].click()
                    # Wait for launch and the removal callback before inspecting the handoff.
                    settle(window)
                    self.assertIsNone(window._launch)
                    self.assertEqual(len(list(paths.tasks.glob('*.json'))), 3)
                    self.assertEqual(created.call_count, 3)
                    engine.assert_called_once_with(True, task_template=templates[-1])
                    bound.assert_called_once_with(fake_run, ANY)
                    started.assert_called_once_with(fake_run, bound=True)
                    self.assertIs(window.queue_current, fake_run)
                    self.assertEqual(paths.master_settings.read_bytes(), before)
                    self.assertEqual(window.task_name.text(), 'manual synthetic task')
                finally:
                    window.queue_active = False
                    window.queue_current = None
                    window.controller.release_download_lifecycle()

    def test_original_gate_respects_new_card_preview_mode_busy_and_startup_states(self):
        from dataclasses import replace
        value = preview()
        with overview_window(populate=False) as window:
            window._apply_action_gate()
            self.assertFalse(window.master_persist_button.isEnabled())
            self.assertFalse(window.master_earliest_value.isEnabled())
            populate(window, value)
            window._apply_action_gate()
            self.assertTrue(window.master_persist_button.isEnabled())
            self.assertTrue(window.master_earliest_value.isEnabled())
            window._master_earliest_preview = replace(value, changed_numbers=())
            window._apply_action_gate()
            self.assertFalse(window.master_persist_button.isEnabled())
            window._master_earliest_preview = value
            window._master_earliest_task_id = 'synthetic-pending'
            window._apply_action_gate()
            controls = (window.master_preview_button, window.master_expression,
                window.master_earliest_mode, window.master_earliest_value, window.master_persist_button)
            self.assertTrue(all(not control.isEnabled() for control in controls))
            window._master_earliest_removed()
            window._apply_action_gate()
            self.assertTrue(window.master_preview_button.isEnabled())
            self.assertTrue(window.master_earliest_value.isEnabled())
            self.assertFalse(window.master_persist_button.isEnabled())
            for state in (StartupState.DEGRADED_READ_ONLY, StartupState.CLOSING):
                window.controller.startup_state = state
                window._master_earliest_preview = value
                window._apply_action_gate()
                self.assertTrue(all(not control.isEnabled() for control in controls))
            window.controller.startup_state = StartupState.READY
            window._apply_action_gate()

    def test_preview_updates_only_new_summary_and_input_change_invalidates_write(self):
        value = preview()
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            window.task_name.setText('keep manual name')
            with patch.object(window, 'refresh_all') as refresh, patch.object(window, '_cancel_shutdown_for_new_work') as cancel:
                populate(window, value)
                self.assertIn('将写入 81', window.master_earliest_summary.text())
                self.assertTrue(window.master_persist_button.isEnabled())
                window.master_earliest_value.setText('8')
                self.assertIsNone(window._master_earliest_preview)
                self.assertFalse(window.master_persist_button.isEnabled())
                self.assertEqual(window.task_name.text(), 'keep manual name')
                refresh.assert_not_called()
                cancel.assert_not_called()

    def test_dialog_cancel_or_changed_input_never_submits(self):
        value = preview()
        with overview_window(populate=False) as window:
            populate(window, value)
            with patch.object(window, '_confirm_master_earliest_dialog', return_value=False), patch.object(window, '_submit_background') as submit:
                window._persist_master_earliest()
                submit.assert_not_called()
            def changed(_preview):
                window.master_expression.setText('A2')
                return True
            with patch.object(window, '_confirm_master_earliest_dialog', side_effect=changed), patch.object(window, '_submit_background') as submit:
                window._persist_master_earliest()
                submit.assert_not_called()

    def test_real_coordinator_receipt_and_late_removed_or_closing_callbacks(self):
        value = preview()
        result = MasterEarliestResult(value, Path('Synthetic/Backups/BeforeChange/one'), 'before-sha', 'after-sha')
        with overview_window(populate=False) as window:
            populate(window, value)
            window.controller.persist_master_earliest = Mock(return_value=result)
            with patch.object(window, '_confirm_master_earliest_dialog', return_value=True):
                window._persist_master_earliest()
            task_id = window._master_earliest_task_id
            generation = window._background_generations['master_earliest_write']
            settle(window)
            window.controller.persist_master_earliest.assert_called_once()
            args = window.controller.persist_master_earliest.call_args
            self.assertEqual(args.kwargs['expected_master_hash'], value.master_content_hash)
            self.assertEqual(args.args[0], value.expression)
            self.assertIn('after-sha', window.task_output.toPlainText())
            self.assertIsNone(window._master_earliest_task_id)
            self.assertFalse(window.master_persist_button.isEnabled())
            before = window.task_output.toPlainText()
            window._on_background_task_settled(task_id, generation, TaskState.SUCCEEDED, result)
            self.assertEqual(window.task_output.toPlainText(), before)
            window.controller.startup_state = StartupState.CLOSING
            window._master_earliest_written(result)
            self.assertEqual(window.task_output.toPlainText(), before)
            window.controller.startup_state = StartupState.READY

    def test_pending_write_is_deduplicated_and_declares_original_shared_resources(self):
        value = preview()
        with overview_window(populate=False) as window:
            populate(window, value)
            with patch.object(window, '_confirm_master_earliest_dialog', return_value=True) as confirm, patch.object(window, '_submit_background', return_value='synthetic-pending') as submit:
                window._persist_master_earliest()
                window._persist_master_earliest()
                confirm.assert_called_once()
                submit.assert_called_once()
                spec = submit.call_args.args[0]
                self.assertEqual(spec.resource_keys, frozenset({'settings', 'volume', 'collector_process'}))
                self.assertTrue(spec.dynamic_cancellation)
            window._master_earliest_task_id = None

    def test_quick_name_reads_current_days_preserves_manual_failure_and_other_options(self):
        with overview_window(populate=False) as window:
            expression = window.task_expression.text()
            smart = window.task_smart_private.isChecked()
            window.controller.generate_quick_task_name = Mock(side_effect=lambda days: quick_task_name(1724, days, now=datetime(2026, 9, 5)))
            with patch.object(window, 'refresh_all') as refresh, patch.object(window, '_cancel_shutdown_for_new_work') as cancel:
                window.task_private_days.setValue(3)
                window.task_quick_name_button.click()
                self.assertEqual(window.task_name.text(), 'A1-A1724_智能跳过3D_生成于20260905')
                window.task_name.setText('manual edit')
                window.task_private_days.setValue(7)
                self.assertEqual(window.task_name.text(), 'manual edit')
                window.task_quick_name_button.click()
                self.assertEqual(window.task_name.text(), 'A1-A1724_智能跳过7D_生成于20260905')
                window.controller.generate_quick_task_name.side_effect = OSError('synthetic unreadable master')
                window.task_name.setText('preserve on failure')
                window.task_quick_name_button.click()
                self.assertEqual(window.task_name.text(), 'preserve on failure')
                self.assertIn('synthetic unreadable', window.task_name_hint.text())
                self.assertEqual(window.task_expression.text(), expression)
                self.assertEqual(window.task_smart_private.isChecked(), smart)
                refresh.assert_not_called()
                cancel.assert_not_called()
