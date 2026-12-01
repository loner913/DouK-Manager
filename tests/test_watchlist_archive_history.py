import copy
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from douk_manager.controller import ManagerController
from douk_manager.core import watchlist as watchlist_module
from douk_manager.core.watchlist import WatchlistError, WatchlistService
import test_watchlist as watchlist_fixture


class WatchlistArchiveHistoryTests(unittest.TestCase):
    _service = watchlist_fixture.WatchlistTests._service
    _payload = staticmethod(watchlist_fixture.WatchlistTests._payload)

    def create(self, directory):
        paths, service = self._service(directory)
        payload = self._payload(); payload['note'] = '原观察备注 O'
        service.observe(payload)
        return paths, service

    def test_archive_restore_edit_rearchive_blank_preserve_every_old_event_on_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            paths, service = self.create(directory)
            control = paths.watchlist_control.read_bytes()
            watermark = paths.watchlist_w_watermark.read_bytes()
            def archive(note):
                return service.archive(1, expected_revision=service.snapshot().revision, archive_note=note).records[0]
            def restore():
                return service.restore(1, expected_revision=service.snapshot().revision, next_review_at='2099-01-01T00:00:00Z').records[0]
            first = archive('归档说明 A')
            self.assertEqual(first['note'], '原观察备注 O')
            first_history = copy.deepcopy(first['review_history'])
            restored = restore()
            self.assertEqual(restored['review_history'][:-1], first_history)
            self.assertEqual(restored['review_history'][-1]['action'], 'restore')
            self.assertEqual(restored['review_history'][-1]['note'], '原观察备注 O')
            self.assertEqual(restored['note'], '原观察备注 O')
            service.record_review(1, expected_revision=service.snapshot().revision, reasons=['few_works'], note='观察备注 O2', next_review_at='2099-02-01T00:00:00Z')
            before_second = copy.deepcopy(service.snapshot().records[0]['review_history'])
            second = archive('归档说明 B')
            self.assertEqual(second['review_history'][:-1], before_second)
            restore(); before_blank = copy.deepcopy(service.snapshot().records[0]['review_history'])
            blank = archive('')
            self.assertEqual(blank['review_history'][:-1], before_blank)
            self.assertEqual(blank['note'], '观察备注 O2')
            events = [event for event in blank['review_history'] if event['action'] == 'archive']
            self.assertEqual([event['note'] for event in events], ['归档说明 A', '归档说明 B', ''])
            self.assertEqual(events[0], first_history[0])
            # A new service reads only durable files; this is storage reload evidence, not foreground restart D.
            reloaded = WatchlistService(paths).snapshot()
            self.assertEqual(reloaded, service.snapshot())
            self.assertEqual(reloaded.records[0]['review_history'], blank['review_history'])
            self.assertEqual(paths.watchlist_control.read_bytes(), control)
            self.assertEqual(paths.watchlist_w_watermark.read_bytes(), watermark)

    def test_omitted_parameter_retains_legacy_history_and_restore_never_rewrites_it(self):
        with tempfile.TemporaryDirectory() as directory:
            paths, service = self.create(directory)
            legacy = service.archive(1, expected_revision=1).records[0]
            old_event = copy.deepcopy(legacy['review_history'][0])
            self.assertEqual(old_event['note'], '原观察备注 O')
            restored = service.restore(1, expected_revision=2, next_review_at='2099-01-01T00:00:00Z')
            self.assertEqual(restored.records[0]['review_history'][0], old_event)
            new = service.archive(1, expected_revision=3, archive_note='新的说明').records[0]
            self.assertEqual(new['review_history'][0], old_event)
            self.assertEqual(new['review_history'][-1]['note'], '新的说明')
            self.assertEqual(WatchlistService(paths).snapshot().records[0]['review_history'][0], old_event)

    def test_explicit_empty_and_whitespace_never_copy_original_observation_note(self):
        for note in ('', ' \n\t '):
            with self.subTest(note=note), tempfile.TemporaryDirectory() as directory:
                _, service = self.create(directory)
                record = service.archive(1, expected_revision=1, archive_note=note).records[0]
                self.assertEqual(record['note'], '原观察备注 O')
                self.assertEqual(record['review_history'][-1]['note'], '')

    def test_invalid_note_or_stale_revision_cannot_append_or_write(self):
        with tempfile.TemporaryDirectory() as directory:
            paths, service = self.create(directory)
            targets = (paths.watchlist, paths.watchlist_control, paths.watchlist_w_watermark)
            before = [path.read_bytes() for path in targets]
            for note in ('x' * 4001, 'bad\x00note', object()):
                with self.subTest(note_type=type(note).__name__), self.assertRaises(WatchlistError):
                    service.archive(1, expected_revision=1, archive_note=note)
                self.assertEqual([path.read_bytes() for path in targets], before)
            with self.assertRaises(WatchlistError):
                service.archive(1, expected_revision=0, archive_note='不得追加')
            self.assertEqual([path.read_bytes() for path in targets], before)

    def test_write_failure_leaves_durable_record_and_history_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            paths, service = self.create(directory)
            before = paths.watchlist.read_bytes()
            with patch.object(watchlist_module, 'write_json_atomic', side_effect=PermissionError('synthetic denied')):
                with self.assertRaises(PermissionError):
                    service.archive(1, expected_revision=1, archive_note='不能遗留的说明')
            self.assertEqual(paths.watchlist.read_bytes(), before)
            record = WatchlistService(paths).snapshot().records[0]
            self.assertEqual(record['state'], 'watching')
            self.assertEqual(record['note'], '原观察备注 O')
            self.assertEqual(record['review_history'], [])

    def test_full_unicode_note_at_existing_limit_is_kept_without_new_schema_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            _, service = self.create(directory)
            before_keys = set(service.snapshot().records[0])
            note = '汉' * 4000
            record = service.archive(1, expected_revision=1, archive_note=note).records[0]
            self.assertEqual(set(record), before_keys)
            event = record['review_history'][-1]
            self.assertEqual(set(event), {'reviewed_at', 'action', 'reasons', 'note', 'next_review_at'})
            self.assertEqual(event['note'], note)
            self.assertEqual(record['note'], '原观察备注 O')

    def test_controller_forwards_explicit_note_after_original_gates(self):
        owner = NS(_require_operational_ready_with_context=Mock(), require_safe_write=Mock(), watchlist=NS(archive=Mock(return_value='snapshot')))
        context = object()
        result = ManagerController.archive_watchlist(owner, 12, expected_revision=7, archive_note='A', context=context)
        self.assertEqual(result, 'snapshot')
        owner._require_operational_ready_with_context.assert_called_once_with('归档观察账号', context=context)
        owner.require_safe_write.assert_called_once_with()
        owner.watchlist.archive.assert_called_once_with(12, expected_revision=7, archive_note='A')

    def test_controller_refusal_never_reaches_archive_or_note_write(self):
        for gate in ('_require_operational_ready_with_context', 'require_safe_write'):
            with self.subTest(gate=gate):
                owner = NS(_require_operational_ready_with_context=Mock(), require_safe_write=Mock(), watchlist=NS(archive=Mock()))
                getattr(owner, gate).side_effect = RuntimeError('synthetic blocked')
                with self.assertRaises(RuntimeError):
                    ManagerController.archive_watchlist(owner, 12, expected_revision=7, archive_note='不得写入')
                owner.watchlist.archive.assert_not_called()


if __name__ == '__main__': unittest.main()
