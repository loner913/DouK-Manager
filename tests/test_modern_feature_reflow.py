from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QFrame,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from douk_manager.ui.pages.feature_reflow import reflow_feature_page
from douk_manager.config import AppConfig
from douk_manager.ui.pages.legacy_page import ModernLegacyPage
from douk_manager.ui.shell.main_window import ModernMainWindow


class ModernFeatureReflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, root: Path) -> ModernMainWindow:
        (root / "Data").mkdir(parents=True, exist_ok=True)
        AppConfig(engine_exe=str(root / "Engine" / "main.exe"), video_root=str(root / "Video"),
                  index_root=str(root / "Index"), old_screenshot_dir=str(root / "Old"),
                  collector_token="SYNTHETIC_ONLY").save(root / "Data" / "app_config.json")
        self._home_patch = patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(root)})
        self._home_patch.start()
        window = ModernMainWindow()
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

    def _page(self, window: ModernMainWindow, legacy_label: str) -> ModernLegacyPage:
        return window.modern_feature_pages[window._PAGE_SLUGS[legacy_label]]

    def test_every_feature_page_gets_its_reflow_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            for slug, wrapper in window.modern_feature_pages.items():
                self.assertIsInstance(wrapper, ModernLegacyPage)
                self.assertIsNone(
                    wrapper.layout_reflow_error,
                    f"{slug} reflow failed: {wrapper.layout_reflow_error}",
                )
                self.assertEqual(wrapper.layout_profile, slug)
                self.assertTrue(wrapper.legacy_page.property("legacyReflowed"))
                cards = [
                    frame
                    for frame in wrapper.legacy_page.findChildren(QFrame)
                    if frame.property("legacySectionCard")
                ]
                self.assertGreater(len(cards), 0, f"{slug} has no modern section cards")
                self.assertTrue(
                    all(card.property("legacyGeometryPolished") for card in cards),
                    f"{slug} has a section card without Windows geometry polish",
                )
            self._dispose_window(window)

    def test_reflow_keeps_original_v016_controls_inside_original_pages(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            controls = {
                "账号任务": window.task_expression,
                "账号审计": window.account_audit_table,
                "批次生成": window.batch_start,
                "下载队列": window.task_list,
                "账号采集": window.collector_output,
                "观察名单": window.watchlist_table,
                "截图与索引": window.post_output,
                "下载结果": window.result_table,
                "结果看板": window.dashboard_account_table,
                "设置": window.engine_edit,
            }
            for label, control in controls.items():
                wrapper = self._page(window, label if label != "设置" else "路径与安全设置")
                self.assertTrue(
                    wrapper.legacy_page.isAncestorOf(control),
                    f"{label} control was recreated or detached from the original page",
                )
            settings_wrapper = self._page(window, "路径与安全设置")
            self.assertTrue(
                settings_wrapper.legacy_page.isAncestorOf(
                    window.startup_snapshot_edit
                )
            )
            action_holder = window.path_save_button.parentWidget()
            self.assertIs(action_holder, window.settings_save_button.parentWidget())
            self.assertIsNotNone(action_holder)
            self.assertTrue(action_holder.property("legacyLayoutHolder"))
            action_card = action_holder.parentWidget()
            self.assertIsNotNone(action_card)
            self.assertTrue(action_card.property("legacySectionCard"))
            self.assertIn(
                "保存与重新验证",
                [
                    label.text()
                    for label in action_card.findChildren(QLabel)
                    if label.property("legacySectionTitle")
                ],
            )
            self._dispose_window(window)

    def test_compact_forms_do_not_absorb_tall_window_whitespace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            task_group = window.task_expression.parentWidget()
            self.assertIsNotNone(task_group)
            self.assertEqual(
                task_group.sizePolicy().verticalPolicy(),
                QSizePolicy.Policy.Maximum,
            )
            self.assertEqual(
                window.result_table.sizePolicy().verticalPolicy(),
                QSizePolicy.Policy.Expanding,
            )
            self._dispose_window(window)

    def test_reviewed_numeric_fields_hide_mouse_stepper_buttons(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                for spin in (
                    window.task_private_days,
                    window.account_audit_error_threshold,
                    window.account_audit_minimum_runs,
                    window.queue_move_position,
                ):
                    self.assertEqual(
                        spin.buttonSymbols(),
                        QAbstractSpinBox.ButtonSymbols.NoButtons,
                    )
                    self.assertFalse(spin.lineEdit().isReadOnly())
            finally:
                self._dispose_window(window)

    def test_account_audit_details_card_matches_decision_card_height(self) -> None:
        # Coverage ID retained; v1.1 replaces bottom-card equal height with an
        # in-page 430px details drawer and a viewport-persistent decision bar.
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                wrapper = self._page(window, "账号审计")
                window.resize(2560, 1400)
                window.tabs.setCurrentWidget(wrapper)
                self.app.processEvents()
                card = wrapper.findChild(
                    QFrame, "modernAuditDetailsCard"
                )

                self.assertIsNotNone(card)
                decision_card = wrapper.findChild(
                    QFrame, "modernAuditDecisionCard"
                )
                self.assertIsNotNone(decision_card)
                self.assertEqual(card.minimumWidth(), 430)
                self.assertEqual(card.maximumWidth(), 430)
                self.assertTrue(card.isAncestorOf(window.account_audit_details))
                self.assertTrue(decision_card.isAncestorOf(window.account_audit_apply_button))
                self.assertTrue(wrapper.legacy_page.isAncestorOf(card))
                self.assertTrue(wrapper.legacy_page.isAncestorOf(window.account_audit_table))
                bottom = decision_card.mapTo(wrapper.scroll.viewport(), decision_card.rect().bottomLeft())
                self.assertTrue(wrapper.scroll.viewport().rect().contains(bottom))
                self.assertGreater(decision_card.geometry().top(), window._audit_page_presenter.results.geometry().top())
            finally:
                self._dispose_window(window)

    def test_vertical_output_uses_available_height_even_when_empty(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            try:
                window.resize(2560, 1400)
                window.tabs.setCurrentWidget(self._page(window, "账号任务"))
                self.app.processEvents()
                height = window.task_output.height()
                self.assertGreater(height, 350)
                window.task_output.setPlainText("\n".join("synthetic output" for _ in range(500)))
                self.app.processEvents()
                self.assertAlmostEqual(window.task_output.height(), height, delta=4)
                self.assertGreater(window.task_output.verticalScrollBar().maximum(), 0)
                window.task_output.clear()
                self.app.processEvents()
                self.assertAlmostEqual(window.task_output.height(), height, delta=4)
            finally:
                self._dispose_window(window)

    def test_unknown_reflow_slug_logs_and_uses_generic_profile(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("synthetic"))
        with self.assertLogs(
            "douk_manager.ui.pages.feature_reflow", level="WARNING"
        ) as captured:
            self.assertEqual(reflow_feature_page(page, "unknown-page"), "generic")
        self.assertIn("unknown-page", "\n".join(captured.output))

    def test_reflowed_pages_remain_visible_when_navigated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            for index in range(1, window.tabs.count()):
                window.tabs.setCurrentIndex(index)
                self.app.processEvents()
                wrapper = window.tabs.widget(index)
                if wrapper is window.log_locator_page:
                    self.assertTrue(wrapper.isVisible())
                    continue
                self.assertIsInstance(wrapper, ModernLegacyPage)
                self.assertTrue(wrapper.isVisible())
                self.assertTrue(wrapper.legacy_page.isVisibleTo(wrapper.surface))
            self._dispose_window(window)


if __name__ == "__main__":
    unittest.main()
