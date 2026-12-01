from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QPushButton

import douk_manager.gui as gui
from douk_manager.ui.pages import collector_page, post_page
from douk_manager.ui.shell import main_window
from tests.test_overview_local_integration import overview_window


class ActionOwner:
    def __init__(self):
        self.calls=[]
        self.opened=[]
        self.controller=SimpleNamespace(paths=SimpleNamespace(collector_data=Path('synthetic-old-data'),screenshot_inbox=Path('synthetic-old-inbox')))
    def _migrate_collector(self):self.calls.append('migrate')
    def _start_collector(self):self.calls.append('start')
    def _stop_collector(self):self.calls.append('stop')
    def _export_userscript(self):self.calls.append('export')
    def _open_path(self,path):self.opened.append(path)
    def _preview_screenshots(self):self.calls.append('preview')
    def _organize_screenshots(self):self.calls.append('archive')
    def _refresh_index(self):self.calls.append('refresh')
    def _cleanup_index(self):self.calls.append('cleanup')
    def _cleanup_index_self_test(self):self.calls.append('selftest')


class PageConstructionExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def _dispose(self,page):
        page.hide();page.deleteLater();self.app.processEvents()

    def test_collector_original_controls_and_shell_owner_survive_reflow(self):
        captured=[]
        names=('collector_path_label','collector_migrate_button','collector_start_button','collector_stop_button','collector_output')
        def construct(owner):
            page=collector_page.build_collector_page(owner)
            captured.append((owner,page,{n:getattr(owner,n) for n in names},tuple(page.findChildren(QPushButton))))
            return page
        with patch.object(gui,'build_collector_page',side_effect=construct), patch.object(main_window,'bind_collector_owner',wraps=collector_page.bind_collector_owner) as bind:
            with overview_window(populate=False) as window:
                for timer in window.findChildren(QTimer):timer.stop()
                window.navigate_to_page_label('账号采集');self.app.processEvents()
                self.assertEqual(len(captured),1)
                owner,page,controls,buttons=captured[0]
                wrapper=window.modern_feature_pages['account-collector']
                self.assertIs(owner,window);self.assertIs(wrapper.legacy_page,page)
                self.assertIsNone(wrapper.layout_reflow_error)
                self.assertIs(page._collector_owner(),window)
                self.assertEqual(bind.call_count,1)
                self.assertEqual(len(buttons),6)
                for name,control in controls.items():
                    self.assertIs(getattr(window,name),control)
                    self.assertTrue(page.isAncestorOf(control),name)
                for button in buttons:self.assertTrue(page.isAncestorOf(button))
                self.assertTrue(window.collector_output.isReadOnly())
                self.assertEqual(len({id(control) for control in controls.values()}),5)

    def test_collector_six_actions_dispatch_once_and_directory_paths_are_late_bound(self):
        owner=ActionOwner();page=gui.MainWindow._collector_tab(owner);self.addCleanup(self._dispose,page)
        buttons={button.text():button for button in page.findChildren(QPushButton)}
        labels=('迁移旧Excel/分类/截图','启动采集服务','停止采集服务','导出油猴脚本','打开采集数据目录','打开截图收件箱')
        self.assertEqual(set(buttons),set(labels))
        owner.controller.paths=SimpleNamespace(collector_data=Path('synthetic-current-data'),screenshot_inbox=Path('synthetic-current-inbox'))
        for label in labels:buttons[label].click()
        self.assertEqual(owner.calls,['migrate','start','stop','export'])
        self.assertEqual(owner.opened,[Path('synthetic-current-data'),Path('synthetic-current-inbox')])
        self.assertTrue(owner.collector_path_label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)

    def test_post_original_controls_and_single_owner_binding_survive_reflow(self):
        captured=[]
        names=('screenshot_path_label','video_path_label','index_path_label','screenshot_preview_button','screenshot_archive_button','refresh_index_button','cleanup_index_button','cleanup_test_button','post_output')
        def construct(owner):
            page=post_page.build_post_page(owner)
            captured.append((owner,page,{n:getattr(owner,n) for n in names},tuple(page.findChildren(QPushButton))))
            return page
        with patch.object(gui,'build_post_page',side_effect=construct), patch.object(post_page,'bind_post_owner',wraps=post_page.bind_post_owner) as bind:
            with overview_window(populate=False) as window:
                for timer in window.findChildren(QTimer):timer.stop()
                window.navigate_to_page_label('截图与索引');self.app.processEvents()
                self.assertEqual(len(captured),1)
                owner,page,controls,buttons=captured[0]
                wrapper=window.modern_feature_pages['screenshot-index']
                self.assertIs(owner,window);self.assertIs(wrapper.legacy_page,page)
                self.assertIsNone(wrapper.layout_reflow_error)
                self.assertIs(page._post_owner(),window);self.assertEqual(bind.call_count,1)
                self.assertEqual(len(buttons),5)
                for name,control in controls.items():
                    self.assertIs(getattr(window,name),control)
                    self.assertTrue(page.isAncestorOf(control),name)
                for button in buttons:self.assertTrue(page.isAncestorOf(button))
                self.assertTrue(window.post_output.isReadOnly())
                self.assertEqual(len({id(control) for control in controls.values()}),9)

    def test_post_five_original_action_connections_dispatch_once(self):
        owner=ActionOwner();page=gui.MainWindow._post_tab(owner);self.addCleanup(self._dispose,page)
        buttons={button.text():button for button in page.findChildren(QPushButton)}
        labels=('预览截图归档','立即安全归档截图','立即刷新索引','立即重新扫描并清理快捷方式','安全自检清理功能')
        self.assertEqual(set(buttons),set(labels))
        self.assertIs(page._post_owner(),owner)
        for label in labels:buttons[label].click()
        self.assertEqual(owner.calls,['preview','archive','refresh','cleanup','selftest'])
        self.assertEqual(owner.opened,[])
        for label in (owner.screenshot_path_label,owner.video_path_label,owner.index_path_label):
            self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)


if __name__=='__main__':unittest.main()
