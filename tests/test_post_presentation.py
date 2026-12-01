from __future__ import annotations
from types import SimpleNamespace
import unittest

from douk_manager.background import TaskFailure
from douk_manager.integrations.indexer import IndexResult
from douk_manager.integrations.screenshots import ScreenshotPreview, ScreenshotResult
from douk_manager.ui.pages.post_presentation import PostState, archive_counts, index_summary


def preview(movable=2, missing=0, existing=0):
    return ScreenshotPreview(10, movable + missing + existing, movable, missing, existing, 1)


def summary(mode="Refresh", *, failed=False):
    value=dict(Mode=mode, SourceRoot="synthetic-source", IndexRoot="synthetic-index", SourceFoldersScanned=10,
        IgnoredSourceFolders=1, EmptySourceFolders=2, MovedOrDeletedTargetFolders=1,
        EmptySourceShortcutsDetected=2, MissingTargetShortcutsDetected=1, PlannedShortcutDeletions=3,
        DeletedEmptySourceShortcuts=1 if failed else 2, DeletedMissingTargetShortcuts=1,
        DeletedShortcutsTotal=2 if failed else 3, ShortcutDeleteFailures=1 if failed else 0,
        RemainingEmptySourceShortcuts=1 if failed else 0, RemainingMissingTargetShortcuts=0, ShortcutReadFailures=0)
    if mode=="Refresh":value.update(Created=2,Updated=1,Unchanged=5,IndexFailures=0)
    return value


class PostPresentationTests(unittest.TestCase):
    def setUp(self):
        self.s=PostState();self.s.set_paths(("shots","video","index"))

    def finish(self,kind,payload,outcome="success",task="current"):
        context=self.s.context(kind);self.assertTrue(self.s.begin(kind,task,context))
        self.assertTrue(self.s.finish(kind,task,context,outcome,payload,"10:00:00"))

    def test_earlier_preview_is_reference_not_execution_permission(self):
        self.finish("preview",preview(1))
        self.finish("archive",ScreenshotResult(2,("已归档：A1.jpg -> X","已归档：A2.jpg -> Y"),preview(2)))
        self.assertEqual(self.s.archive.counts,(2,0))
        self.assertEqual(self.s.comparison()[2][-1],1)
        self.assertEqual(self.s.view("archive")["badge"],"有变化")

    def test_no_previous_preview_does_not_manufacture_zero_difference(self):
        self.finish("archive",ScreenshotResult(1,("已归档：A1.jpg -> X",),preview(1)))
        self.assertIsNone(self.s.before)
        self.assertTrue(all(row[-1] is None for row in self.s.comparison()))
        self.assertEqual(self.s.view("archive")["badge"],"无可比预览")

    def test_copied_but_retained_source_is_not_counted_as_moved_success(self):
        result=ScreenshotResult(2,("已归档：A1.jpg -> X","已复制但源图删除失败，两处均保留：A2.jpg（占用）"),preview())
        self.finish("archive",result)
        self.assertEqual(result.moved,2)
        self.assertEqual(self.s.archive.counts,(1,1))
        self.assertEqual(self.s.archive.phase,"retained")
        self.assertIn("两处均保留",self.s.archive.output)

    def test_unknown_messages_missing_messages_and_inconsistent_totals_are_not_success(self):
        for result in (SimpleNamespace(moved=2),ScreenshotResult(2,("已归档：A1.jpg -> X",),preview()),
                       ScreenshotResult(1,("未知服务输出",),preview(1))):
            with self.subTest(result=result):self.assertEqual(archive_counts(result),(None,None))

    def test_mid_move_failure_and_cancellation_keep_counts_unknown(self):
        for outcome in ("failure","cancelled"):
            self.finish("archive",TaskFailure("OrganizerError","目标状态变化，移动中途停止", ""),outcome)
            self.assertEqual(self.s.archive.counts,(None,None))
            self.assertIsNone(self.s.current)
            self.assertNotIn("没有移动",self.s.view("archive")["description"])

    def test_only_exact_original_premove_error_proves_zero(self):
        message="两次预检期间截图或账号文件夹发生变化，本次没有移动图片。"
        self.finish("archive",TaskFailure("OrganizerError",message,""),"failure")
        self.assertEqual(self.s.archive.counts,(0,0));self.assertEqual(self.s.archive.phase,"blocked")
        for error in (TaskFailure("OtherError",message,""),TaskFailure("OrganizerError",message+"附加内容",""),message):
            self.finish("archive",error,"failure")
            self.assertEqual(self.s.archive.counts,(None,None))

    def test_new_preview_does_not_relabel_old_execution_as_current(self):
        self.finish("archive",ScreenshotResult(1,("已归档：A1.jpg -> X",),preview(1)))
        self.finish("preview",preview(0,missing=1))
        self.assertEqual(self.s.archive.phase,"preview");self.assertIsNone(self.s.current)
        self.assertIsNone(self.s.archive.counts);self.assertEqual(self.s.before[5],1)

    def test_old_tokens_and_old_paths_cannot_override_newer_result(self):
        context=self.s.context("archive");self.s.begin("archive","old",context);self.s.begin("archive","new",context)
        self.assertFalse(self.s.finish("archive","old",context,"success",ScreenshotResult(0,(),preview(0))))
        self.s.set_paths(("new-shots","video","index"))
        self.assertFalse(self.s.finish("archive","new",context,"success",ScreenshotResult(0,(),preview(0))))
        self.assertIsNone(self.s.before);self.assertIsNone(self.s.current)

    def test_only_index_path_change_preserves_screenshot_reference(self):
        self.finish("preview",preview())
        self.finish("index_refresh",IndexResult(0,"original index text",summary()))
        self.s.set_paths(("shots","video","new-index"))
        self.assertEqual(self.s.before[2],2);self.assertIsNone(self.s.index.summary)
        self.assertEqual(self.s.index.phase,"invalidated");self.assertIn("original index text",self.s.index.output)

    def test_rejected_second_request_does_not_replace_admitted_task(self):
        context=self.s.context("archive");self.s.begin("archive","one",context)
        self.s.refused("archive","duplicate")
        self.assertEqual(self.s.archive.phase,"running");self.assertEqual(self.s.active["archive"],("one",context))

    def test_unknown_index_summary_is_not_a_zero_summary(self):
        for raw in (None,{},summary()|{"Created":True},summary()|{"DeletedShortcutsTotal":99}):
            value=IndexResult(0,"原输出保留",raw);self.assertIsNone(index_summary(value))
            self.finish("index_refresh",value);self.assertIsNone(self.s.index.summary)
            self.assertEqual(self.s.index.phase,"unconfirmed");self.assertEqual(self.s.index.output,"原输出保留")

    def test_manual_cleanup_does_not_invent_refresh_counts(self):
        self.finish("index_cleanup",IndexResult(0,"手动清理",summary("ManualCleanup")))
        self.assertEqual(self.s.index.phase,"success")
        self.assertNotIn("Created",self.s.index.summary)
        self.assertEqual(self.s.index.summary["DeletedShortcutsTotal"],3)

    def test_partial_index_failure_is_not_green_and_keeps_remaining_counts(self):
        self.finish("index_refresh",IndexResult(0,"无法删除的项目",summary(failed=True)))
        self.assertEqual(self.s.view("index")["tone"],"warning")
        self.assertEqual(self.s.index.summary["RemainingEmptySourceShortcuts"],1)

    def test_selftest_never_changes_formal_index_summary(self):
        self.finish("index_refresh",IndexResult(0,"正式维护合成结果",summary()))
        before=dict(self.s.index.summary)
        self.finish("selftest",IndexResult(0,"隔离自检原输出"))
        self.assertEqual(self.s.index.summary,before)
        self.assertEqual(self.s.view("selftest")["badge"],"隔离自检通过")
        self.finish("selftest",IndexResult(1,"未形成成功结论"))
        self.assertEqual(self.s.selftest.phase,"unconfirmed")

    def test_removed_without_terminal_result_is_unconfirmed_and_empty_is_unknown(self):
        self.assertEqual(self.s.view("archive")["badge"],"尚无结果")
        context=self.s.context("index_cleanup");self.s.begin("index_cleanup","one",context)
        self.s.removed("index_cleanup","one",context)
        self.assertEqual(self.s.index.phase,"unconfirmed");self.assertIsNone(self.s.index.summary)
