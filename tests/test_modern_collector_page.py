from __future__ import annotations
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFrame, QLabel
from shiboken6 import delete, isValid

from douk_manager.collector_receipts import ReceiptLog, ReceiptPublisher
from douk_manager.startup import StartupState
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_search_navigation_contract as fixture


class ModernCollectorPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        fixture.SearchNavigationContractTests.setUp(self)
        self.addCleanup(fixture.SearchNavigationContractTests.tearDown,self)
        self.w=self.window
        for timer in self.w.findChildren(QTimer):timer.stop()
        self.w.resize(2560,1400);self.w.navigate_to_page_label('账号采集');self.app.processEvents()
        self.wrapper=self.w.modern_feature_pages[self.w._PAGE_SLUGS['账号采集']]
        self.assertIsNone(self.wrapper.layout_reflow_error)
        self.p=self.w._collector_page_presenter

    def bind_log(self,session='d'*32):
        service=self.w.controller.collector
        path=service.paths.collector_logs/f'Collector_SYNTHETIC_{session}.log'
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'')
        service._receipt_log=ReceiptLog(path,session,root=service.paths.collector_logs)
        service.receipt_start_state='running'
        service.process=SimpleNamespace(poll=Mock(return_value=None))
        self.addCleanup(setattr,service,'process',None)
        self.p.sync()
        return session,path

    def write(self,session,path,*,shot=None):
        with path.open('a',encoding='utf-8') as out:
            pub=ReceiptPublisher(session,out.write);request=pub.begin('/add',{})
            pub.complete(request,dict(ok=True,code='ADDED',data=dict(number=1,url='https://example.test/user/1',json_index=0,json_position='accounts_urls[0]',excel_row=2)))
            if shot:
                request=pub.begin('/account-screenshot',dict(number_text='A1',expected_url='https://example.test/user/1'))
                pub.complete(request,dict(ok=False,code='SCREENSHOT_SAVE_DENIED',stage='screenshot'))
        self.p._read_timer.stop();self.p._read_receipts();self.app.processEvents()

    def test_three_cards_keep_six_controls_in_original_page(self):
        page=self.wrapper.legacy_page
        cards=[item for item in page.findChildren(QFrame) if item.property('collectorCard')]
        self.assertEqual(len(cards),3)
        self.assertIs(self.p.start,self.w.collector_start_button)
        self.assertIs(self.p.stop,self.w.collector_stop_button)
        self.assertIs(self.p.migrate,self.w.collector_migrate_button)
        self.assertIs(self.p.output,self.w.collector_output)
        self.assertIs(self.p.paths,self.w.collector_path_label)
        for item in (self.p.start,self.p.stop,self.p.migrate,self.p.export,self.p.open_data,self.p.open_inbox,self.p.output):
            self.assertTrue(page.isAncestorOf(item))
        self.assertTrue(all(card.property('legacyGeometryPolished') for card in cards))

    def test_layout_matches_two_top_cards_and_full_width_receipt(self):
        self.app.processEvents()
        service,script,receipt=self.p.service_card,self.p.script_card,self.p.receipt_card
        self.assertEqual(service.mapTo(self.wrapper.legacy_page,service.rect().topLeft()).y(),script.mapTo(self.wrapper.legacy_page,script.rect().topLeft()).y())
        self.assertGreater(receipt.mapTo(self.wrapper.legacy_page,receipt.rect().topLeft()).y(),service.mapTo(self.wrapper.legacy_page,service.rect().bottomLeft()).y())
        self.assertGreater(receipt.width(),service.width()+script.width())
        self.assertTrue(self.p.empty.isVisible());self.assertFalse(self.p.receipt_content.isVisible())
        self.assertFalse(self.p.output.isVisible())

    def test_service_output_preserves_long_text_and_internal_scroll(self):
        text='\n'.join(f'合成原反馈 {i}' for i in range(180))
        self.w.collector_output.setPlainText(text)
        self.p.output_fold.toggle.setChecked(True);self.app.processEvents()
        self.assertEqual(self.w.collector_output.toPlainText(),text)
        self.assertLessEqual(self.p.output.height(),216)
        self.assertGreater(self.p.output.verticalScrollBar().maximum(),0)
        self.p.output_fold.toggle.setChecked(False)
        self.assertEqual(self.w.collector_output.toPlainText(),text)

    def test_light_dark_fonts_and_density_remain_reviewed_sizes(self):
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode);self.app.processEvents()
            self.assertEqual(self.p.health.font().pixelSize(),12)
            self.assertEqual(self.p.service_title.font().pixelSize(),18)
            self.assertEqual(self.p.start.height(),40)
        self.w.resize(1279,1000);self.app.processEvents()
        self.assertLess(self.w.width(),1280)
        self.assertEqual(self.p.start.height(),32)
        self.assertEqual(self.p.check.height(),32)

    def test_read_only_gates_and_explicit_foreign_endpoint(self):
        self.w.controller.startup_state=StartupState.DEGRADED_READ_ONLY
        self.w._apply_action_gate()
        self.assertFalse(self.p.start.isEnabled());self.assertFalse(self.p.migrate.isEnabled())
        self.assertTrue(self.p.check.isEnabled())
        self.w.controller.startup_state=StartupState.READY
        self.w._apply_action_gate()
        self.p.check_finished(dict(owned=False,responding=True,checked_at='2026-10-25T04:00:00+00:00'))
        self.assertFalse(self.p.start.isEnabled());self.assertFalse(self.p.stop.isEnabled())
        self.assertFalse(self.p.migrate.isEnabled())
        self.assertIn('当前无受管进程',self.p.service_title.text())

    def test_check_is_async_and_normal_sync_does_not_probe_network(self):
        with patch.object(self.w.controller.collector,'health') as health:
            self.p.sync();self.w._sync_modern_status();self.p.sync()
            health.assert_not_called()
        with patch.object(self.w,'_submit_background') as submit:
            self.p.check.click()
        self.assertEqual(submit.call_count,1)
        spec=submit.call_args.args[0]
        self.assertEqual(spec.task_type,'collector_service_check')
        self.assertEqual(spec.resource_keys,frozenset({'collector_process'}))
        self.assertIs(submit.call_args.kwargs['on_success'].__self__,self.p)

    def test_owned_log_updates_real_widgets_without_business_actions(self):
        session,path=self.bind_log()
        self.assertIn(str(path),self.p._watcher.files())
        with patch.object(self.w.controller,'start_collector') as start,patch.object(self.w.controller,'migrate_collector') as migrate:
            self.write(session,path,shot='failed')
        start.assert_not_called();migrate.assert_not_called()
        self.assertFalse(self.p.empty.isVisible())
        self.assertEqual(self.p.receipt_title.text(),'双文件写入及复读通过')
        self.assertEqual(self.p.tiles[2][2].text(),'本次截图未保存')
        self.assertEqual(self.p.tiles[0][1].property('collectorTone'),'success')
        self.assertEqual(self.p.tiles[2][1].property('collectorTone'),'warning')
        self.assertTrue(self.p.receipt_notice.isVisible())
        self.p.receipt_fold.toggle.setChecked(True);self.app.processEvents()
        self.assertIn('accounts_urls[0]',self.p.positions.text())

    def test_new_binding_clears_old_success_and_close_stops_observer(self):
        session,path=self.bind_log();self.write(session,path)
        self.assertFalse(self.p.empty.isVisible())
        self.bind_log('e'*32)
        self.assertTrue(self.p.empty.isVisible())
        self.w.controller.startup_state=StartupState.CLOSING;self.w._apply_action_gate()
        self.assertEqual(self.p._watcher.files(),[])
        self.assertFalse(self.p._read_timer.isActive())

    def test_destroyed_presenter_ignores_late_notifications(self):
        self.bind_log();presenter=self.p;delete(presenter)
        self.assertFalse(isValid(presenter))
        presenter._schedule_read();presenter._schedule_sync();presenter._read_receipts()
        presenter.check_finished(dict(responding=True));presenter.sync()
        presenter.render_receipt(dict(latest=None,problem=''))
        self.w._sync_collector_page()

    def test_original_start_and_log_entries_dispatch_once(self):
        self.assertTrue(self.p.start.isEnabled())
        with patch.object(self.w,'_submit_background') as submit:
            self.p.start.click()
        self.assertEqual(submit.call_count,1)
        self.assertEqual(submit.call_args.args[0].task_type,'collector_start')
        self.assertEqual(submit.call_args.kwargs['buttons'],(self.w.collector_start_button,))
        with patch.object(self.w,'_open_path') as open_path:
            self.p.log.click()
        open_path.assert_called_once_with(self.w.controller.paths.collector_logs)

    def test_canvas_follows_viewport_without_expanding_the_outer_shell(self):
        for width in (1680,1920,2560):
            self.w.resize(width,900);self.app.processEvents()
            self.assertEqual(self.wrapper.scroll.widget().width(),self.wrapper.scroll.viewport().width())
            self.assertEqual(self.wrapper.page_header.width(),self.wrapper.width())
            self.assertEqual(self.p.page.minimumWidth(),0)
