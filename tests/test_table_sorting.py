"""Two-table session sorting, identity and synthetic operation-target contracts."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from douk_manager.gui import DashboardAccountTableModel, WatchlistTableModel
from douk_manager.core.result_dashboard import DashboardAccountRow
from douk_manager.core.watchlist import WatchlistSnapshot
from douk_manager.core.download_summary import AccountStatus
from test_watchlist_ui import _record
from test_watchlist_page_layout import WatchlistPageFixture

ASC, DESC = Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder


def accounts():
    return tuple(DashboardAccountRow(n, AccountStatus.DOWNLOADED if n != 10
                                    else AccountStatus.PRIVATE, n in (2, 10))
                 for n in (10, 3, 2, 1))


class SortingModelTests(unittest.TestCase):
    def test_dashboard_contains_search_preserves_sort_status_and_optional_a_prefix(self):
        m = DashboardAccountTableModel()
        rows = tuple(DashboardAccountRow(n, AccountStatus.DOWNLOADED, n % 2 == 0)
                     for n in (217, 17, 117, 170, 171, 2))
        m.set_rows(rows, evidence_source="synthetic", context_key="contains-search")
        ids = lambda: [m.account_number_at(i) for i in range(m.rowCount())]
        m.set_filter("all", "17")
        self.assertEqual(ids(), [217, 17, 117, 170, 171])
        m.sort(0, ASC)
        self.assertEqual(ids(), [17, 117, 170, 171, 217])
        m.set_filter("all", " a17 ")
        self.assertEqual(ids(), [17, 117, 170, 171, 217])
        m.set_filter("anomaly", "17")
        self.assertEqual(ids(), [170])
        m.set_filter("all", "not-a-number")
        self.assertEqual(ids(), [])
        m.set_filter("all", "")
        self.assertEqual(ids(), [2, 17, 117, 170, 171, 217])
        m.restore_default_order()
        self.assertEqual(ids(), [217, 17, 117, 170, 171, 2])

    def test_all_nine_watchlist_fields_follow_identity(self):
        from datetime import datetime
        originals = {}
        for n, state in ((10, "archived"), (2, "watching"), (3, "promoted")):
            r = _record(n, state=state, next_review_at="2020-01-01T00:00:00Z")
            r.update(reasons=[f"synthetic-reason-{n}"], promoted_a_number=n+100,
                     review_history=[{}]*n, note=f"note-{n}")
            originals[n] = r
        m = WatchlistTableModel()
        m.set_snapshot(WatchlistSnapshot(7, 11, tuple(originals.values())))
        for column, order in ((0, ASC), (5, DESC), (0, DESC), (5, ASC)):
            m.sort(column, order)
            for i in range(m.rowCount()):
                identity = m.data(m.index(i, 0), Qt.ItemDataRole.UserRole)
                r = originals[identity]
                due = "—" if r["state"] != "watching" else (
                    "已超期 · "+datetime.fromisoformat("2020-01-01T00:00:00+00:00")
                    .astimezone().strftime("%Y-%m-%d %H:%M"))
                expected = [f"W{identity}", r["display_name"], r["captured_nickname"],
                            r["douyin_id"], {"watching":"观察中","promoted":"已转正","archived":"已归档"}[r["state"]],
                            due, f"synthetic-reason-{identity}", str(identity), f"A{identity+100}"]
                self.assertEqual([m.data(m.index(i,c)) for c in range(9)], expected)
                self.assertEqual(m.data(m.index(i,0), Qt.ItemDataRole.ToolTipRole), r["note"])

    def test_numeric_ids_anomaly_ties_and_default_snapshot(self):
        m = DashboardAccountTableModel()
        m.set_rows(accounts(), evidence_source="synthetic", context_key="task-one")
        m.set_filter("all", "")
        ids = lambda: [m.account_number_at(i) for i in range(m.rowCount())]
        self.assertEqual(ids(), [10, 3, 2, 1])
        m.sort(0, ASC); self.assertEqual(ids(), [1, 2, 3, 10])
        m.sort(0, DESC); self.assertEqual(ids(), [10, 3, 2, 1])
        m.sort(2, DESC); self.assertEqual(ids(), [2, 10, 1, 3])
        m.sort(2, ASC); self.assertEqual(ids(), [1, 3, 2, 10])
        m.set_filter("all", "2"); self.assertEqual(ids(), [2])
        m.set_filter("all", ""); self.assertEqual(ids(), [1, 3, 2, 10])
        m.restore_default_order(); self.assertEqual(ids(), [10, 3, 2, 1])
        self.assertIsNone(m.sort_column)
        self.assertIsNone(DashboardAccountTableModel().sort_column)

    def test_dates_invalid_inactive_ties_and_both_directions(self):
        m = WatchlistTableModel()
        rs = [_record(10, next_review_at="2025-01-02T00:00:00Z"),
              _record(2, next_review_at="2025-01-02T00:00:00Z"),
              _record(3, next_review_at="2025-01-01T23:59:59Z"),
              _record(4, next_review_at=None), _record(5, next_review_at="broken"),
              _record(6, state="archived", next_review_at="2020-01-01T00:00:00Z")]
        m.set_snapshot(WatchlistSnapshot(7, 11, tuple(rs)))
        ids = lambda: [m.record_at(i)["w_id"] for i in range(m.rowCount())]
        m.sort(5, ASC); self.assertEqual(ids(), [3, 2, 10, 4, 5, 6])
        m.sort(5, DESC); self.assertEqual(ids(), [2, 10, 3, 4, 5, 6])
        m.refresh_reminders(); self.assertEqual(ids(), [2, 10, 3, 4, 5, 6])
        m.sort(0, ASC); self.assertEqual(ids(), [2, 3, 4, 5, 6, 10])
        m.sort(0, DESC); self.assertEqual(ids(), [10, 6, 5, 4, 3, 2])
        m.restore_default_order(); self.assertEqual(ids(), [10, 2, 3, 4, 5, 6])
        self.assertEqual(tuple(rs), m._rows)

    def test_complete_dashboard_rows_and_unsupported_empty_columns(self):
        m = DashboardAccountTableModel()
        m.set_rows(accounts(), evidence_source="distinct-evidence", context_key="one")
        m.set_filter("all", "")
        for col, order in ((2, DESC), (0, ASC), (2, ASC), (0, DESC)):
            m.sort(col, order)
            for i, row in enumerate(m._visible_rows):
                values = [m.data(m.index(i, c)) for c in range(4)]
                self.assertEqual(values[0], f"A{row.a_number}")
                self.assertEqual(values[2], "是" if row.a_number in (2, 10) else "否")
                self.assertEqual(values[3], "distinct-evidence")
                self.assertEqual(values[1], "私密账号" if row.a_number == 10 else "有新作品下载")
        before = m._visible_rows
        m.sort(1, ASC); self.assertEqual(m._visible_rows, before)
        m.set_rows((), evidence_source=""); m.sort(0, ASC)
        m.restore_default_order(); self.assertEqual(m.rowCount(), 0)
        w = WatchlistTableModel(); w.sort(5, DESC)
        w.restore_default_order(); self.assertEqual(w.rowCount(), 0)


class SortingViewTests(WatchlistPageFixture):
    def setUp(self):
        # Install before constructing the window, so no queued initial refresh
        # can replace an injected table snapshot during mouse/event processing.
        from douk_manager.gui import MainWindow
        guards = [patch.object(MainWindow, name)
                  for name in ("refresh_result_dashboard", "refresh_watchlist")]
        for guard in guards:
            guard.start()
            self.addCleanup(guard.stop)
        super().setUp()

    def dashboard(self, context="task-one"):
        self.w.navigate_to_page_label("结果看板")
        m = self.w._dashboard_account_model
        self.w.dashboard_account_scope.setCurrentIndex(
            self.w.dashboard_account_scope.findData("all"))
        m.set_rows(accounts(), evidence_source="synthetic", context_key=context)
        self.app.processEvents()
        return m, self.w.dashboard_account_table

    def test_header_first_direction_switch_reset_and_current_selection(self):
        m, table = self.dashboard()
        table.selectRow(0)
        b = self.w._dashboard_sort_binding
        def click(column):
            h = table.horizontalHeader()
            QTest.mouseClick(h.viewport(), Qt.MouseButton.LeftButton,
                             pos=QPoint(h.sectionViewportPosition(column) + h.sectionSize(column)//2,
                                        h.height()//2))
            self.app.processEvents()
        click(0)
        self.assertEqual(m.account_number_at(0), 1)
        self.assertEqual(self.w._selected_dashboard_a_number(), 10)
        self.assertEqual(m.identity_at(table.currentIndex().row()), ("task-one", 10))
        click(0); self.assertEqual(m.account_number_at(0), 10)
        click(2); self.assertEqual(m.account_number_at(0), 2)
        self.assertEqual(table.horizontalHeader().sortIndicatorOrder(), DESC)
        click(1); self.assertEqual(m.sort_column, 2)
        self.assertEqual(table.horizontalHeader().sortIndicatorSection(), 2)
        with patch.object(self.w, "_open_profile_for_selection") as target:
            self.w._open_dashboard_profile()
            target.assert_called_once_with("dashboard", 10)
        self.w.dashboard_restore_order.click()
        self.assertEqual([r.a_number for r in m._visible_rows], [10, 3, 2, 1])
        self.assertFalse(table.horizontalHeader().isSortIndicatorShown())
        QTest.keyClick(table, Qt.Key.Key_Down)
        self.assertEqual(self.w._selected_dashboard_a_number(), 3)

    def test_dashboard_context_filter_and_deleted_identity_clear_selection(self):
        m, table = self.dashboard()
        table.selectRow(0); self.w._dashboard_sort_binding.clicked(2)
        self.w.dashboard_account_search.setText("2")
        self.assertIsNone(self.w._selected_dashboard_a_number())
        self.assertFalse(table.currentIndex().isValid())
        self.w.dashboard_account_search.clear()
        self.assertIsNone(self.w._selected_dashboard_a_number())
        table.selectRow(0)
        m.set_rows(accounts(), evidence_source="new", context_key="task-two")
        self.assertIsNone(self.w._selected_dashboard_a_number())
        table.selectRow(0)
        selected = self.w._selected_dashboard_a_number()
        m.set_rows(tuple(r for r in accounts() if r.a_number != selected),
                   evidence_source="new", context_key="task-two")
        self.assertIsNone(self.w._selected_dashboard_a_number())

    def test_watchlist_rows_actions_revision_preview_and_hidden_selection(self):
        self.records(12)
        table, m = self.w.watchlist_table, self.w.watchlist_model
        table.selectRow(1)
        self.preview(row=1)
        self.w._watchlist_sort_binding.clicked(0)
        self.w._watchlist_sort_binding.clicked(0)
        self.assertEqual(self.w._selected_watchlist_record()["w_id"], 2)
        self.assertEqual(m.identity_at(table.currentIndex().row()), 2)
        preview = self.w._watchlist_promotion_preview
        with patch.object(self.w, "_confirm_watchlist_promotion_dialog", return_value=True) as confirm, \
             patch.object(self.w, "_submit_watchlist_promotion") as submit:
            self.w._confirm_watchlist_promotion()
            confirm.assert_called_once_with(preview)
            submit.assert_called_once_with(w_id=2, revision=7, retry_attempt_id=None)
        for i in range(m.rowCount()):
            r = m.record_at(i)
            self.assertEqual(m.data(m.index(i, 0)), f"W{r['w_id']}")
            self.assertEqual(m.data(m.index(i, 1)), r["display_name"])
            self.assertEqual(m.data(m.index(i, 2)), r["captured_nickname"])
            self.assertEqual(m.data(m.index(i, 3)), r["douyin_id"])
            self.assertEqual(m.data(m.index(i, 0), Qt.ItemDataRole.ToolTipRole), r["note"])
        with patch.object(self.w, "_confirm_watchlist_archive_dialog", return_value="synthetic-note"), \
             patch.object(self.w, "_submit_background", return_value="captured") as submit, \
             patch.object(self.w.controller, "archive_watchlist") as target:
            self.w._archive_watchlist()
            submit.call_args.args[1](None)
            target.assert_called_once_with(2, expected_revision=7, archive_note="synthetic-note")
        self.records(12, revision=8)
        self.assertEqual(self.w._selected_watchlist_record()["w_id"], 2)
        self.assertIsNone(self.w._watchlist_promotion_preview)
        self.w.watchlist_search_edit.setText("NO_MATCH_SYNTHETIC")
        self.assertIsNone(self.w._selected_watchlist_record())
        self.assertFalse(table.currentIndex().isValid())
        self.w.watchlist_search_edit.clear()
        self.assertIsNone(self.w._selected_watchlist_record())
        self.w.watchlist_restore_order.click()
        self.assertEqual(m.record_at(0)["w_id"], 1)

    def test_late_profile_reply_does_not_cross_task_context(self):
        m, table = self.dashboard()
        table.selectRow(0)
        with patch.object(self.w, "_submit_coalesced_background", return_value="captured") as submit, \
             patch.object(self.w, "_apply_profile_resolution") as apply:
            self.w._submit_profile_open("dashboard", 10)
            callback = submit.call_args.kwargs["on_success"]
            m.set_rows(accounts(), evidence_source="other", context_key="task-two")
            table.selectRow(0)
            self.assertEqual(self.w._selected_dashboard_a_number(), 10)
            callback(object())
            apply.assert_not_called()

    def test_sort_restores_visible_current_account_and_keyboard_navigation_in_both_tables(self):
        QApplication.setActiveWindow(self.w)
        self.records(100)
        self.w._apply_watchlist_snapshot(WatchlistSnapshot(
            7, 101, tuple(_record(n) for n in range(100, 0, -1))))
        m, table = self.dashboard()
        m.set_rows(tuple(DashboardAccountRow(n, AccountStatus.DOWNLOADED, n % 2 == 0)
                         for n in range(100, 0, -1)),
                   evidence_source="synthetic", context_key="visible-follow")
        for page, model, view, binding in (
            ("结果看板", m, table, self.w._dashboard_sort_binding),
            ("观察名单", self.w.watchlist_model, self.w.watchlist_table, self.w._watchlist_sort_binding),
        ):
            self.w.navigate_to_page_label(page)
            view.selectRow(0)
            view.scrollTo(model.index(0, 0))
            view.setFocus()
            self.app.processEvents()
            self.assertTrue(view.hasFocus())
            binding.clicked(0)
            self.app.processEvents()
            selected = view.selectionModel().selectedRows(0)
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0].row(), 99)
            self.assertEqual(view.currentIndex().row(), 99)
            self.assertTrue(view.viewport().rect().intersects(view.visualRect(view.currentIndex())), page)
            QTest.keyClick(view, Qt.Key.Key_Up)
            self.app.processEvents()
            self.assertEqual(view.currentIndex().row(), 98)
            if page == "结果看板":
                self.assertEqual(self.w._selected_dashboard_a_number(), 99)
            else:
                self.assertEqual(self.w._selected_watchlist_record()["w_id"], 99)
            binding.clicked(0)
            self.app.processEvents()
            self.assertEqual(view.currentIndex().row(), 1)
            self.assertTrue(view.viewport().rect().intersects(view.visualRect(view.currentIndex())), page)

    def test_contains_filter_and_refresh_keep_search_focus_without_reselecting_hidden_account(self):
        m, table = self.dashboard()
        QApplication.setActiveWindow(self.w)
        rows = tuple(DashboardAccountRow(n, AccountStatus.DOWNLOADED, False)
                     for n in (170, 117, 17, 2))
        m.set_rows(rows, evidence_source="synthetic", context_key="filter-focus")
        table.selectRow(2)
        field = self.w.dashboard_account_search
        field.setFocus()
        self.assertTrue(field.hasFocus())
        field.setText("17")
        self.app.processEvents()
        self.assertEqual(m.rowCount(), 3)
        self.assertEqual(self.w._selected_dashboard_a_number(), 17)
        self.assertTrue(field.hasFocus())
        m.sort(0, DESC)
        m.set_rows(rows, evidence_source="new", context_key="filter-focus")
        self.app.processEvents()
        self.assertTrue(field.hasFocus())
        self.assertEqual(self.w._selected_dashboard_a_number(), 17)
        field.setText("2")
        self.assertIsNone(self.w._selected_dashboard_a_number())
        self.assertFalse(table.currentIndex().isValid())
        field.clear()
        self.assertIsNone(self.w._selected_dashboard_a_number())

    def test_both_tables_share_selected_background_when_focused_and_unfocused_in_both_themes(self):
        from PySide6.QtGui import QColor
        from douk_manager.ui.theme.theme_manager import ThemeMode
        from douk_manager.ui.theme.tokens import PageColors
        def luminance(color):
            values = (color.redF(), color.greenF(), color.blueF())
            linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
            return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))
        self.records(10)
        self.dashboard()
        QApplication.setActiveWindow(self.w)
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for page, view, field in (
                ("结果看板", self.w.dashboard_account_table, self.w.dashboard_account_search),
                ("观察名单", self.w.watchlist_table, self.w.watchlist_search_edit),
            ):
                self.w.navigate_to_page_label(page)
                view.selectRow(0)
                view.scrollTo(view.model().index(0, 0))
                for focus_target in (view, field):
                    focus_target.setFocus()
                    self.app.processEvents()
                    rect = view.visualRect(view.model().index(0, 1))
                    pixel = view.viewport().grab().toImage().pixelColor(rect.left() + 3, rect.top() + 2)
                    expected = QColor(PageColors.RESULT_SELECTION_BACKGROUND_LIGHT if mode is ThemeMode.LIGHT
                                      else PageColors.RESULT_SELECTION_BACKGROUND_DARK)
                    self.assertEqual(pixel, expected,
                                     (page, mode.value, focus_target is view, pixel.name()))
                    foreground = QColor(self.w._modern_theme.palette.text_primary)
                    levels = sorted((luminance(pixel), luminance(foreground)))
                    self.assertGreaterEqual((levels[1] + 0.05) / (levels[0] + 0.05), 4.5)

    def test_scoped_performance_and_theme_images(self):
        from douk_manager.ui.theme.theme_manager import ThemeMode
        # These benchmarks intentionally measure injected immutable table data.
        # Tab entry normally fetches a new snapshot; do not overwrite this data.
        results = []
        for count in (100, 1700, 5000):
            self.records(count)
            for name, binding, model, table in (
                ("W", self.w._watchlist_sort_binding, self.w.watchlist_model, self.w.watchlist_table),
                ("A", self.w._dashboard_sort_binding, self.w._dashboard_account_model, self.w.dashboard_account_table)):
                if name == "A":
                    self.w.dashboard_account_scope.setCurrentIndex(
                        self.w.dashboard_account_scope.findData("all"))
                    model.set_rows(tuple(DashboardAccountRow(i, AccountStatus.DOWNLOADED, i % 2 == 0)
                                         for i in range(count, 0, -1)),
                                   evidence_source="synthetic", context_key="performance")
                    self.w._apply_dashboard_account_filter()
                self.w.navigate_to_page_label("观察名单" if name == "W" else "结果看板")
                self.app.processEvents()
                timings = {}
                for operation, action in (
                    ("sort", lambda: binding.clicked(0)),
                    ("select", lambda: table.selectRow(min(50, count-1))),
                    ("scroll", lambda: table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())),
                    ("filter", lambda: model.set_filters("all", "all", "1") if name == "W"
                     else model.set_filter("all", "1")),
                    ("restore_filter", lambda: model.set_filters("all", "all", "") if name == "W"
                     else model.set_filter("all", ""))):
                    start = time.perf_counter(); action(); self.app.processEvents()
                    timings[operation] = round((time.perf_counter()-start)*1000, 3)
                self.assertEqual(model.rowCount(), count)
                results.append(dict(table=name, rows=count, milliseconds=timings))
        # Normal unittest discovery must not depend on the specialized runner's
        # artifact directory. Keep every UI assertion active without exports.
        evidence_root = os.environ.get("SORTING_EVIDENCE")
        evidence = Path(evidence_root) if evidence_root else None
        if evidence is not None:
            (evidence/"performance.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
            self.w._modern_theme.set_mode(mode)
            for page, table_name in (("观察名单", "watchlist_table"), ("结果看板", "dashboard_account_table")):
                self.w.navigate_to_page_label(page); self.app.processEvents()
                table = getattr(self.w, table_name)
                binding = (self.w._watchlist_sort_binding if table_name == "watchlist_table"
                           else self.w._dashboard_sort_binding)
                binding.clicked(0)
                table.selectRow(0); self.app.processEvents()
                self.assertTrue(table.horizontalHeader().isSortIndicatorShown())
                image = self.w.grab()
                self.assertFalse(image.isNull())
                if evidence is not None:
                    self.assertTrue(image.save(str(evidence/f"{mode.value}-{table_name}.png")))
                binding = (self.w._watchlist_sort_binding if table_name == "watchlist_table"
                           else self.w._dashboard_sort_binding)
                binding.clicked(5 if table_name == "watchlist_table" else 2)
                table.selectRow(0)
                self.app.processEvents()
                image = self.w.grab()
                self.assertFalse(image.isNull())
                if evidence is not None:
                    self.assertTrue(image.save(
                        str(evidence/f"{mode.value}-{table_name}-secondary.png")))
