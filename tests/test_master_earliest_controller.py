from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from douk_manager.controller import ControllerError, ManagerController
from douk_manager.core.settings_tasks import EarliestRule
from douk_manager.core.task_naming import quick_task_name
from douk_manager.operation import OperationContext, TaskCancelled


def controller():
    owner = object.__new__(ManagerController)
    owner.require_operational_ready = Mock()
    owner.require_download_lifecycle_idle = Mock()
    owner.engine = NS(external_running=Mock(return_value=False))
    owner.collector = NS(running=False, health=Mock(return_value=False))
    result = NS(preview=NS(changed_numbers=(1, 2)), backup_path=Path('Synthetic/BeforeChange'), master_sha256_after='after')
    owner.tasks = NS(persist_master_earliest=Mock(return_value=result),
        preview_master_earliest=Mock(return_value='preview'), master_account_count=Mock(return_value=1724))
    owner.logger = Mock()
    return owner


class MasterEarliestControllerTests(unittest.TestCase):
    def test_write_keeps_context_snapshot_binding_and_existing_resource_guards(self):
        c = controller()
        rule = EarliestRule.from_text('7')
        context = OperationContext()
        result = c.persist_master_earliest('A1-A2', rule, expected_master_hash='before', context=context)
        c.tasks.persist_master_earliest.assert_called_once_with('A1-A2', rule, expected_master_hash='before', context=context)
        c.require_download_lifecycle_idle.assert_called_once_with()
        self.assertIs(result, c.tasks.persist_master_earliest.return_value)

    def test_startup_lifecycle_engine_and_owned_or_external_collector_each_refuse(self):
        for gate in ('startup', 'lifecycle', 'engine', 'collector_owned', 'collector_external'):
            with self.subTest(gate=gate):
                c = controller()
                if gate == 'startup': c.require_operational_ready.side_effect = ControllerError('startup not ready')
                if gate == 'lifecycle': c.require_download_lifecycle_idle.side_effect = ControllerError('lifecycle busy')
                if gate == 'engine': c.engine.external_running.return_value = True
                if gate == 'collector_owned': c.collector.running = True
                if gate == 'collector_external': c.collector.health.return_value = True
                with self.assertRaises(ControllerError):
                    c.persist_master_earliest('A1', EarliestRule.empty(), expected_master_hash='hash')
                c.tasks.persist_master_earliest.assert_not_called()

    def test_preexisting_cancel_never_reaches_service(self):
        c = controller()
        context = OperationContext()
        context.request_cancel()
        with self.assertRaises(TaskCancelled):
            c.persist_master_earliest('A1', EarliestRule.empty(), expected_master_hash='hash', context=context)
        c.tasks.persist_master_earliest.assert_not_called()

    def test_preview_and_quick_name_are_readonly_and_count_is_reloaded(self):
        c = controller()
        rule = EarliestRule.from_text('7')
        self.assertEqual(c.preview_master_earliest('A1', rule), 'preview')
        c.tasks.master_account_count.side_effect = [1724, 1800]
        with patch('douk_manager.controller.quick_task_name', side_effect=lambda n, d: quick_task_name(n, d)):
            self.assertTrue(c.generate_quick_task_name(3).startswith('A1-A1724_智能跳过3D_'))
            self.assertTrue(c.generate_quick_task_name(7).startswith('A1-A1800_智能跳过7D_'))
        self.assertEqual(c.tasks.master_account_count.call_count, 2)
        c.tasks.persist_master_earliest.assert_not_called()
        c.require_download_lifecycle_idle.assert_not_called()
        c.engine.external_running.assert_not_called()
        c.collector.health.assert_not_called()

    def test_unreadable_master_never_returns_fabricated_name(self):
        c = controller()
        c.tasks.master_account_count.side_effect = OSError('synthetic unreadable master')
        with self.assertRaisesRegex(OSError, 'synthetic unreadable'):
            c.generate_quick_task_name(3)
