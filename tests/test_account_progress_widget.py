from dataclasses import replace
from types import SimpleNamespace
import unittest
from PySide6.QtWidgets import QApplication, QWidget, QLabel
from PySide6.QtCore import Qt
from douk_manager.core.download_progress import DownloadProgressSnapshot
from douk_manager.ui.dialogs.cancel_queue_confirm import CancelQueuePreview, CancelQueueConfirmDialog
from douk_manager.ui.pages.queue_page import AccountProgressWidget
from douk_manager.ui.theme.theme_manager import ThemeManager, ThemeMode


class AccountProgressWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])

    def test_repeated_progress_preserves_style_but_updates_data_and_theme(self):
        class CountStyles(AccountProgressWidget):
            changes = 0
            def setStyleSheet(self, style):
                self.changes += 1
                super().setStyleSheet(style)

        owner = QWidget()
        owner._modern_theme = ThemeManager(parent=owner)
        owner._modern_theme.set_mode(ThemeMode.LIGHT)
        widget = CountStyles(owner)
        self.addCleanup(owner.close)
        snapshot = DownloadProgressSnapshot(10, completed=2, logged_total=10, current=3, last_activity=98)
        widget.render_progress(snapshot, now=100)
        previous = widget.changes
        first_icon = widget.notice_icon.pixmap().cacheKey()
        for i in range(25):
            widget.render_progress(replace(snapshot, completed=3, current=4, files=i), now=100)
        self.assertEqual(widget.done.text(), "3")
        self.assertEqual(widget.changes, previous)
        self.assertEqual(widget.notice_icon.pixmap().cacheKey(), first_icon)
        light = widget.styleSheet()
        owner._modern_theme.set_mode(ThemeMode.DARK)
        widget.render_progress(snapshot, now=100)
        self.assertNotEqual(widget.styleSheet(), light)
        widget.render_progress(replace(snapshot, completed=10, terminal_count=10), now=100)
        self.assertEqual(widget.notice.property("progressTone"), "success")
        self.assertNotEqual(widget.notice_icon.pixmap().cacheKey(), first_icon)

    def test_nine_states_and_light_dark_reminder_have_correct_semantics(self):
        owner=QWidget(); owner._modern_theme=ThemeManager(parent=owner)
        widget=AccountProgressWidget(owner); widget.resize(1100,430)
        normal=DownloadProgressSnapshot(10,completed=2,logged_total=10,current=3,files=24,last_activity=98)
        states=[normal,DownloadProgressSnapshot(10),replace(normal,current=10,completed=9),
                replace(normal,completed=10,terminal_count=10),replace(normal,completed=7,terminal_count=7),
                replace(normal,completed=4,current=5,interrupted=True),
                DownloadProgressSnapshot(200,completed=49,current=50,last_activity=35),
                replace(normal,unavailable=True),replace(normal,logged_total=20)]
        try:
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                owner._modern_theme.set_mode(mode)
                for index,snapshot in enumerate(states):
                    widget.render_progress(snapshot,now=100); widget.show(); self.app.processEvents()
                    self.assertEqual(widget.done.text(),str(snapshot.completed))
                    self.assertEqual(widget.meter.isHidden(),snapshot.mismatch)
                    self.assertEqual(widget.notice.property('progressTone')=='success',index==3)
                    self.assertNotIn('private',widget.current.text())
                    if index == 5:
                        from PySide6.QtGui import QPalette
                        from test_phase3_dark_color_scope import contrast
                        foreground=widget.notice_text.palette().color(QPalette.ColorRole.WindowText).name()
                        background=widget.notice.grab().toImage().pixelColor(widget.notice.width()-20,widget.notice.height()//2).name()
                        self.assertEqual(background, '#381b23' if mode is ThemeMode.DARK else '#fff1f2')
                        self.assertEqual(widget.notice_text.text(), '运行已中断。\n未收到账号收尾结果，保留此前已确认完成的账号，后续结果仍须汇总核对。')
                        self.assertGreaterEqual(contrast(foreground,background),4.5,(mode.value,foreground,background))
                widget.render_progress(states[3],now=100)
                self.assertIn('下载是否成功以最终账号汇总为准',widget.notice_text.text())
                self.assertIn('#75DBAB' if mode is ThemeMode.DARK else '#0E7C4A',widget.styleSheet())
        finally: widget.close(); widget.deleteLater(); owner.deleteLater(); self.app.processEvents()

    def test_labels_wrap_inside_1279_and_wide_panel_without_metric_overlap(self):
        owner=QWidget(); widget=AccountProgressWidget(owner)
        try:
            for width in (980,2200):
                widget.render_progress(DownloadProgressSnapshot(1724,completed=1723,current=1724,logged_total=2000,issue='账号计数待核对'),now=100)
                widget.resize(width,widget.sizeHint().height())
                widget.show(); self.app.processEvents()
                self.assertLess(widget.done.geometry().right(),widget.percentage.geometry().left())
                self.assertGreater(widget.notice_text.width(),0)
                self.assertGreaterEqual(widget.height(),widget.minimumSizeHint().height())
                for label in widget.findChildren(QLabel):
                    self.assertLessEqual(label.mapTo(widget,label.rect().bottomRight()).x(),widget.width())
        finally: widget.close(); widget.deleteLater(); owner.deleteLater(); self.app.processEvents()

    def test_detail_text_and_notice_icon_align_in_both_themes_and_widths(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QVBoxLayout
        owner=QWidget();owner.setProperty("legacyRoot",True)
        owner._modern_theme=ThemeManager(parent=owner)
        layout=QVBoxLayout(owner);layout.setContentsMargins(0,0,0,0)
        widget=AccountProgressWidget(owner,owner);layout.addWidget(widget)
        normal=DownloadProgressSnapshot(10,completed=2,logged_total=10,current=3,files=24,last_activity=98)
        scenarios=[("success",replace(normal,completed=10,terminal_count=10)),
                   ("warning",replace(normal,completed=7,terminal_count=7)),
                   ("warning",DownloadProgressSnapshot(200,completed=49,logged_total=200,current=50,last_activity=35)),
                   ("danger",replace(normal,completed=4,current=5,interrupted=True)),
                   ("warning",replace(normal,logged_total=20))]
        titles=("本模板已记录成功文件","最近作品记录","下载引擎日志","总数核对")
        try:
            owner.resize(980,1000);owner.show();self.app.processEvents()
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                owner._modern_theme.set_mode(mode)
                owner.setStyleSheet(owner._modern_theme.stylesheet())
                for width in (980,2200):
                    owner.resize(width,1000)
                    for tone,snapshot in scenarios:
                        with self.subTest(mode=mode,width=width,tone=tone,snapshot=snapshot):
                            widget.render_progress(snapshot,now=100);self.app.processEvents()
                            self.assertEqual(widget.notice.property("progressTone"),tone)
                            for title_text,value in zip(titles,widget.values):
                                title=next(label for label in widget.findChildren(QLabel) if label.text()==title_text)
                                title_left=title.mapTo(widget,title.contentsRect().topLeft()).x()
                                value_left=value.mapTo(widget,value.contentsRect().topLeft()).x()
                                self.assertEqual(title_left,value_left,(title_text,title_left,value_left))
                            text=widget.notice_text;contents=text.contentsRect()
                            text_height=text.fontMetrics().boundingRect(QRect(0,0,contents.width(),16777215),Qt.TextFlag.TextWordWrap,text.text()).height()
                            self.assertLessEqual(text_height,contents.height())
                            first_line_y=contents.top()+max(0,(contents.height()-text_height)//2)+text.fontMetrics().lineSpacing()//2
                            text_center=text.mapTo(widget,QPoint(0,first_line_y)).y()
                            icon_center=widget.notice_icon.mapTo(widget,widget.notice_icon.rect().center()).y()
                            self.assertLessEqual(abs(icon_center-text_center),2,(tone,icon_center,text_center))
        finally:
            owner.close();owner.deleteLater();self.app.processEvents()

    def test_queue_window_notice_text_stays_visible_during_state_transitions(self):
        import tempfile
        import time
        from pathlib import Path
        from PySide6.QtCore import QRect
        from PySide6.QtTest import QTest
        from test_modern_feature_reflow import ModernFeatureReflowTests

        helper = ModernFeatureReflowTests()
        helper.app = self.app
        normal = DownloadProgressSnapshot(10, 2, 10, 3, 24, '视频', '文件下载成功', time.monotonic() - 2)
        cases = [
            ('running', normal),
            ('waiting', DownloadProgressSnapshot(10)),
            ('last', replace(normal, completed=9, current=10)),
            ('finished', replace(normal, completed=10, terminal_count=10)),
            ('partial', replace(normal, completed=7, terminal_count=7)),
            ('interrupted', replace(normal, completed=4, current=5, interrupted=True)),
            ('quiet', DownloadProgressSnapshot(200, 49, 200, 50, 905, '视频', '文件下载成功', time.monotonic() - 65)),
            ('unavailable', replace(normal, unavailable=True)),
            ('mismatch', replace(normal, logged_total=20)),
            ('finished_again', replace(normal, completed=10, terminal_count=10)),
        ]
        with tempfile.TemporaryDirectory() as directory:
            window = helper._window(Path(directory) / 'synthetic-home')
            try:
                for timer in (window.poll_timer, window._modern_status_timer,
                              window.modern_overview._timer, window.modern_overview._clock_timer):
                    timer.stop()
                window.navigate_to_page_label('下载队列')
                view = window.queue_monitor_widget
                scroll = helper._page(window, '下载队列').scroll
                for mode in (ThemeMode.LIGHT, ThemeMode.DARK):
                    window._modern_theme.set_mode(mode)
                    for width in (1279, 2560):
                        window.resize(width, 1400)
                        self.app.processEvents()
                        for name, snapshot in cases:
                            with self.subTest(theme=mode.value, width=width, scene=name):
                                phase = 1 if name in ('finished', 'finished_again', 'partial') else 0
                                view.render(window._queue_monitor_state, phase=phase,
                                            status='正在汇总' if phase else '下载中',
                                            current='合成任务.json', account_progress=snapshot)
                                QTest.qWait(25)
                                panel = view.account_progress
                                frame = panel.notice
                                self.assertGreater(panel.geometry().top(),
                                                   max(node.geometry().bottom() for node, _, _ in view.flow_nodes),
                                                   (name, panel.geometry()))
                                self.assertGreater(view.post_band.geometry().top(), panel.geometry().bottom(),
                                                   (name, panel.geometry(), view.post_band.geometry()))
                                self.assertGreater(view.log_panel.geometry().top(), view.post_band.geometry().bottom(),
                                                   (name, view.post_band.geometry(), view.log_panel.geometry()))
                                for child in (panel, view.post_band, view.log_panel):
                                    self.assertTrue(view.contentsRect().contains(child.geometry()),
                                                    (name, child.objectName(), child.geometry(), view.contentsRect()))
                                if not frame.isVisible():
                                    continue
                                text = panel.notice_text
                                # Follow the page's normal scroll path to inspect the painted text.
                                scroll.ensureWidgetVisible(text, 0, 4)
                                self.app.processEvents()
                                self.assertGreater(panel.help.geometry().top(), frame.geometry().bottom(),
                                                   (name, frame.geometry(), panel.help.geometry()))
                                content = text.contentsRect()
                                text_height = text.fontMetrics().boundingRect(
                                    QRect(0, 0, max(1, content.width()), 16777215),
                                    Qt.TextFlag.TextWordWrap, text.text()).height()
                                self.assertLessEqual(text_height, content.height())
                                self.assertTrue(text.visibleRegion().contains(content),
                                                (name, text.visibleRegion().boundingRect(), content))
                                for child, ancestor in ((text, frame), (frame, panel), (panel.help, panel), (panel, view)):
                                    bounds = child.rect()
                                    mapped = QRect(child.mapTo(ancestor, bounds.topLeft()),
                                                   child.mapTo(ancestor, bounds.bottomRight()))
                                    self.assertTrue(ancestor.contentsRect().contains(mapped),
                                                    (name, child.objectName(), mapped, ancestor.contentsRect()))
            finally:
                helper._dispose_window(window)

    def test_cancel_progress_only_refresh_does_not_require_another_confirmation(self):
        owner=QWidget(); owner.resize(1200,800)
        first=CancelQueuePreview(2,'合成.json',True,'已确认 2 / 10')
        current=[first]
        dialog=CancelQueueConfirmDialog(owner,lambda:current[0])
        try:
            self.assertEqual(first,replace(first,account_progress='已确认 3 / 10'))
            current[0]=replace(first,account_progress='已确认 3 / 10')
            dialog._request_cancel()
            self.assertTrue(dialog.cancel_requested)
            self.assertTrue(dialog.no_button.isDefault())
        finally: dialog.close(); dialog.deleteLater(); owner.deleteLater(); self.app.processEvents()

    def test_cancel_target_change_still_requires_review_and_only_projects_cache(self):
        owner=QWidget(); owner.resize(1200,800)
        current=[CancelQueuePreview(2,'合成.json',True,'已确认 2 / 10')]
        dialog=CancelQueueConfirmDialog(owner,lambda:current[0])
        try:
            current[0]=replace(current[0],pending_count=1,account_progress='已确认 3 / 10')
            dialog._request_cancel()
            self.assertFalse(dialog.cancel_requested)
            self.assertEqual(dialog.account_progress.text(),'已确认 3 / 10')
            dialog._request_cancel()
            self.assertTrue(dialog.cancel_requested)
        finally: dialog.close(); dialog.deleteLater(); owner.deleteLater(); self.app.processEvents()

    def test_interruption_header_flow_and_next_run_are_consistent_without_changing_summary_phase(self):
        from PySide6.QtWidgets import QPlainTextEdit
        from douk_manager.ui.pages.queue_page import QueueMonitorWidget
        from douk_manager.queue_monitor import QueueMonitorState
        owner=SimpleNamespace(queue_elapsed_label=QLabel("合成队列耗时"),
                              task_elapsed_label=QLabel("合成任务耗时"),
                              queue_output=QPlainTextEdit(),queue_control_status=QLabel(""),
                              _queue_cancel_shutdown=lambda:None)
        view=QueueMonitorWidget(owner);state=QueueMonitorState()
        stopped=DownloadProgressSnapshot(10,completed=4,current=5,interrupted=True)
        try:
            view.render(state,phase=0,status="下载中",description="下载详情可在下载器窗口查看。",account_progress=stopped)
            self.assertEqual(view.status.text(),"账号处理已中断")
            self.assertEqual(owner.queue_control_status.text(),"账号处理已中断")
            self.assertEqual(view.status.property("queueStatus"),"failed")
            self.assertEqual(view.flow_nodes[0][0].property("queueFlow"),"failed")
            self.assertEqual(view.flow_nodes[0][2].text(),"账号处理已中断")
            self.assertEqual(view.flow_nodes[1][2].text(),"未执行")
            self.assertEqual(view.description.text(),"本次下载已中断，保留已确认的处理记录。")
            owner.queue_paused=True
            view.render(state,phase=0,status="下载中",description="后续队列已暂停，当前步骤继续运行。",account_progress=stopped)
            self.assertEqual(view.description.text(),"本次下载已中断，保留已确认的处理记录。 后续队列已暂停。")
            owner.queue_paused=False
            view.render(state,phase=1,status="结果汇总中",description="正在汇总当前任务的实际结果。",account_progress=stopped)
            self.assertEqual(view.status.text(),"结果汇总中")
            self.assertEqual(view.description.text(),"正在汇总当前任务的实际结果。")
            self.assertEqual(view.flow_nodes[0][0].property("queueFlow"),"completed")
            self.assertEqual(view.flow_nodes[1][0].property("queueFlow"),"running")
            view.render(state,phase=0,status="下载中",description="下载详情可在下载器窗口查看。",account_progress=DownloadProgressSnapshot(10))
            self.assertEqual(view.status.text(),"等待日志")
            self.assertEqual(view.description.text(),"下载详情可在下载器窗口查看。")
            self.assertEqual(view.status.property("queueStatus"),"running")
            self.assertEqual(owner.queue_control_status.text(),"下载中")
            self.assertEqual(view.flow_nodes[0][0].property("queueFlow"),"running")
        finally:
            view.close();view.deleteLater();self.app.processEvents()

    def test_monitor_header_tracks_five_progress_states_without_changing_queue_phase(self):
        import time
        from collections import Counter
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QPlainTextEdit
        from douk_manager.ui.pages.queue_page import QueueMonitorWidget
        from douk_manager.ui.theme.tokens import PageColors
        from douk_manager.queue_monitor import QueueMonitorState
        from test_phase3_dark_color_scope import contrast, rule
        owner=QWidget();owner._modern_theme=ThemeManager(parent=owner)
        owner.queue_elapsed_label=QLabel("合成队列耗时");owner.task_elapsed_label=QLabel("合成任务耗时")
        owner.queue_output=QPlainTextEdit();owner.queue_control_status=QLabel("")
        owner._queue_cancel_shutdown=lambda:None;owner.queue_paused=False
        view=QueueMonitorWidget(owner);state=QueueMonitorState()
        now=time.monotonic()
        normal=DownloadProgressSnapshot(10,completed=2,logged_total=10,current=3,last_activity=now)
        cases=[(DownloadProgressSnapshot(10),0,"等待日志","running"),
               (replace(normal,completed=7,terminal_count=7),1,"部分完成","warning"),
               (DownloadProgressSnapshot(200,completed=49,logged_total=200,current=50,last_activity=now-65),0,"可能节流等待","warning"),
               (replace(normal,unavailable=True),0,"日志暂不可用","warning"),
               (replace(normal,logged_total=20),0,"总数对账异常","warning")]
        try:
            view.resize(1200,900);view.show();self.app.processEvents()
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                owner._modern_theme.set_mode(mode)
                for snapshot,phase,expected,tone in cases:
                    queue_status="下载中" if phase==0 else "结果汇总中"
                    with self.subTest(mode=mode,expected=expected):
                        view.render(state,phase=phase,status=queue_status,account_progress=snapshot)
                        self.app.processEvents()
                        self.assertEqual(view.status.text(),expected)
                        self.assertEqual(view.status.property("queueStatus"),tone)
                        self.assertEqual(owner.queue_control_status.text(),queue_status)
                        self.assertEqual(view.flow_nodes[phase][0].property("queueFlow"),"running")
                        self.assertGreaterEqual(view.status.width(),view.status.fontMetrics().horizontalAdvance(expected))
                        if tone=="warning":
                            foreground=view.status.palette().color(QPalette.ColorRole.WindowText).name()
                            image=view.status.grab().toImage()
                            pixels=Counter(image.pixelColor(x,y).name() for y in range(image.height()) for x in range(image.width()))
                            background=pixels.most_common(1)[0][0]
                            expected_background=(PageColors.WARNING_BACKGROUND_DARK if mode is ThemeMode.DARK else PageColors.WARNING_BACKGROUND_LIGHT).lower()
                            self.assertEqual(background,expected_background)
                            self.assertEqual(foreground,(PageColors.WARNING_DARK_TEXT if mode is ThemeMode.DARK else PageColors.WARNING_TEXT).lower())
                            self.assertGreaterEqual(contrast(foreground,background),4.5,(mode.value,foreground,background))
                other=ThemeMode.DARK if mode is ThemeMode.LIGHT else ThemeMode.LIGHT
                owner._modern_theme.set_mode(other);self.app.processEvents()
                self.assertIn(PageColors.WARNING_DARK_TEXT if other is ThemeMode.DARK else PageColors.WARNING_TEXT,view.status.styleSheet())
                owner._modern_theme.set_mode(mode);self.app.processEvents()
                view.render(state,phase=0,status="下载中",account_progress=replace(normal,logged_total=20,interrupted=True))
                self.assertEqual(view.status.text(),"总数对账异常")
                self.assertEqual(owner.queue_control_status.text(),"账号处理已中断")
                self.assertEqual(view.flow_nodes[0][0].property("queueFlow"),"failed")
                view.render(state,phase=2,status="等待查看结果",account_progress=replace(normal,logged_total=20))
                self.assertEqual(view.status.text(),"等待查看结果")
                view.render(state,phase=0,status="下载中",account_progress=normal)
                self.assertEqual(view.status.text(),"下载中")
                self.assertEqual(view.status.property("queueStatus"),"running")
                self.assertEqual(view.status.styleSheet(),"")
                self.assertEqual(owner.queue_control_status.text(),"下载中")
                view.render(state,phase=0,status="下载中",account_progress=replace(normal,completed=9,current=10))
                self.assertEqual(view.status.property("queueStatus"),"running")
                finished=replace(normal,completed=10,terminal_count=10)
                view.render(state,phase=1,status="结果汇总中",account_progress=finished)
                self.assertEqual(view.status.text(),"结果汇总中")
                self.assertEqual(view.status.property("queueStatus"),"completed")
                self.assertEqual(owner.queue_control_status.text(),"结果汇总中")
                view.render(state,phase=2,status="等待查看结果",account_progress=finished)
                self.assertEqual(view.status.property("queueStatus"),"")
                sheet=owner._modern_theme.stylesheet()
                for role in ("running","completed"):
                    colors=rule(sheet,f'QWidget[legacyRoot="true"] QLabel[queueStatus="{role}"]')
                    self.assertGreaterEqual(contrast(colors["color"],colors["background"]),4.5,(mode.value,role,colors))
        finally:
            view.close();view.deleteLater();owner.deleteLater();self.app.processEvents()
