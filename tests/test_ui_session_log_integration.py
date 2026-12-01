from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QDesktopServices
from test_search_index_readonly import temporary_root
import test_modern_feature_reflow as reflow


class UiSessionLogIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.helper=reflow.ModernFeatureReflowTests();self.helper.app=self.app
        self.root=Path(temporary_root().name);self.window=self.helper._window(self.root)

    def tearDown(self):self.helper._dispose_window(self.window)

    def test_two_real_gui_entries_store_independent_complete_session_text(self):
        w=self.window
        w._append_info(w.queue_output,"队列反馈");w._append_info(w.collector_output,"服务反馈")
        queue=w._ui_session_logs["queue"].model;collector=w._ui_session_logs["collector"].model
        self.assertIn("队列反馈",queue.path.read_text(encoding="utf-8"));self.assertNotIn("服务反馈",queue.path.read_text(encoding="utf-8"))
        self.assertIn("服务反馈",collector.path.read_text(encoding="utf-8"));self.assertNotEqual(queue.path,collector.path)

    def test_original_collector_replacement_and_other_result_full_text_contracts(self):
        w=self.window;w._append_info(w.collector_output,"服务启动")
        w._replace_info(w.collector_output,"迁移结果1","迁移结果2")
        self.assertNotIn("服务启动",w.collector_output.toPlainText())
        self.assertIn("服务启动",w._ui_session_logs["collector"].model.path.read_text(encoding="utf-8"))
        long="\n".join(f"完整结果{i}" for i in range(5001))
        for output in (w.watchlist_output,w.post_output,w.settings_output,w.account_audit_output):
            w._replace_info(output,long)
            self.assertIn("完整结果0",output.toPlainText());self.assertIn("完整结果5000",output.toPlainText())
            self.assertEqual(output.document().maximumBlockCount(),0)

    def test_reinstall_is_idempotent_and_does_not_duplicate_transcript(self):
        w=self.window;original=w._ui_session_logs
        w._install_ui_session_logs();self.assertIs(w._ui_session_logs,original)
        w._append_info(w.queue_output,"只写一次")
        self.assertEqual(original["queue"].model.path.read_text(encoding="utf-8").count("只写一次"),1)

    def test_full_entry_opens_exact_known_file_and_failure_reports_no_success(self):
        w=self.window;w._append_info(w.queue_output,"合成反馈");channel=w._ui_session_logs["queue"]
        with patch.object(QDesktopServices,"openUrl",return_value=False) as opened:
            w._open_ui_session_log("queue")
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()),channel.model.path)
        self.assertIn("未能打开",w.queue_monitor_widget.log_surface.notice.text())

    def test_failed_writer_keeps_original_gui_result_without_business_call(self):
        w=self.window;channel=w._ui_session_logs["collector"]
        with patch.object(channel.model,"_write",side_effect=OSError("合成保存失败")):
            w._append_info(w.collector_output,"原操作结果仍成功")
        self.assertIn("原操作结果仍成功",w.collector_output.toPlainText())
        self.assertTrue(channel.model.failed)
