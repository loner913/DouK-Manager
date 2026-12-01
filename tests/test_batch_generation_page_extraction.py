from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QSpinBox, QTextEdit

from douk_manager.gui import MainWindow
from douk_manager.ui.pages.legacy_page import ModernLegacyPage


class BatchOwner:
    _spin = staticmethod(MainWindow._spin)
    _earliest_combo = staticmethod(MainWindow._earliest_combo)

    def __init__(self):
        self.controller = SimpleNamespace(paths=SimpleNamespace(tasks=Path('synthetic-tasks')))
        self.generated = 0
        self.opened = []

    def _generate_batches(self):
        self.generated += 1

    def _open_path(self, path):
        self.opened.append(path)


class BatchGenerationPageExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self):
        owner = BatchOwner()
        page = MainWindow._batch_tab(owner)
        controls = {name: getattr(owner, name) for name in (
            'batch_start', 'batch_end', 'batch_size', 'batch_earliest_mode',
            'batch_earliest_value', 'batch_output')}
        wrapper = ModernLegacyPage(page, slug='batch-generation', title='批次生成', subtitle='')
        self.addCleanup(self._dispose, wrapper)
        return owner, page, wrapper, controls

    def _dispose(self, wrapper):
        wrapper.hide()
        wrapper.deleteLater()
        self.app.processEvents()

    def test_original_owner_controls_survive_modern_reflow(self):
        owner, page, wrapper, controls = self._page()
        self.assertIs(wrapper.legacy_page, page)
        self.assertIsNone(wrapper.layout_reflow_error)
        self.assertEqual(wrapper.layout_profile, 'batch-generation')
        self.assertTrue(page.property('legacyReflowed'))
        for name, control in controls.items():
            self.assertIs(getattr(owner, name), control)
            self.assertTrue(page.isAncestorOf(control), name)
        for kind, expected in ((QSpinBox, 3), (QComboBox, 1), (QLineEdit, 4), (QTextEdit, 1)):
            self.assertEqual(len(page.findChildren(kind)), expected)
        for spin, value in ((owner.batch_start, 1), (owner.batch_end, 1392), (owner.batch_size, 250)):
            self.assertEqual((spin.minimum(), spin.maximum(), spin.value()), (1, 100000, value))
            self.assertEqual(spin.buttonSymbols(), QSpinBox.ButtonSymbols.NoButtons)
        self.assertEqual([owner.batch_earliest_mode.itemData(i) for i in range(3)], ['keep', 'empty', 'custom'])
        self.assertTrue(owner.batch_output.isReadOnly())

    def test_actions_call_original_owner_once_and_resolve_current_task_path(self):
        owner, page, wrapper, controls = self._page()
        buttons = {button.text(): button for button in page.findChildren(QPushButton)}
        self.assertEqual(set(buttons), {'生成全部批次任务', '打开任务目录'})
        self.assertEqual(owner.generated, 0)
        self.assertEqual(owner.opened, [])
        buttons['生成全部批次任务'].click()
        self.assertEqual(owner.generated, 1)
        owner.controller.paths.tasks = Path('synthetic-current-tasks')
        buttons['打开任务目录'].click()
        self.assertEqual(owner.opened, [Path('synthetic-current-tasks')])
        self.assertEqual(owner.generated, 1)


if __name__ == '__main__':
    unittest.main()
