from __future__ import annotations
from pathlib import Path
from types import SimpleNamespace
import tempfile,unittest
from unittest.mock import Mock,patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from douk_manager.background import TaskFailure
from douk_manager.integrations.screenshots import ScreenshotService
from douk_manager.vendor import screenshot_organizer as organizer
from douk_manager.startup import StartupState
from douk_manager.ui.pages.post_presentation import archive_counts
import test_search_navigation_contract as fixture
from test_post_presentation import preview,summary
from douk_manager.integrations.indexer import IndexResult


class PostArchiveServiceProjectionTests(unittest.TestCase):
    def test_preview_change_does_not_bind_or_overwrite_existing_target(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);shots=root/'shots';accounts=root/'accounts';shots.mkdir();accounts.mkdir()
            for n in (1,2):(accounts/f'UID{n}_A{n}合成').mkdir()
            (shots/'A1.jpg').write_bytes(b'one');service=ScreenshotService()
            self.assertEqual(service.preview(shots,accounts).movable,1)
            (shots/'A2.jpg').write_bytes(b'two');result=service.execute(shots,accounts)
            self.assertEqual(archive_counts(result),(2,0));self.assertEqual(result.preview.movable,2)
            (shots/'A1.jpg').write_bytes(b'new source')
            old=(accounts/'UID1_A1合成/A1.jpg').read_bytes();result=service.execute(shots,accounts)
            self.assertEqual(archive_counts(result),(0,0));self.assertEqual(result.preview.already_existing,1)
            self.assertEqual((shots/'A1.jpg').read_bytes(),b'new source');self.assertEqual((accounts/'UID1_A1合成/A1.jpg').read_bytes(),old)

    def test_actual_source_unlink_failure_retains_both_and_projects_warning(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);shots=root/'shots';target=root/'accounts/UID1_A1合成';shots.mkdir();target.mkdir(parents=True)
            source=shots/'A1.jpg';source.write_bytes(b'synthetic image');original=Path.unlink
            def unlink(path,*args,**kwargs):
                if path==source:raise PermissionError('synthetic occupied source')
                return original(path,*args,**kwargs)
            with patch.object(Path,'unlink',unlink):result=ScreenshotService().execute(shots,target.parent)
            self.assertEqual(result.moved,1);self.assertEqual(archive_counts(result),(0,1))
            self.assertEqual(source.read_bytes(),(target/'A1.jpg').read_bytes())

    def test_two_internal_scans_stop_before_move_when_source_set_changes(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);shots=root/'shots';target=root/'accounts/UID1_A1合成';shots.mkdir();target.mkdir(parents=True)
            (shots/'A1.jpg').write_bytes(b'one');original=organizer.scan_all;calls=[]
            def scan(*args):
                calls.append(True)
                if len(calls)==2:(shots/'A2.jpg').write_bytes(b'two')
                return original(*args)
            with patch.object(organizer,'scan_all',side_effect=scan),patch.object(organizer,'safe_move')as move:
                with self.assertRaisesRegex(organizer.OrganizerError,'本次没有移动图片'):ScreenshotService().execute(shots,target.parent)
            move.assert_not_called();self.assertTrue((shots/'A1.jpg').exists());self.assertEqual(list(target.iterdir()),[])


class PostPageIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance()or QApplication([])
    def setUp(self):
        fixture.SearchNavigationContractTests.setUp(self);self.addCleanup(fixture.SearchNavigationContractTests.tearDown,self)
        self.w=self.window
        for timer in self.w.findChildren(QTimer):timer.stop()
        self.w.resize(2560,1400);self.w.navigate_to_page_label('截图与索引');self.app.processEvents()
        self.p=self.w._post_page_presenter
    def capture(self,kind):
        entry={'preview':self.w._preview_screenshots,'archive':self.w._organize_screenshots,'index_refresh':self.w._refresh_index,'index_cleanup':self.w._cleanup_index,'selftest':self.w._cleanup_index_self_test}[kind]
        with patch.object(self.w,'_submit_background',return_value='synthetic-'+kind)as submit:entry()
        return submit.call_args

    def test_five_original_entries_preserve_task_contracts_and_service_context_once(self):
        expected={'preview':('screenshot_preview',{'screenshots','video_tree'},'screenshot_preview','screenshot_preview'),
                  'archive':('screenshot_archive',{'screenshots','video_tree'},'screenshot_archive','organize_screenshots'),
                  'index_refresh':('index_refresh',{'video_tree','index'},'index_operation','refresh_index'),
                  'index_cleanup':('index_cleanup',{'video_tree','index'},'index_operation','cleanup_index'),
                  'selftest':('index_cleanup_self_test',{'index'},'index_operation','cleanup_index_self_test')}
        for kind,(task_type,resources,key,method)in expected.items():
            with self.subTest(kind=kind):
                args=self.capture(kind);spec,action=args.args
                self.assertEqual(spec.task_type,task_type);self.assertEqual(spec.resource_keys,frozenset(resources));self.assertEqual(spec.deduplicate_key,key)
                self.assertTrue(spec.cancellable);self.assertTrue(spec.dynamic_cancellation)
                context=object()
                with patch.object(self.w.controller,method,return_value='result')as service:self.assertEqual(action(context),'result')
                service.assert_called_once_with(context=context)
                self.assertEqual(self.p.state.view(self.p.state.area_for(kind))['badge'],'进行中')

    def test_actual_success_callback_updates_cards_and_preserves_both_categories(self):
        from douk_manager.integrations.screenshots import ScreenshotResult
        args=self.capture('preview');args.kwargs['on_success'](preview(1));args.kwargs['on_removed']()
        result=ScreenshotResult(2,('已归档：A1.jpg -> 合成','已复制但源图删除失败，两处均保留：A2.jpg（占用）'),preview())
        args=self.capture('archive');args.kwargs['on_success'](result);args.kwargs['on_removed']();self.app.processEvents()
        self.assertEqual(self.p.tiles[0][1].text(),'1 张');self.assertEqual(self.p.tiles[1][1].text(),'1 张')
        self.assertIn('两处均保留',self.p.archive_fold.output.toPlainText())

    def test_failure_cancellation_and_refusal_do_not_invent_success(self):
        args=self.capture('archive');args.kwargs['on_failure'](TaskFailure('OrganizerError','中途停止',''));self.app.processEvents()
        self.assertEqual(self.p.tiles[0][1].text(),'待核对')
        args=self.capture('archive');args.kwargs['on_cancelled']('已取消');self.assertEqual(self.p.state.archive.phase,'cancelled')
        with patch.object(self.w,'_submit_background',return_value=None):self.w._refresh_index()
        self.assertEqual(self.p.state.index.phase,'refused');self.assertIsNone(self.p.state.index.summary)

    def test_index_modes_and_selftest_result_stay_separate(self):
        args=self.capture('index_cleanup');args.kwargs['on_success'](IndexResult(0,'独立清理完整输出',summary('ManualCleanup')))
        self.assertTrue(all(label.text()=='未执行'for _,label in self.p.index_metrics))
        args=self.capture('selftest');args.kwargs['on_success'](IndexResult(0,'隔离自检原输出'))
        self.assertEqual(self.p.index_fold.output.toPlainText(),'独立清理完整输出')
        self.assertEqual(self.p.test_fold.output.toPlainText(),'隔离自检原输出')

    def test_late_old_path_and_closing_callbacks_are_ignored(self):
        args=self.capture('preview');old=self.w.controller.paths
        self.w.controller.paths=SimpleNamespace(screenshot_inbox=self.root/'new-shots',video_root=old.video_root,index_root=old.index_root)
        self.addCleanup(setattr,self.w.controller,'paths',old)
        args.kwargs['on_success'](preview());self.assertIsNone(self.p.state.before)
        self.w.controller.paths=old;args=self.capture('preview');self.w.controller.startup_state=StartupState.CLOSING
        args.kwargs['on_success'](preview());self.assertIsNone(self.p.state.before)

    def test_readonly_preview_is_not_admitted_and_gates_remain_original(self):
        self.w.controller.startup_state=StartupState.DEGRADED_READ_ONLY;self.w._apply_action_gate()
        self.assertTrue(all(not b.isEnabled()for b in (self.p.preview,self.p.archive,self.p.refresh,self.p.cleanup,self.p.test)))
        with patch.object(self.w,'_submit_background')as submit:self.w._preview_screenshots()
        submit.assert_not_called()

    def test_log_search_reveals_existing_output_without_business_execution(self):
        source=next(s for s in fixture.log_sources(self.paths)if s.id=='refresh')
        entry=next(m for m in fixture.SearchIndex(self.paths).search(source.title).log_matches if m.payload.source_id=='refresh')
        self.w._search_log_preference.set_checked(False)
        with patch.object(self.w.controller,'refresh_index')as refresh,patch.object(self.w.controller,'cleanup_index')as cleanup,patch.object(self.w,'_point_to_widget')as point:
            self.w._locate_log_from_command(entry)
        refresh.assert_not_called();cleanup.assert_not_called();self.assertTrue(self.p.index_fold.toggle.isChecked());point.assert_called_once_with(self.p.index_fold.output)
