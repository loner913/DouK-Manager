from __future__ import annotations

import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window


class EqualHeightPageCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        context = overview_window(populate=False)
        self.w = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        for timer in self.w.findChildren(QTimer):
            timer.stop()
        self.w.resize(2560, 1400)

    def settle(self):
        for _ in range(12):
            self.app.processEvents()

    def page(self, label):
        self.w.navigate_to_page_label(label)
        self.settle()
        slug = self.w._PAGE_SLUGS[label]
        self.assertIsNone(self.w.modern_feature_pages[slug].layout_reflow_error)
        return self.w._collector_page_presenter if label == '账号采集' else self.w._post_page_presenter

    def assert_row(self, left, right, following):
        origin = left.parentWidget()
        a = left.mapTo(origin, left.rect().topLeft())
        b = right.mapTo(origin, right.rect().topLeft())
        self.assertEqual(a.y(), b.y())
        self.assertEqual(left.height(), right.height())
        self.assertGreater(right.x(), left.x() + left.width())
        bottom = left.mapTo(following.parentWidget(), left.rect().bottomLeft()).y()
        self.assertGreater(following.y(), bottom)
        self.assertEqual(left.minimumHeight(), 0)
        self.assertEqual(right.minimumHeight(), 0)
        return left.height()

    def test_collector_folds_stay_equal_and_return_to_collapsed_height(self):
        p = self.page('账号采集')
        row = lambda: self.assert_row(p.service_card, p.script_card, p.receipt_card)
        baseline = row()
        export_y = p.export.mapTo(p.script_card, p.export.rect().topLeft()).y()
        p.paths.setText('合成写入位置：' + '/synthetic/accounts/' * 8)
        p.output.setPlainText('\n'.join(f'合成服务日志 {i}' for i in range(180)))
        for _ in range(2):
            for path_open, output_open in ((True, False), (True, True), (False, True), (False, False)):
                p.path_fold.toggle.setChecked(path_open)
                p.output_fold.toggle.setChecked(output_open)
                self.settle()
                current = row()
                self.assertEqual(p.export.mapTo(p.script_card, p.export.rect().topLeft()).y(), export_y)
                self.assertEqual(p.start.height(), 40)
                if output_open:
                    self.assertGreater(current, baseline)
                    self.assertLessEqual(p.output.height(), 216)
                    self.assertGreater(p.output.verticalScrollBar().maximum(), 0)
            self.assertEqual(row(), baseline)

    def test_post_either_or_both_folds_stay_equal_and_shrink_back(self):
        p = self.page('截图与索引')
        row = lambda: self.assert_row(p.archive_card, p.index_card, p.test_card)
        for fold in (p.archive_fold, p.index_fold):
            fold.output.setPlainText('\n'.join(f'合成维护反馈 {i}' for i in range(180)))
            fold.show()
        self.settle()
        baseline = row()
        archive_y = p.archive.mapTo(p.archive_card, p.archive.rect().topLeft()).y()
        for _ in range(2):
            for a, b in ((True, False), (True, True), (False, True), (False, False)):
                p.archive_fold.toggle.setChecked(a)
                p.index_fold.toggle.setChecked(b)
                self.settle()
                current = row()
                self.assertEqual(p.archive.mapTo(p.archive_card, p.archive.rect().topLeft()).y(), archive_y)
                if a or b:
                    self.assertGreater(current, baseline)
                for fold, opened in ((p.archive_fold, a), (p.index_fold, b)):
                    if opened:
                        self.assertLessEqual(fold.output.height(), 216)
                        self.assertGreater(fold.output.verticalScrollBar().maximum(), 0)
            self.assertEqual(row(), baseline)

    def test_collector_wrap_theme_and_density_recompute_the_same_row(self):
        p = self.page('账号采集')
        p.paths.setText('合成路径说明 /synthetic/accounts/ ' * 32)
        p.path_fold.toggle.setChecked(True)
        p.output_fold.toggle.setChecked(True)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for width, height in ((2560, 40), (1279, 32), (2560, 40)):
                self.w.resize(width, 1000)
                self.settle()
                self.assert_row(p.service_card, p.script_card, p.receipt_card)
                self.assertEqual(p.start.height(), height)
                self.assertLessEqual(p.output.height(), 216)

    def test_post_wrap_theme_density_and_return_from_expansion(self):
        p = self.page('截图与索引')
        p.index_boundary.setText('合成索引边界与源文件只读说明。 ' * 24)
        p.index_fold.output.setPlainText('合成反馈\n' * 180)
        p.index_fold.show()
        p.index_fold.toggle.setChecked(True)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for width, height in ((2560, 40), (1279, 32), (2560, 40)):
                self.w.resize(width, 1000)
                self.settle()
                self.assert_row(p.archive_card, p.index_card, p.test_card)
                self.assertEqual(p.archive.height(), height)
                self.assertLessEqual(p.index_fold.output.height(), 216)
        expanded = p.archive_card.height()
        p.index_fold.toggle.setChecked(False)
        self.settle()
        self.assert_row(p.archive_card, p.index_card, p.test_card)
        self.assertLess(p.archive_card.height(), expanded)
