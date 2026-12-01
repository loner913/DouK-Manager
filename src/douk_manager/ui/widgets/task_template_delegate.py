"""Local task-template row painting; mouse and check-state handling stay in the view."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem

from ..theme.theme_manager import ThemeMode
from ..theme.tokens import LIGHT_THEME


class TaskTemplateDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(34, size.height()))

    def paint(self, painter, option, index):
        view = self.parent()
        theme = getattr(view.window(), "_modern_theme", None)
        palette = theme.palette if theme is not None else LIGHT_THEME
        dark = theme is not None and theme.mode is ThemeMode.DARK
        blue = "#3287FF" if dark else "#0B5FD8"
        outline = "#8297AD" if dark else "#8592A6"
        highlight = "#142D4C" if dark else "#EAF3FF"
        current = index == view.currentIndex()
        row = QRectF(option.rect)
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)

        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(row, QColor(highlight if current else palette.surface))
        if current:
            painter.fillRect(QRectF(row.left(), row.top()+5, 2, row.height()-10), QColor(blue))
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        text_left = row.left() + 12
        if state is not None:
            checked = state in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
            partial = state in (Qt.CheckState.PartiallyChecked, Qt.CheckState.PartiallyChecked.value)
            box = QRectF(row.left()+12, row.top()+(row.height()-16)/2, 16, 16)
            painter.setPen(QPen(QColor(blue if checked or partial else outline), 1.3))
            painter.setBrush(QColor(blue if checked or partial else palette.surface))
            painter.drawRoundedRect(box, 4, 4)
            if checked:
                tick = QPainterPath(QPointF(box.x()+4, box.y()+8))
                tick.lineTo(box.x()+6.6, box.y()+10.6)
                tick.lineTo(box.x()+12, box.y()+5)
                painter.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(tick)
            elif partial:
                painter.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(box.x()+4, box.y()+8), QPointF(box.x()+12, box.y()+8))
            text_left = box.right() + 10
        painter.setFont(styled.font)
        painter.setPen(QColor(palette.text_primary))
        available = max(0, int(row.right()-text_left-10))
        text = styled.fontMetrics.elidedText(styled.text, Qt.TextElideMode.ElideRight, available)
        painter.drawText(QRectF(text_left, row.top(), available, row.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine, text)
        if view.property("queueInsertionRow") == index.row():
            painter.fillRect(QRectF(row.left(), row.top(), row.width(), 2), QColor(blue))
        painter.restore()
