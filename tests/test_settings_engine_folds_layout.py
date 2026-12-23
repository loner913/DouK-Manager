"""The two settings folds must preserve the existing page and controls."""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTableWidget, QTextEdit

from douk_manager.ui.theme.theme_manager import ThemeMode
from tests.test_overview_local_integration import overview_window, settle


def folds(window):
    return window.modern_feature_pages['settings'].legacy_page._settings_engine_folds


def pump():
    for _ in range(5):
        QApplication.processEvents()


class SettingsEngineFoldsLayoutTests(unittest.TestCase):
    def test_original_controls_remain_single_instances_and_output_is_outside_both_folds(self):
        with overview_window() as window:
            window.navigate_to_page_label('设置')
            page = window.modern_feature_pages['settings'].legacy_page
            update, rollback = folds(window)
            controls = (window.engine_update_zip, window.engine_update_preview_button,
                        window.engine_update_apply_button, window.engine_rollback_table,
                        window.engine_rollback_refresh_button, window.engine_rollback_usage_cancel_button,
                        window.engine_rollback_preview_button, window.engine_rollback_apply_button)
            window.engine_update_zip.setText('Synthetic/更新包.zip')
            window.settings_output.setPlainText('保留原完整输出\n第二行')
            before = [(id(c), c.isEnabled(), c.font().toString()) for c in controls]
            for _ in range(3):
                update.header.click(); rollback.header.click(); pump()
            self.assertTrue(update.header.isChecked() and rollback.header.isChecked())
            self.assertEqual([(id(c), c.isEnabled(), c.font().toString()) for c in controls], before)
            self.assertEqual(window.engine_update_zip.text(), 'Synthetic/更新包.zip')
            self.assertEqual(window.settings_output.toPlainText(), '保留原完整输出\n第二行')
            self.assertEqual(sum(t is window.engine_rollback_table for t in page.findChildren(QTableWidget)), 1)
            self.assertEqual(sum(t is window.settings_output for t in page.findChildren(QTextEdit)), 1)
            for fold in (update, rollback):
                self.assertFalse(fold.isAncestorOf(window.settings_output))
            self.assertTrue(update.isAncestorOf(window.engine_update_zip))
            self.assertTrue(rollback.isAncestorOf(window.engine_rollback_table))

    def test_keyboard_independent_and_simultaneous_folds_remain_reachable_in_both_themes(self):
        with overview_window() as window:
            window.navigate_to_page_label('设置')
            update, rollback = folds(window)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode)
                update.set_expanded(False); rollback.set_expanded(False); pump()
                update.header.setFocus()
                QTest.keyClick(update.header, Qt.Key.Key_Space); pump()
                self.assertTrue(update.body.isVisible())
                self.assertFalse(rollback.body.isVisible())
                QTest.keyClick(rollback.header, Qt.Key.Key_Return); pump()
                self.assertTrue(update.body.isVisible() and rollback.body.isVisible())
                QTest.keyClick(update.header, Qt.Key.Key_Return); pump()
                self.assertFalse(update.body.isVisible())
                self.assertTrue(rollback.body.isVisible())
                self.assertIn('收起', update.header.accessibleDescription())
                self.assertEqual(rollback.header.accessibleName(), '历史引擎回退')

    def test_page_and_theme_switch_keep_folds_but_new_window_returns_to_collapsed(self):
        with overview_window() as window:
            update, rollback = folds(window)
            self.assertFalse(update.header.isChecked() or rollback.header.isChecked())
            update.set_expanded(True)
            window.navigate_to_page_label('账号任务')
            window._modern_theme.set_mode(ThemeMode.DARK)
            window.navigate_to_page_label('设置'); pump()
            self.assertTrue(update.header.isChecked())
            self.assertFalse(rollback.header.isChecked())
            self.assertFalse(any('enginefold' in key.lower() for key in window._window_state_store._settings.allKeys()))
        with overview_window() as second:
            self.assertTrue(all(not f.header.isChecked() for f in folds(second)))

    def test_folded_and_expanded_heights_follow_content_without_disabling_original_scroll(self):
        with overview_window() as window:
            window.navigate_to_page_label('设置')
            update, rollback = folds(window)
            pump()
            before = (update.height(), rollback.height())
            output_policy = (window.settings_output.minimumHeight(), window.settings_output.maximumHeight(), window.settings_output.sizePolicy())
            update.set_expanded(True); rollback.set_expanded(True); pump()
            self.assertGreater(update.height(), before[0])
            self.assertGreater(rollback.height(), before[1])
            self.assertEqual((window.settings_output.minimumHeight(), window.settings_output.maximumHeight(), window.settings_output.sizePolicy()), output_policy)
            self.assertTrue(window.settings_output.isVisible())
            self.assertGreater(window.settings_output.height(), 0)
            self.assertEqual(update.header.height(), 68)
            update.set_expanded(False); rollback.set_expanded(False); pump()
            self.assertEqual((update.height(), rollback.height()), before)

    def test_original_density_font_and_table_rules_survive_theme_resize_and_folding(self):
        with overview_window() as window:
            window.navigate_to_page_label('设置')
            update, rollback = folds(window)
            update.set_expanded(True); rollback.set_expanded(True); pump()
            table = window.engine_rollback_table
            row_height = table.verticalHeader().defaultSectionSize()
            fonts = [c.font().toString() for c in (window.engine_update_zip, table)]
            widths = {}
            modes = [table.horizontalHeader().sectionResizeMode(i) for i in range(7)]
            for width, height in ((2560, 40), (1279, 32), (2560, 40)):
                window.resize(width, 1400); pump()
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode); pump()
                    for c in (window.engine_update_zip, window.engine_update_apply_button,
                              window.engine_rollback_refresh_button, window.engine_rollback_apply_button):
                        self.assertEqual(c.height(), height)
                    self.assertEqual(table.columnCount(), 7)
                    self.assertEqual(table.verticalHeader().defaultSectionSize(), row_height)
                    self.assertEqual([c.font().toString() for c in (window.engine_update_zip, table)], fonts)
                    actual = [table.columnWidth(i) for i in (0, 1, 3, 4)]
                    self.assertEqual(actual, widths.setdefault(width, actual))
                    available = table.viewport().width() if table.viewport().width() >= 960 else 0
                    self.assertEqual(actual, [max(minimum, round(available * factor))
                                               for minimum, factor in ((124, .15), (86, .13), (108, .12), (124, .14))])
                    self.assertEqual(table.horizontalScrollBar().maximum(), 0)
                    self.assertEqual([table.horizontalHeader().sectionResizeMode(i) for i in range(7)], modes)

    def test_applied_theme_uses_b_header_hierarchy_tooltip_and_right_chevron(self):
        from PySide6.QtWidgets import QLabel
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('设置')
            window.resize(2560, 1400); pump()
            self.assertEqual((window.width(), window.height()), (2560, 1400))
            page = window.modern_feature_pages['settings'].legacy_page
            update, rollback = folds(window)
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK, ThemeMode.LIGHT):
                window._modern_theme.set_mode(mode); pump()
                section = [label for label in page.findChildren(QLabel)
                           if label.property('settingsEngineText') == 'section']
                self.assertEqual(len(section), 1)
                self.assertEqual(section[0].font().pixelSize(), 23)
                self.assertTrue(section[0].font().bold())
                for fold, context in ((update, '保留当前正式数据'), (rollback, '仅替换程序文件')):
                    self.assertEqual(fold.title_label.font().pixelSize(), 16)
                    self.assertTrue(fold.title_label.font().bold())
                    self.assertEqual(fold.header.toolTip(), context)
                    self.assertEqual(fold.header.height(), 68)
                    self.assertGreater(fold.arrow.x(), fold.header.width() - 60)
                    self.assertEqual((fold.boundary_glyph.width(), fold.boundary_glyph.height()), (20, 20))
                    fold.set_expanded(True); pump()
                    self.assertTrue(fold.boundary_glyph.isVisible())
                text = '\n'.join(label.text() for label in page.findChildren(QLabel))
                self.assertIn('两个区域可同时展开', section[0].parentWidget().toolTip())
                for required in ('设置    /    已保存的引擎路径', '点击安装仍会重新预检，并弹出原确认框。',
                                 '单击选择回退点；备注仍可双击编辑。', '长哈希与原因保留完整悬浮说明。',
                                 '不取消后台任务'):
                    self.assertIn(required, text)

    def test_original_maintenance_buttons_follow_compact_update_and_split_rollback_rows(self):
        from PySide6.QtCore import QPoint
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('设置')
            window.resize(2560, 1400); pump()
            self.assertEqual((window.width(), window.height()), (2560, 1400))
            update, rollback = folds(window)
            update.set_expanded(True); rollback.set_expanded(True); pump()
            controls = (window.engine_update_preview_button, window.engine_update_apply_button,
                        window.engine_rollback_refresh_button, window.engine_rollback_usage_cancel_button,
                        window.engine_rollback_preview_button, window.engine_rollback_apply_button)
            identities = [id(control) for control in controls]
            def point(widget, parent):return widget.mapTo(parent, QPoint(0, 0))
            for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                window._modern_theme.set_mode(mode); pump()
                preview, install = controls[:2]
                self.assertEqual(point(preview, update.body).y(), point(install, update.body).y())
                self.assertLess(preview.width(), update.body.width() // 4)
                gap = point(install, update.body).x() - point(preview, update.body).x() - preview.width()
                self.assertGreaterEqual(gap, 6); self.assertLessEqual(gap, 16)
                refresh, cancel, check, apply = controls[2:]
                positions = [point(control, rollback.body) for control in controls[2:]]
                self.assertEqual(len({position.y() for position in positions}), 1)
                self.assertLess(positions[0].x(), positions[1].x())
                self.assertGreater(positions[2].x(), rollback.body.width() // 2)
                self.assertLess(positions[2].x(), positions[3].x())
                self.assertLessEqual(rollback.body.width() - positions[3].x() - apply.width(), 24)
                usage = window.engine_rollback_usage_label
                self.assertEqual(point(usage, rollback.body).y() + usage.height() // 2,
                                 positions[0].y() + refresh.height() // 2)
                self.assertEqual([id(control) for control in controls], identities)
                self.assertTrue(all(control.height() == 40 for control in controls))

    def test_rollback_selected_row_badge_and_edge_follow_b_palette(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QColor
        from douk_manager.core.engine_update import RollbackIntegrity
        from tests.test_cross_page_table_width import rollback_point
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('设置')
            window.resize(2560, 1400); pump()
            self.assertEqual((window.width(), window.height()), (2560, 1400))
            _, rollback = folds(window)
            rollback.set_expanded(True)
            window._render_engine_rollback_points(tuple(rollback_point(state) for state in
                (RollbackIntegrity.OK, RollbackIntegrity.NO_MANIFEST, RollbackIntegrity.HASH_MISMATCH)))
            table = window.engine_rollback_table
            original = (table.font().toString(), table.verticalHeader().defaultSectionSize(), table.columnCount())
            for mode, expected in ((ThemeMode.LIGHT, '#EBF3FF'), (ThemeMode.DARK, '#142F50')):
                window._modern_theme.set_mode(mode)
                table.setCurrentCell(0, 0); table.setFocus(); pump()
                image = table.viewport().grab().toImage()
                for column in range(1, table.columnCount()):
                    rect = table.visualItemRect(table.item(0, column))
                    self.assertEqual(image.pixelColor(QPoint(rect.left() + 12, rect.top() + 6)).name().upper(), expected)
                self.assertEqual(table.currentColumn(), 0)
                self.assertTrue(table.hasFocus())
                self.assertEqual(len(table.selectionModel().selectedRows()), 1)
                self.assertTrue(table.verticalHeader().isHidden())
                self.assertFalse(table.showGrid())
                self.assertEqual(table.rowHeight(0), 60)
                self.assertEqual(table.horizontalHeader().height(), 40)
                light = mode is ThemeMode.LIGHT
                self.assertEqual(image.pixelColor(2, 22), QColor("#0B5FD8" if light else "#85BDFF"))
                status = table.visualItemRect(table.item(0, 6))
                self.assertEqual(image.pixelColor(status.x()+34, 23), QColor("#E7F7F0" if light else "#10362E"))
                self.assertEqual((table.font().toString(), table.verticalHeader().defaultSectionSize(), table.columnCount()), original)
                rollback.header.setFocus(); pump()
                self.assertEqual(table.currentRow(), -1)
                self.assertEqual(len(table.selectionModel().selectedRows()), 0)
            table.setCurrentCell(2, 0); window._update_engine_rollback_buttons(); pump()
            self.assertFalse(window.engine_rollback_apply_button.isEnabled())

    def test_rollback_delayed_focus_callback_ignores_destroyed_table_and_keeps_live_clear(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QPushButton, QTableWidgetItem, QVBoxLayout, QWidget
        from shiboken6 import isValid
        from douk_manager.gui import EngineRollbackTable
        app = QApplication.instance() or QApplication([])
        host = QWidget()
        layout = QVBoxLayout(host)
        table = EngineRollbackTable(1, 7, host)
        table.setItem(0, 0, QTableWidgetItem('synthetic point'))
        outside = QPushButton('outside', host)
        layout.addWidget(table); layout.addWidget(outside)
        host.show(); pump()
        table.setCurrentCell(0, 0); table.setFocus(); pump()
        self.assertTrue(table.selectedItems())
        outside.setFocus(); pump()
        self.assertEqual(table.currentRow(), -1)
        self.assertEqual(table.selectedItems(), [])
        table.setCurrentCell(0, 0); table.setFocus(); pump()
        callback = table._clear_selection_if_unfocused
        host.close(); host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(table))
        callback()
        app.processEvents()


    def test_short_maintenance_helpers_fit_one_line_in_wide_and_dense_both_themes(self):
        from PySide6.QtWidgets import QLabel
        messages = ('点击安装仍会重新预检，并弹出原确认框。',
                    '单击选择回退点；备注仍可双击编辑。', '长哈希与原因保留完整悬浮说明。')
        with overview_window(populate=False) as window:
            window.navigate_to_page_label('设置')
            update, rollback = folds(window)
            update.set_expanded(True); rollback.set_expanded(True)
            page = window.modern_feature_pages['settings'].legacy_page
            labels = {label.text(): label for label in page.findChildren(QLabel)
                      if label.text() in messages}
            self.assertEqual(set(labels), set(messages))
            fonts = None
            for width, height in ((2560, 40), (1279, 32), (2560, 40)):
                window.resize(width, 1400); pump()
                self.assertEqual(window.width(), width)
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode); pump()
                    current_fonts = {text: label.font().toString() for text, label in labels.items()}
                    if fonts is None:
                        fonts = current_fonts
                    self.assertEqual(current_fonts, fonts)
                    for text, label in labels.items():
                        self.assertTrue(label.isVisible())
                        self.assertEqual(label.text(), text)
                        self.assertFalse(label.wordWrap())
                        self.assertGreaterEqual(label.contentsRect().width(), label.fontMetrics().horizontalAdvance(text))
                        self.assertEqual(label.font().pixelSize(), 13)
                    for control in (window.engine_update_zip, window.engine_update_preview_button,
                                    window.engine_update_apply_button, window.engine_rollback_refresh_button,
                                    window.engine_rollback_preview_button, window.engine_rollback_apply_button):
                        self.assertEqual(control.height(), height)
