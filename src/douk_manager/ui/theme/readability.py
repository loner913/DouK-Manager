"""High-DPI readability and feature-page presentation overrides."""

from __future__ import annotations

from PySide6.QtCore import qVersion
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QStyleFactory

from .tokens import ThemePalette, UiMetrics


class _PixelFontWindows11Style(QProxyStyle):
    """Keep Qt 6.11.2's native metrics without its invalid point-size call."""

    def __init__(self, base_style: QStyle) -> None:
        super().__init__(base_style)
        self.setObjectName("windows11")
        self._asset_font = QFont(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
        self._asset_font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)

    def pixelMetric(self, metric, option=None, widget=None) -> int:
        if metric == QStyle.PixelMetric.PM_MenuButtonIndicator and widget is not None:
            font = widget.font()
            if font.pointSize() <= 0 and font.pixelSize() > 0:
                # qwindows11style.cpp v6.11.2 passes pixel fonts' pointSize=-1
                # to setPointSize. Qt rejects it and retains the asset font.
                # Preserve that effective width, omitting only the invalid call.
                return 4 + QFontMetrics(self._asset_font).horizontalAdvance("\ue972")
        return super().pixelMetric(metric, option, widget)


def install_pixel_font_style_compatibility() -> bool:
    """Guard the confirmed Qt/style path before parentless legacy pages build."""
    app = QApplication.instance()
    if app is None or qVersion() != "6.11.2":
        return False
    style = app.style()
    if isinstance(style, _PixelFontWindows11Style) or style.objectName().lower() != "windows11":
        return False
    base_style = QStyleFactory.create("windows11")
    if base_style is None:
        return False
    app.setStyle(_PixelFontWindows11Style(base_style))
    return True


def feature_readability_stylesheet(p: ThemePalette) -> str:
    """Return presentation-only typography and layout styles for migrated pages.

    These rules deliberately target only the migrated legacy surface. They do not
    replace controls, signals, models, validators or enabled/disabled state.
    """

    warning_bg = "#FFF8E8" if p.surface == "#FFFFFF" else "#3B2B12"
    warning_border = "#F5D98A" if p.surface == "#FFFFFF" else "#76571D"
    info_bg = "#F4F8FF" if p.surface == "#FFFFFF" else p.surface_alt
    active_bg = p.primary_selection
    post_dark = p.surface != "#FFFFFF"
    post_blue = "#78B9FF" if post_dark else "#0B5FD8"
    post_blue_bg = "#173457" if post_dark else "#EAF3FF"
    post_success = "#53DEA4" if post_dark else "#0E7C4A"
    post_success_bg = "#123A30" if post_dark else "#ECFDF3"
    post_warning = "#E5AD65" if post_dark else "#8A5A00"
    post_danger = "#FF7182" if post_dark else "#B3261E"
    post_danger_bg = "#341B25" if post_dark else "#FFF1F2"

    return f"""
QFrame#modernReflowWarning {{
    background: {warning_bg}; border: 1px solid {warning_border}; border-radius: 8px;
}}
QFrame#modernReflowWarning QLabel {{ color: {p.text_primary}; background: transparent; border: none; font-size: 14px; }}
QFrame#modernReflowWarning QPushButton {{
    background: {p.surface}; color: {p.text_primary}; border: 1px solid {p.border_strong};
    border-radius: 8px; min-height: 38px; padding: 0 14px; font-size: 14px;
}}
QFrame#modernReflowWarning QPushButton:focus {{ border: 2px solid {p.primary}; }}
QPlainTextEdit#modernReflowReason {{
    background: {p.surface}; color: {p.text_primary}; border: 1px solid {p.border};
    border-radius: 8px; padding: 8px; font-size: 14px;
}}
QLabel#modernPageSubtitle {{
    color: {p.text_secondary};
    font-size: {UiMetrics.FONT_SECONDARY}px;
    font-weight: 500;
}}

/* The page canvas is already the Fluent background.  Avoid the previous giant
   white panel around every feature page; individual section cards provide the
   hierarchy instead. */
QFrame[modernFeatureSurface="true"] {{
    background: transparent;
    border: none;
}}

QWidget[legacyRoot="true"] {{
    font-size: {UiMetrics.FONT_BODY}px;
}}
QWidget[legacyRoot="true"] QLabel {{
    color: {p.text_secondary};
    font-size: {UiMetrics.FONT_BODY}px;
    font-weight: 500;
}}
QWidget[legacyRoot="true"] QGroupBox[legacyCard="true"] {{
    font-size: {UiMetrics.FONT_BODY}px;
    font-weight: 700;
}}

/* Section cards are now the primary visual containers. */
QWidget[legacyRoot="true"] QFrame[legacySectionCard="true"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 12px;
}}
QWidget[legacyRoot="true"] QFrame[legacyCompactCard="true"] {{
    min-height: 0px;
}}
QWidget[legacyRoot="true"] QLabel[legacySectionTitle="true"] {{
    color: {p.text_primary};
    font-size: {UiMetrics.FONT_SECTION_TITLE}px;
    font-weight: 700;
}}
QWidget[legacyRoot="true"] QLabel[legacySectionNote="true"] {{
    color: {p.text_secondary};
    font-size: {UiMetrics.FONT_CAPTION}px;
    font-weight: 500;
}}
QWidget[legacyRoot="true"] QLabel[legacyBanner="true"] {{
    padding: 10px 13px;
    color: {p.text_secondary};
    background: {info_bg};
    border: 1px solid {p.border};
    border-radius: 9px;
    font-size: {UiMetrics.FONT_CAPTION}px;
    font-weight: 500;
}}
QWidget[legacyRoot="true"] QLabel[legacyBanner="true"][legacyBannerKind="warning"] {{
    color: {p.text_primary};
    background: {warning_bg};
    border-color: {warning_border};
}}
QWidget[legacyRoot="true"] QLabel[legacyPathSummary="true"] {{
    padding: 10px 12px;
    color: {p.text_secondary};
    background: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 8px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: {UiMetrics.FONT_CAPTION}px;
}}
QWidget[legacyRoot="true"] QWidget[legacyLayoutHolder="true"] {{
    background: transparent;
}}
QWidget[legacyRoot="true"] QTextEdit[legacyOutput="true"] {{
    background: {p.surface_alt};
}}

/* Legacy group boxes used to be page-sized panels.  Inside a modern section card
   they become flat sub-groups, eliminating the boxes-inside-boxes look. */
QWidget[legacyRoot="true"][legacyReflowed="true"] QGroupBox[legacyCard="true"] {{
    margin-top: 14px;
    padding: 16px 0 0 0;
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"][queueActionActive="true"],
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"][queueActionActive="true"]:disabled {{
    background: {active_bg};
    border-color: {active_bg};
    color: white;
}}
QWidget[legacyRoot="true"][legacyReflowed="true"] QGroupBox[compactSettingsGroup="true"] {{
    margin-top: 0px;
    padding-top: 0px;
}}
QWidget[legacyRoot="true"][legacyReflowed="true"] QGroupBox[legacyCard="true"]::title {{
    subcontrol-origin: margin;
    left: 0px;
    padding: 0 4px 0 0;
    color: {p.text_primary};
    background: transparent;
    font-size: {UiMetrics.FONT_BODY}px;
    font-weight: 700;
}}

QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDoubleSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QTextEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QPlainTextEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QTableView[legacyModernized="true"],
QWidget[legacyRoot="true"] QTableWidget[legacyModernized="true"],
QWidget[legacyRoot="true"] QListView[legacyModernized="true"],
QWidget[legacyRoot="true"] QListWidget[legacyModernized="true"],
QWidget[legacyRoot="true"] QTreeView[legacyModernized="true"] {{
    font-size: {UiMetrics.FONT_BODY}px;
}}

QWidget[legacyRoot="true"] QHeaderView::section {{
    color: {p.text_secondary};
    font-size: {UiMetrics.FONT_CAPTION}px;
    font-weight: 600;
}}

QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"] {{
    font-size: {UiMetrics.FONT_BODY}px;
    font-weight: 600;
}}
QWidget[legacyRoot="true"] QCheckBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QRadioButton[legacyModernized="true"] {{
    color: {p.text_primary};
    font-size: {UiMetrics.FONT_BODY}px;
    font-weight: 500;
}}

/* Read-only protection disables many valid actions. Disabled must still be
   legible; use secondary text instead of a nearly invisible placeholder tone. */
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"]:disabled {{
    color: {p.text_secondary};
}}
QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"]:disabled,
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"]:disabled,
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"]:disabled,
QWidget[legacyRoot="true"] QDoubleSpinBox[legacyModernized="true"]:disabled,
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"]:disabled,
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"]:disabled {{
    color: {p.text_secondary};
}}
/* Consistent desktop typography across the shell and migrated controls. */
QPushButton#modernPageHelp {{
    color: {p.primary_fg}; background: transparent;
    border: 1px solid {p.border}; border-radius: 8px;
    padding: 6px 12px; font-size: {UiMetrics.FONT_BODY}px;
}}
QPushButton#modernPageHelp:checked {{ background: {p.surface_alt}; }}
QLabel#modernMetricNote, QLabel#modernSectionNote,
QLabel#modernDetailLabel {{ font-size: {UiMetrics.FONT_CAPTION}px; }}
QLabel#modernWorkspaceLabel, QLabel#modernPageSubtitle {{ font-size: {UiMetrics.FONT_SECONDARY}px; }}
QLabel#modernMetricTitle, QLabel#modernDetailValue,
QLineEdit#modernGlobalSearch {{ font-size: {UiMetrics.FONT_BODY}px; }}
QLabel#modernSectionTitle {{ font-size: {UiMetrics.FONT_SECTION_TITLE}px; }}
QLabel#modernMetricValue {{ font-size: {UiMetrics.FONT_METRIC_VALUE}px; }}
QPushButton[navigationItem="true"] {{ font-size: {UiMetrics.FONT_BODY}px; min-height: {UiMetrics.NAV_ITEM_HEIGHT}px; }}
QWidget[legacyRoot="true"] QLabel,
QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDoubleSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QDateTimeEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QTextEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QPlainTextEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QAbstractItemView,
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"],
QWidget[legacyRoot="true"] QCheckBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QRadioButton[legacyModernized="true"] {{ font-size: 14px; }}
QWidget[legacyRoot="true"] QLabel[legacySectionTitle="true"] {{ font-size: {UiMetrics.FONT_SECTION_TITLE}px; }}
QWidget[legacyRoot="true"] QLabel[legacySectionNote="true"],
QWidget[legacyRoot="true"] QLabel[legacyBanner="true"],
QWidget[legacyRoot="true"] QLabel[legacyPathSummary="true"],
QWidget[legacyRoot="true"] QHeaderView::section {{ font-size: {UiMetrics.FONT_CAPTION}px; }}
QWidget[legacyRoot="true"] QLineEdit[legacyModernized="true"],
QWidget[legacyRoot="true"] QComboBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QSpinBox[legacyModernized="true"],
QWidget[legacyRoot="true"] QPushButton[legacyModernized="true"] {{ min-height: 40px; }}

/* Screenshot/index-only presentation. Existing shared rules above are retained. */
QWidget[postPage="true"] QFrame[postCard="true"],
QWidget[postPage="true"] QFrame[postPanel="paths"] {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
}}
QWidget[postPage="true"] QWidget[postPanel="header"] {{
    background: transparent; border: none; border-bottom: 1px solid {p.border};
}}
QWidget[postPage="true"] QLabel {{ color: {p.text_primary}; background: transparent; border: none; font-size: 14px; }}
QWidget[postPage="true"] QLabel[postText="heading"] {{ font-size: 18px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="strong"] {{ font-size: 14px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="secondary"] {{ color: {p.text_secondary}; font-size: 13px; }}
QWidget[postPage="true"] QLabel[postText="caption"] {{ color: {p.text_secondary}; font-size: 12px; }}
QWidget[postPage="true"] QLabel[postText="path"] {{ font-size: 14px; font-weight: 400; }}
QWidget[postPage="true"] QLabel[postText="sectionNumber"] {{
    background: {post_blue_bg}; color: {post_blue}; border-radius: 5px; font-size: 13px; font-weight: 700;
}}
QWidget[postPage="true"] QLabel[postText="noticeTitle"] {{ font-size: 16px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="number"] {{ font-size: 26px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="unknown"] {{ font-size: 18px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="metric"] {{ font-size: 24px; font-weight: 600; }}
QWidget[postPage="true"] QLabel[postText="badge"] {{
    font-size: 12px; font-weight: 600; padding: 3px 9px; border-radius: 5px;
    background: {p.surface_alt}; color: {p.text_secondary};
}}
QWidget[postPage="true"] QLabel[postText="badge"][postTone="info"] {{ color: {post_blue}; background: {post_blue_bg}; }}
QWidget[postPage="true"] QLabel[postText="badge"][postTone="success"] {{ color: {post_success}; background: {post_success_bg}; }}
QWidget[postPage="true"] QLabel[postText="badge"][postTone="warning"] {{ color: {post_warning}; background: {warning_bg}; }}
QWidget[postPage="true"] QLabel[postText="badge"][postTone="danger"] {{ color: {post_danger}; background: {post_danger_bg}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"] {{
    background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 8px;
}}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="info"] {{ background: {post_blue_bg}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="info"] QLabel {{ color: {post_blue}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="success"] {{ background: {post_success_bg}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="success"] QLabel {{ color: {post_success}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="warning"] {{ background: {warning_bg}; border-color: {post_warning}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="warning"] QLabel {{ color: {post_warning}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="danger"] {{ background: {post_danger_bg}; border-color: {post_danger}; }}
QWidget[postPage="true"] QFrame[postPanel="notice"][postTone="danger"] QLabel {{ color: {post_danger}; }}
QWidget[postPage="true"] QLabel[postText="boundary"] {{
    background: {post_blue_bg}; color: {post_blue}; border: none; border-radius: 8px;
    padding: 12px 14px; font-size: 13px;
}}
QWidget[postPage="true"] QFrame[postPanel="tile"],
QWidget[postPage="true"] QFrame[postPanel="metric"] {{ background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 8px; }}
QWidget[postPage="true"] QFrame[postPanel="tile"][postTone="warning"],
QWidget[postPage="true"] QFrame[postPanel="metric"][postTone="warning"] {{ background: {warning_bg}; border-color: {post_warning}; }}
QWidget[postPage="true"] QTableWidget[postTable="true"] {{
    background: {p.surface}; color: {p.text_primary}; gridline-color: {p.border}; border: none; border-radius: 0px; font-size: 14px;
}}
QWidget[postPage="true"] QTableWidget[postTable="true"]::item {{ padding: 8px 14px; }}
QWidget[postPage="true"] QFrame[postPanel="pathSeparator"] {{ background: {p.border}; border: none; }}
QWidget[postPage="true"] QTableWidget[postTable="true"] QHeaderView {{ background: {p.surface_alt}; }}
QWidget[postPage="true"] QTableWidget[postTable="true"] QHeaderView::section {{
    background: {p.surface_alt}; color: {p.text_secondary}; border: none; border-bottom: 1px solid {p.border};
    padding: 10px 14px; font-size: 12px; font-weight: 600;
}}
QWidget[postPage="true"] QTextEdit[postOutput="true"] {{
    background: {p.surface_alt}; color: {p.text_primary}; border: 1px solid {p.border}; border-radius: 8px;
    padding: 12px 14px; font-size: 14px;
}}
QWidget[postPage="true"] QToolButton[postFold="true"] {{
    color: {p.text_secondary}; background: transparent; border: none; padding: 7px 0px; font-size: 13px; font-weight: 600;
}}
QWidget[postPage="true"] QPushButton[legacyRole="primary"] {{ color: #FFFFFF; background: {p.primary_solid}; border: 1px solid {p.primary_solid}; }}
QWidget[postPage="true"] QPushButton[legacyRole="danger"] {{ color: {post_danger}; background: {post_danger_bg}; border: 1px solid {post_danger}; }}
QWidget[postPage="true"] QPushButton[legacyRole="tertiary"] {{ color: {post_blue}; background: transparent; border-color: transparent; }}
""".strip()


__all__ = ["feature_readability_stylesheet", "install_pixel_font_style_compatibility"]
