"""Original settings operation callbacks stay independent of fold visibility."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from douk_manager.config import EngineLayout
from douk_manager.core.engine_update import RollbackIntegrity
from douk_manager.startup import StartupState
from tests.test_cross_page_table_width import rollback_point
from tests.test_overview_local_integration import overview_window
from tests.test_settings_engine_folds_layout import folds, pump


def ready(window):
    window.controller.startup_state = StartupState.READY
    window._apply_action_gate()
    window.navigate_to_page_label('设置')
    for fold in folds(window): fold.set_expanded(True)
    pump()


class SettingsEngineFoldsIntegrationTests(unittest.TestCase):
    def test_first_registration_uses_the_saved_engine_and_a_trusted_zip(self):
        with overview_window() as window:
            ready(window)
            self.assertFalse(window.engine_registration_button.isEnabled())

            exe = window.controller.paths.engine_exe.with_name("DouK-Downloader.exe")
            window.controller.paths = replace(
                window.controller.paths,
                engine_exe=exe,
                engine_layout=EngineLayout.SIBLING_VOLUME,
            )
            window.engine_edit.setText(str(exe))
            window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
            window._apply_action_gate()
            self.assertTrue(window.engine_registration_button.isEnabled())

            archive = exe.parent / "trusted.zip"
            digest = "a" * 64
            with patch("douk_manager.gui.QFileDialog.getOpenFileName", return_value=(str(archive), "")), \
                 patch("douk_manager.gui.QInputDialog.getText", return_value=(digest, True)), \
                 patch.object(window, "_submit_background") as submit, \
                 patch.object(window.controller, "register_engine_installation") as register:
                window.engine_registration_button.click()
                submit.assert_called_once()
                spec, action = submit.call_args.args
                self.assertEqual(spec.resource_keys, frozenset({"engine_files", "settings"}))
                action(None)
                register.assert_called_once_with(Path(archive), digest, engine_exe=exe.resolve(), context=None)

    def test_install_keeps_independent_preview_then_original_C10_and_apply(self):
        with overview_window() as window:
            ready(window)
            window.engine_update_zip.setText('Synthetic/引擎.zip')
            with patch.object(window, '_submit_coalesced_background') as submit, \
                 patch.object(window, '_confirm_engine_update', return_value=True) as confirm, \
                 patch.object(window, '_submit_engine_update_apply') as apply:
                window.engine_update_apply_button.click()
                self.assertEqual(submit.call_count, 1)
                self.assertEqual(submit.call_args.args[0].task_type, 'engine_update_preview_for_apply')
                preview = SimpleNamespace(synthetic=True)
                submit.call_args.kwargs['on_success'](preview)
                submit.call_args.kwargs['on_removed']()
                confirm.assert_called_once_with(preview)
                apply.assert_called_once()

    def test_rollback_original_selection_and_integrity_gates_survive_hide_show(self):
        with overview_window() as window:
            ready(window)
            points = tuple(rollback_point(i) for i in (RollbackIntegrity.OK, RollbackIntegrity.NO_MANIFEST, RollbackIntegrity.HASH_MISMATCH))
            window._render_engine_rollback_points(points)
            for row, allowed in enumerate((True, True, False)):
                window.engine_rollback_table.setCurrentCell(row, 0)
                window._update_engine_rollback_buttons()
                self.assertEqual(window.engine_rollback_apply_button.isEnabled(), allowed)
                folds(window)[1].set_expanded(False); folds(window)[1].set_expanded(True)
                self.assertIs(window._selected_engine_rollback_point(), points[row])
                self.assertEqual(window.engine_rollback_apply_button.isEnabled(), allowed)
            window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
            window._update_engine_rollback_buttons()
            self.assertFalse(window.engine_rollback_apply_button.isEnabled())
            self.assertFalse(window.engine_rollback_preview_button.isEnabled())

    def test_no_manifest_still_runs_original_C11_then_C12_before_apply(self):
        with overview_window() as window:
            ready(window)
            point = rollback_point(RollbackIntegrity.NO_MANIFEST)
            window._render_engine_rollback_points((point,))
            window.engine_rollback_table.setCurrentCell(0, 0)
            window._update_engine_rollback_buttons()
            with patch.object(window, '_submit_coalesced_background') as submit, \
                 patch.object(window, '_confirm_engine_rollback_dialog', return_value=True) as confirm, \
                 patch.object(window, '_submit_engine_rollback_apply') as apply:
                window.engine_rollback_apply_button.click()
                submit.assert_called_once()
                preview = SimpleNamespace(point=point)
                submit.call_args.kwargs['on_success'](preview)
                submit.call_args.kwargs['on_removed']()
                self.assertEqual(confirm.call_count, 2)
                self.assertEqual(confirm.call_args.kwargs, {'unverified': True})
                apply.assert_called_once_with(point.directory, accept_unverified=True)

    def test_folding_never_submits_cancels_clears_or_changes_original_statistics(self):
        with overview_window() as window:
            ready(window)
            window.engine_update_zip.setText('Synthetic/选择保持.zip')
            window.settings_output.setPlainText('未截断原操作结果\n' + '完整输出 ' * 400)
            window.engine_rollback_usage_label.setText('正在统计磁盘占用…')
            window._engine_rollback_usage_task_id = 'synthetic-usage'
            window._update_engine_rollback_buttons()
            output = window.settings_output.toPlainText()
            try:
                with patch.object(window, '_submit_background') as submit, \
                     patch.object(window, '_submit_coalesced_background') as coalesced, \
                     patch.object(window, '_cancel_background') as cancel:
                    for fold in folds(window): fold.set_expanded(False)
                    pump()
                    submit.assert_not_called(); coalesced.assert_not_called(); cancel.assert_not_called()
                    self.assertEqual(window.engine_update_zip.text(), 'Synthetic/选择保持.zip')
                    self.assertEqual(window.settings_output.toPlainText(), output)
                    self.assertEqual(window.engine_rollback_usage_label.text(), '正在统计磁盘占用…')
                    folds(window)[1].set_expanded(True)
                    window.engine_rollback_usage_cancel_button.click()
                    cancel.assert_called_once_with('synthetic-usage')
            finally:
                window._engine_rollback_usage_task_id = None

    def test_rollback_note_edit_and_failure_restore_use_existing_callback_while_collapsed(self):
        with overview_window() as window:
            ready(window)
            point = rollback_point(RollbackIntegrity.OK)
            window._render_engine_rollback_points((point,))
            folds(window)[1].set_expanded(False)
            item = window.engine_rollback_table.item(0, 5)
            with patch.object(window.controller, 'save_engine_rollback_note', return_value='合成新备注') as save:
                item.setText('合成新备注')
                save.assert_called_once_with(point.directory, '合成新备注')
                self.assertEqual(window._engine_rollback_points[0].note, '合成新备注')
            with patch.object(window.controller, 'save_engine_rollback_note', side_effect=OSError('合成保存失败')) as save:
                item.setText('失败后的备注')
                save.assert_called_once()
                self.assertEqual(item.text(), '合成新备注')
                self.assertIn('备注保存失败', window.settings_output.toPlainText())

    def test_refresh_and_readonly_preview_still_dispatch_exact_original_operations(self):
        with overview_window() as window:
            ready(window)
            window.engine_update_zip.setText('Synthetic/只读预检.zip')
            with patch.object(window, '_submit_coalesced_background') as preview, \
                 patch.object(window, '_submit_background') as refresh:
                window.engine_update_preview_button.click()
                preview.assert_called_once()
                self.assertEqual(preview.call_args.args[0].task_type, 'engine_update_preview')
                window.engine_rollback_refresh_button.click()
                refresh.assert_called_once()
                self.assertEqual(refresh.call_args.args[0].task_type, 'engine_rollback_list')

    def test_global_search_reveals_only_target_fold_without_click_or_gate_change(self):
        with overview_window() as window:
            window.controller.startup_state = StartupState.READY
            window._apply_action_gate()
            window.navigate_to_page_label('设置')
            update, rollback = folds(window)
            self.assertFalse(update.header.isChecked())
            self.assertFalse(rollback.header.isChecked())
            entries = window._command_button_entries()
            chooser = next(entry for entry in entries if entry.title == '选择'
                           and '新下载引擎 ZIP' in entry.subtitle)
            controls = (chooser.payload.widget(), window.engine_update_preview_button,
                        window.engine_update_apply_button, window.engine_rollback_refresh_button,
                        window.engine_rollback_usage_cancel_button,
                        window.engine_rollback_preview_button, window.engine_rollback_apply_button)
            targets = [next(entry for entry in entries if entry.payload.widget() is button)
                       for button in controls]
            enabled_before = [button.isEnabled() for button in controls]
            clicked = []
            for button, entry in zip(controls, targets):
                button.clicked.connect(lambda checked=False, button=button: clicked.append(button))
                self.assertIsNotNone(entry.payload.reveal)
                self.assertEqual('当前不可用' in entry.subtitle, not button.isEnabled())
            self.assertFalse(window.engine_rollback_preview_button.isEnabled())
            for entry, selected, other in ((chooser, update, rollback),
                                            (targets[5], rollback, update)):
                update.set_expanded(False)
                rollback.set_expanded(False)
                window.navigate_to_page_label('总览')
                with patch.object(window, '_submit_background') as submit, \
                     patch.object(window, '_submit_coalesced_background') as coalesced, \
                     patch.object(window, '_submit_engine_update_apply') as install, \
                     patch.object(window, '_submit_engine_rollback_apply') as restore, \
                     patch.object(window, '_cancel_background') as cancel:
                    window._activate_command_entry(entry)
                    pump()
                    self.assertIs(window.tabs.currentWidget(), window.modern_feature_pages['settings'])
                    self.assertTrue(selected.header.isChecked())
                    self.assertFalse(other.header.isChecked())
                    self.assertTrue(entry.payload.widget().isVisible())
                    self.assertEqual([button.isEnabled() for button in controls], enabled_before)
                    submit.assert_not_called()
                    coalesced.assert_not_called()
                    install.assert_not_called()
                    restore.assert_not_called()
                    cancel.assert_not_called()
            self.assertEqual(clicked, [])
