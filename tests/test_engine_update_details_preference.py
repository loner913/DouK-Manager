from pathlib import Path
import unittest

from PySide6.QtCore import QSettings
from douk_manager.ui_state import (
    ENGINE_UPDATE_DETAILS_KEY as KEY, EngineUpdateDetailsPreference, WindowStateStore,
)
import test_search_log_preference as fixture
from test_search_index_readonly import temporary_root


class EngineUpdateDetailsPreferenceTests(unittest.TestCase):
    def test_absent_is_collapsed_and_does_not_write(self):
        settings = fixture.FakeSettings()
        result = WindowStateStore(settings).load_engine_update_details()
        self.assertFalse(result.expanded)
        self.assertEqual(result.warning, '')
        self.assertEqual((settings.writes, settings.syncs), ([], 0))

    def test_boolean_and_ini_encodings_restore_without_writing(self):
        for value in (True, 'true', '1', 1, False, 'false', '0', 0):
            settings = fixture.FakeSettings({KEY: value})
            result = WindowStateStore(settings).load_engine_update_details()
            self.assertEqual(result.expanded, value in (True, 'true', '1', 1))
            self.assertEqual(result.warning, '')
            self.assertEqual((settings.writes, settings.syncs), ([], 0))

    def test_true_false_survive_fresh_settings_and_isolate_homes(self):
        temporary = temporary_root()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        path = root / 'state.ini'
        for expanded in (True, False):
            self.assertTrue(WindowStateStore(QSettings(str(path), QSettings.Format.IniFormat)).save_engine_update_details(expanded))
            result = WindowStateStore(QSettings(str(path), QSettings.Format.IniFormat)).load_engine_update_details()
            self.assertEqual((result.expanded, result.warning), (expanded, ''))
        other = root / 'other.ini'
        self.assertFalse(WindowStateStore(QSettings(str(other), QSettings.Format.IniFormat)).load_engine_update_details().expanded)
        self.assertFalse(other.exists())

    def test_invalid_and_read_error_collapse_and_warn_without_repair(self):
        for value in ('maybe', '', 7, None, []):
            settings = fixture.FakeSettings({KEY: value})
            result = WindowStateStore(settings).load_engine_update_details()
            self.assertFalse(result.expanded)
            self.assertIn('无法恢复', result.warning)
            self.assertEqual((settings.writes, settings.syncs), ([], 0))
        for status in (QSettings.Status.AccessError, QSettings.Status.FormatError):
            settings = fixture.FakeSettings({KEY: True}, status=status)
            result = WindowStateStore(settings).load_engine_update_details()
            self.assertFalse(result.expanded)
            self.assertIn('默认收起', result.warning)
            self.assertEqual(settings.writes, [])

    def test_save_failure_retains_session_choice_and_warns(self):
        settings = fixture.FakeSettings({KEY: False}, fail_save=True)
        preference = EngineUpdateDetailsPreference(WindowStateStore(settings))
        self.assertFalse(preference.set_expanded(True))
        self.assertTrue(preference.expanded)
        self.assertIn('当前保持展开', preference.warning)
        self.assertIn('重启后可能', preference.warning)
        self.assertFalse(settings.values[KEY])

    def test_explicit_change_repairs_only_preference_key(self):
        settings = fixture.FakeSettings({KEY: 'invalid', 'ui/theme/strategy': 'dark', fixture.KEY: False})
        preference = EngineUpdateDetailsPreference(WindowStateStore(settings))
        self.assertEqual(settings.writes, [])
        self.assertTrue(preference.set_expanded(True))
        self.assertEqual(preference.warning, '')
        self.assertEqual(settings.writes, [(KEY, True)])
        self.assertEqual(settings.values['ui/theme/strategy'], 'dark')
        self.assertFalse(settings.values[fixture.KEY])

    def test_non_boolean_save_does_not_write(self):
        settings = fixture.FakeSettings()
        store = WindowStateStore(settings)
        for value in ('true', 1, None):
            self.assertFalse(store.save_engine_update_details(value))
        self.assertEqual((settings.writes, settings.syncs), ([], 0))

    def test_read_and_save_exceptions_use_fallback_without_raising(self):
        from unittest.mock import patch
        settings = fixture.FakeSettings()
        store = WindowStateStore(settings)
        for error in (OSError, RuntimeError, TypeError, ValueError):
            with patch.object(settings, 'contains', side_effect=error('read')):
                result = store.load_engine_update_details()
                self.assertFalse(result.expanded)
                self.assertIn('无法恢复', result.warning)
            with patch.object(settings, 'setValue', side_effect=error('save')):
                preference = EngineUpdateDetailsPreference(store)
                self.assertFalse(preference.set_expanded(True))
                self.assertTrue(preference.expanded)
