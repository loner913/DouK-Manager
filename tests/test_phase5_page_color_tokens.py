from types import SimpleNamespace
import unittest

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QTableWidget, QTableWidgetItem
from douk_manager.ui.pages.download_results_page import _ResultSelectionDelegate
from douk_manager.ui.theme.readability import feature_readability_stylesheet
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME, PageColors


class PageColorTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_selected_result_cells_keep_exact_accepted_light_dark_backgrounds(self):
        for mode, expected in [('light', '#CFE2FF'), ('dark', '#234D78')]:
            view = QTableWidget(1, 1)
            view._modern_theme = SimpleNamespace(mode=SimpleNamespace(value=mode))
            view.setItem(0, 0, QTableWidgetItem('A1'))
            delegate = _ResultSelectionDelegate(view)
            option = QStyleOptionViewItem(); option.rect = QRect(0, 0, 240, 40)
            option.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Selected
            image = QPixmap(240, 40); image.fill(QColor('magenta'))
            painter = QPainter(image)
            try: delegate.paint(painter, option, view.model().index(0, 0))
            finally: painter.end()
            self.assertEqual(image.toImage().pixelColor(200, 20).name().upper(), expected)
            view.close()

    def test_existing_warning_values_and_new_failure_styles_are_theme_bound(self):
        self.assertEqual((PageColors.AUDIT_WARNING_TEXT, PageColors.AUDIT_WARNING_BACKGROUND, PageColors.AUDIT_WARNING_BORDER), ('#92400e', '#fffbeb', '#fde68a'))
        self.assertEqual((PageColors.INFORMATION_BACKGROUND_LIGHT, PageColors.INFORMATION_BACKGROUND_DARK), ('#EAF3FF', '#173457'))
        for palette in (LIGHT_THEME, DARK_THEME):
            stylesheet = feature_readability_stylesheet(palette)
            self.assertIn('QFrame#modernReflowWarning', stylesheet)
            self.assertIn('QPlainTextEdit#modernReflowReason', stylesheet)
            self.assertIn(palette.text_primary, stylesheet)
            self.assertIn(palette.surface, stylesheet)
