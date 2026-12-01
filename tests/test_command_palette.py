from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QKeyEvent, QMoveEvent, QResizeEvent
from PySide6.QtWidgets import QApplication, QSpacerItem

from douk_manager.core.search_index import SearchIndex, SearchMatch
from douk_manager.ui.dialogs.command_palette import CommandPalette


class SearchIndexTests(unittest.TestCase):
    def _temporary_directory(self):
        return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])

    def _paths(self, root: Path) -> SimpleNamespace:
        master = root / "engine" / "_internal" / "Volume" / "settings_master.json"
        tasks = root / "Data" / "Tasks"
        tasks.mkdir(parents=True)
        return SimpleNamespace(master_settings=master, tasks=tasks)

    def test_account_queries_prioritise_a_number_and_tasks_are_read_only_names(self) -> None:
        with self._temporary_directory() as directory:
            root = Path(directory)
            paths = self._paths(root)
            paths.master_settings.parent.mkdir(parents=True)
            paths.master_settings.write_text(
                json.dumps(
                    {
                        "accounts_urls": [
                            {"url": "https://example.test/one", "mark": "alpha"},
                            {"url": "https://example.test/two", "mark": "beta"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (paths.tasks / "Nightly-Run.json").write_text("{}", encoding="utf-8")
            index = SearchIndex(paths)
            index.rebuild()

            account_results = index.search("a2")
            self.assertEqual([item.title for item in account_results.account_matches], ["A2"])
            task_results = index.search("nightly")
            self.assertEqual([item.title for item in task_results.task_matches], ["Nightly-Run"])
            self.assertTrue(index.account_readable)

    def test_account_results_are_bounded_and_unreadable_data_degrades(self) -> None:
        with self._temporary_directory() as directory:
            root = Path(directory)
            paths = self._paths(root)
            paths.master_settings.parent.mkdir(parents=True)
            paths.master_settings.write_text(
                json.dumps(
                    {
                        "accounts_urls": [
                            {"url": f"https://example.test/{number}", "mark": "target"}
                            for number in range(1, 56)
                        ]
                    }
                ),
                encoding="utf-8",
            )
            index = SearchIndex(paths)
            index.rebuild()
            results = index.search("target")
            self.assertEqual(len(results.account_matches), 50)
            self.assertEqual(results.account_more, 5)

            paths.master_settings.unlink()
            index.rebuild()
            degraded = index.search("target")
            self.assertFalse(degraded.account_readable)
            self.assertEqual(degraded.account_matches, ())


class CommandPaletteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _temporary_directory(self):
        return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])

    def test_event_filter_rejects_layout_items_and_preserves_search_keys(self) -> None:
        with self._temporary_directory() as directory:
            root = Path(directory)
            paths = SimpleNamespace(master_settings=root / "settings_master.json", tasks=root / "Tasks")
            paths.tasks.mkdir()
            palette = CommandPalette(page_entries=(), search_index=SearchIndex(paths))
            try:
                spacer = QSpacerItem(8, 8)
                events = (
                    QMoveEvent(QPoint(1, 1), QPoint(0, 0)),
                    QResizeEvent(QSize(640, 480), QSize(600, 400)),
                )
                for event in events:
                    with self.subTest(event_type=event.type()):
                        self.assertIs(palette.eventFilter(spacer, event), False)
                with patch.object(palette, "_move_result") as move:
                    key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
                    self.assertIs(palette.eventFilter(palette.search, key), True)
                    move.assert_called_once_with(1)
            finally:
                palette.deleteLater()
                self.app.processEvents()

    def test_palette_groups_pages_accounts_and_tasks_after_debounce(self) -> None:
        with self._temporary_directory() as directory:
            root = Path(directory)
            paths = SimpleNamespace(
                master_settings=root / "settings_master.json",
                tasks=root / "Tasks",
            )
            paths.tasks.mkdir()
            paths.master_settings.write_text(
                json.dumps({"accounts_urls": [{"url": "https://example/137", "mark": "review"}]}),
                encoding="utf-8",
            )
            (paths.tasks / "Daily.json").write_text("{}", encoding="utf-8")
            palette = CommandPalette(
                page_entries=(
                    SearchMatch("page", "账号审计", "账号数据", "page:account-audit"),
                ),
                search_index=SearchIndex(paths),
            )
            try:
                self.assertEqual(palette.debounce_ms, 200)
                palette._search_index.rebuild()
                palette.search.setText("137")
                palette._apply_query()
                rendered = [
                    palette.results.item(row).text()
                    for row in range(palette.results.count())
                ]
                self.assertIn("账号 · 1 项", rendered)
                self.assertIn("A1    review", rendered)

                palette.search.setText("审计")
                palette._apply_query()
                self.assertIn("账号审计    账号数据", [
                    palette.results.item(row).text()
                    for row in range(palette.results.count())
                ])
            finally:
                palette.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
