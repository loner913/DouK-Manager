"""Local palette and vector marks shared by the engine maintenance views."""
from typing import NamedTuple

from PySide6.QtCore import Qt, QPointF, QRectF, QEvent
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget, QStyledItemDelegate, QStyle


class EngineColors(NamedTuple):
    surface: str
    alt: str
    edge: str
    border: str
    ink: str
    sub: str
    muted: str
    blue: str
    solid: str
    pale: str
    mint: str
    ok: str
    gold: str
    sand: str
    bad: str
    pink: str


LIGHT = EngineColors(*(
    "#ffffff #f8fafd #e3eaf3 #cfdae8 #29394e #475569 #5f6b7c #0b5fd8 "
    "#0b5fd8 #ebf3ff #e7f7f0 #0e764b #885400 #fff5df #b32632 #fff0f0"
).split())
DARK = EngineColors(*(
    "#0e1b2b #122235 #263950 #384f69 #e3ebf6 #b3c1d1 #99afc6 #85bdff "
    "#246bdb #142f50 #10362e #79e1b7 #ffcb78 #382d1b #ffa7b0 #41222e"
).split())


class EngineMark(QWidget):
    def __init__(self, kind, size, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setProperty("engineMark", kind)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(self.width() / 2, self.height() / 2)
            p.setPen(QPen(self.palette().windowText().color(), 1.8, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if self.kind == "chip":
                p.drawRoundedRect(-8, -8, 16, 16, 3, 3)
                p.drawRoundedRect(-3, -3, 6, 6, 1, 1)
                for i in (-4, 0, 4):
                    for k in (-1, 1):
                        p.drawLine(i, 8*k, i, 11*k)
                        p.drawLine(8*k, i, 11*k, i)
            elif self.kind == "clock":
                p.drawEllipse(QPointF(), 9, 9)
                p.drawLine(0, 0, 0, -5)
                p.drawLine(0, 0, 4, 2)
            elif self.kind == "switch":
                for k in (-1, 1):
                    p.drawLine(-9, -4*k, 9, -4*k)
                    p.drawLine(9*k, -4*k, 4*k, -9*k)
            elif self.kind == "direction":
                p.drawLine(-16, 0, 16, 0)
                for k in (-1, 1):
                    p.drawLine(11, 5*k, 16, 0)


class HistoryDelegate(QStyledItemDelegate):
    """Leave editing, accessibility and full cell contents to the original table."""
    def __init__(self, table):
        super().__init__(table)
        table.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.parent().viewport():
            # Keep the target and note columns flexible, with room for full dates and sizes.
            # On compact pages preserve at least 120 px for the target build.
            width = event.size().width() if event.size().width() >= 960 else 0
            for col, floor, fraction in ((0, 124, .15), (1, 86, .13), (3, 108, .12), (4, 124, .14)):
                self.parent().setColumnWidth(col, max(floor, round(width * fraction)))
        return super().eventFilter(watched, event)

    def paint(self, painter, option, index):
        colors = DARK if option.palette.base().color().lightness() < 128 else LIGHT
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        box = option.rect
        column = index.column()
        painter.save()
        painter.setClipRect(box)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.fillRect(box, QColor(colors.pale if selected else colors.alt if hover else colors.surface))
        if selected and not column:
            painter.fillRect(box.adjusted(0, 0, 4-box.width(), 0), QColor(colors.blue))
        painter.setPen(QColor(colors.edge))
        painter.drawLine(box.bottomLeft(), box.bottomRight())
        font = option.font
        font.setPixelSize(13 if column == 6 else 14)
        font.setBold(column in (2, 6))
        painter.setFont(font)
        value = str(index.data() or "")
        if column == 6:
            text, fg, bg = {
                "可回退": ("可回退", colors.ok, colors.mint),
                "需二次确认": ("需二次确认", colors.gold, colors.sand),
            }.get(value, ("不可回退", colors.bad, colors.pink))
            badge = QRectF(box.x()+10, box.y()+(box.height()-28)/2, 108, 28)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(badge, 14, 14)
            painter.setBrush(QColor(fg))
            painter.drawEllipse(QPointF(badge.x()+16, badge.center().y()), 3.5, 3.5)
            painter.setPen(QColor(fg))
            painter.drawText(badge.adjusted(12, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, text)
        else:
            if column == 0 and len(value) == 14 and value[5] == " ":
                value = value[:5] + "  " + value[6:11]
            if column == 4 and len(value) == 64:
                value = value[:8] + "…"
            rect = box.adjusted(12, 0, -3, 0)
            painter.setPen(QColor(colors.blue if column == 2 else colors.ink))
            text = painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, rect.width())
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        if column == 5 and option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(colors.blue))
            painter.drawRoundedRect(box.adjusted(1, 1, -2, -2), 5, 5)
        painter.restore()


def maintenance_css(c):
    root = 'QWidget[legacyRoot="true"]'
    return f"""
{root} QFrame#engineVersionCard, {root} QFrame#settingsEngineFold {{
    background:{c.surface}; border:1px solid {c.edge}; border-radius:12px;
}}
{root} QLabel[enginePart] {{ background:transparent; border:none; padding:0; color:{c.sub}; font-size:14px; }}
{root} QLabel[enginePart="key"] {{ color:{c.muted}; }}
{root} QLabel[settingsEngineText="section"] {{ color:{c.ink};font-size:23px;font-weight:700; }}
{root} QToolButton#settingsEngineFoldHeader QLabel[settingsEngineText="title"] {{color:{c.ink};font-size:16px;}}
{root} QLabel[enginePart="product"] {{ color:{c.ink}; font-size:21px; font-weight:700; }}
{root} QLabel[enginePart="value"] {{ color:{c.ink}; font-size:17px; font-weight:700; }}
{root} QLabel[enginePart="good"] {{ color:{c.ok}; font-size:17px; font-weight:700; }}
{root} QLabel[enginePart="smallGood"] {{ color:{c.ok}; font-weight:700; }}
{root} QLabel[enginePart="strong"] {{ color:{c.ink}; font-weight:700; font-size:16px; }}
{root} QLabel[enginePart="bold"] {{ font-weight:700; }}
{root} QLabel[enginePart="mono"] {{ font-family:Consolas; font-size:16px; color:{c.ink}; }}
{root} QFrame[engineInset="true"] {{ background:{c.alt};border:none;border-radius:8px; }}
{root} QFrame[engineLine="true"] {{ background:{c.edge};border:none; }}
{root} QWidget[engineMark="chip"], {root} QWidget[settingsEngineGlyph="icon"] {{
    color:{c.blue};background:{c.pale};border-radius:10px;border:none;
}}
{root} QWidget[engineMark="clock"] {{ color:{c.muted};background:transparent;border:none; }}
{root} QLabel[verification] {{ background:{c.alt};color:{c.muted};border-radius:14px;padding:0 14px;font-size:13px;font-weight:700; }}
{root} QLabel[verification="已核验"] {{ background:{c.mint};color:{c.ok}; }}
{root} QLabel[verification="核验中"] {{ background:{c.pale};color:{c.blue}; }}
{root} QLabel[verification="来源未知"] {{ background:{c.sand};color:{c.gold}; }}
{root} QLabel[verification="文件有变化"] {{ background:{c.pink};color:{c.bad}; }}
{root} QProgressBar#engineCheckProgress {{ background:{c.edge};border:none;border-radius:3px; }}
{root} QProgressBar#engineCheckProgress::chunk {{ background:{c.blue};border-radius:3px; }}
{root} QPushButton[engineAction], {root} QFrame#settingsEngineFold QPushButton {{
    color:{c.ink};background:{c.surface};border:1px solid {c.border};border-radius:8px;font-size:14px;font-weight:700;padding:0 12px;
}}
{root} QFrame#settingsEngineFold QPushButton[engineAction="primary"] {{ color:white;background:{c.solid};border-color:{c.solid}; }}
{root} QFrame#settingsEngineFold QPushButton[engineAction="link"], {root} QFrame#engineVersionCard QPushButton[engineAction="link"] {{
    background:transparent;color:{c.blue};border:1px solid transparent;padding:0 4px;text-align:right;
}}
{root} QFrame#engineVersionCard QPushButton#installationToggle {{ padding-right:28px; }}
{root} QFrame#settingsEngineFold QPushButton:hover, {root} QFrame#engineVersionCard QPushButton:hover {{
    background:{c.pale};color:{c.blue};border-color:{c.blue};
}}
{root} QFrame#settingsEngineFold QPushButton:focus, {root} QFrame#engineVersionCard QPushButton:focus {{ border-color:{c.blue}; }}
{root} QFrame#settingsEngineFold QPushButton:pressed, {root} QFrame#engineVersionCard QPushButton:pressed {{ background:{c.border};color:{c.ink}; }}
{root} QFrame#settingsEngineFold QPushButton:disabled, {root} QFrame#engineVersionCard QPushButton:disabled {{
    color:{c.muted};background:{c.alt};border:1px solid {c.edge};
}}
{root} QTableWidget#engineRollbackTable {{ background:{c.surface};alternate-background-color:{c.alt};border:none;outline:0; }}
{root} QTableWidget#engineRollbackTable QHeaderView::section:horizontal {{
    color:{c.sub};background:{c.alt};padding:0 0 0 12px;font-size:13px;font-weight:700;border:none;
}}
{root} QSpinBox[engineDefault="true"] {{ font-size:16px;color:{c.ink};border:1px solid {c.border};border-radius:8px;background:{c.surface};padding:0 12px; }}
{root} QSpinBox[engineDefault="true"]:focus {{ border:2px solid {c.blue}; }}
"""

