import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid
from douk_manager.ui.pages.overview_presentation import composition
from douk_manager.ui.widgets.metric_card import MetricCard
from douk_manager.ui.widgets.overview_charts import DonutChart, composition_status_color
from douk_manager.ui.widgets.overview_details import OverviewLegend, attention_row
from tests.test_overview_local_presentation import sample


class OverviewLocalWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = QWidget()
        self.root.resize(800, 600)
        self.card = MetricCard("计划账号", parent=self.root)
        self.card.move(20, 20)
        self.card.set_explanation("计划账号", "同一次任务的计划数。", "依据：任务日志。")
        self.root.show()
        self.app.processEvents()

    def tearDown(self):
        self.card.help_button.close_help()
        self.root.close()
        self.root.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_hover_focus_pin_and_escape(self):
        button = self.card.help_button
        QTest.mouseMove(button, QPoint(8, 8))
        self.app.processEvents()
        self.assertIsNotNone(button.popup)
        button.setFocus()
        button.click()
        self.assertTrue(button.pinned)
        self.assertIs(button.popup.parentWidget(), self.root)
        QTest.keyClick(button, Qt.Key.Key_Escape)
        self.assertIsNone(button.popup)

    def test_outside_click_and_page_hide_close_pinned_help(self):
        button = self.card.help_button
        button.click()
        QTest.mouseClick(self.root, Qt.MouseButton.LeftButton, pos=QPoint(700, 550))
        self.assertIsNone(button.popup)
        button.click()
        self.root.hide()
        self.assertIsNone(button.popup)

    def test_wheel_closes_help_and_dispose_has_no_detached_popup(self):
        button = self.card.help_button
        button.click()
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        self.app.sendEvent(self.root, QWheelEvent(QPointF(700, 500), QPointF(700, 500), QPoint(), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertIsNone(button.popup)
        button.click()
        popup = button.popup
        self.card.hide()
        self.assertIsNone(button.popup)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(popup))
        other = MetricCard("失败账号", parent=self.root)
        other.set_explanation("失败账号", "原口径。", "任务日志。")
        other.show()
        other.help_button.click()
        detached = other.help_button.popup
        other.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(detached))

    def test_legend_columns_share_real_header_axes_and_stable_colors(self):
        legend = OverviewLegend(self.root)
        legend.set_presentation(composition(sample()), composition_status_color)
        legend.move(330, 20)
        legend.show()
        self.app.processEvents()
        self.assertEqual(legend.width(), 440)
        self.assertEqual(legend.height(), 31 + 6 * 40 + 34)
        self.assertEqual([row.mapTo(legend, QPoint()).y() for row in legend.rows],
                         [31 + 40 * index for index in range(6)])
        for row in legend.rows:
            self.assertEqual(row.height(), 40)
            self.assertEqual(row.mark.color, composition_status_color(row.entry.key))
            for column in (1, 2, 3):
                self.assertEqual(row.cells[column].mapTo(legend, QPoint()).x(),
                                 legend.header_cells[column].mapTo(legend, QPoint()).x())
        self.assertEqual(tuple(DonutChart._COLOURS[:6]), tuple(composition_status_color(row.entry.key) for row in legend.rows))

    def test_unavailable_rows_readable_but_do_not_request_jump(self):
        legend = OverviewLegend(self.root)
        legend.set_presentation(composition(sample(details_complete=False)), composition_status_color)
        seen = []
        legend.statusRequested.connect(seen.append)
        for row in legend.rows:
            self.assertTrue(row.isEnabled())
            row.click()
        self.assertEqual(seen, [])
        self.assertEqual(legend.rows[0].count_label.text(), "960")

    def test_dual_status_is_two_visible_channels(self):
        row = attention_row(self.root, 7, "处理异常", composition_status_color("error"), True, "#946200")
        row.move(20, 200)
        row.show()
        self.app.processEvents()
        from PySide6.QtWidgets import QLabel
        texts = [item.text() for item in row.findChildren(QLabel) if item.isVisible()]
        self.assertIn("A7", texts)
        self.assertIn("处理异常", texts)
        self.assertIn("附加异常", texts)
