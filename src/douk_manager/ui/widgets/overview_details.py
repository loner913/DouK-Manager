"""Overview-only structured evidence widgets and in-page help."""

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid


def label(text, parent, kind="body"):
    widget = QLabel(text, parent)
    widget.setProperty("overviewLocalText", kind)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class OverviewHelpButton(QToolButton):
    """A transient child overlay; no native popup or persisted preferences."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("overviewLocalDetails", True)
        self.setObjectName("overviewLocalHelp")
        self.setText("")
        self.setFixedSize(20, 20)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.popup = None
        self.pinned = False
        self.explanation = ("", "", "")
        self.clicked.connect(self._toggle_pin)
        self.destroyed.connect(self._remove_filter)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().buttonText().color(), 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(4, 4, 12, 12)
        painter.drawPoint(10, 7)
        painter.drawLine(10, 10, 10, 14)

    def set_explanation(self, title, body, source):
        self.explanation = (title, body, source)
        self.setAccessibleName(title + "口径说明")
        self.setAccessibleDescription(body + source)

    def _overlay_parent(self):
        current = self.parentWidget()
        while current is not None:
            if hasattr(current, "canvas") and hasattr(current, "metrics"):
                return current
            current = current.parentWidget()
        return self.window()

    def show_help(self):
        if self.popup is not None:
            return
        parent = self._overlay_parent()
        popup = QFrame(parent)
        popup.setObjectName("overviewLocalPopup")
        popup.setProperty("overviewLocalDetails", True)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        for index, text in enumerate(self.explanation):
            item = label(text, popup, ("strong", "body", "meta")[index])
            item.setWordWrap(True)
            layout.addWidget(item)
        popup.setFixedWidth(min(360, max(220, parent.width() - 24)))
        popup.adjustSize()
        anchor = self.mapTo(parent, QPoint(0, self.height() + 6))
        popup.move(max(8, min(anchor.x(), parent.width() - popup.width() - 8)),
                   max(8, min(anchor.y(), parent.height() - popup.height() - 8)))
        self.popup = popup
        self.destroyed.connect(popup.deleteLater)
        popup.show()
        popup.raise_()
        QApplication.instance().installEventFilter(self)

    def close_help(self):
        self.pinned = False
        if self.popup is not None:
            popup, self.popup = self.popup, None
            if isValid(popup):
                popup.hide()
                popup.deleteLater()
        self._remove_filter()

    def _remove_filter(self, *_args):
        app = QApplication.instance()
        if app is not None and isValid(self):
            app.removeEventFilter(self)

    def _toggle_pin(self):
        if self.pinned:
            self.close_help()
        else:
            self.show_help()
            self.pinned = True

    def enterEvent(self, event):
        self.show_help()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.pinned and not self.hasFocus():
            self.close_help()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self.show_help()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        if not self.pinned:
            self.close_help()
        super().focusOutEvent(event)

    def eventFilter(self, watched, event):
        popup = self.popup
        if popup is None:
            return False
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close_help()
            return True
        if kind == QEvent.Type.MouseButtonPress:
            pos = event.globalPosition().toPoint()
            if not self.rect().contains(self.mapFromGlobal(pos)) and not popup.rect().contains(popup.mapFromGlobal(pos)):
                self.close_help()
        elif kind == QEvent.Type.Wheel:
            self.close_help()
        elif kind in (QEvent.Type.Hide, QEvent.Type.Resize, QEvent.Type.Close):
            if watched in (self, self._overlay_parent(), self.window()) or (isinstance(watched, QWidget) and watched.isAncestorOf(self)):
                self.close_help()
        return False


class ColourMark(QWidget):
    def __init__(self, color, parent=None, *, flag=False):
        super().__init__(parent)
        self.color, self.flag = color, flag
        self.setFixedSize(14 if flag else 10, 14 if flag else 10)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.color
        theme = getattr(self.window(), "_modern_theme", None)
        if self.flag and theme is not None:
            color = "#E5AD65" if theme.mode.value == "dark" else theme.palette.warning_fg
        painter.setPen(QPen(QColor(color), 1.5))
        painter.setBrush(QColor(color))
        if self.flag:
            painter.drawLine(3, 2, 3, 12)
            from PySide6.QtCore import QPointF
            painter.drawPolygon(QPolygonF([QPointF(3, 2), QPointF(12, 3), QPointF(9, 7), QPointF(3, 6)]))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(self.rect())


class LegendRow(QPushButton):
    def __init__(self, entry, color, parent=None):
        super().__init__(parent)
        self.entry, self.color = entry, color
        self.setProperty("overviewLocalDetails", True)
        self.setProperty("overviewLegendRow", True)
        self.setFixedHeight(40)
        grid = QGridLayout(self)
        grid.setContentsMargins(11, 0, 11, 0)
        grid.setHorizontalSpacing(16)
        self.mark = ColourMark(color, self)
        self.name_label = label(entry.name, self)
        self.count_label = label(f"{entry.count:,}" if entry.count is not None else "未知", self)
        self.ratio_label = label(entry.ratio, self)
        self.arrow = label("›" if entry.enabled else "", self, "link")
        self.cells = (self.mark, self.name_label, self.count_label, self.ratio_label, self.arrow)
        for column, (item, width) in enumerate(zip(self.cells, (10, 152, 88, 88, 16))):
            item.setFixedWidth(width)
            if isinstance(item, QLabel):
                item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                item.setAlignment(Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if column in (2, 3) else Qt.AlignmentFlag.AlignLeft))
            grid.addWidget(item, 0, column)
        # Keep readable evidence at normal contrast even when the action is unavailable.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if entry.enabled else Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor if entry.enabled else Qt.CursorShape.ArrowCursor)
        self.setAccessibleName(f"{entry.name}，{self.count_label.text()}，{entry.ratio}")
        self.setProperty("overviewClickable", entry.enabled)


class OverviewLegend(QWidget):
    statusRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("overviewLocalDetails", True)
        self.setFixedWidth(440)
        self.rows = []
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(0)
        self.header = QWidget(self)
        header = QGridLayout(self.header)
        header.setContentsMargins(11, 0, 11, 0)
        header.setHorizontalSpacing(16)
        self.header_cells = []
        for column, (text, width) in enumerate(zip(("", "主状态", "账号次数", "占比", ""), (10, 152, 88, 88, 16))):
            item = label(text, self.header, "meta")
            item.setFixedWidth(width)
            item.setAlignment(Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if column in (2, 3) else Qt.AlignmentFlag.AlignLeft))
            header.addWidget(item, 0, column)
            self.header_cells.append(item)
        self.header.setFixedHeight(31)
        self.root.addWidget(self.header)
        self.row_area = QVBoxLayout()
        self.row_area.setSpacing(0)
        self.root.addLayout(self.row_area)
        self.total = QWidget(self)
        self.total.setProperty("overviewLegendTotal", True)
        total_layout = QGridLayout(self.total)
        total_layout.setContentsMargins(37, 0, 11, 0)
        total_layout.setHorizontalSpacing(16)
        self.total_title = label("主状态合计", self.total, "meta")
        self.total_value = label("—", self.total, "meta")
        self.total_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.total_title.setFixedWidth(152)
        self.total_value.setFixedWidth(88)
        total_layout.addWidget(self.total_title, 0, 0)
        total_layout.addWidget(self.total_value, 0, 1)
        total_layout.setColumnMinimumWidth(2, 120)
        self.total.setFixedHeight(34)
        self.root.addWidget(self.total)
        self.empty = label("尚无可用任务结果", self, "meta")
        self.root.addWidget(self.empty)

    def set_presentation(self, presentation, color_for):
        self.rows.clear()
        while self.row_area.count():
            item = self.row_area.takeAt(0)
            widget = item.widget()
            widget.hide()
            widget.deleteLater()
        for entry in presentation.rows:
            row = LegendRow(entry, color_for(entry.key), self)
            row.clicked.connect(lambda _checked=False, e=entry: self.statusRequested.emit(e.key) if e.enabled else None)
            self.rows.append(row)
            self.row_area.addWidget(row)
            row.show()
        self.header.setVisible(bool(presentation.rows))
        self.total.setVisible(bool(presentation.rows))
        self.empty.setVisible(not presentation.rows)
        self.empty.setText("主状态合计 0 次；尚无已开始账号。" if presentation.valid and presentation.total == 0
                           else "尚无可用任务结果")
        self.total_value.setText(f"{presentation.total:,} 次" if presentation.total is not None else "未知")
        # Newly added row widgets may await Qt's queued show. Their count,
        # rather than a transient layout hint, determines the approved height.
        self.setFixedHeight(self.header.height() + len(self.rows) * 40 + self.total.height()
                            if self.rows else self.empty.sizeHint().height())
        self.root.activate()


class OverviewCompositionCard(QFrame):
    INLINE_MINIMUM = 746

    def __init__(self, chart_type, parent=None):
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setProperty("modernCard", True)
        self.setProperty("overviewLocalDetails", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.area = QScrollArea(self)
        self.area.setProperty("overviewCompositionSurface", True)
        self.area.viewport().setProperty("overviewCompositionSurface", True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.content = QWidget()
        self.content.setProperty("overviewCompositionSurface", True)
        self.content.setMinimumWidth(self.INLINE_MINIMUM - 2)
        grid = QGridLayout(self.content)
        grid.setContentsMargins(18, 16, 18, 12)
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(32)
        self.title = QLabel("结果构成", self.content)
        self.title.setObjectName("modernSectionTitle")
        self.note = QLabel("上次已结束任务", self.content)
        self.note.setObjectName("modernSectionNote")
        self.chart = chart_type(self.content)
        self.chart.setFixedSize(236, 236)
        self.legend = OverviewLegend(self.content)
        self.foot = label("尚无可用任务结果", self.content, "meta")
        self.foot.setProperty("overviewCompositionFoot", True)
        self.foot.setFixedHeight(30)
        grid.addWidget(self.title, 0, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.note, 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.setRowMinimumHeight(2, 12)
        grid.setRowStretch(3, 1)
        grid.addWidget(self.chart, 3, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.legend, 0, 1, 4, 1, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.foot, 4, 0, 1, 2)
        grid.setColumnMinimumWidth(0, 236)
        grid.setColumnMinimumWidth(1, 440)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.area.setWidget(self.content)
        self.content.setAutoFillBackground(False)
        self.area.viewport().setAutoFillBackground(False)
        root.addWidget(self.area)
        self.sync_height()

    def sync_height(self):
        self.content.setMinimumHeight(0)
        self.content.layout().activate()
        height = max(334, self.content.sizeHint().height())
        self.content.setMinimumHeight(height)
        bar = self.area.horizontalScrollBar().sizeHint().height() if self.width() < self.INLINE_MINIMUM else 0
        self.setMinimumHeight(height + bar + 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_height()

    def minimumSizeHint(self):
        return QSize(0, self.minimumHeight())


def attention_row(parent, number, name, color, extra, extra_color):
    row = QWidget(parent)
    row.setProperty("overviewLocalDetails", True)
    layout = QVBoxLayout(row)
    layout.setContentsMargins(0, 3, 0, 3)
    layout.setSpacing(2)
    title = QLabel(f"A{number}", row)
    title.setObjectName("modernAttentionTitle")
    layout.addWidget(title)
    status = QHBoxLayout()
    status.setSpacing(5)
    status.addWidget(ColourMark(color, row))
    status.addWidget(label(name, row, "meta"))
    status.addStretch(1)
    if extra:
        explanation = '处理时出现过网络中断、重试等异常记录，\n但随后仍生成了完整的作品统计。\n\n此标记可与主状态同时出现，不额外计入主状态合计。\n核对详情：在结果看板选择“完成但有异常记录”，\n再查看对应任务日志。'
        mark = ColourMark(extra_color, row, flag=True)
        mark.setToolTip(explanation)
        status.addWidget(mark)
        flag = label("附加异常", row, "meta")
        flag.setProperty("overviewExtraFlag", True)
        flag.setToolTip(explanation)
        flag.setAccessibleDescription(explanation)
        status.addWidget(flag)
    layout.addLayout(status)
    return row
