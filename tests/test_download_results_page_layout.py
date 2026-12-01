from contextlib import contextmanager
from dataclasses import replace
import unittest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QTextDocument, QTextOption
from PySide6.QtWidgets import QApplication, QHeaderView
from douk_manager.core.download_summary import AccountStatus
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window, settle
from tests.test_download_results_presentation import sample_snapshot
from tests.test_phase3_dark_color_scope import contrast


def events():
    for _ in range(8):
        QApplication.processEvents()


@contextmanager
def results_window():
    with overview_window() as window:
        window.navigate_to_page_label('下载结果')
        settle(window)
        window.resize(2560, 1400)
        events()
        assert (window.width(), window.height()) == (2560, 1400)
        window.result_refresh_timer.stop()
        wrapper = window.modern_feature_pages['download-results']
        assert wrapper.layout_reflow_error is None, wrapper.layout_reflow_error
        yield window, window._download_results_presenter


def render(window, snapshot=None):
    window._render_result_snapshot(snapshot or sample_snapshot())
    events()


class DownloadResultsPageLayoutTests(unittest.TestCase):
    def test_real_window_mode_boundaries_and_docked_width(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            for width, mode in ((1920, 'dock'), (1919, 'overlay'), (1280, 'overlay'),
                                (1279, 'stack'), (2560, 'dock')):
                window.resize(width, 1400)
                events()
                self.assertEqual(window.width(), width)
                self.assertEqual(presenter.mode, mode)
                self.assertTrue(presenter.detail.isVisible())
                if mode != 'stack':
                    self.assertEqual(presenter.detail.width(), 380)
                if mode == 'dock':
                    self.assertGreaterEqual(presenter.detail.x(), presenter.list_card.geometry().right())
                if mode == 'stack':
                    self.assertGreaterEqual(presenter.detail.y(), presenter.list_card.geometry().bottom())

    def test_pin_close_reopen_preserves_selection_and_follows_next_row(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            events()
            chosen = presenter.selected_detail
            presenter.close_detail()
            events()
            self.assertFalse(presenter.detail.isVisible())
            presenter.reopen.click()
            events()
            self.assertTrue(presenter.detail.isVisible())
            self.assertEqual(presenter.selected_detail, chosen)
            presenter.pin.click()
            events()
            self.assertEqual(presenter.mode, 'overlay')
            presenter.escape()
            self.assertFalse(presenter.open)
            presenter.show_detail()
            presenter.pin.click()
            window.result_table.selectRow(1)
            events()
            self.assertNotEqual(presenter.selected_detail.identity, chosen.identity)
            self.assertTrue(presenter.pinned)

    def test_six_original_columns_long_fields_and_compact_geometry_survive_themes(self):
        with results_window() as (window, presenter):
            table = window.result_table
            font, height = table.font().family(), table.rowHeight(0)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                snapshot = sample_snapshot()
                rows = tuple(replace(snapshot.rows[0], a_number=index, status=status)
                             for index, status in enumerate(AccountStatus, 1))
                render(window, replace(snapshot, rows=rows))
                for index in range(table.rowCount()):
                    table.selectRow(index)
                    events()
                    color = presenter.status_badge.palette().color(QPalette.ColorRole.WindowText).name()
                    self.assertGreaterEqual(contrast(color, window._modern_theme.palette.surface_alt), 4.5)
                events()
                self.assertEqual(table.columnCount(), 6)
                self.assertEqual(table.horizontalHeaderItem(5).text(), '来源日志')
                self.assertEqual(table.font().family(), font)
                self.assertLess(table.rowHeight(0), 48)
                if height > 0:
                    self.assertEqual(table.rowHeight(0), height)
                self.assertEqual(presenter.facts.getItemPosition(presenter.facts.indexOf(presenter.values['template']))[:2], (1, 1))
                self.assertIn(presenter.selected_detail.status, presenter.status_badge.text())
                self.assertEqual(table.horizontalHeader().sectionResizeMode(4), QHeaderView.ResizeMode.Fixed)
                self.assertEqual(table.columnWidth(4), 240)
                self.assertEqual(table.horizontalHeader().sectionResizeMode(5), QHeaderView.ResizeMode.Stretch)
                self.assertTrue(table.viewport().isVisible())

    def test_long_text_is_complete_and_footer_remains_in_detail(self):
        with results_window() as (window, presenter):
            snapshot = sample_snapshot()
            row = replace(snapshot.rows[0], task_template='超长任务_<原文>_' * 60)
            render(window, replace(snapshot, rows=(row,)))
            window.result_table.selectRow(0)
            events()
            presenter.evidence_toggle.click()
            events()
            self.assertEqual(presenter.values['template'].text(), row.task_template)
            self.assertEqual(presenter.values['source'].text(), str(row.task_log))
            self.assertEqual(presenter.values['template'].textFormat(), Qt.TextFormat.PlainText)
            self.assertLessEqual(presenter.source_button.geometry().bottom(), presenter.detail.height())
            self.assertGreater(presenter.detail_scroll.height(), 80)

    def test_unselected_detail_is_compact_and_actions_disabled(self):
        with results_window() as (window, presenter):
            render(window)
            self.assertIsNone(presenter.selected_detail)
            self.assertFalse(presenter.source_button.isEnabled())
            self.assertFalse(presenter.reopen.isEnabled())
            self.assertLess(presenter.detail.height(), 400)

    def test_repeated_resize_keeps_original_table_ancestry_and_header_padding(self):
        with results_window() as (window, presenter):
            render(window)
            window.result_table.selectRow(0)
            for width in (2560, 1919, 1279, 1920, 2560):
                window.resize(width, 1400)
                events()
            self.assertTrue(window.modern_feature_pages['download-results'].legacy_page.isAncestorOf(window.result_table))
            for column in range(4):
                text = window.result_table.item(0, column).text()
                self.assertGreaterEqual(window.result_table.columnWidth(column) - 8,
                                        window.result_table.fontMetrics().horizontalAdvance(text))

    def test_detail_viewport_fits_all_statuses_and_ordinary_evidence_then_scrolls_long_text(self):
        import os
        from pathlib import Path
        from PySide6.QtCore import QPoint, QRect
        snapshot = sample_snapshot()
        path = Path(os.environ['DOUK_MANAGER_HOME']) / 'Logs' / ('unbroken_' + 'x' * 80) / '本次合成结果.log'
        statuses = (AccountStatus.NO_ELIGIBLE_WORKS, *(s for s in AccountStatus if s != AccountStatus.NO_ELIGIBLE_WORKS))
        rows = tuple(replace(snapshot.rows[0], task_log=path, task_template='合成任务_A1-A6.json',
                             a_number=index, status=status)
                     for index, status in enumerate(statuses, 1))
        run = replace(snapshot.runs[0], task_log=path, task_template=rows[0].task_template, account_rows=rows)
        snapshot = replace(snapshot, runs=(run,), rows=rows)
        with results_window() as (window, presenter):
            window._modern_status_timer.stop()
            for theme in (ThemeMode.DARK, ThemeMode.LIGHT):
                window._modern_theme.set_mode(theme)
                for width in (2560, 1600, 1100):
                    window.resize(width, 1400)
                    render(window, snapshot)
                    for index in range(6):
                        window.result_table.selectRow(index)
                        events()
                        for expanded in (False, True):
                            presenter.evidence_toggle.setChecked(expanded)
                            events()
                            presenter.detail.grab()
                            events()
                            viewport = presenter.detail_scroll.viewport()
                            self.assertEqual(presenter.body.width(), viewport.width())
                            for key in ('source', 'template'):
                                value = presenter.values[key]
                                document = value.findChild(QTextDocument)
                                self.assertIsNotNone(document)
                                self.assertEqual(document.toPlainText(), value.text())
                                self.assertEqual(document.defaultTextOption().wrapMode(),
                                                 QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
                                self.assertGreaterEqual(value.height(), value.heightForWidth(value.width()))
                                self.assertLessEqual(document.idealWidth(), value.contentsRect().width())
                            self.assertEqual(presenter.detail_scroll.verticalScrollBar().maximum(), 0,
                                             (theme, width, index, expanded))
                            targets = [presenter.status_badge, presenter.values['source'], presenter.evidence_toggle]
                            if expanded:
                                targets.append(presenter.evidence)
                            for widget in targets:
                                bounds = QRect(widget.mapTo(viewport, QPoint()), widget.size())
                                self.assertTrue(viewport.rect().contains(bounds),
                                                (theme, width, widget.objectName(), bounds, viewport.rect()))
                            badge = presenter.status_badge
                            self.assertGreaterEqual(badge.contentsRect().width(),
                                                    badge.fontMetrics().horizontalAdvance(badge.text()))
                    self.assertEqual(presenter.detail.width(), 380 if width >= 1280 else presenter.stage.width())
                window.resize(2560, 1400)
                long_row = replace(rows[0], task_template='超长完整任务名称_' * 100)
                render(window, replace(snapshot, rows=(long_row,)))
                window.result_table.selectRow(0)
                presenter.evidence_toggle.setChecked(True)
                events()
                self.assertEqual(presenter.values['template'].text(), long_row.task_template)
                presenter.detail.grab()
                events()
                for key in ('source', 'template'):
                    value = presenter.values[key]
                    document = value.findChild(QTextDocument)
                    self.assertEqual(document.toPlainText(), value.text())
                    self.assertGreaterEqual(value.height(), value.heightForWidth(value.width()))
                    self.assertLessEqual(document.idealWidth(), value.contentsRect().width())
                self.assertGreater(presenter.detail_scroll.verticalScrollBar().maximum(), 0)
                presenter.detail_scroll.ensureWidgetVisible(presenter.evidence, 0, 0)
                events()
                viewport = presenter.detail_scroll.viewport()
                bounds = QRect(presenter.evidence.mapTo(viewport, QPoint()), presenter.evidence.size())
                self.assertTrue(viewport.rect().contains(bounds))
                self.assertTrue(presenter.source_button.isVisible())
                self.assertLessEqual(presenter.source_button.geometry().bottom(), presenter.detail.height())
