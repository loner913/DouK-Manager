import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication, QWidget
from douk_manager.gui import MainWindow
from douk_manager.startup import StartupState
from douk_manager.ui.dialogs.interrupted_queue_resume import InterruptedQueueResumeDialog


class QueueInterruptionGuiTests(unittest.TestCase):
    def test_date_request_copies_rules_on_main_thread_before_worker_uses_them(self):
        from test_interrupted_queue import uid
        from test_resume_dates import custom_dates
        jobs = []; owner = QWidget(); owner.resize(1280, 900)
        owner.controller = NS(list_saved_queues=Mock(), preview_saved_queue=Mock())
        owner.queue_resume_saved_button = Mock()
        def job(self, dialog, name, execute, success, **kwargs): jobs.append(execute)
        with patch.object(MainWindow, '_resume_ui_state', return_value=(True, '')), patch.object(MainWindow, '_saved_queue_job', job):
            MainWindow._open_saved_queue(owner)
            dialog = owner._interruption_resume_dialog
            try:
                rule = custom_dates(); rules = {uid(101): rule}
                dialog.date_preview_requested.emit(uid(2), 'original', {}, False, rules, 99)
                rule['earliest']['value'] = '2026/10/09'
                jobs[-1](None)
                expected = {uid(101): custom_dates()}
                owner.controller.preview_saved_queue.assert_called_once_with(uid(2), 'original', {}, False, date_rules=expected)
            finally:
                dialog.set_busy(False); dialog.reject(); dialog.deleteLater(); owner.deleteLater()
                self.app.processEvents()

    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_save_gate_preserves_summary_post_cancel_and_generation(self):
        template=NS(template_id="t",name="synthetic")
        service=NS(context=NS(baseline=NS(templates=(template,)),current_template_id="t",baseline_error=None),phase="RUNNING")
        owner=NS(controller=NS(interrupted_queue=service,startup_state=StartupState.READY),_download_lifecycle_identity="g")
        self.assertTrue(MainWindow._interruption_save_preview(owner).allowed)
        owner._download_post_bindings={"active":object()}
        self.assertFalse(MainWindow._interruption_save_preview(owner).allowed)
        owner._download_post_bindings={};owner.queue_cancel_requested=True
        self.assertFalse(MainWindow._interruption_save_preview(owner).allowed)

    def test_preparation_guard_prevents_ordinary_queue_start(self):
        self.assertTrue(MainWindow._queue_state_locked(NS(_resume_preparation_active=True)))

    def test_idle_foreground_does_not_become_automatic_resume(self):
        owner=NS(controller=NS(startup_state=StartupState.READY,_download_lifecycle_active=False,interrupted_queue=NS(blocking=False)))
        self.assertEqual(MainWindow._resume_ui_state(owner),(True,""))
        owner.queue_active=True
        self.assertFalse(MainWindow._resume_ui_state(owner)[0])

    def test_worker_success_is_deferred_until_thread_removed_and_removed_is_once(self):
        parent=QWidget();parent.resize(1280,900);dialog=InterruptedQueueResumeDialog(parent);dialog.show()
        calls={};success=Mock();removed=Mock()
        owner=NS(queue_output=object(),_submit_background=lambda spec,execute,**kw:(calls.update(kw) or "task"))
        try:
            MainWindow._saved_queue_job(owner,dialog,"synthetic",Mock(),success,removed=removed)
            calls["on_success"]("payload");success.assert_not_called()
            calls["on_removed"]();calls["on_removed"]()
            success.assert_called_once_with("payload");removed.assert_called_once()
        finally:dialog.set_busy(False);dialog.close();dialog.deleteLater();parent.deleteLater();self.app.processEvents()

    def test_closed_dialog_never_receives_late_worker_payload(self):
        parent=QWidget();dialog=InterruptedQueueResumeDialog(parent);dialog.show();calls={};success=Mock()
        owner=NS(queue_output=object(),_submit_background=lambda spec,execute,**kw:(calls.update(kw) or "task"))
        try:
            MainWindow._saved_queue_job(owner,dialog,"synthetic",Mock(),success)
            dialog.reject();calls["on_success"]("old");calls["on_removed"]()
            success.assert_not_called()
        finally:dialog.deleteLater();parent.deleteLater();self.app.processEvents()

    def test_resume_start_occurs_only_after_successful_preparation_worker_removed(self):
        calls={};dialog=NS(selection=NS(selected_id="snapshot"),shutdown=NS(isChecked=lambda:False),set_busy=Mock(),accept=Mock(),show_error=Mock())
        view=NS(snapshot=NS(snapshot_id="snapshot"));confirmed=object()
        owner=NS(controller=NS(startup_state=StartupState.READY,_download_lifecycle_active=False,
            interrupted_queue=NS(blocking=False),confirm_saved_queue=Mock(return_value=confirmed),prepare_saved_queue=Mock()),
            _collector_is_enabled=lambda:False,queue_pause_button=Mock())
        def capture(self,d,name,execute,success,removed=None):calls.update(execute=execute,success=success,removed=removed)
        with patch.object(MainWindow,"_saved_queue_job",capture),patch.object(MainWindow,"_start_next_queue_item") as start:
            MainWindow._prepare_saved_queue_ui(owner,dialog,view,True)
            owner.controller.prepare_saved_queue.assert_not_called()
            payload=calls["execute"](None);calls["success"](payload);start.assert_not_called()
            calls["removed"]();calls["removed"]()
            start.assert_called_once_with(owner);self.assertEqual(owner.queue_run_source,"resume")
            owner.controller.confirm_saved_queue.assert_called_once_with(view,True)

    def test_failed_preparation_never_starts_or_accepts_dialog_and_clears_reservation(self):
        calls={};dialog=NS(selection=NS(selected_id="snapshot"),shutdown=NS(isChecked=lambda:False),set_busy=Mock(),accept=Mock(),show_error=Mock())
        view=NS(snapshot=NS(snapshot_id="snapshot"))
        owner=NS(controller=NS(startup_state=StartupState.READY,_download_lifecycle_active=False,interrupted_queue=NS(blocking=False),
            confirm_saved_queue=Mock(side_effect=RuntimeError("synthetic failure")),prepare_saved_queue=Mock()))
        def capture(self,d,name,execute,success,removed=None):calls.update(execute=execute,success=success,removed=removed)
        with patch.object(MainWindow,"_saved_queue_job",capture),patch.object(MainWindow,"_start_next_queue_item") as start:
            MainWindow._prepare_saved_queue_ui(owner,dialog,view,False)
            with self.assertRaisesRegex(RuntimeError,"synthetic failure"):calls["execute"](None)
            calls["removed"]()
            start.assert_not_called();dialog.accept.assert_not_called();owner.controller.prepare_saved_queue.assert_not_called()
            self.assertFalse(owner._resume_preparation_active)

    def test_close_during_preparation_releases_prepared_lifecycle_without_start(self):
        calls={};dialog=NS(selection=NS(selected_id="snapshot"),shutdown=NS(isChecked=lambda:False),set_busy=Mock(),accept=Mock(),show_error=Mock())
        view=NS(snapshot=NS(snapshot_id="snapshot"))
        owner=NS(controller=NS(startup_state=StartupState.READY,_download_lifecycle_active=False,interrupted_queue=NS(blocking=False),
            confirm_saved_queue=Mock(),prepare_saved_queue=Mock()))
        def capture(self,d,name,execute,success,removed=None):calls.update(execute=execute,success=success,removed=removed)
        with patch.object(MainWindow,"_saved_queue_job",capture),patch.object(MainWindow,"_start_next_queue_item") as start,patch.object(MainWindow,"_release_download_lifecycle") as release:
            MainWindow._prepare_saved_queue_ui(owner,dialog,view,False)
            calls["success"](calls["execute"](None));owner.controller.startup_state=StartupState.CLOSING;calls["removed"]()
            start.assert_not_called();release.assert_called_once_with(owner);dialog.accept.assert_not_called()


from test_resume_activation import C2Fixture


class ManualReviewCaptionGuiTests(C2Fixture):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QLabel
        from douk_manager.core.queue_interruption_service import QueueInterruptionService
        from douk_manager.core.interrupted_evidence import final_evidence
        from test_interrupted_evidence import summary
        self.service = QueueInterruptionService(self.store, self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.owner = QWidget(); self.owner.resize(1280, 900)
        self.owner.queue_resume_saved_button = Mock()
        self.owner.queue_interruption_review = QLabel(self.owner)
        def preview(sid, mode, options, shutdown, **kwargs):
            return self.service.preview_saved(sid, self.master, run_overrides=options, **kwargs)
        def register(sid, run_id, template_id, revision):
            return self.service.mark_reviewed(sid, run_id, template_id, expected_revision=revision)
        self.owner.controller = NS(list_saved_queues=self.service.list_saved,
            preview_saved_queue=Mock(side_effect=preview), mark_saved_queue_reviewed=Mock(side_effect=register))
        self.jobs = []
        def capture(owner, dialog, name, execute, success, **kwargs):
            self.jobs.append((execute, success, kwargs.get('removed')))
        self.job_patch = patch.object(MainWindow, '_saved_queue_job', capture)
        self.state_patch = patch.object(MainWindow, '_resume_ui_state', return_value=(True, ''))
        self.job_patch.start(); self.state_patch.start()
        self.addCleanup(self.job_patch.stop); self.addCleanup(self.state_patch.stop)
        self.addCleanup(self.dispose)
        MainWindow._open_saved_queue(self.owner)
        self.dialog = self.owner._interruption_resume_dialog
        self.complete_job()

    def dispose(self):
        self.dialog.set_busy(False); self.dialog.reject(); self.dialog.deleteLater()
        self.owner.deleteLater(); self.app.processEvents()

    def complete_job(self):
        execute, success, removed = self.jobs.pop(0)
        success(execute(None))
        if removed: removed()

    def select_view(self):
        self.dialog.snapshots.setCurrentRow(0); self.complete_job()
        return self.dialog._view

    def test_review_dispatch_preserves_target_revision_and_both_captions_after_readback(self):
        view = self.select_view()
        self.assertEqual(self.owner.queue_interruption_review._compact_review_status.text(), '待登记')
        self.dialog.tabs.setCurrentIndex(1)
        self.dialog.review_button.click(); self.complete_job()
        self.owner.controller.mark_saved_queue_reviewed.assert_called_once_with(
            self.snapshot.snapshot_id, self.snapshot.source_run_id, view.plan.position.current_template_id, view.revision)
        self.assertEqual(self.owner.queue_interruption_review.text(), '所选快照人工复核状态待核对。')
        self.complete_job()
        self.assertEqual(self.owner.queue_interruption_review._compact_review_status.text(), '已登记')
        self.assertIn('原中断作品已登记人工复核；不代表作品齐全。', self.dialog.position.text())
        self.assertIn('人工复核：已登记', self.dialog.history.toPlainText())
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.dialog.review_button.click()
        self.assertEqual(self.owner.controller.mark_saved_queue_reviewed.call_count, 1)
        self.assertEqual(self.store.revision(self.snapshot.snapshot_id), view.revision + 1)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_filter_invalidation_clears_queue_caption_and_late_checked_payload_cannot_restore_it(self):
        view = self.select_view()
        self.service.mark_reviewed(self.snapshot.snapshot_id, self.snapshot.source_run_id,
            view.plan.position.current_template_id, expected_revision=view.revision)
        self.dialog._request_preview(); self.complete_job()
        self.assertEqual(self.owner.queue_interruption_review._compact_review_status.text(), '已登记')
        self.dialog._request_preview()
        self.assertEqual(self.owner.queue_interruption_review.text(), '所选快照人工复核状态待核对。')
        self.dialog.search.setText('no-synthetic-match'); self.complete_job()
        self.assertIsNone(self.dialog._view); self.assertIsNone(self.dialog.selection.selected_id)
        self.assertEqual(self.owner.queue_interruption_review.text(), '所选快照人工复核状态待核对。')
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertEqual(self.dialog.history.toPlainText(), '')

    def test_queue_review_emphasis_tracks_theme_after_child_dialog_is_destroyed(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtGui import QPalette
        from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode
        from douk_manager.ui.theme.tokens import PageColors
        from shiboken6 import isValid
        self.dialog.reject(); self.dialog.deleteLater(); self.app.processEvents()
        self.owner._interruption_resume_dialog = None
        self.owner._modern_theme = ThemeManager(parent=self.owner)
        MainWindow._open_saved_queue(self.owner)
        self.dialog = self.owner._interruption_resume_dialog; self.complete_job()
        view = self.select_view(); label = self.owner.queue_interruption_review
        status = label._compact_review_status
        self.assertEqual(status.text(), '待登记'); self.assertEqual(status.font().pixelSize(), 20)
        self.assertEqual(status.font().weight(), 600)
        self.assertEqual(label.font().pixelSize(), 12); self.assertEqual(label.font().weight(), 400)
        self.assertEqual(status.palette().color(QPalette.ColorRole.WindowText).name(), PageColors.WARNING_TEXT.lower())
        self.service.mark_reviewed(self.snapshot.snapshot_id, self.snapshot.source_run_id,
            view.plan.position.current_template_id, expected_revision=view.revision)
        self.dialog._request_preview(); self.complete_job()
        self.assertEqual(status.text(), '已登记')
        self.assertEqual(label.property('manualReviewState'), 'checked')
        closed = self.dialog
        try:
            closed.reject(); closed.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertFalse(isValid(closed))
            for mode, color in ((ThemeMode.DARK, PageColors.SUCCESS_DARK_TEXT), (ThemeMode.LIGHT, PageColors.SUCCESS_TEXT)):
                self.owner._modern_theme.set_mode(mode); self.app.processEvents()
                self.assertEqual(status.palette().color(QPalette.ColorRole.WindowText).name(), color.lower())
                self.assertEqual(label.property('manualReviewState'), 'checked')
                self.assertEqual(status.text(), '已登记'); self.assertEqual(status.font().pixelSize(), 20)
                self.assertEqual(status.font().weight(), 600)
                self.assertEqual(label.font().pixelSize(), 12); self.assertEqual(label.font().weight(), 400)
        finally:
            self.owner._interruption_resume_dialog = None
            MainWindow._open_saved_queue(self.owner)
            self.dialog = self.owner._interruption_resume_dialog; self.complete_job()

    def test_compact_queue_row_reuses_original_slot_and_keeps_metadata_literal(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QVBoxLayout
        from douk_manager.ui.theme.tokens import LIGHT_THEME, DARK_THEME
        parent = QWidget(); layout = QVBoxLayout(parent)
        before, label, after = QLabel('before'), QLabel('original'), QLabel('after')
        for widget in (before, label, after): layout.addWidget(widget)
        try:
            text = '<b>合成文本</b> & A138'
            label.setProperty('manualReviewPosition', text)
            InterruptedQueueResumeDialog.apply_queue_review_style(label, 'pending', LIGHT_THEME)
            row = label._compact_review_row
            self.assertEqual(layout.count(), 3); self.assertIs(layout.itemAt(1).widget(), row)
            self.assertIs(label.parentWidget(), row)
            self.assertEqual(label.text(), '· ' + text)
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            InterruptedQueueResumeDialog.apply_queue_review_style(label, 'checked', DARK_THEME)
            self.assertIs(label._compact_review_row, row); self.assertEqual(layout.count(), 3)
            self.assertEqual(label._compact_review_status.text(), '已登记')
            self.assertEqual(label._compact_review_status.font().pixelSize(), 20)
            self.assertEqual(label.font().pixelSize(), 12)
            parent.resize(1080, 240); parent.show(); self.app.processEvents()
            self.assertLessEqual(row.height(), 40)
            self.assertFalse(label._compact_review_status.geometry().intersects(label.geometry()))
        finally:
            parent.close(); parent.deleteLater(); self.app.processEvents()
