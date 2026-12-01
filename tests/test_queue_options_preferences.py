from pathlib import Path
from dataclasses import replace
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from douk_manager.ui_state import (
    QUEUE_RESULT_VIEW_KEY as KEY, QueueResultViewPreference, WindowStateStore,
)
from test_search_log_preference import FakeSettings
import test_modern_feature_reflow as reflow_tests


class QueueOptionsPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _ready_component(self, window):
        # Existing GUI result seam, not a real Startup execution or foreground
        # READY injection. The unready gate must remain in force beforehand.
        from test_startup_gui import make_result
        self.assertFalse(window.queue_pause_console.isEnabled())
        window._refresh_noncritical_after_startup = Mock()
        self.assertTrue(window.controller.begin_startup_check(1))
        self.assertTrue(window.apply_startup_result(make_result(1)))
        window._queue_monitor_options_changed()

    def test_absent_true_false_invalid_and_read_failure_do_not_repair_storage(self):
        fake = FakeSettings()
        result = WindowStateStore(fake).load_queue_result_view()
        self.assertEqual((result.checked, result.warning), (True, ''))
        self.assertEqual((fake.writes, fake.syncs), ([], 0))
        for value in (False, 'false', '0', 0, True, 'true', '1', 1):
            fake = FakeSettings({KEY:value})
            loaded = WindowStateStore(fake).load_queue_result_view()
            self.assertEqual(loaded.checked, value in (True, 'true', '1', 1))
            self.assertEqual(loaded.warning, '')
            self.assertEqual((fake.writes, fake.syncs), ([], 0))
        for value in ('invalid', '', 7, None, []):
            fake = FakeSettings({KEY:value})
            loaded = WindowStateStore(fake).load_queue_result_view()
            self.assertTrue(loaded.checked)
            self.assertIn('无法恢复', loaded.warning)
            self.assertEqual((fake.writes, fake.syncs), ([], 0))
        for status in (QSettings.Status.AccessError, QSettings.Status.FormatError):
            loaded = WindowStateStore(FakeSettings({KEY:False},status=status)).load_queue_result_view()
            self.assertTrue(loaded.checked)
            self.assertIn('无法恢复', loaded.warning)

    def test_real_ini_round_trip_both_values_and_separate_home_default(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'state.ini'
            for checked in (False, True):
                store = WindowStateStore(QSettings(str(path), QSettings.Format.IniFormat))
                self.assertTrue(store.save_queue_result_view(checked))
                self.assertIn('keep_console_after_download', path.read_text(encoding='utf-8'))
                fresh = WindowStateStore(QSettings(str(path), QSettings.Format.IniFormat))
                loaded = fresh.load_queue_result_view()
                self.assertEqual((loaded.checked, loaded.warning), (checked, ''))
            other = Path(folder)/'other.ini'
            self.assertTrue(WindowStateStore(QSettings(str(other),QSettings.Format.IniFormat)).load_queue_result_view().checked)
            self.assertFalse(other.exists())

    def test_save_failure_keeps_session_choice_and_does_not_change_other_preferences(self):
        fake = FakeSettings({KEY:True,'ui/theme/strategy':'dark'},fail_save=True)
        preference = QueueResultViewPreference(WindowStateStore(fake))
        self.assertFalse(preference.set_checked(False))
        self.assertFalse(preference.checked)
        self.assertIn('当前仍为未勾选',preference.warning)
        self.assertIn('重启后可能',preference.warning)
        self.assertTrue(fake.values[KEY])
        self.assertEqual(fake.writes,[(KEY,False)])
        self.assertEqual(fake.values['ui/theme/strategy'],'dark')

    def test_exceptions_and_non_boolean_saves_do_not_escape_or_write_other_keys(self):
        for error in (OSError, RuntimeError, TypeError, ValueError):
            fake=FakeSettings()
            store=WindowStateStore(fake)
            with patch.object(fake,'contains',side_effect=error('synthetic read')):
                self.assertIn('无法恢复',store.load_queue_result_view().warning)
            with patch.object(fake,'setValue',side_effect=error('synthetic save')):
                preference=QueueResultViewPreference(store)
                self.assertFalse(preference.set_checked(False))
                self.assertFalse(preference.checked)
        fake=FakeSettings({KEY:'invalid','ui/theme/strategy':'dark'})
        store=WindowStateStore(fake)
        for value in ('true',1,None):self.assertFalse(store.save_queue_result_view(value))
        self.assertEqual((fake.writes,fake.syncs),([],0))
        preference=QueueResultViewPreference(store)
        self.assertTrue(preference.set_checked(False))
        self.assertEqual(preference.warning,'')
        self.assertEqual(fake.writes,[(KEY,False)])
        self.assertEqual(fake.values['ui/theme/strategy'],'dark')

    def test_actual_window_restores_false_without_business_callback_and_persists_toggle(self):
        from douk_manager.gui import MainWindow
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'queue-ui.ini'
            store=WindowStateStore(QSettings(str(path),QSettings.Format.IniFormat))
            self.assertTrue(store.save_queue_result_view(False))
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(path)}), patch.object(
                MainWindow,'_result_view_option_changed',autospec=True) as callback:
                window=helper._window(root)
                try:
                    callback.assert_not_called()
                    self.assertFalse(window.queue_pause_console.isChecked())
                    self._ready_component(window)
                    window.queue_pause_console.click()
                    self.assertTrue(window.queue_pause_console.isChecked())
                    self.assertEqual(callback.call_args.args[1:],('queue',Qt.CheckState.Checked.value))
                    fresh=WindowStateStore(QSettings(str(path),QSettings.Format.IniFormat))
                    self.assertTrue(fresh.load_queue_result_view().checked)
                    self.assertFalse(window.queue_shutdown.isChecked())
                finally:helper._dispose_window(window)
                callback.reset_mock()
                window=helper._window(root)
                try:
                    callback.assert_not_called()
                    self.assertTrue(window.queue_pause_console.isChecked())
                    self._ready_component(window)
                    window.queue_pause_console.click()
                    self.assertFalse(WindowStateStore(QSettings(str(path),QSettings.Format.IniFormat)).load_queue_result_view().checked)
                finally:helper._dispose_window(window)

    def test_video_directory_button_resolves_current_path_and_never_creates_missing_directory(self):
        from douk_manager.gui import MainWindow
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}):
                window=helper._window(root)
                try:
                    self._ready_component(window)
                    first=root/'video-one';second=root/'video-two'
                    first.mkdir();second.mkdir()
                    with patch('douk_manager.gui.QDesktopServices.openUrl',return_value=True) as opened:
                        for target in (first,second):
                            window.controller.paths=replace(window.controller.paths,video_root=target)
                            window.queue_open_video_directory_button.click()
                            self.assertEqual(opened.call_args.args[0].toLocalFile(),str(target).replace('\\','/'))
                        self.assertEqual(opened.call_count,2)
                    missing=root/'missing-video'
                    window.controller.paths=replace(window.controller.paths,video_root=missing)
                    with patch('douk_manager.gui.QDesktopServices.openUrl') as opened, patch(
                        'douk_manager.gui.standard_message.warning') as warning:
                        MainWindow._open_video_directory(window)
                        opened.assert_not_called();warning.assert_called_once()
                    self.assertFalse(missing.exists())
                    window.controller.paths=replace(window.controller.paths,video_root=second)
                    with patch('douk_manager.gui.QDesktopServices.openUrl',return_value=False), patch(
                        'douk_manager.gui.standard_message.warning') as warning:
                        MainWindow._open_video_directory(window)
                        warning.assert_called_once()
                finally:helper._dispose_window(window)

    def test_cleanup_auto_unchecks_and_never_rechecks_when_index_is_enabled(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}):
                window=helper._window(root)
                try:
                    self._ready_component(window)
                    window.navigate_to_page_label('下载队列')
                    window.queue_cleanup.setChecked(True)
                    window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('none'))
                    self.app.processEvents()
                    self.assertFalse(window.queue_cleanup.isEnabled())
                    self.assertTrue(window.queue_cleanup_reason.isVisible())
                    self.assertIn('清理已关闭',window.queue_cleanup_reason.text())
                    self.assertFalse(window.queue_cleanup.isChecked())
                    QTest.mouseClick(window.queue_cleanup,Qt.MouseButton.LeftButton)
                    self.assertFalse(window.queue_cleanup.isChecked())
                    for mode in ('batch','queue'):
                        window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData(mode))
                        self.app.processEvents()
                        self.assertTrue(window.queue_cleanup.isEnabled())
                        self.assertFalse(window.queue_cleanup_reason.isVisible())
                        self.assertFalse(window.queue_cleanup.isChecked())
                        window.queue_cleanup.click()
                        self.assertTrue(window.queue_cleanup.isChecked())
                        window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('none'))
                        self.assertFalse(window.queue_cleanup.isChecked())
                    self.assertTrue(window.controller.config.cleanup_after_index)
                finally:helper._dispose_window(window)

    def test_initial_none_normalizes_cleanup_without_writing_business_config(self):
        from douk_manager.config import AppConfig
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            original=AppConfig.load.__func__
            def configured(cls,path):
                config=original(cls,path)
                config.index_post_mode='none';config.cleanup_after_index=True
                return config
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}), patch.object(
                AppConfig,'load',classmethod(configured)):
                window=helper._window(root)
                try:
                    self.assertFalse(window.queue_cleanup.isChecked())
                    self.assertFalse(window.queue_cleanup_gate.isEnabled())
                    self.assertTrue(window.controller.config.cleanup_after_index)
                    self.assertEqual(window._queue_monitor_state.modes['cleanup'],'none')
                    self.assertTrue(json.loads((root/'Data/app_config.json').read_text(encoding='utf-8'))['cleanup_after_index'])
                finally:helper._dispose_window(window)

    def test_auto_uncheck_blocks_recursion_and_keeps_active_monitor_state_unchanged(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}):
                window=helper._window(root)
                try:
                    self._ready_component(window)
                    state=window._queue_monitor_state
                    original_configure=state.configure
                    with patch.object(state,'configure',wraps=original_configure) as configure, patch.object(
                        window.controller,'update_post_options') as save:
                        window.queue_cleanup.setChecked(True)
                        configure.reset_mock()
                        window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('none'))
                        self.assertEqual(configure.call_count,1)
                        self.assertEqual(configure.call_args.args[2],False)
                        self.assertFalse(window.queue_cleanup.signalsBlocked())
                        save.assert_not_called()
                    window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('queue'))
                    window.queue_cleanup.setChecked(True)
                    before=(dict(state.modes),dict(state.states),state.scope,set(state.completed))
                    window.queue_active=True
                    with patch.object(state,'configure',wraps=original_configure) as configure:
                        window.queue_cleanup.blockSignals(True)
                        window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('none'))
                        self.assertFalse(window.queue_cleanup.isChecked())
                        self.assertTrue(window.queue_cleanup.signalsBlocked())
                        window.queue_cleanup.blockSignals(False)
                        configure.assert_not_called()
                    self.assertEqual(before,(dict(state.modes),dict(state.states),state.scope,set(state.completed)))
                    self.assertTrue(window.controller.config.cleanup_after_index)
                finally:
                    window.queue_active=False
                    helper._dispose_window(window)

    def test_save_failure_is_visible_in_actual_queue_output_without_reverting_checkbox(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}):
                window=helper._window(root)
                try:
                    self._ready_component(window)
                    window._queue_result_view_preference=QueueResultViewPreference(
                        WindowStateStore(FakeSettings({KEY:True},fail_save=True)))
                    window.queue_pause_console.setChecked(True)
                    window.queue_pause_console.click()
                    self.assertFalse(window.queue_pause_console.isChecked())
                    self.assertIn('结果查看选择未能保存',window.queue_output.toPlainText())
                finally:helper._dispose_window(window)

    def test_light_dark_auxiliary_buttons_and_cleanup_reason_fit_actual_qt(self):
        from douk_manager.ui.theme.theme_manager import ThemeMode
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        export=os.environ.get('QUEUE_OPTIONS_EVIDENCE')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.dict(os.environ,{'DOUK_MANAGER_UI_STATE_PATH':str(root/'ui.ini')}):
                window=helper._window(root)
                try:
                    self._ready_component(window)
                    for timer in (window._modern_status_timer,window.poll_timer,
                                  window.modern_overview._timer,window.modern_overview._clock_timer):timer.stop()
                    window.resize(2560,1400);window.navigate_to_page_label('下载队列')
                    for theme in (ThemeMode.LIGHT,ThemeMode.DARK):
                        window._modern_theme.set_mode(theme)
                        for mode in ('none','queue'):
                            window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData(mode))
                            self.app.processEvents();QTest.qWait(30)
                            self.assertEqual(window.queue_cleanup.isEnabled(),mode!='none')
                            self.assertFalse(window.queue_cleanup.isChecked())
                            self.assertEqual(window.queue_cleanup_reason.isVisible(),mode=='none')
                            for key in ('open_tasks','open_videos','open_logs','native_logs'):
                                button=window._queue_page_controls[key]
                                self.assertTrue(button.isVisible())
                                self.assertTrue(button.parentWidget().rect().contains(button.geometry()))
                                self.assertEqual(button.property('legacyRole'),'secondary')
                            if export:
                                target=Path(export);target.mkdir(parents=True,exist_ok=True)
                                self.assertTrue(window.grab().save(str(target/f'queue-{theme.value}-{mode}.png')))
                finally:helper._dispose_window(window)
