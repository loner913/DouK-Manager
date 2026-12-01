from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame, QListWidgetItem, QPushButton
from PySide6.QtTest import QTest
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_modern_feature_reflow as reflow_tests


class QueuePageLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_interruption_entries_are_in_runtime_control_and_do_not_start_any_task(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                control=window.queue_save_interruption_button.parentWidget()
                self.assertEqual(control.objectName(),'queueControl')
                self.assertIs(window.queue_resume_saved_button.parentWidget(),control)
                self.assertEqual(window.queue_resume_saved_button.text(),'继续已保存任务')
                self.assertFalse(window.queue_active)
                self.assertIsNone(getattr(window,'_interruption_resume_dialog',None))
            finally:helper._dispose_window(window)

    def test_real_window_reuses_controls_and_has_one_primary(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                wrapper=window.modern_feature_pages['download-queue']
                self.assertIsNone(wrapper.layout_reflow_error)
                page=wrapper.legacy_page
                for name in ('queueArrangement','queueControl','queueMonitor','queueAuxiliary'):
                    self.assertIsNotNone(page.findChild(QFrame,name))
                buttons=[b for b in page.findChildren(QPushButton) if b.property('legacyRole')=='primary']
                self.assertEqual(buttons,[window.queue_run_button])
                self.assertTrue(page.isAncestorOf(window.task_list))
                self.assertIs(window.queue_monitor_widget.output,window.queue_output)
                self.assertEqual(window.queue_activate_button.property('legacyRole'),'tertiary')
                self.assertTrue(window.queue_pause_console.isChecked())
                self.assertFalse(window.queue_shutdown.isChecked())
                item=QListWidgetItem('【未勾选】 合成模板.json')
                item.setData(Qt.ItemDataRole.UserRole,str(Path(directory)/'Data/Tasks/合成模板.json'))
                item.setCheckState(Qt.CheckState.Unchecked);window.task_list.addItem(item)
                item.setCheckState(Qt.CheckState.Checked);window.task_list.setCurrentItem(item)
                self.assertIn('已选 1',window.queue_selected_count.text())
                self.assertIn('高亮第',window.queue_highlight_count.text())
            finally:helper._dispose_window(window)

    def test_countdown_is_one_band_updates_seconds_and_keeps_cancel_connection(self):
        from douk_manager.gui import MainWindow
        from PySide6.QtGui import QImage, QPainter, QPalette
        from PySide6.QtWidgets import QStyle, QStyleOptionButton
        from test_phase3_dark_color_scope import contrast
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        calls=[]
        with tempfile.TemporaryDirectory() as directory, patch.object(MainWindow,'_queue_cancel_shutdown',new=lambda *args:calls.append(args)):
            window=helper._window(Path(directory))
            try:
                # This test projects display-only states; real idle polling
                # would correctly replace them. Match the capture fixture.
                for timer in (window._modern_status_timer,window.poll_timer,
                              window.modern_overview._timer,window.modern_overview._clock_timer):
                    timer.stop()
                window.resize(2560,1400);window.navigate_to_page_label('下载队列')
                view=window.queue_monitor_widget
                cancel=view.cancel_shutdown
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    view.render(window._queue_monitor_state,phase=4,status='准备关机',shutdown_seconds=45)
                    self.app.processEvents();QTest.qWait(30)
                    self.assertTrue(view.countdown_notice.isVisible())
                    self.assertFalse(view.notice.isVisible())
                    self.assertIs(cancel.parentWidget(),view.countdown_notice)
                    self.assertEqual(view.countdown_remaining.text(),'剩余 45 秒')
                    self.assertLess(abs(view.countdown_remaining.geometry().center().y()-cancel.geometry().center().y()),3)
                    self.assertGreater(cancel.x(),view.countdown_remaining.geometry().right())
                    self.assertEqual(cancel.height(),40)
                    palette=cancel.palette()
                    foreground=palette.color(QPalette.ColorRole.ButtonText).name()
                    background=palette.color(QPalette.ColorRole.Button).name()
                    self.assertEqual(foreground,'#ffffff')
                    self.assertEqual(background,'#b84a00')
                    self.assertGreaterEqual(contrast(foreground,background),4.5)
                    band=view.countdown_notice.grab().toImage()
                    band_fill=band.pixelColor(3,band.height()//2).name()
                    # Read actual rendered fills for normal / hover / pressed.
                    # Drawing a style option never invokes shutdown or cancel.
                    fills=[]
                    for state in (QStyle.StateFlag.State_Enabled,
                                  QStyle.StateFlag.State_Enabled|QStyle.StateFlag.State_MouseOver,
                                  QStyle.StateFlag.State_Enabled|QStyle.StateFlag.State_Sunken):
                        option=QStyleOptionButton();option.initFrom(cancel)
                        option.state=state;option.text=cancel.text()
                        image=QImage(cancel.size(),QImage.Format.Format_ARGB32)
                        image.fill(Qt.GlobalColor.transparent)
                        painter=QPainter(image)
                        cancel.style().drawControl(QStyle.ControlElement.CE_PushButton,option,painter,cancel)
                        painter.end()
                        fill=image.pixelColor(8,cancel.height()//2).name()
                        fills.append(fill)
                        self.assertGreaterEqual(contrast('#ffffff',fill),4.5)
                        self.assertNotEqual(fill,band_fill)
                        self.assertGreaterEqual(contrast(image.pixelColor(0,cancel.height()//2).name(),band_fill),3)
                    self.assertNotEqual(fills[0],fills[1])
                    self.assertEqual(fills,['#b84a00','#a34000','#8c3600'])
                    view.render(window._queue_monitor_state,phase=4,status='准备关机',shutdown_seconds=9)
                    self.assertEqual(view.countdown_remaining.text(),'剩余 9 秒')
                cancel.click()
                self.assertEqual(len(calls),1)
                self.assertIs(calls[0][0],window)
                window.resize(1279,1400);self.app.processEvents();QTest.qWait(30)
                self.assertEqual(cancel.height(),32)
                view.render(window._queue_monitor_state,status='尚未启动')
                self.assertFalse(view.countdown_notice.isVisible())
                self.assertFalse(cancel.isVisible())
            finally:helper._dispose_window(window)

    def test_all_disabled_monitor_stays_neutral_and_cleanup_is_disabled(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                window.queue_screenshot_mode.setCurrentIndex(window.queue_screenshot_mode.findData('none'))
                window.queue_index_mode.setCurrentIndex(window.queue_index_mode.findData('none'))
                self.assertFalse(window.queue_cleanup.isEnabled())
                state=window._queue_monitor_state
                window.queue_monitor_widget.render(state,phase=4,status='已完成')
                frame,dot,sub=window.queue_monitor_widget.flow_nodes[3]
                self.assertEqual(frame.property('queueFlow'),'disabled')
                self.assertEqual(dot.text(),'—')
                self.assertEqual(sub.text(),'未启用，已跳过')
                self.assertEqual(window.queue_monitor_widget.flow_nodes[4][0].property('queueFlow'),'completed')
                self.assertTrue(all(label.text()=='未启用' for dot,label in window.queue_monitor_widget.stage_labels.values()))
            finally:helper._dispose_window(window)

    def test_destroyed_list_cannot_be_accessed_by_count_callbacks(self):
        from shiboken6 import delete
        from douk_manager.gui import MainWindow
        from types import SimpleNamespace
        from PySide6.QtWidgets import QListWidget, QLabel
        view=QListWidget();label=QLabel()
        owner=SimpleNamespace(task_list=view,queue_selected_count=label)
        delete(view)
        MainWindow._queue_counts_changed(owner)
        self.assertEqual(label.text(),'')

    def test_v1_1_groups_keep_steps_logs_and_actions_aligned_in_both_themes(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                window.resize(2560,1400)
                window.navigate_to_page_label('下载队列')
                view=window.queue_monitor_widget
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    window._queue_monitor_state.configure('queue','queue',True)
                    view.render(window._queue_monitor_state,description='勾选模板后，可从运行控制区开始运行。')
                    self.app.processEvents();QTest.qWait(30)
                    self.assertTrue(view.log_panel.isAncestorOf(window.queue_output))
                    self.assertLess(view.post_band.geometry().bottom(),view.log_panel.geometry().top())
                    previous_right=-1
                    for index,(dot,status) in enumerate(view.stage_labels.values(),1):
                        self.assertTrue(view.post_band.isAncestorOf(dot))
                        self.assertIs(dot.parentWidget(),status.parentWidget())
                        step=dot.parentWidget()
                        self.assertGreater(step.x(),previous_right)
                        self.assertGreater(status.x(),step.width()-status.width()-5)
                        self.assertEqual(dot.text(),str(index))
                        previous_right=step.geometry().right()
                    # The description follows its title instead of being distributed across the card.
                    title_right=view.current.mapTo(view,view.current.rect().topRight()).x()
                    self.assertLess(view.description.mapTo(view,view.description.rect().topLeft()).x()-title_right,25)
                    self.assertGreater(window.queue_run_button.width(),window.queue_pause_button.width()*2)
                    self.assertEqual(window.queue_pause_button.width(),130)
                    self.assertEqual(window.queue_move_target.width(),190)
                    self.assertEqual(window.queue_move_position.width(),78)
                    self.assertGreaterEqual(window.task_list.height(),116)
                    self.assertEqual(window.queue_output.height(),176)
                    self.assertEqual(window.queue_run_button.height(),40)
                    self.assertEqual(window.queue_pause_button.height(),40)
                    for line in view.parentWidget().findChildren(QFrame):
                        if line.property('queueDivider') and not line.property('queueDividerVertical'):
                            self.assertEqual(line.height(),1)
                            self.assertGreater(line.width(),100)
                    self.assertGreaterEqual(view.post_scope.width(),view.post_scope.fontMetrics().horizontalAdvance(view.post_scope.text()))
                    for frame,dot,sub in view.flow_nodes:
                        self.assertLess(dot.x(),18)
                        self.assertLess(sub.mapTo(frame,sub.rect().topLeft()).x()-dot.geometry().right(),18)
                window.resize(1279,1400);self.app.processEvents();QTest.qWait(30)
                self.assertEqual(window.queue_run_button.height(),32)
                self.assertEqual(window.queue_pause_button.height(),32)
                self.assertEqual(window.queue_move_position.height(),32)
            finally:helper._dispose_window(window)

    def test_template_capacity_tracks_model_count_in_both_themes(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                window.resize(2560,1400);window.navigate_to_page_label('下载队列')
                view=window.task_list
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    # Grow, shrink, clear/reset and refill through real model signals.
                    for count,height in ((0,116),(1,116),(3,116),(6,218),(8,286),
                                         (24,286),(30,286),(8,286),(6,218),
                                         (3,116),(1,116),(0,116),(6,218)):
                        with self.subTest(mode=mode.value,count=count):
                            if count==0:view.clear()
                            while view.count()>count:view.takeItem(view.count()-1)
                            while view.count()<count:
                                item=QListWidgetItem(f'合成容量模板_{view.count()+1:02d}.json')
                                item.setData(Qt.ItemDataRole.UserRole,str(Path(directory)/'Data/Tasks'/item.text()))
                                item.setCheckState(Qt.CheckState.Unchecked)
                                view.addItem(item)
                            self.app.processEvents()
                            self.assertGreaterEqual(view.height(),height)
                            self.assertEqual(view.minimumHeight(),height)
                            self.assertEqual(view.maximumHeight(),16777215)
                            self.assertEqual(window.queue_selected_count.text(),f'已选 0 / {count}')
                            if count:
                                self.assertEqual(view.visualItemRect(view.item(0)).height(),34)
                                self.assertEqual(view.visualItemRect(view.item(count-1)).height(),34)
                            if count>8:self.assertGreater(view.verticalScrollBar().maximum(),0)
            finally:helper._dispose_window(window)

    def test_template_capacity_overflow_preserves_selection_and_scrolling(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                window.resize(2560,1400);window.navigate_to_page_label('下载队列')
                view=window.task_list
                # Match the existing enabled synthetic UI fixture; no real engine runs.
                from douk_manager.startup import StartupState
                for timer in (window._modern_status_timer,window.poll_timer,
                              window.modern_overview._timer,window.modern_overview._clock_timer):
                    timer.stop()
                window.controller.startup_state=StartupState.READY
                window._apply_action_gate()
                self.assertTrue(view.isEnabled())
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode);view.clear()
                    for number in range(1,31):
                        item=QListWidgetItem(f'合成容量模板_{number:02d}.json')
                        item.setData(Qt.ItemDataRole.UserRole,str(Path(directory)/'Data/Tasks'/item.text()))
                        item.setCheckState(Qt.CheckState.Unchecked);view.addItem(item)
                    self.app.processEvents()
                    first,last=view.item(0),view.item(29)
                    first.setCheckState(Qt.CheckState.Checked)
                    view.scrollToItem(last);self.app.processEvents()
                    self.assertGreater(view.verticalScrollBar().value(),0)
                    self.assertTrue(view.viewport().rect().contains(view.visualItemRect(last).center()))
                    # A normal click in the text area keeps whole-row checking and highlighting.
                    QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,
                                     pos=view.visualItemRect(last).center())
                    self.assertIs(view.currentItem(),last)
                    self.assertEqual(last.checkState(),Qt.CheckState.Checked)
                    self.assertEqual(window.queue_selected_count.text(),'已选 2 / 30')
                    self.assertEqual(window.queue_highlight_count.text(),'高亮第 30 项')
                    self.assertGreaterEqual(view.height(),286)
                    # Display-only model reordering preserves identities and checked states.
                    moved=view.takeItem(29);view.insertItem(0,moved);view.setCurrentItem(moved)
                    view.scrollToItem(moved);self.app.processEvents()
                    self.assertIs(view.item(0),last)
                    self.assertEqual(first.checkState(),Qt.CheckState.Checked)
                    self.assertEqual(last.checkState(),Qt.CheckState.Checked)
                    self.assertEqual(window.queue_selected_count.text(),'已选 2 / 30')
                    self.assertEqual(window.queue_highlight_count.text(),'高亮第 1 项')
                    while view.count()>6:view.takeItem(view.count()-1)
                    self.app.processEvents()
                    self.assertGreaterEqual(view.height(),218)
                    self.assertEqual(window.queue_selected_count.text(),'已选 2 / 6')
                    self.assertEqual(view.verticalScrollBar().maximum(),0)
            finally:helper._dispose_window(window)

    def test_template_refresh_restores_highlight_summary_with_same_current_item(self):
        helper=reflow_tests.ModernFeatureReflowTests();helper.app=self.app
        with tempfile.TemporaryDirectory() as directory:
            window=helper._window(Path(directory))
            try:
                for timer in (window._modern_status_timer,window.poll_timer,
                              window.modern_overview._timer,window.modern_overview._clock_timer):
                    timer.stop()
                window.resize(2560,1400);window.navigate_to_page_label('下载队列')
                view=window.task_list
                paths=tuple(Path(directory)/'Data/Tasks'/f'刷新容量模板_{i:02d}.json' for i in range(1,31))
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode);view.clear()
                    window._render_task_paths(paths[:3])
                    view.item(0).setCheckState(Qt.CheckState.Checked)
                    view.item(1).setCheckState(Qt.CheckState.Checked)
                    view.setCurrentRow(1)
                    for count,height in ((3,116),(6,218),(24,286),(30,286),(6,218),(3,116)):
                        with self.subTest(mode=mode.value,count=count):
                            window._render_task_paths(paths[:count]);self.app.processEvents()
                            self.assertEqual(view.currentItem().data(Qt.ItemDataRole.UserRole),str(paths[1]))
                            self.assertEqual(view.currentRow(),1)
                            self.assertEqual(window.queue_highlight_count.text(),'高亮第 2 项')
                            self.assertEqual(window.queue_selected_count.text(),f'已选 2 / {count}')
                            checked={view.item(i).data(Qt.ItemDataRole.UserRole) for i in range(view.count())
                                     if view.item(i).checkState()==Qt.CheckState.Checked}
                            self.assertEqual(checked,{str(paths[0]),str(paths[1])})
                            self.assertGreaterEqual(view.height(),height)
            finally:helper._dispose_window(window)

    def test_flexible_template_list_grows_and_keeps_column_bottoms_equal(self):
        from PySide6.QtCore import QPoint
        helper = reflow_tests.ModernFeatureReflowTests(); helper.app = self.app
        with tempfile.TemporaryDirectory() as directory:
            window = helper._window(Path(directory))
            try:
                window.resize(2560,1400); window.navigate_to_page_label('下载队列')
                tools = window.findChild(QFrame,'queueAuxiliary')
                control = window.findChild(QFrame,'queueControl')
                view = window.task_list
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode); self.app.processEvents(); QTest.qWait(30)
                    self.assertTrue(view.property('queueFlexibleHeight'))
                    self.assertGreaterEqual(view.height(),116)
                    self.assertLessEqual(abs(tools.mapTo(window,QPoint(0,tools.height())).y() - control.mapTo(window,QPoint(0,control.height())).y()),1)
                    previous = view.height()
                    control.setMinimumHeight(control.height()+80)
                    self.app.processEvents(); QTest.qWait(30)
                    self.assertGreaterEqual(view.height(),previous+70)
                    self.assertLessEqual(abs(tools.mapTo(window,QPoint(0,tools.height())).y() - control.mapTo(window,QPoint(0,control.height())).y()),1)
            finally:
                helper._dispose_window(window)

    def test_narrow_queue_stacks_columns_without_horizontal_content_overflow(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QScrollArea
        helper = reflow_tests.ModernFeatureReflowTests(); helper.app = self.app
        with tempfile.TemporaryDirectory() as directory:
            window = helper._window(Path(directory))
            try:
                window.resize(1080,700); window.navigate_to_page_label('下载队列')
                tools = window.findChild(QFrame,'queueAuxiliary')
                control = window.findChild(QFrame,'queueControl')
                for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                    window._modern_theme.set_mode(mode); self.app.processEvents(); QTest.qWait(30)
                    self.assertGreaterEqual(control.mapTo(window,QPoint(0,0)).y(),tools.mapTo(window,QPoint(0,tools.height())).y())
                    scroll = control.parentWidget()
                    while scroll is not None and not isinstance(scroll,QScrollArea):
                        scroll = scroll.parentWidget()
                    self.assertIsNotNone(scroll)
                    self.assertEqual(scroll.horizontalScrollBar().maximum(),0)
                    self.assertEqual(window.queue_save_interruption_button.parentWidget().objectName(),'queueControl')
            finally:
                helper._dispose_window(window)
