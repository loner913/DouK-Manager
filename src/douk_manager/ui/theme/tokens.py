"""Central design tokens for the modern DouK Manager interface."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ThemePalette:
    app_background: str
    surface: str
    surface_alt: str
    surface_hover: str
    border: str
    border_strong: str
    primary: str
    primary_hover: str
    primary_fg: str
    primary_solid: str
    primary_solid_hover: str
    border_icon: str
    border_icon_hover: str
    success: str
    info: str
    warning: str
    danger: str
    success_fg: str
    info_fg: str
    warning_fg: str
    danger_fg: str
    text_primary: str
    text_secondary: str
    text_muted: str


    @property
    def primary_selection(self) -> str:
        """Blue backgrounds that retain readable white selection text."""
        return self.primary_solid

    @property
    def primary_on_selected(self) -> str:
        """Interactive text on selected surfaces, independent of graph colour."""
        return self.primary_fg if self.surface.upper() == "#FFFFFF" else "#78B9FF"


class UiMetrics:
    """Shared sizing constants tuned against real Windows rendering."""

    SIDEBAR_WIDTH = 232
    SIDEBAR_COLLAPSED_WIDTH = 72
    HEADER_HEIGHT = 64
    PAGE_HEADER_HEIGHT = 72
    CONTENT_GUTTER = 24

    PAGE_MARGIN = 24
    SPACE_XS = 4
    SPACE_S = 8
    SPACE_M = 12
    SPACE_L = 16
    SPACE_XL = 24
    SPACE_XXL = 32

    RADIUS_SMALL = 6
    RADIUS_CONTROL = 8
    RADIUS_CARD = 12

    CONTROL_HEIGHT = 40
    PRIMARY_CONTROL_HEIGHT = 42
    DENSITY_COMFORTABLE_HEIGHT = 40
    DENSITY_DENSE_HEIGHT = 32
    NAV_ITEM_HEIGHT = 50
    NAV_SECTION_PADDING_TOP = 18
    NAV_SECTION_PADDING_BOTTOM = 10
    NAV_ICON_SIZE = 18
    HEADER_SEARCH_MIN_WIDTH = 250
    HEADER_SEARCH_MAX_WIDTH = 720
    STATUS_MENU_WIDTH = 430

    FONT_PAGE_TITLE = 24
    FONT_SECTION_TITLE = 18
    FONT_METRIC_VALUE = 30
    FONT_BODY = 14
    FONT_SECONDARY = 13
    FONT_CAPTION = 12


LIGHT_THEME = ThemePalette(
    app_background="#F5F8FC",
    surface="#FFFFFF",
    surface_alt="#F8FAFD",
    surface_hover="#F2F6FC",
    border="#E3EAF3",
    border_strong="#CFDAE8",
    primary="#1677FF",
    primary_hover="#0E68E8",
    primary_fg="#0B5FD8",
    primary_solid="#0B5FD8",
    primary_solid_hover="#0A56C5",
    border_icon="#8592A6",
    border_icon_hover="#7A8A9F",
    success="#128A57",
    info="#1288BB",
    warning="#C97B06",
    danger="#D23A4C",
    success_fg="#0E7C4A",
    info_fg="#125A96",
    warning_fg="#8A5A00",
    danger_fg="#B3261E",
    text_primary="#334155",
    text_secondary="#475569",
    text_muted="#5F6B7C",
)

DARK_THEME = ThemePalette(
    app_background="#081321",
    surface="#0E1B2B",
    surface_alt="#122235",
    surface_hover="#172A40",
    border="#22344B",
    border_strong="#31465F",
    primary="#3287FF",
    primary_hover="#4A96FF",
    primary_fg="#3287FF",
    primary_solid="#246BDB",
    primary_solid_hover="#266FDF",
    border_icon="#547899",
    border_icon_hover="#547899",
    success="#128A57",
    info="#1288BB",
    warning="#C97B06",
    danger="#D23A4C",
    success_fg="#0E7C4A",
    info_fg="#125A96",
    warning_fg="#8A5A00",
    danger_fg="#B3261E",
    text_primary="#D7E1EC",
    text_secondary="#B3C1D1",
    text_muted="#8297AD",
)


class PageColors:
    """Semantic names for existing page-local values; no palette changes."""
    LIGHT_SURFACE = '#FFFFFF'
    AUDIT_WARNING_TEXT = '#92400e'
    AUDIT_WARNING_BACKGROUND = '#fffbeb'
    AUDIT_WARNING_BORDER = '#fde68a'
    AUDIT_WARNING_ACCENT = '#b45309'
    SUCCESS_DARK_TEXT = '#75DBAB'
    SUCCESS_TEXT = '#0E7C4A'
    WARNING_DARK_TEXT = '#E5AD65'
    WARNING_TEXT = '#8A5A00'
    WARNING_BACKGROUND_DARK = '#3B2B12'
    WARNING_BACKGROUND_LIGHT = '#FFF8E8'
    INFORMATION_BACKGROUND_LIGHT = '#EAF3FF'
    INFORMATION_BACKGROUND_DARK = '#173457'
    SUCCESS_BACKGROUND_LIGHT = '#ECFDF5'
    SUCCESS_BACKGROUND_DARK = '#103529'
    RESULT_SELECTION_BACKGROUND_DARK = '#234D78'
    RESULT_SELECTION_BACKGROUND_LIGHT = '#CFE2FF'
    TEXT_DARK = '#D7E1EC'
    TEXT_LIGHT = '#334155'
    LINK_DARK = '#78B9FF'
    LINK_LIGHT = '#0B5FD8'
    RESULT_SELECTION_SEPARATOR_DARK = '#7195B9'
    RESULT_SELECTION_SEPARATOR_LIGHT = '#89A9CD'
    COMPLETED_WARNING_TEXT_LIGHT = '#946200'
    COMPLETED_ACTION_ICON = '#1875F7'
    DIAGNOSTIC_ICON = '#65758D'
