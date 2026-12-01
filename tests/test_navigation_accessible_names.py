import unittest

from PySide6.QtGui import QAccessible
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from douk_manager.ui.shell.navigation import NavigationItem, NavigationSidebar, _ICON_BY_LABEL
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class NavigationAccessibleNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        items = tuple(NavigationItem(str(index), label, placement="bottom" if label == "设置" else "main")
                      for index, label in enumerate(_ICON_BY_LABEL))
        self.nav = NavigationSidebar(items)
        self.nav.resize(232, 1000)
        self.nav.show()
        self.app.processEvents()
        self.addCleanup(self.nav.deleteLater)
        self.addCleanup(self.nav.hide)

    def _assert_names(self):
        for route, button in self.nav._buttons.items():
            label = self.nav._items[route].label
            self.assertEqual(button.accessibleName(), label)
            interface = QAccessible.queryAccessibleInterface(button)
            self.assertIsNotNone(interface)
            self.assertEqual(interface.text(QAccessible.Text.Name), label)

    def test_expanded_routes_have_explicit_and_effective_names(self):
        self._assert_names()

    def test_collapsed_icons_keep_page_names_when_text_is_empty(self):
        self.nav.set_collapsed(True)
        self.app.processEvents()
        self.assertTrue(all(button.text() == "" for button in self.nav._buttons.values()))
        self._assert_names()

    def test_badge_digits_do_not_replace_effective_page_identity(self):
        self.nav.set_collapsed(True)
        self.nav.set_badge("观察名单", 2)
        self.app.processEvents()
        route = next(route for route, item in self.nav._items.items() if item.label == "观察名单")
        button = self.nav._buttons[route]
        self.assertEqual(button.text(), "2")
        self._assert_names()
        self.assertIn("待处理 2", QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Description))

    def test_fold_restore_and_badge_updates_keep_original_labels(self):
        for collapsed, count in ((True, 7), (False, 7), (True, 0), (False, 0)):
            self.nav.set_collapsed(collapsed)
            self.nav.set_badge("观察名单", count)
            self._assert_names()
            for route, button in self.nav._buttons.items():
                if not collapsed:
                    self.assertEqual(button.text(), self.nav._items[route].label)

    def test_click_signals_and_check_state_keep_original_route(self):
        spy = QSignalSpy(self.nav.route_requested)
        self.nav.set_collapsed(True)
        for index, (route, button) in enumerate(self.nav._buttons.items()):
            button.click()
            self.assertEqual(spy.count(), index + 1)
            self.assertEqual(spy.at(index), [route])
            self.assertTrue(button.isChecked())
        self._assert_names()

    def test_accessible_metadata_does_not_change_pixels_or_geometry(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.nav.setStyleSheet(ThemeManager(mode).stylesheet())
            for collapsed, count in ((False, 0), (True, 0), (True, 2)):
                self.nav.set_collapsed(collapsed)
                self.nav.set_badge("观察名单", count)
                for button in self.nav._buttons.values():
                    button.setAccessibleName("")
                self.app.processEvents()
                before = self.nav.grab().toImage()
                rects = [b.geometry().getRect() for b in self.nav._buttons.values()]
                for route, button in self.nav._buttons.items():
                    button.setAccessibleName(self.nav._items[route].label)
                self.app.processEvents()
                self.assertEqual(self.nav.grab().toImage(), before)
                self.assertEqual([b.geometry().getRect() for b in self.nav._buttons.values()], rects)

    def test_activity_button_keeps_existing_accessible_identity(self):
        for collapsed, count in ((False, 0), (True, 0), (True, 4)):
            self.nav.set_collapsed(collapsed)
            self.nav.set_activity_count(count)
            self.assertEqual(self.nav.activity_button.accessibleName(), "打开活动中心")
            self.assertEqual(QAccessible.queryAccessibleInterface(self.nav.activity_button).text(QAccessible.Text.Name), "打开活动中心")
