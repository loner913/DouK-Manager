from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from douk_manager.core.task_naming import quick_task_name
from douk_manager.core.json_store import read_json, write_json_atomic
from tests.test_master_earliest_service import master_fixture


class TaskQuickNameTests(unittest.TestCase):
    def test_requested_example_and_dynamic_days_and_range(self):
        when = datetime(2026, 9, 5, 4, tzinfo=timezone.utc)
        self.assertEqual(quick_task_name(1724, 3, now=when), 'A1-A1724_智能跳过3D_生成于20260905')
        self.assertEqual(quick_task_name(1724, 7, now=when), 'A1-A1724_智能跳过7D_生成于20260905')
        self.assertEqual(quick_task_name(1800, 7, now=when), 'A1-A1800_智能跳过7D_生成于20260905')

    def test_each_call_uses_current_utc8_day_at_midnight_boundary(self):
        first = datetime(2026, 11, 1, 15, 59, 59, tzinfo=timezone.utc)
        next_day = datetime(2026, 11, 1, 16, tzinfo=timezone.utc)
        self.assertTrue(quick_task_name(1724, 3, now=first).endswith('20261101'))
        self.assertTrue(quick_task_name(1724, 3, now=next_day).endswith('20261102'))
        calls = []
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                instant = (first, next_day)[len(calls)]
                calls.append(tz)
                return cls.fromtimestamp(instant.timestamp(), tz)
        with patch('douk_manager.core.task_naming.datetime', Clock):
            self.assertTrue(quick_task_name(1724, 3).endswith('20261101'))
            self.assertTrue(quick_task_name(1724, 3).endswith('20261102'))
            self.assertEqual(len(calls), 2)

    def test_invalid_or_empty_count_days_and_date_are_rejected(self):
        for total in (0, -1, True, 1.5, None):
            with self.subTest(total=total), self.assertRaises(ValueError):
                quick_task_name(total, 3)
        for days in (0, -1, True, 3.5, 3651):
            with self.subTest(days=days), self.assertRaises(ValueError):
                quick_task_name(1724, days)
        with self.assertRaises(ValueError):
            quick_task_name(1724, 3, now='bad date')

    def test_master_max_includes_disabled_and_blank_positions_and_is_fresh(self):
        with master_fixture(8) as (paths, service):
            raw = paths.master_settings.read_bytes()
            self.assertEqual(service.master_account_count(), 8)
            self.assertIn('A1-A8_', quick_task_name(service.master_account_count(), 3))
            self.assertEqual(paths.master_settings.read_bytes(), raw)
            document = read_json(paths.master_settings)
            document['accounts_urls'].append(dict(document['accounts_urls'][-1], enable=False, url=''))
            write_json_atomic(paths.master_settings, document)
            self.assertEqual(service.master_account_count(), 9)
            self.assertIn('A1-A9_', quick_task_name(service.master_account_count(), 7))
