from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import QSettings
from douk_manager.ui_state import (
    REDUCED_MOTION_KEY as KEY, REDUCED_MOTION_RESTORE_WARNING,
    ReducedMotionPreference, WindowStateStore,
)
import test_search_log_preference as fixture
from test_search_index_readonly import temporary_root


class ReducedMotionPreferenceTests(unittest.TestCase):
    def test_missing_defaults_to_animation_without_writing(self):
        settings=fixture.FakeSettings();result=WindowStateStore(settings).load_reduced_motion()
        self.assertFalse(result.enabled);self.assertEqual(result.warning,'')
        self.assertEqual((settings.writes,settings.syncs),([],0))

    def test_all_valid_boolean_encodings_restore_without_writing(self):
        for value in (True,'true','1',1,False,'false','0',0):
            settings=fixture.FakeSettings({KEY:value});result=WindowStateStore(settings).load_reduced_motion()
            self.assertEqual(result.enabled,value in (True,'true','1',1));self.assertEqual(result.warning,'')
            self.assertEqual(settings.writes,[])

    def test_invalid_and_read_error_fall_back_without_repair(self):
        for value in ('invalid',2,None,{},[],.5):
            settings=fixture.FakeSettings({KEY:value});result=WindowStateStore(settings).load_reduced_motion()
            self.assertFalse(result.enabled);self.assertEqual(result.warning,REDUCED_MOTION_RESTORE_WARNING)
            self.assertEqual(settings.writes,[])
        settings=fixture.FakeSettings()
        with patch.object(settings,'status',return_value=QSettings.Status.AccessError):
            self.assertEqual(WindowStateStore(settings).load_reduced_motion().warning,REDUCED_MOTION_RESTORE_WARNING)

    def test_save_failure_retains_the_current_choice_and_warns(self):
        settings=fixture.FakeSettings({KEY:False},fail_save=True)
        preference=ReducedMotionPreference(WindowStateStore(settings))
        self.assertFalse(preference.set_enabled(True));self.assertTrue(preference.enabled)
        self.assertEqual(preference.warning,'本次已生效，但偏好未保存；下次启动可能恢复默认。')
        self.assertFalse(settings.values[KEY])

    def test_explicit_change_only_writes_the_UI_preference_and_clears_warning(self):
        settings=fixture.FakeSettings({KEY:'bad','ui/theme/strategy':'dark',fixture.KEY:False})
        preference=ReducedMotionPreference(WindowStateStore(settings))
        self.assertTrue(preference.set_enabled(True));self.assertEqual(preference.warning,'')
        self.assertEqual(settings.writes,[(KEY,True)])
        self.assertEqual(settings.values['ui/theme/strategy'],'dark');self.assertFalse(settings.values[fixture.KEY])

    def test_non_boolean_save_never_writes(self):
        settings=fixture.FakeSettings();store=WindowStateStore(settings)
        for value in ('true',1,None):self.assertFalse(store.save_reduced_motion(value))
        self.assertEqual((settings.writes,settings.syncs),([],0))

    def test_read_and_write_exceptions_keep_safe_display_fallback(self):
        settings=fixture.FakeSettings();store=WindowStateStore(settings)
        for error in (OSError,RuntimeError,TypeError,ValueError):
            with patch.object(settings,'contains',side_effect=error('read')):
                self.assertEqual(store.load_reduced_motion().warning,REDUCED_MOTION_RESTORE_WARNING)
            with patch.object(settings,'setValue',side_effect=error('write')):
                preference=ReducedMotionPreference(store)
                self.assertFalse(preference.set_enabled(True));self.assertTrue(preference.enabled)

    def test_real_ini_keeps_unrelated_keys_and_uses_default_without_creating_file(self):
        temporary=temporary_root();self.addCleanup(temporary.cleanup)
        path=Path(temporary.name)/'ui.ini';store=WindowStateStore(QSettings(str(path),QSettings.Format.IniFormat))
        self.assertFalse(store.load_reduced_motion().enabled);self.assertFalse(path.exists())
        self.assertTrue(store.save_theme_strategy('dark'))
        self.assertTrue(store.save_reduced_motion(True))
        other=WindowStateStore(QSettings(str(path),QSettings.Format.IniFormat))
        self.assertTrue(other.load_reduced_motion().enabled)
        self.assertTrue(other.save_reduced_motion(False))
        self.assertFalse(store.load_reduced_motion().enabled)
        self.assertEqual(other.load_theme_strategy(),'dark')
