"""Contracts for repeated render calls during background completion."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QLabel

from douk_manager.gui import MainWindow, ENGINE_MODE_MONITOR
from douk_manager.startup import StartupState
from douk_manager.ui.pages.queue_page import QueueMonitorWidget


class StatusRefreshTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_same_value_skips_style_but_mode_can_change_text(self):
        paths = SimpleNamespace(master_settings="a", collector_excel="b", screenshot_inbox="c",
                                video_root="d", index_root="e")
        engine = QLabel()
        window = SimpleNamespace(
            controller=SimpleNamespace(startup_state=StartupState.READY, paths=paths),
            status_labels={"engine_running": QLabel(), "installed": QLabel()},
            account_summary=QLabel(), global_collector_status=QLabel(), global_engine_status=engine,
            collector_path_label=QLabel(), screenshot_path_label=QLabel(),
            video_path_label=QLabel(), index_path_label=QLabel(),
        )
        health = {"engine_running": True}
        with patch.object(MainWindow, "_post_page_sync_paths"), \
                patch.object(engine, "style", return_value=Mock()) as style, \
                patch.object(engine, "setText", wraps=engine.setText) as text:
            MainWindow._render_health_snapshot(window, health)
            self.assertEqual(engine.text(), "批量下载")
            self.assertIs(window.status_labels["installed"].property("ok"), False)
            MainWindow._render_health_snapshot(window, health)
            text.assert_called_once()
            MainWindow._render_health_snapshot(window, dict(health, engine_mode=ENGINE_MODE_MONITOR))
            self.assertEqual(engine.text(), "后台监听")
            style.return_value.polish.assert_called_once_with(engine)
            MainWindow._render_health_snapshot(window, {})
            self.assertEqual(engine.text(), "未运行")
            self.assertEqual(style.return_value.polish.call_count, 2)
            self.assertEqual(style.return_value.unpolish.call_count, 2)

    def test_tick_reuse_and_invalidation(self):
        monitor = SimpleNamespace(owner=SimpleNamespace())
        dot = QLabel()
        dot.resize(24, 24)
        mark = QueueMonitorWidget._mark
        mark(monitor, dot, "✓")
        first = dot.pixmap().cacheKey()
        mark(monitor, dot, "✓")
        self.assertEqual(dot.pixmap().cacheKey(), first)
        mark(monitor, dot, "!")
        self.assertEqual(dot.text(), "!")
        mark(monitor, dot, "✓")
        self.assertFalse(dot.pixmap().isNull())
        monitor.owner._modern_theme = SimpleNamespace(mode=SimpleNamespace(value="dark"))
        previous = dot.pixmap().cacheKey()
        mark(monitor, dot, "✓")
        self.assertNotEqual(dot.pixmap().cacheKey(), previous)
        dot.resize(30, 30)
        mark(monitor, dot, "✓")
        self.assertEqual(dot.pixmap().width(), 26)
