"""Application theme coordinator for the V0.1.7 modern UI."""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from .tokens import DARK_THEME, LIGHT_THEME, ThemePalette, UiMetrics


class ThemeMode(str, Enum):
    LIGHT = "light"
    DARK = "dark"


class ThemeManager(QObject):
    """Own the active palette and apply the scoped modern stylesheet."""

    theme_changed = Signal(str)
    strategy_changed = Signal(str)
    save_failed = Signal()

    def __init__(
        self,
        mode: ThemeMode = ThemeMode.LIGHT,
        parent: QObject | None = None,
        *, store=None, style_hints=None,
    ) -> None:
        super().__init__(parent)
        self._mode = mode
        self._store = store
        self._style_hints = style_hints
        self.strategy = store.load_theme_strategy() if store else mode.value
        if style_hints is not None:
            style_hints.colorSchemeChanged.connect(self._system_changed)
        self._mode = self._resolved_mode()

    def _resolved_mode(self) -> ThemeMode:
        if self.strategy != "system":
            return ThemeMode(self.strategy)
        if self._style_hints is not None and self._style_hints.colorScheme() == Qt.ColorScheme.Dark:
            return ThemeMode.DARK
        return ThemeMode.LIGHT

    def _system_changed(self, *_args) -> None:
        controller = getattr(self.parent(), "controller", None)
        if getattr(getattr(controller, "startup_state", None), "name", "") == "CLOSING":
            return
        if self.strategy == "system":
            self._apply_mode(self._resolved_mode())

    def set_strategy(self, strategy: str) -> None:
        if strategy not in ("system", "light", "dark"):
            raise ValueError("Unknown theme strategy")
        self.strategy = strategy
        self._apply_mode(self._resolved_mode())
        self.strategy_changed.emit(strategy)
        if self._store is not None and not self._store.save_theme_strategy(strategy):
            self.save_failed.emit()

    @property
    def mode(self) -> ThemeMode:
        return self._mode

    @property
    def palette(self) -> ThemePalette:
        return DARK_THEME if self._mode is ThemeMode.DARK else LIGHT_THEME

    def set_mode(self, mode: ThemeMode) -> None:
        self.set_strategy(mode.value)

    def _apply_mode(self, mode: ThemeMode) -> None:
        if mode is self._mode:
            return
        self._mode = mode
        self.theme_changed.emit(mode.value)

    def toggle(self) -> ThemeMode:
        mode = ThemeMode.DARK if self._mode is ThemeMode.LIGHT else ThemeMode.LIGHT
        self.set_mode(mode)
        return mode

    def apply(self, app: QApplication) -> None:
        app.setStyleSheet(self.stylesheet())

    def transient_stylesheet(self) -> str:
        """Style standard Qt popups at their owning window, outside modernRoot."""
        p = self.palette
        selected = "#EAF3FF" if self._mode is ThemeMode.LIGHT else "#173457"
        return f"""
QMessageBox, QInputDialog {{
    background: {p.surface};
    color: {p.text_primary};
    font-size: 14px;
}}
QMessageBox QLabel, QInputDialog QLabel {{
    background: transparent;
    color: {p.text_primary};
    font-size: 14px;
}}
QMessageBox QPushButton, QInputDialog QPushButton {{
    min-height: 36px;
    padding: 0 16px;
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    background: {p.surface_alt};
    color: {p.text_primary};
    font-size: 14px;
}}
QMessageBox QPushButton:hover, QInputDialog QPushButton:hover {{
    background: {p.surface_hover};
}}
QMessageBox QPushButton:focus, QInputDialog QPushButton:focus {{
    border-color: {p.primary};
}}
QMessageBox QPushButton:disabled, QInputDialog QPushButton:disabled {{
    color: {p.text_muted};
}}
QInputDialog QLineEdit {{
    min-height: 36px;
    padding: 0 10px;
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    background: {p.surface};
    color: {p.text_primary};
    selection-background-color: {selected};
    selection-color: {p.text_primary};
    font-size: 14px;
}}
QInputDialog QLineEdit:focus {{ border-color: {p.primary}; }}
QMessageBox QTextEdit {{
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 8px;
    background: {p.surface_alt};
    color: {p.text_primary};
    selection-background-color: {selected};
    selection-color: {p.text_primary};
    font-size: 14px;
}}
QToolTip {{
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 8px 10px;
    background: {p.surface_alt};
    color: {p.text_primary};
    font-size: 12px;
}}
QMenu[standardPopupTheme="true"], QMenu#qt_edit_menu {{
    border: 1px solid {p.border_strong};
    padding: 6px;
    background: {p.surface};
    color: {p.text_primary};
}}
QMenu[standardPopupTheme="true"]::item, QMenu#qt_edit_menu::item {{ padding: 8px 20px; }}
QMenu[standardPopupTheme="true"]::item:selected, QMenu#qt_edit_menu::item:selected {{
    background: {selected}; color: {p.text_primary};
}}
QMenu[standardPopupTheme="true"]::item:disabled, QMenu#qt_edit_menu::item:disabled {{ color: {p.text_muted}; }}
QMenu[standardPopupTheme="true"]::separator, QMenu#qt_edit_menu::separator {{
    height: 1px; background: {p.border}; margin: 4px 8px;
}}
""".strip()

    def stylesheet(self) -> str:
        p = self.palette
        m = UiMetrics
        selected = "#EAF3FF" if self._mode is ThemeMode.LIGHT else "#173457"
        canvas = "#F4F8FD" if self._mode is ThemeMode.LIGHT else p.app_background
        subtle = "#F9FBFE" if self._mode is ThemeMode.LIGHT else p.surface_alt
        success_bg = "#ECFDF5" if self._mode is ThemeMode.LIGHT else "#103529"
        warning_bg = "#FFF8E8" if self._mode is ThemeMode.LIGHT else "#3B2B12"
        danger_bg = "#FFF1F3" if self._mode is ThemeMode.LIGHT else "#3A1820"
        overview_primary_text = "white" if self._mode is ThemeMode.LIGHT else p.app_background
        overview_success_fg = p.success_fg if self._mode is ThemeMode.LIGHT else "#75DBAB"
        overview_info_fg = p.info_fg if self._mode is ThemeMode.LIGHT else "#78B9FF"
        activity_badge_color = QColor(p.info)
        activity_badge_background = (
            f"rgba({activity_badge_color.red()}, {activity_badge_color.green()}, "
            f"{activity_badge_color.blue()}, 22)"
        )
        overview_warning_fg = p.warning_fg if self._mode is ThemeMode.LIGHT else "#E5AD65"
        overview_danger_fg = p.danger_fg if self._mode is ThemeMode.LIGHT else "#FF7182"
        legacy_primary_bg = p.primary_solid
        legacy_primary_hover_bg = p.primary_solid_hover
        overview_primary_bg = p.primary_solid if self._mode is ThemeMode.LIGHT else p.primary
        overview_primary_hover_bg = p.primary_solid_hover if self._mode is ThemeMode.LIGHT else p.primary_hover
        overview_success_border = "#C7F3DF" if self._mode is ThemeMode.LIGHT else "#205943"
        overview_info_border = "#CFE2FF" if self._mode is ThemeMode.LIGHT else "#31465F"
        overview_warning_border = "#F3D6A0" if self._mode is ThemeMode.LIGHT else "#6B5027"
        overview_danger_border = "#F0C4C8" if self._mode is ThemeMode.LIGHT else "#70404E"
        # v11 brightens actionable outlines only; card/grid/status borders keep
        # their existing dark token and the light theme remains unchanged.
        v11_action_outline = p.border if self._mode is ThemeMode.LIGHT else "#46698E"
        return _settings_engine_stylesheet(p) + _download_results_stylesheet(p) + f"""
QWidget#modernRoot {{
    background: {canvas};
    color: {p.text_primary};
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: {m.FONT_BODY}px;
}}
QPushButton#modernThemeToggle {{
    background: {p.surface};
    border: 1px solid {p.border_icon};
    border-radius: 8px;
}}
QPushButton#modernThemeToggle:hover {{ background: {p.surface_hover}; border-color: {p.border_icon_hover}; }}
QPushButton#modernThemeToggle[v11OverviewActive="true"] {{ border-color: {p.border_icon}; }}
QPushButton#modernThemeToggle[v11OverviewActive="true"]:hover {{ border-color: {p.border_icon_hover}; }}

QWidget#modernHeader {{
    background: {p.surface};
    border-bottom: 1px solid {p.border};
}}
QToolButton#modernStatusSummary {{
    min-height: 26px;
    padding: 0 8px;
    border: 1px solid {p.border};
    border-radius: 7px;
    color: {p.text_primary};
    background: {p.surface};
    font-size: {m.FONT_BODY}px;
    font-weight: 600;
}}
QToolButton#modernStatusSummary:hover {{
    background: {p.surface_hover};
    border-color: {p.border_strong};
}}
QToolButton#modernStatusSummary[statusKind="success"] {{ color: {overview_success_fg}; }}
QToolButton#modernStatusSummary[statusKind="info"] {{ color: {overview_info_fg}; }}
QToolButton#modernStatusSummary[statusKind="warning"] {{ color: {overview_warning_fg}; }}
QToolButton#modernStatusSummary[statusKind="danger"] {{ color: {overview_danger_fg}; }}
QMenu#modernStatusMenu {{
    padding: 0;
    background: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: 10px;
}}
QFrame#modernStatusMenuPanel {{
    background: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: 11px;
}}
QFrame#modernStatusMenuDetail {{
    background: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: 9px;
}}
QLabel#modernStatusMenuTitle {{
    min-height: 38px;
    padding: 0 13px;
    background: {subtle};
    border-bottom: 1px solid {p.border};
    color: {p.text_secondary};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 700;
}}
QFrame#modernStatusMenuRow {{
    min-height: 42px;
    background: {p.surface};
    border-bottom: 1px dashed {p.border};
}}
QFrame#modernStatusMenuState {{
    min-height: 22px;
    border: 1px solid {p.border};
    border-radius: 6px;
    background: {subtle};
}}
QFrame#modernStatusMenuState[statusKind="success"] {{
    color: {overview_success_fg};
    background: {success_bg};
    border-color: {overview_success_border};
}}
QFrame#modernStatusMenuState[statusKind="info"] {{
    color: {overview_info_fg};
    background: {selected};
    border-color: {p.info};
}}
QFrame#modernStatusMenuState[statusKind="warning"] {{
    color: {overview_warning_fg};
    background: {warning_bg};
    border-color: {p.warning};
}}
QFrame#modernStatusMenuState[statusKind="danger"] {{
    color: {overview_danger_fg};
    background: {danger_bg};
    border-color: {p.danger};
}}
QLabel#modernStatusMenuStateText {{
    color: {p.text_secondary};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 600;
}}
QLabel#modernStatusMenuStateText[statusKind="success"] {{ color: {overview_success_fg}; }}
QLabel#modernStatusMenuStateText[statusKind="info"] {{ color: {overview_info_fg}; }}
QLabel#modernStatusMenuStateText[statusKind="warning"] {{ color: {overview_warning_fg}; }}
QLabel#modernStatusMenuStateText[statusKind="danger"] {{ color: {overview_danger_fg}; }}
QLabel#modernStatusMenuName {{
    color: {p.text_primary};
    font-size: {m.FONT_SECONDARY}px;
    font-weight: 600;
}}
QLabel#modernStatusMenuValue {{
    color: {p.text_secondary};
    font-size: {m.FONT_SECONDARY}px;
}}
QWidget#modernStatusMenuFooter {{
    min-height: 0px;
    background: transparent;
    border: none;
}}
QLabel#modernStatusMenuNote {{
    padding: 8px 13px 10px;
    color: {p.text_muted};
    background: {p.surface};
    font-size: {m.FONT_CAPTION}px;
    line-height: 1.4;
}}
QPushButton#modernStatusMenuAction {{
    min-width: 0px;
    min-height: 22px;
    padding: 0 8px;
    border: 1px solid {p.border};
    border-radius: 6px;
    background: {p.surface};
    color: {p.text_secondary};
    font-size: {m.FONT_BODY}px;
}}
QPushButton#modernStatusMenuAction:hover {{
    background: {selected};
    border-color: {p.primary};
    color: {p.primary_on_selected};
}}
QPushButton#modernStatusMenuAction:disabled {{
    background: transparent;
    border-color: transparent;
    color: {p.text_muted};
}}
QLabel#modernBrandIcon {{
    color: white;
    background: {p.primary};
    border-radius: 10px;
    font-size: 17px;
    font-weight: 700;
}}
QLabel#modernProductName {{
    color: {p.text_primary};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#modernWorkspaceLabel {{
    color: {p.text_secondary};
    font-size: {m.FONT_SECONDARY}px;
}}
QLineEdit#modernGlobalSearch {{
    min-height: 36px;
    padding: 0 12px;
    border: 1px solid {p.border};
    border-radius: 9px;
    color: {p.text_primary};
    background: {subtle};
    font-size: {m.FONT_BODY}px;
    selection-background-color: {p.primary_selection};
}}
QLineEdit#modernGlobalSearch:focus {{
    border-color: {p.primary};
    background: {p.surface};
}}
QToolButton#modernSearchButton {{
    min-width: 36px;
    min-height: 36px;
    border: 1px solid {p.border_icon};
    border-radius: 8px;
    color: {p.text_primary};
    background: {subtle};
}}
QToolButton#modernSearchButton:hover {{
    background: {p.surface_hover};
    border-color: {p.border_icon_hover};
}}

QFrame[statusPill="true"] {{
    min-height: 42px;
    background: {subtle};
    border: 1px solid {p.border};
    border-radius: 12px;
}}
QFrame[statusPill="true"] QLabel {{ background: transparent; }}
QLabel#modernStatusLabel {{
    color: {p.text_primary};
    font-size: 14px;
    font-weight: 600;
}}
QLabel#modernStatusValue {{
    color: {p.text_secondary};
    font-size: 14px;
    font-weight: 600;
    padding: 3px 6px;
    border-radius: 5px;
}}
QLabel#modernStatusValue[statusKind="success"] {{ color: {overview_success_fg}; background: {success_bg}; }}
QLabel#modernStatusValue[statusKind="info"] {{ color: {overview_info_fg}; background: {selected}; }}
QLabel#modernStatusValue[statusKind="warning"] {{ color: {overview_warning_fg}; background: {warning_bg}; }}
QLabel#modernStatusValue[statusKind="danger"] {{ color: {overview_danger_fg}; background: {danger_bg}; }}
QLabel#modernStatusDot {{ border: none; border-radius: 4px; }}
QLabel#modernStatusDot[statusKind="success"] {{ background-color: {p.success}; }}
QLabel#modernStatusDot[statusKind="info"] {{ background-color: {p.info}; }}
QLabel#modernStatusDot[statusKind="warning"] {{ background-color: {p.warning}; }}
QLabel#modernStatusDot[statusKind="danger"] {{ background-color: {p.danger}; }}
QLabel#modernStatusDot[statusKind="neutral"] {{ background-color: {p.text_muted}; }}

QWidget#modernSidebar {{
    background: {p.surface};
    border-right: 1px solid {p.border};
}}
QScrollArea#modernSidebarScroll,
QScrollArea#modernSidebarScroll > QWidget,
QWidget#modernSidebarScrollContent {{
    background: transparent;
    border: none;
}}
QLabel#modernNavSectionTitle {{
    padding: {m.NAV_SECTION_PADDING_TOP}px 12px {m.NAV_SECTION_PADDING_BOTTOM}px;
    color: {p.text_muted};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 600;
    letter-spacing: 0.6px;
}}
QPushButton[navigationItem="true"] {{
    min-height: {m.NAV_ITEM_HEIGHT}px;
    padding: 0 12px;
    border: none;
    border-radius: 8px;
    color: {p.text_primary};
    background: transparent;
    text-align: left;
    font-size: {m.FONT_BODY}px;
    font-weight: 500;
}}
QPushButton[navigationItem="true"]:hover {{
    color: {p.text_primary};
    background: {p.surface_hover};
}}
QPushButton[navigationItem="true"]:checked {{
    color: {p.primary_on_selected};
    background: {selected};
    font-weight: 700;
}}
QPushButton[navigationItem="true"][navBadgeKind="pending"] {{
    color: {overview_warning_fg};
    font-weight: 700;
}}
QPushButton[navigationItem="true"][navBadgeKind="alert"] {{
    color: {overview_danger_fg};
    font-weight: 700;
}}
QPushButton[navigationItem="true"][navBadgeKind="pending"]:checked,
QPushButton[navigationItem="true"][navBadgeKind="alert"]:checked {{
    color: {p.primary_on_selected};
    background: {selected};
    font-weight: 700;
}}
QPushButton[navigationItem="true"][collapsed="true"] {{
    padding: 0;
    text-align: center;
}}
QFrame#modernSidebarDivider {{
    color: {p.border};
    background: {p.border};
    max-height: 1px;
    border: none;
}}

QTabWidget#modernPageHost::pane {{ border: 0; background: transparent; }}
QTabWidget#modernPageHost > QWidget {{ background: transparent; }}
QWidget#modernOverviewPage,
QScrollArea#modernOverviewScroll,
QWidget#modernOverviewCanvas,
QWidget#modernLegacyPage,
QScrollArea#modernLegacyScroll,
QWidget#modernLegacyCanvas {{ background: transparent; border: none; }}
QWidget#modernPageHeader {{
    background: {p.surface};
    border-bottom: 1px solid {p.border};
}}
QLabel#modernNavigationBadge {{
    min-width: 18px;
    min-height: 18px;
    padding: 0 3px;
    border: none;
    border-radius: 9px;
    color: {overview_danger_fg};
    background: {danger_bg};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 700;
}}
QLabel#modernNavigationBadge[badgeKind="pending"] {{
    color: {overview_warning_fg};
    background: {warning_bg};
}}
QLabel#modernNavigationBadge[badgeKind="activity"] {{
    color: {overview_info_fg};
    background: {activity_badge_background};
}}
QLabel#modernNavigationBadge[selected="true"] {{
    color: white;
    background: {p.primary_selection};
}}
QLabel#modernPageHeaderTitle {{
    color: {p.text_primary};
    font-size: {m.FONT_PAGE_TITLE}px;
    font-weight: 700;
}}
QLabel#modernPageHeaderSubtitle {{
    color: {p.text_secondary};
    font-size: {m.FONT_SECONDARY}px;
}}
QWidget#modernPageHeaderActions QPushButton {{
    min-height: 34px;
    padding: 0 12px;
    border: 1px solid {p.border};
    border-radius: 8px;
    background: {p.surface};
    color: {p.text_primary};
    font-weight: 500;
}}
QWidget#modernPageHeaderActions QPushButton:hover {{
    background: {p.surface_hover};
    border-color: {p.border_strong};
}}

QScrollArea#resultDashboardScrollArea,
QWidget#modernDashboardViewport,
QWidget#modernDashboardCanvas {{ background: {p.app_background}; border: none; }}
QFrame#dashboardMetric {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 8px;
}}
QLabel#dashboardMetricTitle {{ color: {p.text_secondary}; }}
QLabel#dashboardMetricValue {{ color: {p.text_primary}; }}

QLabel#modernPageTitle {{
    color: {p.text_primary};
    font-size: {m.FONT_PAGE_TITLE}px;
    font-weight: 700;
}}
QLabel#modernPageSubtitle {{
    color: {p.text_secondary};
    font-size: {m.FONT_SECONDARY}px;
}}
QLabel#modernClockDate {{
    min-width: 126px;
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 700;
}}
QLabel#modernClockTime {{
    min-width: 126px;
    color: {p.text_primary};
    font-size: 28px;
    font-weight: 800;
}}

QFrame[modernCard="true"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {m.RADIUS_CARD}px;
}}
QFrame[metricCard="true"] {{ background: {p.surface}; }}
QLabel#modernMetricTitle {{
    color: {p.text_secondary};
    font-size: {m.FONT_BODY}px;
    font-weight: 600;
}}
QLabel#modernMetricValue {{
    color: {p.text_primary};
    font-size: {m.FONT_METRIC_VALUE}px;
    font-weight: 700;
}}
QLabel#modernMetricNote {{ color: {p.text_muted}; font-size: {m.FONT_CAPTION}px; }}
QLabel#modernMetricIcon {{
    color: {p.text_primary};
    background: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QLabel#modernSectionTitle {{
    color: {p.text_primary};
    font-size: {m.FONT_SECTION_TITLE}px;
    font-weight: 700;
}}
QLabel#modernSectionNote,
QLabel#modernDetailLabel {{
    color: {p.text_muted};
    font-size: {m.FONT_CAPTION}px;
}}
QPushButton#modernOverviewFilter {{
    min-height: 28px;
    padding: 0 10px;
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_secondary};
    background: {subtle};
    font-size: {m.FONT_BODY}px;
}}
QPushButton#modernOverviewFilter:hover {{
    color: {p.primary_on_selected};
    border-color: {p.primary};
    background: {selected};
}}
QLabel#modernChartLegend {{
    color: {p.text_muted};
    font-size: {m.FONT_CAPTION}px;
}}
QWidget#modernPreviewTaskForm {{
    padding: 5px 0;
}}
QLabel#modernPreviewFieldLabel {{
    color: {p.text_secondary};
    font-size: {m.FONT_SECONDARY}px;
}}
QLineEdit#modernPreviewField {{
    min-height: 32px;
    padding: 0 10px;
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_primary};
    background: {subtle};
    font-size: {m.FONT_BODY}px;
}}
QLabel#modernPreviewSmartNote {{ color: {p.text_muted}; font-size: {m.FONT_CAPTION}px; }}
QLabel#modernWorkValue {{
    color: {p.text_primary};
    font-size: 14px;
    font-weight: 700;
}}
QComboBox#modernAttentionFilter {{
    background: {p.surface}; color: {p.text_primary};
    selection-background-color: {p.primary_selection}; selection-color: white;
    border: 1px solid {p.border}; border-radius: 6px;
    padding: 5px 6px; font-size: {m.FONT_BODY}px; min-height: 20px;
}}
QComboBox#modernAttentionFilter QAbstractItemView {{
    background: {p.surface}; color: {p.text_primary};
    selection-background-color: {p.primary_selection}; selection-color: white;
}}
QLabel#modernAttentionPager {{ color: {p.text_secondary}; font-size: {m.FONT_SECONDARY}px; }}
QPushButton[attentionPager="true"] {{ padding: 0; font-size: 20px; font-weight: 700; color: {p.text_primary}; }}
QPushButton[attentionPager="true"]:disabled {{ color: {p.text_muted}; }}
QFrame#modernQueueRow,
QFrame#modernAttentionRow {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {p.border};
}}
QLabel#modernQueueIndex,
QLabel#modernQueueAccount,
QLabel#modernQueuePercentage,
QLabel#modernQueueSpeed,
QLabel#modernQueueTime {{
    color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
}}
QLabel#modernQueueIndex {{ color: {p.text_secondary}; }}
QLabel#modernQueueStatus {{ font-size: {m.FONT_BODY}px; font-weight: 600; }}
QLabel#modernQueueStatus[queueKind="success"] {{ color: {overview_success_fg}; }}
QLabel#modernQueueStatus[queueKind="info"] {{ color: {overview_info_fg}; }}
QLabel#modernQueueStatus[queueKind="neutral"] {{ color: {p.text_muted}; }}
QProgressBar#modernQueueProgress {{
    min-height: 7px;
    max-height: 7px;
    border: none;
    border-radius: 4px;
    background: {p.border};
}}
QProgressBar#modernQueueProgress::chunk {{
    border-radius: 4px;
    background: {p.primary};
}}
QLabel#modernAttentionDot {{ font-size: 13px; }}
QLabel#modernAttentionDot[attentionKind="danger"] {{ color: {p.danger_fg}; }}
QLabel#modernAttentionDot[attentionKind="warning"] {{ color: {p.warning_fg}; }}
QLabel#modernAttentionDot[attentionKind="info"] {{ color: {p.info_fg}; }}
QLabel#modernAttentionTitle {{ color: {p.text_primary}; font-size: {m.FONT_BODY}px; font-weight: 600; }}
QLabel#modernAttentionNote {{ color: {p.text_primary}; font-size: {m.FONT_CAPTION}px; }}
QLabel#modernAttentionTime {{ color: {p.text_secondary}; font-size: {m.FONT_SECONDARY}px; }}
QLabel#modernDetailValue {{
    color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
    font-weight: 600;
}}
QLabel#modernOverviewStartupBadge {{
    min-height: 30px;
    padding: 0 12px;
    color: {p.text_secondary};
    background: {subtle};
    border: 1px solid {p.border};
    border-radius: 15px;
    font-size: {m.FONT_CAPTION}px;
    font-weight: 700;
}}
QLabel#modernOverviewStartupBadge[startupKind="success"] {{
    color: {overview_success_fg};
    background: {success_bg};
    border-color: {overview_success_border};
}}
QLabel#modernOverviewStartupBadge[startupKind="warning"] {{
    color: {overview_warning_fg};
    background: {warning_bg};
    border-color: {overview_warning_border};
}}
QLabel#modernOverviewStartupBadge[startupKind="info"] {{
    color: {overview_info_fg};
    background: {selected};
    border-color: {overview_info_border};
}}
QFrame#modernOverviewStatusBand {{
    min-height: 40px;
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 9px;
}}
QLabel#modernOverviewStatusBadge {{
    min-height: 26px;
    padding: 0 11px;
    border: 1px solid {p.border};
    border-radius: 14px;
    color: {p.text_secondary};
    background: {subtle};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 700;
}}
QLabel#modernOverviewStatusBadge[startupKind="success"] {{
    color: {overview_success_fg}; background: {success_bg}; border-color: {overview_success_border};
}}
QLabel#modernOverviewStatusBadge[startupKind="warning"] {{
    color: {overview_warning_fg}; background: {warning_bg}; border-color: {overview_warning_border};
}}
QLabel#modernOverviewStatusBadge[startupKind="info"] {{
    color: {overview_info_fg}; background: {selected}; border-color: {overview_info_border};
}}
QLabel#modernOverviewStatusNote {{
    color: {p.text_secondary}; font-size: {m.FONT_SECONDARY}px;
}}
QLabel#modernOverviewStatusLastTask {{
    color: {p.text_secondary}; font-size: {m.FONT_CAPTION}px;
}}
QFrame#modernOverviewReminder {{
    min-height: 42px;
    background: {warning_bg};
    border: 1px solid {overview_warning_border};
    border-radius: 9px;
}}
QFrame#modernOverviewReminder[reminderKind="danger"] {{
    background: {danger_bg}; border-color: {overview_danger_border};
}}
QFrame#modernOverviewReminder[reminderKind="neutral"] {{
    background: {subtle}; border-color: {p.border};
}}
QLabel#modernOverviewReminderIcon {{
    color: {overview_warning_fg}; font-size: 12px;
}}
QLabel#modernOverviewReminderIcon[reminderKind="danger"] {{ color: {overview_danger_fg}; }}
QLabel#modernOverviewReminderIcon[reminderKind="neutral"] {{ color: {p.text_muted}; }}
QLabel#modernOverviewReminderText {{
    color: {overview_warning_fg}; font-size: {m.FONT_BODY}px; font-weight: 600;
}}
QFrame#modernOverviewReminder[reminderKind="danger"] QLabel#modernOverviewReminderText {{
    color: {overview_danger_fg};
}}
QPushButton#modernOverviewReminderSecondary {{
    min-height: 30px; padding: 0 11px; border: 1px solid {p.border};
    border-radius: 7px; background: {p.surface}; color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
}}
QPushButton#modernOverviewReminderSecondary:hover {{
    border-color: {p.border_strong}; background: {p.surface_hover};
}}
QFrame#modernOverviewReminder[reminderKind="warning"] QPushButton[overviewButton="true"][legacyRole="primary"] {{
    background: {overview_warning_fg}; border-color: {overview_warning_fg};
}}
QFrame#modernOverviewReminder[reminderKind="danger"] QPushButton[overviewButton="true"][legacyRole="primary"] {{
    background: {overview_danger_fg}; border-color: {overview_danger_fg};
}}
QFrame#modernOverviewSafetySummary {{
    min-height: 40px;
    max-height: 40px;
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 8px;
}}
QLabel#modernOverviewSafetyCaption {{
    color: {p.text_muted};
    background: transparent;
    border: none;
    font-size: {m.FONT_CAPTION}px;
}}
QLabel#modernOverviewSafetyValue {{
    color: {p.text_primary};
    background: transparent;
    border: none;
    font-size: {m.FONT_SECONDARY}px;
    font-weight: 700;
}}
QLabel#modernOverviewSafetyValue[startupKind="success"] {{ color: {overview_success_fg}; }}
QLabel#modernOverviewSafetyValue[startupKind="warning"] {{ color: {overview_warning_fg}; }}
QLabel#modernOverviewSafetyValue[startupKind="info"] {{ color: {overview_info_fg}; }}
QFrame#modernOverviewSafetyDivider {{
    min-width: 1px;
    max-width: 1px;
    background: {p.border};
    border: none;
}}
QFrame#modernDiagnosticsBanner {{
    background: {selected};
    border: 1px solid {p.border_strong};
    border-radius: 10px;
}}
QLabel#modernDiagnosticState,
QLabel#modernDiagnosticStage {{
    padding: 3px 10px;
    border: 1px solid {p.border};
    border-radius: 7px;
    color: {p.text_secondary};
    background: {p.surface};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 600;
}}
QLabel#modernDiagnosticState[startupKind="success"] {{
    background: {success_bg}; color: {overview_success_fg};
}}
QLabel#modernDiagnosticState[startupKind="warning"] {{
    background: {warning_bg}; color: {overview_warning_fg};
}}
QLabel#modernDiagnosticSummary {{
    color: {p.text_secondary}; font-size: {m.FONT_SECONDARY}px;
}}
QFrame#modernDiagnosticReadCard,
QFrame#modernDiagnosticOutputCard {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QFrame#modernDiagnosticWriteCard {{
    background: {warning_bg};
    border: 1px solid {overview_warning_border};
    border-radius: 10px;
}}
QLabel#modernDiagnosticCardTitle {{
    color: {p.text_primary};
    font-size: {m.FONT_SECTION_TITLE}px;
    font-weight: 700;
}}
QFrame#modernDiagnosticWriteCard QLabel#modernDiagnosticCardTitle {{
    color: {overview_warning_fg};
}}
QWidget#modernOverviewPage QWidget[legacyRoot="true"] QGroupBox[legacyCard="true"] {{
    background: {p.surface};
}}

QPushButton[overviewButton="true"][legacyRole="primary"] {{
    min-height: 40px;
    padding: 0 16px;
    border: none;
    border-radius: 9px;
    color: {overview_primary_text};
    background: {overview_primary_bg};
    font-size: {m.FONT_BODY}px;
    font-weight: 600;
}}
QPushButton[overviewButton="true"][legacyRole="primary"]:hover {{ background: {overview_primary_hover_bg}; }}
QPushButton[overviewButton="true"][legacyRole="secondary"] {{
    min-height: 38px;
    padding: 0 14px;
    border: 1px solid {p.border};
    border-radius: 9px;
    color: {p.text_primary};
    background: {subtle};
    font-size: {m.FONT_BODY}px;
}}
QPushButton[overviewButton="true"][legacyRole="secondary"]:hover {{ background: {p.surface_hover}; }}

QProgressBar#modernThroughputBar {{
    min-height: 9px;
    max-height: 9px;
    border: none;
    border-radius: 4px;
    background: #E7EEF7;
    text-align: center;
}}
QProgressBar#modernThroughputBar::chunk {{
    border-radius: 4px;
    background: {p.primary};
}}

/* ---- All remaining V0.1.6 feature pages: presentation-only modernisation. ---- */
QFrame[modernFeatureSurface="true"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {m.RADIUS_CARD}px;
}}
QWidget[legacyRoot="true"] {{
    background: transparent;
    color: {p.text_primary};
}}
QWidget[legacyRoot="true"] QLabel {{
    color: {p.text_secondary};
    background: transparent;
    font-size: {m.FONT_BODY}px;
}}
QWidget[legacyRoot="true"] QGroupBox[legacyCard="true"] {{
    margin-top: 15px;
    padding: 18px 14px 14px 14px;
    border: 1px solid {p.border};
    border-radius: 10px;
    background: {subtle};
    color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
    font-weight: 700;
}}
QWidget[legacyRoot="true"] QGroupBox[legacyCard="true"]::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 7px;
    color: {p.text_primary};
    background: {p.surface};
}}
QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDoubleSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"] {{
    min-height: 36px;
    padding: 0 10px;
    border: 1px solid {p.border};
    border-radius: 8px;
    background: {p.surface};
    color: {p.text_primary};
    selection-background-color: {p.primary_selection};
}}
QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"]:focus,
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"]:focus,
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"]:focus,
QWidget[legacyRoot="true"] QDoubleSpinBox[legacyModernized="true"]:focus,
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"]:focus,
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"]:focus {{
    border-color: {p.primary};
}}
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"]::drop-down,
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"]::drop-down,
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"]::drop-down {{
    width: 28px;
    border: none;
}}
QWidget[legacyRoot="true"] QTextEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QPlainTextEdit[legacyModernized="true"] {{
    padding: 9px;
    border: 1px solid {p.border};
    border-radius: {m.RADIUS_CONTROL}px;
    background: {p.surface};
    color: {p.text_primary};
    selection-background-color: {p.primary_selection};
}}
QWidget[legacyRoot="true"] QTableView[legacyModernized="true"],
QWidget[legacyRoot="true"] QTableWidget[legacyModernized="true"],
QWidget[legacyRoot="true"] QListView[legacyModernized="true"],
QWidget[legacyRoot="true"] QListWidget[legacyModernized="true"],
QWidget[legacyRoot="true"] QTreeView[legacyModernized="true"] {{
    border: 1px solid {p.border};
    border-radius: {m.RADIUS_CONTROL}px;
    background: {p.surface};
    alternate-background-color: {subtle};
    color: {p.text_primary};
    gridline-color: {p.border};
    selection-background-color: {selected};
    selection-color: {p.text_primary};
}}
QWidget[legacyRoot="true"] QHeaderView::section {{
    min-height: 34px;
    padding: 0 9px;
    border: none;
    border-right: 1px solid {p.border};
    border-bottom: 1px solid {p.border};
    background: {subtle};
    color: {p.text_secondary};
    font-size: {m.FONT_CAPTION}px;
    font-weight: 600;
}}
QWidget[legacyRoot="true"] QTableCornerButton::section {{
    border: none;
    border-right: 1px solid {p.border};
    border-bottom: 1px solid {p.border};
    background: {subtle};
}}
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"] {{
    min-height: 38px;
    padding: 0 14px;
    border: 1px solid {p.border};
    border-radius: 8px;
    background: {subtle};
    color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
    font-weight: 600;
}}
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"]:hover {{
    background: {p.surface_hover};
    border-color: {p.border_strong};
}}
QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"] {{
    border-color: {legacy_primary_bg};
    background: {legacy_primary_bg};
    color: white;
}}
QWidget[legacyRoot="true"] QPushButton[legacyRole="primary"]:hover {{
    border-color: {legacy_primary_hover_bg};
    background: {legacy_primary_hover_bg};
}}
QWidget[legacyRoot="true"] QPushButton[legacyRole="danger"] {{
    border-color: {p.danger};
    background: {danger_bg};
    color: {overview_danger_fg};
}}
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"]:disabled {{
    border-color: {p.border};
    background: {subtle};
    color: {p.text_muted};
}}
QWidget#modernOverviewPage QPushButton[v11Outline="true"]:enabled:!hover,
QWidget#modernOverviewPage QComboBox[v11Outline="true"]:enabled:!hover {{
    border-color: {v11_action_outline};
}}
QWidget[legacyRoot="true"] QCheckBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QRadioButton[legacyModernized="true"] {{
    spacing: 8px;
    color: {p.text_primary};
    font-size: {m.FONT_BODY}px;
}}
QWidget[legacyRoot="true"] QProgressBar[legacyModernized="true"] {{
    min-height: 10px;
    max-height: 10px;
    border: none;
    border-radius: 5px;
    background: {p.border};
    color: transparent;
}}
QWidget[legacyRoot="true"] QProgressBar[legacyModernized="true"]::chunk {{
    border-radius: 5px;
    background: {p.primary};
}}

/* Queue-only presentation; shared theme roles and other pages remain unchanged. */
QWidget[legacyRoot="true"] QFrame[queueCard="true"] {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
}}
QWidget[legacyRoot="true"] QLabel[queueText="title"] {{
    font-size: 18px; font-weight: 700; color: {p.text_primary}; border: none; background: transparent;
}}
QWidget[legacyRoot="true"] QLabel[queueText="strong"] {{ font-size: 14px; font-weight: 600; background: transparent; border: none; }}
QWidget[legacyRoot="true"] QLabel[queueText="secondary"] {{ color: {p.text_secondary}; font-size: 13px; background: transparent; border: none; }}
QWidget[legacyRoot="true"] QLabel[queueText="muted"],
QWidget[legacyRoot="true"] QLabel[queueText="dot"] {{ color: {p.text_muted}; font-size: 12px; background: transparent; border: none; }}
QWidget[legacyRoot="true"] QLabel[queueText="status"] {{
    color: {p.text_muted}; background: {subtle}; border: none; border-radius: 6px; padding: 4px 10px; font-size: 12px;
}}
QWidget[legacyRoot="true"] QLabel[queueStatus="completed"] {{ color: {overview_success_fg}; background: {success_bg}; }}
QWidget[legacyRoot="true"] QLabel[queueStatus="running"] {{ color: {p.primary_on_selected}; background: {selected}; }}
QWidget[legacyRoot="true"] QLabel[queueStatus="failed"] {{ color: {overview_danger_fg}; background: {danger_bg}; }}
QWidget[legacyRoot="true"] QFrame[queueFlow] {{ background: {subtle}; border: 1px solid {p.border}; border-radius: 8px; }}
QWidget[legacyRoot="true"] QFrame[queueFlow="running"] {{ background: {selected}; border-color: {p.primary_on_selected}; }}
QWidget[legacyRoot="true"] QFrame[queueFlow="completed"] QLabel[queueText="dot"] {{ color: {overview_success_fg}; }}
QWidget[legacyRoot="true"] QFrame[queueFlow="failed"] {{ border-color: {overview_danger_fg}; }}
QWidget[legacyRoot="true"] QFrame[queueRisk="true"] {{ background: {warning_bg}; border: 1px solid {overview_warning_fg}; border-radius: 8px; }}
QWidget[legacyRoot="true"] QLabel[queueText="notice"] {{ background: {warning_bg}; color: {overview_warning_fg}; border: 1px solid {p.border}; border-radius: 8px; padding: 10px; font-size: 13px; }}
QWidget[legacyRoot="true"] QPushButton#queueApplyTemplate[legacyRole="tertiary"] {{ background: transparent; color: {p.primary_on_selected}; }}
QWidget[legacyRoot="true"] QPushButton#queueApplyTemplate[legacyRole="tertiary"][queueActionActive="true"],
QWidget[legacyRoot="true"] QPushButton#queueApplyTemplate[legacyRole="tertiary"][queueActionActive="true"]:disabled {{ background: {p.primary_selection}; border-color: {p.primary_selection}; color: white; }}
QWidget[legacyRoot="true"] QToolButton[queueDisclosure="true"] {{
    color: {p.primary_on_selected}; background: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 5px 8px; min-height: 22px; font-size: 13px; font-weight: 600;
}}
QWidget[legacyRoot="true"] QToolButton[queueDisclosure="true"]:hover {{ background: {selected}; }}
QWidget[legacyRoot="true"] QToolButton[queueDisclosure="true"]:focus {{ border-color: {p.primary_on_selected}; }}
QWidget[legacyRoot="true"] QLabel[queueText="clock"] {{ background: transparent; border: none; }}
QWidget[legacyRoot="true"] QFrame[queuePostBand="true"] {{ border-top: 1px solid {p.border}; }}
QWidget[legacyRoot="true"] QFrame[queuePanel="true"] {{
    background: {subtle}; border: 1px solid {p.border}; border-radius: 8px;
}}
QWidget[legacyRoot="true"] QFrame[queueDivider="true"] {{
    background: {p.border}; border: none; border-radius: 0px;
}}
QWidget[legacyRoot="true"] QLabel[queueText="section"] {{
    background: {selected}; color: {p.primary_on_selected}; border: none;
    border-radius: 6px; font-size: 13px; font-weight: 700;
}}
QWidget[legacyRoot="true"] QLabel[queueAccent="true"] {{ color: {p.primary_on_selected}; }}
QWidget[legacyRoot="true"] QLabel[queueText="warning"] {{
    color: {overview_warning_fg}; border: none; background: transparent; font-weight: 600;
}}
QWidget[legacyRoot="true"] QLabel[queueMark] {{
    border: 1px solid {p.border_strong}; border-radius: 10px;
    background: transparent; color: {p.text_muted}; padding: 0px;
}}
QWidget[legacyRoot="true"] QLabel[queueText="dot"][queueMark] {{ border-radius: 11px; }}
QWidget[legacyRoot="true"] QLabel[queueMark="running"] {{
    border-color: {p.primary_on_selected}; color: {p.primary_on_selected};
}}
QWidget[legacyRoot="true"] QFrame[queueFlow="running"] QLabel[queueMark="running"] {{
    background: {p.primary_selection}; color: white; border-color: {p.primary_selection};
}}
QWidget[legacyRoot="true"] QLabel[queueMark="completed"] {{
    border-color: {overview_success_fg}; color: {overview_success_fg}; background: {success_bg};
}}
QWidget[legacyRoot="true"] QLabel[queueMark="failed"] {{ border-color: {overview_danger_fg}; color: {overview_danger_fg}; }}
QWidget[legacyRoot="true"] QTextEdit#queueLogOutput {{
    border: none; border-radius: 0px; background: transparent; padding: 12px 14px;
}}
QWidget[legacyRoot="true"] QPushButton[queueDisclosure="true"] {{
    border: none; background: transparent; padding-left: 18px; padding-right: 0px;
    color: {p.text_secondary}; text-align: left;
}}
QWidget[legacyRoot="true"] QFrame[queueCountdown="true"] {{
    background: {warning_bg}; border: 1px solid {overview_warning_fg}; border-radius: 8px;
}}
QWidget[legacyRoot="true"] QPushButton#queueCountdownCancel {{
    background: #B84A00; color: white; border-color: {"#A34000" if self._mode is ThemeMode.LIGHT else "#FFB27A"};
}}
QWidget[legacyRoot="true"] QPushButton#queueCountdownCancel:hover {{
    background: #A34000; color: white; border-color: {"#A34000" if self._mode is ThemeMode.LIGHT else "#FFB27A"};
}}
QWidget[legacyRoot="true"] QPushButton#queueCountdownCancel:pressed {{
    background: #8C3600; color: white; border-color: {"#A34000" if self._mode is ThemeMode.LIGHT else "#FFB27A"};
}}

QWidget[legacyRoot="true"] QFrame[auditFrame="true"] {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
}}
QWidget[legacyRoot="true"] QScrollArea#modernAuditBodyScroll,
QWidget[legacyRoot="true"] QWidget#modernAuditBodyViewport,
QWidget[legacyRoot="true"] QWidget#modernAuditBodyCanvas,
QWidget[legacyRoot="true"] QWidget#modernAuditMain,
QWidget[legacyRoot="true"] QScrollArea#modernAuditDetailsScroll,
QWidget[legacyRoot="true"] QWidget#modernAuditDetailsViewport,
QWidget[legacyRoot="true"] QWidget#modernAuditDetailsContent {{
    background: {p.surface}; border: none; border-radius: 0px;
}}
QWidget[legacyRoot="true"] QScrollArea#modernAuditEvidenceScroll,
QWidget[legacyRoot="true"] QWidget#modernAuditEvidenceViewport,
QWidget[legacyRoot="true"] QLabel#modernAuditEvidenceText {{
    background: {subtle}; color: {p.text_primary}; border: none; padding: 0px;
}}
QWidget[legacyRoot="true"] QFrame#modernAuditDetailsCard {{
    border: none; border-left: 1px solid {p.border}; border-radius: 0px;
}}
QWidget[legacyRoot="true"] QFrame#modernAuditReasonBlock,
QWidget[legacyRoot="true"] QFrame#modernAuditDecisionBlock,
QWidget[legacyRoot="true"] QFrame#modernAuditEvidenceBlock {{
    background: {subtle}; border-radius: 8px;
}}
QWidget[legacyRoot="true"] QLabel[auditText] {{ background: transparent; border: none; padding: 0px; }}
QWidget[legacyRoot="true"] QLabel[auditText="secondary"],
QWidget[legacyRoot="true"] QLabel[auditText="muted"] {{ color: {p.text_secondary}; font-size: 13px; }}
QWidget[legacyRoot="true"] QLabel[auditText="body"] {{ color: {p.text_primary}; font-size: 14px; }}
QWidget[legacyRoot="true"] QLabel[auditText="bodyStrong"] {{ color: {p.text_primary}; font-size: 14px; font-weight: 700; }}
QWidget[legacyRoot="true"] QLabel[auditText="title"] {{ color: {p.text_primary}; font-size: 18px; font-weight: 700; }}
QWidget[legacyRoot="true"] QLabel[auditText="number"] {{ color: {p.text_primary}; font-size: 22px; font-weight: 700; }}
QWidget[legacyRoot="true"] QLabel[auditText="selected"] {{ color: {p.primary_on_selected}; font-size: 14px; font-weight: 700; }}
QWidget[legacyRoot="true"] QLabel[auditText="warning"] {{ color: {overview_warning_fg}; background: transparent; border: none; padding: 0px; font-size: 13px; }}
QWidget[legacyRoot="true"] QLabel[auditText="status"] {{ background: {subtle}; color: {p.text_secondary}; border-radius: 5px; padding: 3px 8px; font-size: 12px; }}
QWidget[legacyRoot="true"] QLabel[auditText="status"][auditState="success"] {{ background: {success_bg}; color: {overview_success_fg}; }}
QWidget[legacyRoot="true"] QLabel[auditText="status"][auditState="warning"] {{ background: {warning_bg}; color: {overview_warning_fg}; }}
QWidget[legacyRoot="true"] QLabel[auditText="status"][auditState="busy"] {{ background: {selected}; color: {p.primary_on_selected}; }}
QWidget[legacyRoot="true"] QFrame#modernAuditDivider {{ background: {p.border}; border: none; border-radius: 0px; }}
QWidget[legacyRoot="true"] QLabel#modernAuditNotice {{
    color: {overview_warning_fg}; background: {warning_bg}; border: 1px solid {overview_warning_border}; border-radius: 8px; padding: 10px 14px; font-size: 13px;
}}
QWidget[legacyRoot="true"] QPushButton[auditFilter="true"] {{
    border-radius: 16px; color: {p.text_secondary}; background: {subtle}; padding-left: 13px; padding-right: 13px;
}}
QWidget[legacyRoot="true"] QPushButton[auditFilter="true"]:checked {{
    color: {p.primary_on_selected}; background: {selected}; border-color: {p.primary_on_selected}; font-weight: 700;
}}
QWidget[legacyRoot="true"] QTableView#modernAuditTable {{ border: none; border-top: 1px solid {p.border}; border-radius: 0px; }}
QWidget[legacyRoot="true"] QTextEdit#modernAuditReasonText,
QWidget[legacyRoot="true"] QTextEdit#modernAuditOutput {{ border: none; background: transparent; border-radius: 0px; padding: 0px; }}
QWidget[legacyRoot="true"] QPushButton#modernAuditApply[legacyRole="protected"] {{
    color: {overview_warning_fg}; background: {warning_bg}; border-color: {overview_warning_fg}; font-weight: 700;
}}
QWidget[legacyRoot="true"] QPushButton#modernAuditApply[legacyRole="protected"]:hover {{ border-width: 2px; }}
/* Account-task master write: only this new protected action and its own copy. */
QWidget[legacyRoot="true"] QPushButton#modernMasterPersist[legacyRole="protected"] {{
    color: {overview_warning_fg}; background: {warning_bg}; border-color: {overview_warning_fg}; font-weight: 700;
}}
QWidget[legacyRoot="true"] QPushButton#modernMasterPersist[legacyRole="protected"]:hover {{ border-width: 2px; }}
QWidget[legacyRoot="true"] QPushButton#modernMasterPersist:disabled {{ color: {p.text_muted}; background: {subtle}; border-color: {p.border}; }}
QWidget[legacyRoot="true"] QLabel#taskQuickNameHint,
QWidget[legacyRoot="true"] QLabel#masterEarliestHelp {{ color: {p.text_secondary}; font-size: 13px; }}
QWidget[legacyRoot="true"] QLabel#taskDateError {{ color: {overview_danger_fg}; font-weight: 700; }}
QWidget[legacyRoot="true"] QLabel#masterEarliestSummary {{ font-size: 14px; padding: 4px 0; }}
QWidget[legacyRoot="true"] QLabel#masterEarliestSummary[masterEarliestTone="danger"] {{ color: {overview_danger_fg}; }}
QWidget[legacyRoot="true"] QLabel#masterEarliestSummary[masterEarliestTone="success"] {{ color: {overview_success_fg}; }}
QWidget[legacyRoot="true"] QLabel#masterEarliestSummary[masterEarliestTone="warning"] {{ color: {overview_warning_fg}; }}
QWidget[legacyRoot="true"] QLabel#masterEarliestScope {{ color: {p.text_secondary}; background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 8px; padding: 12px; font-size: 13px; }}
QWidget[legacyRoot="true"] QPushButton#modernAuditClear {{ color: {overview_danger_fg}; background: transparent; border-color: {overview_danger_fg}; }}
QWidget[legacyRoot="true"] QPushButton#modernAuditApply:disabled,
QWidget[legacyRoot="true"] QPushButton#modernAuditClear:disabled {{ color: {p.text_muted}; background: {subtle}; border-color: {p.border}; }}
QWidget[legacyRoot="true"] QToolButton#modernAuditCloseDetails {{ color: {p.text_secondary}; background: {p.surface}; border: 1px solid {p.border}; border-radius: 6px; font-size: 22px; }}

/* Observation list v1: all rules are scoped to this page's new presentation. */
QWidget[watchlistPage="true"] QFrame[watchlistFrame="true"] {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px;
}}
QWidget[watchlistPage="true"] QFrame[legacySectionCard="true"] {{ border-radius: 12px; }}
QWidget[watchlistPage="true"] QScrollArea#modernWatchlistBodyScroll,
QWidget[watchlistPage="true"] QWidget#modernWatchlistBodyViewport,
QWidget[watchlistPage="true"] QWidget#modernWatchlistBodyCanvas {{ background: transparent; border: none; }}
QWidget[watchlistPage="true"] QScrollArea#modernWatchlistGuideScroll,
QWidget[watchlistPage="true"] QWidget#modernWatchlistGuideViewport,
QWidget[watchlistPage="true"] QWidget#modernWatchlistGuideContent {{ background: {p.surface}; border: none; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistActions {{ border: none; border-top: 1px solid {p.border}; background: {p.surface}; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistActionIdentity {{ border: none; border-bottom: 1px solid {p.border}; background: {p.surface}; }}
QWidget[watchlistPage="true"] QLabel#modernWatchlistActionHint {{ font-size: 12px; color: {p.text_secondary}; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistReceiptHeader {{ border: none; border-bottom: 1px solid {p.border}; background: {p.surface}; border-top-left-radius: 12px; border-top-right-radius: 12px; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistReceiptBody {{ border: none; background: {p.surface_alt}; border-bottom-left-radius: 12px; border-bottom-right-radius: 12px; }}
QWidget[watchlistPage="true"] QLabel#modernWatchlistRecordState {{ color: {p.text_secondary}; background: {p.surface_alt}; border: none; border-radius: 5px; font-size: 12px; padding: 2px 8px; }}
QWidget[watchlistPage="true"] QLabel#modernWatchlistRecordState[watchlistRecordTone="info"] {{ color: {p.primary_on_selected}; background: {selected}; }}
QWidget[watchlistPage="true"] QLabel#modernWatchlistRecordState[watchlistRecordTone="warning"] {{ color: {overview_warning_fg}; background: {warning_bg}; }}
QWidget[watchlistPage="true"] QLabel[watchlistText] {{ background: transparent; border: none; padding: 0px; color: {p.text_primary}; font-size: 14px; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="title"] {{ font-size: 18px; font-weight: 700; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="bodyStrong"] {{ font-weight: 700; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="secondary"] {{ color: {p.text_secondary}; font-size: 13px; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="caption"] {{ color: {p.text_secondary}; font-size: 12px; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="step"] {{ color: {p.text_muted}; font-size: 13px; }}
QWidget[watchlistPage="true"] QLabel[watchlistState="current"] {{ color: {p.primary_on_selected}; background: {selected}; font-weight: 700; }}
QWidget[watchlistPage="true"] QLabel[watchlistState="done"] {{ color: {overview_success_fg}; }}
QWidget[watchlistPage="true"] QLabel[watchlistState="error"] {{ color: {overview_danger_fg}; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="step"][watchlistState="current"] {{ background: transparent; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="stepIndex"] {{ color: {p.text_muted}; border: 1px solid {p.border_strong}; border-radius: 13px; font-size: 12px; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="stepIndex"][watchlistState="current"] {{ color: #FFFFFF; background: {p.primary_solid}; border-color: {p.primary_solid}; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="stepIndex"][watchlistState="done"] {{ color: {overview_success_fg}; background: {success_bg}; border-color: {overview_success_fg}; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="stepIndex"][watchlistState="error"] {{ color: {overview_danger_fg}; border-color: {overview_danger_fg}; }}
QWidget[watchlistPage="true"] QFrame[watchlistLine="true"] {{ background: {p.border}; border: none; border-radius: 0px; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistGuideHeader {{ background: {p.surface}; border: none; border-bottom: 1px solid {p.border}; }}
QWidget[watchlistPage="true"] QWidget[watchlistBlockHeading="true"] {{ background: {subtle}; border: none; border-bottom: 1px solid {p.border}; border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistNoteHistory {{ background: transparent; border: none; border-top: 1px solid {p.border}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout {{ background: {selected}; }}
QWidget[watchlistPage="true"] QLabel[watchlistText="calloutMark"] {{ color: {p.primary_on_selected}; border: 1px solid {p.primary_on_selected}; border-radius: 12px; font-size: 13px; font-weight: 700; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout QLabel[watchlistText="bodyStrong"] {{ color: {p.primary_on_selected}; font-size: 16px; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="warning"] {{ background: {warning_bg}; border-color: {overview_warning_border}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="warning"] QLabel[watchlistText="bodyStrong"] {{ color: {overview_warning_fg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="warning"] QLabel[watchlistText="calloutMark"] {{ color: {overview_warning_fg}; border-color: {overview_warning_fg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="danger"] {{ background: {danger_bg}; border-color: {overview_danger_border}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="danger"] QLabel[watchlistText="bodyStrong"] {{ color: {overview_danger_fg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="danger"] QLabel[watchlistText="calloutMark"] {{ color: {overview_danger_fg}; border-color: {overview_danger_fg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="success"] {{ background: {success_bg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="success"] QLabel[watchlistText="bodyStrong"] {{ color: {overview_success_fg}; }}
QWidget[watchlistPage="true"] QFrame#modernWatchlistCallout[watchlistTone="success"] QLabel[watchlistText="calloutMark"] {{ color: {overview_success_fg}; border-color: {overview_success_fg}; }}
QWidget[watchlistPage="true"] QToolButton#modernWatchlistHistoryToggle {{ background: {subtle}; color: {p.text_secondary}; border: 1px solid {p.border}; border-radius: 8px; padding: 7px 10px; font-size: 13px; text-align: left; }}
QWidget[watchlistPage="true"] QLabel#modernWatchlistHistory {{ background: {subtle}; border: 1px solid {p.border}; border-radius: 8px; padding: 12px; }}
QWidget[watchlistPage="true"] QTableView[watchlistTable="true"] {{ border: none; border-top: 1px solid {p.border}; border-radius: 0px; }}
QWidget[watchlistPage="true"] QWidget#modernWatchlistActions QPushButton[watchlistAction="true"] {{ font-size: 13px; padding-left: 13px; padding-right: 13px; }}
QWidget[watchlistPage="true"] QTextEdit#modernWatchlistOutput {{ border: none; background: transparent; padding: 0px; border-radius: 0px; }}

/* Collector v1: page-scoped additions, original shared rules are retained. */
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText] {{ color: {p.text_primary}; font-size: 14px; background: transparent; border: none; padding: 0px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="cardTitle"] {{ font-size: 18px; font-weight: 700; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="strong"] {{ font-size: 18px; font-weight: 600; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="bodyStrong"] {{ font-size: 14px; font-weight: 600; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="resultStrong"] {{ font-size: 16px; font-weight: 600; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="secondary"] {{ color: {p.text_secondary}; font-size: 14px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="hint"] {{ color: {p.text_secondary}; font-size: 12px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="sectionNumber"] {{ color: {p.primary_on_selected}; background: {selected}; font-size: 13px; font-weight: 700; border-radius: 5px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="step"] {{ color: {p.primary_on_selected}; border: 1px solid {p.border_strong}; border-radius: 12px; font-size: 12px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="emptyMark"] {{ color: {p.primary_on_selected}; background: {selected}; border: 1px solid {p.border_strong}; border-radius: 18px; font-size: 20px; font-weight: 600; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="badge"] {{ color: {p.text_secondary}; background: {subtle}; padding: 3px 9px; border-radius: 5px; font-size: 12px; font-weight: 600; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="endpoint"] {{ color: {p.text_secondary}; border: 1px solid {p.border}; border-radius: 6px; padding: 6px 12px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="note"] {{ color: {p.text_secondary}; background: {subtle}; border: 1px solid {p.border}; padding: 10px 12px; border-radius: 8px; font-size: 13px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorTone="success"],
QWidget[legacyRoot="true"][collectorPage="true"] QWidget[collectorMark="true"][collectorTone="success"] {{ color: {overview_success_fg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorTone="warning"],
QWidget[legacyRoot="true"][collectorPage="true"] QWidget[collectorMark="true"][collectorTone="warning"] {{ color: {overview_warning_fg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorTone="danger"],
QWidget[legacyRoot="true"][collectorPage="true"] QWidget[collectorMark="true"][collectorTone="danger"] {{ color: {overview_danger_fg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QWidget[collectorMark="true"][collectorTone="neutral"] {{ color: {p.text_secondary}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="badge"][collectorTone="success"] {{ background: {success_bg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="badge"][collectorTone="warning"] {{ background: {warning_bg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="badge"][collectorTone="danger"] {{ background: {danger_bg}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel[collectorText="notice"] {{ border: 1px solid {overview_warning_border}; background: {warning_bg}; color: {overview_warning_fg}; padding: 10px 12px; border-radius: 8px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QLabel#modernCollectorReceiptNotice[collectorTone="danger"] {{ color: {overview_danger_fg}; background: {danger_bg}; border-color: {overview_danger_border}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QFrame#modernCollectorResultTile {{ background: {subtle}; border: 1px solid {p.border}; border-radius: 8px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QFrame#modernCollectorCardHeader {{ border: none; border-bottom: 1px solid {p.border}; background: transparent; }}
QWidget[legacyRoot="true"][collectorPage="true"] QFrame#modernCollectorScriptFooter {{ border: none; border-top: 1px solid {p.border}; background: transparent; }}
QWidget[legacyRoot="true"][collectorPage="true"] QWidget#modernCollectorMaintenance {{ border-top: 1px solid {p.border}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QToolButton[collectorFold="true"] {{ color: {p.text_secondary}; background: transparent; border: none; padding: 7px 0px; font-size: 13px; text-align: left; }}
QWidget[legacyRoot="true"][collectorPage="true"] QToolButton[collectorFold="true"]:focus {{ border: 1px solid {p.primary}; border-radius: 4px; }}
QWidget[legacyRoot="true"][collectorPage="true"] QPushButton[legacyRole="tertiary"] {{ color: {p.primary_on_selected}; border: 1px solid transparent; background: transparent; }}
QWidget[legacyRoot="true"][collectorPage="true"] QPushButton[legacyRole="tertiary"]:disabled {{ color: {p.text_secondary}; }}
QWidget[legacyRoot="true"][collectorPage="true"] QTextEdit#modernCollectorServiceOutput,
QWidget[legacyRoot="true"][collectorPage="true"] QTextEdit#modernCollectorReceiptEvidence {{ color: {p.text_primary}; background: {subtle}; border: 1px solid {p.border}; border-radius: 8px; padding: 12px; font-size: 14px; }}

QScrollBar:vertical {{
    width: 11px;
    margin: 2px;
    background: transparent;
}}
QScrollBar::handle:vertical {{
    min-height: 32px;
    border-radius: 4px;
    background: {p.border_strong};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QWidget[legacyRoot="true"] QFrame#queueLogPanel {{ border: none; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] {{ background: {subtle}; border: 1px solid {p.border}; border-radius: 8px; }}
QWidget[legacyRoot="true"] QWidget[sessionLogToolbar="true"] {{ border: none; border-bottom: 1px solid {p.border}; }}
QWidget[legacyRoot="true"] QWidget[sessionLogFooter="true"] {{ border: none; border-top: 1px solid {p.border}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel {{ color: {p.text_secondary}; background: transparent; border: none; font-size: 13px; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="strong"] {{ color: {p.text_primary}; font-size: 14px; font-weight: 600; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="meta"] {{ font-size: 12px; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="path"] {{ padding: 8px 16px; font-size: 12px; }}
QWidget[legacyRoot="true"] QFrame#queueLogPanel QLabel[sessionLogText="badge"],
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="badge"] {{ color: {overview_success_fg}; background: {success_bg}; border-radius: 5px; padding: 3px 8px; font-size: 12px; }}
QWidget[legacyRoot="true"] QFrame#queueLogPanel QLabel[sessionLogText="badge"][sessionLogTone="danger"],
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="badge"][sessionLogTone="danger"] {{ color: {overview_danger_fg}; background: {danger_bg}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="notice"] {{ padding: 0; background: transparent; border: none; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="notice"][sessionLogTone="info"] {{ color: {p.primary_on_selected}; background: {selected}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="notice"][sessionLogTone="warning"] {{ color: {overview_warning_fg}; background: {warning_bg}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QLabel[sessionLogText="notice"][sessionLogTone="danger"] {{ color: {overview_danger_fg}; background: {danger_bg}; }}
QWidget[legacyRoot="true"] QPushButton[sessionLogButton="link"] {{ background: transparent; color: {p.primary_on_selected}; border: none; border-radius: 8px; padding: 0 6px; font-size: 13px; font-weight: 600; }}
QWidget[legacyRoot="true"] QPushButton[sessionLogButton="file"] {{ background: {p.surface}; color: {p.primary_on_selected}; border: 1px solid {p.border_strong}; border-radius: 8px; padding: 0 12px; font-size: 13px; font-weight: 600; }}
QWidget[legacyRoot="true"] QToolButton[sessionLogLocation="true"] {{ color: {p.primary_on_selected}; background: transparent; border: none; font-size: 12px; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QTextEdit {{ color: {p.text_primary}; background: {subtle}; border: none; border-radius: 0; padding: 12px 16px; font-size: 14px; }}

QWidget[legacyRoot="true"] QFrame[sessionLogNotice="true"] {{ background: {p.surface}; border: none; border-radius: 0; border-bottom: 1px solid {p.border}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogNotice="true"][sessionLogTone="info"] {{ background: {selected}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogNotice="true"][sessionLogTone="warning"] {{ background: {warning_bg}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogNotice="true"][sessionLogTone="danger"] {{ background: {danger_bg}; }}
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QTextEdit#modernCollectorServiceOutput,
QWidget[legacyRoot="true"] QFrame[sessionLogSurface="true"] QTextEdit#queueLogOutput {{ color: {p.text_primary}; background: {subtle}; border: none; border-radius: 0; padding: 12px 16px; font-size: 14px; }}

/* overviewLocalDetails: scoped additions; original stylesheet above is unchanged. */
QWidget[overviewLocalDetails="true"] {{ background: transparent; }}
QFrame[modernCard="true"][overviewLocalDetails="true"] {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {m.RADIUS_CARD}px; }}
QWidget[overviewCompositionSurface="true"] {{ background: transparent; border: none; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewLocalText] {{ background: transparent; border: none; color: {p.text_primary}; font-size: 14px; font-weight: 400; padding: 0; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewLocalText="strong"] {{ font-weight: 600; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewLocalText="meta"] {{ color: {p.text_secondary}; font-size: 12px; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewLocalText="link"] {{ color: {p.primary_on_selected}; }}
QToolButton#overviewLocalHelp {{ background: transparent; border: 1px solid transparent; border-radius: 10px; color: {p.text_secondary}; padding: 0; font-size: 14px; }}
QToolButton#overviewLocalHelp:hover, QToolButton#overviewLocalHelp:focus {{ color: {p.primary_on_selected}; border-color: {p.primary_on_selected}; background: {selected}; }}
QFrame#overviewLocalPopup {{ background: {p.surface}; border: 1px solid {p.border_strong}; border-radius: 8px; }}
QPushButton[overviewLegendRow="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 0; min-height: 0; }}
QPushButton[overviewLegendRow="true"][overviewClickable="true"]:hover, QPushButton[overviewLegendRow="true"][overviewClickable="true"]:focus {{ background: {selected}; border-color: {p.primary_on_selected}; }}
QWidget[overviewLocalDetails="true"] QWidget[overviewLegendTotal="true"] {{ border-top: 1px solid {p.border}; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewCompositionFoot="true"] {{ border-top: 1px solid {p.border}; }}
QWidget[overviewLocalDetails="true"] QLabel[overviewExtraFlag="true"] {{ color: {overview_warning_fg}; }}
/* end overviewLocalDetails */

""".strip()


def _download_results_stylesheet(p) -> str:
    """Private download-results surfaces; no shared theme rule is replaced."""
    dark = p.surface.upper() != "#FFFFFF"
    success = "#75DBAB" if dark else p.success_fg
    warning = "#E5AD65" if dark else p.warning_fg
    danger = "#FF7182" if dark else p.danger_fg
    return f"""
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px; }}
QWidget[downloadResultsPage="true"] QFrame#downloadResultScrim {{ background: rgba(25, 40, 65, 65); border: none; border-radius: 10px; }}
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail QScrollArea,
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail QScrollArea > QWidget > QWidget {{ background: {p.surface}; border: none; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText] {{ color: {p.text_primary}; background: transparent; border: none; padding: 0; font-size: 14px; font-weight: 400; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText="title"] {{ font-size: 18px; font-weight: 700; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText="identity"] {{ font-size: 18px; font-weight: 700; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText="badge"] {{ color: {p.text_secondary}; background: {p.surface_alt}; border-radius: 6px; padding: 5px 8px; font-size: 12px; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultStatus="downloaded"] {{ color: {success}; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultStatus="error"], QWidget[downloadResultsPage="true"] QLabel[downloadResultStatus="interrupted"] {{ color: {danger}; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultStatus="private"] {{ color: {warning}; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText="meta"] {{ color: {p.text_secondary}; font-size: 12px; }}
QWidget[downloadResultsPage="true"] QLabel[downloadResultText="notice"] {{ color: {warning}; background: {p.surface_alt}; padding: 10px; border: 1px solid {p.border}; border-radius: 8px; font-size: 13px; }}
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail QToolButton {{ color: {p.text_secondary}; background: transparent; border: 1px solid {p.border}; border-radius: 6px; padding: 4px 8px; font-size: 12px; }}
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail QToolButton:hover,
QWidget[downloadResultsPage="true"] QFrame#downloadResultDetail QToolButton:focus {{ color: {p.primary_on_selected}; border-color: {p.primary_on_selected}; }}
"""


def _settings_engine_stylesheet(p) -> str:
    """Only the settings engine-fold surfaces added by this page."""
    from ..engine_style import LIGHT, DARK, maintenance_css
    dark = p.surface.upper() != "#FFFFFF"
    blue = "#78B9FF" if dark else p.primary_solid
    soft = "#173457" if dark else "#EAF2FF"
    selected = "#234D78" if dark else "#CFE2FF"
    notice_danger = "#FF9AA8" if dark else "#BE123C"
    notice_warning = "#F7C572" if dark else "#925700"
    notice_success = "#70DDB2" if dark else "#047857"
    notice_danger_bg = "#381B23" if dark else "#FFF1F3"
    notice_warning_bg = "#38290F" if dark else "#FFF7E6"
    notice_success_bg = "#11362C" if dark else "#ECFDF5"
    r = 'QWidget[legacyRoot="true"]'
    return f"""
{r} QFrame#settingsEngineFold {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
{r} QToolButton#settingsEngineFoldHeader {{ background: transparent; border: 1px solid transparent; border-radius: 11px; padding: 0; color: {p.text_primary}; }}
{r} QToolButton#settingsEngineFoldHeader:hover {{ background: {p.surface_hover}; }}
{r} QToolButton#settingsEngineFoldHeader:focus {{ border-color: {blue}; }}
{r} QWidget#settingsEngineFoldBody {{ background: transparent; border: none; }}
{r} QGroupBox[settingsEngineOriginal="true"] {{ border: none; margin: 0; padding: 0; }}
{r} QWidget[settingsEngineGlyph="icon"] {{ background: {soft}; color: {blue}; border: none; border-radius: 8px; }}
{r} QWidget[settingsEngineGlyph="chevron"] {{ color: {p.text_secondary}; background: transparent; border: none; }}
{r} QWidget[settingsEngineGlyph="boundary"] {{ color: {blue}; background: transparent; border: none; }}
{r} QLabel[settingsEngineText] {{ color: {p.text_primary}; background: transparent; border: none; padding: 0; font-size: 14px; font-weight: 400; }}
{r} QLabel[settingsEngineText="title"] {{ font-size: 18px; font-weight: 700; }}
{r} QLabel[settingsEngineText="section"] {{ font-size: 20px; font-weight: 700; }}
{r} QLabel[settingsEngineText="strong"] {{ font-size: 13px; font-weight: 600; }}
{r} QLabel[settingsEngineText="meta"] {{ color: {p.text_secondary}; font-size: 13px; }}
{r} QFrame#engineVersionCard {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
{r} QLabel[settingsEngineText="summary"] {{ background: {p.surface_alt}; color: {p.text_secondary}; border-radius: 7px; padding: 9px 12px; }}
{r} QLabel[verification] {{ background: {soft}; color: {blue}; border-radius: 10px; padding: 5px 12px; }}
{r} QLabel[verification="已核验"] {{ background: {notice_success_bg}; color: {notice_success}; }}
{r} QLabel[verification="文件有变化"] {{ background: {notice_danger_bg}; color: {notice_danger}; }}
{r} QLabel[verification="来源未知"] {{ background: {notice_warning_bg}; color: {notice_warning}; }}
{r} QLabel[settingsEngineText="hint"] {{ color: {p.text_secondary}; border: 1px solid {p.border}; border-radius: 6px; padding: 0; font-size: 13px; }}
{r} QFrame#settingsEngineBoundary {{ background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 8px; }}
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"] {{ selection-background-color: {selected}; selection-color: {p.text_primary}; }}
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"]::item:selected,
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"]::item:selected:!active {{ background: {selected}; color: {p.text_primary}; }}
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"] QHeaderView {{ background: {p.surface_alt}; }}
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"] QHeaderView::section {{ background: {p.surface_alt}; }}
{r} QTableWidget#engineRollbackTable[settingsEngineRollbackTable="true"] QTableCornerButton::section {{ background: {p.surface_alt}; border: 1px solid {p.border}; }}
{r} QFrame#settingsResultNotice {{ border: 1px solid {p.border}; border-radius: 8px; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="danger"] {{ background: {notice_danger_bg}; border-color: {notice_danger}; color: {notice_danger}; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="warning"] {{ background: {notice_warning_bg}; border-color: {notice_warning}; color: {notice_warning}; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="success"] {{ background: {notice_success_bg}; border-color: {notice_success}; color: {notice_success}; }}
{r} QFrame#settingsResultNotice QLabel[settingsNoticeText] {{ background: transparent; border: none; padding: 0; font-size: 13px; font-weight: 400; }}
{r} QFrame#settingsResultNotice QLabel[settingsNoticeText="title"] {{ font-size: 14px; font-weight: 700; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="danger"] QLabel, {r} QFrame#settingsResultNotice[settingsNoticeTone="danger"] QWidget {{ color: {notice_danger}; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="warning"] QLabel, {r} QFrame#settingsResultNotice[settingsNoticeTone="warning"] QWidget {{ color: {notice_warning}; }}
{r} QFrame#settingsResultNotice[settingsNoticeTone="success"] QLabel, {r} QFrame#settingsResultNotice[settingsNoticeTone="success"] QWidget {{ color: {notice_success}; }}
""" + maintenance_css(DARK if dark else LIGHT)
