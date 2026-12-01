"""Content density regressions for the eight-page local revision, synthetic only."""
import unittest
from PySide6.QtCore import QPoint,QTimer
from PySide6.QtWidgets import QApplication,QFrame,QGroupBox,QLabel
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.core.watchlist import WatchlistSnapshot
from tests.test_overview_local_integration import overview_window
from tests.test_watchlist_ui import _record

def pump():
    for _ in range(12):QApplication.processEvents()

def prepare(window,label):
    for timer in window.findChildren(QTimer):timer.stop()
    window.navigate_to_page_label(label);window.resize(2560,1400);pump()

class PageLocalDensityTests(unittest.TestCase):
    def test_overview_short_and_wrapped_summary_keep_readable_rows(self):
        with overview_window(populate=False) as w:
            prepare(w,'总览');page=w.modern_overview
            values=page.findChildren(QLabel,'modernWorkValue')
            self.assertTrue(values)
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);pump()
                for label in values:
                    self.assertLessEqual(label.minimumHeight(),label.fontMetrics().lineSpacing()+4)
                    self.assertGreaterEqual(label.height(),label.heightForWidth(label.width()))
                value=values[0];value.setText('合成摘要换行验证。'*35);w.resize(1280,1000);pump()
                self.assertGreaterEqual(value.height(),value.heightForWidth(value.width()))
                self.assertEqual(page.task_card.layout().contentsMargins().top(),page.queue_card.layout().contentsMargins().top())
                value.setText('—');w.resize(2560,1400);pump()

    def test_task_hints_shrink_grow_and_return_without_overlap(self):
        with overview_window(populate=False) as w:
            prepare(w,'账号任务')
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode)
                for width in (2560,1280):
                    w.resize(width,1400);w.task_name_hint.setText('合成快捷名称提示。')
                    w.master_earliest_summary.setText('尚未预览影响面。');pump()
                    short=w.task_name_hint.height()
                    self.assertLessEqual(short,w.task_name_hint.fontMetrics().lineSpacing()+8)
                    self.assertLessEqual(w.master_earliest_summary.height(),w.master_earliest_summary.fontMetrics().lineSpacing()+20)
                    w.task_name_hint.setText('合成提示需要在窄窗口自动换行，全部文字应可读。'*35);pump()
                    hint=w.task_name_hint
                    self.assertGreater(hint.height(),short)
                    self.assertGreaterEqual(hint.height(),hint.heightForWidth(hint.width()))
                    self.assertGreaterEqual(hint.mapTo(w,QPoint()).y(),w.task_name.mapTo(w,QPoint(0,w.task_name.height())).y())
                    w.task_name_hint.setText('合成快捷名称提示。');pump()
                    self.assertEqual(w.task_name_hint.height(),short)
                    self.assertGreater(w.task_output.height(),350)

    def test_audit_empty_receipt_is_compact_and_full_output_restores(self):
        with overview_window(populate=False) as w:
            prepare(w,'账号审计');p=w._audit_page_presenter;output=w.account_audit_output
            document=output.document()
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);output.clear();pump()
                empty=p.receipt.height()
                self.assertLess(empty,60);self.assertTrue(p.receipt_empty.isVisible())
                text='\n'.join(f'合成完整审计结果{i}' for i in range(100))
                output.setPlainText(text);pump()
                self.assertTrue(output.isVisible());self.assertGreater(p.receipt.height(),empty)
                self.assertIs(output.document(),document);self.assertEqual(output.toPlainText(),text)
                self.assertGreater(output.verticalScrollBar().maximum(),0)
                output.clear();pump();self.assertEqual(p.receipt.height(),empty)

    def test_queue_heading_actions_and_long_hints_remain_separate(self):
        with overview_window(populate=False) as w:
            prepare(w,'下载队列');page=w.modern_feature_pages['download-queue'].legacy_page
            control=page.findChild(QFrame,'queueControl')
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);pump()
                heading=next(label for label in control.findChildren(QLabel) if label.property('queueText')=='title')
                top=w.queue_run_button.mapTo(control,QPoint()).y()
                bottom=heading.mapTo(control,QPoint(0,heading.height())).y()
                self.assertGreaterEqual(top,bottom);self.assertLessEqual(top-bottom,24)
                hint=next(label for label in control.findChildren(QLabel) if label.wordWrap() and len(label.text())>15)
                original=hint.text();hint.setText('合成队列说明长文本自动换行，原运行与取消入口保留。'*30);pump()
                self.assertGreaterEqual(hint.height(),hint.heightForWidth(hint.width()))
                self.assertTrue(w.queue_run_button.isVisible());hint.setText(original);pump()

    def test_watchlist_empty_body_does_not_push_identity_to_window_bottom(self):
        with overview_window(populate=False) as w:
            prepare(w,'观察名单');p=w._watchlist_page_presenter
            def assert_packed_empty():
                gap=p.body_scroll.y()-p.filters.geometry().bottom()-1
                self.assertGreaterEqual(gap,0)
                self.assertLessEqual(gap,24)
                self.assertTrue(p.body_scroll.viewport().rect().contains(
                    p.gate_reason.mapTo(p.body_scroll.viewport(),p.gate_reason.rect().bottomLeft())))
            assert_packed_empty()
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode)
                w._apply_watchlist_snapshot(WatchlistSnapshot(1,1,()),quiet=True);pump()
                empty=p.body_scroll.height()
                assert_packed_empty()
                self.assertLess(empty,600)
                self.assertLess(p.selection.mapTo(p.records,QPoint()).y(),500)
                self.assertTrue(p.body_scroll.viewport().rect().contains(
                    p.selection.mapTo(p.body_scroll.viewport(),p.selection.rect().bottomLeft())))
                records=tuple(_record(i) for i in range(1,41))
                w._apply_watchlist_snapshot(WatchlistSnapshot(2,41,records),quiet=True);pump()
                self.assertGreater(p.body_scroll.height(),empty)
                self.assertGreater(w.watchlist_table.verticalScrollBar().maximum(),0)
                w._apply_watchlist_snapshot(WatchlistSnapshot(3,1,()),quiet=True);pump()
                self.assertEqual(p.body_scroll.height(),empty)
                assert_packed_empty()

    def test_settings_simultaneous_expansion_returns_without_changing_output(self):
        with overview_window(populate=False) as w:
            prepare(w,'设置');folds=w.modern_feature_pages['settings'].legacy_page._settings_engine_folds
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);pump()
                collapsed=tuple(f.height() for f in folds)
                text='合成设置完整输出。\n'*40;w.settings_output.setPlainText(text)
                for f in folds:f.set_expanded(True)
                pump();self.assertTrue(all(f.height()>height for f,height in zip(folds,collapsed)))
                self.assertEqual(w.settings_output.toPlainText(),text)
                for f in folds:f.set_expanded(False)
                pump();self.assertEqual(tuple(f.height() for f in folds),collapsed)

    def test_download_results_filter_and_detail_keep_original_controls(self):
        from tests.test_download_results_page_layout import results_window,render
        with results_window() as (w,p):
            for timer in w.findChildren(QTimer):timer.stop()
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);render(w);w.result_table.selectRow(0);pump()
                self.assertTrue(p.detail.isVisible())
                self.assertLessEqual(p.source_button.geometry().bottom(),p.detail.height())
                heading=p.list_card.layout().itemAt(0).layout().itemAt(0).widget()
                self.assertGreaterEqual(w.result_table.y(),heading.mapTo(p.list_card,QPoint(0,heading.height())).y())
                self.assertTrue(w.result_table.model().rowCount()>0)
                self.assertTrue(w.result_refresh_button.isVisible())

    def test_dashboard_has_one_account_heading_and_preserves_table_scroll_floor(self):
        with overview_window(populate=False) as w:
            prepare(w,'结果看板');page=w.modern_feature_pages['result-dashboard'].legacy_page
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                w._modern_theme.set_mode(mode);pump()
                labels=[label for label in page.findChildren(QLabel) if label.text()=='账号关注与定位']
                groups=[g for g in page.findChildren(QGroupBox) if g.title()=='账号关注与定位']
                self.assertEqual(len(labels)+len(groups),1)
                heading=labels[0]
                filter_top=w.dashboard_account_scope.mapTo(page,QPoint()).y()
                self.assertLessEqual(filter_top-heading.mapTo(page,QPoint(0,heading.height())).y(),24)
                account_group=w.dashboard_account_table.parentWidget()
                filter_bottom=max(control.mapTo(account_group,QPoint(0,control.height())).y()
                                  for control in (w.dashboard_account_scope,w.dashboard_clear_status_filter,
                                                  w.dashboard_account_search,w.dashboard_open_home_button))
                self.assertLessEqual(w.dashboard_account_table.y()-filter_bottom,24)
                self.assertEqual(w.dashboard_account_table.height(),230)
                self.assertEqual(w.dashboard_distribution.rowCount(),6)
                w.dashboard_integrity.setText('合成长文本证据，所有文字随窗口宽度换行。'*30)
                w.resize(1280,1400);pump()
                label=w.dashboard_integrity
                self.assertGreaterEqual(label.height(),label.heightForWidth(label.width()))
                w.resize(2560,1400);pump()
