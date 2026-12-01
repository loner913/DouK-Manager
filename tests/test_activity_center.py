from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from douk_manager.activity_reasons import Conflict
from douk_manager.activity_state import ActivitySnapshot, HistoryRecord, ProgressSnapshot, TaskEntry
from douk_manager.background import TaskSpec, TaskState
import douk_manager.gui as gui
from douk_manager.operation import OperationContext, OperationProgress
from douk_manager.startup import StartupState
from douk_manager.ui.theme.tokens import DARK_THEME, LIGHT_THEME
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as fixture
import test_startup_gui as startup_fixture
import test_activity_state as model_fixture


def task(task_id='synthetic-task', state='RUNNING', progress=None, can_cancel=True):
    return TaskEntry(task_id, 7, 'synthetic', '分析本次合成日志', state, ('task_logs', 'settings'),
                     datetime.now(timezone.utc) - timedelta(seconds=134), progress, can_cancel)


class ActivityCenterTests(unittest.TestCase):
    _window = fixture.ModernUiShellTests._window
    _dispose_window = fixture.ModernUiShellTests._dispose_window
    _run_until = startup_fixture.StartupGuiTests._run_until

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory() as directory:
            window = self._window(Path(directory))
            window._modern_status_timer.stop()
            window.poll_timer.stop()
            try:
                yield window
            finally:
                # Only manually inserted records without threads are removed here.
                for key, record in tuple(window.coordinator._records.items()):
                    if record.thread is None:
                        window.coordinator._records.pop(key)
                self.assertFalse(window.coordinator.has_active_tasks(), 'test must settle real QThreads before disposal')
                window._background_bindings.clear()
                self._dispose_window(window)

    def render(self, window, tasks=(), conflicts=(), recent=(), cancellable=frozenset(), targets=frozenset()):
        center = window.activity_center
        center.set_snapshot(ActivitySnapshot(tuple(tasks), tuple(recent), False), tuple(conflicts), cancellable, targets)
        center.open()
        self.app.processEvents()
        self._run_until(lambda: not center.is_animating)
        return center

    def all_text(self, center):
        return '\n'.join(label.text() for label in center.findChildren(QLabel))

    def insert_record(self, window, *, dynamic=True):
        context = OperationContext() if dynamic else None
        record = model_fixture.record(state=TaskState.RUNNING, operation_context=context)
        record.spec = TaskSpec('synthetic', '合成检查', dynamic_cancellation=dynamic)
        window.coordinator._records[record.task_id] = record
        window._background_bindings[record.task_id] = SimpleNamespace(
            spec=record.spec, generation=record.generation, generation_key='synthetic')
        return record

    def test_drawer_is_hidden_initially_and_empty_sections_are_truthful(self):
        with self.window() as window:
            self.assertTrue(window.activity_center.isHidden())
            center = self.render(window)
            text = self.all_text(center)
            self.assertIn('没有进行中的后台任务', text)
            self.assertIn('本次会话还没有', text)
            self.assertEqual(center.summary.text(), '0 项进行中')
            self.assertNotIn('排队中', text)

    def test_overlay_keeps_original_page_geometry_at_wide_and_minimum_widths(self):
        with self.window() as window:
            for width in (2560, 1080):
                window.resize(width, 960)
                self.app.processEvents()
                before = window.tabs.geometry()
                center = self.render(window)
                self.assertEqual(center.panel.width(), 430)
                self.assertEqual(window.tabs.geometry(), before)
                self.assertEqual(center.geometry(), center.parentWidget().rect())
                self.assertFalse(center.isWindow())
                self.assertLessEqual(window.modern_sidebar.activity_button.geometry().bottom(), window.modern_sidebar.height())
                center.dismiss()
                self.assertEqual(window.tabs.geometry(), before)

    def test_sidebar_entry_preserves_twelve_stable_page_routes_and_badge_cache(self):
        with self.window() as window:
            sidebar = window.modern_sidebar
            routes = tuple(item.route for item in sidebar.items)
            self.assertEqual(len(routes), 12)
            with patch.object(sidebar.activity_button, 'set_badge', wraps=sidebar.activity_button.set_badge) as badge:
                sidebar.set_activity_count(2)
                sidebar.set_activity_count(2)
                badge.assert_called_once_with(2, 'activity')
            sidebar.activity_button.click()
            self.assertFalse(window.activity_center.isHidden())
            self.assertEqual(tuple(item.route for item in sidebar.items), routes)
            self.assertIn('2 项进行中', sidebar.activity_button.toolTip())

    def test_running_cancelling_history_and_transient_queued_are_separate(self):
        with self.window() as window:
            now = datetime.now(timezone.utc)
            history = HistoryRecord('old', 1, 'scan', '合成扫描', 'SUCCEEDED', now, now)
            center = self.render(window, (task(), task('second', 'CANCELLING'), task('transient', 'QUEUED')),
                                 recent=(history,))
            self.assertEqual(center.summary.text(), '2 项进行中')
            self.assertIn('正在取消', self.all_text(center))
            self.assertIn('目标数量：未知', self.all_text(center))
            self.assertNotIn(('tasks', 'transient', 7), center._cards)
            self.assertEqual(len(center._cards), 3)

    def test_progress_requires_real_valid_counts_and_never_invents_a_percentage(self):
        with self.window() as window:
            center = self.render(window, (task(progress=ProgressSnapshot('scan', '读取中', 2, 5, False)),))
            card = center._cards[('tasks', 'synthetic-task', 7)]
            self.assertEqual((card.bar.value(), card.bar.maximum()), (2, 5))
            for progress in (None, ProgressSnapshot('scan', '等待回执', None, None, False),
                             ProgressSnapshot('scan', '暂无总数', 0, 0, False),
                             ProgressSnapshot('scan', '数据待确认', 8, 5, False)):
                center.set_snapshot(ActivitySnapshot((task(progress=progress),), (), False), (), frozenset(), frozenset())
                self.assertTrue(card.bar.isHidden())
                self.assertNotIn('%', card.progress.text())

    def test_unchanged_snapshot_skips_updates_and_progress_preserves_card_identity(self):
        with self.window() as window:
            entry = task(progress=ProgressSnapshot('scan', '读取中', 1, 5, False))
            center = self.render(window, (entry,))
            card = center._cards[('tasks', entry.task_id, entry.generation)]
            snapshot = ActivitySnapshot((entry,), (), False)
            with patch.object(card.bar, 'setValue', wraps=card.bar.setValue) as update:
                self.assertFalse(center.set_snapshot(snapshot, (), frozenset(), frozenset()))
                update.assert_not_called()
            changed = replace(entry, progress=replace(entry.progress, current=2))
            center.set_snapshot(ActivitySnapshot((changed,), (), False), (), frozenset(), frozenset())
            self.assertIs(center._cards[('tasks', entry.task_id, entry.generation)], card)
            self.assertEqual(card.bar.value(), 2)

    def test_elapsed_is_real_duration_without_an_eta(self):
        with self.window() as window:
            entry = task()
            center = self.render(window, (entry,))
            center.update_elapsed(entry.started_at + timedelta(seconds=134))
            self.assertEqual(center._task_times[entry.task_id][1].text(), '02:14')
            self.assertNotIn('预计', self.all_text(center))

    def test_escape_and_tab_stay_in_drawer_and_closing_does_not_cancel_work(self):
        with self.window() as window:
            center = self.render(window, (task(),), cancellable=frozenset({'synthetic-task'}))
            center.close_button.setFocus()
            QTest.keyClick(center.close_button, Qt.Key.Key_Tab)
            self.assertTrue(center.isAncestorOf(self.app.focusWidget()))
            with patch.object(window.coordinator, 'request_cancel') as cancel:
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Escape)
                self._run_until(lambda: not center.is_animating)
                self.assertTrue(center.isHidden())
                cancel.assert_not_called()

    def test_unknown_resources_and_long_names_fit_without_horizontal_scrolling(self):
        with self.window() as window:
            window.resize(1080, 960)
            entry = replace(task(), title='很长的合成任务名称' * 25, resource_keys=('unmapped_internal_key',))
            conflict = Conflict('blocked', '很长的操作名' * 15, '合成资源占用说明' * 20, '请手动返回原入口。')
            center = self.render(window, (entry,), (conflict,))
            self.assertNotIn('unmapped_internal_key', self.all_text(center))
            self.assertIn('其他受保护资源', self.all_text(center))
            self.assertEqual(center.scroll.horizontalScrollBar().maximum(), 0)
            self.assertLessEqual(center.scroll.widget().width(), center.scroll.viewport().width())

    def test_multiple_blockers_offer_inspection_instead_of_ambiguous_cancel_buttons(self):
        with self.window() as window:
            tasks = tuple(task(str(i)) for i in range(8))
            conflict = Conflict('blocked', '合成操作', '多个任务占用资源。', '请查看占用任务。', tuple(str(i) for i in range(8)))
            center = self.render(window, tasks, (conflict,), cancellable=frozenset(str(i) for i in range(8)))
            card = center._cards[('conflicts', 'gate', 'blocked')]
            self.assertEqual([button.text() for button in card.action_buttons], ['查看占用任务'])

    def test_closed_drawer_only_updates_task_badge_and_does_not_query_button_reasons(self):
        with self.window() as window:
            with patch.object(window, 'activity_conflicts_snapshot') as reasons, \
                    patch.object(window.coordinator, 'activity_snapshot', return_value=ActivitySnapshot((task(), task('q', 'QUEUED')), (), False)):
                window._sync_activity_center()
                reasons.assert_not_called()
                self.assertEqual(window.modern_sidebar._activity_count, 1)

    def test_current_page_reasons_filter_other_pages_but_keep_actual_refusals(self):
        with self.window() as window:
            target = window.watchlist_preview_button
            action_id = window._activity_action_id(target)
            gate = Conflict(action_id, '预览加入正式', '合成原因', '请先选择记录。')
            refusal = replace(gate, action_id='refusal', source='rejection')
            window._activity_rejection_targets = {'refusal': __import__('weakref').ref(target)}
            with patch.object(window, 'activity_conflicts_snapshot', return_value=(gate, refusal)):
                rows, ids = window._activity_view()
                self.assertEqual(rows, (refusal,))
                self.assertIn('refusal', ids)

    def test_return_to_original_entry_never_clicks_or_enables_it(self):
        with self.window() as window:
            target = window.watchlist_preview_button
            action_id = window._activity_action_id(target)
            target.setEnabled(False)
            with patch.object(target, 'click') as click, patch.object(window, '_point_to_widget') as locate:
                window._locate_activity_action(action_id)
                locate.assert_called_once_with(target)
                click.assert_not_called()
                self.assertFalse(target.isEnabled())

    def test_static_cancellation_and_stale_generation_do_not_reach_original_cancel(self):
        with self.window() as window:
            record = self.insert_record(window, dynamic=False)
            with patch.object(window, '_cancel_background') as cancel:
                window._cancel_activity_task(record.task_id, record.generation)
                cancel.assert_not_called()
            record.spec = replace(record.spec, dynamic_cancellation=True)
            window._background_bindings[record.task_id].spec = record.spec
            with patch.object(window, '_cancel_background') as cancel:
                window._cancel_activity_task(record.task_id, record.generation + 1)
                cancel.assert_not_called()

    def test_critical_phase_wins_between_snapshot_and_original_cancel_arbitration(self):
        with self.window() as window:
            record = self.insert_record(window)
            context = record.operation_context
            def race(task_id):
                context.enter_critical_phase()
                return window.coordinator.request_cancel(task_id)
            with patch.object(window, '_cancel_background', side_effect=race) as cancel:
                window._cancel_activity_task(record.task_id, record.generation)
                cancel.assert_called_once_with(record.task_id)
            self.assertFalse(record.token.is_cancelled())
            self.assertEqual(record.state, TaskState.RUNNING)
            self.assertIn('不能取消', window.statusBar().currentMessage())

    def test_real_qthread_progress_cancel_terminal_and_history_use_original_pipeline(self):
        with self.window() as window:
            release = threading.Event()
            def action(context):
                context.report_progress(OperationProgress('scan', '合成进度', 1, 2))
                while not release.wait(.01):
                    context.raise_if_cancelled()
                context.raise_if_cancelled()
                return None
            spec = TaskSpec('activity_test', '合成可取消任务', dynamic_cancellation=True)
            task_id = window._submit_background(spec, action)
            try:
                self._run_until(lambda: any(t.task_id == task_id and t.progress is not None for t in window.coordinator.activity_snapshot().tasks))
                window._toggle_activity_center()
                generation = window._background_bindings[task_id].generation
                card = window.activity_center._cards[('tasks', task_id, generation)]
                self.assertTrue(card.cancel.isEnabled())
                card.cancel.click()
                self._run_until(lambda: not window.coordinator.has_active_tasks())
                self.assertEqual(window.coordinator.activity_snapshot().recent[0].result, 'CANCELLED')
            finally:
                release.set()
                self._run_until(lambda: not window.coordinator.has_active_tasks())

    def test_log_statistics_distinguishes_no_result_running_engine_and_startup(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            window.controller._last_engine_running = False
            window._latest_log_stats_run = None
            window._update_log_stats_current_availability()
            reason = window._activity_gate_reasons[window.log_stats_current_button]
            self.assertIn('尚无可分析', reason.reason_text)
            window.controller._last_engine_running = True
            window._update_log_stats_current_availability()
            self.assertIn('引擎仍在运行', window._activity_gate_reasons[window.log_stats_current_button].reason_text)
            window.controller.startup_state = StartupState.SAFETY_CHECKING
            window._update_log_stats_current_availability()
            self.assertIn('尚未完成', window._activity_gate_reasons[window.log_stats_current_button].reason_text)

    def test_rollback_rejection_uses_the_existing_integrity_decision(self):
        with self.window() as window:
            window.controller.startup_state = StartupState.READY
            selected = object()
            decision = SimpleNamespace(gate=gui.RollbackApplyGate.REJECTED, reason='合成备份校验未通过。')
            with patch.object(window, '_selected_engine_rollback_point', return_value=selected), \
                    patch.object(gui, 'rollback_can_apply', return_value=decision) as gate:
                window._update_engine_rollback_buttons()
                gate.assert_called_once_with(selected)
            self.assertFalse(window.engine_rollback_apply_button.isEnabled())
            self.assertEqual(window._activity_gate_reasons[window.engine_rollback_apply_button].reason_text, decision.reason)

    def test_new_drawer_palette_is_scoped_and_does_not_rewrite_main_stylesheet(self):
        with self.window() as window:
            before = window._modern_root.styleSheet()
            for palette in (DARK_THEME, LIGHT_THEME):
                window.activity_center.apply_palette(palette)
                window.modern_sidebar.apply_activity_palette(palette)
                self.assertEqual(window._modern_root.styleSheet(), before)
                self.assertIn(palette.text_primary, window.activity_center.styleSheet())

    def test_refusal_precedes_running_and_dark_warning_text_contrast_is_at_least_4_5(self):
        def luminance(color):
            channels = [value / 255 for value in (color.red(), color.green(), color.blue())]
            linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in channels]
            return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))
        with self.window() as window:
            conflict = Conflict('refused', '合成审计', '原生日志正被占用。', '请等待完成。', source='rejection')
            center = self.render(window, (task(),), (conflict,))
            refusal = center._cards[('conflicts', 'rejection', 'refused')]
            running = center._cards[('tasks', 'synthetic-task', 7)]
            for palette in (DARK_THEME, LIGHT_THEME):
                window._modern_theme.set_mode(ThemeMode.DARK if palette is DARK_THEME else ThemeMode.LIGHT)
                self.app.processEvents()
                self.assertLess(refusal.mapTo(center, QPoint()).y(), running.mapTo(center, QPoint()).y())
                foreground = refusal.detail.palette().color(QPalette.ColorRole.WindowText)
                image = window.grab().toImage()
                point = refusal.mapTo(window, QPoint(refusal.width() // 2, 5))
                scale = image.devicePixelRatio()
                background = image.pixelColor(round(point.x() * scale), round(point.y() * scale))
                self.assertEqual(background.alpha(), 255, 'Contrast requires the composed window background')
                values = sorted((luminance(foreground), luminance(background)))
                self.assertGreaterEqual((values[1] + .05) / (values[0] + .05), 4.5,
                    f'foreground={foreground.name()}, background={background.name()}, mode={window._modern_theme.mode.value}')

    def test_closing_snapshot_disables_drawer_cancel_without_changing_task_data(self):
        with self.window() as window:
            entry = task()
            center = self.render(window, (entry,), cancellable=frozenset({entry.task_id}))
            center.set_snapshot(ActivitySnapshot((entry,), (), True), (), frozenset({entry.task_id}), frozenset())
            self.assertFalse(center._cards[('tasks', entry.task_id, entry.generation)].cancel.isEnabled())
            self.assertTrue(entry.can_cancel)


if __name__ == '__main__':
    unittest.main()
