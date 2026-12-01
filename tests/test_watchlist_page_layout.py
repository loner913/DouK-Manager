"""Modern watchlist geometry and original-control preservation, synthetic inputs only."""
from copy import deepcopy
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QAbstractItemView, QPushButton, QLabel

from douk_manager.core.watchlist import WatchlistSnapshot
from douk_manager.core.watchlist_promotion import PromotionPreview
from douk_manager.ui.pages.watchlist_page import WatchlistBadgeDelegate, _property
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_search_navigation_contract as search_fixture
from test_watchlist_ui import _record


class WatchlistPageFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        search_fixture.SearchNavigationContractTests.setUp(self)
        self.addCleanup(search_fixture.SearchNavigationContractTests.tearDown, self)
        self.w = self.window
        for timer in self.w.findChildren(QTimer):
            timer.stop()
        self.w.resize(2560, 1400)
        self.w.navigate_to_page_label("观察名单")
        self.app.processEvents()
        self.wrapper = self.w.modern_feature_pages['watchlist']
        self.assertIsNone(self.wrapper.layout_reflow_error)
        self.p = self.w._watchlist_page_presenter

    def records(self, count=24, *, revision=7, changes=None):
        records = [_record(number) for number in range(1, count + 1)]
        for number, values in (changes or {}).items():
            records[number - 1].update(deepcopy(values))
        snapshot = WatchlistSnapshot(revision, count + 1, tuple(records))
        self.w._apply_watchlist_snapshot(snapshot, quiet=True)
        self.app.processEvents()
        return snapshot

    def choose(self, row):
        self.w.watchlist_table.selectRow(row)
        self.app.processEvents()

    def preview(self, status='available', *, row=0, revision=7):
        record = self.w.watchlist_model.record_at(row)
        value = PromotionPreview(record['w_id'], revision, record['display_name'], record['captured_nickname'],
            record['douyin_id'], record['nickname_blank'], status, 'SYNTHETIC_ONLY',
            1387 if status == 'available' else None, 901 if status in ('formal_exists','recovery_ready') else None,
            '合成身份', 'formal_pending' if status in ('retry_required','recovery_ready') else None)
        self.w._apply_watchlist_promotion_preview(value)
        return value


class WatchlistPageLayoutTests(WatchlistPageFixture):
    def test_original_controls_and_nine_column_model_remain_in_original_root(self):
        self.records()
        table = self.w.watchlist_table
        self.assertIs(table.model(), self.w.watchlist_model)
        self.assertEqual(table.selectionMode(), QAbstractItemView.SelectionMode.SingleSelection)
        self.assertEqual(table.model().columnCount(), 9)
        self.assertIsInstance(table.itemDelegate(), WatchlistBadgeDelegate)
        controls = [table, self.w.watchlist_output, self.w.watchlist_search_edit,
                    self.w.watchlist_state_filter, self.w.watchlist_due_filter,
                    self.w.watchlist_refresh_button]
        controls += [getattr(self.w, f'watchlist_{name}_button') for name in
                     ('open','review','preview','confirm','retry','archive','restore','delete')]
        for control in controls:
            self.assertTrue(self.wrapper.legacy_page.isAncestorOf(control))
        self.assertEqual(len(self.p.actions.findChildren(QPushButton)), 8)
        self.assertIsNone(table.indexWidget(table.model().index(0,0)))

    def test_light_dark_header_cell_alignment_and_guide_width(self):
        self.records()
        self.choose(0)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            self.app.processEvents()
            table = self.w.watchlist_table
            self.assertEqual(self.p.guide.width(), 760)
            self.assertEqual(table.verticalHeader().defaultSectionSize(), 48)
            self.assertEqual(table.horizontalHeader().defaultAlignment(), Qt.AlignmentFlag.AlignCenter)
            for column in range(9):
                self.assertEqual(table.model().data(table.model().index(0,column), Qt.ItemDataRole.TextAlignmentRole), Qt.AlignmentFlag.AlignCenter)
            self.assertEqual(table.rowHeight(0), 48)

    def test_original_output_full_text_survives_selection_and_internal_scroll(self):
        self.records()
        text = '\n'.join(f'合成结果{i}: 保留原始输出。' for i in range(100))
        self.w.watchlist_output.setPlainText(text)
        self.choose(0)
        self.choose(1)
        self.assertEqual(self.w.watchlist_output.toPlainText(), text)
        self.assertTrue(self.w.watchlist_output.isReadOnly())
        self.assertGreater(self.w.watchlist_output.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.w.watchlist_output.height(), 216)
        viewport = self.wrapper.scroll.viewport()
        self.assertTrue(viewport.rect().contains(self.p.receipt.mapTo(viewport, self.p.receipt.rect().bottomLeft())))

    def test_many_records_scroll_without_creating_row_widgets(self):
        before = len(self.w.watchlist_table.findChildren(QPushButton))
        self.records(300)
        self.choose(299)
        table = self.w.watchlist_table
        table.scrollTo(table.model().index(299,0))
        self.app.processEvents()
        self.assertGreater(table.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.w._selected_watchlist_record()['w_id'], 300)
        self.assertEqual(len(table.findChildren(QPushButton)), before)
        self.assertIsNone(table.indexWidget(table.model().index(299,0)))
        self.assertIn('W300', self.p.guide_record.text())

    def test_primary_role_changes_preserve_40_32_density_and_narrow_access(self):
        self.records()
        self.choose(0)
        for width, height in ((2560,40),(1279,32),(1280,40),(2560,40)):
            self.w.resize(width,1400)
            self.app.processEvents()
            self.preview()
            self.assertEqual(self.w.watchlist_confirm_button.property('legacyRole'),'primary')
            self.assertEqual(self.w.watchlist_confirm_button.height(),height)
            self.assertEqual(self.w.watchlist_preview_button.height(),height)
            self.assertEqual(self.p.guide.width(),760)
            if width < 2000:
                self.assertGreater(self.p.body_scroll.horizontalScrollBar().maximum(),0)
        self.assertEqual(self.wrapper.scroll.verticalScrollBarPolicy(),Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def test_archived_and_restored_history_do_not_replace_observation_note(self):
        events = [dict(action='archive',reviewed_at='2026-10-20T01:00:00Z',note='原归档说明',next_review_at=None)]
        self.records(changes={1:dict(state='archived',note='原观察备注',review_history=events)})
        self.choose(0)
        self.assertEqual(self.p.note.text(),'原观察备注')
        self.assertIn('原归档说明',self.p.history.text())
        self.assertTrue(self.p.history_toggle.isChecked())
        restored = events + [dict(action='restore',reviewed_at='2026-10-24T01:00:00Z',note='原观察备注',next_review_at='2099-01-01T00:00:00Z')]
        self.records(revision=8,changes={1:dict(note='原观察备注',review_history=restored)})
        self.choose(0)
        self.assertEqual(self.p.note.text(),'原观察备注')
        self.assertIn('原归档说明',self.p.history.text())
        self.assertIn('恢复观察',self.p.history.text())

    def test_theme_surfaces_and_complete_review_date_remain_readable(self):
        self.records()
        self.choose(0)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            self.app.processEvents()
            image = self.p.guide_content.grab().toImage()
            self.assertEqual(image.pixelColor(image.width()-3,2),QColor(self.w._modern_theme.palette.surface))
            self.assertIn('2020-01-01',self.w.watchlist_model.data(self.w.watchlist_model.index(0,5)))
            self.assertNotIn('https://', '\n'.join(str(self.w.watchlist_model.data(self.w.watchlist_model.index(0,c))) for c in range(9)))
            palette=self.w._modern_theme.palette
            colors={'info':palette.primary_on_selected,
                    'warning':palette.warning_fg if mode is ThemeMode.LIGHT else '#E5AD65',
                    'danger':palette.danger_fg if mode is ThemeMode.LIGHT else '#FF7182',
                    'success':palette.success_fg if mode is ThemeMode.LIGHT else '#75DBAB'}
            # Repeated transitions without a theme reset exposed stale child colors.
            for tone in ('info','warning','danger','success','info'):
                _property(self.p.callout,'watchlistTone',tone)
                self.app.processEvents()
                for label in self.p.callout.findChildren(QLabel):
                    if label.property('watchlistText') in ('bodyStrong','calloutMark'):
                        self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText),QColor(colors[tone]))

    def test_deleted_presenter_ignores_late_display_sync(self):
        self.records()
        presenter = self.p
        presenter.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        presenter.sync()
        self.w._update_watchlist_button_states()

    def test_name_width_policy_uses_batch_percentile_with_fixed_identity_columns(self):
        cases = ((['短'] * 8 + ['超长名称' * 80], 200),
                 (['名称较长用于检查正常分配空间' * 5] * 9, 480),
                 (['普通中文名称记录'] * 9, 200))
        table = self.w.watchlist_table
        original_font = table.font().toString()
        for names, expected_target in cases:
            self.records(9, changes={i + 1: dict(display_name=name) for i, name in enumerate(names)})
            self.assertEqual(self.p._name_target, expected_target)
            self.assertEqual(table.columnWidth(1), min(expected_target, max(1227, table.viewport().width()) - 1027))
            for column, width in ((0,80),(4,130),(5,132),(7,65),(8,90)):
                self.assertEqual(table.columnWidth(column), width)
            self.assertEqual(sum(table.columnWidth(c) for c in range(9)), max(1227, table.viewport().width()))
            self.assertEqual(table.font().toString(), original_font)
        self.records(0)
        self.assertEqual(table.columnWidth(1), 200)

    def test_name_width_resize_theme_and_guide_round_trip_preserve_geometry(self):
        self.records(changes={1:dict(display_name='LongNameWithoutSpaces_中文' * 60)})
        self.choose(0)
        table = self.w.watchlist_table
        table_font, title_font = table.font().toString(), self.p.selection.font().toString()
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for width in (2560, 1279, 1280, 2560):
                self.w.resize(width, 1400)
                # Layout stress only; this does not add or claim a new guide toggle.
                for visible in (True, False, True):
                    self.p.guide.setVisible(visible)
                    self.app.processEvents()
                    self.assertGreaterEqual(table.columnWidth(1), 200)
                    self.assertLessEqual(table.columnWidth(1), 480)
                    self.assertEqual(table.rowHeight(0), 48)
                    self.assertEqual(self.p.guide.width(), 760)
                    self.assertLessEqual(self.p.records.width(), max(1240, self.p.body_scroll.viewport().width()))
                    self.assertEqual(table.font().toString(), table_font)
                    self.assertEqual(self.p.selection.font().toString(), title_font)
        self.assertIn('…', self.p.selection.text())
        self.assertIn('LongNameWithoutSpaces_中文' * 60, self.p.selection.accessibleName())

    def test_long_name_elision_and_complete_plain_tooltip_keep_original_note(self):
        from html import escape
        from unittest.mock import patch
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QStyleOptionViewItem
        name = '<b>中文 & English_NoSpaces</b>' * 12 + '\n第二行名称'
        note = '<img src="file:///never-read">原备注 & 保留全文'
        self.records(changes={1:dict(display_name=name, note=note)})
        table = self.w.watchlist_table
        index = table.model().index(0,1)
        option = QStyleOptionViewItem()
        table.initViewItemOption(option)
        option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText
        self.p.delegate.initStyleOption(option, index)
        self.assertFalse(option.features & QStyleOptionViewItem.ViewItemFeature.WrapText)
        self.assertEqual(option.textElideMode, Qt.TextElideMode.ElideRight)
        self.assertNotIn('\n', option.text)
        self.assertEqual(index.data(), name)
        self.assertEqual(index.data(Qt.ItemDataRole.ToolTipRole), note)
        option.rect = table.visualRect(index)
        event = QHelpEvent(QEvent.Type.ToolTip, option.rect.center(), table.viewport().mapToGlobal(option.rect.center()))
        with patch('douk_manager.ui.pages.watchlist_page.QToolTip.showText') as show:
            self.assertTrue(self.p.delegate.helpEvent(event, table, option, index))
            text = show.call_args.args[1]
            self.assertIn(escape(name).replace('\n','<br>'), text)
            self.assertIn(escape(note), text)
            self.assertNotIn('<img', text)
            self.assertIs(show.call_args.args[2], table.viewport())
        # Another column keeps the original model tooltip and normal delegate path.
        other = table.model().index(0,2)
        self.assertEqual(other.data(Qt.ItemDataRole.ToolTipRole), note)
        self.assertTrue(table.wordWrap())

    def test_name_width_callbacks_are_safe_after_presenter_deletion(self):
        from shiboken6 import isValid
        self.records()
        presenter = self.p
        presenter.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(presenter))
        presenter._sync_name_geometry()
        presenter.sync()
        self.w.resize(2400,1400)
        self.app.processEvents()

    def test_action_identity_utilities_and_operation_groups_match_adopted_layout(self):
        from PySide6.QtCore import QPoint
        from douk_manager.startup import StartupState
        self.records();self.choose(0)
        self.w.controller.startup_state=StartupState.READY
        self.w._update_watchlist_button_states()
        controls=[getattr(self.w,f'watchlist_{name}_button') for name in
                  ('open','review','preview','confirm','retry','archive','restore','delete')]
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for width,height in ((2560,40),(1279,32),(1280,40),(2560,40)):
                self.w.resize(width,1400)
                # Density changes post a second layout request after the resize.
                for _ in range(4):self.app.processEvents()
                self.assertEqual(len(self.p.actions.findChildren(QPushButton)),8)
                for button in controls:
                    self.assertTrue(self.p.actions.isAncestorOf(button))
                    self.assertEqual(button.height(),height)
                    self.assertEqual(button.font().pixelSize(),13,button.text())
                self.assertTrue(self.p.action_identity.isAncestorOf(self.w.watchlist_open_button))
                self.assertTrue(self.p.action_identity.isAncestorOf(self.w.watchlist_review_button))
                for button in controls[2:]:self.assertTrue(self.p.operation_row.isAncestorOf(button))
                center=lambda widget:widget.mapTo(self.p.actions,QPoint(0,widget.height()//2)).y()
                self.assertLessEqual(abs(center(self.p.selection)-center(self.w.watchlist_open_button)),1)
                self.assertEqual(center(self.w.watchlist_open_button),center(self.w.watchlist_review_button))
                row_y=[center(button) for button in controls[2:] if not button.isHidden()]
                self.assertTrue(all(y==row_y[0] for y in row_y))
                self.assertEqual(self.p.selection.font().pixelSize(),14)
                self.assertEqual(self.p.record_state.font().pixelSize(),12)
                self.assertEqual(self.p.gate_reason.font().pixelSize(),12)
                self.assertEqual(self.p.receipt_title.font().pixelSize(),14)
                self.assertEqual(self.w.watchlist_output.font().pixelSize(),14)
                self.assertEqual(self.w.watchlist_table.rowHeight(0),48)

    def test_result_title_above_adaptive_body_empty_one_multi_and_long(self):
        from PySide6.QtCore import QPoint
        self.records();self.choose(0)
        output=self.w.watchlist_output
        samples=('', '合成单行结果', '\n'.join(['合成多行结果']*4), '\n'.join(f'合成完整结果{i}' for i in range(100)))
        sizes=[]
        for text in samples:
            output.setPlainText(text)
            for _ in range(3):self.app.processEvents()
            sizes.append(output.height())
            title_bottom=self.p.receipt_title.mapTo(self.p.receipt,self.p.receipt_title.rect().bottomLeft()).y()
            body_top=output.mapTo(self.p.receipt,QPoint(0,0)).y()
            self.assertLess(title_bottom,body_top)
            self.assertEqual(output.toPlainText(),text)
        self.assertLess(sizes[0],100);self.assertLess(sizes[1],100)
        self.assertGreater(sizes[2],sizes[1]);self.assertEqual(sizes[3],216)
        self.assertGreater(output.verticalScrollBar().maximum(),0)
        for width,height in ((1280,900),(2560,1400)):
            self.w.resize(width,height)
            for _ in range(3):self.app.processEvents()
            self.assertLessEqual(output.height(),216)
            viewport=self.wrapper.scroll.viewport()
            self.assertTrue(viewport.rect().contains(self.p.receipt.mapTo(viewport,self.p.receipt.rect().bottomLeft())))

    def test_result_document_selection_and_scroll_survive_display_resync(self):
        from PySide6.QtGui import QTextCursor
        self.records(60);self.choose(0)
        output=self.w.watchlist_output
        text='\n'.join(f'合成结果{i}：保留原始正文与选择。' for i in range(100))
        output.setPlainText(text);self.app.processEvents()
        document=output.document()
        cursor=output.textCursor();cursor.setPosition(3)
        cursor.setPosition(16,QTextCursor.MoveMode.KeepAnchor);output.setTextCursor(cursor)
        selected=output.textCursor().selectedText()
        output.verticalScrollBar().setValue(output.verticalScrollBar().maximum()//2)
        scroll=output.verticalScrollBar().value()
        self.choose(1)
        self.w.watchlist_search_edit.setText('NO_SYNTHETIC_MATCH')
        self.app.processEvents();self.w.watchlist_search_edit.clear();self.app.processEvents()
        self.w._modern_theme.set_mode(ThemeMode.DARK);self.app.processEvents()
        self.w.resize(1279,1400);self.app.processEvents();self.p.sync();self.app.processEvents()
        self.assertIs(output.document(),document)
        self.assertEqual(output.toPlainText(),text)
        self.assertEqual(output.textCursor().selectedText(),selected)
        self.assertEqual(output.verticalScrollBar().value(),scroll)
        self.assertTrue(output.isReadOnly())

    def test_result_geometry_notifications_ignore_destroyed_presenter(self):
        from shiboken6 import isValid
        self.records();presenter=self.p
        presenter.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(presenter))
        self.w.watchlist_output.setPlainText('合成晚到显示通知\n不产生业务写入')
        presenter._sync_result_geometry()
        presenter.eventFilter(self.w.watchlist_output.viewport(),QEvent(QEvent.Type.Resize))
        self.w.resize(2400,1400);self.app.processEvents()
