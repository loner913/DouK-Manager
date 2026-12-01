"""Modern presentation wrapper for untouched V0.1.6 feature pages.

The wrapper changes presentation only: every original widget instance remains alive,
with the same signals, slots, models, delegates and controller references. This lets
V0.1.7 modernise all feature pages without re-implementing behaviour.
"""

from __future__ import annotations

from ..widgets.buttons import declare_button_role
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDoubleSpinBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListView,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableView,
    QTableWidget,
    QTextEdit,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..theme.tokens import UiMetrics
from ..widgets.page_header import PageHeader
from .feature_reflow import reflow_feature_page
from .layout_polish import polish_feature_card_geometry
from .account_audit_page import attach_audit_viewport
from .watchlist_page import attach_watchlist_viewport
from .download_results_page import attach_download_results_viewport


def mark_legacy_descendants(root: QWidget) -> None:
    """Attach the shared modern presentation properties to one legacy page."""

    control_types = (
        QLineEdit,
        QComboBox,
        QSpinBox,
        QDoubleSpinBox,
        QDateEdit,
        QDateTimeEdit,
        QTextEdit,
        QPlainTextEdit,
        QTableView,
        QTableWidget,
        QListView,
        QListWidget,
        QTreeView,
        QProgressBar,
        QCheckBox,
        QRadioButton,
    )
    for widget in root.findChildren(QWidget):
        if isinstance(widget, QGroupBox):
            widget.setProperty("legacyCard", True)
        if isinstance(widget, control_types):
            widget.setProperty("legacyModernized", True)
        if isinstance(widget, QAbstractButton):
            widget.setProperty("legacyModernized", True)
            if isinstance(widget, (QCheckBox, QRadioButton)):
                continue
            declare_button_role(widget, widget.property("legacyRole") or "secondary")
        # Re-polish because many V0.1.6 widgets already existed before the
        # modern stylesheet was installed.
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    root.style().unpolish(root)
    root.style().polish(root)


class ModernLegacyPage(QWidget):
    """Place one original feature page inside the V0.1.7 visual system.

    ``QTabWidget`` explicitly hides every non-current page. Reparenting one of those
    pages preserves that explicit hidden state, so a wrapper can otherwise appear
    completely blank even though every original control is still present. The
    wrapper therefore explicitly restores visibility after reparenting and again
    when the wrapper itself is shown.
    """

    def __init__(
        self,
        legacy_page: QWidget,
        *,
        slug: str,
        title: str,
        subtitle: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("modernUi", True)
        self.setObjectName("modernLegacyPage")
        self.legacy_page = legacy_page
        self.page_slug = slug
        self.page_title = title
        self.layout_profile: str | None = None
        self.layout_reflow_error: Exception | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.page_header = PageHeader(title, subtitle, self)
        root.addWidget(self.page_header)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("modernLegacyScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        root.addWidget(self.scroll)

        canvas = QWidget(self.scroll)
        canvas.setProperty("modernUi", True)
        canvas.setObjectName("modernLegacyCanvas")
        self.scroll.setWidget(canvas)

        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(
            UiMetrics.CONTENT_GUTTER,
            22,
            UiMetrics.CONTENT_GUTTER,
            UiMetrics.PAGE_MARGIN,
        )
        layout.setSpacing(14)
        if slug == "account-task":
            # Keep the scroll canvas constraints in step with natural card sizes.
            layout.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)

        self.surface = QFrame(canvas)
        self.surface.setProperty("modernUi", True)
        self.surface.setProperty("modernFeatureSurface", True)
        self.surface.setObjectName("modernFeatureSurface")
        surface_layout = QVBoxLayout(self.surface)
        surface_layout.setContentsMargins(0, 0, 0, 0)
        surface_layout.setSpacing(12)

        legacy_page.setParent(self.surface)
        legacy_page.setProperty("legacyRoot", True)
        if legacy_page.objectName() == "resultDashboardScrollArea":
            legacy_page.viewport().setObjectName("modernDashboardViewport")
            legacy_page.widget().setObjectName("modernDashboardCanvas")
        legacy_page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._mark_descendants(legacy_page)
        try:
            self.layout_profile = reflow_feature_page(legacy_page, slug)
            polish_feature_card_geometry(legacy_page)
            legacy_page.setProperty("legacyReflowed", True)
            # Keep optional usage guidance accessible without stacking another
            # full-width text band between the title and the working controls.
            content = legacy_page.widget() if isinstance(legacy_page, QScrollArea) else legacy_page
            content_layout = content.layout()
            guidance = []
            for index in range(content_layout.count()):
                widget = content_layout.itemAt(index).widget()
                if (isinstance(widget, QLabel) and widget.property("legacyBanner")
                        and widget.property("legacyBannerKind") == "info"):
                    guidance.append(widget)
                    widget.hide()
            if guidance:
                help_button = declare_button_role(QPushButton("使用说明", canvas), "secondary")
                help_button.setObjectName("modernPageHelp")
                help_button.setCheckable(True)
                for widget in guidance:
                    help_button.toggled.connect(widget.setVisible)
                self.page_header.add_action(help_button)
        except Exception as exc:  # Defensive: visual reflow must never remove V0.1.6 access.
            self.layout_reflow_error = exc
            legacy_page.setProperty("legacyReflowed", False)
            self._show_reflow_warning(root, exc)
        surface_layout.addWidget(legacy_page, 1)

        # QTabWidget hides inactive pages explicitly. That hidden flag survives
        # setParent(), so every page except the tab that happened to be current at
        # migration time would otherwise remain invisible inside its new wrapper.
        legacy_page.show()

        layout.addWidget(self.surface, 1)
        if slug == "account-task" and self.layout_reflow_error is None:
            self._install_task_canvas_sync()
        if slug == "account-audit" and self.layout_reflow_error is None:
            attach_audit_viewport(self, canvas)
        if slug == "watchlist" and self.layout_reflow_error is None:
            attach_watchlist_viewport(self, canvas)
        if slug == "download-results" and self.layout_reflow_error is None:
            attach_download_results_viewport(self, canvas)

    def _install_task_canvas_sync(self) -> None:
        hint = self.legacy_page.findChild(QLabel, "taskQuickNameHint")
        if hint is None:
            return
        owner = hint.parentWidget()
        card = owner
        while card is not None and not card.property("legacySectionCard"):
            card = card.parentWidget()
        if card is None or card.layout() is None:
            return
        self._task_form_hint = hint
        self._task_form_card = card
        self._task_canvas_syncing = False
        for widget in (hint, owner, card, self.legacy_page, self.scroll.widget(), self.scroll.viewport()):
            widget.installEventFilter(self)
        self._sync_task_canvas_geometry()

    def _sync_task_canvas_geometry(self) -> None:
        if getattr(self, "_task_canvas_syncing", True):
            return
        self._task_canvas_syncing = True
        try:
            hint = self._task_form_hint
            sync = getattr(hint, "sync_content_geometry", None)
            if callable(sync):
                sync()
            card = self._task_form_card
            box = card.layout()
            natural = box.totalMinimumSize().height()
            if box.hasHeightForWidth():
                natural = max(natural, box.totalHeightForWidth(card.width()))
            changed = card.minimumHeight() != natural or card.maximumHeight() != natural
            if changed:
                card.setFixedHeight(natural)
                card.updateGeometry()
            layouts = (self.legacy_page.layout(), self.surface.layout(), self.scroll.widget().layout())
            for layout in layouts:
                if changed:
                    layout.invalidate()
                layout.activate()
            canvas = self.scroll.widget()
            layout = canvas.layout()
            natural = layout.totalMinimumSize().height()
            if layout.hasHeightForWidth():
                natural = max(natural, layout.totalHeightForWidth(canvas.width()))
            height = max(self.scroll.viewport().height(), natural)
            if canvas.height() != height:
                canvas.resize(canvas.width(), height)
                layout.activate()
        finally:
            self._task_canvas_syncing = False

    def eventFilter(self, watched, event):
        if self.page_slug == "account-task" and hasattr(self, "_task_form_card") and event.type() in (
            QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Show,
            QEvent.Type.FontChange, QEvent.Type.StyleChange,
        ):
            self._sync_task_canvas_geometry()
        return super().eventFilter(watched, event)

    def _show_reflow_warning(self, root: QVBoxLayout, error: Exception) -> None:
        warning = QFrame(self)
        warning.setObjectName("modernReflowWarning")
        warning.setProperty("modernUi", True)
        content = QVBoxLayout(warning)
        content.setContentsMargins(14, 10, 14, 10)
        content.setSpacing(8)
        row = QHBoxLayout()
        label = QLabel("页面布局调整失败，已保留原页面操作入口", warning)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        row.addWidget(label, 1)
        self.reflow_reason_button = declare_button_role(QPushButton("查看原因", warning), "secondary")
        self.reflow_reason_button.setCheckable(True)
        self.reflow_reason_button.setAccessibleName("查看布局调整失败原因")
        row.addWidget(self.reflow_reason_button)
        content.addLayout(row)
        self.reflow_reason = QPlainTextEdit(warning)
        self.reflow_reason.setObjectName("modernReflowReason")
        self.reflow_reason.setReadOnly(True)
        self.reflow_reason.setAccessibleName("布局调整失败原因")
        self.reflow_reason.setPlainText(f"{type(error).__name__}: {error}")
        self.reflow_reason.setMinimumHeight(120)
        self.reflow_reason.setMaximumHeight(240)
        self.reflow_reason.hide()
        self.reflow_reason_button.toggled.connect(self._toggle_reflow_reason)
        content.addWidget(self.reflow_reason)
        self.reflow_warning = warning
        root.insertWidget(1, warning)

    def _toggle_reflow_reason(self, expanded: bool) -> None:
        self.reflow_reason.setVisible(expanded)
        self.reflow_reason_button.setText("收起原因" if expanded else "查看原因")
        self.reflow_reason_button.setAccessibleName("收起布局调整失败原因" if expanded else "查看布局调整失败原因")

    def _mark_descendants(self, root: QWidget) -> None:
        """Attach presentation properties only; do not change behaviour/state."""
        mark_legacy_descendants(root)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Defensive repeat: keep the legacy root visible whenever this wrapper is
        # the active page, without touching any child control's own visibility.
        if self.legacy_page.isHidden():
            self.legacy_page.show()
        if self.page_slug == "account-task" and hasattr(self, "_task_form_card"):
            self._sync_task_canvas_geometry()


__all__ = ["ModernLegacyPage", "mark_legacy_descendants"]
