from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import qInstallMessageHandler, qVersion
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QStyle, QStyleFactory

from douk_manager.config import AppConfig
from douk_manager.gui import MainWindow as LegacyMainWindow
from douk_manager.startup import StartupState
from douk_manager.ui.pages.completed_overview import CompletedOverviewPage
from douk_manager.ui.pages.legacy_page import ModernLegacyPage
from douk_manager.ui.shell.main_window import ModernMainWindow
from douk_manager.ui.theme.readability import install_pixel_font_style_compatibility


class ModernUiShellTests(unittest.TestCase):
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

    @unittest.skipUnless(qVersion() == "6.11.2" and "windows11" in
                         [key.lower() for key in QStyleFactory.keys()], "confirmed Windows11 Qt path")
    def test_windows11_pixel_font_metric_preserves_native_width_and_font(self) -> None:
        original_style = self.app.style().objectName()
        original_font = QFont(self.app.font())
        messages = []
        previous_handler = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
        combo = None
        try:
            self.app.setStyle("windows11")
            combo = QComboBox()
            font = QFont("Segoe UI")
            font.setPixelSize(13)
            combo.setFont(font)
            pixel_font = QFont(combo.font())
            metric = QStyle.PixelMetric.PM_MenuButtonIndicator
            native_width = self.app.style().pixelMetric(metric, None, combo)
            self.assertTrue(any("QFont::setPointSize" in message for message in messages))
            other_metric = QStyle.PixelMetric.PM_ComboBoxFrameWidth
            native_frame = self.app.style().pixelMetric(other_metric, None, combo)
            combo.setFont(QFont("Segoe UI", 10))
            native_point_width = self.app.style().pixelMetric(metric, None, combo)
            combo.setFont(pixel_font)
            messages.clear()
            self.assertTrue(install_pixel_font_style_compatibility())
            self.assertFalse(install_pixel_font_style_compatibility())
            self.assertEqual(self.app.font(), original_font)
            self.assertEqual(combo.font(), pixel_font)
            self.assertEqual(self.app.style().pixelMetric(metric, None, combo), native_width)
            self.assertEqual(self.app.style().pixelMetric(other_metric, None, combo), native_frame)
            combo.setFont(QFont("Segoe UI", 10))
            self.assertEqual(self.app.style().pixelMetric(metric, None, combo), native_point_width)
            self.assertFalse(any("QFont" in message for message in messages), messages)
        finally:
            if combo is not None:
                combo.deleteLater()
                self.app.processEvents()
            self.app.setStyle(original_style)
            qInstallMessageHandler(previous_handler)

    @unittest.skipUnless(qVersion() == "6.11.2" and "windows11" in
                         [key.lower() for key in QStyleFactory.keys()], "confirmed Windows11 Qt path")
    def test_windows11_complete_shell_with_pixel_fonts_has_no_font_warning(self) -> None:
        original_style = self.app.style().objectName()
        original_font = QFont(self.app.font())
        messages = []
        previous_handler = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
        window = None
        try:
            self.app.setStyle("windows11")
            pixel_font = QFont("Segoe UI")
            pixel_font.setPixelSize(13)
            self.app.setFont(pixel_font)
            with tempfile.TemporaryDirectory() as directory:
                window = self._window(Path(directory))
                self.assertIsNone(window._modern_shell_install_error)
                self.assertEqual(self.app.font(), pixel_font)
                for label in ("总览", "结果看板", "日志定位", "观察名单", "账号审计", "设置"):
                    window.navigate_to_page_label(label)
                    self.app.processEvents()
                for combo in window.findChildren(QComboBox):
                    before = QFont(combo.font())
                    combo.style().pixelMetric(QStyle.PixelMetric.PM_MenuButtonIndicator, None, combo)
                    self.assertEqual(combo.font(), before)
                self.assertFalse(any("QFont" in message for message in messages), messages)
                self._dispose_window(window)
                window = None
        finally:
            if window is not None:
                self._dispose_window(window)
            self.app.setFont(original_font)
            self.app.setStyle(original_style)
            qInstallMessageHandler(previous_handler)

    def test_queue_action_highlight_tracks_operation_and_not_click_selection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                self.assertEqual(window.queue_activate_button.property("legacyRole"), "tertiary")
                self.assertEqual(window.queue_run_button.property("legacyRole"), "primary")
                window.queue_active = True
                window.queue_run_source = "queue"
                window._sync_modern_status()
                self.assertTrue(window.queue_run_button.property("queueActionActive"))
                window.queue_active = False
                window._sync_modern_status()
                self.assertFalse(window.queue_run_button.property("queueActionActive"))
                window.queue_active = True
                window.queue_run_source = "current"
                window._sync_modern_status()
                self.assertFalse(window.queue_run_button.property("queueActionActive"))
                window.queue_active = False

                def apply(_path):
                    self.assertTrue(window.queue_activate_button.property("queueActionActive"))
                    return True

                with patch.object(window, "_queue_state_locked", return_value=False), patch.object(
                    window, "_selected_task_paths", return_value=[Path("synthetic.json")]
                ), patch.object(window.controller, "activate_task", side_effect=apply):
                    window._activate_selected_task()
                self.assertFalse(window.queue_activate_button.property("queueActionActive"))
                with patch.object(window, "_queue_state_locked", return_value=False), patch.object(
                    window, "_selected_task_paths", return_value=[Path("synthetic.json")]
                ), patch.object(window, "_run", return_value=None):
                    window._activate_selected_task()
                self.assertFalse(window.queue_activate_button.property("queueActionActive"))
            finally:
                window.queue_active = False
                self._dispose_window(window)

    def test_shell_wraps_every_existing_v016_page_without_recreating_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            self.assertIsInstance(window, LegacyMainWindow)
            self.assertIsNone(window._modern_shell_install_error)
            self.assertIsInstance(window.modern_overview, CompletedOverviewPage)
            self.assertEqual(window.tabs.count(), 12)  # approved filename-only log locator

            audit_wrapper = window.tabs.widget(window.audit_tab_index)
            result_wrapper = window.tabs.widget(window.result_tab_index)
            dashboard_wrapper = window.tabs.widget(window.dashboard_tab_index)
            self.assertIsInstance(audit_wrapper, ModernLegacyPage)
            self.assertIsInstance(result_wrapper, ModernLegacyPage)
            self.assertIsInstance(dashboard_wrapper, ModernLegacyPage)
            self.assertIs(audit_wrapper.legacy_page, window.account_audit_page)
            self.assertIs(result_wrapper.legacy_page, window.result_page)
            self.assertIs(dashboard_wrapper.legacy_page, window.dashboard_page)

            expected_slugs = set(window._PAGE_SLUGS.values())
            self.assertEqual(set(window.modern_feature_pages), expected_slugs)
            for slug, wrapper in window.modern_feature_pages.items():
                self.assertEqual(wrapper.page_slug, slug)
                self.assertIs(wrapper.legacy_page, window._legacy_feature_pages[slug])

            self.assertFalse(window.tabs.tabBar().isVisible())
            self.assertIs(window.centralWidget(), window._modern_root)
            self._dispose_window(window)

    def test_every_wrapped_legacy_page_becomes_visible_when_selected(self) -> None:
        """Regression: QTabWidget keeps inactive pages explicitly hidden.

        Reparenting that hidden page into a modern wrapper must clear the hidden flag,
        otherwise the wrapper renders as an empty white page on real Windows.
        """

        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            for index in range(1, window.tabs.count()):
                window.tabs.setCurrentIndex(index)
                self.app.processEvents()
                wrapper = window.tabs.widget(index)
                if wrapper is window.log_locator_page:
                    self.assertTrue(wrapper.isVisible())
                    self.assertGreater(wrapper.table.height(), 0)
                    continue
                self.assertIsInstance(wrapper, ModernLegacyPage)
                self.assertFalse(
                    wrapper.legacy_page.isHidden(),
                    f"{wrapper.page_title} legacy root remained explicitly hidden",
                )
                self.assertTrue(
                    wrapper.legacy_page.isVisibleTo(wrapper.surface),
                    f"{wrapper.page_title} legacy root is not visible inside its surface",
                )
                self.assertGreater(wrapper.legacy_page.width(), 0)
                self.assertGreater(wrapper.legacy_page.height(), 0)
            self._dispose_window(window)

    def test_sidebar_routes_through_the_original_qtabwidget(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            target = window.result_tab_index
            window.modern_sidebar.route_requested.emit(window._route_for_index(target))
            self.app.processEvents()
            self.assertEqual(window.tabs.currentIndex(), target)

            window.tabs.setCurrentIndex(window.dashboard_tab_index)
            self.app.processEvents()
            button = window.modern_sidebar._buttons[
                window._route_for_index(window.dashboard_tab_index)
            ]
            self.assertTrue(button.isChecked())
            self._dispose_window(window)

    def test_page_routes_survive_tab_reordering(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                target_widget = window.tabs.widget(window.result_tab_index)
                route = window._route_for_index(window.result_tab_index)
                self.assertEqual(route, "page:download-results")

                window.tabs.tabBar().moveTab(window.result_tab_index, 1)
                self.app.processEvents()
                moved_index = window.tabs.indexOf(target_widget)
                self.assertEqual(window._route_for_index(moved_index), route)

                window._on_modern_route_requested(route)
                self.app.processEvents()
                self.assertIs(window.tabs.currentWidget(), target_widget)
            finally:
                self._dispose_window(window)

    def test_page_routes_do_not_change_when_display_labels_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                index = window.result_tab_index
                route = window._route_for_index(index)
                window.tabs.setTabText(index, "自定义结果文案")
                self.assertEqual(window._route_for_index(index), route)
                self.assertEqual(
                    window.modern_feature_pages["download-results"].page_title,
                    "下载结果",
                )
            finally:
                self._dispose_window(window)

    def test_new_header_only_mirrors_existing_status_widgets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.global_collector_status.setText("运行中")
            window.global_engine_status.setText("后台监听")
            window.status_labels["database"].setText("正常")
            window.status_labels["volume"].setText("正常")
            window.controller.startup_state = StartupState.READY
            window._sync_modern_status()

            self.assertEqual(window.modern_header.collector_status.value.text(), "运行中")
            self.assertEqual(window.modern_header.download_status.value.text(), "后台监听")
            self.assertEqual(window.modern_header.database_status.value.text(), "正常")
            self.assertEqual(window.modern_header.volume_status.value.text(), "正常")
            self.assertEqual(window.modern_header.status_summary.text(), "运行中")
            self.assertFalse(window.modern_header.status_summary.icon().isNull())
            self.assertEqual(
                [
                    action.text()
                    for action in window.modern_header.status_menu.actions()
                    if action.isEnabled() and not action.isSeparator()
                ],
                ["前往设置"],
            )
            window.modern_header.status_menu.actions()[-1].trigger()
            self.assertIs(
                window.tabs.currentWidget(), window.modern_feature_pages["settings"]
            )
            self._dispose_window(window)

    def test_header_distinguishes_ready_idle_from_checking_without_changing_gates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                enabled_before = [(button, button.isEnabled()) for button in window.findChildren(QPushButton)]
                cases = (
                    (StartupState.BOOTSTRAPPING, "未运行", "未运行", "正常", "检查中", "neutral"),
                    (StartupState.SAFETY_CHECKING, "未运行", "未运行", "正常", "检查中", "neutral"),
                    (StartupState.READY, "未运行", "未运行", "正常", "就绪", "success"),
                    (StartupState.READY, "未知", "未运行", "正常", "检查中", "neutral"),
                    (StartupState.READY, "运行中", "未运行", "正常", "运行中", "info"),
                    (StartupState.READY, "未运行", "后台监听", "正常", "运行中", "info"),
                    (StartupState.READY, "未运行", "批量下载", "正常", "运行中", "info"),
                    (StartupState.READY, "未知", "未运行", "缺失/未配置", "待处理", "warning"),
                    (StartupState.READY, "运行失败", "未运行", "缺失/未配置", "异常", "danger"),
                    (StartupState.DEGRADED_READ_ONLY, "未运行", "未运行", "正常", "只读保护", "danger"),
                    (StartupState.CLOSING, "未运行", "未运行", "正常", "检查中", "neutral"),
                )
                with patch.object(window.controller, "health") as health:
                    for state, collector, engine, database, text, kind in cases:
                        with self.subTest(state=state, collector=collector, engine=engine, database=database):
                            window.controller.startup_state = state
                            window.global_collector_status.setText(collector)
                            window.global_engine_status.setText(engine)
                            window.status_labels["database"].setText(database)
                            window.status_labels["volume"].setText("正常")
                            window._sync_modern_status()
                            self.assertEqual(window.modern_header.status_summary.text(), text)
                            self.assertEqual(window.modern_header.status_summary.property("statusKind"), kind)
                            self.assertIs(window.controller.startup_state, state)
                            self.assertEqual([(button, button.isEnabled()) for button, _ in enabled_before], enabled_before)
                    health.assert_not_called()
            finally:
                self._dispose_window(window)

    def test_startup_and_business_methods_remain_inherited_from_v016(self) -> None:
        self.assertIs(ModernMainWindow.begin_startup_check, LegacyMainWindow.begin_startup_check)
        self.assertIs(ModernMainWindow.apply_startup_result, LegacyMainWindow.apply_startup_result)
        self.assertIs(ModernMainWindow.closeEvent, LegacyMainWindow.closeEvent)


if __name__ == "__main__":
    unittest.main()
