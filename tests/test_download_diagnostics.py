import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from douk_manager.core.download_diagnostics import Diagnosis, Source, diagnose
from douk_manager.core.download_summary import (
    LocatedNativeLogs, NativeLogSegment, PlannedAccount, parse_download_summary,
)
from douk_manager.core.log_stats import LogStatsReadError

WORK = "7310000000000000001"
REFRESH = f"作品 {WORK} 下载未完成，尝试刷新原画地址"
RETURN = f"作品 {WORK} 下载未完成，尝试回退到接口最佳候选地址"
OTHER = f"作品 {WORK} 下载未完成，尝试切换同一画质的备用地址"
OK = f"【视频】片名_{WORK}_样例 文件下载成功"
BREAK = "【视频】样例 下载中断，错误信息：模拟"
LIVE_OK = f"【实况】实况样例_{WORK}_1 文件下载成功"
ALBUM_OK = f"【图集】图集样例_{WORK}_1 文件下载成功"


def sample(path, lines, accounts=1):
    prefix = (RETURN + "\n").encode()
    text = [f"共有 {accounts} 个账号的作品等待下载", "开始处理第 1 个账号", *lines,
            f"程序共处理 {accounts} 个账号，成功 {accounts} 个，失败 0 个，耗时 1 分钟 2 秒"]
    data = "".join(f"2026-01-01 00:00:00[INFO]:  {s}\n" for s in text).encode()
    path.write_bytes(prefix + data + (OK + "\n").encode())
    return Source((NativeLogSegment(path, len(prefix), len(data)),), accounts,
                  frozenset(range(1, accounts+1)), Diagnosis())


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.log"

    def read(self, *lines, n=1):
        return diagnose(sample(self.path, lines, n))

    def test_window_and_intersection(self):
        result = self.read(REFRESH, REFRESH, RETURN, RETURN, OK, OTHER.replace(WORK, "9"))
        self.assertEqual((result.refreshed, result.attempted, result.both, result.unique,
                          result.backup, result.succeeded), (1, 1, 1, 1, 1, 1))
        self.assertNotIn(WORK, repr(result))
        self.assertNotIn("片名", repr(result))
        self.assertEqual(self.read(REFRESH).attempted, 0)
        self.assertEqual(self.read(RETURN).unknown, 1)

    def test_historical_aggregate_cases(self):
        for fresh, fall, both, union in [(53,28,21,60), (31,22,20,33)]:
            lines = []
            for i in range(union):
                value = str(int(WORK)+i)
                if i < fresh:
                    lines.append(REFRESH.replace(WORK, value))
                if fresh-both <= i:
                    lines.extend(s.replace(WORK, value) for s in (RETURN, OK))
            r = self.read(*lines)
            self.assertEqual((r.refreshed,r.attempted,r.both,r.unique,r.succeeded),
                             (fresh,fall,both,union,fall))

    def test_cross_account_order_and_multiple_ids(self):
        for rows in [(OK, RETURN), (RETURN, "【视频】样例 文件下载成功"),
                     (RETURN, OK, REFRESH), (RETURN, OK.replace("片名", WORK)),
                     (RETURN, OK, OK), (RETURN, OK.replace(WORK, WORK+"0"))]:
            r = self.read(*rows)
            self.assertEqual((r.unknown,r.failed,r.succeeded), (1,0,0))
        self.assertEqual(self.read(RETURN, "开始处理第 2 个账号", OK, n=2).unknown, 1)
        self.assertEqual(self.read(OK).attempted, 0)

    def test_failure_requires_terminal_record(self):
        self.assertEqual(self.read(RETURN, OK.replace("成功","失败")).failed, 1)
        result = self.read(RETURN, f"作品 {WORK} 视频响应校验失败，模拟", "回退单账号路径")
        self.assertEqual((result.failed,result.unknown), (0,1))

    def test_recovery_counts_file_not_retries(self):
        end = "【视频】样例 文件下载成功"
        self.assertEqual(self.read(BREAK, BREAK, end, "【音乐】样例 文件下载成功").recovered, 1)
        for rows in [(end,BREAK), (BREAK,end,end), (BREAK,"【图集】样例 文件下载成功")]:
            self.assertEqual(self.read(*rows).recovered, 0)

    def test_stale_unknown_and_zero(self):
        for rows in [("旧日志",), ("开始处理第 1 个账号", RETURN), ("共有 1 个账号的作品等待下载", RETURN),
                     ("作品 不明 下载未完成，尝试刷新原画地址",)]:
            self.assertEqual(self.read(*rows).state,"unavailable")
        src = sample(self.path, [])
        self.assertEqual(diagnose(replace(src,base=Diagnosis(zero=True))).state,"done")
        self.assertEqual(diagnose(replace(src,segments=(),base=Diagnosis(anomalies=1))).state,"partial")

    def test_summary_to_diagnosis_preserves_attribution(self):
        rows = ["标识：A10example", "筛选处理后作品数量: 1",
                OK.replace("文件下载成功", "下载中断，错误信息：模拟"), REFRESH, RETURN, OK,
                "下载视频作品 1 个", "跳过视频作品 0 个", "下载图集作品 0 个",
                "跳过图集作品 0 个", "下载实况作品 0 个", "跳过实况作品 0 个"]
        src = sample(self.path,rows)
        summary = parse_download_summary((PlannedAccount(1,10,"A10example"),),
                                        LocatedNativeLogs(src.segments,"synthetic",True),0)
        self.assertTrue(summary.complete)
        r = diagnose(Source.from_summary(summary))
        self.assertEqual((r.anomalies,r.recovered,r.unique,r.succeeded),(1,1,1,1))

    def test_complete_media_only_summary_has_no_applicable_video_records(self):
        for media, event in (("实况", LIVE_OK), ("图集", ALBUM_OK)):
            with self.subTest(media=media):
                rows = ["标识：A10example", "筛选处理后作品数量: 11", event]
                for category in ("视频", "实况", "图集"):
                    rows.extend((f"下载{category}作品 {int(category == media)} 个",
                                 f"跳过{category}作品 {10 if category == media else 0} 个"))
                src = sample(self.path, rows)
                located = LocatedNativeLogs(src.segments, "synthetic", True)
                summary = parse_download_summary((PlannedAccount(1, 10, "A10example"),), located, 0)
                works = summary.started_outcomes[0].works
                self.assertEqual((works.filtered, works.downloaded, works.skipped), (11, 1, 10))
                self.assertTrue(summary.complete and summary.reliable)
                result = diagnose(Source.from_summary(summary))
                self.assertEqual(result, Diagnosis("not_applicable", non_video_downloads=(media,)))
                self.assertNotIn(WORK, repr(result))
                self.assertNotIn("样例", repr(result))
                unowned = replace(summary, located=replace(located, reliable=False))
                self.assertEqual(diagnose(Source.from_summary(unowned)).state, "unavailable")

    def test_media_success_respects_evidence_and_video_precedence(self):
        src = sample(self.path, [LIVE_OK])
        for base in (Diagnosis(incomplete=True), Diagnosis(errors=1), Diagnosis(anomalies=1)):
            result = diagnose(replace(src, base=base))
            self.assertEqual(result.state, "unavailable")
            self.assertFalse(result.non_video_downloads)
        self.assertTrue(diagnose(replace(src, base=Diagnosis(zero=True))).zero)
        self.assertEqual(self.read(LIVE_OK, "开始处理第 1 个账号").state, "unavailable")
        self.assertEqual(self.read(LIVE_OK.replace("成功", "失败")).state, "unavailable")
        self.assertEqual(self.read(OK, LIVE_OK).state, "done")
        self.assertEqual(self.read(LIVE_OK, RETURN).unknown, 1)
        self.assertEqual(self.read(LIVE_OK, RETURN, OK).succeeded, 1)
        src = sample(self.path, [ALBUM_OK])
        self.path.write_bytes(self.path.read_bytes().replace("程序共处理".encode(), "缺少结束行".encode()))
        self.assertEqual(diagnose(src).state, "unavailable")

    def test_backup_only_and_repeated_task(self):
        self.assertEqual(self.read(OTHER).unique,0)
        self.assertEqual(self.read(OTHER).backup,1)
        result=self.read(RETURN, OK, "开始处理第 2 个账号", RETURN, n=2)
        self.assertEqual((result.attempted,result.succeeded,result.unknown),(1,0,1))
        self.assertEqual(self.read(RETURN,OTHER,OK).succeeded,1)

    def test_logs_without_stable_identifier_or_complete_window(self):
        self.assertEqual(self.read(RETURN,"【视频】普通文件 文件下载成功").unknown,1)
        src=sample(self.path,[RETURN,OK])
        data=self.path.read_bytes()
        self.path.write_bytes(data.replace("程序共处理".encode(), "缺少结尾呀".encode()))
        self.assertEqual(diagnose(src).state,"unavailable")

    def test_cancel_and_short_read(self):
        src = sample(self.path, [RETURN])
        class Stop:
            def raise_if_cancelled(self):
                raise InterruptedError
        with self.assertRaises(InterruptedError):
            diagnose(src, Stop())
        self.path.write_bytes(b"")
        with self.assertRaises(LogStatsReadError):
            diagnose(src)

