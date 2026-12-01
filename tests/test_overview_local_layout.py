from dataclasses import replace
import unittest

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
from douk_manager.ui.pages.overview_presentation import composition
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window


class OverviewLocalLayoutTests(unittest.TestCase):
    def test_light_dark_axes_fixed_chart_and_existing_font_sizes(self):
        with overview_window() as window:
            page = window.modern_overview
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                QApplication.processEvents()
                self.assertEqual(page.donut_chart.size().width(), 236)
                self.assertEqual(page.composition_legend.width(), 440)
                self.assertLessEqual(abs(page.composition_card.title.y() - page.composition_legend.y()), 2)
                self.assertEqual(page.composition_legend.x() - page.donut_chart.geometry().right() - 1, 32)
                for row in page.composition_legend.rows:
                    for column in (1, 2, 3):
                        self.assertEqual(row.cells[column].mapTo(page.composition_legend, QPoint()).x(),
                                         page.composition_legend.header_cells[column].mapTo(page.composition_legend, QPoint()).x())
                self.assertEqual(page.metrics["planned"].value_label.font().pixelSize(), 30)
                self.assertEqual(page.composition_card.grab().toImage().pixelColor(8, 8).name().upper(),
                                 window._modern_theme.palette.surface.upper())
                if page.composition_card.width() >= page.composition_card.INLINE_MINIMUM:
                    self.assertEqual(page.composition_card.area.horizontalScrollBar().maximum(), 0)
                origin = page.composition_card.mapTo(window, QPoint())
                frame = window.grab().toImage()
                self.assertEqual(frame.pixelColor(origin.x()+1, origin.y()+1).rgba(),
                                 frame.pixelColor(origin.x()-2, origin.y()-2).rgba())

    def test_capacity_boundary_and_narrow_full_row_with_local_scroll(self):
        with overview_window() as window:
            page = window.modern_overview
            margins = page.layout.contentsMargins()
            boundary = (page.composition_card.INLINE_MINIMUM * 3
                        + 2 * page.analytics_grid.horizontalSpacing()
                        + margins.left() + margins.right()
                        + page.scroll.verticalScrollBar().sizeHint().width())
            self.assertFalse(page._composition_fits_inline(boundary - 1))
            self.assertTrue(page._composition_fits_inline(boundary))
            for width in (1680, 1100, 2530, 2560):
                window.resize(width, 900)
                QApplication.processEvents()
                index = page.analytics_grid.indexOf(page.composition_card)
                self.assertEqual(page.analytics_grid.getItemPosition(index)[0], 0 if width == 2560 else 1)
                self.assertEqual(page.composition_card.area.horizontalScrollBar().maximum(), 0)
                self.assertLessEqual(page.composition_card.width(), page.canvas.width())
                self.assertEqual(page.composition_legend.width(), 440)
            # A layout-owned widget is restored to its assigned width; use the
            # actual card alone to exercise the full-row-too-narrow fallback.
            from douk_manager.ui.widgets.overview_charts import DonutChart
            from douk_manager.ui.widgets.overview_details import OverviewCompositionCard
            card = OverviewCompositionCard(DonutChart)
            card.setFixedWidth(600)
            card.show()
            try:
                QApplication.processEvents()
                self.assertGreater(card.area.horizontalScrollBar().maximum(), 0)
            finally:
                card.close()
                card.deleteLater()

    def test_empty_partial_long_task_keep_diagnostics_and_help_inside_page(self):
        with overview_window() as window:
            page = window.modern_overview
            snapshot = page._completed
            diagnostic_parent = window.startup_details.parentWidget()
            page._set_composition_presentation(replace(snapshot, main_status_counts=tuple((s, None) for s, _ in snapshot.main_status_counts)))
            self.assertEqual(page.donut_chart._segments, ())
            self.assertTrue(all(not row.entry.enabled for row in page.composition_legend.rows))
            self.assertEqual(page.composition_legend.total_value.text(), "未知")
            page._set_composition_presentation(None)
            self.assertEqual(page.composition_legend.rows, [])
            page.subtitle.setText("长任务名称" * 40)
            page.metrics["planned"].help_button.click()
            popup = page.metrics["planned"].help_button.popup
            self.assertIs(popup.parentWidget(), page)
            self.assertLessEqual(popup.geometry().right(), page.width())
            self.assertLessEqual(popup.geometry().bottom(), page.height())
            self.assertIs(window.startup_details.parentWidget(), diagnostic_parent)
            page.metrics["planned"].help_button.close_help()
