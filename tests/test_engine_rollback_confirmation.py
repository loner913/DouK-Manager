from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QPushButton

from douk_manager.core.engine_update import EngineRollbackPreview, RollbackIntegrity
from douk_manager.gui import MainWindow
from douk_manager.startup import StartupState
from douk_manager.ui.dialogs.engine_rollback_confirm import EngineRollbackConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
import test_engine_rollback as fixture


class _Window(QMainWindow):
    _confirm_engine_rollback_dialog = MainWindow._confirm_engine_rollback_dialog
    _apply_engine_rollback = MainWindow._apply_engine_rollback
    _submit_engine_rollback_apply = MainWindow._submit_engine_rollback_apply
    _canonical_engine_rollback_point = staticmethod(MainWindow._canonical_engine_rollback_point)

    def __init__(self, integrity=RollbackIntegrity.OK):
        super().__init__()
        self.resize(1280,1000)
        self._modern_theme=ThemeManager(parent=self)
        self.point=fixture.rollback_point(integrity)
        self.preview=EngineRollbackPreview(self.point,'c'*64,2,Path('Synthetic/Volume'),{},False)
        self.controller=NS(startup_state=StartupState.READY,
            paths=NS(backups=Path('Synthetic/Backups'),updates=Path('Synthetic/Updates')),
            preview_engine_rollback=Mock(return_value=self.preview),apply_engine_rollback=Mock())
        self._selected_engine_rollback_point=Mock(return_value=self.point)
        self.engine_rollback_apply_button=QPushButton(self)
        self.settings_output=object()
        self._replace_info=Mock()
        self._submit_coalesced_background=Mock()
        self._submit_background=Mock()


class EngineRollbackConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    @contextmanager
    def window(self, integrity=RollbackIntegrity.OK):
        owner=_Window(integrity)
        try:yield owner
        finally:
            owner.hide();owner.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            self.app.processEvents()

    @contextmanager
    def dialog(self, *,unverified=False,preview=None):
        with self.window(RollbackIntegrity.NO_MANIFEST if unverified else RollbackIntegrity.OK) as owner:
            dialog=EngineRollbackConfirmDialog(owner,preview or owner.preview,owner.controller.paths,unverified=unverified)
            dialog.show();self.app.processEvents()
            try:yield dialog,owner
            finally:
                dialog.hide();dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)

    @staticmethod
    def labels(dialog):return '\n'.join(label.text() for label in dialog.findChildren(QLabel))

    def test_preview_fields_complete_hashes_and_separate_retention_objects_are_preserved(self):
        point=replace(fixture.rollback_point(RollbackIntegrity.OK),installed_at=datetime(2026,9,8,12,34,56),archive_name='引擎_<b>&.zip')
        preview=EngineRollbackPreview(point,'c'*64,2,Path('Synthetic/Volume'),{},False)
        with self.dialog(preview=preview) as (dialog,_):
            self.assertIs(dialog.preview,preview)
            text=self.labels(dialog)
            for value in ('1 个回退点','2026-09-08 12:34:56','引擎_<b>&.zip','正式 Volume 不会被替换','不会回到旧状态','数据备份 · 完整 Volume','BeforeEngineRollback 类别保留最近 2 份','引擎历史 · 被换下的程序','不受上述两份数据备份轮换规则影响'):
                self.assertIn(value,text)
            self.assertIn(point.main_exe_sha256,dialog.details.toPlainText())
            self.assertIn(preview.current_main_sha256,dialog.details.toPlainText())
            self.assertNotIn('永久',text)

    def test_missing_manifest_hash_archive_and_installation_have_honest_fallbacks(self):
        point=replace(fixture.rollback_point(RollbackIntegrity.NO_MANIFEST),installed_at=None,archive_name=None,main_exe_sha256=None)
        preview=EngineRollbackPreview(point,'c'*64,2,Path('Synthetic/Volume'),{},False)
        with self.dialog(preview=preview) as (dialog,_):
            self.assertIn(point.stamp,self.labels(dialog));self.assertIn('来源：无记录',self.labels(dialog))
            self.assertIn('无清单，未核对',dialog.details.toPlainText())

    def test_two_predicted_paths_are_complete_and_not_claimed_created(self):
        with self.dialog() as (dialog,owner):
            text=dialog.details.toPlainText()
            self.assertIn(str(owner.controller.paths.backups/'BeforeEngineRollback'),text)
            self.assertIn(str(owner.controller.paths.updates/'EngineSuperseded'),text)
            self.assertIn(str(dialog.preview.point.directory),text)
            for value in ('预计','时间戳','不会提前创建备份','实际路径见成功回执','后续选作回退来源时','原自动恢复流程'):
                self.assertIn(value,text)
            self.assertTrue(dialog.details.isReadOnly());self.assertFalse(dialog.details.acceptRichText())

    def test_c12_preserves_all_original_warning_information_and_identifies_program_precheck(self):
        with self.dialog(unverified=True) as (dialog,owner):
            self.assertIs(dialog.preview,owner.preview)
            self.assertIn('无清单 · 不建议',dialog.windowTitle())
            text=self.labels(dialog)
            for value in ('该回退点缺少安装清单，无法核对与已安装版本的一致性。','程序预检结果','已确认 main.exe、_internal 存在且 _internal 内不含 Volume。','回退记录将保存本次实际读取的哈希、大小与来源目录。','仍然回退？（不建议）'):
                self.assertIn(value,text)
            heading=dialog.findChild(QLabel,'rollbackWarningHeading')
            reason=dialog.findChild(QLabel,'rollbackWarningReason')
            self.assertEqual(heading.text(),'不建议回退')
            self.assertEqual(heading.parentWidget(),reason.parentWidget())
            self.assertGreater(heading.font().pixelSize(),reason.font().pixelSize())
            self.assertGreaterEqual(heading.font().weight(),700)
            self.assertIn('不建议',dialog.rollback_button.text())
            self.assertLessEqual(dialog.rollback_button.fontMetrics().horizontalAdvance(dialog.rollback_button.text()),dialog.rollback_button.width()-28)
            self.assertIsNone(dialog.details)

    def test_both_stages_default_enter_escape_close_cancel_and_direct_accept_never_request(self):
        for unverified in (False,True):
            for action in ('enter','escape','close','cancel','accept','x'):
                with self.subTest(unverified=unverified,action=action),self.dialog(unverified=unverified) as (dialog,_):
                    self.assertTrue(dialog.no_button.isDefault());self.assertFalse(dialog.rollback_button.autoDefault())
                    if action in ('enter','escape'):QTest.keyClick(dialog.no_button,Qt.Key.Key_Return if action=='enter' else Qt.Key.Key_Escape)
                    elif action=='close':dialog.close()
                    elif action=='cancel':dialog.no_button.click()
                    elif action=='accept':dialog.accept()
                    else:dialog.findChild(QPushButton,'rollbackClose').click()
                    self.app.processEvents();self.assertFalse(dialog.rollback_requested)

    def test_explicit_action_only_and_new_dialog_does_not_remember_consent_or_expansion(self):
        with self.dialog() as (dialog,_):
            dialog.details_button.click();dialog.rollback_button.click();self.assertTrue(dialog.rollback_requested)
        with self.dialog() as (dialog,_):
            self.assertFalse(dialog.rollback_requested);self.assertFalse(dialog.details_button.isChecked())

    def test_long_plaintext_fields_and_both_themes_keep_title_and_fixed_actions_reachable(self):
        point=replace(fixture.rollback_point(RollbackIntegrity.OK),directory=Path('合成目录_<b>&_'*30),archive_name='合成归档_'*50+'.zip')
        preview=EngineRollbackPreview(point,'c'*64,2,Path('Synthetic/Volume'),{},False)
        for unverified in (False,True):
            with self.dialog(unverified=unverified,preview=preview) as (dialog,owner):
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    owner._modern_theme.set_mode(mode)
                    if dialog.details_button:dialog.details_button.setChecked(True)
                    self.app.processEvents()
                    self.assertIn('QDialog#'+dialog.objectName(),dialog.styleSheet())
                    self.assertIn('#F4C76B' if mode is ThemeMode.DARK else '#C97B06',dialog.styleSheet())
                    title=dialog.findChild(QLabel,'rollbackTitle')
                    self.assertFalse(title.geometry().intersects(dialog._mark.geometry()))
                    self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(),0)
                    if dialog.details:
                        self.assertIn(str(point.directory),dialog.details.toPlainText())
                        self.assertEqual(dialog.details.horizontalScrollBar().maximum(),0)
                    for button in (dialog.no_button,dialog.rollback_button):
                        self.assertEqual(button.height(),40)
                        self.assertTrue(dialog.rect().contains(button.rect().translated(button.mapTo(dialog,QPoint()))))
                        self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()),button.width()-28)

    def test_c11_cancel_prevents_second_confirmation_and_apply(self):
        with self.window(RollbackIntegrity.NO_MANIFEST) as owner,patch.object(EngineRollbackConfirmDialog,'exec',lambda d:d.no_button.click()) as execute:
            owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
            submitted.kwargs['on_success'](owner.preview);submitted.kwargs['on_removed']()
            owner._submit_background.assert_not_called()

    def test_manifest_point_submits_only_after_original_preview_removed_with_same_context(self):
        with self.window() as owner:
            seen=[]
            def confirm(dialog):seen.append((dialog.preview,dialog.unverified));dialog.rollback_button.click()
            with patch.object(EngineRollbackConfirmDialog,'exec',confirm):
                owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
                spec,action=submitted.args
                self.assertEqual(spec.task_type,'engine_rollback_preview_for_apply')
                self.assertEqual(spec.resource_keys,frozenset({'engine_files'}));self.assertTrue(spec.dynamic_cancellation)
                context=object();self.assertIs(action(context),owner.preview)
                owner.controller.preview_engine_rollback.assert_called_once_with(owner.point.directory,context=context)
                submitted.kwargs['on_success'](owner.preview);owner._submit_background.assert_not_called()
                submitted.kwargs['on_removed']()
            self.assertEqual(seen,[(owner.preview,False)])
            self.assertFalse(owner._submit_background.call_args.args[0].critical_write_started)
            apply_context=object();owner._submit_background.call_args.args[1](apply_context)
            owner.controller.apply_engine_rollback.assert_called_once_with(owner.point.directory,accept_unverified=False,context=apply_context)

    def test_c12_cancel_prevents_unverified_apply(self):
        with self.window(RollbackIntegrity.NO_MANIFEST) as owner:
            stages=[]
            def confirm(dialog):
                stages.append(dialog.unverified)
                (dialog.no_button if dialog.unverified else dialog.rollback_button).click()
            with patch.object(EngineRollbackConfirmDialog,'exec',confirm):
                owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
                submitted.kwargs['on_success'](owner.preview);submitted.kwargs['on_removed']()
            self.assertEqual(stages,[False,True]);owner._submit_background.assert_not_called()

    def test_c12_accept_sets_original_accept_unverified_only_after_both_explicit_actions(self):
        with self.window(RollbackIntegrity.NO_MANIFEST) as owner:
            stages=[]
            def confirm(dialog):stages.append((dialog.preview,dialog.unverified));dialog.rollback_button.click()
            with patch.object(EngineRollbackConfirmDialog,'exec',confirm):
                owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
                submitted.kwargs['on_success'](owner.preview);owner._submit_background.assert_not_called()
                submitted.kwargs['on_removed']()
            self.assertEqual(stages,[(owner.preview,False),(owner.preview,True)])
            context=object();owner._submit_background.call_args.args[1](context)
            owner.controller.apply_engine_rollback.assert_called_once_with(owner.point.directory,accept_unverified=True,context=context)

    def test_all_rejected_integrities_and_newly_rejected_preview_cannot_open_confirmation(self):
        for integrity in (RollbackIntegrity.MISSING_MAIN,RollbackIntegrity.MISSING_INTERNAL,RollbackIntegrity.HASH_MISMATCH,RollbackIntegrity.CONTAINS_VOLUME,RollbackIntegrity.UNREADABLE):
            with self.subTest(integrity=integrity),self.window(integrity) as owner,patch.object(owner,'_confirm_engine_rollback_dialog') as confirm:
                owner._apply_engine_rollback();owner._submit_coalesced_background.assert_not_called();confirm.assert_not_called()
        with self.window() as owner,patch.object(owner,'_confirm_engine_rollback_dialog') as confirm:
            owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
            submitted.kwargs['on_success'](replace(owner.preview,point=fixture.rollback_point(RollbackIntegrity.HASH_MISMATCH)))
            submitted.kwargs['on_removed']();confirm.assert_not_called();owner._submit_background.assert_not_called()

    def test_original_startup_selection_and_closing_gates_preserved(self):
        for case in ('not_ready','no_selection'):
            with self.subTest(case=case),self.window() as owner:
                if case=='not_ready':owner.controller.startup_state=StartupState.CLOSING
                else:owner._selected_engine_rollback_point.return_value=None
                owner._apply_engine_rollback();owner._submit_coalesced_background.assert_not_called()
        with self.window() as owner,patch.object(EngineRollbackConfirmDialog,'exec',lambda dialog:dialog.rollback_button.click()):
            owner._apply_engine_rollback();submitted=owner._submit_coalesced_background.call_args
            submitted.kwargs['on_success'](owner.preview);owner.controller.startup_state=StartupState.CLOSING
            submitted.kwargs['on_removed']();owner._submit_background.assert_not_called()

    def test_apply_task_resources_callbacks_and_complete_backup_receipt_preserved(self):
        with self.window() as owner:
            owner._submit_engine_rollback_apply(owner.point.directory)
            spec,action=owner._submit_background.call_args.args
            self.assertEqual(spec.resource_keys,frozenset({'engine_process','collector_process','engine_files','volume','settings'}))
            self.assertEqual(spec.refresh_targets,('runtime_status',));self.assertTrue(spec.dynamic_cancellation)
            self.assertEqual(spec.close_policy.value,'CANCEL');self.assertTrue(spec.cancellable)
            result=NS(manifest_verified=False,backup_path=Path('Synthetic/BeforeEngineRollback/point'),superseded_path=Path('Synthetic/EngineSuperseded/point'),restored_main_sha256='d'*64,source_directory=owner.point.directory)
            owner._submit_background.call_args.kwargs['on_success'](result)
            text='\n'.join(owner._replace_info.call_args.args[1:])
            for value in ('回退前完整备份：','被换下引擎：','来源无清单，未与已安装版本核对',str(result.backup_path),str(result.superseded_path),result.restored_main_sha256,str(result.source_directory)):
                self.assertIn(value,text)
            self.assertNotIn('永久备份',text)

    def test_gui_direct_accept_is_not_consent_for_either_stage(self):
        with self.window() as owner,patch.object(EngineRollbackConfirmDialog,'exec',lambda dialog:dialog.accept()):
            self.assertFalse(owner._confirm_engine_rollback_dialog(owner.preview))
            self.assertFalse(owner._confirm_engine_rollback_dialog(owner.preview,unverified=True))


if __name__=='__main__':unittest.main()
