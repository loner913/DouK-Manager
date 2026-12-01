import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget
from douk_manager.ui.pages.feature_reflow import FeatureReflowError
from douk_manager.ui.pages.legacy_page import ModernLegacyPage
from tests.test_phase5_explicit_button_roles import make_task_page


class VisibleReflowFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_shape_failure_is_visible_and_original_action_remains_usable(self):
        page = QWidget(); box = QVBoxLayout(page); original = QPushButton('原入口'); box.addWidget(original)
        calls = []; original.clicked.connect(lambda: calls.append('original'))
        wrapper = ModernLegacyPage(page, slug='account-task', title='账号任务', subtitle='')
        wrapper.resize(1100, 700); wrapper.show(); self.app.processEvents()
        self.assertIsInstance(wrapper.layout_reflow_error, FeatureReflowError)
        self.assertTrue(wrapper.reflow_warning.isVisible())
        self.assertIs(box.itemAt(0).widget(), original)
        self.assertTrue(original.isVisible()); original.click()
        self.assertEqual(calls, ['original'])
        self.assertIn('expected >= 5, got 1', wrapper.reflow_reason.toPlainText())
        self.assertTrue(wrapper.reflow_reason.isHidden())
        wrapper.close()

    def test_long_error_is_plain_text_and_has_bounded_scrollable_details(self):
        page = QWidget(); box = QVBoxLayout(page); box.addWidget(QPushButton('原入口'))
        raw = '<b>形状差异 & 原文</b>\n' * 350
        with patch('douk_manager.ui.pages.legacy_page.reflow_feature_page', side_effect=FeatureReflowError(raw)):
            wrapper = ModernLegacyPage(page, slug='account-task', title='账号任务', subtitle='')
        wrapper.resize(1100, 700); wrapper.show(); wrapper.reflow_reason_button.click(); self.app.processEvents()
        self.assertEqual(wrapper.reflow_reason.toPlainText(), 'FeatureReflowError: ' + raw)
        self.assertTrue(wrapper.reflow_reason.isReadOnly())
        self.assertLessEqual(wrapper.reflow_reason.height(), 240)
        self.assertGreater(wrapper.reflow_reason.verticalScrollBar().maximum(), 0)
        self.assertTrue(wrapper.legacy_page.isVisible())
        wrapper.close()

    def test_reason_toggle_is_keyboard_reachable_and_reversible(self):
        page = QWidget(); box = QVBoxLayout(page); box.addWidget(QPushButton('原入口'))
        wrapper = ModernLegacyPage(page, slug='account-task', title='账号任务', subtitle='')
        wrapper.resize(1100, 700); wrapper.show(); self.app.processEvents()
        button = wrapper.reflow_reason_button
        self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        button.setFocus(); QTest.keyClick(button, Qt.Key.Key_Space); self.app.processEvents()
        self.assertTrue(wrapper.reflow_reason.isVisible())
        QTest.keyClick(button, Qt.Key.Key_Space); self.app.processEvents()
        self.assertTrue(wrapper.reflow_reason.isHidden())
        self.assertEqual(button.text(), '查看原因')
        wrapper.close()

    def test_normal_profile_has_no_warning_or_extra_band(self):
        owner, page, calls = make_task_page()
        wrapper = ModernLegacyPage(page, slug='account-task', title='账号任务', subtitle='')
        self.assertIsNone(wrapper.layout_reflow_error)
        self.assertIsNone(wrapper.findChild(QWidget, 'modernReflowWarning'))
        self.assertEqual(wrapper.layout().count(), 2)
        wrapper.close()
