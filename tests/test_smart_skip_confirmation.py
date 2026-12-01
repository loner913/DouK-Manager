from contextlib import contextmanager
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from shiboken6 import isValid

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QTextEdit, QToolButton, QWidget

from douk_manager.core.selector import compact_numbers
from douk_manager.gui import MainWindow, SmartSkipChoice, SmartSkipPreviewDialog
from douk_manager.ui.dialogs.smart_skip_confirm import GROUP_LABELS
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


def preview(categories=None, *, empty=False, days=3, count=7):
    categories = categories or tuple(GROUP_LABELS)
    decisions = tuple(NS(a_number=n + 1, category=categories[n % len(categories)],
                         source_text=f"2026-10-18 / synthetic-task-{n + 1} / <literal>.log")
                      for n in range(count))
    skipped = tuple(d.a_number for d in decisions if d.category == 'recent_private')
    included = tuple(d.a_number for d in decisions if d.category != 'recent_private')
    return NS(validity_days=days, decisions=decisions,
              requested=NS(compact=compact_numbers(range(1, count + 1)), selected_positions=count, selected_valid_urls=count),
              effective=None if empty else NS(compact=compact_numbers(included), selected_positions=len(included)),
              private_matches=tuple(NS(a_number=n) for n in skipped), skipped_numbers=skipped)


class SmartSkipConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def dialog(self, value=None, *, width=1100, height=850):
        owner = QMainWindow()
        owner.resize(width, height)
        owner._modern_theme = ThemeManager(parent=owner)
        dialog = SmartSkipPreviewDialog('complete legacy text', can_skip=True, parent=owner)
        dialog.set_preview(value or preview())
        dialog.show()
        self.app.processEvents()
        try:
            yield dialog, owner
        finally:
            if isValid(dialog):
                dialog.hide()
                dialog.deleteLater()
            owner.hide()
            owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_seven_groups_follow_existing_order_with_skip_first(self):
        value = preview()
        with self.dialog(value) as (dialog, _):
            self.assertEqual(list(dialog.groups), list(GROUP_LABELS))
            self.assertEqual(len(dialog.groups), 7)
            self.assertEqual(dialog.groups['recent_private'].numbers, (1,))
            self.assertEqual(tuple(d.category for d in value.decisions), tuple(GROUP_LABELS))

    def test_empty_groups_have_no_controls_or_placeholder_rows(self):
        with self.dialog(preview(('recent_private', 'no_record'), count=4)) as (dialog, _):
            self.assertEqual(list(dialog.groups), ['recent_private', 'no_record'])
            self.assertEqual(len(dialog.findChildren(QToolButton, 'groupToggle')), 2)
            self.assertNotIn('无', dialog.groups['recent_private'].toggle.text())

    def test_group_identifiers_use_compact_ranges_and_full_counts(self):
        with self.dialog(preview(('recent_private',), count=1370, empty=True)) as (dialog, _):
            group = dialog.groups['recent_private']
            self.assertTrue(group.details.toPlainText().startswith('A1-A1370\n'))
            self.assertIn('1370 个', group.toggle.text())
            self.assertIn('A1370：2026-10-18 / synthetic-task-1370', group.details.toPlainText())

    def test_private_evidence_is_inside_only_the_private_group_as_plain_text(self):
        with self.dialog() as (dialog, _):
            private = dialog.groups['recent_private']
            self.assertFalse(private.details.isVisible())
            private.toggle.click()
            self.app.processEvents()
            self.assertTrue(private.details.isVisible())
            self.assertIn('近期私密依据：\nA1：', private.details.toPlainText())
            self.assertIn('<literal>.log', private.details.toPlainText())
            self.assertFalse(private.details.acceptRichText())
            self.assertNotIn('近期私密依据', dialog.groups['no_record'].details.toPlainText())

    def test_binding_a_new_preview_replaces_summary_groups_and_enablement(self):
        with self.dialog() as (dialog, _):
            value = preview(('no_record',), count=3, days=17)
            dialog.set_preview(value)
            self.app.processEvents()
            labels = '\n'.join(label.text() for label in dialog.scroll.widget().findChildren(QLabel))
            self.assertIn('最近 17 天', labels)
            self.assertIn('共 3 个', labels)
            self.assertIn('最终纳入：A1-A3', labels)
            self.assertEqual(list(dialog.groups), ['no_record'])
            self.assertTrue(dialog.skip_button.isEnabled())

    def test_empty_effective_selection_disables_skip_but_keeps_force_and_cancel(self):
        with self.dialog(preview(('recent_private',), count=4, empty=True)) as (dialog, _):
            self.assertFalse(dialog.skip_button.isEnabled())
            dialog._choose_skip()
            self.assertEqual(dialog.choice, SmartSkipChoice.CANCEL)
            self.assertTrue(dialog.force_button.isEnabled())
            text = '\n'.join(label.text() for label in dialog.findChildren(QLabel))
            self.assertIn('跳过后为空', text)

    def test_default_enter_escape_close_and_direct_accept_never_choose_creation(self):
        for action in ('enter', 'escape', 'close', 'accept'):
            with self.subTest(action=action), self.dialog() as (dialog, _):
                self.assertTrue(dialog.cancel_button.isDefault())
                self.assertTrue(dialog.cancel_button.hasFocus())
                self.assertFalse(dialog.skip_button.autoDefault())
                self.assertFalse(dialog.force_button.autoDefault())
                if action == 'enter': QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == 'escape': QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == 'close': dialog.close()
                else: dialog.accept()
                self.assertEqual(dialog.choice, SmartSkipChoice.CANCEL)

    def test_explicit_buttons_keep_all_three_original_results(self):
        for button, expected in [('skip_button', SmartSkipChoice.SKIP),
                                 ('force_button', SmartSkipChoice.FORCE_ALL),
                                 ('cancel_button', SmartSkipChoice.CANCEL)]:
            with self.subTest(button=button), self.dialog() as (dialog, _):
                getattr(dialog, button).click()
                self.assertEqual(dialog.choice, expected)

    def test_footer_is_fixed_when_groups_and_outer_scroll_move(self):
        with self.dialog(width=800, height=650) as (dialog, _):
            geometry = dialog.buttons.geometry()
            for group in dialog.groups.values(): group.toggle.click()
            self.app.processEvents()
            dialog.scroll.verticalScrollBar().setValue(dialog.scroll.verticalScrollBar().maximum())
            self.app.processEvents()
            self.assertEqual(dialog.buttons.geometry(), geometry)
            self.assertTrue(all(button.isVisible() for button in (dialog.skip_button, dialog.force_button, dialog.cancel_button)))
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)

    def test_small_owner_keeps_footer_and_keyboard_cancel_reachable(self):
        with self.dialog(width=720, height=600) as (dialog, owner):
            self.assertLessEqual(dialog.width(), owner.width() - 48)
            self.assertLessEqual(dialog.height(), owner.height() - 80)
            self.assertTrue(dialog.rect().contains(dialog.buttons.geometry()))
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
            self.assertEqual(dialog.choice, SmartSkipChoice.CANCEL)

    def test_volume_does_not_allocate_per_account_widgets(self):
        counts = []
        for count in (3, 1370):
            with self.dialog(preview(('recent_private',), count=count, empty=True)) as (dialog, _):
                counts.append(len(dialog.findChildren(QWidget)))
        self.assertEqual(*counts)

    def test_sparse_long_list_has_short_preview_and_complete_expandable_content(self):
        value = preview(('recent_private',), count=88, empty=True)
        for n, decision in enumerate(value.decisions): decision.a_number = (n + 1) * 13
        full = compact_numbers(d.a_number for d in value.decisions)
        value.requested.compact = full
        with self.dialog(value) as (dialog, _):
            group = dialog.groups['recent_private']
            self.assertIn('查看完整清单', group.toggle.text())
            self.assertTrue(group.details.toPlainText().startswith(full + '\n'))
            self.assertIn('A1144：', group.details.toPlainText())
            toggle = dialog.findChild(QToolButton, 'selectionToggle')
            self.assertIsNotNone(toggle)
            toggle.click()
            self.app.processEvents()
            texts = [edit.toPlainText() for edit in toggle.parentWidget().findChildren(QTextEdit)]
            self.assertIn(full, texts)

    def test_theme_switch_is_scoped_and_does_not_reset_groups_or_choice(self):
        with self.dialog() as (dialog, owner):
            dialog.groups['recent_private'].toggle.click()
            owner._modern_theme.set_mode(ThemeMode.DARK)
            self.app.processEvents()
            self.assertIn('#FF7182', dialog.styleSheet())
            self.assertIn('QDialog#smartSkipConfirmation', dialog.styleSheet())
            self.assertTrue(dialog.groups['recent_private'].toggle.isChecked())
            self.assertEqual(dialog.choice, SmartSkipChoice.CANCEL)

    def test_task_creation_uses_the_original_skipped_tuple_or_force_all_or_cancel(self):
        for choice in ('skip', 'force_all', 'cancel'):
            with self.subTest(choice=choice):
                window = QMainWindow()
                value = preview()
                window.resize(1100, 850)
                window.task_smart_private = NS(isChecked=lambda: True)
                window.task_expression = NS(text=lambda: 'A1-A7')
                window.task_private_days = NS(value=lambda: 3)
                window.task_earliest_mode = object()
                window.task_earliest_value = object()
                window.task_persist_master = NS(isChecked=lambda: False)
                window.task_name = NS(text=lambda: '')
                window.task_output = object()
                window._earliest_rule = Mock(return_value='unchanged-rule')
                window._run = lambda action, output: action()
                window._smart_preview_lines = MainWindow._smart_preview_lines
                window.controller = NS(preview_private_skip=Mock(return_value=value), create_task=Mock(return_value=None))
                observed = []
                def execute(dialog):
                    observed.append(dialog.groups['recent_private'].numbers)
                    {'skip': dialog.skip_button, 'force_all': dialog.force_button, 'cancel': dialog.cancel_button}[choice].click()
                try:
                    with patch.object(SmartSkipPreviewDialog, 'exec', execute):
                        MainWindow._create_task(window, False, False)
                    self.assertEqual(observed, [(1,)])
                    window.controller.preview_private_skip.assert_called_once_with('A1-A7', 3)
                    if choice == 'cancel': window.controller.create_task.assert_not_called()
                    else:
                        self.assertEqual(window.controller.create_task.call_args.args[-1], value.skipped_numbers if choice == 'skip' else ())
                        self.assertEqual(window.controller.create_task.call_args.args[1], 'unchanged-rule')
                finally:
                    window.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_shade_hides_on_cancel_and_is_destroyed_with_dialog(self):
        with self.dialog() as (dialog, owner):
            shade = dialog._shade
            self.assertFalse(shade.isHidden())
            dialog.reject()
            self.assertTrue(shade.isHidden())
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertFalse(owner.findChildren(QWidget, 'smartSkipConfirmationShade'))
