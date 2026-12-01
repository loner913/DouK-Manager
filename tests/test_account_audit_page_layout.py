"""Actual modern audit layout coverage, using only isolated synthetic inputs."""
from dataclasses import replace
import unittest

from PySide6.QtCore import QItemSelectionModel, QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QFrame
from douk_manager.ui.pages.legacy_page import ModernLegacyPage
from douk_manager.ui.pages.account_search_model import AccountSearchModel
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.core.account_audit import Disposition
import test_search_navigation_contract as search_fixture
from test_search_index_readonly import write_master
import test_account_audit_gui as audit_fixture


class AuditPageFixture(unittest.TestCase):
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
        self.w.navigate_to_page_label("账号审计")
        self.app.processEvents()
        self.wrapper = self.w.modern_feature_pages['account-audit']
        self.assertIsNone(self.wrapper.layout_reflow_error)
        self.p = self.w._audit_page_presenter

    def report(self, count=24):
        write_master(self.paths, [dict(mark=f"合成主档备注 {i:02}",
                                      url=f"https://example.test/synthetic-audit-{i:03}", enable=i % 6 != 3)
                                  for i in range(1, count + 1)])
        self.w._refresh_account_master()
        report = replace(audit_fixture._report(count), master_sha256=self.w._account_audit_model.master_version)
        self.w._apply_account_audit_report(report)
        self.w._sync_account_search_gates()
        self.app.processEvents()
        return report

    def choose(self, *rows):
        selection = self.w.account_audit_table.selectionModel()
        selection.clearSelection()
        for row in rows:
            selection.select(self.w._account_audit_model.index(row, 0),
                             QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.app.processEvents()

    def pending(self):
        self.w._account_audit_decisions.update({
            i: Disposition.PERMANENTLY_DISABLED if i <= 3 else Disposition.ENABLED if i == 4 else Disposition.PENDING_REVIEW
            for i in range(1, 13)})
        self.w._account_audit_model.set_decisions(self.w._account_audit_decisions)
        self.w._update_account_audit_pending()

    def assert_footer_in_viewport(self):
        viewport = self.wrapper.scroll.viewport()
        for corner in (self.p.footer.rect().topLeft(), self.p.footer.rect().bottomLeft()):
            self.assertTrue(viewport.rect().contains(self.p.footer.mapTo(viewport, corner)),
                            (viewport.size(), self.p.footer.geometry(), self.wrapper.scroll.widget().size()))


class AccountAuditPageLayoutTests(AuditPageFixture):
    def test_nine_headers_align_with_centered_cells_across_themes_and_drawer_states(self):
        self.report()
        self.choose(0)
        table = self.w.account_audit_table
        model = table.model()
        widths = [table.columnWidth(column) for column in range(9)]
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for drawer_open in (True, False, True):
                (self.p.reopen if drawer_open else self.p.close_button).click()
                self.app.processEvents()
                self.assertIs(table.model(), model)
                self.assertEqual(table.verticalHeader().defaultSectionSize(), 48)
                for column, title in enumerate(AccountSearchModel.HEADERS):
                    with self.subTest(mode=mode, drawer_open=drawer_open, column=column):
                        header = model.headerData(column, Qt.Orientation.Horizontal,
                                                  Qt.ItemDataRole.TextAlignmentRole)
                        cell = model.data(model.index(0, column), Qt.ItemDataRole.TextAlignmentRole)
                        self.assertEqual(header, Qt.AlignmentFlag.AlignCenter)
                        self.assertEqual(header, cell)
                        self.assertEqual(model.headerData(column, Qt.Orientation.Horizontal), title)
                self.assertEqual(model.headerData(0, Qt.Orientation.Vertical), 1)
                self.assertIsNone(model.headerData(0, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole))
                self.assert_footer_in_viewport()
        self.assertEqual([table.columnWidth(column) for column in range(9)], widths)

    def test_audit_scroll_surfaces_follow_light_and_dark_theme(self):
        self.report()
        self.choose(0)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            self.app.processEvents()
            palette = self.w._modern_theme.palette
            for widget in (self.p.main, self.p.body_scroll.viewport(), self.p.details_content):
                picture = widget.grab().toImage()
                # Blank top margin, away from all child controls and text.
                self.assertEqual(picture.pixelColor(picture.width() // 2, 2), QColor(palette.surface))
            picture = self.p.evidence_scroll.viewport().grab().toImage()
            expected = '#F9FBFE' if mode is ThemeMode.LIGHT else palette.surface_alt
            self.assertEqual(picture.pixelColor(picture.width() - 3, picture.height() - 3), QColor(expected))
            self.assertEqual(self.p.drawer.width(), 430)
            self.assert_footer_in_viewport()

    def test_summary_and_short_reason_use_content_height(self):
        report = replace(self.report(), runs_scanned=42, newest_run='synthetic-run-042', duplicate_groups=4)
        self.w._apply_account_audit_report(report)
        self.pending()
        self.choose(0, 1)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            self.app.processEvents()
            self.assertLessEqual(self.w.account_audit_summary.height(), 40)
            self.assertGreater(self.w.account_audit_summary.width(), 800)
            self.assertLessEqual(self.p.status.height(), 40)
            self.assertLess(self.p.reason_card.height(), 140)
            self.assertTrue(self.w.account_audit_details.isReadOnly())
            self.assertEqual(self.p.selection_count.text(), '当前选中 2 行')
            self.assertEqual(self.p.pending_total.text(), '待应用 12 项')
            self.assert_footer_in_viewport()

    def test_original_controls_model_and_root_ownership_are_preserved(self):
        self.assertIsInstance(self.wrapper, ModernLegacyPage)
        self.assertIsInstance(self.w.account_audit_table.model(), AccountSearchModel)
        for control in (self.w.account_audit_table, self.w.account_audit_details, self.w.account_audit_output,
                        self.w.account_audit_filter, self.w.account_master_refresh_button,
                        self.w.account_audit_open_home_button, *self.w.account_audit_decision_buttons):
            self.assertTrue(self.wrapper.legacy_page.isAncestorOf(control), control.objectName())
        cards = [c for c in self.wrapper.legacy_page.findChildren(QFrame) if c.property('legacySectionCard')]
        self.assertTrue(cards and all(c.property('legacyGeometryPolished') for c in cards))

    def test_drawer_is430_beside_the_original_nine_column48px_table(self):
        self.report()
        self.choose(0)
        table = self.w.account_audit_table
        self.assertTrue(self.p.drawer.isVisible())
        self.assertEqual(self.p.drawer.width(), 430)
        self.assertEqual(table.model().columnCount(), 9)
        self.assertEqual(table.verticalHeader().defaultSectionSize(), 48)
        self.assertEqual(table.model().headerData(1, Qt.Orientation.Horizontal), "主档备注 / 主页 URL")
        self.assertEqual(table.model().data(table.model().index(0, 1), Qt.ItemDataRole.TextAlignmentRole), Qt.AlignmentFlag.AlignCenter)
        self.assertGreater(self.p.drawer.geometry().left(), self.p.main.geometry().left())
        self.assert_footer_in_viewport()

    def test_table_scroll_and_long_receipt_keep_footer_in_viewport(self):
        self.report(300)
        self.choose(0)
        before = self.p.footer.geometry()
        empty_receipt_height = self.p.receipt.height()
        self.w.account_audit_output.setPlainText('\n'.join(f'SYNTHETIC receipt {i}' for i in range(500)))
        self.w.account_audit_table.scrollToBottom()
        self.app.processEvents()
        self.assertGreater(self.p.receipt.height(), empty_receipt_height)
        expected = before.translated(0, empty_receipt_height - self.p.receipt.height())
        self.assertEqual(self.p.footer.geometry(), expected)
        populated_footer = self.p.footer.geometry()
        self.w.account_audit_output.append('SYNTHETIC additional receipt')
        self.app.processEvents()
        self.assertEqual(self.p.footer.geometry(), populated_footer)
        self.assertGreater(self.w.account_audit_output.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.w.account_audit_table.verticalScrollBar().maximum(), 0)
        self.assert_footer_in_viewport()

    def test_close_and_reopen_drawer_preserve_selection_and_pending(self):
        self.report()
        self.pending()
        self.choose(0, 1)
        pending = dict(self.w._account_audit_decisions)
        self.p.close_button.click()
        self.assertFalse(self.p.drawer.isVisible())
        self.assertEqual(len(self.w.account_audit_table.selectionModel().selectedRows()), 2)
        self.p.reopen.click()
        self.assertTrue(self.p.drawer.isVisible())
        self.assertEqual(self.w._account_audit_decisions, pending)

    def test_multi_selection_explains_first_detail_and_all_selected_actions(self):
        self.report()
        self.choose(0, 2)
        self.assertEqual(self.p.detail_number.text(), 'A1')
        self.assertIn('2 行', self.p.context.text())
        self.assertIn('所有选中行', self.p.context.text())
        self.assertFalse(self.w.account_audit_open_home_button.isEnabled())

    def test_density_theme_switch_preserves_state_and48px_rows(self):
        self.report()
        self.choose(0)
        controls = (self.w.account_audit_refresh_button, self.w.account_audit_error_threshold,
                    self.w.account_audit_search, self.p.filters[0], self.w.account_audit_apply_button)
        before = [c.font().family() for c in controls]
        for width, height in ((1279, 32), (1280, 40), (2560, 40)):
            self.w.resize(width, 1400)
            self.app.processEvents()
            for mode in (ThemeMode.DARK, ThemeMode.LIGHT):
                self.w._modern_theme.set_mode(mode)
                self.app.processEvents()
                self.assertEqual([c.height() for c in controls], [height] * len(controls))
                self.assertEqual([c.font().family() for c in controls], before)
                self.assertEqual(self.w.account_audit_table.verticalHeader().defaultSectionSize(), 48)
                self.assertEqual(self.p.drawer.width(), 430)
                self.assert_footer_in_viewport()
        self.assertEqual(self.p.detail_number.text(), 'A1')

    def test_outer_canvas_tracks_viewport_and_results_scroll_horizontally(self):
        self.report()
        self.choose(0)
        viewport = self.wrapper.scroll.viewport()
        for width in (1680, 1279, 2560):
            self.w.resize(width, 1400)
            self.app.processEvents()
            self.assertEqual(self.wrapper.scroll.widget().width(), viewport.width())
            self.assert_footer_in_viewport()
            self.assertTrue(viewport.rect().contains(self.p.footer.mapTo(viewport, self.p.footer.rect().bottomRight())))
            self.assertEqual(self.p.drawer.width(), 430)
            if width == 1279:
                bar = self.p.body_scroll.horizontalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(bar.maximum())
                self.app.processEvents()
                inner = self.p.body_scroll.viewport()
                self.assertTrue(inner.rect().contains(self.p.drawer.mapTo(inner, self.p.drawer.rect().topRight())))

    def test_no_audit_polling_timer_and_empty_status_hides_immediately(self):
        self.assertFalse(self.wrapper.legacy_page.findChildren(QTimer))
        self.w.account_audit_progress.clear()
        self.w.account_audit_warnings.clear()
        self.p.sync()
        self.assertTrue(self.w.account_audit_progress.isHidden())
        self.assertTrue(self.w.account_audit_warnings.isHidden())
        self.w._account_audit_progressed('SYNTHETIC progress')
        self.assertFalse(self.w.account_audit_progress.isHidden())

    def test_protected_apply_and_clear_roles_do_not_restyle_queue(self):
        self.assertEqual(self.w.account_audit_apply_button.property('legacyRole'), 'protected')
        self.assertEqual(self.w.queue_run_button.property('legacyRole'), 'primary')
        self.assertEqual(self.w.account_audit_filter.count(), 6)
        self.assertTrue(self.w.account_audit_filter.isHidden())

    def test_hidden_filter_has_no_visible_focus_target_and_new_controls_are_in_root(self):
        self.assertFalse(self.w.account_audit_filter.isVisible())
        for control in (*self.p.filters, self.p.reopen, self.p.close_button):
            self.assertTrue(self.wrapper.legacy_page.isAncestorOf(control))
            self.assertNotEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
