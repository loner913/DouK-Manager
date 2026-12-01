from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from douk_manager.ui.theme.theme_manager import ThemeMode
from test_search_index_readonly import temporary_root
import test_modern_feature_reflow as reflow


class UiSessionLogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.helper=reflow.ModernFeatureReflowTests();self.helper.app=self.app
        self.window=self.helper._window(Path(temporary_root().name))

    def tearDown(self):self.helper._dispose_window(self.window)

    def test_empty_status_and_original_editor_identity(self):
        w=self.window;queue=w.queue_monitor_widget.log_surface;collector=w._collector_page_presenter.log_surface
        self.assertIs(queue.output,w.queue_output);self.assertIs(collector.output,w.collector_output)
        for surface in (queue,collector):
            self.assertEqual(surface.badge.text(),"暂无输出");self.assertFalse(surface.full.isEnabled())
            self.assertEqual(surface.title.font().pixelSize(),14)
            self.assertEqual(surface.badge.font().pixelSize(),12)
        self.assertEqual(w.queue_output.minimumHeight(),176);self.assertEqual(w.queue_output.maximumHeight(),176)
        self.assertEqual(w.collector_output.minimumHeight(),72);self.assertEqual(w.collector_output.maximumHeight(),216)

    def test_light_dark_status_and_path_survive_theme_changes_without_duplicate_writes(self):
        w=self.window;w._append_info(w.queue_output,"已保存的合成反馈");channel=w._ui_session_logs["queue"]
        before=channel.model.path.read_bytes()
        for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
            w._modern_theme.set_mode(mode);self.app.processEvents()
            surface=w.queue_monitor_widget.log_surface;surface.location.setChecked(True)
            self.assertIn(channel.model.path.name,surface.path.text())
            self.assertEqual(surface.badge.text(),"全文已保存")
        self.assertEqual(channel.model.path.read_bytes(),before)

    def test_partial_status_is_visible_and_does_not_claim_full_file(self):
        w=self.window;w._append_info(w.queue_output,"已确认前缀");channel=w._ui_session_logs["queue"]
        with patch.object(channel.model,"_write",side_effect=OSError("合成保存失败")):
            w._append_info(w.queue_output,"未确认后续")
        surface=w.queue_monitor_widget.log_surface
        self.assertEqual(surface.badge.text(),"全文未完整保存")
        self.assertEqual(surface.full.text(),"打开已保存部分")
        self.assertIn("已暂停界面截断",surface.notice.text())
        self.assertTrue(surface.full.isEnabled())
