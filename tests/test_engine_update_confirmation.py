from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMainWindow

from douk_manager.core.engine_update import EnginePackagePreview
from douk_manager.gui import MainWindow
from douk_manager.startup import StartupState
from douk_manager.ui.dialogs.engine_update_confirm import EngineUpdateConfirmDialog
from douk_manager.ui_state import EngineUpdateDetailsPreference, WindowStateStore


class _ConfirmationParent(QMainWindow):
    _confirm_engine_update = MainWindow._confirm_engine_update

    def __init__(self, root):
        super().__init__()
        self.resize(2560, 1400)
        self._window_state_store = WindowStateStore(QSettings(str(root / 'ui.ini'), QSettings.Format.IniFormat))
        self.controller = SimpleNamespace(
            startup_state=StartupState.READY,
            paths=SimpleNamespace(backups=root / 'Backups', updates=root / 'Updates'),
            preview_engine_update=Mock(),
        )
        self.engine_update_zip = QLineEdit(str(root / 'selected.zip'), self)
        self.engine_update_apply_button = object()
        self.settings_output = object()
        self._submit_coalesced_background = Mock()
        self._submit_engine_update_apply = Mock()


class EngineUpdateConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory() as directory:
            window = _ConfirmationParent(Path(directory))
            try:
                yield window, Path(directory)
            finally:
                window.hide()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()

    def preview(self, root, **changes):
        value = EnginePackagePreview(
            archive=root / '合成更新包.zip', archive_sha256='a' * 64,
            package_prefix='synthetic/package', file_count=19,
            uncompressed_bytes=17 * 1024 * 1024,
            main_exe_bytes=3 * 1024 * 1024, contains_packaged_volume=False,
        )
        return replace(value, **changes)

    def confirm(self, window, preview, action='no'):
        observed = {}
        errors = []
        native_exec = QDialog.exec

        def execute(box):
            self.assertIsInstance(box, EngineUpdateConfirmDialog)
            labels = box.findChildren(QLabel)
            observed.update(text='\n'.join(label.text() for label in labels), object_name=box.objectName(),
                            text_format=Qt.TextFormat.PlainText if all(label.textFormat() == Qt.TextFormat.PlainText for label in labels) else None,
                            parent=box.parentWidget(), default=box.no_button.isDefault(),
                            yes=box.yes_button.text(), no=box.no_button.text())

            def act():
                try:
                    observed['default_has_focus'] = box.no_button.hasFocus()
                    if action == 'yes':
                        box.yes_button.click()
                    elif action == 'no':
                        box.no_button.click()
                    elif action == 'escape':
                        QTest.keyClick(box, Qt.Key.Key_Escape)
                    elif action == 'enter':
                        QTest.keyClick(box, Qt.Key.Key_Return)
                    elif action == 'close':
                        box.close()
                    elif action == 'accept_without_button':
                        box.accept()
                    else:
                        raise AssertionError(action)
                except BaseException as error:
                    errors.append(error)
                    box.reject()

            # Let the dialog receive its window activation before checking focus.
            QTimer.singleShot(20, act)
            return native_exec(box)

        with patch.object(EngineUpdateConfirmDialog, 'exec', execute):
            accepted = window._confirm_engine_update(preview)
        if errors:
            raise errors[0]
        return accepted, observed

    def test_custom_carrier_explicit_buttons_and_default_are_safe(self):
        with self.window() as (window, root):
            accepted, shown = self.confirm(window, self.preview(root))
            self.assertFalse(accepted)
            self.assertIs(shown['parent'], window)
            self.assertEqual(shown['object_name'], 'engineUpdateConfirmation')
            self.assertEqual(shown['yes'], '更新引擎')
            self.assertEqual(shown['no'], '不更新')
            self.assertTrue(shown['default'])
            self.assertTrue(shown['default_has_focus'])

    def test_two_distinct_previews_change_all_displayed_package_fields(self):
        with self.window() as (window, root):
            first = self.preview(root)
            second = self.preview(root, archive=root / '另一合成包.zip', archive_sha256='b' * 64,
                                  package_prefix='other/root', file_count=37,
                                  uncompressed_bytes=44 * 1024 * 1024,
                                  main_exe_bytes=9 * 1024 * 1024, contains_packaged_volume=True)
            _, a = self.confirm(window, first)
            _, b = self.confirm(window, second)
            for value, shown in ((first, a), (second, b)):
                self.assertIn(value.archive.name, shown['text'])
                self.assertIn(value.archive_sha256, shown['text'])
                self.assertIn(value.package_prefix, shown['text'])
                self.assertIn(f'更新包包含 {value.file_count} 个文件', shown['text'])
                self.assertIn(f'解压后 {value.uncompressed_bytes / 1024 / 1024:.1f} MB', shown['text'])
                self.assertIn(f'{value.main_exe_bytes / 1024 / 1024:.1f} MB', shown['text'])
            self.assertIn('更新包不包含 Volume', a['text'])
            self.assertIn('包内 Volume 将丢弃，不会覆盖当前正式数据', b['text'])
            self.assertNotEqual(a['text'], b['text'])

    def test_package_total_never_claims_actual_replacement_count(self):
        with self.window() as (window, root):
            _, shown = self.confirm(window, self.preview(root, contains_packaged_volume=True))
            self.assertIn('更新包包含 19 个文件', shown['text'])
            self.assertNotIn('替换 19', shown['text'])
            self.assertIn('main.exe 与 _internal 程序文件', shown['text'])

    def test_paths_are_current_expected_roots_without_creating_a_backup(self):
        with self.window() as (window, root):
            _, shown = self.confirm(window, self.preview(root))
            self.assertIn(str((root / 'Backups' / 'BeforeEngineUpdate').resolve()), shown['text'])
            self.assertIn(str((root / 'Updates' / 'EngineRollback').resolve()), shown['text'])
            self.assertIn('预计目录', shown['text'])
            self.assertIn('保留最近 2 份', shown['text'])
            self.assertIn('实际备份与回退路径将在执行后给出', shown['text'])
            self.assertIn('设置 → 历史引擎回退', shown['text'])
            self.assertFalse((root / 'Backups').exists())
            self.assertFalse((root / 'Updates').exists())
            window.controller.preview_engine_update.assert_not_called()

    def test_preservation_and_integrity_statements_are_retained(self):
        with self.window() as (window, root):
            _, shown = self.confirm(window, self.preview(root))
            for text in ('settings_master.json', 'settings.json', 'DouK-Downloader.db',
                         '通过移动保留', 'A 编号与账号主档内容不变', '校验 SHA-256 与数据库一致性'):
                self.assertIn(text, shown['text'])

    def test_preview_identity_is_not_replaced_with_current_archive_edit(self):
        with self.window() as (window, root):
            preview = self.preview(root, archive=root / '预检当时的包.zip')
            window.engine_update_zip.setText(str(root / '后来输入的包.zip'))
            _, shown = self.confirm(window, preview)
            self.assertIn('预检当时的包.zip', shown['text'])
            self.assertNotIn('后来输入的包.zip', shown['text'])

    def test_archive_text_cannot_be_interpreted_as_rich_text(self):
        with self.window() as (window, root):
            preview = self.preview(root, archive=root / '<b>synthetic.zip', package_prefix='<i>root</i>')
            _, shown = self.confirm(window, preview)
            self.assertEqual(shown['text_format'], Qt.TextFormat.PlainText)
            self.assertIn(preview.archive.name, shown['text'])
            self.assertIn(preview.package_prefix, shown['text'])

    def test_escape_enter_and_window_close_all_decline(self):
        with self.window() as (window, root):
            for action in ('escape', 'enter', 'close'):
                with self.subTest(action=action):
                    accepted, _ = self.confirm(window, self.preview(root), action)
                    self.assertFalse(accepted)

    def test_only_explicit_update_button_accepts(self):
        with self.window() as (window, root):
            accepted, _ = self.confirm(window, self.preview(root), 'accept_without_button')
            self.assertFalse(accepted)
            accepted, _ = self.confirm(window, self.preview(root), 'yes')
            self.assertTrue(accepted)

    def test_confirmed_update_waits_for_existing_on_removed_boundary(self):
        with self.window() as (window, root):
            MainWindow._apply_engine_update(window)
            spec, _worker = window._submit_coalesced_background.call_args.args
            callbacks = window._submit_coalesced_background.call_args.kwargs
            self.assertEqual(spec.task_type, 'engine_update_preview_for_apply')
            self.assertEqual(callbacks['generation_key'], 'engine_update_preview')
            with patch.object(window, '_confirm_engine_update', return_value=True) as confirm:
                callbacks['on_success'](self.preview(root))
                confirm.assert_called_once()
            window._submit_engine_update_apply.assert_not_called()
            callbacks['on_removed']()
            window._submit_engine_update_apply.assert_called_once_with(root / 'selected.zip')

    def test_declined_confirmation_never_submits_update_after_removal(self):
        with self.window() as (window, root):
            MainWindow._apply_engine_update(window)
            callbacks = window._submit_coalesced_background.call_args.kwargs
            with patch.object(window, '_confirm_engine_update', return_value=False):
                callbacks['on_success'](self.preview(root))
            callbacks['on_removed']()
            window._submit_engine_update_apply.assert_not_called()
            window.controller.preview_engine_update.assert_not_called()

    def test_cancel_reopen_and_new_window_restore_details_without_approval(self):
        with self.window() as (window, root):
            preview = self.preview(root)
            preference = EngineUpdateDetailsPreference(window._window_state_store)
            self.assertFalse(preference.expanded)
            self.assertFalse((root / 'ui.ini').exists())
            dialog = EngineUpdateConfirmDialog(window, preview, window.controller.paths, preference=preference)
            dialog.toggle.click()
            self.assertTrue(preference.expanded)
            dialog.reject()
            self.assertFalse(dialog.update_requested)
            dialog.deleteLater()
            window._engine_update_details_preference = preference
            accepted, shown = self.confirm(window, preview, 'enter')
            self.assertFalse(accepted)
            self.assertTrue(shown['default_has_focus'])
            fresh = EngineUpdateDetailsPreference(WindowStateStore(QSettings(str(root / 'ui.ini'), QSettings.Format.IniFormat)))
            self.assertTrue(fresh.expanded)
            dialog = EngineUpdateConfirmDialog(window, preview, window.controller.paths, preference=fresh)
            self.assertTrue(dialog.toggle.isChecked())
            self.assertFalse(dialog.details.isHidden())
            self.assertTrue(dialog.no_button.isDefault())
            dialog.toggle.click()
            dialog.close()
            dialog.deleteLater()
            self.assertFalse(window._window_state_store.load_engine_update_details().expanded)

    def test_save_failure_keeps_visible_choice_and_warns_on_reopen(self):
        import test_search_log_preference as fixture
        with self.window() as (window, root):
            preference = EngineUpdateDetailsPreference(WindowStateStore(fixture.FakeSettings(fail_save=True)))
            for index in range(2):
                dialog = EngineUpdateConfirmDialog(window, self.preview(root), window.controller.paths, preference=preference)
                if index == 0:
                    dialog.toggle.click()
                self.assertTrue(dialog.toggle.isChecked())
                self.assertFalse(dialog.details.isHidden())
                self.assertFalse(dialog.warning.isHidden())
                self.assertIn('未能保存', dialog.warning.text())
                self.assertFalse(dialog.update_requested)
                dialog.close()
                dialog.deleteLater()

    def test_small_parent_scrolls_body_keeps_footer_and_cleans_shade(self):
        with self.window() as (window, root):
            window.resize(1080, 700)
            window.show()
            preference = EngineUpdateDetailsPreference(window._window_state_store)
            dialog = EngineUpdateConfirmDialog(window, self.preview(root), window.controller.paths, preference=preference)
            dialog.show()
            dialog.toggle.click()
            QTest.qWait(30)
            self.assertEqual(dialog.height(), 620)
            self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0)
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
            for button in (dialog.no_button, dialog.yes_button):
                self.assertEqual(button.height(), 40)
                self.assertTrue(dialog.rect().contains(button.mapTo(dialog, button.rect().bottomRight())))
            from PySide6.QtWidgets import QFrame
            shade = window.findChild(QFrame, 'engineUpdateConfirmationShade')
            self.assertTrue(shade.isVisible())
            dialog.reject()
            self.assertFalse(shade.isVisible())
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            # Destroying the dialog schedules its owner's shade for the next event turn.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertIsNone(window.findChild(QFrame, 'engineUpdateConfirmationShade'))
