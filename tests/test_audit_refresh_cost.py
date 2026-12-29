"""Repeated refreshes must retain identity and content checks."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication

from douk_manager.core.search_paths import DirectoryIdentity, FileIdentity, UnsafeSearchPath
from douk_manager.ui.dialogs.master_persist_confirm import ContentSizedLabel
from douk_manager.ui.pages.account_search_model import AccountSearchModel


class AuditRefreshCostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'master.json'
        self.path.write_bytes(b'{"accounts_urls":[{"mark":"one"}]}')
        self.model = AccountSearchModel()
        self.assertTrue(self.model.refresh_master(self.path))

    def test_same_version_still_reads_and_revalidates_both_identities(self):
        row = self.model.master_at(0)
        calls = []
        resolve = Path.resolve

        def measured(path, *, strict=False):
            calls.append((path, strict))
            return resolve(path, strict=strict)

        with patch.object(Path, 'resolve', measured), patch.object(
                Path, 'read_bytes', autospec=True, side_effect=Path.read_bytes) as read, patch(
                'douk_manager.ui.pages.account_search_model.json.loads',
                side_effect=AssertionError('unchanged content was decoded again')):
            self.assertFalse(self.model.refresh_master(self.path))
        read.assert_called_once_with(self.path)
        self.assertEqual(calls, [(self.path.parent, True), (self.path, True)] * 2)
        self.assertIs(row, self.model.master_at(0))

    def test_same_length_and_mtime_do_not_mask_new_content(self):
        old = self.path.stat()
        self.path.write_bytes(self.path.read_bytes().replace(b'one', b'two'))
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertTrue(self.model.refresh_master(self.path))
        self.assertEqual(self.model.master_at(0).mark, 'two')

    def test_identity_loss_on_matching_bytes_clears_and_reloads(self):
        with patch.object(FileIdentity, 'is_current', return_value=False):
            self.assertTrue(self.model.refresh_master(self.path))
        self.assertTrue(self.model.read_error)
        self.assertIsNone(self.model.master_version)
        self.assertEqual(self.model.rowCount(), 0)
        self.assertTrue(self.model.refresh_master(self.path))
        self.assertEqual(self.model.rowCount(), 1)
        self.path.unlink()
        self.assertTrue(self.model.refresh_master(self.path))
        self.assertEqual(self.model.rowCount(), 0)

    def test_distinct_boundary_is_enforced(self):
        sibling = self.path.parent / 'other'
        sibling.mkdir()
        with self.assertRaises(UnsafeSearchPath):
            DirectoryIdentity.capture(self.path.parent, sibling)


class WrappedHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_measurement_reuse_and_geometry_changes(self):
        label = ContentSizedLabel('账号进度 synthetic ' * 12)
        self.addCleanup(label.deleteLater)

        def check(width):
            m = label.contentsMargins()
            usable = max(1, width - m.left() - m.right() - 2 * label.margin())
            metrics = label.fontMetrics()
            text = metrics.boundingRect(QRect(0, 0, usable, 16777215),
                                        Qt.TextFlag.TextWordWrap, label.text()).height()
            expected = max(metrics.lineSpacing(), text) + m.top() + m.bottom() + 2 * label.margin()
            self.assertEqual(label.heightForWidth(width), expected)

        check(121)
        with patch.object(label, '_measure_wrapped_height',
                          side_effect=AssertionError('identical layout remeasured')):
            check(121)
        check(357)
        label.setText('短')
        check(357)
        font = label.font()
        font.setPixelSize(27)
        label.setFont(font)
        check(357)
        label.setContentsMargins(3, 5, 7, 9)
        label.setMargin(4)
        check(357)
        label.setText('可换行 ' * 50)
        check(120)
        check(480)
        label.setText('')
        check(480)
