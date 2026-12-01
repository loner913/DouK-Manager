from types import SimpleNamespace
import unittest

from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSpinBox, QVBoxLayout, QWidget
from douk_manager.ui.pages.account_task_page import build_account_task_page
from douk_manager.ui.pages.legacy_page import ModernLegacyPage, mark_legacy_descendants
from douk_manager.ui.widgets.buttons import declare_button_role


def make_task_page():
    calls = []
    def spin(low, high, value):
        widget = QSpinBox(); widget.setRange(low, high); widget.setValue(value)
        return widget
    def earliest():
        widget = QComboBox()
        widget.addItem('保持原值', 'keep'); widget.addItem('设置数字/日期/文本', 'set'); widget.addItem('清空', 'clear')
        return widget
    owner = SimpleNamespace(_spin=spin, _earliest_combo=earliest)
    for name in ('_preview_task', '_create_task_template', '_create_and_activate_task', '_create_activate_start',
                 '_generate_quick_task_name', '_preview_master_earliest', '_persist_master_earliest', '_master_earliest_input_changed'):
        setattr(owner, name, lambda *args, action=name: calls.append(action))
    return owner, build_account_task_page(owner), calls


class ExplicitButtonRoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_caption_rename_keeps_role_and_original_signal(self):
        page = QWidget(); box = QVBoxLayout(page)
        button = declare_button_role(QPushButton('开始下载'), 'secondary')
        box.addWidget(button); calls = []; button.clicked.connect(lambda: calls.append('original'))
        mark_legacy_descendants(page)
        button.setText('永久删除并应用')
        mark_legacy_descendants(page); button.click()
        self.assertEqual(button.property('legacyRole'), 'secondary')
        self.assertEqual(calls, ['original'])
        page.close()

    def test_task_group_has_reviewed_primary_and_original_actions(self):
        owner, page, calls = make_task_page()
        original = tuple(owner.task_form_buttons)
        wrapper = ModernLegacyPage(page, slug='account-task', title='账号任务', subtitle='')
        self.assertIsNone(wrapper.layout_reflow_error)
        self.assertEqual([b.property('legacyRole') for b in original], ['secondary', 'secondary', 'secondary', 'primary'])
        self.assertEqual(tuple(owner.task_form_buttons), original)
        calls.clear()
        for button in original: button.click()
        self.assertEqual(calls, ['_preview_task', '_create_task_template', '_create_and_activate_task', '_create_activate_start'])
        self.assertEqual(owner.master_persist_button.property('legacyRole'), 'protected')
        self.assertFalse(owner.master_persist_button.isEnabled())
        wrapper.close()

    def test_dynamic_protected_and_danger_roles_survive_remarking(self):
        root = QWidget(); box = QVBoxLayout(root)
        button = declare_button_role(QPushButton('状态会变化'), 'primary'); box.addWidget(button)
        identity = id(button)
        for role in ('secondary', 'protected', 'danger', 'tertiary', 'primary'):
            declare_button_role(button, role); mark_legacy_descendants(root)
            self.assertEqual(button.property('legacyRole'), role)
            self.assertEqual(id(button), identity)
        root.close()


    def test_overview_legacy_role_controls_color_and_compat_metadata_does_not(self):
        from douk_manager.ui.pages.overview_page import ModernOverviewPage
        from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            root = QWidget(); root.setObjectName('modernRoot'); root.setProperty('modernUi', True)
            row = QVBoxLayout(root)
            button = ModernOverviewPage._action_button('合成显示操作', 'primary')
            row.addWidget(button); root.setStyleSheet(ThemeManager(mode).stylesheet())
            root.resize(600, 140); root.show(); self.app.processEvents()
            def background():
                button.style().unpolish(button); button.style().polish(button)
                self.app.processEvents()
                image = button.grab().toImage()
                return image.pixelColor(10, image.height() // 2).name()
            self.assertEqual(button.property('legacyRole'), 'primary')
            self.assertTrue(button.property('overviewButton'))
            primary = background()
            button.setProperty('overviewAction', 'secondary')
            self.assertEqual(background(), primary)
            declare_button_role(button, 'secondary')
            secondary = background()
            self.assertNotEqual(secondary, primary)
            button.setProperty('overviewAction', 'primary')
            self.assertEqual(background(), secondary)
            self.assertNotIn('[overviewAction=', ThemeManager(mode).stylesheet())
            root.close()
