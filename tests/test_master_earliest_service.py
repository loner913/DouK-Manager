from contextlib import contextmanager
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from douk_manager.core.backup import BackupService
from douk_manager.core.json_store import read_json, write_json_atomic
from douk_manager.core.settings_tasks import EarliestRule, SettingsTaskError, SettingsTaskService
from douk_manager.core import settings_tasks as module
from douk_manager.operation import OperationContext, TaskCancelled
from douk_manager.core.locks import ProcessFileLock, LockBusyError, critical_section
from tests.helpers import make_test_paths


@contextmanager
def master_fixture(total=96):
    with tempfile.TemporaryDirectory() as directory:
        paths = make_test_paths(Path(directory), total)
        document = read_json(paths.master_settings)
        for number, account in enumerate(document['accounts_urls'], 1):
            account.update(enable=number not in (1, 2, 3, 84, 85),
                url='' if number in (82, 83) else f'https://www.douyin.com/user/{number}',
                earliest=7 if number in (4, 5, 86, 87, 88, 89, 90) else 90 if 8 <= number <= 14 else 30)
            account['preserve_extra'] = {'position': number}
        document['preserve_root'] = {'value': [1, 'unchanged']}
        write_json_atomic(paths.master_settings, document)
        backup = BackupService(paths)
        yield paths, SettingsTaskService(paths, backup)


class MasterEarliestServiceTests(unittest.TestCase):
    expression = 'A1-A5,A8-A90'

    def test_preview_is_readonly_and_counts_all_positions_on_both_axes(self):
        with master_fixture() as (paths, service):
            before = paths.master_settings.read_bytes(), paths.master_settings.stat().st_mtime_ns
            with patch.object(service.backup, 'create_critical_snapshot') as backup:
                p = service.preview_master_earliest(self.expression, EarliestRule.from_text('7'))
            self.assertEqual((len(p.requested_numbers), len(p.changed_numbers), len(p.unchanged_numbers)), (88, 81, 7))
            self.assertEqual((len(p.enabled_numbers), len(p.disabled_numbers)), (76, 5))
            self.assertEqual((len(p.valid_url_numbers), len(p.blank_url_numbers)), (79, 2))
            self.assertEqual(dict(p.before_values), {30: 74, 90: 7})
            self.assertEqual(p.disabled_numbers, (1, 2, 3, 84, 85))
            self.assertEqual(before, (paths.master_settings.read_bytes(), paths.master_settings.stat().st_mtime_ns))
            backup.assert_not_called()

    def test_write_preserves_every_other_field_active_settings_and_task_files(self):
        with master_fixture() as (paths, service):
            before = read_json(paths.master_settings)
            raw = paths.master_settings.read_bytes()
            active = paths.active_settings.read_bytes(), paths.active_settings.stat().st_mtime_ns
            old_task = paths.tasks / 'existing-synthetic-task.json'
            old_task.write_bytes(b'{"synthetic":true}')
            tasks = [(p.name, p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(paths.tasks.iterdir())]
            p = service.preview_master_earliest(self.expression, EarliestRule.from_text('7'))
            result = service.persist_master_earliest(self.expression, EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            expected = copy.deepcopy(before)
            for number in p.requested_numbers:
                expected['accounts_urls'][number - 1]['earliest'] = 7
            self.assertEqual(read_json(paths.master_settings), expected)
            self.assertEqual(active, (paths.active_settings.read_bytes(), paths.active_settings.stat().st_mtime_ns))
            self.assertEqual(tasks, [(p.name, p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(paths.tasks.iterdir())])
            self.assertEqual((result.backup_path / 'Volume/settings_master.json').read_bytes(), raw)
            self.assertEqual(result.backup_path.parent.name, 'BeforeChange')
            self.assertNotEqual(result.master_sha256_before, result.master_sha256_after)

    def test_keep_and_already_current_never_backup_or_write(self):
        with master_fixture() as (paths, service):
            before = paths.master_settings.read_bytes()
            for expression, rule in [(self.expression, EarliestRule.keep()), ('A4,A5', EarliestRule.from_text('7'))]:
                p = service.preview_master_earliest(expression, rule)
                context = OperationContext()
                with patch.object(service.backup, 'create_critical_snapshot') as backup:
                    result = service.persist_master_earliest(expression, rule, expected_master_hash=p.master_content_hash, context=context)
                self.assertIsNone(result.backup_path)
                self.assertEqual(result.master_sha256_before, result.master_sha256_after)
                self.assertFalse(context.critical_to_completion)
                backup.assert_not_called()
            self.assertEqual(before, paths.master_settings.read_bytes())

    def test_empty_string_is_written_without_deleting_earliest_field(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1-A5', EarliestRule.empty())
            service.persist_master_earliest('A1-A5', EarliestRule.empty(), expected_master_hash=p.master_content_hash)
            for row in read_json(paths.master_settings)['accounts_urls'][:5]:
                self.assertIn('earliest', row)
                self.assertEqual(row['earliest'], '')

    def test_changed_master_is_refused_before_backup(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest(self.expression, EarliestRule.from_text('7'))
            current = read_json(paths.master_settings)
            current['accounts_urls'][-1]['latest'] = 'new external value'
            write_json_atomic(paths.master_settings, current)
            changed = paths.master_settings.read_bytes()
            with patch.object(service.backup, 'create_critical_snapshot') as backup:
                with self.assertRaisesRegex(SettingsTaskError, '预览后已变化'):
                    service.persist_master_earliest(self.expression, EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            backup.assert_not_called()
            self.assertEqual(changed, paths.master_settings.read_bytes())

    def test_existing_process_lock_refuses_write_without_backup_or_file_change(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.empty())
            before = paths.master_settings.read_bytes()
            with ProcessFileLock(paths.lock_file), patch.object(module, 'critical_section',
                    side_effect=lambda path: critical_section(path, timeout=0)), \
                    patch.object(service.backup, 'create_critical_snapshot') as backup:
                with self.assertRaises(LockBusyError):
                    service.persist_master_earliest('A1', EarliestRule.empty(), expected_master_hash=p.master_content_hash)
            backup.assert_not_called()
            self.assertEqual(before, paths.master_settings.read_bytes())

    def test_master_changed_during_snapshot_is_refused_without_restore(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.empty())
            original = service.backup.create_critical_snapshot
            changed = []
            def snapshot(*args, **kwargs):
                result = original(*args, **kwargs)
                document = read_json(paths.master_settings)
                document['preserve_root']['external'] = True
                write_json_atomic(paths.master_settings, document)
                changed.append(paths.master_settings.read_bytes())
                return result
            with patch.object(service.backup, 'create_critical_snapshot', side_effect=snapshot), \
                    patch.object(service.backup, 'restore_named_files') as restore:
                with self.assertRaisesRegex(SettingsTaskError, '备份期间主档已变化'):
                    service.persist_master_earliest('A1', EarliestRule.empty(), expected_master_hash=p.master_content_hash)
            restore.assert_not_called()
            self.assertEqual(changed[0], paths.master_settings.read_bytes())

    def test_backup_failure_leaves_master_unchanged(self):
        with master_fixture() as (paths, service):
            before = paths.master_settings.read_bytes()
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            with patch.object(service.backup, 'create_critical_snapshot', side_effect=OSError('synthetic backup failure')):
                with self.assertRaisesRegex(OSError, 'synthetic backup failure'):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            self.assertEqual(before, paths.master_settings.read_bytes())

    def test_wrong_snapshot_is_refused_without_restoring_external_data(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            before = paths.master_settings.read_bytes()
            snapshot = paths.backups / 'synthetic-wrong'
            (snapshot / 'Volume').mkdir(parents=True)
            (snapshot / 'Volume/settings_master.json').write_text('{}', encoding='utf-8')
            with patch.object(service.backup, 'create_critical_snapshot', return_value=snapshot), patch.object(service.backup, 'restore_named_files') as restore:
                with self.assertRaisesRegex(SettingsTaskError, '备份中的主档'):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            restore.assert_not_called()
            self.assertEqual(before, paths.master_settings.read_bytes())

    def test_atomic_write_failure_restores_only_master_and_reports_recovery(self):
        with master_fixture() as (paths, service):
            before = paths.master_settings.read_bytes()
            active = paths.active_settings.read_bytes(), paths.active_settings.stat().st_mtime_ns
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            with patch.object(module, 'write_json_atomic', side_effect=OSError('synthetic replace failure')), patch.object(service.backup, 'restore_named_files', wraps=service.backup.restore_named_files) as restore:
                with self.assertRaisesRegex(SettingsTaskError, '已恢复写入前内容'):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            self.assertEqual(restore.call_args.args[1], ('settings_master.json',))
            self.assertEqual(before, paths.master_settings.read_bytes())
            self.assertEqual(active, (paths.active_settings.read_bytes(), paths.active_settings.stat().st_mtime_ns))

    def test_postwrite_verification_failure_restores_original_bytes(self):
        with master_fixture() as (paths, service):
            before = paths.master_settings.read_bytes()
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            original_verify = module._verify_earliest_document
            def reject_after_write(old, expected, actual, changed):
                if actual is not expected:
                    raise SettingsTaskError('synthetic reread mismatch')
                original_verify(old, expected, actual, changed)
            with patch.object(module, '_verify_earliest_document', side_effect=reject_after_write):
                with self.assertRaisesRegex(SettingsTaskError, '已恢复写入前内容'):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)
            self.assertEqual(before, paths.master_settings.read_bytes())

    def test_restore_failure_is_reported_with_backup_and_never_success(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            original_verify = module._verify_earliest_document
            def reject_after_write(old, expected, actual, changed):
                if actual is not expected:
                    raise SettingsTaskError('synthetic reread mismatch')
                original_verify(old, expected, actual, changed)
            with patch.object(module, '_verify_earliest_document', side_effect=reject_after_write), patch.object(service.backup, 'restore_named_files', side_effect=OSError('synthetic restore failure')):
                with self.assertRaisesRegex(SettingsTaskError, '恢复失败.*synthetic restore failure.*备份'):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash)

    def test_cancel_before_write_and_critical_completion_use_existing_context(self):
        with master_fixture() as (paths, service):
            p = service.preview_master_earliest('A1', EarliestRule.from_text('7'))
            context = OperationContext()
            context.request_cancel()
            with patch.object(service.backup, 'create_critical_snapshot') as backup:
                with self.assertRaises(TaskCancelled):
                    service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash, context=context)
            backup.assert_not_called()
            context = OperationContext()
            original_write = module.write_json_atomic
            def write(path, value):
                self.assertTrue(context.critical_to_completion)
                self.assertFalse(context.request_cancel())
                original_write(path, value)
            with patch.object(module, 'write_json_atomic', side_effect=write):
                service.persist_master_earliest('A1', EarliestRule.from_text('7'), expected_master_hash=p.master_content_hash, context=context)
            self.assertEqual(read_json(paths.master_settings)['accounts_urls'][0]['earliest'], 7)

    def test_invalid_expression_and_empty_or_invalid_master_do_not_create_backup(self):
        with master_fixture() as (paths, service):
            for expression in ('A0', 'A97', 'not-a-range'):
                with self.assertRaises(ValueError):
                    service.preview_master_earliest(expression, EarliestRule.from_text('7'))
            paths.master_settings.write_text('{invalid', encoding='utf-8')
            with self.assertRaises(SettingsTaskError):
                service.master_account_count()
            self.assertFalse((paths.backups / 'BeforeChange').exists())
        with master_fixture(0) as (paths, service):
            self.assertEqual(service.master_account_count(), 0)
            with self.assertRaises(ValueError):
                service.preview_master_earliest('A1', EarliestRule.from_text('7'))
