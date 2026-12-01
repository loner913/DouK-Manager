from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMessageBox

from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class _TaskWindow(QMainWindow):
    _confirm_delete_tasks = MainWindow._confirm_delete_tasks
    _delete_selected_tasks = MainWindow._delete_selected_tasks

    def __init__(self):
        super().__init__()
        self.resize(1100, 850)
        self._modern_theme = ThemeManager(parent=self)
        self.paths = (Path('DownloadTask_A1-A50.json'), Path('复核模板_A51-A100.json'))
        self._queue_state_locked = Mock(return_value=False)
        self._selected_task_paths = Mock(side_effect=lambda: list(self.paths))
        self.controller = NS(delete_tasks=Mock(side_effect=lambda paths: paths))
        self.queue_output = object()
        self._run = Mock(side_effect=lambda action, output: action())
        self._append_info = Mock()
        self.refresh_tasks = Mock()


class TaskDeleteConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        owner = _TaskWindow()
        try: yield owner
        finally:
            owner.hide()
            owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, paths=None):
        with self.window() as owner:
            dialog = TaskDeleteConfirmDialog(owner, owner.paths if paths is None else paths)
            dialog.show()
            self.app.processEvents()
            try: yield dialog, owner
            finally:
                dialog.hide()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_count_button_and_complete_names_use_the_same_captured_paths(self):
        with self.dialog() as (dialog, owner):
            self.assertEqual(dialog.paths, owner.paths)
            self.assertEqual(dialog.outcome.text(), '将删除 2 个任务模板')
            self.assertEqual(dialog.delete_button.text(), '删除 2 个模板')
            self.assertEqual(dialog.file_list.toPlainText(), '\n'.join(p.name for p in owner.paths))
            self.assertEqual(dialog.no_button.text(), '取消删除')

    def test_filename_is_plain_text_and_cannot_inject_markup(self):
        name = '模板_&_<b>原名.json'
        with self.dialog((Path(name),)) as (dialog, _):
            self.assertEqual(dialog.file_list.toPlainText(), name)
            self.assertTrue(dialog.file_list.isReadOnly())
            self.assertFalse(dialog.file_list.acceptRichText())

    def test_empty_list_shows_none_and_cannot_confirm(self):
        with self.dialog(()) as (dialog, _):
            self.assertEqual(dialog.file_list.toPlainText(), '无')
            self.assertIn('0 个', dialog.outcome.text())
            self.assertFalse(dialog.delete_button.isEnabled())
            dialog._request_delete()
            self.assertFalse(dialog.delete_requested)

    def test_enter_escape_close_direct_accept_and_no_never_request_delete(self):
        for action in ('enter', 'escape', 'close', 'accept', 'no', 'x'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.no_button.isDefault() and dialog.no_button.hasFocus())
                self.assertFalse(dialog.delete_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                elif action == 'accept': dialog.accept()
                elif action == 'no': dialog.no_button.click()
                else: dialog.findChild(type(dialog.no_button), 'taskDeleteClose').click()
                self.assertFalse(dialog.delete_requested)

    def test_explicit_action_only_confirms_without_touching_template_files(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = tuple(Path(directory) / name for name in ('one.json', 'two.json'))
            for p in paths: p.write_text('{}', encoding='utf-8')
            with self.dialog(paths) as (dialog, owner):
                dialog.delete_button.click()
                self.assertTrue(dialog.delete_requested)
                self.assertTrue(all(p.read_text(encoding='utf-8') == '{}' for p in paths))
                owner.controller.delete_tasks.assert_not_called()

    def test_no_backup_notice_preserved_scope_and_no_typing_gate(self):
        with self.dialog() as (dialog, _):
            self.assertEqual(dialog.notice.text(), '本次不创建备份，删除后无法在此处撤销。')
            labels = '\n'.join(w.text() for w in dialog.findChildren(QLabel))
            for term in ('历史日志', '已排队任务', '账号主档', '当前设置', '数据库'):
                self.assertIn(term, labels)
            self.assertFalse(dialog.findChildren(QLineEdit))
            self.assertNotIn('打开备份目录', labels)
            self.assertTrue(dialog.delete_button.isEnabled())

    def test_long_list_is_complete_scrollable_and_keeps_footer_visible(self):
        paths = tuple(Path(f'合成模板_A{n}-A{n+49}.json') for n in range(1, 301))
        with self.dialog(paths) as (dialog, _):
            self.assertEqual(dialog.file_list.toPlainText().splitlines(), [p.name for p in paths])
            self.assertGreater(dialog.file_list.verticalScrollBar().maximum(), 0)
            dialog.file_list.verticalScrollBar().setValue(dialog.file_list.verticalScrollBar().maximum())
            self.app.processEvents()
            for b in (dialog.no_button, dialog.delete_button):
                self.assertEqual(b.height(), 40)
                self.assertTrue(dialog.rect().contains(b.rect().translated(b.mapTo(dialog, QPoint()))))

    def test_long_filename_wraps_without_horizontal_overflow_or_truncation(self):
        name = '合成_很长模板名_' * 20 + '.json'
        with self.dialog((Path(name),)) as (dialog, _):
            self.assertEqual(dialog.file_list.toPlainText(), name)
            self.assertEqual(dialog.file_list.horizontalScrollBar().maximum(), 0)

    def test_light_dark_variants_update_locally_without_changing_paths(self):
        with self.dialog() as (dialog, owner):
            paths = dialog.paths
            owner._modern_theme.set_mode(ThemeMode.LIGHT)
            self.app.processEvents()
            self.assertIn('#B3261E'.lower(), dialog.styleSheet().lower())
            owner._modern_theme.set_mode(ThemeMode.DARK)
            self.app.processEvents()
            self.assertIn('#FF7182'.lower(), dialog.styleSheet().lower())
            self.assertEqual(dialog.paths, paths)
            self.assertTrue(dialog.no_button.isDefault())

    def test_header_does_not_overlap_and_initial_size_is_bounded(self):
        with self.dialog() as (dialog, _):
            title = dialog.findChild(QLabel, 'taskDeleteTitle')
            self.assertFalse(dialog._mark.geometry().intersects(title.geometry()))
            self.assertGreaterEqual(title.x() - dialog._mark.x() - dialog._mark.width(), 8)
            self.assertEqual((dialog.width(), dialog.height()), (680, 440))

    def test_small_owner_resize_keeps_buttons_and_notice_reachable(self):
        with self.dialog() as (dialog, owner):
            owner.resize(600, 500)
            self.app.processEvents()
            # Offscreen owner must be shown to receive native resize events.
            dialog._fit_to_owner()
            self.app.processEvents()
            for w in (dialog.no_button, dialog.delete_button, dialog.notice):
                self.assertTrue(dialog.rect().contains(w.rect().translated(w.mapTo(dialog, QPoint()))))
            self.assertEqual(dialog.file_list.horizontalScrollBar().maximum(), 0)

    def test_gui_no_preserves_original_paths_and_does_not_run_delete(self):
        with self.window() as owner, patch.object(TaskDeleteConfirmDialog, 'exec', lambda d: d.no_button.click()):
            owner._delete_selected_tasks()
            owner.controller.delete_tasks.assert_not_called()
            owner._run.assert_not_called()
            owner.refresh_tasks.assert_not_called()

    def test_gui_yes_keeps_original_controller_call_and_success_refresh(self):
        with self.window() as owner, patch.object(TaskDeleteConfirmDialog, 'exec', lambda d: d.delete_button.click()):
            paths = owner.paths
            owner._delete_selected_tasks()
            owner.controller.delete_tasks.assert_called_once_with(paths)
            owner._run.assert_called_once()
            owner.refresh_tasks.assert_called_once_with()
            self.assertIn('已删除 2 个任务模板', owner._append_info.call_args.args[1])

    def test_queue_lock_stops_before_selection_or_confirmation(self):
        with self.window() as owner, patch.object(TaskDeleteConfirmDialog, 'exec') as execute:
            owner._queue_state_locked.return_value = True
            owner._delete_selected_tasks()
            owner._selected_task_paths.assert_not_called()
            execute.assert_not_called()
            owner.controller.delete_tasks.assert_not_called()

    def test_empty_selection_keeps_original_information_message(self):
        with self.window() as owner, patch.object(QMessageBox, 'information') as info, \
                patch.object(TaskDeleteConfirmDialog, 'exec') as execute:
            owner.paths = ()
            owner._delete_selected_tasks()
            info.assert_called_once_with(owner, '未勾选模板', '请先勾选要删除的模板。')
            execute.assert_not_called()
            owner.controller.delete_tasks.assert_not_called()

    def test_unsuccessful_result_does_not_claim_success_or_refresh(self):
        with self.window() as owner, patch.object(TaskDeleteConfirmDialog, 'exec', lambda d: d.delete_button.click()):
            owner._run.side_effect = None
            owner._run.return_value = None
            owner._delete_selected_tasks()
            owner._append_info.assert_not_called()
            owner.refresh_tasks.assert_not_called()

    def test_selection_changes_during_modal_do_not_replace_captured_paths(self):
        with self.window() as owner:
            original = owner.paths
            def execute(dialog):
                owner.paths = (Path('later-selection.json'),)
                self.assertEqual(dialog.paths, original)
                dialog.delete_button.click()
            with patch.object(TaskDeleteConfirmDialog, 'exec', execute):
                owner._delete_selected_tasks()
            owner.controller.delete_tasks.assert_called_once_with(original)

    def test_fresh_dialog_never_remembers_prior_confirmation(self):
        with self.window() as owner:
            with patch.object(TaskDeleteConfirmDialog, 'exec', lambda d: d.delete_button.click()):
                self.assertTrue(owner._confirm_delete_tasks(owner.paths))
            with patch.object(TaskDeleteConfirmDialog, 'exec', lambda d: d.accept()):
                self.assertFalse(owner._confirm_delete_tasks(owner.paths))
