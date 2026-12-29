from __future__ import annotations
from dataclasses import replace
import unittest
from unittest.mock import patch
from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import QApplication,QFrame
from shiboken6 import delete,isValid
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.pages.feature_reflow import reflow_feature_page
from douk_manager.integrations.indexer import IndexResult
import test_search_navigation_contract as fixture
from test_post_presentation import preview,summary


class PostPageLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance()or QApplication([])
    def setUp(self):
        fixture.SearchNavigationContractTests.setUp(self);self.addCleanup(fixture.SearchNavigationContractTests.tearDown,self)
        self.w=self.window
        for timer in self.w.findChildren(QTimer):timer.stop()
        self.w.resize(2560,1400);self.w.navigate_to_page_label('截图与索引');self.app.processEvents();self.app.processEvents()
        self.wrapper=self.w.modern_feature_pages['screenshot-index'];self.p=self.w._post_page_presenter

    def test_three_cards_original_controls_paths_and_no_output_fill(self):
        self.assertIsNone(self.wrapper.layout_reflow_error)
        cards=[x for x in self.wrapper.legacy_page.findChildren(QFrame)if x.property('postCard')]
        self.assertEqual(len(cards),3)
        self.assertEqual(self.p.path_labels,(self.w.screenshot_path_label,self.w.video_path_label,self.w.index_path_label))
        for control in (self.p.preview,self.p.archive,self.p.refresh,self.p.cleanup,self.p.test,self.w.post_output):self.assertTrue(self.wrapper.legacy_page.isAncestorOf(control))
        self.assertFalse(self.w.post_output.isVisible());self.assertFalse(self.p.comparison_content.isVisible());self.assertFalse(self.p.results.isVisible())

    def test_side_by_side_cards_and_full_width_selftest_match_design(self):
        origin=self.wrapper.legacy_page
        left=self.p.archive_card.mapTo(origin,self.p.archive_card.rect().topLeft());right=self.p.index_card.mapTo(origin,self.p.index_card.rect().topLeft())
        self.assertEqual(left.y(),right.y());self.assertGreater(right.x(),left.x()+self.p.archive_card.width())
        self.assertGreater(self.p.test_card.width(),self.p.archive_card.width()+self.p.index_card.width())
        self.assertGreater(self.p.test_card.mapTo(origin,self.p.test_card.rect().topLeft()).y(),left.y()+self.p.archive_card.height())

    def test_numeric_headers_and_values_use_matching_alignment(self):
        context=self.p.state.context('preview');self.p.begin('preview','one',context);self.p.finish('preview','one',context,'success',preview());self.app.processEvents()
        for col in range(4):
            head=self.p.comparison.horizontalHeaderItem(col).textAlignment();body=self.p.comparison.item(0,col).textAlignment()
            self.assertEqual(head,body)
            self.assertTrue(body & (Qt.AlignmentFlag.AlignLeft if col==0 else Qt.AlignmentFlag.AlignRight))

    def test_light_dark_font_density_and_primary_roles_are_preserved(self):
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode);self.app.processEvents();self.app.processEvents()
            self.assertEqual(self.p.archive.height(),40);self.assertEqual(self.p.archive.property('legacyRole'),'primary')
            self.assertEqual(self.p.refresh.property('legacyRole'),'primary');self.assertEqual(self.p.cleanup.property('legacyRole'),'danger')
            self.assertEqual(self.p.archive_title.font().pixelSize(),16)
        self.w.resize(1279,1000);self.app.processEvents();self.app.processEvents()
        self.assertEqual(self.p.archive.height(),32);self.assertEqual(self.p.refresh.height(),32)

    def test_long_original_outputs_are_preserved_and_scroll_internally(self):
        text='\n'.join(f'合成原输出 {i}'for i in range(160))
        context=self.p.state.context('index_refresh');self.p.begin('index_refresh','one',context);self.p.finish('index_refresh','one',context,'success',IndexResult(0,text,summary()))
        self.p.index_fold.toggle.setChecked(True);self.app.processEvents();self.app.processEvents()
        self.assertEqual(self.p.index_fold.output.toPlainText(),text);self.assertLessEqual(self.p.index_fold.output.height(),216)
        self.assertGreater(self.p.index_fold.output.verticalScrollBar().maximum(),0)
        self.p.index_fold.toggle.setChecked(False);self.assertEqual(self.p.index_fold.output.toPlainText(),text)

    def test_external_canvas_width_tracks_existing_viewport(self):
        for width in (1680,1920,2560):
            self.w.resize(width,1400);self.app.processEvents();self.app.processEvents()
            self.assertEqual(self.wrapper.scroll.widget().width(),self.wrapper.scroll.viewport().width())

    def test_reflow_again_reuses_presenter_and_original_objects(self):
        presenter=self.p;reflow_feature_page(self.wrapper.legacy_page,'screenshot-index');self.app.processEvents()
        self.assertIs(self.w._post_page_presenter,presenter)
        self.assertEqual(len([x for x in self.wrapper.legacy_page.findChildren(QFrame)if x.property('postCard')]),3)
        self.assertIs(self.p.archive,self.w.screenshot_archive_button)

    def test_destroyed_presenter_ignores_delayed_callbacks(self):
        presenter=self.p;delete(presenter);self.assertFalse(isValid(presenter))
        presenter.sync();presenter.sync_paths();presenter.finish('preview','old',(), 'success',preview());presenter.removed('preview','old',());presenter._schedule_geometry()

    def test_path_titles_use_natural_width_and_compact_gap(self):
        from PySide6.QtWidgets import QLabel
        self.w._render_health_snapshot({key:False for key in self.w.status_labels})
        self.app.processEvents();self.app.processEvents()
        self.assertEqual(tuple(label.text()for label in self.p.path_labels),tuple(str(path)for path in(self.w.controller.paths.screenshot_inbox,self.w.controller.paths.video_root,self.w.controller.paths.index_root)))
        for path in self.p.path_labels:
            holder=path.parentWidget()
            title=next(label for label in holder.findChildren(QLabel)if label.property('postText')=='secondary')
            self.assertEqual(path.x()-(title.x()+title.width()),16)
            self.assertLess(title.width(),120)
            self.assertTrue(path.text())

    def test_gate_refresh_renders_post_page_only_when_paths_change(self):
        paths = self.w.controller.paths
        changed = replace(paths, screenshot_inbox=paths.screenshot_inbox / "moved")
        with patch.object(self.p, "render", wraps=self.p.render) as render:
            self.p.sync()
            render.assert_not_called()
            with patch.object(self.w.controller, "paths", changed):
                self.p.sync()
                self.p.sync()
            render.assert_called_once_with()
        self.assertEqual(self.p.state.context("preview"), (str(changed.screenshot_inbox), str(changed.video_root)))

    def test_warning_notice_and_changed_cells_follow_active_theme(self):
        from douk_manager.integrations.screenshots import ScreenshotResult
        from douk_manager.background import TaskFailure
        from douk_manager.ui.pages.post_presentation import PostState
        for mode,foreground,background,danger in ((ThemeMode.LIGHT,'#8a5a00','#fff8e8','#b3261e'),(ThemeMode.DARK,'#e5ad65','#3b2b12','#ff7182')):
            self.w._modern_theme.set_mode(mode)
            self.p.state=PostState(paths=self.p.state.paths);self.p.render()
            context=self.p.state.context('preview');self.p.begin('preview','p',context);self.p.finish('preview','p',context,'success',preview(2))
            context=self.p.state.context('archive');self.p.begin('archive','a',context)
            self.p.finish('archive','a',context,'success',ScreenshotResult(1,('已归档：A1.jpg -> 合成',),preview(1)))
            self.app.processEvents();self.app.processEvents()
            self.assertEqual(self.p.archive_title.palette().color(self.p.archive_title.foregroundRole()).name(),foreground)
            self.assertEqual(self.p.comparison.item(2,3).foreground().color().name(),foreground)
            self.assertEqual(self.p.comparison.item(2,3).background().color().name(),background)
            self.p.begin('archive','b',context);self.p.finish('archive','b',context,'failure',TaskFailure('OrganizerError','合成中途停止',''))
            self.app.processEvents();self.app.processEvents()
            self.assertEqual(self.p.archive_title.palette().color(self.p.archive_title.foregroundRole()).name(),danger)

    def test_table_headers_cover_viewport_without_unstyled_end_strip(self):
        context=self.p.state.context('preview');self.p.begin('preview','p',context);self.p.finish('preview','p',context,'success',preview())
        context=self.p.state.context('index_refresh');self.p.begin('index_refresh','i',context);self.p.finish('index_refresh','i',context,'success',IndexResult(0,'合成',summary()))
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode);self.app.processEvents();self.app.processEvents()
            for table in (self.p.comparison,self.p.cleanup_table):
                self.assertEqual(table.horizontalHeader().length(),table.viewport().width())
                image=table.horizontalHeader().viewport().grab().toImage()
                self.assertEqual(image.pixelColor(image.width()-2,image.height()//2).name(),self.w._modern_theme.palette.surface_alt.lower())
