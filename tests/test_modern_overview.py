from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QFrame, QGroupBox, QLabel, QPushButton

from douk_manager.config import AppConfig
from douk_manager.core.download_summary import AccountStatus
from douk_manager.startup import StartupState
from douk_manager.ui.shell.main_window import ModernMainWindow
from douk_manager.ui.theme.theme_manager import ThemeMode
from douk_manager.ui.widgets.centered_action import _content_rects


class ModernOverviewTests(unittest.TestCase):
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
        for timer_name in ("_modern_status_timer", "poll_timer"):
            timer = getattr(window, timer_name, None)
            if timer is not None:
                timer.stop()
        overview = getattr(window, "modern_overview", None)
        if overview is not None:
            overview._timer.stop()
            overview._clock_timer.stop()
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

    def test_overview_wraps_original_v016_controls_instead_of_recreating_them(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))

            self.assertIs(window.tabs.widget(0), window.modern_overview)
            self.assertTrue(
                window._legacy_overview_page.isAncestorOf(window.startup_recheck_button)
            )
            self.assertTrue(
                window._legacy_overview_page.isAncestorOf(window.startup_log_button)
            )
            self.assertTrue(
                window._legacy_overview_page.isAncestorOf(window.startup_details)
            )
            self._dispose_window(window)

    def test_metric_cards_render_only_values_from_real_dashboard_snapshot_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            snapshot = SimpleNamespace(
                fingerprint=SimpleNamespace(
                    normalized_path="task.log",
                    size=123,
                    mtime_ns=456,
                ),
                planned_count=12,
                started_count=10,
                completed_with_anomaly_count=2,
                not_started_count=2,
                complete=False,
                reliable=False,
                reliability_reasons=("任务被中断",),
                main_status_counts=(),
                pre_start_error_count=0,
                task_log=Path("DownloadTask_demo.log"),
                ended_at=None,
                duration_seconds=45,
            )

            window.modern_overview._refresh_snapshot(snapshot)

            self.assertEqual(
                window.modern_overview.metrics["planned"].value_label.text(), "12"
            )
            self.assertEqual(
                window.modern_overview.metrics["started"].value_label.text(), "—"
            )
            self.assertEqual(
                window.modern_overview.metrics["complete"].value_label.text(), "—"
            )
            self.assertEqual(
                window.modern_overview.metrics["reliable"].value_label.text(), "需复核"
            )
            self.assertEqual(
                window.modern_overview.metrics["anomaly"].value_label.text(), "—"
            )
            self.assertEqual(
                window.modern_overview.metrics["not_started"].value_label.text(), "—"
            )
            self._dispose_window(window)

    def test_completed_overview_requests_its_log_projection_after_startup_ready(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.controller.startup_state = StartupState.READY

            with patch.object(
                window,
                "_submit_coalesced_background",
                return_value="synthetic-completed-overview",
            ) as submit:
                window.modern_overview.request_real_dashboard_refresh()

            submit.assert_called_once()
            spec = submit.call_args.args[0]
            self.assertEqual(spec.task_type, "completed_overview")
            self.assertEqual(spec.resource_keys, frozenset({"result_logs"}))
            self._dispose_window(window)

    def test_startup_refreshes_only_the_visible_result_consumer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                overview._timer.stop()
                window.controller.startup_state = StartupState.READY
                window.refresh_tasks = Mock()
                result_refreshes = []
                window.refresh_results = lambda: result_refreshes.append(True)
                window.refresh_watchlist = Mock()

                window._refresh_noncritical_after_startup()

                window.refresh_tasks.assert_called_once_with()
                window.refresh_watchlist.assert_called_once_with()
                self.assertEqual(result_refreshes, [])

                window.controller.startup_state = StartupState.SAFETY_CHECKING
                window.tabs.setCurrentIndex(window.result_tab_index)
                window.controller.startup_state = StartupState.READY

                window._refresh_noncritical_after_startup()

                self.assertEqual(result_refreshes, [True])
            finally:
                self._dispose_window(window)

    def test_hidden_completed_overview_waits_until_activated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                overview._timer.stop()
                window.controller.startup_state = StartupState.SAFETY_CHECKING
                window.tabs.setCurrentIndex(window.result_tab_index)
                window.controller.startup_state = StartupState.READY
                overview._initial_refresh_requested = False

                with patch.object(
                    window,
                    "_submit_coalesced_background",
                    return_value="synthetic-completed-overview",
                ) as submit:
                    overview.refresh_from_host()
                    self.app.processEvents()
                    submit.assert_not_called()

                    window.tabs.setCurrentIndex(0)

                submit.assert_called_once()
                self.assertEqual(submit.call_args.args[0].task_type, "completed_overview")
            finally:
                self._dispose_window(window)

    def test_watchlist_reminder_is_a_prominent_primary_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            button = window.modern_overview.watchlist_reminder

            self.assertEqual(button.objectName(), "modernOverviewAttentionAction")
            self.assertEqual(button.property("overviewAction"), "primary")
            self.assertGreaterEqual(button.minimumWidth(), 132)
            self._dispose_window(window)

    def test_safety_summary_mirrors_current_state_and_stage_near_watchlist_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            overview = window.modern_overview
            window.controller.startup_state = StartupState.READY
            window.startup_stage_label.setText("SNAPSHOT")

            overview._refresh_startup(window)
            overview.set_viewport_width(1200)

            self.assertEqual(overview.startup_status_value.text(), "READY")
            self.assertEqual(overview.startup_stage_value.text(), "SNAPSHOT")
            self.assertEqual(
                overview.startup_status_value.property("startupKind"), "success"
            )
            self.assertFalse(overview.startup_summary_panel.isHidden())
            self.assertGreaterEqual(overview.startup_summary_panel.minimumWidth(), 240)
            self.assertGreaterEqual(overview.startup_summary_panel.minimumHeight(), 40)
            self.assertLessEqual(overview.startup_summary_panel.minimumHeight(), 44)
            self.assertGreaterEqual(overview.clock_date.font().pixelSize(), 16)
            self.assertGreaterEqual(overview.clock_time.font().pixelSize(), 28)
            self.assertEqual(overview.layout.contentsMargins().top(), 6)

            overview.set_viewport_width(900)
            self.assertTrue(overview.startup_summary_panel.isHidden())
            overview.set_viewport_width(1200)
            self.assertFalse(overview.startup_summary_panel.isHidden())
            self._dispose_window(window)

    def test_isolated_preview_fixture_populates_dashboard_without_requesting_runtime_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"DOUK_MANAGER_PREVIEW_MOCK_DATA": "1"}):
                window = self._window(Path(directory))
                overview = window.modern_overview

                self.assertTrue(overview._preview_mock_data)
                self.assertEqual(overview.title.text(), "运行总览")
                self.assertIsNone(
                    window.modern_sidebar.findChild(QFrame, "modernSidebarProfile")
                )
                self.assertIsNone(
                    overview.findChild(QFrame, "modernClockPanel")
                )
                self.assertEqual(
                    overview.metrics["planned"].value_label.text(), "1,200"
                )
                self.assertEqual(len(overview.trend_chart._series), 3)
                self.assertEqual(overview.throughput_value.text(), "8.0 账号/分钟")
                self.assertEqual(len(overview.throughput_chart._values), 0)
                self.assertEqual(
                    len(overview.queue_card.findChildren(type(overview.queue_state_value), "modernQueueStatus")),
                    0,
                )
                self.assertEqual(
                    len(overview.attention_card.findChildren(type(overview.queue_state_value), "modernAttentionTitle")),
                    5,
                )

                window.controller.startup_state = StartupState.READY
                window.refresh_result_dashboard = Mock()
                overview.request_real_dashboard_refresh()
                window.refresh_result_dashboard.assert_not_called()
                self._dispose_window(window)

    def test_read_only_protection_is_presented_as_safe_mode_without_auto_expanding_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
            window.modern_overview.set_diagnostics_expanded(False)

            window.modern_overview._refresh_startup(window)

            self.assertEqual(window.modern_overview.startup_badge.text(), "只读保护")
            self.assertFalse(window.modern_overview._diagnostics_expanded)
            self.assertFalse(window._legacy_overview_page.isVisible())
            self.assertIn("安全运行模式", window.modern_overview.startup_badge.toolTip())
            self._dispose_window(window)

    def test_dark_theme_expanded_diagnostics_use_the_modern_surface(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                window._modern_theme.set_mode(ThemeMode.DARK)
                overview.set_diagnostics_expanded(True)
                self.app.processEvents()

                legacy_root = window._legacy_overview_page
                self.assertTrue(legacy_root.property("legacyRoot"))
                groups = legacy_root.findChildren(QGroupBox)
                self.assertEqual({group.title() for group in groups},
                                 {"启动安全检查", "数据与服务状态"})
                self.assertTrue(all(group.property("legacyCard") for group in groups))
                self.assertTrue(window.startup_details.property("legacyModernized"))

                # v8 uses the theme's surface token, not the old pale inner panel.
                for group in groups:
                    image = group.grab().toImage()
                    self.assertGreater(image.width(), 30)
                    self.assertGreater(image.height(), 30)
                    self.assertEqual(image.pixelColor(8, 25).name(), "#0e1b2b")
            finally:
                self._dispose_window(window)

    def test_v8_diagnostics_reuses_original_actions_in_separate_risk_sections(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                overview.set_diagnostics_expanded(True)
                self.app.processEvents()
                root = window._legacy_overview_page
                read_card = root.findChild(QFrame, "modernDiagnosticReadCard")
                write_card = root.findChild(QFrame, "modernDiagnosticWriteCard")
                self.assertIsNotNone(read_card)
                self.assertIsNotNone(write_card)
                self.assertTrue(read_card.isAncestorOf(window.startup_log_button))
                self.assertTrue(read_card.isAncestorOf(window.refresh_status_button))
                self.assertTrue(write_card.isAncestorOf(window.startup_recheck_button))
                self.assertTrue(write_card.isAncestorOf(window.manual_backup_button))
                self.assertEqual(window.startup_copy_button.text(), "复制启动诊断")
                self.assertEqual(len(overview.task_card.findChildren(QPushButton)), 1)
                self.assertEqual(len(overview.task_details), 3)
                self.assertFalse(window.overview_output.isVisible())
                window.overview_output.setPlainText("合成诊断输出")
                self.app.processEvents()
                self.assertTrue(window.overview_output.isVisible())
            finally:
                self._dispose_window(window)

    def test_v8_maximized_work_cards_stay_equal_height_and_actions_fit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(2560, 1400)
                self.app.processEvents()
                overview = window.modern_overview
                cards = (overview.task_card, overview.queue_card, overview.attention_card)
                heights = [card.height() for card in cards]
                self.assertLessEqual(max(heights) - min(heights), 2)
                self.assertGreater(min(heights), 280)
                for card, action in (
                    (overview.task_card, overview.task_button),
                    (overview.queue_card, overview.queue_button),
                    (overview.attention_card, overview.dashboard_button),
                ):
                    self.assertGreaterEqual(action.geometry().left(), 0)
                    self.assertLessEqual(action.geometry().right(), card.width())
                    self.assertLessEqual(action.geometry().bottom(), card.height())
                self.assertLess(
                    overview.task_button.geometry().top()
                    - overview.task_guidance.geometry().bottom(),
                    140,
                )
            finally:
                self._dispose_window(window)

    def test_v8_top_application_controls_follow_theme_without_changing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                window._modern_theme.set_mode(ThemeMode.LIGHT)
                self.app.processEvents()
                self.assertEqual(overview.diagnostic_toggle.text(), "诊断")
                self.assertFalse(overview.diagnostic_toggle.icon().isNull())
                self.assertFalse(overview.refresh_button.icon().isNull())
                self.assertFalse(window.modern_header.status_summary.icon().isNull())
                self.assertEqual(window.modern_header.theme_button.toolTip(), "切换到深色主题")
                overview.set_diagnostics_expanded(True)
                self.assertEqual(overview.diagnostic_toggle.text(), "收起诊断")
                window._modern_theme.set_mode(ThemeMode.DARK)
                self.app.processEvents()
                self.assertEqual(window.modern_header.theme_button.toolTip(), "切换到白色主题")
                self.assertFalse(window.modern_header.theme_button.icon().isNull())
                self.assertFalse(overview.diagnostic_toggle.icon().isNull())
                self.assertFalse(overview.refresh_button.icon().isNull())
            finally:
                self._dispose_window(window)

    def test_v8_result_donut_and_legend_keep_all_nonzero_categories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                counts = tuple((status, index + 1) for index, status in enumerate(AccountStatus))
                overview._refresh_snapshot(SimpleNamespace(
                    main_status_counts=counts,
                    planned_count=23,
                    started_count=21,
                    pre_start_error_count=1,
                    not_started_count=1,
                    reliable=True,
                ))
                segments = overview.donut_chart._segments
                self.assertEqual(len(segments), 8)
                self.assertTrue(all(value > 0 for _, value in segments))
                for label, value in segments:
                    self.assertTrue(any(row.name_label.text() == label and row.count_label.text() == str(value)
                                        for row in overview.composition_legend.rows))
            finally:
                self._dispose_window(window)

    def test_v11_chart_header_and_composition_geometry_at_maximized_size(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(2560, 1400)
                self.app.processEvents()
                overview = window.modern_overview
                trend = overview.trend_card
                title = trend.findChild(QLabel, "modernSectionTitle")
                legends = trend.findChildren(QLabel, "modernChartLegend")
                self.assertEqual(len(legends), 3)
                title_y = title.mapTo(trend, QPoint(0, title.height() // 2)).y()
                for legend in legends:
                    legend_y = legend.mapTo(trend, QPoint(0, legend.height() // 2)).y()
                    self.assertLessEqual(abs(title_y - legend_y), 8)

                card = overview.composition_card
                heading = card.findChild(QLabel, "modernSectionTitle")
                note = card.findChild(QLabel, "modernSectionNote")
                self.assertLessEqual(note.y() - heading.geometry().bottom(), 12)
                self.assertLessEqual(overview.donut_chart.y() - note.geometry().bottom(), 28)
                self.assertEqual(overview.donut_chart.size().width(), 236)
                self.assertEqual(overview.donut_chart.size().height(), 236)
                self.assertLessEqual(abs(heading.y() - overview.composition_legend.y()), 2)
                self.assertLessEqual(overview.composition_legend.geometry().right(), card.width())
            finally:
                self._dispose_window(window)

    def test_v11_status_and_page_actions_center_without_changing_collapse(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                for button in (window.modern_header.status_summary,
                               overview.refresh_button, overview.diagnostic_toggle):
                    icon_rect, text_rect = _content_rects(button)
                    self.assertLessEqual(abs(
                        (icon_rect.left() + text_rect.right()) / 2
                        - button.width() / 2
                    ), 1)
                self.assertTrue(overview.diagnostic_toggle.center_icon_text)
                self.assertTrue(overview.diagnostic_toggle.property("v11Outline"))
                self.assertTrue(window.modern_header.status_summary.center_icon_text)
                self.assertTrue(window.modern_header.theme_button.property("v11OverviewActive"))
                overview.set_diagnostics_expanded(True)
                self.assertFalse(overview.diagnostic_toggle.center_icon_text)
                self.assertFalse(overview.diagnostic_toggle.property("v11Outline"))
                self.assertEqual(overview.diagnostic_toggle.text(), "收起诊断")
                overview.set_diagnostics_expanded(False)
                self.assertTrue(overview.diagnostic_toggle.center_icon_text)
                self.assertTrue(overview.diagnostic_toggle.property("v11Outline"))
                self.assertTrue(window.navigate_to_page_label("结果看板"))
                self.assertFalse(window.modern_header.status_summary.center_icon_text)
                self.assertFalse(window.modern_header.theme_button.property("v11OverviewActive"))
                self.assertTrue(window.navigate_to_page_label("总览"))
                self.assertTrue(window.modern_header.status_summary.center_icon_text)
                self.assertTrue(window.modern_header.theme_button.property("v11OverviewActive"))
            finally:
                self._dispose_window(window)

    def test_v11_dark_outlines_are_limited_to_actionable_controls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                overview = window.modern_overview
                window._modern_theme.set_mode(ThemeMode.DARK)
                self.app.processEvents()
                self.assertEqual(window._modern_theme.palette.border, "#22344B")
                stylesheet = window._modern_theme.stylesheet()
                self.assertIn('QPushButton#modernThemeToggle[v11OverviewActive="true"] { border-color: #547899; }', stylesheet)
                self.assertIn('QPushButton[v11Outline="true"]:enabled:!hover', stylesheet)
                for control in (overview.refresh_button, overview.watchlist_all_button,
                                overview.queue_button, overview.dashboard_button,
                                overview.attention_filter, overview.attention_previous,
                                overview.attention_next):
                    self.assertTrue(control.property("v11Outline"))
                for name in ("modernDiagnosticReadCard", "modernDiagnosticWriteCard"):
                    card = window._legacy_overview_page.findChild(QFrame, name)
                    self.assertTrue(card.findChildren(QPushButton))
                    self.assertTrue(all(button.property("v11Outline")
                                        for button in card.findChildren(QPushButton)))
            finally:
                self._dispose_window(window)


if __name__ == "__main__":
    unittest.main()
