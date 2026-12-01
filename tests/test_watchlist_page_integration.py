"""Display provenance and existing operation/gate integration; no real promotion."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from douk_manager.core.watchlist_promotion import PromotionPreview, PromotionResult
from douk_manager.gui import MainWindow as LegacyMainWindow
from douk_manager.startup import StartupState
from douk_manager.ui.pages.watchlist_presentation import (
    WatchlistDisplaySession, project_watchlist, valid_preview,
)
from test_watchlist_ui import _record
from test_watchlist_page_layout import WatchlistPageFixture


def preview(status='available',w=1,revision=7):
    return PromotionPreview(w,revision,'合成观察','合成采集','synthetic_only',False,status,'SYNTHETIC',
                            1387 if status=='available' else None,901 if status in ('formal_exists','recovery_ready') else None,None,None)


class WatchlistProjectionTests(unittest.TestCase):
    def view(self,record=None,p=None,session=None,revision=7,busy=False,ready=True):
        return project_watchlist(record or _record(1),revision,p,ready=ready,busy=busy,session=session or WatchlistDisplaySession())

    def test_preview_requires_same_record_and_revision(self):
        self.assertIsNone(valid_preview(_record(2),7,preview()))
        self.assertIsNone(valid_preview(_record(1),8,preview()))
        self.assertEqual(self.view(p=preview()).phase,'ready')
        self.assertEqual(self.view(p=preview(w=2)).phase,'initial')

    def test_write_waits_for_whole_result_without_per_file_success(self):
        for status in ('available','formal_exists','recovery_ready'):
            session=WatchlistDisplaySession();session.begin(1,7,preview(status))
            view=self.view(p=preview(status),session=session,busy=True)
            self.assertEqual(view.phase,'writing')
            self.assertTrue(all(row[1]=='等待最终结果' for row in view.evidence))

    def test_final_new_and_existing_results_have_distinct_truthful_evidence(self):
        for existing in (False,True):
            session=WatchlistDisplaySession();session.begin(1,7,preview())
            result=PromotionResult(1,901 if existing else 1387,9,'formal_exists' if existing else 'added',existing)
            self.assertTrue(session.succeeded(result))
            view=self.view(session=session)
            self.assertEqual(view.phase,'success')
            self.assertEqual(view.existing,existing)
            if existing:self.assertTrue(all('未追加' in row[2] for row in view.evidence[:2]))
            self.assertNotEqual(self.view(record=_record(2),session=session).phase,'success')
            self.assertNotEqual(self.view(session=session,revision=10).phase,'success')

    def test_unsolicited_wrong_record_and_old_revision_results_are_not_adopted(self):
        session=WatchlistDisplaySession()
        self.assertFalse(session.succeeded(PromotionResult(1,10,8,'added',False)))
        session.begin(1,7,preview())
        self.assertFalse(session.succeeded(PromotionResult(2,10,8,'added',False)))
        self.assertFalse(session.succeeded(PromotionResult(1,10,7,'added',False)))
        self.assertIsNone(session.result)

    def test_recovery_and_promoted_history_are_not_current_formal_file_checks(self):
        record=_record(1);record['promotion_recovery']={'phase':'formal_committed_watchlist_pending'}
        view=self.view(record=record)
        self.assertEqual(view.phase,'recovery')
        self.assertTrue(all(row[1]=='尚无结果' for row in view.evidence))
        record.update(state='promoted',promotion_recovery=None,promoted_a_number=123)
        view=self.view(record=record)
        self.assertEqual(view.phase,'history')
        self.assertTrue(all(row[1]=='本次未核验' for row in view.evidence[:2]))

    def test_rejected_submission_does_not_leave_false_writing_state(self):
        session=WatchlistDisplaySession();session.begin(1,7,preview());session.rejected()
        self.assertIsNone(session.pending)
        self.assertNotEqual(self.view(session=session,busy=True).phase,'writing')

    def test_failure_provenance_remains_on_its_original_w_record(self):
        session=WatchlistDisplaySession()
        session.observe({'p1':'watchlist_promotion_preview'},_record(1),7)
        session.failed('合成身份校验阻断')
        self.assertEqual(self.view(session=session).phase,'failed')
        self.assertEqual(self.view(session=session).steps,('error','wait','wait'))
        self.assertNotEqual(self.view(record=_record(2),session=session).phase,'failed')
        self.assertNotEqual(self.view(session=session,revision=8).phase,'failed')
        session.begin(1,7,preview())
        session.failed('合成写入结果尚未确认',writing=True)
        failed=self.view(session=session)
        self.assertEqual(failed.steps,('wait','wait','error'))
        self.assertTrue(all(row[1]=='待核对' for row in failed.evidence))
        self.assertNotEqual(self.view(record=_record(2),session=session).phase,'failed')
        self.assertNotEqual(self.view(session=session,revision=8).phase,'failed')
        session.begin(1,7,preview())
        session.observe({'write':'watchlist_promotion_write'},_record(1),7)
        session.observe({},_record(1),7)
        self.assertEqual(self.view(session=session).steps,('wait','wait','error'))

    def test_blank_nickname_and_unknown_preview_keep_original_validation_boundary(self):
        record=_record(1);record.update(captured_nickname='',nickname_blank=True)
        p=preview();p=PromotionPreview(p.w_id,p.revision,p.display_name,'',p.douyin_id,True,p.formal_status,p.message_code,p.next_a_number,p.existing_a_number,p.mark,p.recovery_phase)
        self.assertEqual(self.view(record=record,p=p).phase,'ready')
        self.assertEqual(self.view(p=preview('unknown')).phase,'blocked')


class WatchlistPageIntegrationTests(WatchlistPageFixture):
    def test_retry_visibility_requires_current_effective_gate_and_revision(self):
        self.records(changes={1:dict(promotion_recovery={'phase':'formal_pending','attempt_id':'synthetic'})})
        self.choose(0)
        self.assertTrue(self.w.watchlist_retry_button.isHidden())
        self.preview('retry_required')
        self.assertFalse(self.w.watchlist_retry_button.isHidden())
        self.assertTrue(self.w.watchlist_retry_button.isEnabled())
        self.assertTrue(self.w.watchlist_refresh_button.isEnabled())
        self.preview('retry_required',revision=6)
        self.assertTrue(self.w.watchlist_retry_button.isHidden())
        self.w.controller.startup_state=StartupState.DEGRADED_READ_ONLY
        self.w._update_watchlist_button_states()
        self.assertTrue(self.w.watchlist_retry_button.isHidden())
        self.assertFalse(self.w.watchlist_refresh_button.isEnabled())
        self.assertIn('不可刷新',self.p.view.message)
        self.assertIn('不可刷新',self.p.gate_reason.text())

    def test_pending_recovery_archive_restriction_preserves_other_original_gates(self):
        self.records(changes={1:dict(promotion_recovery={'phase':'formal_pending','attempt_id':'synthetic'})})
        self.choose(0)
        self.assertFalse(self.w.watchlist_archive_button.isEnabled())
        self.assertTrue(self.w.watchlist_review_button.isEnabled())
        self.assertTrue(self.w.watchlist_preview_button.isEnabled())
        self.assertIn('待恢复',self.p.gate_reason.text())

    def test_existing_preview_and_final_output_never_claim_duplicate_append(self):
        self.records();self.choose(0)
        self.preview('formal_exists')
        self.assertIn('不重复追加',self.w.watchlist_output.toPlainText())
        self.assertTrue(self.p.view.existing)
        self.w._watchlist_display_session.begin(1,7,preview('formal_exists'))
        with patch.object(self.w,'refresh_watchlist') as refresh:
            self.w._watchlist_promotion_succeeded(PromotionResult(1,901,9,'formal_exists',True))
        refresh.assert_called_once_with(preserve_output=True)
        self.assertIn('本次未追加',self.w.watchlist_output.toPlainText())
        self.assertEqual(self.p.view.phase,'success')
        self.choose(1)
        self.assertNotEqual(self.p.view.phase,'success')
        self.assertIn('W1',self.w.watchlist_output.toPlainText())

    def test_refresh_invalidates_preview_and_does_not_auto_preview_or_mutate(self):
        snap=self.records();self.choose(0);self.preview()
        self.assertTrue(self.w.watchlist_confirm_button.isEnabled())
        with patch.object(self.w.controller,'preview_watchlist_promotion',side_effect=AssertionError('no automatic preview')):
            self.w._apply_watchlist_snapshot(snap,quiet=False)
        self.assertIsNone(self.w._watchlist_promotion_preview)
        self.assertFalse(self.w.watchlist_confirm_button.isEnabled())
        self.assertEqual(self.w._selected_watchlist_record()['w_id'],1)

    def test_display_event_overrides_call_original_handler_once(self):
        self.records();self.choose(0)
        for name,args,kwargs in (
            ('_watchlist_selection_changed',(),{}),
            ('_apply_watchlist_snapshot',(self.w._watchlist_snapshot,),{'quiet':True}),
            ('_apply_watchlist_promotion_preview',(preview(),),{}),
            ('_watchlist_mutation_succeeded',(self.w._watchlist_snapshot,),{}),
            ('_watchlist_background_failed',('synthetic failure',),{}),
            ('_watchlist_promotion_failed',('synthetic failure',),{})):
            with self.subTest(name=name),patch.object(LegacyMainWindow,name,autospec=True,return_value='sentinel') as original:
                self.assertEqual(getattr(self.w,name)(*args,**kwargs),'sentinel')
                expected=dict(kwargs)
                if name=='_apply_watchlist_snapshot':expected['preserve_output']=False
                original.assert_called_once_with(self.w,*args,**expected)

    def test_submit_admission_and_rejection_do_not_invent_writing_progress(self):
        self.records();self.choose(0);self.preview()
        with patch.object(LegacyMainWindow,'_submit_watchlist_promotion',autospec=True,return_value='rejected') as original:
            value=self.w._submit_watchlist_promotion(w_id=1,revision=7,retry_attempt_id=None)
        self.assertEqual(value,'rejected');self.assertIsNone(self.w._watchlist_display_session.pending)
        original.assert_called_once_with(self.w,w_id=1,revision=7,retry_attempt_id=None)
        def admit(owner,**kwargs):
            owner._background_bindings['synthetic-write']=SimpleNamespace(generation_key='watchlist_promotion_write')
            return 'admitted'
        try:
            with patch.object(LegacyMainWindow,'_submit_watchlist_promotion',autospec=True,side_effect=admit):
                self.w._submit_watchlist_promotion(w_id=1,revision=7,retry_attempt_id=None)
            self.assertEqual(self.p.view.phase,'writing')
            self.assertEqual(self.p.precheck_tag.text(),'已接纳本次转正请求')
            self.assertTrue(all(row[1]=='等待最终结果' for row in self.p.view.evidence))
        finally:
            self.w._background_bindings.pop('synthetic-write',None)
            self.p.sync()

    def test_original_confirm_cancel_and_single_dispatch_remain_unchanged(self):
        self.records();self.choose(0);self.preview()
        with patch.object(self.w,'_confirm_watchlist_promotion_dialog',return_value=False) as dialog,patch.object(self.w,'_submit_watchlist_promotion') as submit:
            self.w._confirm_watchlist_promotion()
            dialog.assert_called_once();submit.assert_not_called()
        with patch.object(self.w,'_confirm_watchlist_promotion_dialog',return_value=True),patch.object(self.w,'_submit_watchlist_promotion') as submit:
            self.w._confirm_watchlist_promotion()
            submit.assert_called_once_with(w_id=1,revision=7,retry_attempt_id=None)

    def test_filter_selection_and_history_display_do_not_change_business_record(self):
        snap=self.records(changes={1:dict(note='原观察备注',review_history=[dict(action='archive',reviewed_at='2026-10-20T00:00:00Z',note='旧归档说明')])})
        before=repr(snap.records)
        self.choose(0)
        self.p.history_toggle.click();self.p.history_toggle.click()
        self.w.watchlist_search_edit.setText('synthetic_ui_2')
        self.app.processEvents()
        self.assertEqual(self.w.watchlist_model.visible_count,6)
        self.assertEqual(repr(snap.records),before)
        self.assertNotIn('旧归档说明',str(self.w.watchlist_model.record_at(0).get('note')))

    def test_filters_selection_scroll_and_reminders_keep_batch_name_width(self):
        from PySide6.QtGui import QFontMetrics
        changes = {i:dict(display_name=('短' if i < 55 else '很长的观察名称' * 30)) for i in range(1,61)}
        snapshot = self.records(60,changes=changes)
        original = repr(snapshot.records)
        table = self.w.watchlist_table
        width, key = table.columnWidth(1), self.p._name_cache_key
        output = self.w.watchlist_output.toPlainText()
        with patch('douk_manager.ui.pages.watchlist_page.QFontMetrics',wraps=QFontMetrics) as measure:
            self.w.watchlist_search_edit.setText('很长')
            self.app.processEvents()
            self.assertEqual(self.w.watchlist_model.visible_count,6)
            self.choose(0)
            table.scrollToBottom()
            self.w.watchlist_model.refresh_reminders()
            self.app.processEvents()
            self.assertEqual(table.columnWidth(1),width)
            self.assertEqual(self.p._name_cache_key,key)
            self.w.watchlist_search_edit.clear()
            self.app.processEvents()
            self.assertEqual(table.columnWidth(1),width)
            measure.assert_not_called()
        self.assertEqual(repr(snapshot.records),original)
        self.assertEqual(self.w.watchlist_output.toPlainText(),output)

    def test_new_snapshot_remeasures_names_without_mutating_records(self):
        from PySide6.QtGui import QFontMetrics
        short = self.records(8,revision=17,changes={i:dict(display_name='短名') for i in range(1,9)})
        short_before = repr(short.records)
        self.choose(2)
        self.assertEqual(self.w.watchlist_table.columnWidth(1),200)
        with patch('douk_manager.ui.pages.watchlist_page.QFontMetrics',wraps=QFontMetrics) as measure:
            longer = self.records(8,revision=17,changes={i:dict(display_name='多数超长名称_' * 60) for i in range(1,9)})
            self.assertTrue(measure.called)
        self.assertEqual(self.p._name_target,480)
        self.assertGreater(self.w.watchlist_table.columnWidth(1),200)
        self.assertEqual(self.w._selected_watchlist_record()['w_id'],3)
        self.assertEqual(repr(short.records),short_before)
        self.assertTrue(all(record['display_name']=='多数超长名称_' * 60 for record in longer.records))
        self.records(0,revision=18)
        self.assertEqual(self.p._name_target,200)
        self.w._apply_watchlist_snapshot(short,quiet=True)
        self.app.processEvents()
        self.assertEqual(self.w.watchlist_table.columnWidth(1),200)

    def test_keyboard_full_name_access_preserves_existing_guide_and_gates(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        full = '超长完整名称_MixedWithoutSpaces_' * 70
        snapshot=self.records(3,changes={2:dict(display_name=full,note='原观察备注保留')})
        before=repr(snapshot.records)
        self.w.controller.startup_state=StartupState.READY
        self.w._update_watchlist_button_states()
        self.choose(0)
        table=self.w.watchlist_table
        table.setFocus()
        with patch.object(self.w,'_preview_watchlist_promotion') as preview_action:
            QTest.keyClick(table,Qt.Key.Key_Down)
            self.app.processEvents()
            self.assertEqual(self.w._selected_watchlist_record()['w_id'],2)
            self.assertIn(full,self.p.guide_record.text())
            self.assertEqual(self.p.note.text(),'原观察备注保留')
            self.assertIn(full,self.p.selection.accessibleName())
            self.assertIn('…',self.p.selection.text())
            self.p.body_scroll.ensureWidgetVisible(self.p.guide_record)
            self.app.processEvents()
            self.assertEqual(self.p.guide.width(),760)
            self.assertEqual(self.p.records.minimumWidth(),1240)
            self.assertEqual(self.p.records.width(),self.p.body_canvas.width()-self.p.guide.width()-16)
            self.assertLessEqual(self.p.body_canvas.width(),self.p.body_scroll.viewport().width())
            self.assertTrue(self.w.watchlist_preview_button.isEnabled())
            self.assertFalse(self.w.watchlist_confirm_button.isEnabled())
            preview_action.assert_not_called()
        self.assertEqual(repr(snapshot.records),before)

    def test_reordered_actions_keep_gates_primary_retry_and_original_dispatch(self):
        names=('open','review','preview','confirm','retry','archive','restore','delete')
        expected={'initial':{'open','review','preview','archive'},'ready':{'open','review','preview','confirm','archive'},
                  'retry':{'open','review','preview','retry'},'archived':{'open','restore','delete'},
                  'promoted':{'open'},'none':set(),'busy':set(),'notReady':set()}
        original_buttons={name:getattr(self.w,f'watchlist_{name}_button') for name in names}
        for scene,enabled in expected.items():
            self.w._watchlist_display_session=WatchlistDisplaySession()
            self.w._watchlist_promotion_preview=None
            self.w.controller.startup_state=StartupState.READY
            changes={1:dict(state=scene)} if scene in ('archived','promoted') else {}
            if scene=='retry':changes={1:dict(promotion_recovery={'phase':'formal_pending','attempt_id':'synthetic'})}
            self.records(changes=changes);self.choose(0)
            if scene in ('ready','retry'):self.preview('retry_required' if scene=='retry' else 'available')
            if scene=='none':self.w.watchlist_table.clearSelection()
            if scene=='notReady':self.w.controller.startup_state=StartupState.DEGRADED_READ_ONLY
            with patch.object(self.w,'_watchlist_task_is_active',return_value=scene=='busy'):
                self.w._update_watchlist_button_states();self.app.processEvents()
                self.assertEqual({name for name,button in original_buttons.items() if button.isEnabled()},enabled)
                self.assertEqual(not self.w.watchlist_retry_button.isHidden(),scene=='retry')
                primary={name for name in ('preview','confirm','retry') if original_buttons[name].property('legacyRole')=='primary'}
                self.assertEqual(primary,{'initial':{'preview'},'ready':{'confirm'},'retry':{'retry'}}.get(scene,set()))
                for name,button in original_buttons.items():self.assertIs(getattr(self.w,f'watchlist_{name}_button'),button)
                if scene=='retry':
                    self.assertIn('重新核验',self.p.gate_reason.text())
                    self.assertNotIn('我已确认',self.p.gate_reason.text())
        self.w.controller.startup_state=StartupState.READY
        self.records();self.choose(0);self.preview()
        self.w._update_watchlist_button_states()
        with patch.object(self.w,'_confirm_watchlist_promotion_dialog',return_value=False) as dialog,patch.object(self.w,'_submit_watchlist_promotion') as submit:
            self.w.watchlist_confirm_button.click()
            dialog.assert_called_once();submit.assert_not_called()
