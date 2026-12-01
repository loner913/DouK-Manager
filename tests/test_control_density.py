import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

from douk_manager.startup import StartupState
from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_ui_shell as fixture


class ControlDensityTests(unittest.TestCase):
    _window = fixture.ModernUiShellTests._window
    _dispose_window = fixture.ModernUiShellTests._dispose_window

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        state = patch.dict(os.environ, {'DOUK_MANAGER_UI_STATE_PATH': str(self.root/'ui.ini')})
        state.start()
        self.addCleanup(state.stop)
        self.window = self._window(self.root)
        self.addCleanup(self._dispose_window, self.window)
        for timer in (self.window._modern_status_timer, self.window.poll_timer,
                      self.window.modern_overview._timer, self.window.modern_overview._clock_timer):
            timer.stop()
        self.window.controller.startup_state = StartupState.READY
        self.window._apply_action_gate()
        self.window.navigate_to_page_label('账号任务')

    def size(self, width):
        self.window.resize(width, 1400)
        self.app.processEvents()

    def test_actual_controls_are40_or32_at_the_exact_adopted_breakpoint(self):
        w=self.window
        controls=(w.task_expression,w.task_earliest_mode,w.task_private_days,w.task_preview_button)
        for width,height,mode in ((1280,40,'comfortable'),(1279,32,'dense'),(2560,40,'comfortable')):
            self.size(width)
            for control in controls:
                self.assertEqual(control.height(),height,(width,type(control).__name__,control.minimumHeight(),control.maximumHeight()))
                self.assertEqual(control.property('density'),mode)

    def test_all_collected_real_controls_obey_height_without_changing_font_or_values(self):
        w=self.window
        w.task_expression.setText('A1-A50')
        w.task_private_days.setValue(7)
        self.size(2560)
        controls=w._control_density.controls
        self.assertGreater(len(controls),50)
        before={id(c):(c.font().toString(),c.isEnabled(),c.isCheckable() if isinstance(c,QPushButton) else None) for c in controls}
        for width,height in ((1279,32),(2560,40)):
            self.size(width)
            for c in controls:
                self.assertEqual(c.height(),height,(type(c).__name__,c.objectName(),getattr(c,'text',lambda:'')()))
                self.assertEqual((c.font().toString(),c.isEnabled(),c.isCheckable() if isinstance(c,QPushButton) else None),before[id(c)])
        self.assertEqual(w.task_expression.text(),'A1-A50')
        self.assertEqual(w.task_private_days.value(),7)

    def test_protected_surfaces_and_table_rows_keep_existing_size_policy(self):
        w=self.window
        targets=(w.modern_header.theme_button,w.modern_header.search,w.modern_sidebar.activity_button,
                 w.task_output,w.task_list,w.activity_center.close_button)
        before=[(c.minimumSize(),c.maximumSize(),c.property('density')) for c in targets]
        row_height=w.result_table.verticalHeader().defaultSectionSize()
        for width in (2560,1279,1280):
            self.size(width)
            self.assertEqual([(c.minimumSize(),c.maximumSize(),c.property('density')) for c in targets],before)
            self.assertEqual(w.result_table.verticalHeader().defaultSectionSize(),row_height)
        self.assertTrue(all(button.property('density') is None for _,button in w.log_locator_page.source_buttons))

    def test_composite_editors_and_modal_controls_do_not_get_independent_density(self):
        w=self.window
        for editor in w.task_private_days.findChildren(QLineEdit):
            self.assertIsNone(editor.property('density'))
        dialog=TaskDeleteConfirmDialog(w,(self.root/'Data/Tasks/synthetic.json',))
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        before=dialog.size(),dialog.no_button.size()
        self.size(1279)
        w._control_density.set_width(w.width(),force=True)
        self.assertEqual((dialog.size(),dialog.no_button.size()),before)
        self.assertIsNone(dialog.no_button.property('density'))
        dialog.reject()
        self.assertFalse(dialog.delete_requested)

    def test_theme_switch_preserves_density_and_does_not_add_a_density_preference(self):
        for width,height in ((1279,32),(2560,40)):
            self.size(width)
            for mode in (ThemeMode.DARK,ThemeMode.LIGHT):
                self.window._modern_theme.set_mode(mode)
                self.app.processEvents()
                self.assertEqual(self.window.task_expression.height(),height)
                self.assertEqual(self.window.task_preview_button.height(),height)
        keys=self.window._window_state_store._settings.allKeys()
        self.assertFalse(any('density' in key for key in keys))

    def test_reduced_motion_checkbox_is_immediate_and_survives_theme_and_page_changes(self):
        w=self.window
        w.navigate_to_page_label('设置')
        self.assertFalse(w.reduced_motion_checkbox.isChecked())
        w.reduced_motion_checkbox.setChecked(True)
        self.assertTrue(w.activity_center._reduced_motion)
        self.assertTrue(w._window_state_store.load_reduced_motion().enabled)
        w._modern_theme.set_mode(ThemeMode.DARK)
        w.navigate_to_page_label('账号任务')
        w.navigate_to_page_label('设置')
        self.assertTrue(w.reduced_motion_checkbox.isChecked())
        with patch.object(w._window_state_store,'save_reduced_motion',return_value=False):
            w.reduced_motion_checkbox.setChecked(False)
        self.assertFalse(w.activity_center._reduced_motion)
        self.assertIn('本次已生效',w.reduced_motion_status.text())
        self.assertTrue(w._window_state_store.load_reduced_motion().enabled)
