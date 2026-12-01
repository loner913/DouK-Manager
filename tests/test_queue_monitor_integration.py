from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
from douk_manager.background import BackgroundTaskCoordinator, TaskSpec, TaskState
from douk_manager.gui import MainWindow
from douk_manager.queue_monitor import QueueMonitorState
from douk_manager.operation import OperationProgress
from douk_manager.startup import StartupState
import test_modern_feature_reflow as reflow_tests
import test_phase2_background_operations as phase2_tests
from test_queue_post_action_progress import fake_controller


class QueueMonitorIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_real_coordinator_delivers_stage_events_to_guarded_consumer(self):
        window,run=phase2_tests.DownloadPostActionsCoordinatorCorrectionTests._post_window(screenshot_mode='queue',index_mode='queue',cleanup=True)
        window._queue_monitor_state=QueueMonitorState()
        window._queue_monitor_state.configure('queue','queue',True)
        window._queue_monitor_state.start(window._download_lifecycle_identity)
        MainWindow._run_post_actions_background(window,'queue',None)
        binding=next(iter(window._download_post_bindings.values()))
        consumer=window._submit_background.call_args.kwargs['on_progress']
        controller,_=fake_controller()
        coordinator=BackgroundTaskCoordinator()
        observed=[]
        def progress(task_id,generation,event):
            consumer(event);observed.append(event.phase)
        coordinator.task_progress.connect(progress)
        task=coordinator.start(TaskSpec('synthetic-post','合成后处理',dynamic_cancellation=True),1,
                               lambda context:controller.run_post_actions('queue',context=context))
        deadline=time.monotonic()+4
        while coordinator.has_active_tasks() and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.005)
        self.assertFalse(coordinator.has_active_tasks())
        self.assertEqual(len(observed),6)
        self.assertEqual(set(window._queue_monitor_state.states.values()),{'completed'})
        MainWindow._settle_download_post_action(window,binding,TaskState.SUCCEEDED,[])
        before=dict(window._queue_monitor_state.states)
        consumer(OperationProgress('queue_post:index:running','迟到事件'))
        self.assertEqual(window._queue_monitor_state.states,before)

    def test_log_view_pauses_scroll_without_dropping_lines_and_copy_is_user_action(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                view=window.queue_monitor_widget
                for i in range(80):window.queue_output.append(f'合成日志 {i}')
                self.app.processEvents()
                window.queue_output.verticalScrollBar().setValue(0)
                view.toggle_scroll()
                for i in range(80,90):window.queue_output.append(f'合成日志 {i}')
                self.app.processEvents()
                self.assertEqual(window.queue_output.verticalScrollBar().value(),0)
                self.assertIn('合成日志 89',window.queue_output.toPlainText())
                clipboard=Mock()
                with patch.object(QApplication,'clipboard',return_value=clipboard):
                    clipboard.setText.assert_not_called();view.copy_log.click()
                    clipboard.setText.assert_called_once_with(window.queue_output.toPlainText())
                view.toggle_scroll();self.assertFalse(view._paused)
            finally:helper._dispose_window(window)

    def test_actual_failed_post_callback_keeps_previous_flow_steps_completed(self):
        window,run=phase2_tests.DownloadPostActionsCoordinatorCorrectionTests._post_window(screenshot_mode='queue',index_mode='queue',cleanup=True)
        window._queue_monitor_state=QueueMonitorState()
        window._queue_monitor_state.configure('queue','queue',True)
        window._queue_monitor_state.start(window._download_lifecycle_identity)
        MainWindow._run_post_actions_background(window,'queue',None)
        binding=next(iter(window._download_post_bindings.values()))
        consumer=window._submit_background.call_args.kwargs['on_progress']
        consumer(OperationProgress('queue_post:screenshots:completed','完成'))
        consumer(OperationProgress('queue_post:index:running','开始'))
        MainWindow._queue_post_settled(window,binding,TaskState.FAILED)
        window.queue_active=False
        window.queue_current=None
        window.queue_monitor_widget=SimpleNamespace(render=Mock())
        window._queue_monitor_finished_reason='后续动作失败'
        window.queue_pause_console=SimpleNamespace(isChecked=lambda:True)
        MainWindow._queue_monitor_refresh(window)
        self.assertEqual(window.queue_monitor_widget.render.call_args.kwargs['phase'],3)
        self.assertEqual(window._queue_monitor_state.states['screenshots'],'completed')
        self.assertEqual(window._queue_monitor_state.states['index'],'failed')
        self.assertEqual(window._queue_monitor_state.states['cleanup'],'not_run')

    def test_waiting_and_paused_queue_do_not_claim_a_download_is_running(self):
        window,run=phase2_tests.DownloadPostActionsCoordinatorCorrectionTests._post_window()
        window._queue_monitor_state=QueueMonitorState()
        window._queue_monitor_state.configure('batch','queue',True)
        window._queue_monitor_state.start(window._download_lifecycle_identity)
        window.queue_monitor_widget=SimpleNamespace(render=Mock())
        window.queue_pause_console=SimpleNamespace(isChecked=lambda:True)
        window.queue_active=True;window.queue_current=None
        window.queue_pending=['next.json'];window._queue_monitor_total=2
        for paused in (False,True):
            with self.subTest(paused=paused):
                window.queue_paused=paused
                MainWindow._queue_monitor_refresh(window)
                projection=window.queue_monitor_widget.render.call_args.kwargs
                self.assertEqual(projection['phase'],-1)
                self.assertEqual(projection['status'],'队列已暂停' if paused else '等待下一模板')
                self.assertNotIn('继续运行',projection['description'])
                self.assertNotEqual(projection['status'],'下载中')
        window.queue_current=run;window.queue_paused=True
        MainWindow._queue_monitor_refresh(window)
        projection=window.queue_monitor_widget.render.call_args.kwargs
        self.assertEqual(projection['phase'],0)
        self.assertIn('当前步骤继续运行',projection['description'])
