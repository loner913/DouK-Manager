"""Approved palette appearance, with synthetic paths and no desktop capture."""
from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QPushButton, QStyle, QStyleOptionViewItem, QWidget

from douk_manager.core.search_index import SearchIndex, SearchMatch
from douk_manager.ui.dialogs.command_palette import CommandPalette, command_palette_stylesheet
from douk_manager.ui.widgets.search_result_delegate import (
    group_heading_metrics, result_title_metrics, search_palette_colors,
)
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME
from douk_manager.ui_state import SearchLogPreference, WindowStateStore
from test_search_index_readonly import make_paths, temporary_root, write_master
from test_search_log_preference import FakeSettings, KEY


class SearchPalettePresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = temporary_root()
        self.root = Path(self.tmp.name)
        self.paths = make_paths(self.root)
        write_master(self.paths, [{"mark": "SYNTHETIC group", "url": "https://example.test"}])
        self.paths.tasks.mkdir(parents=True)
        (self.paths.tasks / "group.json").write_text("SYNTHETIC", encoding="utf-8")
        for directory in (self.paths.download_task_logs, self.paths.manager_logs,
                          self.paths.collector_logs, self.paths.index_refresh_logs,
                          self.paths.index_cleanup_logs, self.paths.volume / "Log"):
            directory.mkdir(parents=True, exist_ok=True)
        self.host = QWidget()
        self.host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.host.resize(2560, 1400)
        self.host.move(47, 61)
        self.host.show()
        self.panels = []
        self.addCleanup(self._close)

    def _close(self):
        for panel in self.panels:
            panel.close()
            panel.deleteLater()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _settle(self):
        for _ in range(4):
            self.app.processEvents()

    def _panel(self, *, query="", settings=None, buttons=()):
        panel = CommandPalette(
            parent=self.host, search_index=SearchIndex(self.paths),
            page_entries=(SearchMatch("page", "总览", "概览", "overview"),),
            button_entries=buttons,
            log_preference=SearchLogPreference(WindowStateStore(settings or FakeSettings())),
        )
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        panel.set_initial_query(query)
        self.panels.append(panel)
        panel.show()
        self._settle()
        return panel

    def _query(self, panel, query):
        panel.search.setText(query)
        panel._apply_query()
        self._settle()

    def _assert_anchor(self, panel):
        self.assertEqual(panel.size(), self.host.size())
        self.assertEqual(panel.pos(), QPoint(0, 0))
        self.assertFalse(panel.isWindow())
        self.assertFalse(panel.isModal())
        card = panel.surface.geometry()
        self.assertEqual(card.top(), int(self.host.height() * .11))
        self.assertLessEqual(abs(card.center().x() - self.host.rect().center().x()), 1)
        scale = max(1.0, min(1.6, self.host.width() / 1600))
        self.assertEqual(card.width(), min(round(780 * scale), int(self.host.width() * .79), self.host.width() - 64))
        self.assertTrue(panel.rect().contains(card))
        self.assertLessEqual(card.height(), int(self.host.height() * .78))

    def test_first_empty_query_is_top_anchored_and_compact(self):
        panel = self._panel()
        self._assert_anchor(panel)
        self.assertLess(panel.surface.height(), 500)
        self.assertEqual(panel._body.height(), 148)
        self.assertEqual(panel.results.count(), 0)
        self.assertTrue(panel.results.isHidden())
        self.assertTrue(panel.status.isVisible())
        self.assertEqual(panel.status.text(), "输入关键字开始搜索。")
        self.assertEqual(panel.status.alignment(), Qt.AlignmentFlag.AlignCenter)
        status_center = panel.status.mapTo(panel, panel.status.rect().center())
        body_center = panel._body.mapTo(panel, panel._body.rect().center())
        self.assertLessEqual(abs(status_center.y() - body_center.y()), 4)
        self.assertEqual(panel._footer_note.text(), "尚未输入关键字")
        self.assertTrue(panel.log_destination.isChecked())
        indicator = panel.log_destination._indicator_rect()
        self.assertLessEqual(indicator.center().y(), panel.log_destination._title_height())
        self.assertGreater(panel.preference_help.y(), indicator.bottom())
        self.assertEqual(panel.surface.width(), 1248)
        # The approved v13 endpoint coordinates type, controls, and whitespace.
        self.assertEqual(panel.search.font().pixelSize(), 18)
        self.assertEqual(panel.log_destination.font().pixelSize(), 16)
        self.assertEqual(panel.preference_help.font().pixelSize(), 13)
        self.assertEqual(panel._search_note.font().pixelSize(), 14)
        self.assertEqual(panel.status.font().pixelSize(), 15)
        self.assertEqual(panel._footer_note.font().pixelSize(), 13)
        self.assertEqual(panel._search_icon.size().width(), 24)
        self.assertEqual(indicator.width(), 22)
        self.assertEqual(panel._shadow.blurRadius(), 82)

    def test_v12_typography_and_body_remain_at_1600_base(self):
        self.host.resize(1600, 900)
        panel = self._panel()
        self._assert_anchor(panel)
        self.assertEqual(panel.surface.width(), 780)
        self.assertEqual(panel._body.height(), 104)
        self.assertEqual(panel.search.font().pixelSize(), 14)
        self.assertEqual(panel.log_destination.font().pixelSize(), 12)
        self.assertEqual(panel.preference_help.font().pixelSize(), 10)
        self.assertEqual(panel._search_note.font().pixelSize(), 11)
        self.assertEqual(panel._footer_note.font().pixelSize(), 10)
        self._query(panel, "group")
        self.assertEqual(panel._body.height(), 255)

    def test_clear_returns_to_same_compact_card_without_dismissing(self):
        panel = self._panel()
        initial = panel.surface.geometry()
        self._query(panel, "group")
        self.assertGreater(panel.surface.height(), initial.height())
        self.assertTrue(panel.results.isVisible())
        panel.search.clear()
        self._settle()
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.results.count(), 0)
        self.assertEqual(panel.surface.geometry(), initial)
        self.assertFalse(panel._filter_timer.isActive())

    def test_nonempty_no_match_is_distinct_from_first_empty_query(self):
        panel = self._panel(query="NO_SYNTHETIC_MATCH")
        self._assert_anchor(panel)
        self.assertIn("没有匹配项", panel.status.text())
        self.assertEqual(panel._body.height(), 600)
        self.assertTrue(panel.status.isVisible())
        self.assertEqual(panel._footer_note.text(), "只读跳转")
        self.assertEqual(panel.results.count(), 0)

    def test_result_row_density_keeps_base_and_fits_wrapped_content(self):
        entry = SearchMatch("button", "打开管理器日志", "总览 · 操作 6", "open-manager-log")
        panel = self._panel(query="日志", buttons=(entry,))
        self._assert_anchor(panel)
        self.assertEqual(panel._body.height(), 600)
        self.assertEqual(panel.results.count(), 2)  # Group header plus the real hit.
        self.assertEqual(panel.results.sizeHintForRow(1), 48)
        self.assertEqual(group_heading_metrics(1.6), (16, 700))
        self.assertEqual(panel.result_delegate._wide(10, 12), 12)  # Destination type remains v13.
        kinds = ("page", "button", "account", "task", "log", "future-kind")
        for width, expected_height in ((1600, None), (2080, 49), (2560, 48)):
            self.host.resize(width, 1400)
            self._settle()
            for palette in (LIGHT_THEME, DARK_THEME):
                panel.apply_palette(palette)
                panel.results.clear()
                for kind in kinds:
                    panel._add_section(kind, (SearchMatch(kind, "短结果名称", "来源 · 短说明", kind),))
                self._settle()
                option = QStyleOptionViewItem()
                option.initFrom(panel.results)
                for row, kind in zip(range(1, panel.results.count(), 2), kinds):
                    with self.subTest(width=width, theme=palette.surface, kind=kind):
                        index = panel.results.model().index(row, 0)
                        panel.result_delegate.initStyleOption(option, index)
                        match = index.data(Qt.ItemDataRole.UserRole)
                        height = panel.results.sizeHintForRow(row)
                        if expected_height is None:
                            self.assertGreaterEqual(height, 50)  # v12 also grows to fit its existing padding.
                        else:
                            self.assertEqual(height, expected_height)
                        text_width, _ = panel.result_delegate._widths(panel.results.viewport().width(), option, match)
                        doc = panel.result_delegate._document(match, option, text_width)
                        self.assertLessEqual(doc.size().height() + panel.result_delegate._wide(10, 8), height)
                panel.results.clear()
                wrapped = SearchMatch("button", "很长的安全按钮名称" * 32,
                                      "Long English caption " * 32, "safe-target")
                panel._add_section("按钮 / 操作", (wrapped,))
                self._settle()
                with self.subTest(width=width, theme=palette.surface, wrapped=True):
                    height = panel.results.sizeHintForRow(1)
                    self.assertGreater(height, expected_height or 50)
                    text_width, _ = panel.result_delegate._widths(panel.results.viewport().width(), option, wrapped)
                    doc = panel.result_delegate._document(wrapped, option, text_width)
                    self.assertLessEqual(doc.size().height() + panel.result_delegate._wide(10, 8), height)

    def test_all_result_categories_are_below_group_heading_type(self):
        for kind in ("page", "button", "account", "task", "log"):
            with self.subTest(kind=kind, width=1600):
                self.assertEqual(result_title_metrics(kind, 1.0), (12, 600))
            with self.subTest(kind=kind, width=2560):
                self.assertEqual(result_title_metrics(kind, 1.6), (14, 500))
        self.assertEqual(group_heading_metrics(1.0), (11, 600))
        self.assertEqual(group_heading_metrics(1.6), (16, 700))

    def test_every_search_section_uses_the_shared_heading_style(self):
        panel = self._panel()
        panel.results.clear()
        headings = ("页面 / 功能", "按钮 / 操作", "账号", "任务", "日志名称")
        for title in headings:
            panel._add_section(title, (SearchMatch("page", title, "SYNTHETIC", title),))
        self._settle()
        for row in range(0, panel.results.count(), 2):
            index = panel.results.model().index(row, 0)
            self.assertEqual(index.data(int(Qt.ItemDataRole.UserRole) + 1), "header")
            html = panel.result_delegate._plain_document(QStyleOptionViewItem(), index, 800).toHtml()
            self.assertIn("font-size:16px", html)
            self.assertIn("font-weight:700", html)

    def test_log_destination_badge_border_matches_wide_mockup(self):
        for palette, color in ((LIGHT_THEME, "#dce8f7"), (DARK_THEME, "#223c57")):
            with self.subTest(border=color):
                sheet = command_palette_stylesheet(palette, 1.6)
                badge_rule = sheet.rsplit("QLabel#commandPaletteDestinationBadge {", 1)[1].split("}", 1)[0]
                self.assertIn(f"border: 1px solid {color}", badge_rule)
                self.assertIn("border-radius: 6px", badge_rule)

    def test_shared_group_heading_paints_complete_glyphs_within_existing_rows(self):
        panel = self._panel()
        headings = ("页面 / 功能", "按钮 / 操作", "账号", "任务", "日志名称", "后续分组")
        for width, scale, row_height in ((1600, 1.0, 31), (2080, 1.3, 34), (2560, 1.6, 36)):
            self.host.resize(width, 1400)
            self._settle()
            self.assertAlmostEqual(panel.result_delegate.presentation_scale, scale)
            for palette in (LIGHT_THEME, DARK_THEME):
                panel.apply_palette(palette)
                panel.results.clear()
                for title in headings:
                    panel._add_section(title, (SearchMatch("page", "SYNTHETIC", "", title),))
                self._settle()
                colors = search_palette_colors(palette)
                for row in range(0, panel.results.count(), 2):
                    with self.subTest(width=width, color=colors.text_muted, group=headings[row // 2]):
                        index = panel.results.model().index(row, 0)
                        option = QStyleOptionViewItem()
                        option.font = panel.results.font()
                        option.widget = panel.results
                        option.rect = QRect(0, 0, 400, row_height)
                        self.assertEqual(panel.result_delegate.sizeHint(option, index).height(), row_height)
                        actual = QImage(400, row_height, QImage.Format.Format_ARGB32)
                        actual.fill(QColor(colors.surface))
                        painter = QPainter(actual)
                        panel.result_delegate.paint(painter, option, index)
                        painter.end()
                        complete = QImage(400, row_height, QImage.Format.Format_ARGB32)
                        complete.fill(QColor(colors.surface))
                        painter = QPainter(complete)
                        background = QStyleOptionViewItem(option)
                        panel.result_delegate.initStyleOption(background, index)
                        background.text = ""
                        background.icon = QIcon()
                        panel.results.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,
                                                          background, painter, panel.results)
                        painter.translate(panel.result_delegate._px(12), panel.result_delegate._px(8))
                        doc = panel.result_delegate._plain_document(option, index, option.rect.width())
                        doc.drawContents(painter)
                        painter.end()
                        # Qt's clipped/unclipped alpha paths can round a dark RGB channel by one.
                        missing = []
                        for y in range(row_height):
                            for x in range(400):
                                rendered = actual.pixelColor(x, y).getRgb()
                                reference = complete.pixelColor(x, y).getRgb()
                                if any(abs(a - b) > 1 for a, b in zip(rendered, reference)):
                                    missing.append((x, y))
                        self.assertEqual(missing, [], "actual delegate must paint the complete reference glyphs")

    def test_group_heading_clips_to_the_row_and_preserves_left_overhang(self):
        panel = self._panel()
        panel.apply_palette(DARK_THEME)
        panel.results.clear()
        panel._add_section("页面 / 功能", (SearchMatch("page", "SYNTHETIC", "", "page"),))
        self._settle()
        delegate = panel.result_delegate
        index = panel.results.model().index(0, 0)
        option = QStyleOptionViewItem()
        option.font = panel.results.font()
        option.widget = panel.results
        option.rect = QRect(6, 4, 400, 36)
        document = delegate._plain_document(option, index, option.rect.width())
        cursor = QTextCursor(document)
        block_format = cursor.blockFormat()
        block_format.setTextIndent(-24)
        cursor.setBlockFormat(block_format)

        expected = QImage(412, 44, QImage.Format.Format_ARGB32)
        expected.fill(QColor(search_palette_colors(DARK_THEME).surface))
        background = QStyleOptionViewItem(option)
        delegate.initStyleOption(background, index)
        background.text = ""
        background.icon = QIcon()
        painter = QPainter(expected)
        panel.results.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,
                                          background, painter, panel.results)
        painter.end()
        leading = QRect(option.rect.x(), option.rect.y(), delegate._px(12), option.rect.height())
        empty_padding = expected.copy(leading)
        painter = QPainter(expected)
        painter.setClipRect(option.rect)
        painter.translate(option.rect.x() + delegate._px(12), option.rect.y() + delegate._px(8))
        document.drawContents(painter)
        painter.end()
        self.assertNotEqual(expected.copy(leading), empty_padding)

        actual = QImage(412, 44, QImage.Format.Format_ARGB32)
        actual.fill(QColor(search_palette_colors(DARK_THEME).surface))
        painter = QPainter(actual)
        with patch.object(delegate, "_plain_document", return_value=document):
            delegate.paint(painter, option, index)
        painter.end()
        self.assertEqual(actual, expected)

    def test_parent_move_and_resize_follow_without_rebuilding_or_query_changes(self):
        panel = self._panel(query="group")
        entries = [panel.results.item(i).text() for i in range(panel.results.count())]
        with patch.object(panel._search_index, "rebuild", side_effect=AssertionError("resize must not scan")):
            self.host.resize(960, 720)
            self.host.move(97, 113)
            self._settle()
            self._assert_anchor(panel)
            self.assertEqual(panel.search.text(), "group")
            self.assertEqual(entries, [panel.results.item(i).text() for i in range(panel.results.count())])

    def test_light_dark_layers_and_shadow_restore_without_changing_results(self):
        panel = self._panel(query="group")
        count = panel.results.count()
        for palette, alpha in ((LIGHT_THEME, 107), (DARK_THEME, 168)):
            panel.apply_palette(palette)
            self._settle()
            self._assert_anchor(panel)
            self.assertEqual(panel._scrim_color.alpha(), alpha)
            self.assertIsInstance(panel.surface.graphicsEffect(), QGraphicsDropShadowEffect)
            self.assertGreater(panel._shadow.blurRadius(), 0)
            self.assertEqual(panel.result_delegate.palette, palette)
            self.assertEqual(panel.results.count(), count)
            self.assertIn("border-radius: 14px", panel.styleSheet())
            self.assertIn(search_palette_colors(palette).surface, panel.styleSheet())

    def test_scrim_click_closes_without_activating_host_or_result(self):
        host_button = QPushButton("host action", self.host)
        host_button.setGeometry(0, 0, 36, 36)
        host_button.show()
        host_activated = []
        host_button.clicked.connect(lambda: host_activated.append(True))
        panel = self._panel()
        activated = []
        panel.entry_activated.connect(activated.append)
        QTest.mouseClick(panel, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
        self.assertFalse(panel.isVisible())
        self.assertEqual(activated, [])
        self.assertEqual(host_activated, [])

    def test_host_window_controls_remain_available_with_child_overlay(self):
        panel = self._panel(query="group")
        self.assertTrue(self.host.isEnabled())
        self.host.showMaximized()
        self._settle()
        self.assertTrue(panel.isVisible())
        self._assert_anchor(panel)
        self.host.showNormal()
        self._settle()
        self.assertTrue(panel.isVisible())
        self._assert_anchor(panel)
        self.host.showMinimized()
        self._settle()
        self.assertFalse(panel.isVisible())
        self.assertFalse(panel._application_filter_installed)

    def test_reject_stops_timers_and_new_card_has_no_stale_scrim(self):
        panel = self._panel()
        panel.search.setText("group")
        self.assertTrue(panel._filter_timer.isActive())
        panel.reject()
        self.assertFalse(panel.isVisible())
        self.assertFalse(panel._filter_timer.isActive())
        self.assertFalse(panel._layout_timer.isActive())
        self.assertFalse(panel._application_filter_installed)
        reopened = self._panel()
        self._assert_anchor(reopened)
        self.assertEqual(reopened.results.count(), 0)
        self.assertLess(reopened.surface.height(), 500)
        self.assertFalse(panel.isVisible())

    def test_parent_close_dismisses_canvas_and_stops_pending_filter(self):
        panel = self._panel()
        panel.search.setText("group")
        self.host.close()
        self._settle()
        self.assertFalse(panel.isVisible())
        self.assertFalse(panel._application_filter_installed)
        self.assertFalse(panel._filter_timer.isActive())

    def test_many_results_scroll_inside_parent_height_cap(self):
        for i in range(70):
            (self.paths.manager_logs / f"DouKManager_2026-09-30_12-00-{i:02d}.log").write_text("SYNTHETIC", encoding="utf-8")
        panel = self._panel(query="管理器日志")
        self._assert_anchor(panel)
        self.assertEqual(panel._body.height(), 600)
        self.assertEqual(len([panel.results.item(i) for i in range(panel.results.count())
                              if panel.results.item(i).data(Qt.ItemDataRole.UserRole)]), 50)
        self.assertGreater(panel.results.verticalScrollBar().maximum(), 0)
        panel.results.scrollToBottom()
        self._settle()
        self.assertTrue(panel.results.visualItemRect(panel.results.item(panel.results.count() - 1)).intersects(panel.results.viewport().rect()))

    def test_compact_long_names_and_restore_warning_remain_reachable(self):
        self.host.resize(660, 520)
        # Stress the wrapped document beyond the viewport even with the
        # v13 wide typography (a short row need not scroll).
        entry = SearchMatch("button", "很长的安全按钮名称" * 32,
                            "Long English caption " * 32, "safe-target")
        panel = self._panel(query="名称", settings=FakeSettings({KEY: "invalid"}), buttons=(entry,))
        for palette in (LIGHT_THEME, DARK_THEME):
            panel.apply_palette(palette)
            self._settle()
            self._assert_anchor(panel)
            self.assertTrue(panel.preference_warning.isVisible())
            self.assertIn("上次选择无法恢复", panel.preference_warning.text())
            self.assertTrue(panel.surface.rect().contains(panel._footer.geometry()))
            for label in (panel.preference_help, panel.preference_warning, panel._footer_hint):
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            self.assertGreater(panel.results.sizeHintForRow(1), 60)
            self.assertGreater(panel.results.verticalScrollBar().maximum(), 0)

    def test_save_failure_warning_keeps_active_query_and_session_destination(self):
        self.host.resize(1080, 780)
        panel = self._panel(query="group", settings=FakeSettings({KEY: True}, fail_save=True))
        entries = [panel.results.item(i).text() for i in range(panel.results.count())]
        panel.log_destination.setChecked(False)
        self._settle()
        self._assert_anchor(panel)
        self.assertIn("本次选择未能保存", panel.preference_warning.text())
        self.assertTrue(panel.preference_warning.isVisible())
        self.assertEqual(panel._destination_badge.text(), "日志：原入口")
        self.assertEqual(entries, [panel.results.item(i).text() for i in range(panel.results.count())])

    def test_tab_navigation_never_activates_results_or_changes_preference(self):
        panel = self._panel(query="group")
        activated = []
        panel.entry_activated.connect(activated.append)
        checked = panel.log_destination.isChecked()
        for _ in range(6):
            QTest.keyClick(panel.search, Qt.Key.Key_Tab)
        self.assertEqual(activated, [])
        self.assertEqual(panel.log_destination.isChecked(), checked)
        self.assertTrue(panel.isVisible())

    def test_wrapped_chrome_uses_actual_width_not_large_unconstrained_hint(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QSize
        layout = SimpleNamespace(activate=lambda: None, hasHeightForWidth=lambda: True,
                                 heightForWidth=lambda width: 22, minimumSize=lambda: QSize(100, 10),
                                 sizeHint=lambda: QSize(300, 90))
        widget = SimpleNamespace(layout=lambda: layout)
        self.assertEqual(CommandPalette._block_height(widget, 780), 22)

    def test_scrollbar_is_locally_themed_and_wide_footer_stays_compact(self):
        panel = self._panel(query="group")
        for palette in (LIGHT_THEME, DARK_THEME):
            panel.apply_palette(palette)
            self._settle()
            self.assertIn("QListWidget#commandPaletteResults QScrollBar::handle:vertical", panel.styleSheet())
            self.assertIn(search_palette_colors(palette).border_strong, panel.styleSheet())
            self.assertLessEqual(panel._footer.height(), round(45 * 1.6))
            self.assertLessEqual(panel._header.height(), round(58 * 1.6))


if __name__ == "__main__":
    unittest.main()
