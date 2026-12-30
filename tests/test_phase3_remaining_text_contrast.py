"""Remaining text-state contrast, with actual consumers and original UI semantics."""

from collections import Counter
import re
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint
from PySide6.QtGui import QPalette
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication, QAbstractSpinBox, QComboBox, QInputDialog, QLineEdit,
    QPlainTextEdit, QPushButton, QTextEdit, QWidget,
)

from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog
from douk_manager.ui.theme.readability import feature_readability_stylesheet
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME
import test_control_density as fixture
import test_phase3_dark_color_scope as colors


def combined_rule(sheet, selector):
    sheet = re.sub(r'/\*.*?\*/', '', sheet, flags=re.S)
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', sheet):
        if selector in (part.strip() for part in selectors.split(',')):
            return dict((name.strip(), value.strip()) for name, value in
                        (part.split(':', 1) for part in body.split(';') if ':' in part))
    raise AssertionError('Missing stylesheet selector: ' + selector)


class RemainingTextContrastPolicyTests(unittest.TestCase):
    def test_white_text_and_selected_text_roles_meet_both_surfaces(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            p = ThemeManager(mode).palette
            self.assertGreaterEqual(colors.contrast('#FFFFFF', p.primary_selection), 4.5)
            selected = '#EAF3FF' if mode is ThemeMode.LIGHT else '#173457'
            self.assertGreaterEqual(colors.contrast(p.primary_on_selected, selected), 4.5)
        self.assertEqual((LIGHT_THEME.primary, DARK_THEME.primary), ('#1677FF', '#3287FF'))
        self.assertEqual((LIGHT_THEME.primary_fg, DARK_THEME.primary_fg), ('#0B5FD8', '#3287FF'))

    def test_all_adopted_selected_and_hover_rule_variants_meet_contrast(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            p = ThemeManager(mode).palette
            sheet = ThemeManager(mode).stylesheet() + feature_readability_stylesheet(p)
            for selector in (
                'QPushButton#modernStatusMenuAction:hover',
                'QPushButton#modernOverviewFilter:hover',
                'QPushButton[navigationItem="true"]:checked',
                'QPushButton[navigationItem="true"][navBadgeKind="pending"]:checked',
                'QPushButton[navigationItem="true"][navBadgeKind="alert"]:checked',
                'QLabel#modernNavigationBadge[selected="true"]',
                'QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"][queueActionActive="true"]',
                'QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"][queueActionActive="true"]:disabled',
            ):
                with self.subTest(mode=mode, selector=selector):
                    rule = combined_rule(sheet, selector)
                    foreground = '#FFFFFF' if rule['color'] == 'white' else rule['color']
                    self.assertGreaterEqual(colors.contrast(foreground, rule['background']), 4.5)


class RemainingTextContrastQtTests(unittest.TestCase):
    _window = fixture.ControlDensityTests._window
    _dispose_window = fixture.ControlDensityTests._dispose_window

    def setUp(self):
        fixture.ControlDensityTests.setUp(self)
        self.window.resize(2560, 1400)
        self.window.activateWindow()
        QTest.qWait(20)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def assert_selection_contrast(self, control, context):
        palette = control.palette()
        fg = palette.color(QPalette.ColorRole.HighlightedText).name()
        bg = palette.color(QPalette.ColorRole.Highlight).name()
        self.assertGreaterEqual(colors.contrast(fg, bg), 4.5, (context, type(control).__name__, control.objectName(), fg, bg))

    @staticmethod
    def pixels(image):
        return Counter(image.pixelColor(x, y).name() for y in range(image.height()) for x in range(image.width()))

    def test_all_real_page_search_and_modal_selection_consumers_meet_contrast(self):
        w = self.window
        w.resize(2560, 1400)
        observations = 0
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            w._modern_theme.set_mode(mode)
            self.assert_selection_contrast(w.modern_header.search, (mode, 'header'))
            for label in w._NAV_ORDER:
                self.assertTrue(w.navigate_to_page_label(label))
                self.app.processEvents()
                for control in w.tabs.currentWidget().findChildren(QWidget):
                    if control.isVisible() and isinstance(control, (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QAbstractSpinBox)):
                        self.assert_selection_contrast(control, (mode, label))
                        observations += 1
            dialog = TaskDeleteConfirmDialog(w, (self.root / 'Data/Tasks/synthetic.json',))
            dialog.show()
            self.app.processEvents()
            self.assert_selection_contrast(dialog.file_list, (mode, 'C7'))
            dialog.reject()
            dialog.deleteLater()
            prompt = QInputDialog(w)
            prompt.setTextValue('A107')
            prompt.show()
            self.app.processEvents()
            self.assert_selection_contrast(prompt.findChild(QLineEdit), (mode, 'standard input'))
            prompt.reject()
            prompt.deleteLater()
            w._open_command_palette()
            self.app.processEvents()
            self.assert_selection_contrast(w._command_palette.search, (mode, 'global search'))
            w._command_palette.reject()
            self.app.processEvents()
        self.assertGreater(observations, 100)

    def test_selected_navigation_and_badge_render_the_adopted_text_pair(self):
        w = self.window
        w.resize(2560, 1400)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            w._modern_theme.set_mode(mode)
            w.modern_sidebar.set_badge('观察名单', 7)
            w.navigate_to_page_label('观察名单')
            self.app.processEvents()
            button = next(b for b in w.modern_sidebar._buttons.values() if b.isChecked())
            p = w._modern_theme.palette
            before = button.geometry(), button.font().toString(), button.text()
            rendered = self.pixels(button.grab().toImage())
            self.assertGreater(rendered[p.primary_on_selected.lower()], 0)
            self.assertGreater(rendered['#eaf3ff' if mode is ThemeMode.LIGHT else '#173457'], 0)
            badge = self.pixels(button.badge.grab().toImage())
            self.assertGreater(badge['#ffffff'], 0)
            self.assertGreater(badge[p.primary_selection.lower()], 0)
            self.assertEqual((button.geometry(), button.font().toString(), button.text()), before)
            self.assertEqual(button.badge.text(), '7')
            self.assertEqual(button.accessibleName(), '观察名单')

    def test_queue_highlight_enabled_and_disabled_keep_state_and_geometry(self):
        w = self.window
        w.navigate_to_page_label('下载队列')
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            w._modern_theme.set_mode(mode)
            for width, height in ((2560, 40), (1279, 32), (1280, 40)):
                w.resize(width, 1400)
                # Drain resize/layout requests before recording the baseline.
                QTest.qWait(25)
                self.app.processEvents()
                for button in (w.queue_run_button, w.queue_activate_button):
                    previous = bool(button.property('queueActionActive')), button.isEnabled()
                    before = button.geometry(), button.font().toString(), button.text(), button.isChecked()
                    bounds = button.minimumHeight(), button.maximumHeight()
                    self.assertEqual(bounds, (height, height))
                    clicked = QSignalSpy(button.clicked)
                    toggled = QSignalSpy(button.toggled)
                    for enabled in (True, False):
                        button.setEnabled(enabled)
                        for active in (True, False, True, False):
                            w._set_queue_action_active(button, active)
                            self.app.processEvents()
                            if active:
                                palette = button.palette()
                                fg = palette.color(QPalette.ColorRole.ButtonText).name()
                                bg = palette.color(QPalette.ColorRole.Button).name()
                                self.assertGreaterEqual(colors.contrast(fg, bg), 4.5)
                            self.assertEqual(bool(button.property('queueActionActive')), active)
                            self.assertEqual(button.isEnabled(), enabled)
                            self.assertEqual((button.geometry(), button.font().toString(), button.text(), button.isChecked()), before)
                            self.assertEqual((button.minimumHeight(), button.maximumHeight()), bounds)
                    self.assertEqual((clicked.count(), toggled.count()), (0, 0))
                    w._set_queue_action_active(button, previous[0])
                    button.setEnabled(previous[1])

    def test_actual_filter_and_status_hover_use_native_style_rendering(self):
        w = self.window
        # Navigation starts a log read, and a slow theme change can trigger
        # a catch-up reminder refresh. Keep both workers out of mouse dispatch.
        w.watchlist_reminder_timer.stop()
        self.enterContext(patch.object(w.modern_overview, 'request_real_dashboard_refresh'))
        self.assertTrue(w.navigate_to_page_label('总览'))
        w.modern_header._toggle_status_panel()
        panel = w.modern_header._status_menu_panel
        overview = tuple(button for button in w.modern_overview.findChildren(
            QPushButton, 'modernOverviewFilter') if button.isVisible())
        status = panel.findChildren(QPushButton, 'modernStatusMenuAction')[0]
        self.assertGreaterEqual(len(overview), 3)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            w._modern_theme.set_mode(mode)
            p = w._modern_theme.palette
            for button in (*overview, status):
                enabled = button.isEnabled()
                button.setEnabled(True)
                panel.setVisible(button is status)
                self.app.processEvents()
                self.assertFalse(w.coordinator.has_active_tasks())
                QTest.mouseMove(w, QPoint(400, 90), 20)
                QTest.mouseMove(button, button.rect().center(), 20)
                self.app.processEvents()
                self.assertTrue(button.underMouse(), (mode, button.objectName(), button.text()))
                image = button.grab().toImage()
                rendered = self.pixels(image)
                header_action = button.parentWidget().objectName() == 'modernPageHeaderActions'
                background = p.surface_hover.lower() if header_action else (
                    '#eaf3ff' if mode is ThemeMode.LIGHT else '#173457')
                self.assertGreater(rendered[background], 0, (mode, button.text(), header_action))
                # The refresh action inherits its accepted page-header rule.
                # Inspect the rendered glyph area; antialiased small glyphs need
                # not contain a fully opaque foreground pixel.
                left = image.width() // 2 if header_action else 6
                glyphs = (image.pixelColor(x, y).name()
                          for y in range(6, image.height() - 6)
                          for x in range(left, image.width() - 6))
                self.assertGreaterEqual(max(colors.contrast(value, background) for value in glyphs),
                                        4.5, (mode, button.objectName(), button.text()))
                if button is status:
                    self.assertGreater(rendered[p.primary_on_selected.lower()], 0)
                button.setEnabled(enabled)
        panel.hide()

    def test_theme_switch_preserves_text_selection_value_and_control_size(self):
        w = self.window
        w.resize(2560, 1400)
        edit = w.task_expression
        edit.setText('A1-A50')
        edit.setSelection(1, 3)
        before = edit.text(), edit.selectionStart(), edit.selectedText(), edit.geometry(), edit.font().toString()
        for mode in (ThemeMode.DARK, ThemeMode.LIGHT):
            w._modern_theme.set_mode(mode)
            self.app.processEvents()
            self.assert_selection_contrast(edit, mode)
            self.assertEqual((edit.text(), edit.selectionStart(), edit.selectedText(), edit.geometry(), edit.font().toString()), before)

    def test_cancel_defaults_and_existing_layer_effects_are_unchanged(self):
        w = self.window
        dialog = TaskDeleteConfirmDialog(w, (self.root / 'Data/Tasks/synthetic.json',))
        dialog.show()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), dialog.no_button)
        self.assertFalse(dialog.delete_requested)
        dialog.reject()
        self.assertFalse(dialog.delete_requested)
        dialog.deleteLater()
        self.assertIsNone(w.activity_center.panel.graphicsEffect())
        w._open_command_palette()
        self.app.processEvents()
        palette = w._command_palette
        self.assertIsNotNone(palette.surface.graphicsEffect())
        self.assertGreater(palette._shadow.blurRadius(), 0)
        palette.reject()
