from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QToolButton, QWidget

from douk_manager.core.search_index import SearchIndex, SearchMatch
from douk_manager.ui.dialogs.command_palette import CommandPalette, command_palette_stylesheet
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME
from douk_manager.ui_state import WindowStateStore
from test_search_index_readonly import make_paths, temporary_root, write_master
from test_search_log_preference import FakeSettings, KEY


class SearchPanelContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = temporary_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.paths = make_paths(self.root)
        write_master(self.paths, [{"url": "https://example.test", "mark": "group"}])
        self.paths.tasks.mkdir(parents=True)
        (self.paths.tasks / "Daily-group.json").write_text("SYNTHETIC", encoding="utf-8")
        self.paths.manager_logs.mkdir(parents=True)
        (self.paths.manager_logs / "DouKManager_2026-09-30_10-00-00-000000.log").write_text("SYNTHETIC", encoding="utf-8")
        self.dialogs = []
        self.addCleanup(self._close)

    def _close(self):
        for dialog in self.dialogs:
            dialog.close()
            dialog.deleteLater()
        self.app.processEvents()

    def _palette(self, *, focusable=False, **kwargs):
        panel = CommandPalette(page_entries=(
            SearchMatch("page", "总览", "概览", "page:overview"),
            SearchMatch("page", "账号审计", "账号数据", "page:account-audit"),
        ), search_index=SearchIndex(self.paths), **kwargs)
        if not focusable:
            panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        panel.show()
        self.app.processEvents()
        self.dialogs.append(panel)
        return panel

    def _query(self, panel, text):
        panel.search.setText(text)
        panel._apply_query()

    def _matches(self, panel):
        return [(panel.results.item(i), panel.results.item(i).data(Qt.ItemDataRole.UserRole))
                for i in range(panel.results.count())
                if panel.results.item(i).data(Qt.ItemDataRole.UserRole) is not None]

    def test_clear_removes_old_results_immediately(self):
        panel = self._palette()
        self._query(panel, "group")
        self.assertTrue(self._matches(panel))
        panel.search.clear()
        self.assertEqual(panel.results.count(), 0)
        self.assertIn("输入关键字开始搜索", panel.status.text())
        self.assertTrue(panel.isVisible())

    def test_debounce_change_cannot_activate_old_query(self):
        panel = self._palette()
        self._query(panel, "group")
        old_item = self._matches(panel)[0][0]
        emitted = []
        panel.entry_activated.connect(emitted.append)
        panel.search.setText("new-query")
        panel._activate_current()
        self.assertEqual(emitted, [])
        self.assertEqual(panel.results.count(), 0)
        self.assertEqual(panel.debounce_ms, 200)
        # Old wrapped Qt items may have been destroyed; direct activation is not required.

    def test_up_down_enter_skip_headers_and_emit_only_one_navigation(self):
        panel = self._palette()
        self._query(panel, "group")
        entries = self._matches(panel)
        self.assertEqual(len(entries), 2)
        self.assertEqual(panel.results.currentItem(), entries[0][0])
        QTest.keyClick(panel.search, Qt.Key.Key_Down)
        self.assertEqual(panel.results.currentItem(), entries[1][0])
        QTest.keyClick(panel.search, Qt.Key.Key_Up)
        self.assertEqual(panel.results.currentItem(), entries[0][0])
        emitted = []
        panel.entry_activated.connect(emitted.append)
        QTest.keyClick(panel.search, Qt.Key.Key_Return)
        panel._activate_current()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].kind, "account")

    def test_single_click_navigates_but_never_runs_button_action(self):
        action = SearchMatch("button", "按顺序运行已选", "下载队列 · 运行控制", "queue:run")
        panel = self._palette(button_entries=(action,))
        self._query(panel, "按顺序运行")
        emitted = []
        panel.entry_activated.connect(emitted.append)
        item = self._matches(panel)[0][0]
        panel.results.itemClicked.emit(item)
        panel.results.itemActivated.emit(item)
        self.assertEqual(emitted, [action])

    def test_ctrl_k_toggles_dialog_and_escape_closes(self):
        for key, modifier in ((Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier),
                              (Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)):
            for focus_name in ("search", "results", "log_destination"):
                with self.subTest(key=key, focus=focus_name):
                    panel = self._palette()
                    QTest.keyClick(getattr(panel, focus_name), key, modifier)
                    self.assertFalse(panel.isVisible())

    def test_embedded_palette_close_keys_follow_focus_beyond_search_input(self):
        host = QWidget()
        host.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        host.resize(1600, 1000)
        background = QLineEdit(host)
        host.show()
        host.activateWindow()
        self.dialogs.append(host)
        for key, modifier in ((Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
                              (Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)):
            for focus_name in ("search", "log_destination", "viewport", "surface", "background", "host"):
                with self.subTest(key=key, focus=focus_name):
                    panel = self._palette(parent=host, focusable=True)
                    focus = {"viewport": panel.results.viewport(), "surface": panel.surface,
                             "background": background, "host": host}.get(focus_name)
                    focus = focus if focus is not None else getattr(panel, focus_name)
                    focus.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                    if focus_name == "viewport":
                        self._query(panel, "group")
                    focus.setFocus(Qt.FocusReason.TabFocusReason)
                    self.app.processEvents()
                    self.assertIs(self.app.focusWidget(), focus.focusProxy() or focus)
                    QTest.keyClick(self.app.focusWidget(), key, modifier)
                    self.assertFalse(panel.isVisible())
                    self.assertTrue(host.isVisible())

    def test_embedded_close_filter_ignores_separate_dialog_and_is_removed_on_hide(self):
        host = QWidget()
        host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        host.resize(1600, 1000)
        host.show()
        self.dialogs.append(host)
        panel = self._palette(parent=host)
        other = QDialog(host)
        other.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        other_field = QLineEdit(other)
        other.show()
        self.dialogs.append(other)
        QTest.keyClick(other_field, Qt.Key.Key_Escape)
        self.assertTrue(panel.isVisible())
        self.assertFalse(other.isVisible())
        panel.hide()
        rejected = []
        panel.rejected.connect(lambda: rejected.append(True))
        QTest.keyClick(host, Qt.Key.Key_Escape)
        self.assertEqual(rejected, [])
        panel.show()
        QTest.keyClick(host, Qt.Key.Key_Escape)
        self.assertFalse(panel.isVisible())

    def test_stale_master_or_removed_task_is_not_emitted(self):
        panel = self._palette()
        self._query(panel, "A1")
        emitted = []
        panel.entry_activated.connect(emitted.append)
        write_master(self.paths, [{"mark": "changed identity"}])
        panel._activate_current()
        self.assertEqual(emitted, [])
        self.assertIn("主档", panel.status.text())
        self.assertTrue(panel.isVisible())
        self._query(panel, "Daily")
        (self.paths.tasks / "Daily-group.json").unlink()
        panel._activate_current()
        self.assertEqual(emitted, [])
        self.assertIn("任务", panel.status.text())

    def test_unreadable_account_warning_remains_when_other_groups_match(self):
        self.paths.master_settings.unlink()
        panel = self._palette()
        self._query(panel, "group")
        text = " ".join(panel.results.item(i).text() for i in range(panel.results.count()))
        self.assertIn("账号数据当前不可读", text)
        self.assertEqual([match.kind for _, match in self._matches(panel)], ["task"])

    def test_log_count_remaining_and_full_source_index_are_consistent(self):
        for i in range(60):
            (self.paths.manager_logs / f"sample-{i:02}.log").write_text("SYNTHETIC", encoding="utf-8")
        panel = self._palette()
        self._query(panel, "管理器日志")
        text = " ".join(panel.results.item(i).text() for i in range(panel.results.count()))
        self.assertIn("日志名称 · 61 项", text)
        self.assertIn("只显示 50", text)
        self.assertIn("还有 11 条", text)
        self.assertIn("来源列表仍列出全部文件", text)
        self.assertEqual(len(panel._search_index.log_index.files_for_source("manager")), 61)

    def test_checkbox_changes_tags_not_matches_or_order_and_preserves_session_on_failure(self):
        from douk_manager.ui_state import SearchLogPreference
        model = SearchLogPreference(WindowStateStore(FakeSettings({KEY: True}, fail_save=True)))
        panel = self._palette(log_preference=model)
        self._query(panel, "DouKManager")
        before = [entry for _, entry in self._matches(panel)]
        panel.log_destination.setChecked(False)
        after = [entry for _, entry in self._matches(panel)]
        self.assertEqual(before, after)
        self.assertFalse(panel.log_destination_checked)
        self.assertIn("本次选择未能保存", panel.preference_warning.text())
        self.assertFalse(panel.preference_warning.isHidden())
        self.assertEqual(panel.result_delegate.destination_label(before[0]), "原页面入口")
        panel.close()
        reopened = self._palette(log_preference=model)
        self.assertFalse(reopened.log_destination.isChecked())
        self.assertIn("未能保存", reopened.preference_warning.text())

    def test_empty_query_and_restore_warning_coexist(self):
        from douk_manager.ui_state import SearchLogPreference
        model = SearchLogPreference(WindowStateStore(FakeSettings({KEY: "invalid"})))
        panel = self._palette(log_preference=model)
        self.assertTrue(panel.log_destination.isChecked())
        self.assertEqual(panel.results.count(), 0)
        self.assertIn("输入关键字开始搜索", panel.status.text())
        self.assertIn("上次选择无法恢复", panel.preference_warning.text())
        self.assertFalse(panel.preference_warning.isHidden())

    def test_main_window_factory_shares_preference_toggles_and_restores_compact_focus(self):
        # Exercise the real factory methods without LegacyMainWindow/controller
        # startup, services, external processes or default formal paths.
        from types import SimpleNamespace
        from douk_manager.ui.shell.main_window import ModernMainWindow
        from douk_manager.ui_state import SearchLogPreference

        class ShellShim(QWidget):
            _open_command_palette = ModernMainWindow._open_command_palette
            _clear_command_palette = ModernMainWindow._clear_command_palette

            def _command_page_entries(self):
                return (SearchMatch("page", "总览", "概览", "page:overview"),)

            def _command_button_entries(self):
                return ()

            def _activate_command_entry(self, entry):
                self.activated.append(entry)

        shell = ShellShim()
        shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        shell.resize(1100, 700)
        shell.controller = SimpleNamespace(paths=self.paths)
        shell._modern_theme = SimpleNamespace(palette=DARK_THEME)
        shell._search_log_preference = SearchLogPreference(WindowStateStore(FakeSettings()))
        shell.modern_header = SimpleNamespace(search=QLineEdit(shell), search_button=QToolButton(shell))
        shell._command_shortcut = QShortcut(QKeySequence("Ctrl+K"), shell)
        shell._command_shortcut.activated.connect(shell._open_command_palette)
        shell.activated = []
        shell.show()
        self.dialogs.append(shell)
        self.app.processEvents()

        shell._open_command_palette("DouKManager")
        self.app.processEvents()  # Settle wrapped, search-local layout metrics.
        first = shell._command_palette
        self.assertIs(first._log_preference, shell._search_log_preference)
        self.assertEqual(first.result_delegate.palette, DARK_THEME)
        self.assertTrue(first.isVisible())
        self.assertFalse(shell._command_shortcut.isEnabled())
        self.assertEqual(first.surface.y(), int(shell.height() * .11))
        self.assertTrue(first.rect().contains(first.surface.geometry()))
        self.assertLessEqual(first._footer.height(), 45)
        self.assertIsNone(shell.findChild(QWidget, "commandPaletteScrim"))
        first.log_destination.setChecked(False)
        with patch.object(shell.modern_header.search, "setFocus") as focus:
            shell._open_command_palette()
            self.assertIsNone(shell._command_palette)
            focus.assert_called_once_with(Qt.FocusReason.PopupFocusReason)
        self.assertTrue(shell._command_shortcut.isEnabled())

        shell.modern_header.search.hide()  # compact header uses the icon entry
        shell._open_command_palette("DouKManager")
        reopened = shell._command_palette
        self.assertFalse(reopened.log_destination.isChecked())
        with patch.object(shell.modern_header.search_button, "setFocus") as focus:
            reopened.reject()
            self.assertIsNone(shell._command_palette)
            focus.assert_called_once_with(Qt.FocusReason.PopupFocusReason)
        self.assertTrue(shell._command_shortcut.isEnabled())
        shell._open_command_palette()
        third = shell._command_palette
        QTest.keyClick(third.search, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(shell._command_palette)
        self.assertTrue(shell._command_shortcut.isEnabled())
        self.assertEqual(shell.activated, [])

    def test_highlight_escapes_html_and_maps_unicode_casefold_to_original_text(self):
        from douk_manager.ui.widgets.search_result_delegate import highlight_html
        value = highlight_html("Straße <log>", "SS", "#ffcc66", "#101010")
        self.assertIn(">ß</span>", value)
        self.assertIn("&lt;log&gt;", value)
        self.assertNotIn("<log>", value)
        self.assertEqual(highlight_html("<>&", "", "#fff", "#000"), "&lt;&gt;&amp;")

    def test_delegate_does_not_paint_a_second_native_decoration(self):
        from types import SimpleNamespace
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem
        panel = self._palette()
        self._query(panel, "总览")
        item = self._matches(panel)[0][0]
        option = QStyleOptionViewItem()
        option.widget = panel.results
        option.font = panel.results.font()
        option.rect = panel.results.visualItemRect(item)
        controls = []
        stub = SimpleNamespace(drawControl=lambda control, opt, painter, widget:
                               controls.append(opt.icon.isNull()))
        image = QImage(panel.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            with patch.object(panel.results, "style", return_value=stub):
                panel.result_delegate.paint(painter, option, panel.results.indexFromItem(item))
        finally:
            painter.end()
        self.assertEqual(controls, [True])

    def test_filter_and_checkbox_repaint_do_not_read_files_after_open(self):
        from douk_manager.ui_state import SearchLogPreference
        model = SearchLogPreference(WindowStateStore(FakeSettings()))
        panel = self._palette(log_preference=model)
        with patch.object(Path, "open", side_effect=AssertionError("filter I/O")), \
             patch.object(Path, "stat", side_effect=AssertionError("filter stat")), \
             patch.object(Path, "iterdir", side_effect=AssertionError("filter scan")):
            self._query(panel, "group")
            panel.log_destination.setChecked(False)
            self._query(panel, "日志")
            self.assertTrue(self._matches(panel))

    def test_light_and_dark_delegate_wrap_long_names_at_compact_width(self):
        long_entry = SearchMatch("button", "非常长的按钮名称" * 12,
                                 "来源区域 " + "long English filename & caption " * 9, "safe:target")
        from douk_manager.ui_state import SearchLogPreference
        for palette in (LIGHT_THEME, DARK_THEME):
            model = SearchLogPreference(WindowStateStore(FakeSettings({KEY: "invalid"})))
            panel = self._palette(button_entries=(long_entry,), log_preference=model)
            panel.resize(520, 500)
            panel.apply_palette(palette)
            self._query(panel, "名称")
            self.app.processEvents()
            item = self._matches(panel)[0][0]
            self.assertGreater(panel.results.visualItemRect(item).height(), 60)
            # Hidden widgets have no meaningful layout coordinates. Verify the
            # agreed warning placement with a real, visible recovery state.
            self.assertTrue(panel.preference_warning.isVisible())
            warning = panel.preference_warning.mapTo(panel, panel.preference_warning.rect().topLeft())
            help_pos = panel.preference_help.mapTo(panel, panel.preference_help.rect().bottomLeft())
            results_pos = panel.results.mapTo(panel, panel.results.rect().topLeft())
            warning_bottom = panel.preference_warning.mapTo(panel, panel.preference_warning.rect().bottomLeft())
            self.assertGreater(warning.y(), help_pos.y())
            self.assertGreater(results_pos.y(), warning_bottom.y())


if __name__ == "__main__":
    unittest.main()
