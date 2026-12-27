import itertools
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from douk_manager.controller import ManagerController
from douk_manager.integrations.screenshots import ScreenshotPreview, ScreenshotResult
from douk_manager.operation import OperationContext, TaskCancelled


def fake_controller(screenshot="queue", index="queue", cleanup=True):
    owner = object.__new__(ManagerController)
    owner.config = SimpleNamespace(screenshot_post_mode=screenshot, index_post_mode=index, cleanup_after_index=cleanup)
    owner._download_lifecycle_active = True
    owner.require_operational_ready = Mock()
    calls = []
    result = ScreenshotResult(
        3, tuple(f"已归档：A{n}.png" for n in (1, 2, 3)), ScreenshotPreview(3, 3, 3, 0, 0, 0)
    )
    def screenshots(**kwargs): calls.append('screenshots');return result
    def indexer(**kwargs): calls.append('index');return SimpleNamespace(display_summary=lambda label: label + '：合成结果')
    def cleaner(**kwargs): calls.append('cleanup');return SimpleNamespace(display_summary=lambda label: label + '：合成结果')
    owner._organize_screenshots = Mock(side_effect=screenshots)
    owner._refresh_index = Mock(side_effect=indexer)
    owner._cleanup_index = Mock(side_effect=cleaner)
    return owner, calls


class QueuePostProgressTests(unittest.TestCase):
    def test_notifications_follow_real_calls_and_preserve_return(self):
        for screenshot,index,cleanup,timing in itertools.product(('none','batch','queue'),('none','batch','queue'),(False,True),('batch','queue')):
            owner,calls=fake_controller(screenshot,index,cleanup)
            events=[];context=OperationContext(progress_callback=events.append,progress_interval_seconds=10000)
            result=owner.run_post_actions(timing,context=context)
            expected=(['screenshots'] if screenshot==timing else [])+(['index'] if index==timing else [])+(['cleanup'] if index==timing and cleanup else [])
            self.assertEqual(calls,expected)
            self.assertEqual([e.phase for e in events],[f'queue_post:{stage}:{status}' for stage in expected for status in ('running','completed')])
            self.assertEqual(len(result),len(expected))
            self.assertTrue(all(e.current is None and e.total is None for e in events))
            synchronous,_=fake_controller(screenshot,index,cleanup)
            self.assertEqual(result,synchronous.run_post_actions(timing))

    def test_exception_does_not_emit_completion_or_start_next_step(self):
        owner,calls=fake_controller();owner._refresh_index.side_effect=ValueError('synthetic failure')
        events=[];context=OperationContext(progress_callback=events.append)
        with self.assertRaisesRegex(ValueError,'synthetic failure'):owner.run_post_actions('queue',context=context)
        self.assertEqual([e.phase for e in events],['queue_post:screenshots:running','queue_post:screenshots:completed','queue_post:index:running'])
        owner._cleanup_index.assert_not_called()

    def test_original_cancel_boundary_prevents_following_calls(self):
        owner,_=fake_controller();events=[];context=OperationContext(progress_callback=events.append)
        archive = owner._organize_screenshots.side_effect
        def cancel_after_archive(**kwargs):
            result = archive(**kwargs)
            context.request_cancel()
            return result
        owner._organize_screenshots.side_effect = cancel_after_archive
        with self.assertRaises(TaskCancelled):owner.run_post_actions('queue',context=context)
        owner._refresh_index.assert_not_called();owner._cleanup_index.assert_not_called()

    def test_cancel_before_entry_and_invalid_timing_preserve_rejection(self):
        owner,_=fake_controller();context=OperationContext();context.request_cancel()
        with self.assertRaises(TaskCancelled):owner.run_post_actions('queue',context=context)
        owner.require_operational_ready.assert_not_called()
        with self.assertRaisesRegex(Exception,'时机无效'):owner.run_post_actions('invalid')
