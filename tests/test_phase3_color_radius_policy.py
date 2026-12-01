"""Adopted contrast roles and bounded standard-control radius policy."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel

from douk_manager.activity_state import ActivitySnapshot
from douk_manager.startup import StartupState
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME, UiMetrics
from douk_manager.ui.widgets.overview_charts import DonutChart
import test_activity_center as activity_fixture
import test_modern_ui_shell as window_fixture
import test_phase3_dark_color_scope as colors


class AdoptedColorPolicyTests(unittest.TestCase):
    def test_light_primary_normal_and_hover_keep_white_and_meet_contrast(self):
        sheet = ThemeManager(ThemeMode.LIGHT).stylesheet()
        for selector in ('QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]',
                         'QPushButton[overviewButton="true"][legacyRole="primary"]'):
            base = colors.rule(sheet, selector)
            hover = colors.rule(sheet, selector + ':hover')
            self.assertEqual(base['color'], 'white')
            self.assertGreaterEqual(colors.contrast('#FFFFFF', base['background']), 4.5)
            self.assertGreaterEqual(colors.contrast('#FFFFFF', hover['background']), 4.5)

    def test_dark_primary_white_and_overview_dark_text_remain_adopted(self):
        sheet = ThemeManager(ThemeMode.DARK).stylesheet()
        legacy = colors.rule(sheet, 'QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]')
        self.assertEqual((legacy['color'], legacy['background']), ('white', '#246BDB'))
        overview = colors.rule(sheet, 'QPushButton[overviewButton="true"][legacyRole="primary"]')
        self.assertEqual((overview['color'], overview['background']), (DARK_THEME.app_background, DARK_THEME.primary))
        self.assertEqual((LIGHT_THEME.primary, DARK_THEME.primary), ('#1677FF', '#3287FF'))

    def test_light_interactive_text_meets_contrast_on_white_and_selected(self):
        for background in (LIGHT_THEME.surface, LIGHT_THEME.surface_alt, '#EAF3FF'):
            self.assertGreaterEqual(colors.contrast(LIGHT_THEME.primary_fg, background), 4.5)
        self.assertEqual(DARK_THEME.primary_fg, DARK_THEME.primary)

    def test_dark_queue_and_danger_consumers_meet_their_backgrounds(self):
        sheet = ThemeManager(ThemeMode.DARK).stylesheet()
        for kind in ('success', 'info'):
            rule = colors.rule(sheet, f'QLabel#modernQueueStatus[queueKind="{kind}"]')
            self.assertGreaterEqual(colors.contrast(rule['color'], DARK_THEME.surface), 4.5)
        danger = colors.rule(sheet, 'QWidget[legacyRoot="true"] QPushButton[legacyRole="danger"]')
        self.assertGreaterEqual(colors.contrast(danger['color'], danger['background']), 4.5)

    def test_icon_boundaries_meet_normal_and_hover_backgrounds(self):
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            p = ThemeManager(mode).palette
            sheet = ThemeManager(mode).stylesheet()
            base = colors.rule(sheet, 'QPushButton#modernThemeToggle')
            hover = colors.rule(sheet, 'QPushButton#modernThemeToggle:hover')
            self.assertIn(p.border_icon, base['border'])
            self.assertGreaterEqual(colors.contrast(p.border_icon, p.surface), 3)
            self.assertGreaterEqual(colors.contrast(hover['border-color'], hover['background']), 3)
            self.assertGreaterEqual(colors.contrast(p.border_icon, '#F9FBFE' if mode is ThemeMode.LIGHT else p.surface_alt), 3)

    def test_standard_radius_changes_without_replacing_local_radii(self):
        self.assertEqual(UiMetrics.RADIUS_CONTROL, 8)
        sheet = ThemeManager().stylesheet()
        for prefix in ('QWidget[legacyRoot="true"] QTextEdit[legacyModernized="true"],',
                       'QWidget[legacyRoot="true"] QTableView[legacyModernized="true"],'):
            body = sheet.split(prefix, 1)[1].split('{', 1)[1].split('}', 1)[0]
            self.assertIn('border-radius: 8px;', body)
        self.assertEqual(colors.rule(sheet, 'QLineEdit#modernGlobalSearch')['border-radius'], '9px')
        self.assertEqual(colors.rule(sheet, 'QPushButton[overviewButton="true"][legacyRole="primary"]')['border-radius'], '9px')

    def test_selection_role_changes_light_while_preserving_dark(self):
        self.assertGreaterEqual(colors.contrast('#FFFFFF', LIGHT_THEME.primary_selection), 4.5)
        # Keep this original case identity;742 adopts the dark text role too.
        self.assertEqual(DARK_THEME.primary_selection, DARK_THEME.primary_solid)

    def test_existing_chart_palette_is_preserved_as_adopted(self):
        self.assertEqual(DonutChart._COLOURS, ('#20C997', '#FF5C68', '#4C8DFF', '#FFB547',
                                             '#8B5CF6', '#27C2EB', '#94A3B8'))


class AdoptedColorQtTests(unittest.TestCase):
    _window = window_fixture.ModernUiShellTests._window
    _dispose_window = window_fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        state = patch.dict(os.environ, {'DOUK_MANAGER_UI_STATE_PATH': str(self.root / 'ui.ini')})
        state.start()
        self.addCleanup(state.stop)
        self.window = self._window(self.root)
        self.addCleanup(self._dispose_window, self.window)
        self.window.resize(2560, 1400)
        self.window._modern_status_timer.stop()
        self.window.poll_timer.stop()
        self.window.modern_overview._timer.stop()
        self.window.modern_overview._clock_timer.stop()
        # Synthetic UI context only; no real startup readiness or business call.
        self.window.controller.startup_state = StartupState.READY
        self.window._apply_action_gate()

    def test_actual_primary_and_selected_navigation_use_effective_text_roles(self):
        self.window.navigate_to_page_label('账号任务')
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            self.app.processEvents()
            p = self.window._modern_theme.palette
            primary = next(button for button in self.window.task_form_buttons
                           if button.property('legacyRole') == 'primary')
            self.assertTrue(primary.isEnabled())
            self.assertEqual(primary.palette().color(QPalette.ColorRole.ButtonText).name(), '#ffffff')
            self.assertGreaterEqual(colors.contrast('#FFFFFF', primary.palette().color(QPalette.ColorRole.Button).name()), 4.5)
            selected = next(button for button in self.window.modern_sidebar._buttons.values() if button.isChecked())
            # Checked QSS painting does not replace the widget's base palette.
            # 682 observed the exact adopted color in rendered text in both modes.
            image = selected.grab().toImage()
            rendered = {image.pixelColor(x, y).name()
                        for y in range(image.height()) for x in range(image.width())}
            self.assertIn(p.primary_on_selected.lower(), rendered)

    def test_actual_activity_visible_title_is_readable_and_geometry_stays(self):
        center = self.window.activity_center
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.window._modern_theme.set_mode(mode)
            center.set_snapshot(ActivitySnapshot((activity_fixture.task(),), (), False), (), frozenset(), frozenset())
            center.open()
            self.app.processEvents()
            # Actual status is part of the existing title, not a separate widget.
            state = next((label for label in center.findChildren(QLabel, 'activityText')
                          if label.text().startswith('运行中 ·')), None)
            self.assertIsNotNone(state)
            fg = state.palette().color(QPalette.ColorRole.WindowText).name()
            self.assertGreaterEqual(colors.contrast(fg, self.window._modern_theme.palette.surface), 4.5)
            self.assertEqual(center.panel.width(), 430)
            # 678 verified old and new Qt styles are both 28 x 25 in each theme.
            self.assertEqual((center.close_button.width(), center.close_button.height()), (28, 25))
            center.dismiss()

    def test_actual_light_text_selection_has_readable_foreground(self):
        self.window.navigate_to_page_label('账号任务')
        output = self.window.task_output
        output.setPlainText('合成文本 A1-A20')
        output.selectAll()
        self.app.processEvents()
        palette = output.palette()
        foreground = palette.color(QPalette.ColorRole.HighlightedText).name()
        background = palette.color(QPalette.ColorRole.Highlight).name()
        self.assertGreaterEqual(colors.contrast(foreground, background), 4.5)
        self.assertEqual(background.upper(), LIGHT_THEME.primary_selection)


if __name__ == '__main__':
    unittest.main()
