"""Native Qt selection pixels and unchanged input/binding behavior; synthetic only."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
import os
from pathlib import Path
import unittest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyledItemDelegate
from douk_manager.core.download_summary import AccountStatus
from douk_manager.core.result_history import AccountHistoryRow, DownloadTaskHistory, ResultPageSnapshot
from douk_manager.ui.pages.download_results_page import _ResultSelectionDelegate
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_download_results_page_layout import results_window, events
from tests.test_phase3_dark_color_scope import contrast


def selection_snapshot():
    path=Path(os.environ['DOUK_MANAGER_HOME'])/'Logs/DownloadTasks/合成结果_选中外观.log'
    ended=datetime(2026,10,29,12,34,56)
    states=tuple(AccountStatus)
    rows=tuple(AccountHistoryRow(path,'合成任务_A1-A40.json',ended,index+1,
                                states[index%len(states)],index%7==0) for index in range(40))
    run=DownloadTaskHistory(path,'合成任务_A1-A40.json',ended,0,True,True,rows,True)
    return ResultPageSnapshot((run,),rows,0)


@contextmanager
def selection_window(mode=ThemeMode.LIGHT):
    with results_window() as (window,presenter):
        window._modern_theme.set_mode(mode)
        window._render_result_snapshot(selection_snapshot());events()
        yield window,presenter


def near(actual,expected):
    return all(abs(a-b)<5 for a,b in zip(actual.getRgb()[:3],QColor(expected).getRgb()[:3]))


class DownloadResultsSelectionTests(unittest.TestCase):
    def test_full_row_accent_and_all_column_separators_survive_detail_focus(self):
        for mode,bg,accent,grid,fg in ((ThemeMode.LIGHT,'#CFE2FF','#0B5FD8','#89A9CD','#334155'),
                                      (ThemeMode.DARK,'#234D78','#78B9FF','#7195B9','#D7E1EC')):
            with self.subTest(mode=mode),selection_window(mode) as (window,presenter):
                table=window.result_table
                window.activateWindow();table.setFocus();table.selectRow(8);events()
                for focus in (table,presenter.reopen):
                    focus.setFocus();events()
                    image=table.viewport().grab().toImage()
                    for column in range(6):
                        rect=table.visualRect(table.model().index(8,column))
                        self.assertTrue(near(image.pixelColor(rect.left()+8,rect.bottom()-4),bg),(mode,column))
                        if column<5:
                            self.assertTrue(near(image.pixelColor(rect.right(),rect.top()+3),grid),(mode,column))
                    first=table.visualRect(table.model().index(8,0))
                    self.assertTrue(near(image.pixelColor(first.left()+2,first.center().y()),accent))
                    self.assertEqual(presenter.selected_detail.account,table.item(8,1).text())
                self.assertFalse(table.hasFocus())
                self.assertGreaterEqual(contrast(fg,bg),4.5)

    def test_switching_theme_repaints_selection_without_changing_geometry_or_data(self):
        with selection_window() as (window,presenter):
            table=window.result_table;table.selectRow(1);presenter.reopen.setFocus();events()
            font=table.font().toString();height=table.rowHeight(0)
            widths=[table.columnWidth(c) for c in range(6)]
            values=[[table.item(r,c).text() for c in range(6)] for r in range(40)]
            identity=presenter.selected_detail.identity
            for mode,bg in ((ThemeMode.DARK,'#234D78'),(ThemeMode.LIGHT,'#CFE2FF')):
                window._modern_theme.set_mode(mode);events()
                rect=table.visualRect(table.model().index(1,2));image=table.viewport().grab().toImage()
                self.assertTrue(near(image.pixelColor(rect.left()+8,rect.bottom()-4),bg))
                self.assertEqual(table.font().toString(),font)
                self.assertEqual(table.rowHeight(0),height)
                self.assertEqual([table.columnWidth(c) for c in range(6)],widths)
                self.assertEqual([[table.item(r,c).text() for c in range(6)] for r in range(40)],values)
                self.assertEqual(presenter.selected_detail.identity,identity)

    def test_delegate_is_local_and_unselected_rows_match_native_painting(self):
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            with selection_window(mode) as (window,_presenter):
                table=window.result_table;table.clearSelection();events()
                delegate=table.itemDelegate()
                self.assertIsInstance(delegate,_ResultSelectionDelegate)
                self.assertNotIsInstance(window.account_audit_table.itemDelegate(),_ResultSelectionDelegate)
                selected_renderer=table.viewport().grab().toImage()
                table.setItemDelegate(QStyledItemDelegate(table));events()
                native=table.viewport().grab().toImage()
                self.assertEqual(selected_renderer,native)
                table.setItemDelegate(delegate)

    def test_keyboard_mouse_and_sort_keep_detail_bound_to_original_row(self):
        with selection_window() as (window,presenter):
            table=window.result_table
            window.activateWindow();table.setFocus();table.selectRow(0);events()
            QTest.keyClick(table,Qt.Key.Key_Down);events()
            self.assertEqual(presenter.selected_detail.account,table.item(table.currentRow(),1).text())
            rect=table.visualRect(table.model().index(3,1))
            QTest.mouseClick(table.viewport(),Qt.MouseButton.LeftButton,pos=rect.center());events()
            self.assertEqual(table.currentRow(),3)
            self.assertEqual(presenter.selected_detail.account,table.item(3,1).text())
            table.sortItems(1,Qt.SortOrder.DescendingOrder);table.selectRow(0);events()
            self.assertEqual(presenter.selected_detail.account,table.item(0,1).text())
            self.assertEqual(presenter.selected_detail.source,table.item(0,5).text())
            self.assertEqual(len(table.selectionModel().selectedRows()),1)
            window.result_account_filter.setText('A999')
            self.assertIsNone(presenter.selected_detail)
            self.assertFalse(presenter.source_button.isEnabled())
            window.result_refresh_timer.stop();window.result_refresh_timer.timeout.emit();events()
            self.assertEqual(table.rowCount(),0)

    def test_long_cell_text_tooltips_and_size_hints_are_preserved(self):
        with selection_window(ThemeMode.DARK) as (window,presenter):
            snapshot=selection_snapshot()
            row=replace(snapshot.rows[0],task_template='合成长任务_'*40+'.json',
                        task_log=snapshot.rows[0].task_log.parent/('long_'*60+'.log'))
            window._render_result_snapshot(ResultPageSnapshot((),(row,),0));events()
            table=window.result_table;table.selectRow(0);presenter.reopen.setFocus();events()
            self.assertEqual(table.item(0,4).text(),row.task_template)
            self.assertEqual(table.item(0,4).toolTip(),row.task_template)
            self.assertEqual(table.item(0,5).text(),str(row.task_log))
            self.assertEqual(table.item(0,5).toolTip(),str(row.task_log)+'\n双击打开来源日志')
            for column in range(4):
                item=table.item(0,column)
                self.assertEqual(item.sizeHint().width(),table.fontMetrics().horizontalAdvance(item.text())+24)
            self.assertEqual(presenter.selected_detail.source,str(row.task_log))

    def test_selected_long_and_short_fields_keep_native_text_pixels(self):
        for mode, foreground in ((ThemeMode.LIGHT, '#334155'), (ThemeMode.DARK, '#D7E1EC')):
            with self.subTest(mode=mode), selection_window(mode) as (window, presenter):
                snapshot = selection_snapshot()
                rows = tuple(replace(snapshot.rows[i],
                    task_template=template,
                    task_log=snapshot.rows[i].task_log.parent / source)
                    for i, (template, source) in enumerate((
                        ('短模板.json', 'short.log'),
                        ('城市观察与旅行记录_' * 12 + '.json', 'mixed_中文路径_' * 18 + '.log'),
                        ('long_task_' * 60 + '.json', 'very_long_source_' * 60 + '.log'))))
                window._render_result_snapshot(ResultPageSnapshot((), rows, 0))
                events()
                table = window.result_table
                ink = QColor(foreground).rgb()

                def text_pixels(image, rect):
                    return {(x - rect.left(), y - rect.top())
                            for y in range(rect.top() + 3, rect.bottom() - 2)
                            for x in range(rect.left() + 6, rect.right() - 5)
                            if image.pixel(x, y) == ink}

                for row in range(len(rows)):
                    table.clearSelection()
                    presenter.reopen.setFocus()
                    events()
                    native = table.viewport().grab().toImage()
                    references = {}
                    for column in (4, 5):
                        rect = table.visualRect(table.model().index(row, column))
                        references[column] = text_pixels(native, rect)
                        self.assertTrue(references[column], (mode, row, column, 'native ink'))
                    table.selectRow(row)
                    for focus in (table, presenter.reopen):
                        focus.setFocus()
                        events()
                        selected = table.viewport().grab().toImage()
                        for column in (4, 5):
                            rect = table.visualRect(table.model().index(row, column))
                            self.assertEqual(text_pixels(selected, rect), references[column],
                                             (mode, row, column, 'selected text moved or elision changed'))
