from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from time import perf_counter
import unittest
from unittest.mock import patch

from douk_manager.config import AppConfig, ManagedPaths
from douk_manager.core.search_index import SearchIndex, SearchMatch


def make_paths(root: Path) -> ManagedPaths:
    # Override EVERY path default; no F: engine, downloads or screenshots.
    return ManagedPaths.from_config(AppConfig(
        engine_exe=str(root / "engine" / "synthetic-engine.exe"),
        video_root=str(root / "videos"), index_root=str(root / "index"),
        old_screenshot_dir=str(root / "old-screenshots"), collector_token="SYNTHETIC_ONLY",
    ), root=root)


class SyntheticDirectory:
    """Retain every fixture, including failures, under the fresh C attempt."""

    def __init__(self) -> None:
        workspace = Path(__file__).resolve().parents[2]
        base = Path(os.environ["DOUK_SEARCH_TEST_TMP"]).resolve(strict=True)
        if not base.is_relative_to(workspace):
            raise ValueError("synthetic tests must stay inside this workspace")
        self.name = tempfile.mkdtemp(prefix="fixture-", dir=base)

    def cleanup(self) -> None:
        pass  # Evidence fixtures are frozen with the attempt, never auto-deleted.


def temporary_root() -> SyntheticDirectory:
    return SyntheticDirectory()


def write_master(paths: ManagedPaths, accounts: list) -> None:
    paths.master_settings.parent.mkdir(parents=True, exist_ok=True)
    paths.master_settings.write_text(json.dumps({"accounts_urls": accounts}), encoding="utf-8-sig")


def fingerprints(root: Path) -> dict:
    return {str(p.relative_to(root)): (sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


class ReadonlySearchIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temporary_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.paths = make_paths(self.root)
        self.paths.tasks.mkdir(parents=True)

    def _task(self, name: str) -> Path:
        path = self.paths.tasks / (name + ".json")
        path.write_text("not read as task content", encoding="utf-8")
        return path

    def test_prefixed_account_numbers_do_not_match_a120_a1200_or_task_names(self) -> None:
        write_master(self.paths, [{"mark": "a12 in mark", "url": "https://example.test/a12"}] * 1200)
        self._task("A12-template")
        index = SearchIndex(self.paths)
        index.rebuild()
        for query in ("A12", "a12", " A12 ", "A0012"):
            with self.subTest(query=query):
                results = index.search(query)
                self.assertEqual([m.title for m in results.account_matches], ["A12"])
                self.assertEqual(results.task_matches, ())
        self.assertEqual(index.search("A1201").account_matches, ())

    def test_numeric_exact_precedes_url_mark_task_substring(self) -> None:
        write_master(self.paths, [{"mark": "12"}] * 12)
        self._task("task-12")
        index = SearchIndex(self.paths)
        results = index.search("12")
        self.assertEqual([m.payload for m in results.account_matches], [12])
        self.assertEqual(results.task_matches, ())

    def test_numeric_without_exact_falls_back_only_to_fields_and_task_name(self) -> None:
        write_master(self.paths, [{"url": "https://example.test/12"}, {"mark": "group12"}])
        self._task("Batch12")
        index = SearchIndex(self.paths)
        results = index.search("12")
        self.assertEqual([m.payload for m in results.account_matches], [1, 2])
        self.assertEqual([m.title for m in results.task_matches], ["Batch12"])

    def test_non_string_fields_and_malformed_slots_do_not_reindex_or_search_nickname(self) -> None:
        write_master(self.paths, [None, {"mark": "match", "url": "https://example.test"},
                                  "broken", {"mark": {"bad": "match"}, "url": 123,
                                             "nickname": "nickname-only"}])
        index = SearchIndex(self.paths)
        self.assertEqual([m.payload for m in index.search("match").account_matches], [2])
        self.assertEqual(index.search("A1").account_matches, ())
        self.assertEqual([m.payload for m in index.search("A4").account_matches], [4])
        self.assertEqual(index.search("nickname-only").account_matches, ())
        self.assertEqual(index.search("123").account_matches, ())

    def test_casefold_and_independent_caps_keep_stable_order(self) -> None:
        write_master(self.paths, [{"mark": "Group Straße"}] * 60)
        for i in reversed(range(61)):
            self._task(f"Group-{i:03}")
        index = SearchIndex(self.paths)
        results = index.search("GROUP")
        self.assertEqual([m.payload for m in results.account_matches], list(range(1, 51)))
        self.assertEqual(results.account_more, 10)
        self.assertEqual([m.title for m in results.task_matches], [f"Group-{i:03}" for i in range(50)])
        self.assertEqual(results.task_more, 11)
        self.assertEqual(len(index.search("STRASSE").account_matches), 50)

    def test_empty_input_clears_all_groups_and_retains_readability(self) -> None:
        write_master(self.paths, [{"mark": "group"}])
        self._task("group")
        index = SearchIndex(self.paths)
        index.rebuild()
        results = index.search("  ")
        self.assertEqual((results.account_matches, results.task_matches, results.log_matches), ((), (), ()))
        self.assertEqual((results.account_more, results.task_more, results.log_more), (0, 0, 0))
        self.assertTrue(results.account_readable)

    def test_missing_master_does_not_hide_task_or_log_results(self) -> None:
        self._task("group")
        self.paths.manager_logs.mkdir(parents=True)
        (self.paths.manager_logs / "group.log").write_text("SYNTHETIC", encoding="utf-8")
        results = SearchIndex(self.paths).search("group")
        self.assertFalse(results.account_readable)
        self.assertEqual(len(results.task_matches), 1)
        self.assertEqual(len(results.log_matches), 1)

    def test_invalid_master_types_and_encoding_degrade_without_raising(self) -> None:
        self.paths.master_settings.parent.mkdir(parents=True)
        for raw in (b"[]", b'{"accounts_urls":{}}', b"{bad}", b"\xff"):
            with self.subTest(raw=raw):
                self.paths.master_settings.write_bytes(raw)
                index = SearchIndex(self.paths)
                self.assertFalse(index.search("target").account_readable)
                self.assertIsNone(index.master_version)

    def test_filtering_after_build_has_zero_io_and_no_business_changes(self) -> None:
        write_master(self.paths, [{"url": "https://example.test/A", "mark": "group"}] * 3000)
        self._task("group")
        for relative in ("Data/task_order.json", "Data/queue.json", "engine/_internal/Volume/settings.json"):
            p = self.root / relative
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("SYNTHETIC BUSINESS STATE", encoding="utf-8")
        before = fingerprints(self.root)
        index = SearchIndex(self.paths)
        index.rebuild()
        with patch("builtins.open", side_effect=AssertionError("query I/O")), \
             patch.object(Path, "open", side_effect=AssertionError("query I/O")), \
             patch.object(Path, "stat", side_effect=AssertionError("query stat")), \
             patch.object(Path, "iterdir", side_effect=AssertionError("query scan")), \
             patch.object(Path, "resolve", side_effect=AssertionError("query resolve")):
            started = perf_counter()
            for _ in range(100):
                self.assertEqual(index.search("A1200").account_matches[0].payload, 1200)
                index.search("group")
                index.search(" ")
            elapsed = perf_counter() - started
        self.assertLess(elapsed, 5.0, "pure data baseline, not a Qt responsiveness acceptance")
        self.assertEqual(before, fingerprints(self.root))

    def test_index_does_not_read_task_or_log_bodies(self) -> None:
        write_master(self.paths, [{"mark": "group"}])
        task = self._task("group")
        self.paths.manager_logs.mkdir(parents=True)
        log = self.paths.manager_logs / "group.log"
        log.write_text("SYNTHETIC", encoding="utf-8")
        original_open = Path.open

        def guarded_open(path, *args, **kwargs):
            if path in (task, log):
                raise AssertionError("search read task or log body")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", guarded_open):
            index = SearchIndex(self.paths)
            index.rebuild()
            self.assertEqual(len(index.search("group").log_matches), 1)

    def test_account_target_rejects_changed_same_a_identity_and_new_config(self) -> None:
        write_master(self.paths, [{"mark": "one"}])
        index = SearchIndex(self.paths)
        match = index.search("A1").account_matches[0]
        self.assertTrue(index.is_current(match))
        write_master(self.paths, [{"mark": "different"}])
        self.assertFalse(index.is_current(match))
        index.rebuild()
        current = index.search("A1").account_matches[0]
        self.assertTrue(index.is_current(current))
        other = make_paths(self.root / "new-home")
        write_master(other, [{"mark": "different"}])
        index.paths = other
        self.assertFalse(index.is_current(current))

    def test_missing_and_replaced_master_reject_stale_result(self) -> None:
        write_master(self.paths, [{"mark": "one"}])
        index = SearchIndex(self.paths)
        match = index.search("A1").account_matches[0]
        original = self.paths.master_settings
        original.rename(original.with_suffix(".old"))
        self.assertFalse(index.is_current(match))
        write_master(self.paths, [{"mark": "one"}])
        self.assertFalse(index.is_current(match))

    def test_deleted_or_replaced_task_is_not_a_valid_target(self) -> None:
        task = self._task("Daily")
        index = SearchIndex(self.paths)
        match = index.search("daily").task_matches[0]
        self.assertTrue(index.is_current(match))
        task.rename(task.with_suffix(".old"))
        self.assertFalse(index.is_current(match))
        self._task("Daily")
        self.assertFalse(index.is_current(match))

    def test_tasks_missing_does_not_create_directory_or_order_file(self) -> None:
        self.paths.tasks.rmdir()
        index = SearchIndex(self.paths)
        index.rebuild()
        self.assertEqual(index.search("task").task_matches, ())
        self.assertTrue(index.task_readable)
        self.assertFalse(self.paths.tasks.exists())
        self.assertFalse((self.paths.data / "task_order.json").exists())

    def test_long_numeric_input_is_safe_and_page_match_has_no_data_target(self) -> None:
        write_master(self.paths, [{"mark": "one"}])
        index = SearchIndex(self.paths)
        self.assertEqual(index.search("9" * 5000).account_matches, ())
        self.assertFalse(index.is_current(SearchMatch("page", "总览", "", "page:overview")))

    def test_master_snapshot_version_hashes_the_exact_bytes_read(self) -> None:
        write_master(self.paths, [{"mark": "one"}])
        raw = self.paths.master_settings.read_bytes()
        index = SearchIndex(self.paths)
        result = index.search("one").account_matches[0]
        self.assertEqual(result.identity.master_version, sha256(raw).hexdigest())
        self.assertEqual(index.master_version, result.identity.master_version)


if __name__ == "__main__":
    unittest.main()
