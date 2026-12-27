import unittest
from unittest.mock import Mock

from PySide6.QtCore import QPoint
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QLineEdit

from douk_manager.ui.pages.legacy_page import mark_legacy_descendants
from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window
from tests.test_master_earliest_service import master_fixture
from douk_manager.core.settings_tasks import EarliestRule
from tests.test_phase3_dark_color_scope import contrast


class AccountTaskPageLayoutTests(unittest.TestCase):
    def test_invalid_task_date_is_bold_red_until_edited_in_both_themes(self):
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            mode = window.task_earliest_mode
            mode.setCurrentIndex(mode.findData('custom'))
            field = window.task_earliest_value
            field.setText('2026-11-16')
            window._preview_task()
            hint = window.task_date_error
            for theme in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(theme)
                QApplication.processEvents()
                self.assertTrue(hint.isVisible())
                self.assertIn('2026/11/16', hint.text())
                self.assertTrue(hint.font().bold())
                color = hint.palette().color(QPalette.ColorRole.WindowText)
                self.assertGreater(color.red(), max(color.green(), color.blue()))
                self.assertGreaterEqual(contrast(color.name(), window._modern_theme.palette.surface), 4.5)
            field.setText('2026/11/16')
            self.assertTrue(hint.isHidden())

    def test_real_owner_hint_and_impact_fit_content_and_status_text_has_theme_contrast(self):
        with master_fixture() as (_paths, service):
            p = service.preview_master_earliest('A1-A5,A8-A90', EarliestRule.from_text('7'))
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            window.controller.preview_master_earliest = Mock(return_value=p)
            window.master_expression.setText(p.expression)
            window.controller.generate_quick_task_name = Mock(return_value='A1-A1724_智能跳过3D_生成于20261101')
            window.task_quick_name_button.click()
            window.master_earliest_mode.setCurrentIndex(window.master_earliest_mode.findData('custom'))
            window.master_earliest_value.setText('7')
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                for width, control_height in ((2560, 40), (1200, 32)):
                    window.resize(width, 1400)
                    window._preview_master_earliest()
                    for _ in range(12): QApplication.processEvents()
                    name_bottom = window.task_name.mapTo(window, QPoint(0, window.task_name.height())).y()
                    hint_top = window.task_name_hint.mapTo(window, QPoint(0, 0)).y()
                    self.assertLessEqual(name_bottom, hint_top)
                    label = window.master_earliest_summary
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    bottom = label.mapTo(window, QPoint(0, label.height())).y()
                    self.assertLessEqual(bottom, window.master_preview_button.mapTo(window, QPoint(0, 0)).y())
                    scope = window.master_earliest_card.findChild(QLabel, 'masterEarliestScope')
                    card = window.master_earliest_card.parentWidget()
                    self.assertGreaterEqual(scope.height(), scope.heightForWidth(scope.width()))
                    self.assertLessEqual(window.master_preview_button.mapTo(card, QPoint(0, window.master_preview_button.height())).y(),
                        scope.mapTo(card, QPoint(0, 0)).y())
                    self.assertLessEqual(scope.mapTo(card, QPoint(0, scope.height())).y(), card.height())
                    self.assertIn('按 URL：有 URL 79', label.text())
                    self.assertEqual(window.task_quick_name_button.height(), control_height)
                    self.assertEqual(window.master_preview_button.height(), control_height)
                    self.assertGreater(window.task_output.height(), 350)
                    for tone in ('success', 'warning', 'danger'):
                        window._master_earliest_message('实际状态文字', tone)
                        for _ in range(3): QApplication.processEvents()
                        color = label.palette().color(QPalette.ColorRole.WindowText).name()
                        self.assertGreaterEqual(contrast(color, window._modern_theme.palette.surface), 4.5)

    def test_explicit_master_card_is_before_original_output_and_instances_are_unique(self):
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            page = window.modern_feature_pages['account-task'].legacy_page
            self.assertIsNone(window.modern_feature_pages['account-task'].layout_reflow_error)
            cards = [frame for frame in page.findChildren(QFrame) if frame.property('legacySectionCard')]
            titles = [next(label.text() for label in frame.findChildren(QLabel) if label.property('legacySectionTitle')) for frame in cards]
            self.assertEqual(titles, ['任务配置', '任务操作', '主档 earliest', '预览与执行结果'])
            self.assertFalse(hasattr(window, 'task_persist_master'))
            self.assertEqual(len(window.task_form_buttons), 4)
            for control in (window.task_name, window.task_expression, window.master_expression, window.master_earliest_value):
                self.assertEqual(sum(item is control for item in page.findChildren(QLineEdit)), 1)
            self.assertTrue(cards[2].isAncestorOf(window.master_expression))
            self.assertTrue(cards[3].isAncestorOf(window.task_output))

    def test_new_write_keeps_protected_role_even_after_whole_window_marking(self):
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            original_roles = [(button, button.property('legacyRole')) for button in window.task_form_buttons]
            mark_legacy_descendants(window)
            self.assertEqual(window.master_persist_button.property('legacyRole'), 'protected')
            self.assertEqual(window.master_preview_button.property('legacyRole'), 'secondary')
            self.assertEqual(window.task_quick_name_button.property('legacyRole'), 'secondary')
            self.assertEqual([(button, button.property('legacyRole')) for button in window.task_form_buttons], original_roles)

    def test_new_ordinary_controls_follow_existing_40_32_density_in_both_themes(self):
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('账号任务')
            controls = (window.task_quick_name_button, window.master_preview_button,
                window.master_persist_button, window.master_expression, window.master_earliest_mode)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                for width, height in ((2560, 40), (1200, 32)):
                    window.resize(width, 1400)
                    for _ in range(8): QApplication.processEvents()
                    for control in controls:
                        self.assertEqual(control.height(), height)
                        self.assertGreater(control.width(), 0)
                    self.assertEqual(window.master_persist_button.property('legacyRole'), 'protected')
