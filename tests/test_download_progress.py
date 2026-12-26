from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from douk_manager.core.download_progress import ProgressParser, ProgressSampler
from douk_manager.core.download_summary import NativeLogState


class ProgressParserTests(unittest.TestCase):
    def parser(self, total=10):
        p = ProgressParser(total)
        p.line(f"共有 {total} 个账号的作品等待下载", 0)
        return p

    def test_running_last_account_is_not_already_completed(self):
        p = self.parser()
        p.line("开始处理第 10 个账号", 1)
        self.assertEqual((p.value.completed, p.value.current, p.value.percentage), (9, 10, 90))
        self.assertFalse(p.value.finished)
        p.line("程序共处理 10 个账号，成功 8 个，失败 2 个，耗时 1 分钟 0 秒", 2)
        self.assertTrue(p.value.finished)
        self.assertEqual(p.value.completed, 10)

    def test_partial_terminal_keeps_real_n(self):
        p = self.parser()
        p.line("开始处理第 7 个账号", 1)
        p.line("程序共处理 7 个账号，成功 5 个，失败 2 个", 2)
        self.assertEqual(p.value.percentage, 70)
        self.assertFalse(p.value.finished)

    def test_collection_terminal_does_not_close_account_progress(self):
        p = self.parser()
        p.line("开始处理第 10 个账号", 1)
        p.line("程序共处理 10 个合集，成功 10 个，失败 0 个", 2)
        self.assertIsNone(p.value.terminal_count)
        self.assertEqual(p.value.completed, 9)

    def test_mismatch_preserves_last_confirmed_and_plan(self):
        p = ProgressParser(10)
        p.line("共有 10 个账号的作品等待下载", 0)
        p.line("开始处理第 3 个账号", 1)
        p.line("共有 20 个账号的作品等待下载", 2)
        p.line("开始处理第 19 个账号", 3)
        self.assertEqual((p.value.planned, p.value.completed), (10, 2))
        self.assertTrue(p.value.mismatch)
        self.assertIsNone(p.value.percentage)

    def test_first_logged_mismatch_never_becomes_trusted(self):
        p = ProgressParser(10)
        p.line("共有 20 个账号的作品等待下载", 0)
        p.line("程序共处理 20 个账号，成功 20 个，失败 0 个", 1)
        self.assertEqual(p.value.logged_total, 20)
        self.assertEqual(p.value.completed, 0)
        self.assertFalse(p.value.finished)

    def test_prefix_sensitive_lines_and_fallback_do_not_leak_or_count(self):
        p = self.parser()
        for line in ("昵称：开始处理第 8 个账号", "标题：程序共处理 10 个账号，成功 10 个，失败 0 个",
                     "URL: 开始处理第 9 个账号", "Headers: 开始处理第 10 个账号",
                     "文件路径: C:/secret/文件下载成功", "批量预取失败，降级为单账号处理"):
            p.line("[2026-11-07 12:00:00]:  " + line, 1)
        p.line("[2026-11-07 12:00:01]:  开始处理第 3 个账号", 2)
        self.assertEqual((p.value.completed, p.value.files), (2, 0))
        self.assertNotIn("secret", repr(p.value))

    def test_file_records_deduplicate_without_exposing_title(self):
        p = self.parser()
        line = "【视频】private_name 文件下载成功"
        p.line(line, 1)
        p.line(line, 2)
        p.line("【视频】another_private_name 文件下载成功", 3)
        self.assertEqual((p.value.files, p.value.work_type, p.value.work_status), (2, "视频", "文件下载成功"))
        self.assertNotIn("private", repr(p.value))
        self.assertTrue(all(isinstance(x, bytes) for x in p._files))

    def test_work_status_only_changes_on_explicit_events_and_files_count_once(self):
        p = self.parser(2)
        p.line("开始处理第 1 个账号", 1)
        for line in ("【视频】样例 Response Code: 200", "【视频】样例 文件大小 512 B"):
            p.line(line, 2)
        self.assertEqual((p.value.work_type, p.value.work_status, p.value.files), ("", "", 0))
        p.line("【视频】样例 下载中断，错误信息：保密", 3)
        self.assertEqual(p.value.work_status, "下载中断")
        self.assertNotIn("保密", repr(p.value))
        for record in ("【视频】样例", "【图集】照片_1", "【图集】照片_2", "【实况】样例_1", "【实况】样例_2"):
            p.line(f"{record} 文件下载成功", 4)
            p.line(f"{record} 文件下载成功", 5)
        p.line("【图集】旧文件 文件已存在，跳过下载", 6)
        self.assertEqual((p.value.work_type, p.value.work_status, p.value.files), ("图集", "跳过下载", 5))
        p.line("【实况】样例_3 文件下载失败", 7)
        self.assertEqual((p.value.work_type, p.value.work_status, p.value.files), ("实况", "文件下载失败", 5))
        p.line("开始处理第 2 个账号", 8)
        self.assertEqual((p.value.work_type, p.value.work_status, p.value.files), ("", "", 5))

    def test_out_of_order_index_never_moves_back_and_out_of_range_degrades(self):
        p = self.parser()
        for i in (5, 2, 5, 3):
            p.line(f"开始处理第 {i} 个账号", i)
        self.assertEqual(p.value.completed, 4)
        p.line("开始处理第 11 个账号", 6)
        self.assertTrue(p.value.mismatch)
        self.assertEqual(p.value.completed, 4)

    def test_conflicting_terminal_never_reduces_confirmed_count(self):
        p = self.parser()
        p.line("开始处理第 8 个账号", 1)
        p.line("程序共处理 6 个账号，成功 5 个，失败 1 个", 2)
        self.assertEqual(p.value.completed, 7)
        self.assertIsNone(p.value.percentage)

    def test_quiet_is_only_a_conservative_batch_boundary_inference(self):
        p = self.parser(200)
        p.line("开始处理第 50 个账号", 0)
        self.assertEqual(p.value.completed, 49)
        self.assertFalse(p.value.quiet(14))
        self.assertTrue(p.value.quiet(65))
        p.line("筛选处理后作品数量: 3", 65)
        self.assertFalse(p.value.quiet(66))

    def test_other_log_source_is_not_merged(self):
        p = self.parser()
        p.line("开始处理第 9 个账号", 1, "unrelated")
        self.assertEqual(p.value.completed, 0)
        p.line("共有 10 个账号的作品等待下载", 2, "unrelated")
        self.assertTrue(p.value.mismatch)


class ProgressCursorTests(unittest.TestCase):
    def fixture(self, root, total=10, snapshot=()):
        run = SimpleNamespace(native_log_dir=root, selected_accounts=total,
                              native_log_snapshot=snapshot, started_at=datetime.now() - timedelta(seconds=1))
        return ProgressSampler(run)

    def test_split_utf8_half_line_and_duplicate_poll(self):
        with TemporaryDirectory() as directory:
            root = Path(directory); path = root / "new.log"; sampler = self.fixture(root)
            data = "共有 10 个账号的作品等待下载\n开始处理第 3 个账号\n【视频】隐私 文件下载成功\n".encode("utf-8")
            split = data.index("第".encode("utf-8")) + 1
            path.write_bytes(data[:split]); sampler.sample(now=1)
            self.assertEqual(sampler.parser.value.completed, 0)
            with path.open("ab") as f: f.write(data[split:])
            result = sampler.sample(now=2)
            self.assertEqual((result.completed, result.files), (2, 1))
            self.assertEqual(sampler.sample(now=3), result)

    def test_startup_baseline_and_unfinished_old_line_are_not_consumed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory); path = root / "old.log"
            path.write_text("共有 10 个账号的作品等待下载\n开始处理第 ", encoding="utf-8")
            stat = path.stat(); baseline = (NativeLogState(path, stat.st_size, stat.st_mtime_ns),)
            sampler = self.fixture(root, snapshot=baseline)
            with path.open("a", encoding="utf-8") as f:
                f.write("10 个账号\n共有 10 个账号的作品等待下载\n开始处理第 2 个账号\n")
            self.assertEqual(sampler.sample().completed, 1)

    def test_normal_poll_is_bounded_and_final_drain_accepts_last_no_newline(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); path=root/"new.log"; sampler=self.fixture(root)
            path.write_text("共有 10 个账号的作品等待下载\n" + "无关记录\n"*10000 + "程序共处理 10 个账号，成功 10 个，失败 0 个", encoding="utf-8")
            result=sampler.sample(now=1)
            self.assertLessEqual(next(iter(sampler.cursors.values())).offset, 65536)
            self.assertFalse(result.finished)
            self.assertTrue(sampler.sample(drain=True, now=2).finished)

    def test_truncation_preserves_confirmed_count_and_hides_percentage(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); path=root/"new.log"; sampler=self.fixture(root)
            path.write_text("共有 10 个账号的作品等待下载\n开始处理第 3 个账号\n", encoding="utf-8")
            sampler.sample(); path.write_text("bad", encoding="utf-8")
            result=sampler.sample()
            self.assertEqual(result.completed, 2)
            self.assertTrue(result.mismatch)
            self.assertIsNone(result.percentage)

    def test_lost_log_retains_counts_and_stale_percentage(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); path=root/"new.log"; sampler=self.fixture(root)
            path.write_text("共有 10 个账号的作品等待下载\n开始处理第 3 个账号\n", encoding="utf-8")
            sampler.sample(); path.unlink(); result=sampler.sample()
            self.assertTrue(result.unavailable)
            self.assertEqual((result.completed, result.percentage), (2,20))

    def test_no_logs_waits_and_exit_does_not_complete_last_account(self):
        with TemporaryDirectory() as directory:
            sampler=self.fixture(Path(directory))
            self.assertFalse(sampler.sample().unavailable)
            self.assertEqual(sampler.sample(exited=True).completed, 0)
            self.assertTrue(sampler.parser.value.interrupted)

    def test_close_keeps_snapshot_and_releases_cursor_buffers(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); path=root/"new.log"; sampler=self.fixture(root)
            path.write_text("共有 10 个账号的作品等待下载\n开始处理第 3 个账号\n", encoding="utf-8")
            before=sampler.sample(); sampler.close(); path.unlink()
            self.assertEqual(sampler.sample(), before)
            self.assertFalse(sampler.cursors)

    def test_large_unterminated_line_is_bounded_and_untrusted(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); path=root/"new.log"; sampler=self.fixture(root)
            path.write_text("共有 10 个账号的作品等待下载\n"+"x"*140000, encoding="utf-8")
            result=sampler.sample(drain=True)
            self.assertFalse(result.mismatch)
            self.assertTrue(result.limited)
            self.assertEqual((result.completed, result.skipped_lines), (0, 1))
            self.assertLessEqual(len(next(iter(sampler.cursors.values())).pending),65536)
