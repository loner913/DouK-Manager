"""Settings severity comes from real gates; original output and actions remain intact."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QTextEdit
from douk_manager.core.engine_update import RollbackIntegrity
from douk_manager.startup import StartupState
from douk_manager.ui.pages.settings_engine_page import (
    show_settings_notice, show_settings_rollback_notice, sync_settings_read_only,
)
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_cross_page_table_width import rollback_point
from tests.test_overview_local_integration import overview_window
from tests.test_settings_engine_folds_integration import ready
from tests.test_settings_engine_folds_layout import folds, pump


def notice(window):
    return window.settings_output._settings_result_notice


def preview(point):
    return SimpleNamespace(point=point, current_main_sha256='a' * 64,
                           volume_stays=True, is_same_as_current=False)


def ratio(first, second):
    def luminance(color):
        channels=[color.redF(), color.greenF(), color.blueF()]
        values=[x/12.92 if x <= .04045 else ((x+.055)/1.055)**2.4 for x in channels]
        return sum(a*b for a,b in zip(values, (.2126,.7152,.0722)))
    values=sorted((luminance(first),luminance(second)))
    return (values[1]+.05)/(values[0]+.05)


class SettingsResultNoticeTests(unittest.TestCase):
    def test_all_seven_integrity_states_use_existing_gate_severity_and_full_reason(self):
        with overview_window(populate=False) as window:
            ready(window)
            for integrity in RollbackIntegrity:
                with self.subTest(integrity=integrity):
                    reason='合成拒绝原因 <原文> ' + '保留完整依据。' * 30
                    point=rollback_point(integrity, reason)
                    show_settings_rollback_notice(window.settings_output, point)
                    box=notice(window)
                    expected=('success' if integrity is RollbackIntegrity.OK else
                              'warning' if integrity is RollbackIntegrity.NO_MANIFEST else 'danger')
                    self.assertEqual(box.property('settingsNoticeTone'), expected)
                    self.assertFalse(box.isHidden())
                    if expected == 'danger':
                        self.assertIn(reason, box.reason_label.text())
                        self.assertIn('禁止回退', box.title_label.text())
                    if expected == 'warning':
                        self.assertIn('二次确认', box.reason_label.text())
                        self.assertNotIn('禁止回退', box.title_label.text())
                    self.assertEqual(box.reason_label.textFormat(), Qt.TextFormat.PlainText)

    def test_read_only_takes_priority_survives_output_changes_and_ready_clears_it(self):
        with overview_window(populate=False) as window:
            ready(window)
            box=notice(window)
            window._startup_result=SimpleNamespace(summary='合成检查失败：主档不可读 <保留原文>')
            window.controller.startup_state=StartupState.DEGRADED_READ_ONLY
            window._apply_action_gate()
            show_settings_rollback_notice(window.settings_output, rollback_point(RollbackIntegrity.OK))
            window.settings_output.setPlainText('上次完整结果，不应覆盖只读保护')
            self.assertIn('只读保护', box.title_label.text())
            self.assertEqual(box.property('settingsNoticeTone'), 'danger')
            self.assertEqual(box.reason_label.text(), window._startup_result.summary)
            self.assertFalse(window.engine_rollback_apply_button.isEnabled())
            window.controller.startup_state=StartupState.READY
            window._apply_action_gate()
            self.assertTrue(box.isHidden())
            self.assertIn('上次完整结果', window.settings_output.toPlainText())

    def test_summary_preserves_complete_plain_output_and_unrelated_result_clears_stale_summary(self):
        with overview_window(populate=False) as window:
            ready(window)
            output=window.settings_output
            text='完整原始输出 <b>原文</b>\n' + '\n'.join('路径/哈希/原因 '+str(i) for i in range(600))
            output.setPlainText(text)
            show_settings_rollback_notice(output, rollback_point(RollbackIntegrity.HASH_MISMATCH, '合成哈希不一致'))
            self.assertEqual(output.toPlainText(), text)
            with patch('douk_manager.ui_messages.datetime') as clock:
                clock.now.return_value = datetime(2026, 11, 1, 12, 34, 56)
                window._replace_info(output, '设置保存产生的新结果')
            self.assertTrue(notice(window).isHidden())
            self.assertEqual(output.toPlainText(), '[12:34:56] 设置保存产生的新结果')

    def test_real_rollback_preview_callback_sets_summary_without_dispatching_extra_work(self):
        with overview_window(populate=False) as window:
            ready(window)
            for integrity in (RollbackIntegrity.OK, RollbackIntegrity.NO_MANIFEST, RollbackIntegrity.UNREADABLE):
                point=rollback_point(integrity, '合成无法读取原因')
                window._render_engine_rollback_points((point,))
                window.engine_rollback_table.setCurrentCell(0,0)
                with patch.object(window, '_submit_coalesced_background') as submit:
                    window._preview_engine_rollback()
                    self.assertEqual(submit.call_count, 1)
                    self.assertEqual(submit.call_args.args[0].task_type, 'engine_rollback_preview')
                    submit.call_args.kwargs['on_success'](preview(point))
                    self.assertEqual(submit.call_count, 1)
                self.assertIn('回退点状态：'+integrity.value, window.settings_output.toPlainText())
                self.assertIn('当前 main.exe SHA-256：'+'a'*64, window.settings_output.toPlainText())
                self.assertFalse(notice(window).isHidden())

    def test_both_existing_execution_rejection_paths_show_danger_without_confirmation_or_apply(self):
        with overview_window(populate=False) as window:
            ready(window)
            rejected=rollback_point(RollbackIntegrity.HASH_MISMATCH, '合成程序哈希不一致')
            for point in (rejected, rollback_point(RollbackIntegrity.OK)):
                window._render_engine_rollback_points((point,))
                window.engine_rollback_table.setCurrentCell(0,0)
                with patch.object(window, '_submit_coalesced_background') as submit, \
                     patch.object(window, '_confirm_engine_rollback_dialog') as confirm, \
                     patch.object(window, '_submit_engine_rollback_apply') as apply:
                    window._apply_engine_rollback()
                    if point.integrity is RollbackIntegrity.OK:
                        submit.call_args.kwargs['on_success'](preview(rejected))
                        submit.call_args.kwargs['on_removed']()
                    else:
                        submit.assert_not_called()
                    confirm.assert_not_called(); apply.assert_not_called()
                self.assertEqual(notice(window).property('settingsNoticeTone'), 'danger')
                self.assertIn('合成程序哈希不一致', notice(window).reason_label.text())

    def test_warning_keeps_original_two_confirmations_and_original_apply_contract(self):
        with overview_window(populate=False) as window:
            ready(window)
            point=rollback_point(RollbackIntegrity.NO_MANIFEST)
            window._render_engine_rollback_points((point,))
            window.engine_rollback_table.setCurrentCell(0,0)
            show_settings_rollback_notice(window.settings_output, point)
            window._update_engine_rollback_buttons()
            self.assertTrue(window.engine_rollback_apply_button.isEnabled())
            self.assertEqual(notice(window).property('settingsNoticeTone'), 'warning')
            with patch.object(window, '_submit_coalesced_background') as submit, \
                 patch.object(window, '_confirm_engine_rollback_dialog', return_value=True) as confirm, \
                 patch.object(window, '_submit_engine_rollback_apply') as apply:
                window._apply_engine_rollback()
                submit.call_args.kwargs['on_success'](preview(point))
                submit.call_args.kwargs['on_removed']()
                self.assertEqual(confirm.call_count, 2)
                self.assertEqual(confirm.call_args.kwargs, {'unverified': True})
                apply.assert_called_once_with(point.directory, accept_unverified=True)

    def test_update_precheck_success_is_green_and_keeps_original_complete_output(self):
        with overview_window(populate=False) as window:
            ready(window)
            window.engine_update_zip.setText('Synthetic/只读预检.zip')
            result=SimpleNamespace(contains_packaged_volume=True, archive=Path('Synthetic/只读预检.zip'),
                archive_sha256='e'*64, package_prefix='Downloader/', file_count=37,
                uncompressed_bytes=44*1024*1024, main_exe_bytes=9*1024*1024)
            with patch.object(window, '_submit_coalesced_background') as submit:
                window._preview_engine_update()
                submit.call_args.kwargs['on_success'](result)
                self.assertEqual(submit.call_count,1)
            self.assertEqual(notice(window).property('settingsNoticeTone'), 'success')
            for value in ('e'*64, '文件数：37', '包内 Volume：有', '当前正式 Volume 尚未修改。'):
                self.assertIn(value, window.settings_output.toPlainText())

    def test_both_themes_and_widths_keep_readable_severity_bold_title_and_original_controls(self):
        with overview_window(populate=False) as window:
            ready(window)
            box=notice(window)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                for width, height in ((2560,40),(1279,32)):
                    window.resize(width,1400); pump()
                    self.assertEqual(window.width(),width)
                    for tone in ('danger','warning','success'):
                        show_settings_notice(window.settings_output,tone,'合成状态标题','原因说明。' * 35)
                        pump()
                        fg=box.reason_label.palette().color(QPalette.ColorRole.WindowText)
                        bg=box.palette().color(QPalette.ColorRole.Window)
                        self.assertGreaterEqual(ratio(fg,bg),4.5)
                        self.assertEqual(box.title_label.font().pixelSize(),14)
                        self.assertTrue(box.title_label.font().bold())
                        self.assertEqual(box.reason_label.font().pixelSize(),13)
                        self.assertGreater(box.reason_label.height(),0)
                    for fold in folds(window): fold.set_expanded(True)
                    pump()
                    self.assertEqual(window.engine_update_apply_button.height(),height)
                    self.assertEqual(window.engine_rollback_table.columnCount(),7)
                    self.assertFalse(any(f.isAncestorOf(box) for f in folds(window)))

    def test_page_theme_and_fold_changes_keep_summary_and_original_output(self):
        with overview_window(populate=False) as window:
            ready(window)
            window.settings_output.setPlainText('保留完整原始结果')
            show_settings_rollback_notice(window.settings_output, rollback_point(RollbackIntegrity.CONTAINS_VOLUME,'合成包含Volume'))
            for fold in folds(window): fold.set_expanded(False)
            window.navigate_to_page_label('账号任务')
            window._modern_theme.set_mode(ThemeMode.DARK)
            window.navigate_to_page_label('设置'); pump()
            self.assertEqual(notice(window).property('settingsNoticeTone'),'danger')
            self.assertIn('合成包含Volume',notice(window).reason_label.text())
            self.assertEqual(window.settings_output.toPlainText(),'保留完整原始结果')

    def test_original_unmounted_outputs_and_missing_output_remain_unchanged(self):
        app=QApplication.instance() or QApplication([])
        output=QTextEdit()
        try:
            output.setPlainText('原界面输出')
            for item in (None,output):
                sync_settings_read_only(item,'DEGRADED_READ_ONLY','原因')
                show_settings_notice(item,'danger','标题','原因')
                show_settings_rollback_notice(item,rollback_point(RollbackIntegrity.MISSING_MAIN))
            self.assertEqual(output.toPlainText(),'原界面输出')
        finally:
            output.deleteLater(); app.processEvents()
