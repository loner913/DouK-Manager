import re
import unittest

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QTextEdit, QToolButton, QWidget

from douk_manager.core.selector import compact_numbers
from douk_manager.ui.dialogs.smart_skip_confirm import _NumberPreview, _SelectionLine, _fit_number_preview
import test_smart_skip_confirmation as original


class SmartSkipNumberPreviewTests(unittest.TestCase):
    dialog = original.SmartSkipConfirmationTests.dialog

    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def _label(self, *, width=760, count=196):
        owner = QWidget()
        owner.resize(1000, 100)
        owner.show()
        row = _NumberPreview(compact_numbers(range(1, count * 7, 7)), count, owner)
        row.resize(width, 30)
        row.show()
        self.app.processEvents()
        def dispose():
            owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        return row

    @staticmethod
    def _segments(row): return row.text().split('…')[0].split(',')

    def _assert_fits(self, row):
        metrics = row.fontMetrics()
        width = max(metrics.horizontalAdvance(row.text()), metrics.boundingRect(row.text()).width())
        self.assertLessEqual(width, row.contentsRect().width())

    def test_wide_row_uses_more_than_three_complete_number_segments(self):
        row = self._label()
        self.assertGreater(len(self._segments(row)), 3)
        self.assertTrue(row.text().endswith('… 共 196 个'))
        self._assert_fits(row)
        self.assertEqual(self._segments(row), row.identifiers.split(',')[:len(self._segments(row))])

    def test_one_more_segment_would_exceed_the_available_width(self):
        row = self._label()
        shown = len(self._segments(row))
        candidate = ','.join(row.identifiers.split(',')[:shown + 1]) + '… 共 196 个'
        metrics = row.fontMetrics()
        self.assertGreater(max(metrics.horizontalAdvance(candidate), metrics.boundingRect(candidate).width()), row.contentsRect().width() - 2)

    def test_shrinking_and_growing_recomputes_the_preview(self):
        row = self._label(width=760)
        wide = row.text()
        row.resize(320, 30)
        self.app.processEvents()
        self.assertLess(len(self._segments(row)), len(wide.split('…')[0].split(',')))
        self._assert_fits(row)
        row.resize(760, 30)
        self.app.processEvents()
        self.assertEqual(row.text(), wide)

    def test_font_size_changes_recompute_without_cutting_identifiers(self):
        row = self._label()
        before = row.text()
        original_font = QFont(row.font())
        larger = QFont(row.font())
        larger.setPixelSize(24)
        row.setFont(larger)
        self.app.processEvents()
        self.assertLess(len(self._segments(row)), len(before.split('…')[0].split(',')))
        self._assert_fits(row)
        self.assertEqual(self._segments(row), row.identifiers.split(',')[:len(self._segments(row))])
        row.setFont(original_font)
        self.app.processEvents()
        self.assertEqual(row.text(), before)

    def test_every_nonempty_category_row_uses_its_width_and_keeps_full_details(self):
        value = original.preview(count=1370)
        with self.dialog(value) as (dialog, _):
            self.assertEqual(len(dialog.groups), 7)
            for group in dialog.groups.values():
                with self.subTest(category=group.category):
                    row = group.preview
                    self.assertGreater(len(self._segments(row)), 3)
                    self._assert_fits(row)
                    self.assertTrue(group.details.toPlainText().startswith(compact_numbers(group.numbers)))
                    self.assertIn(f'共 {len(group.numbers)} 个', row.text())
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)

    def test_short_continuous_range_is_shown_in_full_without_ellipsis(self):
        row = self._label()
        text = _fit_number_preview('A1-A1370', 1370, 760, row.fontMetrics())
        self.assertEqual(text, 'A1-A1370')

    def test_narrow_layout_never_shows_half_an_account_or_range(self):
        row = self._label()
        source = 'A10000-A19999,A30000-A39999,A50000-A59999'
        for width in (1, 50, 100, 180, 260):
            with self.subTest(width=width):
                text = _fit_number_preview(source, 30000, width, row.fontMetrics())
                if text.startswith('A'):
                    identifiers = text.split('…')[0]
                    self.assertRegex(identifiers, re.compile(r'^A\d+(?:-A\d+)?(?:,A\d+(?:-A\d+)?)*$'))
                    self.assertEqual(identifiers.split(','), source.split(',')[:len(identifiers.split(','))])

    def test_summary_row_reserves_existing_count_suffix_without_duplicate_total(self):
        row = self._label()
        full = compact_numbers(range(1, 180, 7))
        suffix = '（共 26 个，有效 URL 26 个）'
        text = _fit_number_preview(full, 26, 480, row.fontMetrics(), prefix='输入账号：', suffix=suffix)
        self.assertTrue(text.startswith('输入账号：'))
        self.assertTrue(text.endswith(suffix))
        self.assertEqual(text.count('共 26 个'), 1)
        self.assertIn('…', text)

    def test_summary_full_list_control_tracks_elision_and_remains_open_when_widened(self):
        owner = QWidget()
        owner.show()
        line = _SelectionLine('输入账号：', compact_numbers(range(1, 100, 7)), '', 15, owner)
        try:
            line.resize(260, 260)
            line.show()
            self.app.processEvents()
            toggle = line.findChild(QToolButton, 'selectionToggle')
            self.assertTrue(line.preview.truncated)
            self.assertFalse(toggle.isHidden())
            toggle.click()
            self.app.processEvents()
            edit = line.findChild(QTextEdit)
            self.assertFalse(edit.isHidden())
            self.assertEqual(edit.toPlainText(), line.preview.identifiers)
            line.resize(1600, 260)
            self.app.processEvents()
            self.assertFalse(line.preview.truncated)
            self.assertFalse(toggle.isHidden())
            self.assertFalse(edit.isHidden())
            toggle.click()
            self.app.processEvents()
            self.assertTrue(edit.isHidden())
            self.assertTrue(toggle.isHidden())
        finally:
            owner.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_resize_does_not_change_counts_sources_or_default_choice(self):
        value = original.preview(count=1370)
        with self.dialog(value) as (dialog, _):
            before = {key: group.details.toPlainText() for key, group in dialog.groups.items()}
            dialog.resize(600, 600)
            self.app.processEvents()
            self.assertEqual({key: group.details.toPlainText() for key, group in dialog.groups.items()}, before)
            self.assertEqual(dialog.choice, 'cancel')
            self.assertTrue(dialog.cancel_button.isDefault())
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
