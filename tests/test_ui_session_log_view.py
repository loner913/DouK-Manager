from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtWidgets import QApplication, QTextEdit, QVBoxLayout, QWidget
from douk_manager.gui import MainWindow
from douk_manager.ui.session_log import SessionLog
from douk_manager.ui.widgets.session_log_view import SessionLogChannel, SessionLogSurface
from test_search_index_readonly import temporary_root


class UiSessionLogViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=Path(temporary_root().name);self.owner=QWidget();self.owner._open_ui_session_log=Mock()
        self.output=QTextEdit();self.output.setReadOnly(True)
        self.surface=SessionLogSurface(self.output,"collector",self.owner)
        layout=QVBoxLayout(self.owner);layout.addWidget(self.surface)
        self.channel=SessionLogChannel(self.output,SessionLog(self.root/"Logs/Manager",self.root,"collector"),self.owner)
        self.surface.bind(self.channel);self.owner.resize(1200,460);self.owner.show();self.app.processEvents()

    def tearDown(self):
        self.owner.close();self.owner.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents()

    def test_original_entry_limits_display_only_after_full_transcript_saved(self):
        text="\n".join(f"消息{i}" for i in range(5001))
        MainWindow._append_info(self.output,text)
        self.assertEqual(self.output.document().blockCount(),5000)
        self.assertNotIn("] 消息0\n",self.output.toPlainText())
        self.assertIn("] 消息0\n",self.channel.model.path.read_text(encoding="utf-8"))
        self.assertIn("较早1段",self.surface.notice.text())

    def test_failed_storage_disables_cap_before_new_message_and_retains_text(self):
        with patch.object(self.channel.model,"_write",side_effect=OSError("合成失败")):
            MainWindow._append_info(self.output,"\n".join(f"消息{i}" for i in range(5001)))
        self.assertEqual(self.output.document().maximumBlockCount(),0)
        self.assertEqual(self.output.document().blockCount(),5001)
        self.assertIn("全文未完整保存",self.surface.badge.text());self.assertFalse(self.surface.full.isEnabled())

    def test_html_looking_log_is_literal_and_unregistered_rich_document_is_untouched(self):
        MainWindow._append_info(self.output,"<table><tr><td>原文字</td></tr></table>")
        self.assertIn("<table>",self.output.toPlainText());self.assertEqual(len(self.output.document().rootFrame().childFrames()),0)
        other=QTextEdit(self.owner);other.setHtml("<table><tr><td>统计</td></tr></table>")
        self.assertEqual(other.document().maximumBlockCount(),0)
        self.assertGreater(len(other.document().rootFrame().childFrames()),0)

    def test_replace_changes_current_text_without_deleting_session_history(self):
        MainWindow._append_info(self.output,"先前反馈")
        MainWindow._replace_info(self.output,"迁移结果")
        self.assertNotIn("先前反馈",self.output.toPlainText())
        self.assertIn("先前反馈",self.channel.model.path.read_text(encoding="utf-8"))
        self.assertEqual(self.channel.model.snapshot().prior,1)

    def test_paused_anchor_survives_head_eviction_while_retained(self):
        self.channel.receive("\n".join(f"锚点{i}" for i in range(5000)))
        cursor=self.output.textCursor();cursor.setPosition(self.output.document().findBlockByNumber(2000).position())
        self.output.setTextCursor(cursor);self.output.ensureCursorVisible();self.app.processEvents()
        self.channel.set_paused(True)
        before=self.output.cursorForPosition(QPoint(2,2)).block().text()
        self.channel.receive("新增1\n新增2\n新增3");self.app.processEvents()
        self.assertEqual(self.output.cursorForPosition(QPoint(2,2)).block().text(),before)

    def test_normal_follow_reaches_latest_after_large_capped_insertion(self):
        self.channel.receive("\n".join(f"跟随段{i}" for i in range(6000)))
        for _ in range(4):self.app.processEvents()
        bar=self.output.verticalScrollBar()
        self.assertEqual(bar.value(),bar.maximum())
        last=self.output.cursorForPosition(QPoint(8,self.output.viewport().height()-4)).block().text()
        self.assertEqual(last,"跟随段5999")

    def test_storage_failure_after_clipping_reports_actual_retained_count(self):
        self.channel.receive("\n".join(f"原文{i}" for i in range(6000)))
        with patch.object(self.channel.model,"_write",side_effect=OSError("合成存档失败")):
            self.channel.receive("\n".join(f"新增{i}" for i in range(100)))
        for _ in range(4):self.app.processEvents()
        self.assertEqual(self.output.document().blockCount(),5100)
        self.assertEqual(self.channel.model.snapshot().kept,5100)
        self.assertIn("当前5100段仍保留",self.surface.notice.text())
        self.assertIn("完整保存6000段",self.surface.notice.text())
        self.assertEqual(self.output.document().maximumBlockCount(),0)

    def test_copy_and_file_open_are_explicit_user_actions(self):
        self.channel.receive("当前显示文字")
        clipboard=Mock()
        with patch.object(QApplication,"clipboard",return_value=clipboard):
            clipboard.setText.assert_not_called();self.owner._open_ui_session_log.assert_not_called()
            self.surface.copy.click();clipboard.setText.assert_called_once_with(self.output.toPlainText())
            self.surface.full.click();self.owner._open_ui_session_log.assert_called_once_with("collector")

    def test_late_delivery_after_editor_destroyed_does_not_write(self):
        self.channel.receive("先前消息");before=self.channel.model.path.read_bytes()
        self.output.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        self.channel.receive("晚到消息")
        self.assertEqual(self.channel.model.path.read_bytes(),before)

    def test_non_qt_old_caller_preserves_original_shared_path(self):
        other=SimpleNamespace(append=Mock(),setPlainText=Mock())
        MainWindow._append_info(other,"原路径");MainWindow._replace_info(other,"原替换")
        self.assertTrue(other.append.call_args.args[0].endswith("原路径"))
        self.assertTrue(other.setPlainText.call_args.args[0].endswith("原替换"))
