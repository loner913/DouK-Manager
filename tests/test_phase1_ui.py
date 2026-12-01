from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from douk_manager.config import AppConfig
from douk_manager.ui.pages.legacy_page import ModernLegacyPage
from douk_manager.ui.shell.main_window import ModernMainWindow
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.theme.tokens import LIGHT_THEME, UiMetrics
from douk_manager.ui.widgets.page_header import PageHeader
from tests.test_phase3_dark_color_scope import contrast


class Phase1UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, root: Path) -> ModernMainWindow:
        data = root / "Data"
        data.mkdir(parents=True, exist_ok=True)
        AppConfig(
            engine_exe=str(root / "Engine" / "main.exe"),
            video_root=str(root / "Video"),
            index_root=str(root / "Index"),
            old_screenshot_dir=str(root / "Screenshots" / "Old"),
            collector_token="",
        ).save(data / "app_config.json")
        self._home_patch = patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(root)})
        self._home_patch.start()
        window = ModernMainWindow()
        for path in (
            window.controller.paths.engine_exe,
            window.controller.paths.volume,
            window.controller.paths.video_root,
            window.controller.paths.index_root,
        ):
            self.assertTrue(path.resolve().is_relative_to(root.resolve()))
        window.show()
        self.app.processEvents()
        return window

    def _temporary_directory(self):
        # The caller's TEMP/TMP is a fresh workspace-local C-stage attempt.
        return tempfile.TemporaryDirectory()

    def _dispose_window(self, window: ModernMainWindow) -> None:
        timer = getattr(window, "_modern_status_timer", None)
        if timer is not None:
            timer.stop()
        overview = getattr(window, "modern_overview", None)
        if overview is not None:
            overview._timer.stop()
            overview._clock_timer.stop()
        window.poll_timer.stop()
        controller = getattr(window, "controller", None)
        begin_closing = getattr(controller, "begin_closing", None)
        if callable(begin_closing):
            begin_closing()
        window.hide()
        window.deleteLater()
        self.app.processEvents()
        logger = getattr(window.controller, "logger", None)
        if logger is not None:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()
        self._home_patch.stop()

    def test_feature_pages_have_fixed_header_outside_content_scroll(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                for shell_width in (1680, 1920, 2560):
                    window.resize(shell_width, 900)
                    for wrapper in window.modern_feature_pages.values():
                        window.tabs.setCurrentWidget(wrapper)
                        self.app.processEvents()
                        self.assertIsInstance(wrapper, ModernLegacyPage)
                        self.assertIsInstance(wrapper.page_header, PageHeader)
                        self.assertEqual(
                            wrapper.page_header.height(), UiMetrics.PAGE_HEADER_HEIGHT
                        )
                        self.assertIs(wrapper.page_header.parentWidget(), wrapper)
                        self.assertFalse(wrapper.scroll.isAncestorOf(wrapper.page_header))
                        self.assertEqual(wrapper.page_header.width(), wrapper.width())
                        self.assertEqual(wrapper.scroll.width(), wrapper.width())
                        self.assertEqual(
                            wrapper.scroll.widget().width(),
                            wrapper.scroll.viewport().width(),
                        )
                        self.assertGreater(
                            wrapper.scroll.widget().maximumWidth(), 2560
                        )
                        self.assertFalse(
                            wrapper.scroll.alignment() & Qt.AlignmentFlag.AlignHCenter
                        )
                        if shell_width == 2560:
                            self.assertGreater(wrapper.width(), 1680)
            finally:
                self._dispose_window(window)

    def test_overview_uses_the_same_rail_and_page_header_contract(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                self.assertIsInstance(overview.page_header, PageHeader)
                self.assertEqual(
                    overview.page_header.height(), UiMetrics.PAGE_HEADER_HEIGHT
                )
                self.assertIs(overview.page_header.parentWidget(), overview.rail)
                self.assertGreater(overview.rail.maximumWidth(), 2560)
                self.assertGreater(overview.canvas.maximumWidth(), 2560)
                self.assertEqual(overview.rail.geometry().left(), 0)
                self.assertEqual(overview.rail.width(), overview.width())
                self.assertEqual(
                    overview.canvas.width(), overview.scroll.viewport().width()
                )
                self.assertFalse(
                    overview.scroll.alignment() & Qt.AlignmentFlag.AlignHCenter
                )
                self.assertEqual(
                    [child for child in overview.children() if isinstance(child, QWidget)],
                    [overview.rail],
                )
                self.assertIs(overview.title, overview.page_header.title)
                self.assertIs(overview.subtitle, overview.page_header.subtitle)
                self.assertEqual(
                    overview.startup_summary_panel.objectName(),
                    "modernOverviewStatusBand",
                )
                self.assertEqual(
                    overview.watchlist_reminder_row.objectName(),
                    "modernOverviewReminder",
                )
                self.assertEqual(overview.metrics["planned"].icon_label.size().toTuple(), (44, 44))
                self.assertEqual(
                    [card.title_label.text() for card in overview.metrics.values()],
                    [
                        "计划账号",
                        "成功账号",
                        "失败账号",
                        "下载文件",
                        "待处理观察",
                        "可靠性",
                    ],
                )
                overview.set_viewport_width(1680)
                self.app.processEvents()
                self.assertIs(
                    overview.metric_grid.itemAtPosition(0, 0).widget(),
                    overview.metrics["planned"],
                )
                self.assertIs(
                    overview.metric_grid.itemAtPosition(1, 2).widget(),
                    overview.metrics["reliable"],
                )
                self.assertIs(
                    overview.analytics_grid.itemAtPosition(0, 0).widget(),
                    overview.trend_card,
                )
                self.assertIs(
                    overview.analytics_grid.itemAtPosition(1, 0).widget(),
                    overview.composition_card,
                )
                self.assertTrue(overview.throughput_card.isHidden())
                overview.set_viewport_width(2050, shell_width=2291)
                self.app.processEvents()
                self.assertEqual(overview.rail.geometry().left(), 0)
                self.assertFalse(hasattr(overview, "wide_context"))
                self.assertFalse(hasattr(overview, "context_card"))
                overview.set_viewport_width(1800, shell_width=1800)
                self.app.processEvents()
                self.assertEqual(overview.rail.geometry().left(), 0)
                for shell_width in (1680, 1920, 2560):
                    window.resize(shell_width, 900)
                    window.tabs.setCurrentWidget(overview)
                    self.app.processEvents()
                    self.assertEqual(overview.rail.width(), overview.width())
                    self.assertEqual(
                        overview.canvas.width(), overview.scroll.viewport().width()
                    )
                    if shell_width == 2560:
                        self.assertGreater(overview.rail.width(), 1680)
            finally:
                self._dispose_window(window)

    def test_sidebar_groups_pages_by_workflow_and_keeps_settings_at_bottom(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                expected = {
                    "总览": "overview",
                    "结果看板": "overview",
                    "下载结果": "overview",
                    "账号任务": "production",
                    "批次生成": "production",
                    "下载队列": "production",
                    "账号采集": "account-data",
                    "账号审计": "account-data",
                    "观察名单": "account-data",
                    "截图与索引": "assets",
                    "日志定位": "locate-maintenance",
                }
                actual = {
                    item.label: item.section
                    for item in window.modern_sidebar._items.values()
                    if item.label != "设置"
                }
                self.assertEqual(actual, expected)
                settings = next(
                    item
                    for item in window.modern_sidebar._items.values()
                    if item.label == "设置"
                )
                self.assertEqual(settings.placement, "bottom")
                self.assertEqual(
                    {
                        label.text()
                        for label in window.modern_sidebar.findChildren(
                            QLabel, "modernNavSectionTitle"
                        )
                    },
                    {"概览", "生产", "账号数据", "资产", "定位与维护"},
                )
                window.modern_sidebar.set_collapsed(False)
                self.assertEqual(window.modern_sidebar.width(), UiMetrics.SIDEBAR_WIDTH)
                self.assertEqual(
                    [item.label for item in window.modern_sidebar.items],
                    [
                        "总览", "结果看板", "下载结果",
                        "账号任务", "批次生成", "下载队列",
                        "账号采集", "账号审计", "观察名单",
                        "截图与索引", "日志定位", "设置",
                    ],
                )
                window.modern_sidebar.set_collapsed(True)
                self.assertTrue(
                    all(
                        not label.isVisible()
                        for label in window.modern_sidebar._section_labels
                    )
                )
                window.modern_sidebar.set_collapsed(False)
                self.assertTrue(
                    all(label.isVisible() for label in window.modern_sidebar._section_labels)
                )
            finally:
                self._dispose_window(window)

    def test_sidebar_spacing_uses_v21_navigation_scale(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(1600, 900)
                self.app.processEvents()
                sidebar = window.modern_sidebar
                margins = sidebar.layout().contentsMargins()
                self.assertEqual(
                    (margins.left(), margins.top(), margins.right(), margins.bottom()),
                    (11, 12, 11, 12),
                )
                self.assertEqual(UiMetrics.NAV_ITEM_HEIGHT, 50)
                self.assertTrue(
                    all(
                        button.height() == 50
                        for button in sidebar._buttons.values()
                    )
                )
                self.assertEqual(sidebar.layout().spacing(), 2)
            finally:
                self._dispose_window(window)

    def test_sidebar_scrolls_intact_at_minimum_height_and_keeps_footer_visible(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(1080, 700)
                self.app.processEvents()
                sidebar = window.modern_sidebar
                scroll = sidebar._main_scroll
                viewport = scroll.viewport()
                scrollbar = scroll.verticalScrollBar()
                self.assertEqual(window.size().toTuple(), (1080, 700))
                self.assertGreater(scrollbar.maximum(), 0)
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

                items = sidebar.items
                routes = [sidebar._buttons[item.route] for item in items if item.placement != "bottom"]
                settings = next(sidebar._buttons[item.route] for item in items if item.placement == "bottom")
                footer = (sidebar.activity_button, settings)
                footer_positions = [button.geometry() for button in footer]

                def fully_visible(widget):
                    position = widget.mapTo(viewport, widget.rect().topLeft())
                    return viewport.rect().contains(QRect(position, widget.size()))

                for label in sidebar._section_labels:
                    self.assertGreaterEqual(label.height(), label.sizeHint().height())
                    scroll.ensureWidgetVisible(label, 0, 0)
                    self.assertTrue(fully_visible(label), label.text())
                for button in footer:
                    self.assertTrue(button.isVisible())
                    self.assertFalse(scroll.isAncestorOf(button))
                    self.assertTrue(sidebar.rect().contains(button.geometry()))

                scrollbar.setValue(0)
                window.activateWindow()
                routes[0].setFocus(Qt.FocusReason.TabFocusReason)
                for current, following in zip(routes, routes[1:]):
                    self.assertIs(window.focusWidget(), current)
                    QTest.keyClick(current, Qt.Key.Key_Down)
                    self.app.processEvents()
                    self.assertIs(window.focusWidget(), following)
                    self.assertTrue(fully_visible(following), following.text())
                self.assertGreater(scrollbar.value(), 0)
                self.assertTrue(routes[-1].isChecked())
                QTest.keyClick(routes[-1], Qt.Key.Key_Tab)
                self.app.processEvents()
                self.assertIs(window.focusWidget(), sidebar.activity_button)
                scrollbar.setValue(0)
                QTest.keyClick(sidebar.activity_button, Qt.Key.Key_Backtab)
                self.app.processEvents()
                self.assertIs(window.focusWidget(), routes[-1])
                self.assertTrue(fully_visible(routes[-1]))
                self.assertEqual([button.geometry() for button in footer], footer_positions)

                window.resize(1600, 1200)
                self.app.processEvents()
                self.assertEqual(scrollbar.maximum(), 0)
                self.assertTrue(all(button.height() == UiMetrics.NAV_ITEM_HEIGHT for button in routes))
                self.assertTrue(all(fully_visible(label) for label in sidebar._section_labels))
            finally:
                self._dispose_window(window)

    def test_activity_badge_has_readable_text_on_its_rendered_theme_background(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(1080, 700)
                window._modern_status_timer.stop()
                self.app.processEvents()
                sidebar = window.modern_sidebar
                sidebar.set_activity_count(7)
                badge = sidebar.activity_button.badge
                theme = window._modern_theme
                for mode, expected_color in (
                    (ThemeMode.LIGHT, LIGHT_THEME.info_fg),
                    (ThemeMode.DARK, "#78b9ff"),
                    (ThemeMode.LIGHT, LIGHT_THEME.info_fg),
                ):
                    with self.subTest(theme=mode):
                        theme.set_mode(mode)
                        self.app.processEvents()
                        self.assertTrue(badge.isVisible())
                        self.assertEqual(badge.text(), "7")
                        text_color = badge.palette().color(QPalette.ColorRole.WindowText).name()
                        self.assertEqual(text_color, expected_color.lower())

                        image = badge.grab().toImage()
                        fill = image.pixelColor(image.width() // 2, image.height() // 9)
                        alpha = fill.alphaF()
                        self.assertGreater(alpha, 0)
                        surface = QColor(theme.palette.surface)
                        background = QColor(*(
                            round(channel * alpha + base * (1 - alpha))
                            for channel, base in zip(fill.getRgb()[:3], surface.getRgb()[:3])
                        ))
                        self.assertGreaterEqual(contrast(text_color, background.name()), 4.5)
                sidebar.set_collapsed(True)
                self.assertFalse(badge.isVisible())
                sidebar.set_collapsed(False)
                self.assertTrue(badge.isVisible())
                sidebar.set_activity_count(0)
                self.assertFalse(badge.isVisible())
            finally:
                self._dispose_window(window)

    def test_global_search_is_centered_in_the_available_header_slot(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                header = window.modern_header
                observed_widths = []
                for shell_width in (1280, 1600, 1920, 2560):
                    window.resize(shell_width, 900)
                    self.app.processEvents()
                    self.assertTrue(header.search_slot.isVisible())
                    self.assertGreaterEqual(
                        header.search.width(), UiMetrics.HEADER_SEARCH_MIN_WIDTH
                    )
                    self.assertLessEqual(
                        header.search.width(), UiMetrics.HEADER_SEARCH_MAX_WIDTH
                    )
                    observed_widths.append(header.search.width())
                    self.assertLessEqual(
                        abs(
                            header.search.geometry().center().x()
                            - header.search_slot.rect().center().x()
                        ),
                        1,
                    )
                self.assertGreater(observed_widths[-1], observed_widths[0])
                self.assertGreaterEqual(observed_widths[-1], 700)
                self.assertLessEqual(
                    observed_widths[-1], UiMetrics.HEADER_SEARCH_MAX_WIDTH
                )
            finally:
                self._dispose_window(window)

    def test_v21_typography_and_light_text_contrast_tokens_are_applied(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                self.assertEqual(
                    (
                        UiMetrics.FONT_PAGE_TITLE,
                        UiMetrics.FONT_SECTION_TITLE,
                        UiMetrics.FONT_METRIC_VALUE,
                        UiMetrics.FONT_BODY,
                        UiMetrics.FONT_SECONDARY,
                        UiMetrics.FONT_CAPTION,
                    ),
                    (24, 18, 30, 14, 13, 12),
                )
                self.assertEqual(
                    (
                        UiMetrics.NAV_SECTION_PADDING_TOP,
                        UiMetrics.NAV_SECTION_PADDING_BOTTOM,
                    ),
                    (18, 10),
                )
                self.assertEqual(LIGHT_THEME.text_secondary, "#475569")
                self.assertEqual(LIGHT_THEME.text_muted, "#5F6B7C")
                self.assertEqual(window.modern_header.search.font().pixelSize(), 14)
                self.assertEqual(window.modern_overview.title.font().pixelSize(), 24)
                self.assertEqual(
                    window.modern_overview.metrics["planned"].title_label.font().pixelSize(),
                    14,
                )
                self.assertEqual(
                    window.modern_overview.metrics["planned"].value_label.font().pixelSize(),
                    30,
                )
                section_title = window.modern_overview.trend_card.findChild(
                    QLabel, "modernSectionTitle"
                )
                self.assertIsNotNone(section_title)
                self.assertEqual(section_title.font().pixelSize(), 18)
                self.assertTrue(
                    all(
                        button.font().pixelSize() == 14
                        for button in window.modern_sidebar._buttons.values()
                    )
                )
                self.assertTrue(
                    all(
                        label.font().pixelSize() == 12
                        for label in window.modern_sidebar._section_labels
                    )
                )
                self.assertIn(
                    "padding: 18px 12px 10px;",
                    window._modern_root.styleSheet(),
                )
            finally:
                self._dispose_window(window)

    def test_compact_header_keeps_command_entry_at_minimum_width(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(1080, 700)
                self.app.processEvents()
                self.assertEqual(window.modern_header.height(), UiMetrics.HEADER_HEIGHT)
                self.assertFalse(window.modern_header.search_slot.isVisible())
                self.assertFalse(window.modern_header.search.isVisible())
                self.assertTrue(window.modern_header.search_button.isVisible())
                self.assertTrue(window.modern_header.status_summary.isVisible())
                self.assertTrue(all(not pill.isVisible() for pill in window.modern_header.status_pills))
                entries = window._command_page_entries()
                self.assertEqual(len(entries), 12)
                for page in entries:
                    with self.subTest(page=page.title):
                        window.modern_header.search_button.click()
                        self.app.processEvents()
                        palette = window._command_palette
                        self.assertIsNotNone(palette)
                        self.assertTrue(palette.isVisible())
                        palette.search.setText(page.title)
                        palette._apply_query()
                        self.app.processEvents()
                        self.assertTrue(palette.rect().contains(palette.surface.geometry()))
                        matches = [palette.results.item(row) for row in range(palette.results.count())
                                   if palette.results.item(row).data(Qt.ItemDataRole.UserRole) == page]
                        self.assertEqual(len(matches), 1)
                        palette.results.setCurrentItem(matches[0])
                        QTest.keyClick(palette.results, Qt.Key.Key_Return)
                        self.app.processEvents()
                        self.assertIsNone(window._command_palette)
                        self.assertEqual(window._route_for_index(window.tabs.currentIndex()), page.payload)
                        self.assertEqual(window.width(), 1080)
            finally:
                self._dispose_window(window)

    def test_main_window_opens_command_palette_with_page_query(self) -> None:
        with self._temporary_directory() as directory:
            window = self._window(Path(directory))
            try:
                window._open_command_palette("审计")
                self.app.processEvents()
                palette = window._command_palette
                self.assertIsNotNone(palette)
                self.assertTrue(palette.isVisible())
                self.assertIn(
                    "账号审计    账号数据",
                    [
                        palette.results.item(row).text()
                        for row in range(palette.results.count())
                    ],
                )
                palette.reject()
                self.app.processEvents()
            finally:
                self._dispose_window(window)


if __name__ == "__main__":
    unittest.main()
