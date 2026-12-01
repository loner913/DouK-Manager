from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QThreadPool, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QPushButton

from douk_manager.gui import MainWindow
from douk_manager.ui.dialogs.manual_backup_confirm import BackupEstimate, ManualBackupConfirmDialog, estimate_backup, _format_bytes
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode

MODULE = 'douk_manager.ui.dialogs.manual_backup_confirm'


class _Window(QMainWindow):
    _confirm_manual_backup_dialog = MainWindow._confirm_manual_backup_dialog
    _manual_backup = MainWindow._manual_backup

    def __init__(self, root):
        super().__init__()
        self.resize(1280, 1000)
        self._modern_theme = ThemeManager(parent=self)
        self.controller = NS(paths=NS(volume=root/'Volume', backups=root/'Backups'), backup_now=Mock())
        self.overview_output = object()
        self.manual_backup_button = QPushButton(self)
        self._submit_background, self._append_info = Mock(), Mock()


class ManualBackupConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def until(cls, predicate):
        for _ in range(600):
            cls.app.processEvents()
            if predicate(): return
            QTest.qWait(5)
        raise AssertionError('bounded Qt wait timed out')

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = _Window(Path(directory))
            try: yield owner
            finally:
                owner.hide(); owner.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()

    @contextmanager
    def dialog(self, *, start=False, long_paths=False):
        with self.window() as owner:
            paths = owner.controller.paths
            root = Path('合成路径_<b>&_'*25) if long_paths else paths.volume
            dialog = ManualBackupConfirmDialog(owner, root, paths.backups/'Manual')
            with patch.object(dialog, '_start_estimate', wraps=dialog._start_estimate if start else lambda: None):
                dialog.show(); self.app.processEvents()
                try: yield dialog, owner
                finally:
                    dialog.hide(); dialog.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self.app.processEvents()

    def test_nested_metadata_total_destination_ancestor_and_no_writes_or_content_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); volume=root/'Volume'; (volume/'Cache').mkdir(parents=True)
            (volume/'a').write_bytes(b'a'*123); (volume/'Cache/b').write_bytes(b'b'*456)
            before=sorted(p.relative_to(root).as_posix() for p in root.rglob('*'))
            with patch(MODULE+'.shutil.disk_usage',return_value=NS(free=9_000_000)) as disk, patch('builtins.open',side_effect=AssertionError('No file contents')):
                value=estimate_backup(volume,root/'Backups/Manual',threading.Event())
            self.assertEqual(value,BackupEstimate(579,9_000_000))
            disk.assert_called_once_with(root)
            self.assertEqual(before,sorted(p.relative_to(root).as_posix() for p in root.rglob('*')))

    def test_missing_volume_is_unknown_instead_of_zero(self):
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',return_value=NS(free=500)):
            root=Path(directory); value=estimate_backup(root/'missing',root/'Backups',threading.Event())
            self.assertIsNone(value.volume_bytes); self.assertEqual(value.free_bytes,500)
            self.assertTrue(value.issues)

    def test_empty_readable_volume_is_known_zero(self):
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',return_value=NS(free=500)):
            root=Path(directory); volume=root/'Volume'; volume.mkdir()
            self.assertEqual(estimate_backup(volume,root/'Backups',threading.Event()),BackupEstimate(0,500))

    def test_unreadable_directory_does_not_report_partial_or_zero_total(self):
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',return_value=NS(free=500)):
            root=Path(directory)
            with patch(MODULE+'.os.scandir',side_effect=PermissionError('synthetic')):
                value=estimate_backup(root,root/'Backups',threading.Event())
            self.assertIsNone(value.volume_bytes); self.assertEqual(value.free_bytes,500)

    def test_disk_failure_does_not_hide_known_volume_size(self):
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',side_effect=OSError('synthetic')):
            root=Path(directory); (root/'a').write_bytes(b'123')
            value=estimate_backup(root,root/'Backups',threading.Event())
            self.assertEqual(value.volume_bytes,3); self.assertIsNone(value.free_bytes)

    def test_cancellation_before_or_during_scan_discards_results(self):
        cancelled=threading.Event(); cancelled.set()
        with patch(MODULE+'.shutil.disk_usage') as disk, patch(MODULE+'.os.scandir') as scan:
            self.assertIsNone(estimate_backup(Path('Unused'),Path('Unused'),cancelled))
            disk.assert_not_called(); scan.assert_not_called()
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',return_value=NS(free=5)):
            cancelled=Mock(); cancelled.is_set.side_effect=[False,False,True]
            root=Path(directory); (root/'a').write_bytes(b'1')
            self.assertIsNone(estimate_backup(root,root,cancelled))

    def test_linked_path_makes_total_unknown_without_following_it(self):
        with tempfile.TemporaryDirectory() as directory, patch(MODULE+'.shutil.disk_usage',return_value=NS(free=5)):
            entry=Mock(path=str(Path(directory)/'synthetic-link')); entry.is_symlink.return_value=True
            iterator=Mock(); iterator.__enter__=Mock(return_value=iter([entry])); iterator.__exit__=Mock(return_value=False)
            with patch(MODULE+'.os.scandir',return_value=iterator):
                value=estimate_backup(Path(directory),Path(directory),threading.Event())
            self.assertIsNone(value.volume_bytes); entry.stat.assert_not_called()

    def test_decimal_units_and_unknown_are_distinct_from_zero(self):
        self.assertEqual(_format_bytes(None),'未知'); self.assertEqual(_format_bytes(0),'0 B')
        self.assertEqual(_format_bytes(1500),'1.50 KB'); self.assertEqual(_format_bytes(2_500_000_000),'2.50 GB')

    def test_captured_paths_scope_startup_and_retention_are_truthful_plain_text(self):
        with self.dialog(long_paths=True) as (dialog,owner):
            self.assertEqual(dialog.size_label.text(),'正在统计…'); self.assertEqual(dialog.free_label.text(),'正在读取…')
            labels='\n'.join(label.text() for label in dialog.findChildren(QLabel))
            for text in ('1 份 Volume','全部文件','数据库、缓存和日志','不改写','不删除旧手动备份','3 个 Volume 文件和 3 个观察数据文件','不包含管理器 Data'):
                self.assertIn(text,labels)
            dialog.details_button.click(); self.app.processEvents()
            self.assertIn(str(dialog.volume),dialog.details.toPlainText())
            self.assertIn(str(owner.controller.paths.backups/'Manual'),dialog.details.toPlainText())
            for text in ('预计','时间戳','确认前不会创建','实际路径见执行结果','不设置手动备份的自动保留数量'):
                self.assertIn(text,dialog.details.toPlainText())
            self.assertTrue(dialog.details.isReadOnly()); self.assertFalse(dialog.details.acceptRichText())
            self.assertEqual(dialog.details.horizontalScrollBar().maximum(),0)

    def test_pending_unknown_and_insufficient_information_do_not_add_a_business_gate(self):
        with self.dialog() as (dialog,_):
            self.assertTrue(dialog.backup_button.isEnabled())
            for value in (BackupEstimate(None,None,('统计不可用',)),BackupEstimate(0,500),BackupEstimate(9_000_000,500)):
                dialog._show_estimate(value)
                self.assertEqual(dialog.size_label.text(),_format_bytes(value.volume_bytes))
                self.assertEqual(dialog.free_label.text(),_format_bytes(value.free_bytes))
                self.assertTrue(dialog.backup_button.isEnabled())
            self.assertIn('备份可能失败',dialog.notice.text())

    def test_default_enter_escape_close_and_direct_accept_never_request_backup(self):
        for action in ('enter','escape','close','accept','cancel','x'):
            with self.subTest(action=action),self.dialog() as (dialog,_):
                self.assertTrue(dialog.no_button.isDefault()); self.assertFalse(dialog.backup_button.autoDefault())
                if action in ('enter','escape'):QTest.keyClick(dialog.no_button,Qt.Key.Key_Return if action=='enter' else Qt.Key.Key_Escape)
                elif action=='close':dialog.close()
                elif action=='accept':dialog.accept()
                elif action=='cancel':dialog.no_button.click()
                else:dialog.findChild(QPushButton,'manualBackupClose').click()
                self.app.processEvents(); self.assertFalse(dialog.backup_requested)

    def test_only_explicit_action_requests_backup_and_new_dialog_remembers_nothing(self):
        with self.dialog() as (dialog,_):
            dialog.details_button.click(); dialog.backup_button.click(); self.assertTrue(dialog.backup_requested)
        with self.dialog() as (dialog,_):
            self.assertFalse(dialog.backup_requested); self.assertFalse(dialog.details_button.isChecked()); self.assertIsNone(dialog.estimate)

    def test_themes_expansion_title_and_fixed_actions_have_no_horizontal_overflow(self):
        with self.dialog(long_paths=True) as (dialog,owner):
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                owner._modern_theme.set_mode(mode); dialog.details_button.setChecked(True); self.app.processEvents()
                self.assertIn('QDialog#manualBackupConfirmation',dialog.styleSheet())
                self.assertIn('#F4C76B' if mode is ThemeMode.DARK else '#C97B06',dialog.styleSheet())
                title=dialog.findChild(QLabel,'manualBackupTitle')
                self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
                captions=dialog.findChildren(QLabel,'manualBackupMetricLabel')
                self.assertEqual(len(captions),2)
                for caption in captions:
                    self.assertLessEqual(caption.fontMetrics().horizontalAdvance(caption.text()),caption.width())
                    self.assertLessEqual(caption.sizeHint().height(),caption.height())
                self.assertLessEqual(dialog.size_label.parentWidget().height(),130)
                self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(),0)
                for button in (dialog.no_button,dialog.backup_button):
                    self.assertEqual(button.height(),40)
                    self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog,QPoint()))))
                    self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()),button.width()-28)

    def test_estimation_runs_off_gui_thread_and_close_does_not_join_or_apply_late_result(self):
        entered=threading.Event(); release=threading.Event(); seen=[]; main=threading.get_ident()
        def work(volume,destination,cancelled):
            seen.append((threading.get_ident(),cancelled)); entered.set()
            release.wait(2); return BackupEstimate(100,500)
        try:
            with patch(MODULE+'.estimate_backup',side_effect=work),self.dialog(start=True) as (dialog,_):
                self.until(entered.is_set); self.assertNotEqual(seen[0][0],main)
                dialog.no_button.click(); self.app.processEvents()
                self.assertTrue(seen[0][1].is_set()); self.assertFalse(release.is_set())
                release.set(); self.until(lambda:QThreadPool.globalInstance().activeThreadCount()==0)
                self.assertIsNone(dialog.estimate); self.assertFalse(dialog.backup_requested)
        finally:release.set(); self.until(lambda:QThreadPool.globalInstance().activeThreadCount()==0)

    def test_worker_completion_and_failure_are_delivered_as_information(self):
        for effect in (BackupEstimate(123,456),RuntimeError('synthetic metadata failure')):
            with self.subTest(effect=effect),patch(MODULE+'.estimate_backup',side_effect=effect if isinstance(effect,Exception) else None,return_value=effect),self.dialog(start=True) as (dialog,_):
                self.until(lambda:dialog.estimate is not None)
                self.assertEqual(dialog.size_label.text(),'未知' if isinstance(effect,Exception) else '123 B')
                self.assertTrue(dialog.backup_button.isEnabled())
                self.until(lambda:QThreadPool.globalInstance().activeThreadCount()==0)

    def test_gui_cancel_never_submits_original_backup(self):
        with self.window() as owner,patch.object(ManualBackupConfirmDialog,'exec',lambda dialog:dialog.no_button.click()):
            owner._manual_backup(); owner._submit_background.assert_not_called(); owner.controller.backup_now.assert_not_called()

    def test_gui_explicit_confirmation_preserves_task_context_and_success_continuation(self):
        with self.window() as owner:
            def confirm(dialog):
                self.assertEqual(dialog.volume,owner.controller.paths.volume)
                self.assertEqual(dialog.backup_root,owner.controller.paths.backups/'Manual')
                dialog.backup_button.click()
            with patch.object(ManualBackupConfirmDialog,'exec',confirm):owner._manual_backup()
            spec,action=owner._submit_background.call_args.args
            self.assertEqual(spec.task_type,'full_volume_backup'); self.assertEqual(spec.resource_keys,frozenset({'volume','settings'}))
            self.assertTrue(spec.cancellable and spec.dynamic_cancellation); self.assertEqual(spec.close_policy.value,'CANCEL')
            self.assertEqual(spec.deduplicate_key,'full_volume_backup'); self.assertEqual(spec.refresh_targets,('runtime_status',))
            context=object(); action(context); owner.controller.backup_now.assert_called_once_with(context=context)
            kwargs=owner._submit_background.call_args.kwargs
            self.assertIs(kwargs['output'],owner.overview_output); self.assertEqual(kwargs['buttons'],(owner.manual_backup_button,))
            result=Path('Synthetic/Manual/Completed'); kwargs['on_success'](result)
            owner._append_info.assert_called_once_with(owner.overview_output,f'完整 Volume 备份完成：{result}')


if __name__=='__main__':unittest.main()
