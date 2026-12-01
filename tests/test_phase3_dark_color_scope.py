"""Approved dark navigation readability and white primary-button text."""
import re
import unittest

from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME


def rule(sheet, selector):
    blocks = re.findall(r"([^{}]+)\{([^{}]*)\}", sheet)
    body = next(body for selectors, body in blocks if selectors.strip() == selector)
    return dict((name.strip(), value.strip()) for name, value in
                (declaration.split(":", 1) for declaration in body.split(";") if ":" in declaration))


def contrast(foreground, background):
    def luminance(value):
        rgb = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
        return sum(v * weight for v, weight in zip(rgb, (.2126, .7152, .0722)))
    low, high = sorted((luminance(foreground), luminance(background)))
    return (high + .05) / (low + .05)


class DarkColorScopeTests(unittest.TestCase):
    def setUp(self):
        self.dark = ThemeManager(ThemeMode.DARK).stylesheet()
        self.light = ThemeManager(ThemeMode.LIGHT).stylesheet()

    def test_unselected_pending_text_meets_contrast_on_the_sidebar_surface(self):
        text = rule(self.dark, 'QPushButton[navigationItem="true"][navBadgeKind="pending"]')
        self.assertGreaterEqual(contrast(text['color'], DARK_THEME.surface), 4.5)

    def test_unselected_alert_text_meets_contrast_on_the_sidebar_surface(self):
        text = rule(self.dark, 'QPushButton[navigationItem="true"][navBadgeKind="alert"]')
        self.assertGreaterEqual(contrast(text['color'], DARK_THEME.surface), 4.5)

    def test_pending_badge_meets_contrast_on_its_actual_background(self):
        base = rule(self.dark, 'QLabel#modernNavigationBadge')
        pending = rule(self.dark, 'QLabel#modernNavigationBadge[badgeKind="pending"]')
        self.assertGreaterEqual(contrast(pending['color'], pending.get('background', base['background'])), 4.5)

    def test_alert_badge_meets_contrast_on_its_actual_background(self):
        badge = rule(self.dark, 'QLabel#modernNavigationBadge')
        self.assertGreaterEqual(contrast(badge['color'], badge['background']), 4.5)

    def test_normal_primary_retains_white_and_meets_text_contrast(self):
        button = rule(self.dark, 'QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]')
        self.assertEqual(button['color'], 'white')
        self.assertGreaterEqual(contrast('#FFFFFF', button['background']), 4.5)
        self.assertEqual(button['border-color'], button['background'])

    def test_hover_primary_retains_inherited_white_and_meets_text_contrast(self):
        selector = 'QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]'
        normal = rule(self.dark, selector)
        hover = rule(self.dark, selector + ':hover')
        self.assertEqual(hover.get('color', normal['color']), 'white')
        self.assertGreaterEqual(contrast('#FFFFFF', hover['background']), 4.5)
        self.assertNotEqual(hover['background'], normal['background'])

    def test_selected_badge_keeps_the_existing_selected_brand_channel(self):
        badge = rule(self.dark, 'QLabel#modernNavigationBadge[selected="true"]')
        self.assertEqual(badge['color'], 'white')
        self.assertEqual(badge['background'], DARK_THEME.primary_selection)

    def test_light_semantic_and_primary_rules_follow_adopted_solid_policy(self):
        for kind, token in [('pending', LIGHT_THEME.warning_fg), ('alert', LIGHT_THEME.danger_fg)]:
            with self.subTest(kind=kind):
                self.assertEqual(rule(self.light, f'QPushButton[navigationItem="true"][navBadgeKind="{kind}"]')['color'], token)
        selector = 'QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]'
        self.assertEqual(rule(self.light, selector)['background'], LIGHT_THEME.primary_solid)
        self.assertEqual(rule(self.light, selector)['color'], 'white')
        self.assertEqual(rule(self.light, selector + ':hover')['background'], LIGHT_THEME.primary_solid_hover)


if __name__ == '__main__':
    unittest.main()
