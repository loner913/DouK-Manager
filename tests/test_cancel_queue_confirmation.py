from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMainWindow, QMessageBox, QPushButton

from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.cancel_queue_confirm import CancelQueueConfirmDialog, CancelQueuePreview
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class _QueueWindow(QMainWindow):
    _confirm_cancel_all_downloads = MainWindow._confirm_cancel_all_downloads
    _cancel_all_downloads = MainWindow._cancel_all_downloads

    def __init__(self):
        super().__init__()
        self.resize(1100, 850)
        self._modern_theme = ThemeManager(parent=self)
        self.queue_active = True
        self.queue_cancel_requested = False
        self.queue_pending = [Path(f'synthetic-template-{n}.json') for n in (2, 3, 4)]
        self.queue_current = NS(task_template='synthetic-template-1.json', running=True, result_review_waiting=False)
        self.queue_paused = True
        self.queue_pause_button = QPushButton('恢复队列', self)
        self.queue_shutdown = QCheckBox(self)
        self.queue_shutdown.setChecked(True)
        self.queue_output = object()
        self.controller = NS(cancel_current_download=Mock(return_value=Path('synthetic-cancel.log')))
        self._run = lambda action, output: action()
        self._append_info = Mock()
        self._finish_cancelled_queue = Mock()


class CancelQueueConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _QueueWindow()
        try: yield owner
        finally:
            owner.hide()
            owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, *, preview=None, width=None, height=None):
        with self.window() as owner:
            if width is not None: owner.resize(width, height)
            state = [preview or CancelQueuePreview(3, 'synthetic-template-1.json', True)]
            dialog = CancelQueueConfirmDialog(owner, lambda: state[0])
            dialog.show()
            self.app.processEvents()
            try: yield dialog, owner, state
            finally:
                dialog.hide()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_preview_displays_pending_count_and_exact_template(self):
        with self.dialog() as (dialog, _, _state):
            self.assertIn('3 个尚未开始的模板', dialog.outcome.text())
            self.assertEqual(dialog.current_template.text(), '当前模板：synthetic-template-1.json')
            self.assertTrue(dialog.cancel_button.isEnabled())

    def test_no_current_template_is_explicit_and_pending_zero_is_not_omitted(self):
        with self.dialog(preview=CancelQueuePreview(0, '', True)) as (dialog, _, _state):
            self.assertIn('0 个', dialog.outcome.text())
            self.assertEqual(dialog.current_template.text(), '当前模板：无')

    def test_default_enter_escape_close_and_direct_accept_never_request_cancel(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no'):
            with self.subTest(action=action), self.dialog() as (dialog, _, _state):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.cancel_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                else: dialog.no_button.click()
                self.assertFalse(dialog.cancel_requested)

    def test_explicit_cancel_only_sets_a_confirmation_result(self):
        with self.dialog() as (dialog, owner, _state):
            pending = owner.queue_pending.copy()
            dialog.cancel_button.click()
            self.assertTrue(dialog.cancel_requested)
            self.assertEqual(owner.queue_pending, pending)
            owner.controller.cancel_current_download.assert_not_called()

    def test_timer_refreshes_live_fields_without_modifying_the_queue(self):
        with self.dialog() as (dialog, owner, state):
            pending = owner.queue_pending.copy()
            state[0] = CancelQueuePreview(2, 'synthetic-template-2.json', True)
            QTest.qWait(300)
            self.assertIn('2 个尚未开始的模板', dialog.outcome.text())
            self.assertEqual(dialog.current_template.text(), '当前模板：synthetic-template-2.json')
            self.assertEqual(owner.queue_pending, pending)
            owner.controller.cancel_current_download.assert_not_called()

    def test_click_rechecks_changed_count_and_requires_review_in_same_dialog(self):
        with self.dialog() as (dialog, _, state):
            state[0] = CancelQueuePreview(1, 'synthetic-template-3.json', True)
            dialog.cancel_button.click()
            self.assertFalse(dialog.cancel_requested)
            self.assertTrue(dialog.isVisible())
            self.assertIn('1 个尚未开始的模板', dialog.outcome.text())
            self.assertIn('队列状态已变化', dialog.notice.text())
            dialog.cancel_button.click()
            self.assertTrue(dialog.cancel_requested)

    def test_click_rechecks_template_even_if_count_has_not_changed(self):
        with self.dialog() as (dialog, _, state):
            state[0] = CancelQueuePreview(3, 'different-current-template.json', True)
            dialog.cancel_button.click()
            self.assertFalse(dialog.cancel_requested)
            self.assertIn('different-current-template.json', dialog.current_template.text())

    def test_queue_end_or_existing_cancellation_disables_the_action(self):
        with self.dialog() as (dialog, _, state):
            state[0] = CancelQueuePreview(0, '', False)
            dialog._request_cancel()
            self.assertFalse(dialog.cancel_requested)
            self.assertFalse(dialog.cancel_button.isEnabled())
            self.assertIn('无需再次取消', dialog.notice.text())

    def test_timer_stops_when_dialog_closes(self):
        with self.dialog() as (dialog, _, _state):
            self.assertTrue(dialog._timer.isActive())
            dialog.reject()
            self.assertFalse(dialog._timer.isActive())
            self.assertTrue(dialog._shade.isHidden())

    def test_theme_switch_preserves_preview_and_approval_state(self):
        with self.dialog() as (dialog, owner, _state):
            before = dialog.current_template.text()
            owner._modern_theme.set_mode(ThemeMode.DARK)
            self.app.processEvents()
            self.assertIn('#FF7182', dialog.styleSheet())
            self.assertEqual(dialog.current_template.text(), before)
            self.assertFalse(dialog.cancel_requested)

    def test_long_template_and_small_owner_keep_buttons_reachable(self):
        value = CancelQueuePreview(1000, 'synthetic-' + 'very-long-template-' * 70 + '.json', True)
        with self.dialog(preview=value, width=720, height=600) as (dialog, _, _state):
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(dialog.current_template.text(), '当前模板：' + value.current_template)
            dialog.scroll.verticalScrollBar().setValue(dialog.scroll.verticalScrollBar().maximum())
            self.app.processEvents()
            for button in (dialog.no_button, dialog.cancel_button):
                self.assertEqual(button.height(), 40)
                self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog, QPoint()))))

    def _confirm_action(self, owner, action):
        observed = []
        def execute(dialog):
            observed.append((dialog._preview.pending_count, dialog._preview.current_template))
            if action == 'yes': dialog.cancel_button.click()
            else: dialog.no_button.click()
        with patch.object(CancelQueueConfirmDialog, 'exec', execute): owner._cancel_all_downloads()
        return observed

    def test_no_answer_preserves_every_queue_field_and_never_calls_controller(self):
        with self.window() as owner:
            pending, current = owner.queue_pending.copy(), owner.queue_current
            self.assertEqual(self._confirm_action(owner, 'no'), [(3, 'synthetic-template-1.json')])
            self.assertEqual(owner.queue_pending, pending)
            self.assertIs(owner.queue_current, current)
            self.assertTrue(owner.queue_paused and owner.queue_shutdown.isChecked())
            self.assertFalse(owner.queue_cancel_requested)
            owner.controller.cancel_current_download.assert_not_called()

    def test_yes_preserves_original_clear_queue_shutdown_and_controller_tail(self):
        with self.window() as owner:
            current = owner.queue_current
            self.assertEqual(self._confirm_action(owner, 'yes'), [(3, 'synthetic-template-1.json')])
            owner.controller.cancel_current_download.assert_called_once_with(current)
            self.assertEqual(owner.queue_pending, [])
            self.assertTrue(owner.queue_cancel_requested)
            self.assertFalse(owner.queue_paused or owner.queue_shutdown.isChecked())
            self.assertEqual(owner.queue_pause_button.text(), '暂停队列')

    def test_active_queue_without_current_run_uses_original_finish_path(self):
        with self.window() as owner:
            owner.queue_current = None
            self.assertEqual(self._confirm_action(owner, 'yes'), [(3, '无')])
            owner._finish_cancelled_queue.assert_called_once_with(None)
            owner.controller.cancel_current_download.assert_not_called()

    def test_no_active_queue_keeps_original_information_message(self):
        with self.window() as owner:
            owner.queue_active = False
            with patch.object(QMessageBox, 'information', return_value=QMessageBox.StandardButton.Ok) as info, \
                 patch.object(CancelQueueConfirmDialog, 'exec') as execute:
                owner._cancel_all_downloads()
            info.assert_called_once()
            execute.assert_not_called()
            owner.controller.cancel_current_download.assert_not_called()

    def test_failed_cancel_result_keeps_original_no_success_reporting(self):
        with self.window() as owner:
            owner.controller.cancel_current_download.return_value = None
            self._confirm_action(owner, 'yes')
            owner._append_info.assert_not_called()
            self.assertEqual(owner.queue_pending, [])

    def test_header_reserves_icon_width_without_overlapping_title(self):
        with self.dialog() as (dialog, _owner, _state):
            mark = dialog.findChild(QLabel, 'cancelQueueMark')
            title = dialog.findChild(QLabel, 'cancelQueueTitle')
            self.assertFalse(mark.geometry().intersects(title.geometry()))
            self.assertGreaterEqual(title.x() - (mark.x() + mark.width()), 8)
            self.assertEqual((dialog.width(), dialog.height()), (680, 360))
