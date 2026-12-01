"""Runtime registry of reachable main-page actions, never an action executor."""
from __future__ import annotations

from dataclasses import dataclass
import weakref
from PySide6.QtCore import SIGNAL, Qt
from PySide6.QtWidgets import QGroupBox, QLabel, QPushButton, QToolButton, QFormLayout, QGridLayout
from douk_manager.core.search_index import SearchMatch


@dataclass(frozen=True)
class ButtonTarget:
    route: str
    reference: object
    reveal: object = None
    page_reference: object = None

    def widget(self):
        try:
            value = self.reference()
            page = self.page_reference() if self.page_reference is not None else None
            return value if (value is not None and value.parentWidget() is not None
                             and (page is None or page.isAncestorOf(value))) else None
        except RuntimeError:
            return None


def _contains(layout, button):
    return any(layout.itemAt(i).widget() is button or
               (layout.itemAt(i).layout() is not None and _contains(layout.itemAt(i).layout(), button))
               for i in range(layout.count()))


def _field_label(layout, button):
    if isinstance(layout, QGridLayout):
        for i in range(layout.count()):
            field = layout.itemAt(i)
            if (field.widget() is button or
                    (field.layout() is not None and _contains(field.layout(), button)) or
                    (field.widget() is not None and field.widget().isAncestorOf(button))):
                row, column, _, _ = layout.getItemPosition(i)
                for j in range(layout.count()):
                    label_row, label_column, _, _ = layout.getItemPosition(j)
                    label = layout.itemAt(j).widget()
                    if label_row == row and label_column < column and isinstance(label, QLabel):
                        return label.text()
    if isinstance(layout, QFormLayout):
        for row in range(layout.rowCount()):
            field = layout.itemAt(row, QFormLayout.ItemRole.FieldRole)
            label = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if field and label and (field.widget() is button or
                                    (field.layout() is not None and _contains(field.layout(), button)) or
                                    (field.widget() is not None and field.widget().isAncestorOf(button))):
                widget = label.widget()
                if isinstance(widget, QLabel):
                    return widget.text()
    for i in range(layout.count()):
        child = layout.itemAt(i).layout()
        if child is not None:
            label = _field_label(child, button)
            if label:
                return label
    return ""


def button_entries(page, title, route, *, reveals=()):
    entries = []
    for button in page.findChildren(QPushButton) + page.findChildren(QToolButton):
        text = button.text().strip().replace("&", "")
        if not text or button.property("searchExcluded"):
            continue
        if not (button.receivers(SIGNAL("clicked(bool)")) or button.receivers(SIGNAL("toggled(bool)"))):
            continue
        reveal = next((callback for root, callback in reveals if root.isAncestorOf(button)), None)
        if not button.isVisibleTo(page) and reveal is None:
            continue
        parent, labels = button.parentWidget(), []
        while parent is not None and parent is not page:
            if isinstance(parent, QGroupBox) and parent.title():
                labels.append(parent.title())
            if parent.property("legacySectionCard"):
                heading = next((label for label in parent.findChildren(
                    QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)
                    if label.property("legacySectionTitle") and label.text()), None)
                if heading is not None:
                    labels.append(heading.text())
            parent = parent.parentWidget()
        # Field label adjacent to an unnamed path chooser; identify same-name controls.
        if text == "选择":
            parent = button.parentWidget()
            while parent is not None:
                label = _field_label(parent.layout(), button) if parent.layout() is not None else ""
                if label:
                    labels.insert(0, label)
                    break
                if parent is page:
                    break
                parent = parent.parentWidget()
        region = " / ".join(reversed(labels)) or button.objectName()
        subtitle = title + (f" · {region}" if region else "")
        subtitle += " · 当前不可用" if not button.isEnabled() else ""
        entries.append(SearchMatch("button", text, subtitle,
                                   ButtonTarget(route, weakref.ref(button), reveal, weakref.ref(page))))
    return tuple(entries)
