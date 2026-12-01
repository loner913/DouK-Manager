from contextlib import contextmanager
from pathlib import Path
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QStyleOptionViewItem

from douk_manager.gui import TaskTemplateList
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.widgets.task_template_delegate import TaskTemplateDelegate


class TaskTemplateAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def view(self, mode=ThemeMode.LIGHT):
        view = TaskTemplateList()
        view._modern_theme = ThemeManager(mode=mode, parent=view)
        view.resize(700, 220)
        for n in range(3):
            item = QListWidgetItem(f'【已勾选】 模板_A{n+1}.json' if n != 1 else '【未勾选】 模板_A2.json')
            item.setCheckState(Qt.CheckState.Unchecked if n == 1 else Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, str(Path(f'template_A{n+1}.json')))
            view.addItem(item)
        view.show()
        self.app.processEvents()
        try: yield view
        finally:
            view.hide(); view.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @staticmethod
    def states(view): return [view.item(n).checkState() for n in range(view.count())]

    @staticmethod
    def near(color, expected):
        return all(abs(a-b) < 8 for a, b in zip(color.getRgb()[:3], QColor(expected).getRgb()[:3]))

    def test_delegate_is_local_to_the_task_list(self):
        with self.view() as view:
            other = QListWidget()
            try:
                self.assertIsInstance(view.itemDelegate(), TaskTemplateDelegate)
                self.assertNotIsInstance(other.itemDelegate(), TaskTemplateDelegate)
            finally: other.deleteLater()

    def test_regular_rows_are_34_pixels_with_separated_16_pixel_indicators(self):
        with self.view() as view:
            rects = [view.visualItemRect(view.item(n)) for n in range(3)]
            self.assertEqual([r.height() for r in rects], [34, 34, 34])
            self.assertEqual(rects[1].top() - rects[0].top(), 34)
            self.assertGreaterEqual(rects[1].top() - rects[0].top() - 16, 18)

    def assert_tick(self, view, blue):
        image = view.viewport().grab().toImage()
        rect = view.visualItemRect(view.item(0))
        pixels = [image.pixelColor(x, y) for x in range(rect.left()+14, rect.left()+27)
            for y in range(rect.center().y()-6, rect.center().y()+7)]
        self.assertGreater(sum(self.near(c, blue) for c in pixels), 70)
        self.assertGreater(sum(all(v > 240 for v in c.getRgb()[:3]) for c in pixels), 5)
        rect = view.visualItemRect(view.item(1))
        pixels = [image.pixelColor(x, y) for x in range(rect.left()+15, rect.left()+25)
            for y in range(rect.center().y()-4, rect.center().y()+5)]
        self.assertEqual(sum(self.near(c, blue) for c in pixels), 0)

    def test_light_checked_box_contains_a_visible_white_tick(self):
        with self.view() as view: self.assert_tick(view, '#0B5FD8')

    def test_dark_checked_box_contains_a_visible_white_tick(self):
        with self.view(ThemeMode.DARK) as view: self.assert_tick(view, '#3287FF')

    def test_theme_change_repaints_using_the_current_palette_without_touching_checks(self):
        with self.view() as view:
            states = self.states(view)
            self.assert_tick(view, '#0B5FD8')
            view._modern_theme.set_mode(ThemeMode.DARK)
            view.viewport().update()
            self.app.processEvents()
            self.assert_tick(view, '#3287FF')
            self.assertEqual(self.states(view), states)

    def test_current_unchecked_row_has_its_own_highlight_without_becoming_checked(self):
        with self.view() as view:
            view.setCurrentRow(1)
            self.app.processEvents()
            image = view.viewport().grab().toImage()
            rect = view.visualItemRect(view.item(1))
            self.assertTrue(self.near(image.pixelColor(rect.right()-20, rect.center().y()), '#EAF3FF'))
            self.assertTrue(self.near(image.pixelColor(rect.left()+1, rect.center().y()), '#0B5FD8'))
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Unchecked)

    def test_clicking_text_still_highlights_and_toggles_the_entire_row(self):
        with self.view() as view:
            point = view.visualItemRect(view.item(1)).center()
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(view.currentRow(), 1)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Checked)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Unchecked)

    def test_clicking_the_checkbox_does_not_toggle_twice(self):
        with self.view() as view:
            rect = view.visualItemRect(view.item(1))
            point = QPoint(rect.left()+20, rect.center().y())
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Checked)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Unchecked)

    def test_drag_started_in_the_text_area_still_checks_and_unchecks_the_range(self):
        with self.view() as view:
            for n in range(view.count()): view.item(n).setCheckState(Qt.CheckState.Unchecked)
            start = view.visualItemRect(view.item(0)).center()
            end = view.visualItemRect(view.item(2)).center()
            for target in (Qt.CheckState.Checked, Qt.CheckState.Unchecked):
                QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
                QTest.mouseMove(view.viewport(), end, delay=10)
                QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
                self.assertEqual(self.states(view), [target] * 3)

    def test_keyboard_current_row_navigation_preserves_checks(self):
        with self.view() as view:
            view.setCurrentRow(0)
            states = self.states(view)
            QTest.keyClick(view, Qt.Key.Key_Down)
            self.assertEqual(view.currentRow(), 1)
            self.assertEqual(self.states(view), states)

    def test_space_keeps_the_original_checkbox_keyboard_behavior(self):
        with self.view() as view:
            view.setCurrentRow(1)
            QTest.keyClick(view, Qt.Key.Key_Space)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Checked)
            QTest.keyClick(view, Qt.Key.Key_Space)
            self.assertEqual(view.item(1).checkState(), Qt.CheckState.Unchecked)

    def test_long_name_model_path_and_font_remain_unchanged_after_paint(self):
        with self.view() as view:
            text = '【已勾选】 ' + '很长的原始模板名称_' * 30 + '.json'
            view.item(0).setText(text)
            path = view.item(0).data(Qt.ItemDataRole.UserRole)
            font = view.font()
            view.resize(200, 220)
            self.app.processEvents()
            view.viewport().grab()
            self.assertEqual(view.item(0).text(), text)
            self.assertEqual(view.item(0).data(Qt.ItemDataRole.UserRole), path)
            self.assertEqual(view.font(), font)

    def test_painter_state_and_pixels_outside_the_row_are_preserved(self):
        with self.view() as view:
            image = QImage(300, 80, QImage.Format.Format_ARGB32)
            image.fill(QColor('#FF00FF'))
            painter = QPainter(image)
            painter.setPen(QPen(QColor('#00FF00'), 3))
            before_pen = painter.pen()
            option = QStyleOptionViewItem()
            option.rect = QRect(30, 10, 200, 34)
            option.font = view.font()
            option.widget = view
            view.itemDelegate().paint(painter, option, view.model().index(0, 0))
            self.assertEqual(painter.pen(), before_pen)
            self.assertFalse(painter.hasClipping())
            painter.end()
            for point in ((29, 20), (231, 20), (60, 9), (60, 45)):
                self.assertEqual(image.pixelColor(*point).name(), '#ff00ff')
