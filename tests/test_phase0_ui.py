import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from douk_manager.ui.icons import vector_icon
from douk_manager.ui.shell.global_header import GlobalHeader
from douk_manager.ui.shell.navigation import (
    _ICON_BY_LABEL,
    NavigationItem,
    NavigationSidebar,
)
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME, UiMetrics
from douk_manager.ui.widgets.status_pill import StatusKind, StatusPill


class Phase0ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_graphic_and_text_status_tokens_are_separate(self):
        expected_graphic = {
            "success": "#128A57",
            "info": "#1288BB",
            "warning": "#C97B06",
            "danger": "#D23A4C",
        }
        expected_text = {
            "success_fg": "#0E7C4A",
            "info_fg": "#125A96",
            "warning_fg": "#8A5A00",
            "danger_fg": "#B3261E",
        }
        for palette in (LIGHT_THEME, DARK_THEME):
            for name, value in expected_graphic.items():
                self.assertEqual(getattr(palette, name), value)
            for name, value in expected_text.items():
                self.assertEqual(getattr(palette, name), value)

    def test_density_tokens_are_reserved_without_adding_a_preference(self):
        self.assertEqual(UiMetrics.DENSITY_COMFORTABLE_HEIGHT, 40)
        self.assertEqual(UiMetrics.DENSITY_DENSE_HEIGHT, 32)

    def test_status_dot_qss_uses_background_color_and_text_uses_fg_tokens(self):
        stylesheet = ThemeManager(ThemeMode.LIGHT).stylesheet()
        for kind, value in (
            ("success", LIGHT_THEME.success),
            ("info", LIGHT_THEME.info),
            ("warning", LIGHT_THEME.warning),
            ("danger", LIGHT_THEME.danger),
            ("neutral", LIGHT_THEME.text_muted),
        ):
            selector = f'QLabel#modernStatusDot[statusKind="{kind}"]'
            rule = stylesheet.split(selector, 1)[1].split("}", 1)[0]
            self.assertIn(f"background-color: {value};", rule)
            self.assertNotIn(" color:", rule)
        self.assertIn(
            f'QLabel#modernStatusValue[statusKind="success"] {{ color: {LIGHT_THEME.success_fg};',
            stylesheet,
        )

    def test_status_pill_skips_unchanged_value_and_kind(self):
        pill = StatusPill("服务", "检查中", kind=StatusKind.NEUTRAL)
        with patch.object(pill, "updateGeometry") as update_geometry:
            pill.set_status(value="正常", kind=StatusKind.SUCCESS)
            pill.set_status(value="正常", kind=StatusKind.SUCCESS)
            self.assertEqual(update_geometry.call_count, 1)
            self.assertEqual(pill._status_signature, ("正常", StatusKind.SUCCESS))

            pill.set_status(value="正常", kind=StatusKind.WARNING)
            self.assertEqual(update_geometry.call_count, 2)
            self.assertEqual(pill.dot.property("statusKind"), "warning")
            self.assertEqual(pill.dot.styleSheet(), "")


class Phase0NavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_watchlist_has_a_dedicated_icon(self):
        self.assertEqual(_ICON_BY_LABEL["总览"], "home")
        self.assertEqual(_ICON_BY_LABEL["观察名单"], "watchlist")
        self.assertNotEqual(_ICON_BY_LABEL["观察名单"], _ICON_BY_LABEL["总览"])

        home = vector_icon(_ICON_BY_LABEL["总览"]).pixmap(21, 21)
        watchlist = vector_icon(_ICON_BY_LABEL["观察名单"]).pixmap(21, 21)
        self.assertNotEqual(home.toImage(), watchlist.toImage())

    def test_badge_style_is_property_driven_and_checked_wins(self):
        previous_stylesheet = self.app.styleSheet()
        self.app.setStyleSheet(ThemeManager(ThemeMode.LIGHT).stylesheet())
        nav = NavigationSidebar((NavigationItem("watch", "观察名单"),))
        button = nav._buttons["watch"]
        try:
            nav.set_badge("观察名单", 2, urgent=True)
            self.assertEqual(button.property("navBadgeKind"), "alert")
            self.assertEqual(button.styleSheet(), "")

            button.setChecked(True)
            nav.show()
            self.app.processEvents()
            image = button.grab().toImage()
            rendered_colors = {
                image.pixelColor(x, y).name().upper()
                for y in range(image.height())
                for x in range(image.width())
            }
            self.assertEqual(
                LIGHT_THEME.primary_fg,
                next(color for color in rendered_colors if color == LIGHT_THEME.primary_fg),
            )
            self.assertNotIn(LIGHT_THEME.danger_fg, rendered_colors)

            nav.set_badge("观察名单", 0)
            self.assertEqual(button.property("navBadgeKind"), "none")
            self.assertTrue(button.isChecked())
        finally:
            nav.close()
            self.app.setStyleSheet(previous_stylesheet)


class Phase0StatusMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_status_sync_does_not_rebuild_openable_menu(self):
        header = GlobalHeader()
        try:
            with patch.object(header, "_refresh_status_menu") as refresh:
                header.sync_status_summary()
            refresh.assert_not_called()
        finally:
            header.close()

    def test_ready_idle_details_keep_raw_values_and_actions_when_refreshed(self):
        header = GlobalHeader()
        try:
            for pill, value in zip(header.status_pills, ("未运行", "未运行", "正常", "正常")):
                pill.set_status(value=value, kind=StatusKind.SUCCESS)
            header.sync_status_summary(startup_state="READY")
            header._refresh_status_menu()
            panel = header._status_menu_panel
            rows = tuple(panel.rows)
            self.assertEqual(header.status_summary.text(), "就绪")
            self.assertEqual([row.state_text.text() for row in rows], ["空闲", "空闲", "正常", "正常"])
            self.assertEqual([row.value.text() for row in rows], ["未运行", "未运行", "正常", "正常"])
            self.assertEqual([row.action.text() for row in rows], ["打开", "—", "—", "—"])
            self.assertEqual([row.action.isEnabled() for row in rows], [True, False, False, False])
            header.collector_status.set_status(value="未知", kind=StatusKind.NEUTRAL)
            header.sync_status_summary(startup_state="READY")
            header._refresh_status_menu()
            self.assertIs(header._status_menu_panel, panel)
            self.assertEqual(tuple(panel.rows), rows)
            self.assertEqual(header.status_summary.text(), "检查中")
            self.assertEqual(rows[0].state_text.text(), "检查中")
            self.assertEqual(rows[0].value.text(), "未知")
        finally:
            header.close()

    def test_readonly_priority_survives_opening_and_refreshing_details(self):
        header = GlobalHeader()
        try:
            for pill in header.status_pills:
                pill.set_status(value="正常", kind=StatusKind.SUCCESS)
            header.sync_status_summary(startup_state="DEGRADED_READ_ONLY")
            header._refresh_status_menu()
            header.sync_status_summary()
            self.assertEqual(header.status_summary.text(), "只读保护")
            self.assertEqual(header.status_summary.property("statusKind"), StatusKind.DANGER.value)
            self.assertIn("只读保护", header._status_menu_panel.note.text())
        finally:
            header.close()

    def test_status_label_keeps_existing_foreground_after_theme_and_state_changes(self):
        previous_stylesheet = self.app.styleSheet()
        header = GlobalHeader()
        try:
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                theme = ThemeManager(mode)
                self.app.setStyleSheet(theme.stylesheet())
                header.show()
                self.app.processEvents()
                colors = {
                    StatusKind.SUCCESS: theme.palette.success_fg if mode is ThemeMode.LIGHT else "#75DBAB",
                    StatusKind.INFO: theme.palette.info_fg if mode is ThemeMode.LIGHT else "#78B9FF",
                    StatusKind.WARNING: theme.palette.warning_fg if mode is ThemeMode.LIGHT else "#E5AD65",
                    StatusKind.DANGER: theme.palette.danger_fg if mode is ThemeMode.LIGHT else "#FF7182",
                    StatusKind.NEUTRAL: theme.palette.text_secondary,
                }
                for kind, expected in colors.items():
                    with self.subTest(theme=mode, state=kind):
                        header.collector_status.set_status(value="未运行" if kind is StatusKind.SUCCESS else "状态", kind=kind)
                        header._refresh_status_menu()
                        self.app.processEvents()
                        row = header._status_menu_panel.rows[0]
                        self.assertEqual(row.state_text.palette().color(QPalette.ColorRole.WindowText).name().upper(), expected.upper())
        finally:
            header.close()
            self.app.setStyleSheet(previous_stylesheet)

    def test_status_badge_text_is_centered_without_dot_or_clipping(self):
        previous_stylesheet = self.app.styleSheet()
        header = GlobalHeader()
        try:
            header.show()
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                self.app.setStyleSheet(ThemeManager(mode).stylesheet())
                for value, kind, startup in (("未运行", StatusKind.SUCCESS, "READY"), ("正常", StatusKind.SUCCESS, "READY"),
                                    ("运行中", StatusKind.INFO, "READY"), ("未知", StatusKind.NEUTRAL, "READY"),
                                    ("缺失", StatusKind.WARNING, "READY"), ("异常", StatusKind.DANGER, "READY"),
                                    ("正常", StatusKind.SUCCESS, "DEGRADED_READ_ONLY")):
                    with self.subTest(theme=mode, value=value):
                        for pill in header.status_pills:
                            pill.set_status(value="正常", kind=StatusKind.SUCCESS)
                        header.collector_status.set_status(value=value, kind=kind)
                        header.sync_status_summary(startup_state=startup)
                        header._refresh_status_menu()
                        panel = header._status_menu_panel
                        panel.show()
                        self.app.processEvents()
                        row = panel.rows[0]
                        text = row.state_text
                        self.assertEqual(row.state.height(), 24)
                        self.assertLessEqual(row.state.width(), 58)
                        self.assertLessEqual(row.state.width() - text.width(), 18)
                        self.assertEqual(row.state_slot.width(), 58)
                        self.assertEqual(panel.width(), 430)
                        self.assertEqual(row.state.findChildren(QLabel), [text])
                        self.assertNotIn("●", text.text())
                        self.assertGreaterEqual(text.width(), text.fontMetrics().horizontalAdvance(text.text()))
                        self.assertGreaterEqual(text.height(), text.fontMetrics().height())
                        self.assertTrue(row.state.contentsRect().contains(text.geometry()))
                        self.assertLessEqual(abs(text.geometry().center().x() - row.state.contentsRect().center().x()), 1)
                        self.assertLessEqual(abs(text.geometry().center().y() - row.state.contentsRect().center().y()), 1)
                        self.assertLessEqual(abs(row.state_slot.geometry().center().y() - row.contentsRect().center().y()), 1)
                        summary = header.status_summary
                        group_width = summary.fontMetrics().horizontalAdvance(summary.text()) + summary.iconSize().width() + 6
                        self.assertGreaterEqual(summary.width(), group_width)
                        self.assertLessEqual(summary.width(), group_width + 24)
                        self.assertEqual(summary.height(), 28)
                        for detail_row in panel.rows:
                            button = detail_row.action
                            self.assertEqual(button.height(), 24)
                            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
                            self.assertLessEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 20)
                row = panel.rows[2]
                row.set_content(label="数据库", value="文件缺失", kind=StatusKind.WARNING,
                                action_label="前往设置", action_enabled=True)
                self.app.processEvents()
                self.assertGreaterEqual(row.action.width(), row.action.fontMetrics().horizontalAdvance("前往设置"))
                self.assertLessEqual(row.action.width(), row.action.fontMetrics().horizontalAdvance("前往设置") + 20)
        finally:
            header.close()
            self.app.setStyleSheet(previous_stylesheet)

    def test_status_menu_uses_a_fixed_detail_panel(self):
        header = GlobalHeader()
        try:
            header.collector_status.set_status(value="运行中", kind=StatusKind.SUCCESS)
            header.database_status.set_status(value="文件缺失", kind=StatusKind.WARNING)
            header.sync_status_summary()
            header._refresh_status_menu()

            panel = header._status_menu_panel
            self.assertIsNotNone(panel)
            self.assertEqual(panel.objectName(), "modernStatusMenuPanel")
            self.assertIsInstance(panel, QFrame)
            self.assertTrue(panel.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
            self.assertTrue(
                panel.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            )
            self.assertEqual(panel.frameShape(), QFrame.Shape.NoFrame)
            self.assertEqual(panel.width(), 430)
            detail = panel.findChild(QFrame, "modernStatusMenuDetail")
            self.assertIsNotNone(detail)
            self.assertTrue(
                detail.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            )
            self.assertEqual(detail.frameShape(), QFrame.Shape.NoFrame)
            self.assertEqual(len(panel.rows), 4)
            self.assertEqual(panel.rows[0].name.text(), "采集服务")
            self.assertEqual(panel.rows[0].action.text(), "打开")
            self.assertEqual(panel.rows[2].state_text.text(), "告警")
            self.assertEqual(panel.rows[2].action.text(), "前往设置")
            self.assertEqual(len(header.status_menu.actions()), 1)
        finally:
            header.close()

    def test_status_detail_panel_is_stable_when_focus_moves(self):
        host = QWidget()
        host.resize(720, 420)
        header = GlobalHeader(parent=host)
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(header)
        try:
            host.show()
            self.app.processEvents()
            header._toggle_status_panel()
            self.app.processEvents()
            panel = header._status_menu_panel
            self.assertIsNotNone(panel)
            self.assertTrue(panel.isVisible())
            self.assertIs(panel.parentWidget(), host)
            self.assertFalse(panel.windowFlags() & Qt.WindowType.Tool)
            self.assertGreaterEqual(panel.geometry().top(), header.height())
            header.sync_status_summary()
            header._refresh_status_menu()
            self.app.processEvents()
            self.assertTrue(panel.isVisible())
            self.assertIs(panel, header._status_menu_panel)
        finally:
            host.close()

    def test_status_detail_panel_corners_are_transparent_rounded_pixels(self):
        previous_stylesheet = self.app.styleSheet()
        self.app.setStyleSheet(
            ThemeManager(ThemeMode.LIGHT).stylesheet()
            + " QWidget#statusPanelProbeHost { background-color: #AABBCC; }"
        )
        host = QWidget()
        host.setObjectName("statusPanelProbeHost")
        host.resize(720, 420)
        header = GlobalHeader(parent=host)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(header)
        try:
            host.show()
            self.app.processEvents()
            header._toggle_status_panel()
            self.app.processEvents()

            panel = header._status_menu_panel
            self.assertIsNotNone(panel)
            image = panel.grab().toImage()
            for x, y in (
                (0, 0),
                (image.width() - 1, 0),
                (0, image.height() - 1),
                (image.width() - 1, image.height() - 1),
            ):
                self.assertEqual(image.pixelColor(x, y).alpha(), 0)
            self.assertEqual(
                image.pixelColor(image.width() // 2, 0).name().upper(),
                LIGHT_THEME.border_strong,
            )
            detail = panel.findChild(QFrame, "modernStatusMenuDetail")
            self.assertIsNotNone(detail)
            detail_image = detail.grab().toImage()
            self.assertEqual(detail_image.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(
                detail_image.pixelColor(detail_image.width() // 2, 0).name().upper(),
                LIGHT_THEME.border_strong,
            )
        finally:
            host.close()
            self.app.setStyleSheet(previous_stylesheet)


if __name__ == "__main__":
    unittest.main()
