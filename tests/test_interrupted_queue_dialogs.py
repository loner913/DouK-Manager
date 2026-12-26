from types import SimpleNamespace as NS
from unittest.mock import Mock
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget, QLabel
from douk_manager.core.queue_interruption_service import QueueInterruptionService, SavedQueueSummary
from douk_manager.core.interrupted_evidence import final_evidence
from douk_manager.ui.dialogs.interrupted_queue_resume import InterruptedQueueResumeDialog
from douk_manager.ui.dialogs.interrupted_queue_confirm import SaveQueueInterruptionDialog
from douk_manager.ui.pages.interrupted_queue_presentation import SaveInterruptionPreview
from douk_manager.ui.theme.tokens import DARK_THEME
from test_resume_activation import C2Fixture
from test_interrupted_evidence import summary


class BlockedSnapshotReasonDialogTests(C2Fixture):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.service = QueueInterruptionService(self.store, self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.owner = QWidget(); self.owner.resize(1360, 980)
        self.dialog = InterruptedQueueResumeDialog(self.owner); self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.dialog.set_busy(False); self.dialog.reject(); self.dialog.deleteLater()
        self.owner.deleteLater(); self.app.processEvents()

    def normal_with_bad(self, *bad):
        self.dialog.set_listings((*self.service.list_saved(), *bad))
        self.dialog.snapshots.setCurrentRow(0)
        view = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id))
        return view

    def bad(self, code, number=501, name="待核对记录"):
        from test_interrupted_queue import uid
        return SavedQueueSummary(uid(number), name, "", "REVIEW_REQUIRED", code)

    def test_three_causes_display_safe_identity_without_any_business_or_preview_signal(self):
        for code, title in (("ORIGINAL_TEMPLATE_MISSING", "原模板文件缺失"), ("GROUP_CONTENT_CHANGED", "原模板内容与保存记录不一致"), ("DUPLICATE_SNAPSHOT_ID", "快照 ID 重复")):
            with self.subTest(code=code):
                bad = self.bad(code); self.normal_with_bad(bad)
                spies = [Mock() for _ in range(4)]
                signals = (self.dialog.preview_requested, self.dialog.date_preview_requested, self.dialog.resume_requested, self.dialog.review_requested)
                for signal, spy in zip(signals, spies): signal.connect(spy)
                self.dialog.snapshots.setCurrentRow(1)
                self.assertEqual(self.dialog.blocked_title.text(), title)
                self.assertIn(bad.snapshot_id, self.dialog.identity.text())
                self.assertIsNone(self.dialog.selection.selected_id); self.assertIsNone(self.dialog._view)
                self.assertFalse(self.dialog.blocked_scroll.isHidden()); self.assertTrue(self.dialog.empty_state.isHidden())
                self.assertTrue(self.dialog.tabs.isHidden()); self.assertEqual(self.dialog.range_table.topLevelItemCount(), 0)
                self.assertIn("暂不能续跑", self.dialog.notice.text())
                self.assertFalse(self.dialog.confirm_button.isEnabled()); self.assertFalse(self.dialog.review_button.isEnabled())
                self.assertFalse(self.dialog.recheck_button.isEnabled())
                self.dialog._confirm(); self.dialog._review()
                for spy in spies: spy.assert_not_called()
                for signal, spy in zip(signals, spies): signal.disconnect(spy)

    def test_both_duplicate_items_refuse_and_count_uses_full_unfiltered_list(self):
        first = self.bad("DUPLICATE_SNAPSHOT_ID", 503, "第一条")
        second = self.bad("DUPLICATE_SNAPSHOT_ID", 503, "第二条")
        self.dialog.set_listings((first, second))
        for index in (0, 1):
            self.dialog.snapshots.setCurrentRow(index)
            self.assertIn("2 条记录", self.dialog.blocked_description.text())
            self.assertIsNone(self.dialog.selection.selected_id)
            self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.search.setText("第一条"); self.assertEqual(self.dialog.snapshots.count(), 1)
        self.dialog.snapshots.setCurrentRow(0)
        self.assertIn("2 条记录", self.dialog.blocked_description.text())
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_unknown_reason_is_neutral_and_does_not_echo_diagnostic_values(self):
        self.dialog.set_listings((self.bad("SYNTHETIC_PRIVATE_PATH"),))
        self.dialog.snapshots.setCurrentRow(0)
        self.assertIn("暂不能确定原因", self.dialog.blocked_title.text())
        self.assertNotIn("SYNTHETIC_PRIVATE", self.dialog.check_details.toPlainText())
        self.assertNotIn("SYNTHETIC_PRIVATE", self.dialog.blocked_description.text())
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_late_normal_payload_cannot_repopulate_rejected_item_then_normal_reselects(self):
        view = self.normal_with_bad(self.bad("ORIGINAL_TEMPLATE_MISSING"))
        token = self.dialog.selection.request
        self.dialog.snapshots.setCurrentRow(1)
        self.assertFalse(self.dialog.set_preview(view, token, self.snapshot.snapshot_id))
        self.assertFalse(self.dialog.set_preview(view, self.dialog.selection.request, None))
        self.assertIsNone(self.dialog._view)
        self.dialog.snapshots.setCurrentRow(0)
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id))
        self.assertIsNone(self.dialog._blocked_record)
        self.assertTrue(self.dialog.blocked_scroll.isHidden())
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_filter_refresh_and_removal_clear_diagnostics_without_selecting_a_neighbour(self):
        normal = self.service.list_saved()[0]; bad = self.bad("GROUP_CONTENT_CHANGED")
        for action in ("filter", "refresh", "remove"):
            self.dialog.search.clear(); self.dialog.set_listings((normal, bad)); self.dialog.snapshots.setCurrentRow(1)
            if action == "filter": self.dialog.search.setText(normal.snapshot_id)
            elif action == "refresh": self.dialog._refresh()
            else: self.dialog.set_listings((normal,))
            self.assertIsNone(self.dialog._blocked_record); self.assertIsNone(self.dialog.selection.selected_id)
            self.assertTrue(self.dialog.blocked_scroll.isHidden())
            self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_theme_and_compact_window_keep_reason_and_footer_readable(self):
        from PySide6.QtGui import QPalette
        from PySide6.QtTest import QTest
        from douk_manager.ui.theme.tokens import LIGHT_THEME, PageColors
        self.dialog.set_listings((self.bad("GROUP_CONTENT_CHANGED"),)); self.dialog.snapshots.setCurrentRow(0)
        self.dialog.show()
        for palette in (LIGHT_THEME, DARK_THEME):
            self.owner.resize(1080, 700)
            self.dialog._fit()
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme(); QTest.qWait(30)
            self.assertIn("内容与保存记录不一致", self.dialog.blocked_title.text())
            expected = PageColors.WARNING_TEXT if palette is LIGHT_THEME else PageColors.WARNING_DARK_TEXT
            self.assertEqual(self.dialog.blocked_footer.palette().color(QPalette.ColorRole.WindowText).name().upper(), expected.upper())
            self.assertTrue(self.dialog.rect().contains(self.dialog.confirm_button.mapTo(self.dialog, self.dialog.confirm_button.rect().bottomRight())))
            self.assertFalse(self.dialog.confirm_button.isEnabled())
            self.assertFalse(self.dialog.blocked_scroll.isHidden())

    def test_rejection_text_has_real_content_width_without_icon_overlap(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtTest import QTest
        self.dialog.show()
        for code in ("ORIGINAL_TEMPLATE_MISSING", "GROUP_CONTENT_CHANGED", "DUPLICATE_SNAPSHOT_ID"):
            self.dialog.set_listings((self.bad(code),)); self.dialog.snapshots.setCurrentRow(0)
            for size in ((1440, 980), (1080, 700)):
                self.owner.resize(*size); self.dialog._fit(); QTest.qWait(30)
                title, description = self.dialog.blocked_title, self.dialog.blocked_description
                self.assertGreaterEqual(title.width(), title.fontMetrics().horizontalAdvance(title.text()))
                bounds = description.fontMetrics().boundingRect(QRect(0, 0, description.width(), 2000), int(Qt.TextFlag.TextWordWrap), description.text())
                self.assertGreaterEqual(description.height(), bounds.height())
                footer = self.dialog.blocked_footer
                self.assertGreaterEqual(footer.width(), footer.fontMetrics().horizontalAdvance(footer.text()))
                title_rect = QRect(title.mapTo(self.dialog.blocked_card, QPoint()), title.size())
                mark_rect = QRect(self.dialog.blocked_mark.mapTo(self.dialog.blocked_card, QPoint()), self.dialog.blocked_mark.size())
                self.assertFalse(title_rect.intersects(mark_rect))
                self.assertEqual(self.dialog.blocked_scroll.horizontalScrollBar().maximum(), 0)


class ManualReviewCaptionTests(C2Fixture):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.service = QueueInterruptionService(self.store, self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.owner = QWidget(); self.owner.resize(1280, 900)
        self.dialog = InterruptedQueueResumeDialog(self.owner); self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.dialog.set_busy(False); self.dialog.reject(); self.dialog.deleteLater()
        self.owner.deleteLater(); self.app.processEvents()

    def selected(self):
        self.dialog.set_listings(self.service.list_saved()); self.dialog.snapshots.setCurrentRow(0)
        view = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id))
        return view

    def test_unreviewed_and_checked_after_real_event_readback_keep_same_position(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import position_text
        view = self.selected(); position = position_text(view)
        self.assertIn('中断作品需人工复核', self.dialog.position.text())
        self.assertTrue(self.dialog.review_button.isEnabled())
        self.service.mark_reviewed(self.snapshot.snapshot_id, self.snapshot.source_run_id,
            view.plan.position.current_template_id, expected_revision=view.revision)
        fresh = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.assertTrue(self.dialog.set_preview(fresh, self.dialog.selection.request, self.snapshot.snapshot_id))
        self.assertEqual(fresh.revision, view.revision + 1)
        self.assertIn(position, self.dialog.position.text())
        self.assertIn('原中断作品已登记人工复核；不代表作品齐全。', self.dialog.position.text())
        self.assertNotIn('中断作品需人工复核', self.dialog.position.text())
        self.assertIn('人工复核：已登记', self.dialog.history.toPlainText())
        self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_other_run_template_kind_or_status_never_claims_current_target_checked(self):
        from dataclasses import replace
        from douk_manager.core.interrupted_queue import RuntimeEvent
        from test_interrupted_queue import uid
        view = self.selected(); target = view.plan.position.current_template_id
        events = (RuntimeEvent('MANUAL_REVIEW', uid(999), 'CHECKED', target),
                  RuntimeEvent('MANUAL_REVIEW', self.snapshot.source_run_id, 'CHECKED', self.snapshot.templates[1].template_id),
                  NS(kind='RUN_STATUS', run_id=self.snapshot.source_run_id, status='CHECKED', template_id=target),
                  NS(kind='MANUAL_REVIEW', run_id=self.snapshot.source_run_id, status='UNCHECKED', template_id=target))
        for event in events:
            with self.subTest(kind=event.kind, run=event.run_id, template=event.template_id, status=event.status):
                current = replace(view, events=(event,))
                self.assertTrue(self.dialog.set_preview(current, self.dialog.selection.request, self.snapshot.snapshot_id))
                self.assertIn('中断作品需人工复核', self.dialog.position.text())
                self.assertNotIn('原中断作品已登记', self.dialog.position.text())
                self.assertTrue(self.dialog.review_button.isEnabled())

    def test_invalidated_checked_preview_withdraws_status_and_rejects_late_payload(self):
        from dataclasses import replace
        from douk_manager.core.interrupted_queue import RuntimeEvent
        view = self.selected()
        checked = replace(view, events=(RuntimeEvent('MANUAL_REVIEW', self.snapshot.source_run_id,
            'CHECKED', view.plan.position.current_template_id),))
        notifications = []; self.dialog.review_status_changed.connect(notifications.append)
        token = self.dialog.selection.request
        self.assertTrue(self.dialog.set_preview(checked, token, self.snapshot.snapshot_id))
        self.assertIs(notifications[-1], checked)
        self.dialog.mode.setCurrentIndex(2)
        self.assertIsNone(notifications[-1]); self.assertIsNone(self.dialog._view)
        self.assertNotIn('已登记人工复核', self.dialog.position.text())
        self.assertFalse(self.dialog.review_button.isEnabled())
        count = len(notifications)
        self.assertFalse(self.dialog.set_preview(checked, token, self.snapshot.snapshot_id))
        self.assertEqual(len(notifications), count)
        self.dialog.search.setText('no-synthetic-match')
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertIsNone(notifications[-1])

    def test_same_name_snapshot_and_same_a_number_do_not_share_review_status(self):
        from dataclasses import replace
        from test_interrupted_queue import uid
        view = self.selected()
        self.service.mark_reviewed(self.snapshot.snapshot_id, self.snapshot.source_run_id,
            view.plan.position.current_template_id, expected_revision=view.revision)
        other = replace(self.snapshot, snapshot_id=uid(900), original_queue_id=uid(901), source_run_id=uid(902))
        self.store.capture_snapshot(other)
        self.store.publish_final_evidence(other.snapshot_id, final_evidence(other,
            current_template_id=other.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.dialog.set_listings(self.service.list_saved())
        for sid, registered in ((self.snapshot.snapshot_id, True), (other.snapshot_id, False), (self.snapshot.snapshot_id, True)):
            index = next(i for i in range(self.dialog.snapshots.count())
                         if self.dialog.snapshots.item(i).data(Qt.ItemDataRole.UserRole) == sid)
            self.dialog.snapshots.setCurrentRow(index)
            fresh = self.service.preview_saved(sid, self.master)
            self.assertTrue(self.dialog.set_preview(fresh, self.dialog.selection.request, sid))
            self.assertEqual('已登记人工复核' in self.dialog.position.text(), registered)
            self.assertEqual(self.dialog.review_button.isEnabled(), not registered)
            self.assertEqual(self.dialog.selection.selected_id, sid)
        self.assertEqual(self.store.revision(other.snapshot_id), 0)

    def test_review_emphasis_has_distinct_readable_theme_colors_and_clears_to_neutral(self):
        from dataclasses import replace
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QPalette
        from douk_manager.core.interrupted_queue import RuntimeEvent
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        from test_phase3_dark_color_scope import contrast
        view = self.selected()
        checked = replace(view, events=(RuntimeEvent('MANUAL_REVIEW', self.snapshot.source_run_id,
            'CHECKED', view.plan.position.current_template_id),))
        self.dialog.show(); self.app.processEvents()
        for palette in (LIGHT_THEME, DARK_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme()
            colors = []
            for current, state, caption in ((view,'pending','待登记'), (checked,'checked','已登记')):
                self.assertTrue(self.dialog.set_preview(current, self.dialog.selection.request, self.snapshot.snapshot_id))
                self.app.processEvents()
                label = self.dialog.review_status
                foreground = label.palette().color(QPalette.ColorRole.WindowText).name()
                parent = label.parentWidget()
                image = parent.grab().toImage()
                point = label.mapTo(parent, QPoint(label.width()+3, 1))
                background = image.pixelColor(point).name()
                self.assertEqual(label.property('manualReviewState'), state)
                self.assertEqual(label.text(), caption)
                self.assertEqual(label.font().pixelSize(), 20)
                self.assertEqual(label.font().weight(), 600)
                self.assertEqual(self.dialog.position.font().pixelSize(), 12)
                self.assertEqual(self.dialog.position.font().weight(), 400)
                self.assertIn('background:transparent', label.styleSheet())
                self.assertIn('border:none', label.styleSheet())
                self.assertGreaterEqual(contrast(foreground, background), 4.5)
                colors.append((foreground, background))
            self.assertNotEqual(colors[0][0], colors[1][0])
            self.assertEqual(colors[0][1], colors[1][1])
            self.dialog._clear('当前来源待重新核对')
            self.app.processEvents()
            self.assertEqual(self.dialog.review_status.property('manualReviewState'), 'unknown')
            self.assertFalse(self.dialog.review_button.isEnabled())
            self.assertNotIn('【已登记】', self.dialog.position.text())
            self.assertEqual(self.dialog.review_status.text(), '待核对')
            self.assertEqual(self.dialog.review_status.font().pixelSize(), 12)
            self.assertEqual(self.dialog.review_status.palette().color(QPalette.ColorRole.WindowText).name(),
                             palette.text_secondary.lower())

    def test_compact_status_follows_heading_without_overlap_at_existing_window_widths(self):
        from PySide6.QtCore import QPoint, QRect
        view = self.selected(); self.dialog.show()
        for width in (1080, 1280):
            self.owner.resize(width, 900); self.dialog._fit()
            self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id)
            self.app.processEvents()
            title, status = self.dialog.headline, self.dialog.review_status
            self.assertIs(title.parentWidget(), status.parentWidget())
            self.assertTrue(status.isVisible())
            self.assertEqual(status.x() - title.geometry().right() - 1, 12)
            self.assertGreaterEqual(status.width(), status.fontMetrics().horizontalAdvance(status.text()))
            self.assertTrue(self.dialog.rect().contains(QRect(status.mapTo(self.dialog, QPoint()), status.size())))
            self.assertEqual(status.font().pixelSize(), 20)
            self.assertEqual(self.dialog.position.font().pixelSize(), 12)
            self.assertIn('不代表作品齐全', self.dialog.position.text())


class ResumeDateDialogTests(C2Fixture):
    def test_date_captions_and_local_chevrons_remain_visible_in_small_window(self):
        from test_resume_dates import custom_dates
        tid = self.view.plan.templates[0].template_id
        self.dialog._date_draft = {tid: custom_dates()}
        view = self.service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules=self.dialog._date_draft)
        self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id)
        self.owner.resize(1080, 700); self.dialog.show(); self.dialog.date_toggle.setChecked(True); self.app.processEvents()
        card = self.dialog.date_cards[tid]
        for key, caption in (("earliest", "最早日期"), ("latest", "最晚日期")):
            label = card['fields'][key]['label']
            self.assertEqual(label.text(), caption)
            self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(caption))
            self.assertTrue(card['fields'][key]['operation']._date_chevron.isVisible())
        self.assertTrue(card['source']._date_chevron.isVisible())
        self.assertIn('dateChanged="true"]:focus', self.dialog.styleSheet())

    def test_header_rich_text_and_counts_keep_readable_width_in_small_window(self):
        self.owner.resize(1080, 700); self.dialog.show(); self.app.processEvents()
        self.dialog.tabs.widget(0).ensureWidgetVisible(self.dialog.date_toggle); self.app.processEvents()
        self.assertEqual(self.dialog.date_brief.textFormat(), Qt.TextFormat.RichText)
        self.assertGreaterEqual(self.dialog.date_summary.width(), 100)
        self.assertGreaterEqual(self.dialog.date_brief.width(), 100)
        self.assertFalse(self.dialog.date_help_popup.isVisible())

    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.service = QueueInterruptionService(self.store, self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.owner = QWidget(); self.owner.resize(1280, 900)
        self.dialog = InterruptedQueueResumeDialog(self.owner); self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)
        self.dialog.set_listings(self.service.list_saved()); self.dialog.snapshots.setCurrentRow(0)
        self.view = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.dialog.set_preview(self.view, self.dialog.selection.request, self.snapshot.snapshot_id)

    def dispose(self):
        self.dialog.set_busy(False); self.dialog.reject(); self.dialog.deleteLater()
        self.owner.close(); self.owner.deleteLater(); self.app.processEvents()

    def apply_request(self, request):
        sid, mode, options, shutdown, dates, token = request
        view = self.service.preview_saved(sid, self.master, run_overrides=options, date_rules=dates)
        self.assertTrue(self.dialog.set_preview(view, token, sid))
        return view

    def test_date_original_is_collapsed_and_current_source_emits_exact_closed_identity(self):
        self.assertFalse(self.dialog.date_toggle.isChecked())
        tid = self.view.plan.templates[0].template_id
        self.assertIn("2020/01/01 至", self.dialog.date_cards[tid]["impact"].text())
        for row in self.master["accounts_urls"]: row.update(earliest="2026/10/01", latest="")
        calls = []; self.dialog.date_preview_requested.connect(lambda *args: calls.append(args))
        self.dialog.date_cards[tid]["source"].setCurrentIndex(1)
        self.assertIsNone(self.dialog._view); self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertEqual(calls[-1][0], self.snapshot.snapshot_id)
        self.assertEqual(calls[-1][4], {tid: dict(source="current")})
        fresh = self.apply_request(calls[-1])
        self.assertIn("2026/10/01 至", self.dialog.date_cards[tid]["impact"].text())
        for number in fresh.plan.templates[0].numbers:
            self.assertEqual(fresh.plan.templates[0].configuration()["accounts_urls"][number - 1]["earliest"], "2026/10/01")
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_invalid_draft_keeps_controls_and_rejects_old_preview_until_fresh_confirmation(self):
        from test_resume_dates import custom_dates
        tid = self.view.plan.templates[0].template_id
        self.dialog._date_draft = {tid: custom_dates()}
        view = self.service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules=self.dialog._date_draft)
        self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id)
        token = self.dialog.selection.request
        field = self.dialog.date_cards[tid]["fields"]["earliest"]["value"]
        field.setText("2026/02/30"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        self.assertEqual(field.text(), "2026/02/30")
        self.assertTrue(field.property("dateInvalid")); self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertFalse(self.dialog.set_preview(view, token, self.snapshot.snapshot_id))
        self.assertIn("日期无效", self.dialog.notice.text())
        requests = []; accepted = []
        self.dialog.date_preview_requested.connect(lambda *args: requests.append(args))
        self.dialog.resume_requested.connect(lambda *args: accepted.append(args))
        field.setText("2026/10/02"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        fresh = self.apply_request(requests[-1]); self.dialog.confirm_button.click()
        self.assertIs(accepted[-1][0], fresh)
        self.assertEqual(accepted[-1][0].revision, self.store.revision(self.snapshot.snapshot_id))
        self.assertEqual(self.dialog._date_draft[tid]["earliest"]["value"], "2026/10/02")

    def test_readonly_account_list_filter_never_changes_date_scope_or_rules(self):
        self.dialog.date_details_toggle.setChecked(True)
        count = len(self.dialog._date_rows)
        rules = dict(self.dialog._date_draft)
        template = self.view.plan.templates[-1]
        self.dialog.date_list_filter.setCurrentIndex(self.dialog.date_list_filter.findData(template.template_id))
        self.assertEqual(self.dialog.date_table.topLevelItemCount(), len(template.numbers))
        for index, number in enumerate(template.numbers):
            item = self.dialog.date_table.topLevelItem(index)
            self.assertEqual(item.data(0, Qt.ItemDataRole.UserRole), (template.template_id, number))
            self.assertIn(f"A{number}", item.text(0))
        self.assertEqual(len(self.dialog._date_rows), count)
        self.assertEqual(self.dialog._date_draft, rules)

    def test_source_error_keeps_draft_editor_but_not_valid_scope_or_confirmation(self):
        tid = self.view.plan.templates[0].template_id
        self.dialog.date_cards[tid]["source"].setCurrentIndex(1)
        self.dialog.show_error("日期来源待重新核对")
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertIn(tid, self.dialog.date_cards)
        self.assertIn("待核对", self.dialog.date_cards[tid]["fields"]["earliest"]["value"].text())
        self.assertFalse(self.dialog._date_rows)
        self.dialog.search.setText("synthetic-no-match")
        self.assertFalse(self.dialog._date_draft)

    def test_light_dark_help_overlay_and_minimum_footer_are_reachable_without_new_confirmation(self):
        from PySide6.QtTest import QTest
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        for palette in (LIGHT_THEME, DARK_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme()
            self.owner.resize(1080, 700); self.dialog.show(); self.app.processEvents()
            scroll = self.dialog.tabs.widget(0)
            scroll.ensureWidgetVisible(self.dialog.date_toggle); self.app.processEvents()
            checked = self.dialog.date_toggle.isChecked(); self.dialog.date_help.click(); self.app.processEvents()
            self.assertEqual(self.dialog.date_toggle.isChecked(), checked)
            self.assertTrue(self.dialog.date_help_popup.isVisible())
            self.assertTrue(self.dialog.rect().contains(self.dialog.date_help_popup.geometry()))
            self.assertIn("作品发布日期", self.dialog.date_help_text.text())
            self.assertIn("不提供单账号", self.dialog.date_help_text.text())
            QTest.keyClick(self.dialog, Qt.Key.Key_Escape)
            self.assertFalse(self.dialog.date_help_popup.isVisible()); self.assertTrue(self.dialog.isVisible())
            self.assertTrue(self.dialog.rect().contains(self.dialog.confirm_button.geometry()))



class InterruptedQueueDialogTests(C2Fixture):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.service=QueueInterruptionService(self.store,self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id,final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id,summary=summary(),engine_stopped=True))
        self.owner=QWidget();self.owner.resize(1280,900)
        self.dialog=InterruptedQueueResumeDialog(self.owner)
        self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.dialog.set_busy(False);self.dialog.reject();self.dialog.deleteLater();self.owner.close();self.owner.deleteLater()
        self.app.processEvents()

    def selected(self):
        self.dialog.set_listings(self.service.list_saved())
        self.dialog.snapshots.setCurrentRow(0)
        sid=self.snapshot.snapshot_id
        view=self.service.preview_saved(sid,self.master)
        self.dialog.set_preview(view,self.dialog.selection.request,sid)
        return view

    def test_no_default_selection_and_full_UUID_in_preview(self):
        self.dialog.set_listings(self.service.list_saved())
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.selected()
        self.assertIn(self.snapshot.snapshot_id,self.dialog.identity.text())
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_reorder_retains_identity_filter_hidden_clears_all_targets(self):
        view=self.selected()
        extra=SavedQueueSummary("other","同名合成模板.json","2026","SAVED")
        self.dialog.set_listings((extra,)+self.service.list_saved())
        self.assertEqual(self.dialog.selection.selected_id,self.snapshot.snapshot_id)
        self.dialog.set_preview(view,self.dialog.selection.request,self.snapshot.snapshot_id)
        self.dialog.search.setText("no-matching-synthetic-record")
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertIsNone(self.dialog._view)
        self.assertEqual(self.dialog.history.toPlainText(),"")
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_late_callback_same_or_other_snapshot_cannot_restore_old_confirmation(self):
        view=self.selected();old=self.dialog.selection.request
        self.dialog._request_preview()
        self.assertFalse(self.dialog.set_preview(view,old,self.snapshot.snapshot_id))
        self.assertFalse(self.dialog.set_preview(view,self.dialog.selection.request,"other"))
        self.assertIsNone(self.dialog._view)

    def test_pending_requires_explicit_checkbox_and_exact_view_is_emitted(self):
        self.master["accounts_urls"][0]["enable"]=False
        view=self.selected()
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.accept_pending.setChecked(True)
        self.assertTrue(self.dialog.confirm_button.isEnabled())
        calls=[];self.dialog.resume_requested.connect(lambda v,a:calls.append((v,a)))
        self.dialog.confirm_button.click();self.dialog.confirm_button.click()
        self.assertEqual(len(calls),1);self.assertIs(calls[0][0],view);self.assertTrue(calls[0][1])
        self.assertTrue(self.dialog._busy)

    def test_preparing_locks_close_selection_and_settings_then_unlocks(self):
        self.selected();self.dialog.show();self.app.processEvents()
        self.dialog.set_busy(True);self.dialog.reject()
        self.assertTrue(self.dialog.isVisible())
        for w in (self.dialog.snapshots,self.dialog.search,self.dialog.mode,self.dialog.shutdown,self.dialog.no_button):
            self.assertFalse(w.isEnabled())
        self.dialog.set_busy(False);self.dialog.reject()
        self.assertFalse(self.dialog.isVisible())

    def test_review_captures_snapshot_run_template_revision_without_business_execution(self):
        view=self.selected();calls=[]
        self.dialog.review_requested.connect(lambda *args:calls.append(args))
        self.dialog.review_button.click()
        self.assertEqual(calls,[(self.snapshot.snapshot_id,self.snapshot.source_run_id,
            self.snapshot.templates[0].template_id,view.revision)])

    def test_readonly_and_busy_states_keep_history_but_disable_writes(self):
        self.selected();self.dialog.set_runtime_state(False,"当前下载尚未结束")
        self.assertFalse(self.dialog.confirm_button.isEnabled());self.assertFalse(self.dialog.review_button.isEnabled())
        self.assertIn("尚未结束",self.dialog.notice.text())
        self.assertIn("人工复核",self.dialog.history.toPlainText())

    def test_parameter_modes_emit_per_template_draft_and_default_shutdown_off(self):
        self.selected();calls=[]
        self.dialog.preview_requested.connect(lambda *args:calls.append(args))
        self.dialog.mode.setCurrentIndex(2)
        self.assertEqual(calls[-1][1],"custom")
        self.assertIn(self.snapshot.templates[0].template_id,calls[-1][2])
        self.assertFalse(calls[-1][3]);self.assertIsNone(self.dialog._view)

    def test_save_confirmation_safe_default_revalidates_generation(self):
        value=[SaveInterruptionPreview("one","合成模板",True)]
        dialog=SaveQueueInterruptionDialog(self.owner,lambda:value[0])
        try:
            self.assertTrue(dialog.no_button.isDefault())
            value[0]=SaveInterruptionPreview("two","其他合成模板",True)
            dialog._request_cancel();self.assertFalse(dialog.save_requested)
            dialog._request_cancel();self.assertTrue(dialog.save_requested)
        finally:dialog.deleteLater();self.app.processEvents()

    def test_light_dark_have_real_tokens_and_plain_text_identity(self):
        self.selected()
        self.dialog._theme=NS(palette=DARK_THEME)
        self.dialog._apply_theme()
        self.assertIn("#3B2B12",self.dialog.styleSheet())
        self.assertEqual(self.dialog.identity.textFormat(),Qt.TextFormat.PlainText)

    def test_zero_runnable_accounts_never_enables_empty_start(self):
        for account in self.master["accounts_urls"]:account["enable"]=False
        view=self.selected()
        self.assertFalse(view.plan.templates)
        self.assertTrue(view.plan.pending)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertIn("空任务",self.dialog.notice.text())

    def test_real_title_and_short_ID_fit_without_collapsing_header(self):
        self.selected();self.dialog.show();self.app.processEvents()
        title=self.dialog.findChild(QLabel,"resumeTitle")
        self.assertGreater(title.width(),150)
        self.assertLess(title.height(),80)
        self.assertLess(self.dialog.close_button.y(),80)
        self.assertIn(self.snapshot.snapshot_id[-12:],self.dialog.snapshots.currentItem().text())
        self.assertNotIn(self.snapshot.snapshot_id,self.dialog.snapshots.currentItem().text())
        self.assertIn(self.snapshot.snapshot_id,self.dialog.identity.text())

    def test_actual_panel_paints_opaque_theme_surface_in_light_and_dark(self):
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        self.selected();self.dialog.show();self.app.processEvents()
        for palette in (LIGHT_THEME,DARK_THEME):
            self.dialog._theme=NS(palette=palette);self.dialog._apply_theme();self.app.processEvents()
            image=self.dialog.grab().toImage()
            color=image.pixelColor(image.width()//2,8)
            self.assertEqual(color.alpha(),255)
            self.assertEqual(color.name().upper(),palette.surface.upper())
            self.dialog.tabs.setCurrentIndex(1);self.app.processEvents()
            history_pixel=self.dialog.history.parentWidget().grab().toImage().pixelColor(3,3)
            self.assertEqual(history_pixel.alpha(),255)
            self.assertEqual(history_pixel.name().upper(),palette.surface.upper())

    def test_polished_preview_keeps_beijing_time_full_identity_and_plan_metrics(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import snapshot_time_text
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        view = self.selected()
        self.dialog.show(); self.app.processEvents()
        for palette in (LIGHT_THEME, DARK_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme(); self.app.processEvents()
            self.assertIn(snapshot_time_text(view.snapshot.created_at), self.dialog.identity.text())
            self.assertNotIn("UTC", self.dialog.identity.text())
            self.assertIn(view.snapshot.snapshot_id, self.dialog.identity.text())
            self.assertIn(f"A{view.plan.templates[0].numbers[0]}", self.dialog.headline.text())
            expected = (sum(len(t.numbers) for t in view.plan.templates), len(view.plan.pending), len(view.plan.templates))
            self.assertEqual(tuple(label.text() for label in self.dialog.metric_values), tuple(map(str, expected)))
            item = self.dialog.snapshots.currentItem()
            self.assertEqual(item.data(Qt.ItemDataRole.UserRole), view.snapshot.snapshot_id)
            self.assertIn(snapshot_time_text(view.snapshot.created_at), item.text())
            self.assertNotIn("+08:00", item.toolTip())
            self.assertGreaterEqual(self.dialog.snapshots.sizeHintForRow(0), 132)

    def test_unresolved_plan_does_not_present_invented_start_or_zero_metrics(self):
        from dataclasses import replace
        view = self.selected()
        unresolved = replace(view, plan=replace(view.plan, review_reason="UNKNOWN_POSITION"))
        self.assertTrue(self.dialog.set_preview(unresolved, self.dialog.selection.request, view.snapshot.snapshot_id))
        self.assertIn("暂不能确定", self.dialog.headline.text())
        self.assertEqual([label.text() for label in self.dialog.metric_values], ["—", "—", "—"])
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertTrue(self.dialog.range_table.isHidden())

    def test_icon_wells_stay_inside_cards_and_clear_the_title_at_both_widths(self):
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        self.selected(); self.dialog.show(); self.app.processEvents()
        for size in ((1280,900),(1080,700)):
            self.owner.resize(*size); self.app.processEvents()
            for palette in (LIGHT_THEME, DARK_THEME):
                self.dialog._theme = NS(palette=palette); self.dialog._apply_theme(); self.app.processEvents()
                title = self.dialog.findChild(QLabel, "resumeTitle")
                mark = self.dialog.title_mark
                self.assertLess(mark.mapTo(self.dialog,mark.rect().topRight()).x(),title.mapTo(self.dialog,title.rect().topLeft()).x())
                for card, icon in zip(self.dialog.metric_cards,self.dialog.metric_marks):
                    self.assertTrue(card.rect().contains(icon.mapTo(card,icon.rect().topLeft())))
                    self.assertTrue(card.rect().contains(icon.mapTo(card,icon.rect().bottomRight())))

    def test_history_shows_current_uncertainty_separately_and_scrolls_at_small_height(self):
        from dataclasses import replace
        from PySide6.QtWidgets import QScrollArea
        view = self.selected()
        states = ((('queue',None,'index'),'UNCERTAIN'),)
        changed = replace(view,post_states=states)
        self.assertTrue(self.dialog.set_preview(changed,self.dialog.selection.request,view.snapshot.snapshot_id))
        self.owner.resize(1080,700); self.dialog.show(); self.dialog.tabs.setCurrentIndex(1); self.app.processEvents()
        self.assertIn("结果待核对",self.dialog.history_current.text())
        self.assertEqual(changed.post_states,states)
        self.assertIsInstance(self.dialog.tabs.widget(1),QScrollArea)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertLessEqual(self.dialog.height(),620)

    def test_check_summary_tracks_current_request_error_and_selection_clear(self):
        view=self.selected()
        self.assertIn("核对完成",self.dialog.notice.text())
        self.assertIn("快照资料可读",[label.text() for label in self.dialog.check_chips])
        request=self.dialog.selection.request
        self.dialog._request_preview()
        self.assertIsNone(self.dialog._view)
        self.assertIn("正在核对",self.dialog.notice.text())
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertNotIn("快照资料可读",[label.text() for label in self.dialog.check_chips])
        self.assertFalse(self.dialog.set_preview(view,request,self.snapshot.snapshot_id))
        self.dialog.show_error("合成读取失败，原记录保留")
        self.assertIn("合成读取失败",self.dialog.notice.text())
        self.assertEqual(self.dialog.check_panel.property("tone"),"danger")
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.search.setText("no-synthetic-match")
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertNotIn("快照资料可读",[label.text() for label in self.dialog.check_chips])

    def test_check_details_and_mode_changes_keep_the_exact_confirmation_object(self):
        view=self.selected()
        self.dialog.check_toggle.setChecked(True)
        self.assertFalse(self.dialog.check_details.isHidden())
        self.assertIn("确认后的步骤",self.dialog.check_details.toPlainText())
        self.assertIn("不代表全部下载参数",self.dialog.check_details.toPlainText())
        self.assertIs(self.dialog._view,view)
        calls=[];self.dialog.resume_requested.connect(lambda *args:calls.append(args))
        self.dialog._confirm()
        self.assertEqual(calls,[(view,False)])
        self.assertIn("准备",self.dialog.notice.text())
        self.assertNotIn("快照资料可读",[label.text() for label in self.dialog.check_chips])
        self.dialog.set_busy(False)
        self.dialog.mode.setCurrentIndex(2)
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.assertIn("等待本次完整结果",[label.text() for label in self.dialog.check_chips])

    def test_combo_arrow_is_local_non_intercepting_and_keyboard_keeps_mode_signal(self):
        from PySide6.QtTest import QTest
        view=self.selected();self.dialog.show();self.app.processEvents()
        glyph=self.dialog._mode_chevron
        self.assertIs(glyph.parentWidget(),self.dialog.mode)
        self.assertTrue(glyph.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(glyph.focusPolicy(),Qt.FocusPolicy.NoFocus)
        self.assertTrue(self.dialog.mode.rect().contains(glyph.geometry()))
        requests=[];self.dialog.preview_requested.connect(lambda *args:requests.append(args))
        self.dialog.mode.setFocus();QTest.keyClick(self.dialog.mode,Qt.Key.Key_Down)
        self.assertEqual(self.dialog.mode.currentData(),"current")
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0][0],view.snapshot.snapshot_id)
        self.assertEqual(requests[0][1],"current")
        self.assertEqual(requests[0][-1],self.dialog.selection.request)
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_local_scrollbars_keep_real_ranges_and_thumb_navigation_in_both_themes(self):
        from PySide6.QtWidgets import QScrollBar,QScrollArea,QStyle,QStyleOptionSlider
        from PySide6.QtTest import QTest
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        self.selected();self.owner.resize(1080,700);self.dialog.show()
        self.dialog.check_toggle.setChecked(True);self.app.processEvents()
        area=self.dialog.tabs.widget(0)
        self.assertIsInstance(area,QScrollArea)
        for palette in (LIGHT_THEME,DARK_THEME):
            self.dialog._theme=NS(palette=palette);self.dialog._apply_theme();self.app.processEvents()
            QTest.qWait(40)
            vertical=area.verticalScrollBar()
            self.assertIsInstance(vertical,QScrollBar)
            self.assertGreater(vertical.maximum(),0)
            vertical.setValue(vertical.maximum())
            self.assertEqual(vertical.value(),vertical.maximum())
            self.assertLessEqual(vertical.width(),11)
            option=QStyleOptionSlider();vertical.initStyleOption(option)
            for part in (QStyle.SubControl.SC_ScrollBarAddLine,QStyle.SubControl.SC_ScrollBarSubLine):
                self.assertEqual(vertical.style().subControlRect(QStyle.ComplexControl.CC_ScrollBar,option,part,vertical).height(),0)
            self.assertLessEqual(self.dialog.height(),620)
            self.assertTrue(self.dialog.rect().contains(self.dialog.confirm_button.mapTo(self.dialog,self.dialog.confirm_button.rect().bottomRight())))

    def test_loading_and_error_empty_body_respects_retained_selected_identity(self):
        self.selected();sid=self.dialog.selection.selected_id
        self.dialog._request_preview()
        self.assertEqual(self.dialog.selection.selected_id,sid)
        self.assertIn("正在核对",self.dialog.empty_title.text())
        self.assertTrue(self.dialog.empty_steps.isHidden())
        self.dialog.show_error("合成读取失败，原记录保留")
        self.assertEqual(self.dialog.selection.selected_id,sid)
        self.assertIn("暂时不能展示",self.dialog.empty_title.text())
        self.assertIn("当前选中的快照",self.dialog.empty_hint.text())
        self.assertTrue(self.dialog.empty_steps.isHidden())
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_error_details_fit_content_and_tone_without_losing_footer_in_either_theme(self):
        from PySide6.QtTest import QTest
        from PySide6.QtGui import QPalette
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        self.selected();self.dialog.show_error("合成读取失败，原记录保留")
        self.dialog.show()
        for size in ((1280,900),(1080,700)):
            self.owner.resize(*size)
            for palette in (LIGHT_THEME,DARK_THEME):
                self.dialog._theme=NS(palette=palette);self.dialog._apply_theme();QTest.qWait(40)
                self.assertTrue(self.dialog.check_toggle.isChecked())
                self.assertLessEqual(self.dialog.check_details.height(),90)
                expected=palette.danger_fg if palette is LIGHT_THEME else '#FF7182'
                self.assertEqual(self.dialog.notice.palette().color(QPalette.ColorRole.WindowText).name().upper(),expected.upper())
                self.assertTrue(self.dialog.rect().contains(self.dialog.no_button.mapTo(self.dialog,self.dialog.no_button.rect().bottomRight())))
                self.assertFalse(self.dialog.confirm_button.isEnabled())

    def _parameter_highlight_preview(self, mode="custom", overrides=None):
        self.selected()
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData(mode))
        view = self.service.preview_saved(self.snapshot.snapshot_id, self.master,
            run_overrides=overrides, current_options=(80, 60) if mode == "current" else ())
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, self.snapshot.snapshot_id))
        return view

    def test_parameter_highlight_compares_each_value_with_its_own_original_template(self):
        first, second = self.snapshot.templates[:2]
        overrides = {first.template_id: {"batch_accounts": 45}, second.template_id: {"rest_seconds": 10}}
        view = self._parameter_highlight_preview(overrides=overrides)
        originals = {item.template_id: item.run_options() for item in self.snapshot.templates}
        for row_number, template in enumerate(view.plan.templates):
            row = self.dialog.range_table.topLevelItem(row_number)
            self.assertEqual(row.data(0, Qt.ItemDataRole.UserRole), template.template_id)
            for column, key in ((1, "batch_accounts"), (2, "rest_seconds")):
                field = self.dialog.range_table.itemWidget(row, column)
                before, after = originals[template.template_id][key], template.run_options()[key]
                self.assertEqual(field.text(), str(after))
                self.assertEqual(field.property("parameterChanged"), before != after)
                self.assertIn(str(before), field.toolTip())
                self.assertEqual(field.accessibleDescription(), field.toolTip())
        self.assertEqual(self.dialog.parameter_change_legend.text(), "已调整 · 相对原模板")
        self.assertEqual(first.run_options()["batch_accounts"], 11)
        self.assertEqual(second.run_options()["rest_seconds"], 60)

    def test_parameter_highlight_live_restore_does_not_request_or_change_the_plan(self):
        first = self.snapshot.templates[0]
        view = self._parameter_highlight_preview(overrides={first.template_id: {"batch_accounts": 45}})
        field = self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1)
        calls = []; self.dialog.preview_requested.connect(lambda *args: calls.append(args))
        for text in ("11", "0011", " 11 "):
            field.setText(text)
            self.assertFalse(field.property("parameterChanged"))
            self.assertEqual(self.dialog.parameter_change_legend.text(), "与原模板一致")
        field.setText("46")
        self.assertTrue(field.property("parameterChanged"))
        self.assertEqual(field.toolTip(), "原值 11 → 本次 46")
        field.setText("")
        self.assertFalse(field.property("parameterChanged"))
        self.assertIn("待核对", field.toolTip())
        self.assertEqual(calls, [])
        self.assertIs(self.dialog._view, view)
        self.assertEqual(view.plan.templates[0].run_options()["batch_accounts"], 45)
        self.assertEqual(self.dialog._draft[first.template_id]["batch_accounts"], 45)

    def test_parameter_highlight_readonly_current_and_original_mode_clear_exactly(self):
        overrides = {item.template_id: {"batch_accounts": 80, "rest_seconds": 60} for item in self.snapshot.templates}
        old = self._parameter_highlight_preview("current", overrides)
        request = self.dialog.selection.request
        originals = {item.template_id: item.run_options() for item in self.snapshot.templates}
        for number, template in enumerate(old.plan.templates):
            row = self.dialog.range_table.topLevelItem(number)
            for column, key in ((1, "batch_accounts"), (2, "rest_seconds")):
                field = self.dialog.range_table.itemWidget(row, column)
                self.assertTrue(field.isReadOnly())
                self.assertEqual(field.property("parameterChanged"), template.run_options()[key] != originals[template.template_id][key])
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData("original"))
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.parameter_change_legend.property("parameterChanged"))
        self.assertFalse(self.dialog.set_preview(old, request, self.snapshot.snapshot_id))
        fresh = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.assertTrue(self.dialog.set_preview(fresh, self.dialog.selection.request, self.snapshot.snapshot_id))
        for row_number in range(self.dialog.range_table.topLevelItemCount()):
            row = self.dialog.range_table.topLevelItem(row_number)
            for column in (1, 2):
                self.assertFalse(self.dialog.range_table.itemWidget(row, column).property("parameterChanged"))

    def test_parameter_highlight_filter_hiding_clears_legend_and_stale_identity(self):
        first = self.snapshot.templates[0]
        old = self._parameter_highlight_preview(overrides={first.template_id: {"batch_accounts": 45}})
        request = self.dialog.selection.request
        self.dialog.search.setText("no-synthetic-highlight-match")
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertIsNone(self.dialog._view)
        self.assertEqual(self.dialog.range_table.topLevelItemCount(), 0)
        self.assertFalse(self.dialog.parameter_change_legend.property("parameterChanged"))
        self.assertTrue(self.dialog.parameter_change_legend.isHidden())
        self.assertFalse(self.dialog.set_preview(old, request, self.snapshot.snapshot_id))
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_parameter_highlight_actual_light_dark_background_text_focus_and_footer(self):
        from PySide6.QtGui import QPalette
        from PySide6.QtTest import QTest
        from douk_manager.ui.theme.tokens import LIGHT_THEME, PageColors
        first = self.snapshot.templates[0]
        self._parameter_highlight_preview(overrides={first.template_id: {"batch_accounts": 45}})
        self.owner.resize(1080, 700); self.dialog.show(); self.app.processEvents()
        self.assertEqual((self.dialog.width(), self.dialog.height()), (1032, 620))
        field = self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1)
        scroll = self.dialog.tabs.widget(0); scroll.ensureWidgetVisible(field)
        for palette in (LIGHT_THEME, DARK_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme()
            field.setFocus(); field.deselect(); QTest.qWait(40)
            dark = palette is DARK_THEME
            foreground = PageColors.WARNING_DARK_TEXT if dark else PageColors.WARNING_TEXT
            background = PageColors.WARNING_BACKGROUND_DARK if dark else PageColors.WARNING_BACKGROUND_LIGHT
            self.assertTrue(field.hasFocus())
            legend = self.dialog.parameter_change_legend
            self.assertTrue(legend.isVisible())
            self.assertGreaterEqual(legend.width(), legend.fontMetrics().horizontalAdvance(legend.text()))
            heading = legend.parentWidget().findChild(QLabel, "resumeSectionTitle")
            first_block = self.dialog.result_panel if self.dialog.result_panel.isVisible() else self.dialog.range_table
            gap = first_block.mapTo(self.dialog, first_block.rect().topLeft()).y() - heading.mapTo(self.dialog, heading.rect().bottomLeft()).y()
            self.assertGreaterEqual(gap, 0)
            self.assertLessEqual(gap, 16)
            if self.dialog.result_panel.isVisible():
                table_gap = self.dialog.range_table.mapTo(self.dialog, self.dialog.range_table.rect().topLeft()).y() - self.dialog.result_panel.mapTo(self.dialog, self.dialog.result_panel.rect().bottomLeft()).y()
                self.assertGreaterEqual(table_gap, 0)
                self.assertLessEqual(table_gap, 16)
            self.assertEqual(field.palette().color(QPalette.ColorRole.Text).name().upper(), foreground.upper())
            picture = field.grab().toImage()
            self.assertEqual(picture.pixelColor(field.width() - 8, field.height() // 2).name().upper(), background.upper())
            self.assertEqual(picture.pixelColor(1, field.height() // 2).name().upper(), palette.primary_on_selected.upper())
            self.assertTrue(self.dialog.rect().contains(self.dialog.no_button.mapTo(self.dialog, self.dialog.no_button.rect().bottomRight())))
            self.assertTrue(self.dialog.rect().contains(self.dialog.confirm_button.mapTo(self.dialog, self.dialog.confirm_button.rect().bottomRight())))

    def test_parameter_highlight_keeps_edit_validation_request_and_exact_confirmed_view(self):
        first = self.snapshot.templates[0]
        self._parameter_highlight_preview(overrides={first.template_id: {"batch_accounts": 45}})
        requests = []; confirmations = []
        self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        self.dialog.resume_requested.connect(lambda *args: confirmations.append(args))
        field = self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1)
        field.setText("46")
        self.assertEqual(requests, [])
        field.editingFinished.emit()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][0], self.snapshot.snapshot_id)
        self.assertEqual(requests[0][1], "custom")
        self.assertEqual(requests[0][2][first.template_id]["batch_accounts"], 46)
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        fresh = self.service.preview_saved(self.snapshot.snapshot_id, self.master, run_overrides=requests[0][2])
        self.assertTrue(self.dialog.set_preview(fresh, self.dialog.selection.request, self.snapshot.snapshot_id))
        self.dialog.confirm_button.click()
        self.assertEqual(len(confirmations), 1)
        self.assertIs(confirmations[0][0], fresh)
        self.assertEqual(confirmations[0][0].revision, self.store.revision(self.snapshot.snapshot_id))
        self.assertEqual(first.run_options()["batch_accounts"], 11)


class ResumeLocalEditingTests(C2Fixture):
    def test_original_source_restores_snapshot_values_while_waiting_without_reusing_confirmation(self):
        field = self.use_custom_parameters()
        field.setText("45"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        original = self.snapshot.templates[0].run_options()["batch_accounts"]
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData("original"))
        self.assertIs(self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1), field)
        self.assertEqual(field.text(), str(original)); self.assertTrue(field.isReadOnly())
        self.assertFalse(field.property("parameterChanged"))
        self.assertFalse(self.dialog.parameter_change_legend.property("parameterChanged"))
        self.assertIsNone(self.dialog._view); self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_current_source_marks_retained_values_pending_until_returned_parameters_arrive(self):
        field = self.use_custom_parameters()
        field.setText("45"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData("current"))
        self.assertIn("待核对", self.dialog.parameter_change_legend.text())
        self.assertFalse(field.property("parameterChanged")); self.assertTrue(field.isReadOnly())
        self.assertIsNone(self.dialog._view); self.assertFalse(self.dialog.confirm_button.isEnabled())
        overrides = {t.template_id: dict(batch_accounts=80, rest_seconds=60) for t in self.view.plan.templates}
        fresh = self.service.preview_saved(self.snapshot.snapshot_id, self.master, run_overrides=overrides)
        self.assertTrue(self.dialog.set_preview(fresh, self.dialog.selection.request, self.snapshot.snapshot_id))
        self.assertEqual(field.text(), "80"); self.assertTrue(field.property("parameterChanged"))
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.service = QueueInterruptionService(self.store, self.activation)
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(self.snapshot,
            current_template_id=self.snapshot.templates[0].template_id, summary=summary(), engine_stopped=True))
        self.owner = QWidget(); self.owner.resize(1280, 900)
        self.dialog = InterruptedQueueResumeDialog(self.owner); self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)
        self.dialog.set_listings(self.service.list_saved()); self.dialog.snapshots.setCurrentRow(0)
        self.view = self.service.preview_saved(self.snapshot.snapshot_id, self.master)
        self.dialog.set_preview(self.view, self.dialog.selection.request, self.snapshot.snapshot_id)
        self.tid = self.view.plan.templates[0].template_id

    def dispose(self):
        ResumeDateDialogTests.dispose(self)

    def use_custom_parameters(self):
        self.dialog.mode.blockSignals(True); self.dialog.mode.setCurrentIndex(2); self.dialog.mode.blockSignals(False)
        self.dialog.set_preview(self.view, self.dialog.selection.request, self.snapshot.snapshot_id)
        return self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1)

    def use_custom_dates(self):
        from test_resume_dates import custom_dates
        self.dialog._date_draft = {self.tid: custom_dates()}
        self.view = self.service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules=self.dialog._date_draft)
        self.dialog.set_preview(self.view, self.dialog.selection.request, self.snapshot.snapshot_id)
        self.dialog.date_toggle.setChecked(True)
        return self.dialog.date_cards[self.tid]["fields"]["earliest"]["value"]

    def apply_parameter_request(self, request):
        sid, mode, options, shutdown, token = request
        view = self.service.preview_saved(sid, self.master, run_overrides=options)
        self.assertTrue(self.dialog.set_preview(view, token, sid))
        return view

    def apply_date_request(self, request):
        sid, mode, options, shutdown, dates, token = request
        view = self.service.preview_saved(sid, self.master, run_overrides=options, date_rules=dates)
        self.assertTrue(self.dialog.set_preview(view, token, sid))
        return view

    def test_parameter_typing_invalidates_confirmation_without_clearing_editor(self):
        field = self.use_custom_parameters()
        requests = []; confirmations = []
        self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        self.dialog.resume_requested.connect(lambda *args: confirmations.append(args))
        old_token = self.dialog.selection.request
        field.setText("45"); field.textEdited.emit(field.text())
        self.assertIsNone(self.dialog._view)
        self.assertFalse(self.dialog.tabs.isHidden()); self.assertTrue(self.dialog.empty_state.isHidden())
        self.assertIs(self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1), field)
        self.assertEqual(field.text(), "45"); self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.confirm_button.click(); self.assertEqual(confirmations, [])
        self.assertFalse(self.dialog.set_preview(self.view, old_token, self.snapshot.snapshot_id))
        self.assertEqual(requests, [])

    def test_parameter_commit_keeps_widget_cursor_and_deduplicates_unchanged_finish(self):
        field = self.use_custom_parameters(); self.dialog.show(); self.app.processEvents()
        field.setFocus(); self.app.processEvents()
        requests = []; self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        field.editingFinished.emit(); self.assertEqual(requests, [])
        field.setText("45"); field.setCursorPosition(1); field.textEdited.emit(field.text())
        field.editingFinished.emit(); field.editingFinished.emit()
        self.assertEqual(len(requests), 1)
        self.assertTrue(self.dialog.empty_state.isHidden())
        self.apply_parameter_request(requests[-1]); self.app.processEvents()
        self.assertIs(self.dialog.range_table.itemWidget(self.dialog.range_table.topLevelItem(0), 1), field)
        self.assertEqual(field.cursorPosition(), 1); self.assertTrue(field.hasFocus())
        field.editingFinished.emit(); self.assertEqual(len(requests), 1)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_later_parameter_edit_rejects_response_for_previous_input(self):
        field = self.use_custom_parameters(); requests = []
        self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        field.setText("45"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        old = requests[-1]
        old_view = self.service.preview_saved(old[0], self.master, run_overrides=old[2])
        field.setText("46"); field.textEdited.emit(field.text())
        self.assertFalse(self.dialog.set_preview(old_view, old[-1], old[0]))
        self.assertEqual(field.text(), "46"); self.assertFalse(self.dialog.confirm_button.isEnabled())
        field.editingFinished.emit(); self.assertEqual(len(requests), 2)
        fresh = self.apply_parameter_request(requests[-1])
        self.assertEqual(fresh.plan.templates[0].run_options()["batch_accounts"], 46)
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_invalid_parameter_stays_editable_and_never_requests_or_accepts(self):
        field = self.use_custom_parameters(); requests = []
        self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        field.setText("0"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        self.assertEqual(requests, [])
        self.assertTrue(self.dialog.empty_state.isHidden()); self.assertFalse(self.dialog.tabs.isHidden())
        self.assertEqual(field.text(), "0"); self.assertIn("正整数", self.dialog.notice.text())
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        field.setText("45"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        self.apply_parameter_request(requests[-1]); self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_date_commit_preserves_editor_focus_scroll_and_rejects_stale_result(self):
        field = self.use_custom_dates(); self.dialog.show(); self.app.processEvents()
        scroll = self.dialog.tabs.widget(0); scroll.ensureWidgetVisible(field)
        field.setFocus(); self.app.processEvents()
        before_scroll = scroll.verticalScrollBar().value()
        requests = []; self.dialog.date_preview_requested.connect(lambda *args: requests.append(args))
        old_token = self.dialog.selection.request
        field.setText("2026/10/02"); field.setCursorPosition(7); field.textEdited.emit(field.text())
        field.editingFinished.emit(); field.editingFinished.emit()
        self.assertEqual(len(requests), 1); self.assertTrue(self.dialog.empty_state.isHidden())
        self.assertEqual(scroll.verticalScrollBar().value(), before_scroll)
        self.assertFalse(self.dialog.set_preview(self.view, old_token, self.snapshot.snapshot_id))
        self.apply_date_request(requests[-1]); self.app.processEvents()
        self.assertIs(self.dialog.date_cards[self.tid]["fields"]["earliest"]["value"], field)
        self.assertEqual(field.text(), "2026/10/02"); self.assertEqual(field.cursorPosition(), 7)
        self.assertTrue(field.hasFocus()); self.assertEqual(scroll.verticalScrollBar().value(), before_scroll)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_calendar_and_order_errors_are_local_and_clear_after_fresh_check(self):
        field = self.use_custom_dates(); requests = []
        self.dialog.date_preview_requested.connect(lambda *args: requests.append(args))
        field.setText("2026/02/30"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        error = self.dialog.date_cards[self.tid]["fields"]["earliest"]["error"]
        self.assertIn("2026/02/30", error.text()); self.assertIn("不存在", error.text())
        self.assertFalse(error.isHidden()); self.assertEqual(field.text(), "2026/02/30")
        self.assertEqual(requests, []); self.assertFalse(self.dialog.confirm_button.isEnabled())
        field.setText("2027/01/01"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        latest_error = self.dialog.date_cards[self.tid]["fields"]["latest"]["error"]
        self.assertIn("起止顺序", latest_error.text()); self.assertEqual(requests, [])
        field.setText("2026/10/02"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        self.apply_date_request(requests[-1])
        self.assertTrue(error.isHidden()); self.assertTrue(latest_error.isHidden())
        self.assertTrue(self.dialog.confirm_button.isEnabled())

    def test_search_hiding_snapshot_discards_retained_editor_and_pending_response(self):
        field = self.use_custom_dates(); requests = []
        self.dialog.date_preview_requested.connect(lambda *args: requests.append(args))
        field.setText("2026/10/02"); field.textEdited.emit(field.text()); field.editingFinished.emit()
        request = requests[-1]
        pending = self.service.preview_saved(request[0], self.master, date_rules=request[4])
        self.dialog.search.setText("synthetic-no-matching-snapshot")
        self.assertIsNone(self.dialog.selection.selected_id); self.assertFalse(self.dialog.date_cards)
        self.assertEqual(self.dialog.range_table.topLevelItemCount(), 0)
        self.assertTrue(self.dialog.tabs.isHidden()); self.assertFalse(self.dialog.empty_state.isHidden())
        self.assertFalse(self.dialog.set_preview(pending, request[-1], request[0]))
        self.dialog.search.clear(); self.assertIsNone(self.dialog.selection.selected_id)

    def test_theme_repaint_preserves_pending_draft_without_accepting_it(self):
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        field = self.use_custom_dates(); old_token = self.dialog.selection.request
        field.setText("2026/02/30"); field.textEdited.emit(field.text())
        for palette in (DARK_THEME, LIGHT_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme()
            self.assertIs(self.dialog.date_cards[self.tid]["fields"]["earliest"]["value"], field)
            self.assertEqual(field.text(), "2026/02/30")
            self.assertFalse(self.dialog.confirm_button.isEnabled())
            self.assertFalse(self.dialog.set_preview(self.view, old_token, self.snapshot.snapshot_id))
            self.assertIn("非账号创建日期", self.dialog.date_brief.text())
            self.assertIn("不预判", self.dialog.date_help_text.text())
            self.assertIn("账号数不是预计作品数", self.dialog.date_help_text.text())

    def test_range_identifies_the_original_templates_from_the_selected_snapshot(self):
        expected = {template.template_id: template.name for template in self.snapshot.templates}
        table = self.dialog.range_table
        self.assertGreater(table.topLevelItemCount(), 1)
        for index in range(table.topLevelItemCount()):
            row = table.topLevelItem(index)
            self.assertIn(expected[row.data(0, Qt.ItemDataRole.UserRole)], row.text(0))
            self.assertEqual(row.toolTip(0), row.text(0))

    def test_range_click_and_keyboard_do_not_select_or_request(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QAbstractItemView
        self.dialog.show(); self.app.processEvents()
        table = self.dialog.range_table
        view, token = self.dialog._view, self.dialog.selection.request
        identities = [table.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                      for i in range(table.topLevelItemCount())]
        requests = []; confirmations = []
        self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        self.dialog.date_preview_requested.connect(lambda *args: requests.append(args))
        self.dialog.resume_requested.connect(lambda *args: confirmations.append(args))
        row = table.topLevelItem(0)
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                         pos=QPoint(20, table.visualItemRect(row).center().y()))
        QTest.keyClick(table, Qt.Key.Key_Down); QTest.keyClick(table, Qt.Key.Key_Up)
        self.app.processEvents()
        self.assertEqual(table.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        self.assertEqual(table.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertFalse(table.hasFocus())
        self.assertEqual(table.selectedItems(), [])
        self.assertIs(self.dialog._view, view); self.assertEqual(self.dialog.selection.request, token)
        self.assertEqual([table.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                          for i in range(table.topLevelItemCount())], identities)
        self.assertEqual(requests, []); self.assertEqual(confirmations, [])
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_range_no_selection_keeps_keyboard_parameter_focus_and_highlight(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        field = self.use_custom_parameters(); self.dialog.show(); self.app.processEvents()
        table = self.dialog.range_table; row = table.topLevelItem(0)
        requests = []; self.dialog.preview_requested.connect(lambda *args: requests.append(args))
        field.setFocus(); QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(field, "45"); self.app.processEvents()
        self.assertEqual(field.text(), "45"); self.assertTrue(field.hasFocus())
        self.assertTrue(field.property("parameterChanged")); self.assertFalse(self.dialog.confirm_button.isEnabled())
        field.editingFinished.emit(); self.assertEqual(len(requests), 1)
        self.apply_parameter_request(requests[-1]); self.app.processEvents()
        self.assertIs(table.itemWidget(row, 1), field); self.assertTrue(field.hasFocus())
        self.assertEqual(field.text(), "45"); self.assertTrue(field.property("parameterChanged"))
        self.assertIn("45", field.toolTip()); self.assertEqual(table.selectedItems(), [])
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                         pos=QPoint(20, table.visualItemRect(row).center().y()))
        self.app.processEvents()
        self.assertEqual(table.selectedItems(), []); self.assertEqual(len(requests), 1)
        self.assertFalse(table.hasFocus())
        self.assertTrue(field.property("parameterChanged")); self.assertTrue(self.dialog.confirm_button.isEnabled())
        QTest.mouseClick(field, Qt.MouseButton.LeftButton)
        QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(field, "46"); self.app.processEvents()
        self.assertTrue(field.hasFocus()); self.assertEqual(field.text(), "46")
        self.assertTrue(field.property("parameterChanged")); self.assertFalse(self.dialog.confirm_button.isEnabled())
        field.editingFinished.emit(); self.assertEqual(len(requests), 2)
        self.apply_parameter_request(requests[-1]); self.app.processEvents()
        self.assertTrue(field.hasFocus()); self.assertEqual(table.selectedItems(), [])
        self.assertTrue(self.dialog.confirm_button.isEnabled())
        self.assertEqual(self.active.read_bytes(), self.before)


class ResumeMainWindowThemeTests(C2Fixture):
    def test_D159_5_modal_follows_real_main_window_theme_signal(self):
        import os
        from unittest.mock import patch
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtTest import QSignalSpy
        from douk_manager.config import AppConfig
        from douk_manager.ui.shell.main_window import ModernMainWindow
        from douk_manager.ui.theme.theme_manager import ThemeMode
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        from douk_manager.ui_state import WindowStateStore
        from test_resume_dates import custom_dates

        app = QApplication.instance() or QApplication([])
        from tests.helpers import make_test_paths
        paths = make_test_paths(self.root / "ui-fixture")
        AppConfig(engine_exe=str(paths.engine_exe), video_root=str(paths.video_root), index_root=str(paths.index_root),
                  old_screenshot_dir=str(self.root / "old-screenshots"), collector_token="SYNTHETIC_ONLY"
                  ).save(self.root / "Data/app_config.json")
        store = WindowStateStore(QSettings(str(self.root / "theme.ini"), QSettings.Format.IniFormat))
        with patch.dict(os.environ, {"DOUK_MANAGER_HOME": str(self.root)}):
            window = ModernMainWindow(window_state_store=store)
        self.addCleanup(window.deleteLater)
        for timer in window.findChildren(QTimer):
            timer.stop()
        for handler in list(window.controller.logger.handlers):
            self.addCleanup(handler.close)
            self.addCleanup(window.controller.logger.removeHandler, handler)
        self.addCleanup(window.controller.begin_closing)
        self.addCleanup(window.hide)
        self.assertIsNone(window._modern_shell_install_error)
        window.resize(1280, 900)
        window.show()
        theme = window._modern_theme
        theme.set_mode(ThemeMode.DARK)

        template_id = self.snapshot.templates[0].template_id
        self.store.publish_final_evidence(self.snapshot.snapshot_id, final_evidence(
            self.snapshot, current_template_id=template_id, summary=summary(), engine_stopped=True))
        service = QueueInterruptionService(self.store, self.activation)
        self.master["accounts_urls"][-1]["enable"] = False
        dialog = InterruptedQueueResumeDialog(window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        dialog.set_runtime_state(True)
        dialog.set_listings(service.list_saved())
        dialog.snapshots.setCurrentRow(0)
        dates = {template_id: custom_dates()}
        dialog._date_draft = dates
        preview = service.preview_saved(self.snapshot.snapshot_id, self.master, date_rules=dates)
        request = dialog.selection.request
        self.assertTrue(dialog.set_preview(preview, request, self.snapshot.snapshot_id))
        dialog.date_toggle.setChecked(True)
        self.assertTrue(dialog.isModal())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.accept_pending.setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        text = dialog.confirm_button.text()
        field = dialog.date_cards[template_id]["fields"]["earliest"]["value"]
        valid_date = field.text()
        self.assertEqual(valid_date, "2026/10/01")
        dialog.show()
        app.processEvents()
        self.assertIs(dialog._theme, theme)
        self.assertIn(f"background:{DARK_THEME.surface};", dialog.styleSheet())
        dark_paint = dialog.grab().toImage()
        self.assertFalse(dark_paint.isNull())
        signal = QSignalSpy(theme.theme_changed)
        emitted = []
        dialog.preview_requested.connect(lambda *args: emitted.append(("preview", args)))
        dialog.date_preview_requested.connect(lambda *args: emitted.append(("date", args)))
        dialog.resume_requested.connect(lambda *args: emitted.append(("resume", args)))
        theme.set_mode(ThemeMode.LIGHT)
        app.processEvents()
        self.assertEqual(signal.count(), 1)
        self.assertEqual(signal.at(0), ["light"])
        self.assertIn(f"background:{LIGHT_THEME.surface};", dialog.styleSheet())
        self.assertNotEqual(dialog.grab().toImage(), dark_paint)
        self.assertEqual(dialog.selection.selected_id, self.snapshot.snapshot_id)
        self.assertEqual(dialog.selection.request, request)
        self.assertIs(dialog._view, preview)
        self.assertEqual(dialog._date_draft, dates)
        self.assertIs(dialog.date_cards[template_id]["fields"]["earliest"]["value"], field)
        self.assertEqual(field.text(), valid_date)
        self.assertTrue(dialog.accept_pending.isChecked())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), text)
        self.assertEqual(emitted, [])
        dialog.confirm_button.click()
        self.assertEqual(emitted, [("resume", (preview, True))])
        self.assertEqual(self.active.read_bytes(), self.before)


class ResultTreatmentDialogTests(C2Fixture):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.owner = QWidget(); self.owner.resize(1420, 980)
        self.dialog = InterruptedQueueResumeDialog(self.owner); self.dialog.set_runtime_state(True)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.dialog.set_busy(False); self.dialog.reject(); self.dialog.deleteLater()
        self.owner.deleteLater(); self.app.processEvents()

    def apply(self, kind="mixed"):
        from test_interrupted_queue_presentation import make_result_treatment_view
        view = make_result_treatment_view(kind)
        listing = SavedQueueSummary(view.snapshot.snapshot_id, "同名合成模板.json", view.snapshot.created_at, view.state)
        self.dialog.set_listings((listing,)); self.dialog.snapshots.setCurrentRow(0)
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, view.snapshot.snapshot_id))
        return view

    def test_disclosure_and_theme_keep_whole_rows_identity_plan_and_no_business_calls(self):
        view = self.apply()
        signals = (self.dialog.preview_requested, self.dialog.date_preview_requested, self.dialog.resume_requested, self.dialog.review_requested)
        spies = [Mock() for _ in signals]
        for signal, spy in zip(signals, spies): signal.connect(spy)
        before = view.plan.to_dict(), self.dialog.selection.selected_id, self.dialog.selection.request
        self.assertTrue(self.dialog.result_details.isHidden())
        self.assertIn("以上 3 条记录", self.dialog.result_summary.text())
        self.assertEqual([label.text() for label in self.dialog.metric_values], ["112", "0", "2"])
        for dark in (False, True):
            if dark:
                self.dialog._theme = NS(palette=DARK_THEME); self.dialog._apply_theme()
            self.dialog.result_toggle.click(); self.app.processEvents()
            self.assertFalse(self.dialog.result_details.isHidden())
            for i, number in enumerate((132, 135, 138)):
                row = self.dialog.result_table.topLevelItem(i)
                self.assertEqual(row.data(0, Qt.ItemDataRole.UserRole), (view.snapshot.templates[1].template_id, number))
                self.assertEqual(row.text(0), f"模板2 / A{number}")
                self.assertEqual(row.text(1), ("私密", "进入处理前异常", "无符合条件作品")[i])
                self.assertEqual(row.text(2), "已纳入续跑")
                self.assertIn("不单独排除", row.text(3))
            self.assertEqual(self.dialog.result_table.selectedItems(), [])
            self.dialog.result_toggle.click()
        self.assertEqual((view.plan.to_dict(), self.dialog.selection.selected_id, self.dialog.selection.request), before)
        for spy in spies: spy.assert_not_called()
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_pending_confirmation_still_emits_original_view_revision_and_explicit_acceptance(self):
        view = self.apply("master")
        spy = Mock(); self.dialog.resume_requested.connect(spy)
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.result_toggle.click(); self.dialog._confirm(); spy.assert_not_called()
        self.assertEqual([self.dialog.result_table.topLevelItem(i).text(2) for i in range(3)], ["待处理", "待处理", "已纳入续跑"])
        self.assertEqual([label.text() for label in self.dialog.metric_values], ["110", "2", "2"])
        self.dialog.accept_pending.setChecked(True)
        self.assertTrue(self.dialog.confirm_button.isEnabled())
        self.dialog._confirm()
        self.assertIs(spy.call_args.args[0], view)
        self.assertEqual(len(spy.call_args.args), 2); self.assertTrue(spy.call_args.args[1])
        self.assertEqual(spy.call_args.args[0].revision, 7)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_snapshot_filter_refresh_and_late_payload_clear_previous_details(self):
        from test_interrupted_queue_presentation import make_result_treatment_view
        view = self.apply(); token = self.dialog.selection.request
        second = make_result_treatment_view("prestart", sid=205)
        self.dialog.set_listings((SavedQueueSummary(second.snapshot.snapshot_id, "另一合成模板", second.snapshot.created_at, "SAVED"),))
        self.assertTrue(self.dialog.result_panel.isHidden()); self.assertEqual(self.dialog.result_table.topLevelItemCount(), 0)
        self.assertFalse(self.dialog.set_preview(view, token, view.snapshot.snapshot_id))
        self.dialog.snapshots.setCurrentRow(0)
        self.assertTrue(self.dialog.set_preview(second, self.dialog.selection.request, second.snapshot.snapshot_id))
        self.assertEqual(self.dialog.result_table.topLevelItemCount(), 1)
        self.assertEqual(self.dialog.result_table.topLevelItem(0).text(1), "进入处理前异常")
        self.dialog.search.setText("找不到的条目")
        self.assertIsNone(self.dialog.selection.selected_id)
        self.assertTrue(self.dialog.result_panel.isHidden()); self.assertEqual(self.dialog.result_table.topLevelItemCount(), 0)
        self.assertFalse(self.dialog.confirm_button.isEnabled())

    def test_editing_and_failed_recheck_do_not_keep_old_result_counts(self):
        view = self.apply("private")
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData("custom"))
        self.assertTrue(self.dialog.set_preview(view, self.dialog.selection.request, view.snapshot.snapshot_id))
        row = self.dialog.range_table.topLevelItem(0); field = self.dialog.range_table.itemWidget(row, 1)
        field.setText("45"); field.textEdited.emit("45")
        self.assertTrue(self.dialog.result_panel.isHidden()); self.assertEqual(self.dialog.result_table.topLevelItemCount(), 0)
        self.assertEqual(self.dialog.result_summary.text(), ""); self.assertFalse(self.dialog.confirm_button.isEnabled())
        self.dialog.show_error("合成核对失败")
        self.assertTrue(self.dialog.result_panel.isHidden()); self.assertEqual(self.dialog.result_counts.text(), "")

    def test_historical_and_unknown_facts_never_look_like_current_executable_results(self):
        import copy
        from dataclasses import replace
        view = self.apply()
        history = replace(view, state="HISTORICAL")
        self.assertTrue(self.dialog.set_preview(history, self.dialog.selection.request, history.snapshot.snapshot_id))
        self.assertIn("历史记录", self.dialog.result_summary.text())
        self.assertEqual(self.dialog.result_table.topLevelItem(0).text(2), "原范围内")
        self.assertFalse(self.dialog.confirm_button.isEnabled())
        evidence = copy.deepcopy(view.evidence); evidence["gaps"] = ["SOURCE_UNAVAILABLE"]
        unknown = replace(view, evidence=evidence)
        self.assertTrue(self.dialog.set_preview(unknown, self.dialog.selection.request, unknown.snapshot.snapshot_id))
        self.assertIn("尚未确认", self.dialog.result_counts.text())
        self.assertEqual(self.dialog.result_table.topLevelItemCount(), 0)
        self.assertTrue(self.dialog.result_toggle.isHidden()); self.assertEqual(self.dialog.result_summary.text(), "")

    def test_long_readonly_detail_widget_uses_outer_scroll_and_keeps_footer_reachable(self):
        from unittest.mock import patch
        from douk_manager.ui.pages.interrupted_queue_presentation import ResultTreatment, ResultTreatments
        view = self.apply()
        # Independent widget-capacity fixture, not a claim that the planner produces 100 past outcomes.
        records = tuple(ResultTreatment(view.snapshot.templates[1 if n <= 180 else 2].template_id,
            2 if n <= 180 else 3, n, "私密", "已纳入续跑", "身份与主档核对一致；上次结果不单独排除账号。") for n in range(129, 229))
        result = ResultTreatments(records, (("私密", 100),), True, False, "已纳入表示进入计划，尚未执行。")
        with patch("douk_manager.ui.dialogs.interrupted_queue_resume.resume_result_treatments", return_value=result):
            self.dialog._populate_result_treatments(view)
        self.owner.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.owner.show(); self.dialog.show(); self.dialog.result_toggle.click(); self.app.processEvents()
        table = self.dialog.result_table; scroll = self.dialog.tabs.widget(0)
        self.assertEqual(table.topLevelItemCount(), 100)
        self.assertEqual(table.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        last = table.topLevelItem(99)
        self.assertEqual(last.data(0, Qt.ItemDataRole.UserRole), (view.snapshot.templates[2].template_id, 228))
        point = table.viewport().mapTo(scroll.widget(), table.visualItemRect(last).center())
        scroll.ensureVisible(point.x(), point.y(), 0, 12); self.app.processEvents()
        visible = table.viewport().mapTo(scroll.viewport(), table.visualItemRect(last).center())
        self.assertGreaterEqual(visible.y(), 0); self.assertLess(visible.y(), scroll.viewport().height())
        self.assertTrue(self.dialog.confirm_button.isVisibleTo(self.dialog))
        self.assertFalse(scroll.isAncestorOf(self.dialog.confirm_button))
        expanded_maximum = scroll.verticalScrollBar().maximum()
        self.dialog.result_toggle.click(); self.app.processEvents()
        self.assertLess(scroll.verticalScrollBar().maximum(), expanded_maximum)
        self.assertEqual(self.active.read_bytes(), self.before)

    def test_long_history_reasons_wrap_to_actual_row_height_in_both_themes(self):
        from dataclasses import replace
        from PySide6.QtCore import QRect
        from douk_manager.ui.theme.tokens import LIGHT_THEME
        view = self.apply("master")
        self.owner.resize(1080, 700)
        self.owner.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.owner.show(); self.dialog.show()
        for palette in (LIGHT_THEME, DARK_THEME):
            self.dialog._theme = NS(palette=palette); self.dialog._apply_theme()
            self.assertTrue(self.dialog.set_preview(replace(view, state="HISTORICAL"), self.dialog.selection.request, view.snapshot.snapshot_id))
            self.dialog.result_toggle.click(); self.app.processEvents()
            table = self.dialog.result_table
            self.assertEqual(table.textElideMode(), Qt.TextElideMode.ElideNone)
            for index in range(table.topLevelItemCount()):
                row = table.topLevelItem(index)
                bounds = table.fontMetrics().boundingRect(QRect(0, 0, max(30, table.columnWidth(3) - 16), 100000),
                    int(Qt.TextFlag.TextWordWrap), row.text(3))
                self.assertGreaterEqual(table.visualItemRect(row).height(), bounds.height())
            self.assertTrue(self.dialog.confirm_button.isVisibleTo(self.dialog))
            self.assertFalse(self.dialog.confirm_button.isEnabled())
