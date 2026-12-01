"""The shown message surface needs alpha, not only transparent grab() pixels."""
import unittest
from PySide6.QtCore import QEvent,QObject,Qt
from PySide6.QtWidgets import QApplication,QMessageBox
from douk_manager.ui.theme.theme_manager import ThemeMode
import test_standard_message_layout as fixture


class StandardMessageCornerTests(unittest.TestCase):
    _window=fixture.StandardMessageLayoutTests._window
    _dispose_window=fixture.StandardMessageLayoutTests._dispose_window
    _invoke=fixture.StandardMessageLayoutTests._invoke
    setUp=fixture.StandardMessageLayoutTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def _check_style(self,style):
        original_style=self.app.style().objectName()
        paints=[]
        class Observer(QObject):
            def eventFilter(self,obj,event):
                if (event.type()==QEvent.Type.Paint and isinstance(obj,QMessageBox)
                        and obj.property('standardMessageLayout')):
                    handle=obj.windowHandle()
                    paints.append(handle.format().alphaBufferSize() if handle else -1)
                return False
        observer=Observer();self.app.installEventFilter(observer)
        try:
            self.app.setStyle(style)
            for mode in (ThemeMode.LIGHT,ThemeMode.DARK):
                self.window._modern_theme.set_mode(mode)
                for kind in ('information','warning'):
                    paint_start=len(paints)
                    def check(box):
                        self.assertGreaterEqual(box.windowHandle().format().alphaBufferSize(),8,
                                                (style,mode,kind,'native surface must support alpha'))
                        self.assertTrue(box.windowFlags()&Qt.WindowType.FramelessWindowHint)
                        self.assertTrue(box.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
                        self.assertTrue(box.mask().isEmpty(),'Use surface alpha, not a clipping mask')
                        image=box.grab().toImage();w=image.width();h=image.height()
                        for x,y in ((0,0),(w-1,0),(0,h-1),(w-1,h-1),(2,2),(w-3,2),(2,h-3),(w-3,h-3)):
                            self.assertEqual(image.pixelColor(x,y).alpha(),0,(style,mode,kind,x,y))
                        body=image.pixelColor(10,70)
                        self.assertEqual(body.alpha(),255)
                        self.assertEqual(body.name(),self.window._modern_theme.palette.surface.lower())
                        self.assertEqual(box.width(),360)
                        self.assertTrue(paints[paint_start:],'Observe actual initial Paint events')
                        self.assertTrue(all(alpha>=8 for alpha in paints[paint_start:]),paints[paint_start:])
                    self.assertEqual(self._invoke(kind=kind,probe=check),QMessageBox.StandardButton.Ok)
        finally:
            self.app.removeEventFilter(observer)
            self.app.setStyle(original_style)

    def test_windows11_information_and_warning_have_alpha_before_paint_and_clear_corners(self):
        self._check_style('windows11')

    def test_fusion_information_and_warning_have_alpha_before_paint_and_clear_corners(self):
        self._check_style('Fusion')
