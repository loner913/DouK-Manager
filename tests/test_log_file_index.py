from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from douk_manager.core.log_file_index import LogFileIndex, filename_time_key, log_sources
from douk_manager.core.search_paths import DirectoryIdentity, FileIdentity, UnsafeSearchPath
from test_search_index_readonly import fingerprints, make_paths, temporary_root


class LogFilenameTimeTests(unittest.TestCase):
    def test_repository_formats_and_native_dotted_names(self) -> None:
        for name, fraction in (
            ("DownloadTask_2026-09-28_14-32-00-123456.log", 123456),
            ("DouKManager_2026-09-28_14-32-00-123456.log", 123456),
            ("Collector_2026-09-28_14-32-00.log", 0),
            ("Refresh-DoukIndex-RunLog_2026-09-28_14-32-00-123.txt", 123000),
            ("Cleanup-Broken-Shortcut-Report_2026-09-28_14-32-00-123.txt", 123000),
            ("2026-09-28 14.32.00.log", 0),
            ("EngineA_2026-09-28_14-32-00.log", 0),
            ("Engine_2026-09-28_14-32-00-1234.LOG", 123400),
            ("Engine_2026-09-28_14-32-00-12345.log", 123450),
        ):
            with self.subTest(name=name):
                self.assertEqual(filename_time_key(name), (2026, 9, 28, 14, 32, 0, fraction))

    def test_invalid_calendar_clock_and_unknown_names_are_not_times(self) -> None:
        for name in ("2026-09-31 10.00.00.log", "2026-02-29 10.00.00.log",
                     "0000-01-01 00.00.00.log", "2026-00-01 10.00.00.log",
                     "2026-09-28 24.00.00.log", "2026-09-28 00.60.00.log",
                     "2026-09-28 00.00.60.log", "continued.log",
                     "x_2026-09-28_14-32-00-12.log", "x_2026-09-28_14-32-00-1234567.log",
                     "2026-09-28 14.32.00.log.bak"):
            with self.subTest(name=name):
                self.assertIsNone(filename_time_key(name))
        self.assertIsNotNone(filename_time_key("2028-02-29 10.00.00.log"))


class ReadonlyLogFileIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temporary_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.paths = make_paths(self.root)

    def _file(self, directory: Path, name: str) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        path.write_text("SYNTHETIC NEVER READ BY INDEX", encoding="utf-8")
        return path

    def test_six_sources_fixed_order_and_real_txt_extensions(self) -> None:
        sources = log_sources(self.paths)
        self.assertEqual([s.id for s in sources], ["download", "manager", "collector", "refresh", "cleanup", "native"])
        for source in reversed(sources):
            self._file(source.directory, "sample" + source.extensions[0])
            self._file(source.directory, "not-a-log.json")
        index = LogFileIndex(self.paths)
        self.assertEqual([f.source_id for f in index.search("日志").files], [s.id for s in sources])
        self.assertEqual([f.name for f in index.files_for_source("refresh")], ["sample.txt"])
        self.assertEqual([f.name for f in index.files_for_source("cleanup")], ["sample.txt"])

    def test_filename_time_beats_mtime_unknown_retained_and_stable_ties(self) -> None:
        directory = self.paths.volume / "Log"
        names = ["continued.log", "2026-09-31 10.00.00.log",
                 "2026-09-25 12.00.00.log", "EngineB_2026-09-28_14-32-00.log",
                 "EngineA_2026-09-28_14-32-00.log", "2026-09-28 14.32.00.log"]
        for name in names:
            path = self._file(directory, name)
            os.utime(path, (2_000_000_000, 2_000_000_000) if "25" in name else (1, 1))
        before = fingerprints(self.root)
        index = LogFileIndex(self.paths)
        index.rebuild()
        expected = ["2026-09-28 14.32.00.log", "EngineA_2026-09-28_14-32-00.log",
                    "EngineB_2026-09-28_14-32-00.log", "2026-09-25 12.00.00.log",
                    "2026-09-31 10.00.00.log", "continued.log"]
        self.assertEqual([f.name for f in index.files_for_source("native")], expected)
        self.assertEqual([f.name for f in index.search("原生").files], expected)
        self.assertEqual(index.files_for_source("native")[-1].time_label, "时间未识别")
        self.assertEqual(index.search("时间未识别").total, 0)
        self.assertEqual(index.search("continued").total, 1)
        self.assertEqual(before, fingerprints(self.root))

    def test_fractional_precision_and_equal_time_tie(self) -> None:
        for name in ("Z_2026-09-28_10-00-00-123000.log", "A_2026-09-28_10-00-00-123.log",
                     "N_2026-09-28_10-00-00-124.log"):
            self._file(self.paths.manager_logs, name)
        files = LogFileIndex(self.paths).files_for_source("manager")
        self.assertEqual([f.name[0] for f in files], ["N", "A", "Z"])

    def test_90_total_60_native_50_search_not_a_source_page_limit(self) -> None:
        for source in log_sources(self.paths)[:5]:
            for i in range(6):
                self._file(source.directory, f"Log_{i:02}" + source.extensions[0])
        for i in range(60):
            self._file(self.paths.volume / "Log", f"2026-09-28 14.32.{i:02}.log")
        index = LogFileIndex(self.paths)
        results = index.search("日志")
        self.assertEqual((len(results.files), results.more, results.total), (50, 40, 90))
        native = index.search("引擎原生")
        self.assertEqual((len(native.files), native.more, native.total), (50, 10, 60))
        self.assertEqual(len(index.files_for_source("native")), 60)
        self.assertEqual(native.files[0].name, "2026-09-28 14.32.59.log")
        self.assertEqual(sum(len(s.files) for s in index.snapshots), 90)

    def test_single_kind_filtered_search_preserves_the_full_list_order(self) -> None:
        for day in (25, 28, 21, 27, 26):
            self._file(self.paths.download_task_logs, f"DownloadTask_2026-09-{day}_12-00-00-000000.log")
        index = LogFileIndex(self.paths)
        full = index.files_for_source("download")
        for query in ("下载任务", "downloadtask", "2026-09-2"):
            self.assertEqual(index.search(query).files, full)
        self.assertEqual([f.time_key[2] for f in full], [28, 27, 26, 25, 21])

    def test_same_basename_in_different_sources_has_two_distinct_identities(self) -> None:
        for source in log_sources(self.paths)[:2]:
            self._file(source.directory, "same.log")
        files = LogFileIndex(self.paths).search("same").files
        self.assertEqual(len(files), 2)
        self.assertNotEqual(files[0].key, files[1].key)

    def test_empty_missing_and_unreadable_sources_are_independent(self) -> None:
        self.paths.download_task_logs.mkdir(parents=True)
        self._file(self.paths.manager_logs, "one.log")
        self._file(self.paths.collector_logs, "two.log")
        original_iterdir = Path.iterdir

        def guarded_iterdir(path):
            if path == self.paths.manager_logs:
                raise PermissionError("SYNTHETIC denial")
            return original_iterdir(path)

        with patch.object(Path, "iterdir", guarded_iterdir):
            index = LogFileIndex(self.paths)
            index.rebuild()
        self.assertEqual([s.status for s in index.snapshots],
                         ["ready", "unreadable", "ready", "missing", "missing", "missing"])
        self.assertEqual([f.name for f in index.search("日志").files], ["two.log"])
        self.assertFalse(self.paths.index_refresh_logs.exists())

    def test_index_and_query_do_not_read_log_bodies_or_run_external_commands(self) -> None:
        self._file(self.paths.manager_logs, "one.log")
        with patch.object(Path, "open", side_effect=AssertionError("body read")), \
             patch("subprocess.Popen", side_effect=AssertionError("external command")):
            index = LogFileIndex(self.paths)
            index.rebuild()
            with patch.object(Path, "stat", side_effect=AssertionError("query stat")), \
                 patch.object(Path, "iterdir", side_effect=AssertionError("query scan")), \
                 patch.object(Path, "resolve", side_effect=AssertionError("query resolve")):
                self.assertEqual(index.search("one").total, 1)
                self.assertEqual(len(index.files_for_source("manager")), 1)
                self.assertEqual(index.search("").total, 0)

    def test_removed_file_and_replaced_directory_reject_old_target(self) -> None:
        path = self._file(self.paths.manager_logs, "one.log")
        index = LogFileIndex(self.paths)
        entry = index.search("one").files[0]
        self.assertTrue(index.is_current(entry))
        path.rename(path.with_suffix(".old"))
        self.assertFalse(index.is_current(entry))
        self._file(self.paths.manager_logs, "one.log")
        self.assertFalse(index.is_current(entry))
        index.rebuild()
        fresh = index.search("one").files[0]
        self.paths.manager_logs.rename(self.paths.logs / "Manager-old")
        self._file(self.paths.manager_logs, "one.log")
        self.assertFalse(index.is_current(fresh))

    def test_changed_config_does_not_activate_old_file(self) -> None:
        self._file(self.paths.manager_logs, "one.log")
        index = LogFileIndex(self.paths)
        entry = index.search("one").files[0]
        new_paths = make_paths(self.root / "new-home")
        self._file(new_paths.manager_logs, "one.log")
        index.paths = new_paths
        self.assertFalse(index.is_current(entry))

    def test_simulated_file_link_escape_is_omitted_without_reading_target(self) -> None:
        link = self._file(self.paths.manager_logs, "escape.log")
        target = self._file(self.root / "outside-source", "outside.log")
        original_resolve = Path.resolve

        def fake_resolve(path, *args, **kwargs):
            return target if path == link else original_resolve(path, *args, **kwargs)

        with patch.object(Path, "resolve", fake_resolve):
            index = LogFileIndex(self.paths)
            index.rebuild()
        manager = index.snapshots[1]
        self.assertEqual(manager.status, "ready")
        self.assertEqual(manager.omitted, 1)
        self.assertEqual(manager.files, ())

    def test_simulated_source_junction_escape_is_unsafe_and_never_scanned(self) -> None:
        self.paths.manager_logs.mkdir(parents=True)
        outside = self.root / "outside-source"
        outside.mkdir()
        original_resolve, original_iterdir = Path.resolve, Path.iterdir

        def fake_resolve(path, *args, **kwargs):
            return outside if path == self.paths.manager_logs else original_resolve(path, *args, **kwargs)

        def guard_scan(path):
            if path == self.paths.manager_logs:
                raise AssertionError("unsafe source scan")
            return original_iterdir(path)

        with patch.object(Path, "resolve", fake_resolve), patch.object(Path, "iterdir", guard_scan):
            index = LogFileIndex(self.paths)
            index.rebuild()
        self.assertEqual(index.snapshots[1].status, "unsafe")

    def test_directory_named_log_is_not_a_file_and_traversal_is_rejected(self) -> None:
        self.paths.manager_logs.mkdir(parents=True)
        (self.paths.manager_logs / "directory.log").mkdir()
        self._file(self.paths.logs, "outside.log")
        directory = DirectoryIdentity.capture(self.paths.manager_logs, self.paths.logs)
        with self.assertRaises(UnsafeSearchPath):
            FileIdentity.capture(directory, self.paths.logs / "outside.log")
        files = LogFileIndex(self.paths).files_for_source("manager")
        self.assertEqual(files, ())

    def test_hardlinked_same_physical_file_is_not_duplicated(self) -> None:
        original = self._file(self.paths.manager_logs, "first.log")
        os.link(original, self.paths.manager_logs / "second.log")
        self.assertEqual(len(LogFileIndex(self.paths).files_for_source("manager")), 1)


if __name__ == "__main__":
    unittest.main()
