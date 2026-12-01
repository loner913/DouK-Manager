"""Session-only sorting of complete records and identity-safe view resets."""
from PySide6.QtCore import QItemSelectionModel, QModelIndex, QObject, QSignalBlocker, Qt, QPoint
from PySide6.QtGui import QBrush, QColor, QPalette, QPolygon
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyleOptionHeader, QStyle, QStyledItemDelegate, QStyleOptionViewItem
from .theme.tokens import LIGHT_THEME, PageColors


class TableSelectionDelegate(QStyledItemDelegate):
    """One selected-row surface for these two tables, including inactive focus."""

    def selection_option(self, option, index):
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        if option.state & QStyle.StateFlag.State_Selected:
            theme = getattr(self.parent().window(), "_modern_theme", None)
            palette = theme.palette if theme is not None else LIGHT_THEME
            styled.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
            styled.features &= ~QStyleOptionViewItem.ViewItemFeature.Alternate
            background = (PageColors.RESULT_SELECTION_BACKGROUND_LIGHT
                          if palette.surface.upper() == LIGHT_THEME.surface.upper()
                          else PageColors.RESULT_SELECTION_BACKGROUND_DARK)
            styled.backgroundBrush = QBrush(QColor(background))
            styled.palette.setColor(QPalette.ColorRole.Text, QColor(palette.text_primary))
        return styled

    def paint(self, painter, option, index):
        if not option.state & QStyle.StateFlag.State_Selected:
            super().paint(painter, option, index)
            return
        styled = self.selection_option(option, index)
        painter.save()
        painter.setClipRect(option.rect)
        painter.fillRect(option.rect, styled.backgroundBrush)
        self.parent().style().drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, self.parent())
        painter.restore()


class SortingHeader(QHeaderView):
    """Draw only these tables' arrows using the effective header text palette."""
    def paintSection(self, painter, rect, logical_index):
        option = QStyleOptionHeader()
        self.initStyleOptionForIndex(option, logical_index)
        option.rect = rect
        option.sortIndicator = QStyleOptionHeader.SortIndicator.None_
        painter.save()
        painter.setClipRect(rect)
        self.style().drawControl(QStyle.ControlElement.CE_Header, option, painter, self)
        if self.isSortIndicatorShown() and logical_index == self.sortIndicatorSection():
            x, y = rect.right()-10, rect.center().y()
            up = self.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
            points = ((x-4,y+2),(x+4,y+2),(x,y-3)) if up else ((x-4,y-2),(x+4,y-2),(x,y+3))
            painter.setPen(Qt.PenStyle.NoPen)
            theme = getattr(self.window(), "_modern_theme", None)
            palette = theme.palette if theme is not None else LIGHT_THEME
            painter.setBrush(QColor(palette.text_primary))
            painter.drawPolygon(QPolygon([QPoint(*point) for point in points]))
        painter.restore()


class SessionSortModel:
    SORT_COLUMNS = {}

    def _init_sorting(self):
        self.sort_column = None
        self.sort_order = Qt.SortOrder.AscendingOrder

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        if column not in self.SORT_COLUMNS:
            return
        self.beginResetModel()
        self.sort_column, self.sort_order = column, order
        self._rebuild_visible_rows()
        self.endResetModel()

    def restore_default_order(self):
        self.beginResetModel()
        self.sort_column = None
        self._rebuild_visible_rows()
        self.endResetModel()

    def _ordered_rows(self, rows):
        rows = tuple(rows)
        if self.sort_column is None:
            return rows
        # Stable primary sort retains numeric identity ascending for ties,
        # even when the primary direction is descending.
        numbered = sorted(rows, key=self._sort_identity)
        valid, missing = [], []
        for row in numbered:
            value = self._sort_value(row, self.sort_column)
            (missing if value is None else valid).append((value, row))
        valid.sort(key=lambda pair: pair[0],
                   reverse=self.sort_order == Qt.SortOrder.DescendingOrder)
        return tuple(row for _, row in valid + missing)


class TableSortBinding(QObject):
    """Keep the view and its source model identical; never interpret display text."""
    def __init__(self, view, model, reset_button, selection_changed):
        super().__init__(view)
        self.view, self.model = view, model
        self.selection_changed = selection_changed
        self._key = None
        self._blocker = None
        old_header = view.horizontalHeader()
        modes = [old_header.sectionResizeMode(i) for i in range(model.columnCount())]
        stretch = old_header.stretchLastSection()
        precision = old_header.resizeContentsPrecision()
        sizes = [old_header.sectionSize(i) for i in range(model.columnCount())]
        header = SortingHeader(Qt.Orientation.Horizontal, view)
        view.setHorizontalHeader(header)
        header.setStretchLastSection(stretch)
        header.setResizeContentsPrecision(precision)
        for i, mode in enumerate(modes):
            header.setSectionResizeMode(i, mode)
            header.resizeSection(i, sizes[i])
        view.setSortingEnabled(False)  # enabling Qt sorting would reorder initial rows
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self.clicked)
        model.modelAboutToBeReset.connect(self.before_reset)
        model.modelReset.connect(self.after_reset)
        reset_button.clicked.connect(model.restore_default_order)
        reset_button.setToolTip("恢复当前输入快照顺序；取消排序箭头，不修改业务记录。")
        self.reset_button = reset_button
        self.sync_header()

    def clicked(self, column):
        if column not in self.model.SORT_COLUMNS:
            self.sync_header()
            return
        order = self.model.SORT_COLUMNS[column]
        if self.model.sort_column == column:
            order = (Qt.SortOrder.DescendingOrder
                     if self.model.sort_order == Qt.SortOrder.AscendingOrder
                     else Qt.SortOrder.AscendingOrder)
        self.model.sort(column, order)

    def before_reset(self):
        selection = self.view.selectionModel()
        rows = selection.selectedRows(0)
        self._key = self.model.identity_at(rows[0].row()) if len(rows) == 1 else None
        self._blocker = QSignalBlocker(selection)

    def after_reset(self):
        selection = self.view.selectionModel()
        selection.clear()
        selection.setCurrentIndex(QModelIndex(), QItemSelectionModel.SelectionFlag.NoUpdate)
        if self._key is not None:
            for row in range(self.model.rowCount()):
                if self.model.identity_at(row) == self._key:
                    index = self.model.index(row, 0)
                    selection.setCurrentIndex(
                        index,
                        QItemSelectionModel.SelectionFlag.ClearAndSelect
                        | QItemSelectionModel.SelectionFlag.Rows)
                    # Setting the selection model's current index does not make
                    # its new visual position visible after a model reset.
                    # Scroll without stealing focus from a search field.
                    self.view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
                    break
        if self._blocker is not None:
            self._blocker.unblock()
            self._blocker = None
        self.sync_header()
        self.selection_changed()

    def sync_header(self):
        header = self.view.horizontalHeader()
        column = self.model.sort_column
        header.setSortIndicatorShown(column is not None)
        if column is not None:
            header.setSortIndicator(column, self.model.sort_order)
        self.reset_button.setEnabled(column is not None)
