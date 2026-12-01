from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QSettings
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QPushButton, QTableView
from douk_manager.config import AppConfig
from douk_manager.core.search_index import SearchIndex
from douk_manager.core.log_file_index import LogFileIndex, log_sources
from douk_manager.core.account_audit import Disposition
from douk_manager.ui.dialogs.command_palette import CommandPalette
from douk_manager.ui.pages.account_search_model import AccountSearchModel
from douk_manager.ui.pages.log_locator_page import LogExternalActions
from douk_manager.ui.shell.main_window import ModernMainWindow
from douk_manager.ui.widgets.search_outline import outline, SearchLocationFeedback
from douk_manager.ui.widgets.search_buttons import button_entries
from douk_manager.ui_state import WindowStateStore
from douk_manager.startup import StartupState
from test_search_index_readonly import temporary_root, make_paths, write_master, fingerprints
import test_account_audit_gui as audit_tests
import os


class SearchNavigationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = temporary_root()
        self.root = Path(self.tmp.name)
        self.paths = make_paths(self.root)
        self.paths.tasks.mkdir(parents=True)
        write_master(self.paths, [{"mark": f"账号{i}", "url": f"https://example.test/user/{i}", "enable": i != 2}
                                  for i in range(1, 13)])
        AppConfig(engine_exe=str(self.paths.engine_exe), video_root=str(self.paths.video_root),
                  index_root=str(self.paths.index_root), old_screenshot_dir=str(self.root / "old-screenshots"),
                  collector_token="SYNTHETIC_ONLY").save(self.root / "Data" / "app_config.json")
        for i in range(5):
            (self.paths.tasks / f"Batch_{i}.json").write_text("{}", encoding="utf-8")
        for source in log_sources(self.paths):
            source.directory.mkdir(parents=True, exist_ok=True)
            for date in ("2026-09-25", "2026-09-29", "2026-09-26"):
                (source.directory / f"{source.id}_{date}_12-00-00{source.extensions[0]}").write_text("SYNTHETIC LOG", encoding="utf-8")
        self.env = patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(self.root)})
        self.env.start()
        self.window = ModernMainWindow(window_state_store=WindowStateStore(QSettings(str(self.root / "ui.ini"), QSettings.Format.IniFormat)))
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.resize(1600, 1000)
        self.window.show()
        self.app.processEvents()
        self.assertIsNone(self.window._modern_shell_install_error)
        self.window.controller.startup_state = StartupState.READY
        self.window._apply_action_gate()
        self.window._render_task_paths(sorted(self.paths.tasks.glob("*.json")))
        self.window.log_locator_page.actions = LogExternalActions(opener=Mock(return_value=True), explorer=Mock())

    def tearDown(self):
        window = self.window
        for timer in window.findChildren(__import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer):
            timer.stop()
        window.controller.begin_closing()
        window.hide()
        window.deleteLater()
        self.app.processEvents()
        for handler in list(window.controller.logger.handlers):
            window.controller.logger.removeHandler(handler)
            handler.close()
        self.env.stop()

    def _match(self, query, kind):
        index = SearchIndex(self.paths)
        results = index.search(query)
        return getattr(results, {"account": "account_matches", "task": "task_matches", "log": "log_matches"}[kind])[0]

    def test_twelve_unique_pages_and_actual_buttons_disabled_duplicates_and_safety(self):
        w = self.window
        self.assertEqual(w.tabs.count(), 12)
        self.assertEqual(len(set(e.payload for e in w._command_page_entries())), 12)
        buttons = w._command_button_entries()
        self.assertTrue(any("按顺序运行已选" in b.title for b in buttons))
        homes = [b for b in buttons if b.title == "打开主页"]
        self.assertGreaterEqual(len(homes), 3)
        self.assertEqual(len(set(b.subtitle for b in homes)), len(homes))
        self.assertTrue(any("当前不可用" in b.subtitle for b in homes))
        self.assertTrue(any(b.title == "在文件夹中显示" for b in buttons))
        choosers = [b for b in buttons if b.title == "选择"]
        self.assertGreaterEqual(len(choosers), 5)
        self.assertEqual(len({b.subtitle for b in choosers}), len(choosers))
        self.assertTrue(all("操作 " not in b.subtitle for b in choosers))
        self.assertTrue(all(not re.search(r"(?:^| · )操作 [0-9]+(?:$| · )", b.subtitle) for b in buttons))
        for field in ("下载引擎 main.exe", "视频账号目录", "索引目录", "旧截图目录", "新下载引擎 ZIP"):
            self.assertTrue(any(field in b.subtitle for b in choosers), field)
        target = next(b for b in buttons if "按顺序运行已选" in b.title)
        clicked = Mock()
        target.payload.widget().clicked.connect(clicked)
        before = [w.task_list.item(i).checkState() for i in range(5)]
        w._activate_command_entry(target)
        clicked.assert_not_called()
        self.assertEqual(before, [w.task_list.item(i).checkState() for i in range(5)])
        self.assertIs(w.tabs.currentWidget(), w.modern_feature_pages["download-queue"])

    def test_unnamed_button_subtitle_uses_page_without_invented_operation_number(self):
        page = self.window.log_locator_page
        button = QPushButton("没有分区的合成按钮", page)
        button.clicked.connect(lambda: None)
        button.show()
        entries = button_entries(page, "日志定位", "page:log-locator")
        match = next(entry for entry in entries if entry.payload.widget() is button)
        self.assertEqual(match.subtitle, "日志定位")
        button.setEnabled(False)
        match = next(entry for entry in button_entries(page, "日志定位", "page:log-locator")
                     if entry.payload.widget() is button)
        self.assertEqual(match.subtitle, "日志定位 · 当前不可用")
        self.assertIs(match.payload.widget(), button)

    def test_button_pure_diagnostic_and_stats_reveal_never_clicks_action(self):
        w = self.window
        buttons = w._command_button_entries()
        for target in [next(b for b in buttons if b.title == "打开管理器日志"),
                       next(b for b in buttons if b.payload.widget() is w.log_stats_export_button)]:
            clicked = Mock()
            target.payload.widget().clicked.connect(clicked)
            w._activate_command_entry(target)
            self.app.processEvents()
            self.assertTrue(target.payload.widget().isVisible())
            clicked.assert_not_called()

    def test_search_reveals_both_folded_sections_after_tabs_are_reordered(self):
        w = self.window
        bar = w.tabs.tabBar()
        overview = w.modern_overview
        dashboard = w.modern_feature_pages["result-dashboard"]
        bar.moveTab(w.tabs.indexOf(overview), w.tabs.count() - 1)
        bar.moveTab(w.tabs.indexOf(dashboard), 0)
        self.assertNotEqual(w.tabs.indexOf(overview), 0)
        self.assertNotEqual(w.tabs.indexOf(dashboard), w.dashboard_tab_index)
        w.modern_overview.set_diagnostics_expanded(False)
        w.log_stats_expand_button.setChecked(False)
        before = (fingerprints(self.paths.tasks), self.paths.master_settings.read_bytes(),
                  self.paths.master_settings.stat().st_mtime_ns)
        palette = CommandPalette(page_entries=w._command_page_entries(), button_entries=w._command_button_entries(),
                                 search_index=SearchIndex(self.paths), parent=w)
        self.addCleanup(palette.deleteLater)
        for page, target_widget in ((overview, w.startup_log_button), (dashboard, w.log_stats_export_button)):
            query = target_widget.text()
            with self.subTest(query=query):
                palette.search.setText(query)
                palette._apply_query()
                entries = [palette.results.item(row).data(Qt.ItemDataRole.UserRole)
                           for row in range(palette.results.count())]
                target = next(entry for entry in entries if entry and entry.kind == "button"
                              and entry.title == query and entry.payload.widget() is target_widget)
                self.assertIsNotNone(target.payload.reveal)
                clicked = QSignalSpy(target.payload.widget().clicked)
                w._activate_command_entry(target)
                self.assertIs(w.tabs.currentWidget(), page)
                self.assertTrue(target.payload.widget().isVisible())
                self.assertEqual(clicked.count(), 0)
                self.assertIn("仅定位", w.statusBar().currentMessage())
        self.assertTrue(w.modern_overview._diagnostics_expanded)
        self.assertTrue(w.log_stats_expand_button.isChecked())
        self.assertEqual(before, (fingerprints(self.paths.tasks), self.paths.master_settings.read_bytes(),
                                  self.paths.master_settings.stat().st_mtime_ns))

    def test_disabled_button_location_feedback_is_nearby_readonly_and_keeps_focus(self):
        w = self.window
        entry = next(b for b in w._command_button_entries()
                     if b.title == "打开任务日志" and not b.payload.widget().isEnabled())
        target = entry.payload.widget()
        clicked = Mock()
        target.clicked.connect(clicked)
        before = (fingerprints(self.paths.tasks), self.paths.master_settings.read_bytes(),
                  self.paths.master_settings.stat().st_mtime_ns)
        w._activate_command_entry(entry)
        self.app.processEvents()
        w.dashboard_task_selector.setFocus()
        focused = self.app.focusWidget()
        w._point_to_widget(target)
        notice = w._search_location_feedback

        self.assertTrue(notice.isVisible())
        self.assertEqual(notice.text(), "仅定位：当前不可用，未解除门禁。")
        self.assertEqual(w.statusBar().currentMessage(), notice.text())
        self.assertEqual(notice.timer.interval(), 7000)
        self.assertTrue(notice.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(notice.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIs(self.app.focusWidget(), focused)
        self.assertEqual(notice.font(), target.font())
        self.assertGreaterEqual(notice.width() - 22, notice.fontMetrics().horizontalAdvance(notice.text()))
        self.assertTrue(w.rect().contains(notice.geometry()))
        self.assertLess(abs(notice.y() - target.mapTo(w, target.rect().bottomLeft()).y()), 12)
        self.assertFalse(target.isEnabled())
        clicked.assert_not_called()
        self.assertEqual(before, (fingerprints(self.paths.tasks), self.paths.master_settings.read_bytes(),
                                  self.paths.master_settings.stat().st_mtime_ns))

    def test_location_feedback_replaces_and_clears_on_page_leave_or_target_hide(self):
        w = self.window
        entry = next(b for b in w._command_button_entries() if b.title == "打开管理器日志")
        w._activate_command_entry(entry)
        first = w._search_location_feedback
        replaced = QSignalSpy(first.cleared)
        w._point_to_widget(entry.payload.widget())
        self.assertEqual(replaced.count(), 1)
        second = w._search_location_feedback
        page_left = QSignalSpy(second.cleared)
        w.tabs.setCurrentIndex((w.tabs.currentIndex() + 1) % w.tabs.count())
        self.assertEqual(page_left.count(), 1)
        self.assertFalse(second.isVisible())
        w._activate_command_entry(entry)
        third = w._search_location_feedback
        target_hidden = QSignalSpy(third.cleared)
        entry.payload.widget().hide()
        self.assertEqual(target_hidden.count(), 1)
        self.assertFalse(third.isVisible())

    def test_location_feedback_timeout_and_window_hide_clear_once(self):
        w = self.window
        entry = next(b for b in w._command_button_entries() if b.title == "打开管理器日志")
        w._activate_command_entry(entry)
        w._search_location_feedback.clear()
        target = entry.payload.widget()
        short = SearchLocationFeedback(target, "仅定位：未执行操作。", duration=10)
        expired = QSignalSpy(short.cleared)
        self.assertTrue(expired.wait(500))
        self.assertEqual(expired.count(), 1)
        w._point_to_widget(target)
        notice = w._search_location_feedback
        closed = QSignalSpy(notice.cleared)
        w.hide()
        self.assertEqual(closed.count(), 1)
        self.assertFalse(notice.isVisible())

    def test_destroyed_button_stale_result_does_not_route(self):
        w = self.window
        b = QPushButton("临时真实按钮", w.log_locator_page)
        b.clicked.connect(lambda: None)
        b.show()
        target = next(e for e in w._command_button_entries() if e.title == b.text())
        b.setParent(None)
        old = w.tabs.currentIndex()
        w._activate_command_entry(target)
        self.assertEqual(w.tabs.currentIndex(), old)
        self.assertIn("失效", w.statusBar().currentMessage())
        b.deleteLater()

    def test_master_without_audit_all_neighbors_clear_old_selection_and_decisions_preserved(self):
        w = self.window
        w._account_audit_decisions[2] = Disposition.PENDING_REVIEW
        w._account_audit_model.set_decisions(w._account_audit_decisions)
        w.account_audit_table.selectRow(1)
        w.account_audit_filter.setCurrentIndex(w.account_audit_filter.findData("disabled"))
        w.account_audit_search.setText("A2")
        w._activate_command_entry(self._match("A12", "account"))
        self.assertEqual(w.account_audit_filter.currentData(), "all")
        self.assertEqual(w.account_audit_search.text(), "")
        self.assertEqual(w._account_audit_model.rowCount(), 12)
        self.assertFalse(w.account_audit_table.selectionModel().selectedRows())
        self.assertFalse(w.account_audit_open_home_button.isEnabled())
        self.assertFalse(w.account_audit_apply_button.isEnabled())
        self.assertEqual(w._account_audit_decisions, {2: Disposition.PENDING_REVIEW})
        self.assertEqual(w._account_audit_model.data(w._account_audit_model.index(11, 3)), "尚未审计")
        w.account_audit_table.selectRow(11)
        self.assertTrue(w.account_audit_open_home_button.isEnabled())

    def test_changed_master_rejects_old_hit_and_marks_report_stale(self):
        w = self.window
        report = replace(audit_tests._report(12), master_sha256=w._account_audit_model.master_version)
        w._apply_account_audit_report(report)
        old = self._match("A12", "account")
        write_master(self.paths, [{"mark": "new person", "url": "https://example.test/new"}] * 12)
        oldpage = w.tabs.currentIndex()
        w._activate_command_entry(old)
        self.assertEqual(w.tabs.currentIndex(), oldpage)
        w.navigate_to_page_label("账号审计")
        self.assertFalse(w._account_audit_model.audit_current)
        self.assertEqual(w._account_audit_model.data(w._account_audit_model.index(0, 3)), "过期")
        self.assertIn("审计过期", w.account_audit_warnings.text())
        self.assertFalse(w.account_audit_apply_button.isEnabled())

    def test_unreadable_invalid_master_not_old_rows_and_manual_refresh_no_audit(self):
        w = self.window
        self.paths.master_settings.write_text("broken", encoding="utf-8")
        with patch.object(w.controller.account_audit, "build_report", side_effect=AssertionError("must not scan")):
            w._refresh_account_master()
        self.assertEqual(w._account_audit_model.rowCount(), 0)
        self.assertIn("无效", w.account_audit_warnings.text())
        self.assertFalse(w.account_audit_apply_button.isEnabled())

    def test_audit_success_auto_reaudit_original_hook_preserved(self):
        w = self.window
        w._account_audit_refresh_after_apply = True
        with patch.object(w, "_start_account_audit_scan") as scan:
            w._account_audit_apply_removed()
        scan.assert_called_once()

    def test_task_same_and_other_row_preserve_business_current_check_order_position(self):
        w = self.window
        w.navigate_to_page_label("下载队列")
        for checked in ((), (0, 2, 4)):
            for row in range(5):
                w.task_list.item(row).setCheckState(Qt.CheckState.Checked if row in checked else Qt.CheckState.Unchecked)
            w.task_list.setCurrentRow(2)
            baseline = ([w.task_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(5)],
                        [w.task_list.item(i).checkState() for i in range(5)], w.task_list.currentRow(), w.queue_move_position.value())
            for target in ("Batch_2", "Batch_3"):
                w._activate_command_entry(self._match(target, "task"))
                self.assertEqual(baseline, ([w.task_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(5)],
                                           [w.task_list.item(i).checkState() for i in range(5)], w.task_list.currentRow(), w.queue_move_position.value()))
                self.assertTrue(w._task_search_notice.isVisible())
                w.task_list._search_outline.clear()
                self.assertTrue(w._task_search_notice.isHidden())

    def test_task_not_listed_refresh_required_removed_and_model_rebuild_clear(self):
        w = self.window
        new = self.paths.tasks / "New_task.json"
        new.write_text("{}", encoding="utf-8")
        match = self._match("New_task", "task")
        with patch.object(w, "refresh_tasks", side_effect=AssertionError("no auto refresh")):
            w._activate_command_entry(match)
        self.assertIn("手动刷新", w.statusBar().currentMessage())
        new.rename(new.with_suffix(".moved"))
        w._activate_command_entry(match)
        self.assertIn("移走", w.statusBar().currentMessage())
        w._activate_command_entry(self._match("Batch_2", "task"))
        indicator = w.task_list._search_outline
        w._render_task_paths(sorted(self.paths.tasks.glob("*.json")))
        self.assertTrue(indicator.isHidden())
        self.assertTrue(w._task_search_notice.isHidden())

    def test_running_queue_search_does_not_execute_refresh_or_change_state(self):
        w = self.window
        w.queue_active = True
        w.task_list.setCurrentRow(2)
        before = w.task_list.currentRow()
        with patch.object(w.controller, "list_tasks", side_effect=AssertionError("no business refresh")), patch.object(w, "_start_queue") as start:
            w._activate_command_entry(self._match("Batch_3", "task"))
        self.assertTrue(w.queue_active)
        self.assertEqual(w.task_list.currentRow(), before)
        start.assert_not_called()
        w.queue_active = False

    def test_transient_outline_expires_no_selection_or_placeholder_and_repeated_safe(self):
        w = self.window
        w.navigate_to_page_label("下载队列")
        w.task_list.setCurrentRow(2)
        index = w.task_list.model().index(2, 0)
        indicator = outline(w.task_list, index)
        self.assertEqual(indicator.timer.interval(), 5000)
        cleared = QSignalSpy(indicator.cleared)
        self.assertTrue(cleared.isValid())
        indicator.timer.start(25)
        if cleared.count() == 0:
            self.assertTrue(cleared.wait(1000), "search outline clear signal did not arrive")
        self.assertEqual(w.task_list.currentRow(), 2)
        self.assertEqual(cleared.count(), 1)

    def test_all_account_columns_center_with_readonly_identity_and_tooltips(self):
        model = self.window._account_audit_model
        before = [model.data(model.index(0, c)) for c in range(model.columnCount())]
        tooltip = model.data(model.index(0, 1), Qt.ItemDataRole.ToolTipRole)
        for report in (None, replace(audit_tests._report(12), master_sha256=model.master_version),
                       replace(audit_tests._report(12), master_sha256="stale-report")):
            model.set_report(report)
            for column in range(model.columnCount()):
                self.assertEqual(model.data(model.index(0, column), Qt.ItemDataRole.TextAlignmentRole),
                                 Qt.AlignmentFlag.AlignCenter)
            self.assertEqual(model.data(model.index(0, 0), Qt.ItemDataRole.UserRole), 1)
        model.set_report(None)
        self.assertEqual([model.data(model.index(0, c)) for c in range(model.columnCount())], before)
        self.assertEqual(model.data(model.index(0, 1), Qt.ItemDataRole.ToolTipRole), tooltip)

    def test_log_table_centers_directory_and_file_columns_without_losing_entries(self):
        page = self.window.log_locator_page
        self.window.navigate_to_page_label("日志定位")
        self.assertEqual(page.table.rowCount(), 6)
        for source in (None, *[source.id for source in log_sources(self.paths)]):
            page.select_source(source)
            self.assertGreater(page.table.rowCount(), 0)
            for row in range(page.table.rowCount()):
                self.assertIsNotNone(page.table.item(row, 0).data(Qt.ItemDataRole.UserRole))
                for column in range(page.table.columnCount()):
                    item = page.table.item(row, column)
                    self.assertEqual(item.textAlignment(), Qt.AlignmentFlag.AlignCenter)
                    self.assertTrue(item.toolTip())

    def test_log_six_directory_rows_full_source_sorted_all_three_explicit_actions(self):
        page = self.window.log_locator_page
        self.window.navigate_to_page_label("日志定位")
        self.assertEqual(page.table.rowCount(), 6)
        snapshot = page.table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        page.table.selectRow(0)
        page.actions.opener.assert_not_called()
        page._double_click(0, 0)
        self.assertIsNone(page.source_id)
        page.actions.opener.assert_called_once()
        page.select_source("download")
        self.assertEqual(page.table.rowCount(), 3)
        self.assertIn("09-29", page.table.item(0, 0).text())
        page.actions.opener.reset_mock()
        page.table.selectRow(0)
        page.actions.opener.assert_not_called()
        page._double_click(0, 0)
        page.actions.opener.assert_called_once()
        page._show_selected_in_folder()
        args, kwargs = page.actions.explorer.call_args
        self.assertEqual(args[0][0], "explorer.exe")
        self.assertTrue(args[0][1].startswith("/select,"))
        self.assertFalse(kwargs["shell"])

    def test_log_page_uses_scoped_theme_and_unique_checked_source(self):
        page = self.window.log_locator_page
        self.window.navigate_to_page_label("日志定位")
        self.assertTrue(page.property("legacyRoot"))
        self.assertTrue(page.table.property("legacyModernized"))
        self.assertEqual(sum(b.isChecked() for _, b in page.source_buttons), 1)
        self.assertTrue(page.source_buttons[0][1].isChecked())
        page.select_source("native")
        self.assertEqual([value for value, b in page.source_buttons if b.isChecked()], ["native"])
        self.window._modern_theme.toggle()
        self.assertIn(self.window._modern_theme.palette.surface, page.styleSheet())
        self.assertTrue(self.window.account_audit_warnings.property("legacyBanner"))
        self.assertEqual(self.window.account_audit_warnings.styleSheet(), "")

    def test_log_two_destinations_all_sources_no_open_or_body_read(self):
        w = self.window
        sources = log_sources(self.paths)
        for checked in (True, False):
            w._search_log_preference.checked = checked
            for source in sources:
                matches = SearchIndex(self.paths).search(source.title).log_matches
                match = next(m for m in matches if m.payload.source_id == source.id)
                w._activate_command_entry(match)
                self.app.processEvents()
                expected = "日志定位" if checked else {"download": "结果看板", "manager": "总览",
                    "collector": "账号采集", "refresh": "截图与索引", "cleanup": "截图与索引", "native": "下载队列"}[source.id]
                self.assertEqual(w._display_label_for_index(w.tabs.currentIndex()), expected)
        w.log_locator_page.actions.opener.assert_not_called()
        w.log_locator_page.actions.explorer.assert_not_called()

    def test_log_missing_directory_and_file_no_creation_no_false_success(self):
        w = self.window
        w.navigate_to_page_label("日志定位")
        page = w.log_locator_page
        page.select_source("download")
        entry = page.table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        entry.identity.path.rename(entry.identity.path.with_suffix(".moved"))
        page._double_click(0, 0)
        self.assertIn("移走", page.feedback.text())
        page.actions.opener.assert_not_called()
        page.select_source(None)
        source = page.table.item(2, 0).data(Qt.ItemDataRole.UserRole).source
        self.assertTrue(source.directory.resolve().is_relative_to(self.root.resolve()))
        source.directory.rename(source.directory.with_name("Collector-moved"))
        page._double_click(2, 0)
        self.assertIn("目录", page.feedback.text())
        self.assertFalse(source.directory.exists())

    def test_log_long_chinese_space_name_and_failed_external_request_feedback(self):
        page = self.window.log_locator_page
        source = log_sources(self.paths)[5]
        path = source.directory / ("中文 空格_" + "长名称" * 20 + "_2026-09-29_14-30-00.log")
        path.write_text("NOT READ", encoding="utf-8")
        self.window.navigate_to_page_label("日志定位")
        page.select_source("native")
        page.table.selectRow(0)
        self.assertEqual(page.detail.text(), str(path))
        page.actions.opener.return_value = False
        page._double_click(0, 0)
        self.assertIn("系统未接受", page.feedback.text())
        self.assertEqual(page.actions.opener.call_args.args[0].toLocalFile(), str(path).replace("\\", "/"))

    def test_large_log_source_not_search_cap_and_ui_scroll_model_is_complete(self):
        source = log_sources(self.paths)[5]
        for i in range(1000):
            (source.directory / f"Native{i:04}_2026-09-29_12-00-00.log").write_text("SYNTHETIC", encoding="utf-8")
        w = self.window
        w.navigate_to_page_label("日志定位")
        page = w.log_locator_page
        page.select_source("native")
        self.assertEqual(page.table.rowCount(), 1003)
        search = SearchIndex(self.paths).search("引擎原生")
        self.assertEqual(len(search.log_matches), 50)
        self.assertEqual(search.log_more, 953)
        page.table.scrollToItem(page.table.item(1002, 0))
        self.assertEqual(page.table.item(1002, 0).data(Qt.ItemDataRole.UserRole).source_id, "native")

    def test_large_master_one_table_and_50_navigations_business_fingerprints_unchanged(self):
        w = self.window
        write_master(self.paths, [{"mark": f"entry{i}", "url": f"https://example.test/{i}"} for i in range(3000)])
        w.navigate_to_page_label("账号审计")
        w._refresh_account_master()
        self.assertEqual(w._account_audit_model.rowCount(), 3000)
        self.assertIsInstance(w._account_audit_model, AccountSearchModel)
        self.assertEqual(len(w.account_audit_page.findChildren(QTableView)), 1)
        index = SearchIndex(self.paths)
        index.rebuild()
        def business_fingerprints():
            from hashlib import sha256
            return (fingerprints(self.paths.tasks), sha256(self.paths.master_settings.read_bytes()).hexdigest(),
                    self.paths.master_settings.stat().st_mtime_ns,
                    (self.root / "Data" / "app_config.json").read_bytes())
        before = business_fingerprints()
        for i in range(1, 51):
            w._activate_command_entry(index.search(f"A{i}").account_matches[0])
        self.assertEqual(business_fingerprints(), before)
