from __future__ import annotations

from pathlib import Path
import unittest

from PySide6.QtCore import QSettings
from douk_manager.ui_state import WindowStateStore
from test_search_index_readonly import temporary_root


KEY = "ui/search/unified_log_destination"


class FakeSettings:
    def __init__(self, values=None, status=QSettings.Status.NoError, fail_save=False):
        self.values = dict(values or {})
        self.error = status
        self.fail_save = fail_save
        self.writes = []
        self.syncs = 0

    def setAtomicSyncRequired(self, value):
        pass

    def status(self):
        return self.error

    def contains(self, key):
        return key in self.values

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.writes.append((key, value))
        if not self.fail_save:
            self.values[key] = value

    def sync(self):
        self.syncs += 1
        if self.fail_save:
            self.error = QSettings.Status.AccessError


class SearchLogPreferenceTests(unittest.TestCase):
    def test_preference_load_distinguishes_absent_from_false(self):
        absent = FakeSettings()
        result = WindowStateStore(absent).load_search_log_destination()
        self.assertTrue(result.checked)
        self.assertEqual(result.warning, "")
        self.assertEqual((absent.writes, absent.syncs), ([], 0))
        for value in (False, "false", "0", 0):
            with self.subTest(value=value):
                fake = FakeSettings({KEY: value})
                result = WindowStateStore(fake).load_search_log_destination()
                self.assertFalse(result.checked)
                self.assertEqual(result.warning, "")

    def test_true_and_false_survive_fresh_qsettings_instances_and_home_isolation(self):
        tmp = temporary_root()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        file = root / "state.ini"
        for checked in (False, True):
            store = WindowStateStore(QSettings(str(file), QSettings.Format.IniFormat))
            self.assertTrue(store.save_search_log_destination(checked))
            fresh = WindowStateStore(QSettings(str(file), QSettings.Format.IniFormat))
            result = fresh.load_search_log_destination()
            self.assertEqual(result.checked, checked)
            self.assertEqual(result.warning, "")
        independent = WindowStateStore(QSettings(str(root / "other-home.ini"), QSettings.Format.IniFormat))
        self.assertTrue(independent.load_search_log_destination().checked)
        self.assertFalse((root / "other-home.ini").exists())

    def test_invalid_and_read_failure_use_default_without_repairing_records(self):
        for value in ("maybe", "", 7, None, []):
            with self.subTest(value=value):
                fake = FakeSettings({KEY: value})
                result = WindowStateStore(fake).load_search_log_destination()
                self.assertTrue(result.checked)
                self.assertIn("上次选择无法恢复", result.warning)
                self.assertEqual((fake.writes, fake.syncs), ([], 0))
        for status in (QSettings.Status.AccessError, QSettings.Status.FormatError):
            fake = FakeSettings({KEY: False}, status=status)
            result = WindowStateStore(fake).load_search_log_destination()
            self.assertTrue(result.checked)
            self.assertIn("默认", result.warning)
            self.assertEqual(fake.writes, [])

    def test_save_failure_keeps_current_choice_across_panel_reopen(self):
        from douk_manager.ui_state import SearchLogPreference
        fake = FakeSettings({KEY: True}, fail_save=True)
        model = SearchLogPreference(WindowStateStore(fake))
        self.assertTrue(model.checked)
        self.assertFalse(model.set_checked(False))
        self.assertFalse(model.checked)
        self.assertIn("本次选择未能保存", model.warning)
        self.assertIn("未勾选", model.warning)
        self.assertTrue(fake.values[KEY])
        self.assertFalse(model.checked)  # Another dialog receives this same model.

    def test_successful_explicit_change_can_replace_invalid_value_but_read_cannot(self):
        from douk_manager.ui_state import SearchLogPreference
        fake = FakeSettings({KEY: "invalid"})
        model = SearchLogPreference(WindowStateStore(fake))
        self.assertEqual(fake.writes, [])
        self.assertTrue(model.set_checked(False))
        self.assertEqual(fake.values[KEY], False)
        self.assertEqual(model.warning, "")
        self.assertEqual(fake.writes, [(KEY, False)])

    def test_save_rejects_non_boolean_without_writing(self):
        fake = FakeSettings()
        store = WindowStateStore(fake)
        for value in ("true", 1, None):
            self.assertFalse(store.save_search_log_destination(value))
        self.assertEqual((fake.writes, fake.syncs), ([], 0))


if __name__ == "__main__":
    unittest.main()
