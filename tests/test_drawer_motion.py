import unittest
from PySide6.QtCore import QElapsedTimer, QRect
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QWidget
from douk_manager.ui.shell.activity_center import ActivityCenter
from douk_manager.ui.theme.tokens import LIGHT_THEME


class DrawerMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent=QWidget();self.parent.resize(1000,700);self.parent.show()
        self.center=ActivityCenter(self.parent);self.center.apply_palette(LIGHT_THEME)
        self.closed=QSignalSpy(self.center.closed)
        self.addCleanup(self.parent.deleteLater);self.addCleanup(self.parent.hide)
        self.app.processEvents()

    def settle(self):
        elapsed=QElapsedTimer();elapsed.start()
        while self.center.is_animating and elapsed.elapsed()<1000:QTest.qWait(5)
        self.assertFalse(self.center.is_animating)

    def test_default200ms_passes_through_intermediate_position_and_finishes_at430(self):
        c=self.center;c.open();QTest.qWait(45)
        self.assertEqual(c._motion.duration(),200)
        self.assertTrue(c.is_animating)
        self.assertGreater(c.panel.x(),570);self.assertLess(c.panel.x(),1000)
        self.settle()
        self.assertEqual(c.panel.geometry(),QRect(570,0,430,700))
        self.assertTrue(c.is_open)
        self.assertEqual(self.closed.count(),0)

    def test_reduced_motion_opens_and_closes_immediately_with_one_signal(self):
        c=self.center;c.set_reduced_motion(True);c.open()
        self.assertFalse(c.is_animating);self.assertEqual(c.panel.x(),570)
        c.dismiss();c.dismiss()
        self.assertTrue(c.isHidden());self.assertEqual(self.closed.count(),1)

    def test_fast_reverse_keeps_current_position_and_does_not_emit_stale_closed(self):
        c=self.center;c.open();QTest.qWait(70)
        before=c.panel.x();c.dismiss()
        self.assertEqual(c.panel.x(),before)
        QTest.qWait(30);before=c.panel.x();c.open()
        self.assertEqual(c.panel.x(),before)
        self.settle();self.assertTrue(c.is_open);self.assertEqual(self.closed.count(),0)
        c.dismiss();self.settle();self.assertTrue(c.isHidden());self.assertEqual(self.closed.count(),1)

    def test_repeated_close_requests_do_not_restart_or_duplicate_completion(self):
        c=self.center;c.open();self.settle();c.dismiss();QTest.qWait(50)
        elapsed=c._motion.currentTime();c.dismiss()
        self.assertGreaterEqual(c._motion.currentTime(),elapsed)
        self.settle();self.assertEqual(self.closed.count(),1)

    def test_resize_during_slide_keeps_reveal_and_final_width(self):
        c=self.center;c.open();QTest.qWait(50)
        reveal=c._reveal;self.parent.resize(1200,800);c.fit_parent()
        self.assertAlmostEqual(c._reveal,reveal)
        self.settle();self.assertEqual(c.panel.geometry(),QRect(770,0,430,800))
        self.parent.resize(280,600);c.fit_parent()
        self.assertEqual(c.panel.geometry(),QRect(0,0,280,600))

    def test_enabling_reduced_motion_settles_both_directions_immediately(self):
        c=self.center;c.open();QTest.qWait(30);c.set_reduced_motion(True)
        self.assertFalse(c.is_animating);self.assertTrue(c.is_open);self.assertEqual(c.panel.x(),570)
        c.set_reduced_motion(False);c.dismiss();QTest.qWait(30);c.set_reduced_motion(True)
        self.assertFalse(c.is_animating);self.assertTrue(c.isHidden());self.assertEqual(self.closed.count(),1)

    def test_external_navigation_and_parent_hide_stop_pending_animation(self):
        c=self.center;c.open();QTest.qWait(30);c.dismiss(immediate=True)
        self.assertFalse(c.is_animating);self.assertTrue(c.isHidden());self.assertEqual(self.closed.count(),1)
        c.open();QTest.qWait(30);self.parent.hide()
        self.assertFalse(c.is_animating);self.assertFalse(c.is_open)

    def test_parent_restore_never_shows_a_shade_without_its_panel(self):
        c=self.center
        for finish_opening in (False,True):
            c.open()
            if finish_opening:self.settle()
            else:QTest.qWait(30)
            self.parent.hide();self.app.processEvents()
            self.parent.show();self.app.processEvents()
            self.assertTrue(c.isHidden());self.assertFalse(c.isVisible())
            self.assertFalse(c.is_animating);self.assertFalse(c.is_open)
            c.open();self.settle()
            self.assertEqual(c.panel.geometry(),QRect(570,0,430,700))
            c.dismiss(immediate=True)
