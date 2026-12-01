"""Theme-aware, wrapped Qt search rows; matching text is escaped before markup."""

from __future__ import annotations

from dataclasses import replace
from html import escape

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPen, QTextDocument, QTextOption
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ...core.search_index import SearchMatch
from ..theme.tokens import LIGHT_THEME, ThemePalette


def search_palette_colors(palette: ThemePalette) -> ThemePalette:
    """Approved search-only colors; never change the application's theme."""
    dark = QColor(palette.surface).lightness() < 128
    return replace(
        palette, surface="#0e1f32" if dark else "#ffffff",
        surface_alt="#11263c" if dark else "#f7faff",
        surface_hover="#183b64" if dark else "#e8f2ff",
        border="#223c57" if dark else "#dce8f7",
        border_strong="#223c57" if dark else "#dce8f7",
        primary="#59a5ff" if dark else "#1978f8",
        text_primary="#dce8f8" if dark else "#263b59",
        text_secondary="#9db5d1" if dark else "#657b99",
        text_muted="#9db5d1" if dark else "#657b99",
    )


def search_presentation_px(base: float, wide: float, scale: float) -> int:
    """Interpolate v12's 1600 px metrics to the approved v13 2560 px design."""
    progress = max(0.0, min(1.0, (scale - 1.0) / 0.6))
    return max(1, round(base + (wide - base) * progress))


def highlight_html(text: str, query: str, background: str, foreground: str) -> str:
    needle = query.strip().casefold()
    if not needle:
        return escape(text)
    normalized: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(text):
        folded = char.casefold()
        normalized.append(folded)
        origins.extend([index] * len(folded))
    haystack = "".join(normalized)
    spans: list[tuple[int, int]] = []
    start = 0
    while (found := haystack.find(needle, start)) >= 0:
        left, right = origins[found], origins[found + len(needle) - 1] + 1
        if spans and left <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(right, spans[-1][1]))
        else:
            spans.append((left, right))
        start = found + len(needle)
    rendered: list[str] = []
    end = 0
    for left, right in spans:
        rendered.append(escape(text[end:left]))
        rendered.append(f'<span style="background-color:{background};color:{foreground};">'
                        + escape(text[left:right]) + "</span>")
        end = right
    rendered.append(escape(text[end:]))
    return "".join(rendered)


def result_title_metrics(kind: str, scale: float) -> tuple[int, int]:
    """Result names share one visual level, including button results."""
    _ = kind
    progress = max(0.0, min(1.0, (scale - 1.0) / .6))
    return search_presentation_px(12, 14, scale), round(600 - 100 * progress)


def group_heading_metrics(scale: float) -> tuple[int, int]:
    """Give every search group heading the level above its result names."""
    progress = max(0.0, min(1.0, (scale - 1.0) / .6))
    return search_presentation_px(11, 16, scale), round(600 + 100 * progress)


class SearchResultDelegate(QStyledItemDelegate):
    def __init__(self, view, preference) -> None:
        super().__init__(view)
        self.view = view
        self.preference = preference
        self.palette = LIGHT_THEME
        self.query = ""
        self.presentation_scale = 1.0

    def destination_label(self, match: SearchMatch) -> str:
        if match.kind == "log":
            return "统一页精确定位" if self.preference.checked else "原页面入口"
        return "原页面定位"

    def set_palette(self, palette: ThemePalette) -> None:
        self.palette = palette
        self.view.viewport().update()

    def set_presentation_scale(self, scale: float) -> None:
        self.presentation_scale = scale

    def _px(self, value: float) -> int:
        return max(1, round(value * self.presentation_scale))

    def _wide(self, base: float, wide: float) -> int:
        return search_presentation_px(base, wide, self.presentation_scale)

    def _document(self, match, option, width):
        p = search_palette_colors(self.palette)
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(option.font)
        doc.setTextWidth(max(self._px(120), width))
        wrap = doc.defaultTextOption()
        wrap.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(wrap)
        # Match the approved B-3 HTML mark colors, not warning foreground on amber.
        background, foreground = (("#9d702b", "#ffffff") if QColor(p.surface).lightness() < 128
                                  else ("#ffe99b", "#20334c"))
        title = highlight_html(match.title, self.query, background, foreground)
        subtitle = highlight_html(match.subtitle, self.query, background, foreground)
        title_size, title_weight = result_title_metrics(match.kind, self.presentation_scale)
        doc.setHtml(f'<div style="color:{p.text_primary};font-size:{title_size}px;font-weight:{title_weight};">{title}</div>'
                    f'<div style="color:{p.text_secondary};font-size:{self._wide(10, 12)}px;'
                    f'margin-top:{self._wide(3, 3)}px;">{subtitle}</div>')
        return doc

    def _widths(self, width, option, match: SearchMatch):
        font = QFont(option.font)
        font.setPixelSize(self._wide(10, 12))
        if QColor(search_palette_colors(self.palette).surface).lightness() < 128:
            font.setWeight(QFont.Weight.Medium)
        tag = (QFontMetrics(font).horizontalAdvance(self.destination_label(match))
               + self._wide(12, 16) + 2)
        return max(self._px(120), width - tag - self._wide(64, 84)), tag

    def _plain_document(self, option, index, width):
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(option.font)
        doc.setTextWidth(max(self._px(120), width - self._px(24)))
        is_header = index.data(int(Qt.ItemDataRole.UserRole) + 1) == "header"
        palette = search_palette_colors(self.palette)
        color = palette.text_muted if is_header else palette.text_secondary
        size, weight = group_heading_metrics(self.presentation_scale) if is_header else (self._wide(11, 14), 400)
        doc.setHtml(f'<div style="color:{color};font-size:{size}px;font-weight:{weight};">'
                    + escape(index.data(Qt.ItemDataRole.DisplayRole) or "") + "</div>")
        return doc

    def sizeHint(self, option, index):  # noqa: N802 - Qt API
        match = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(match, SearchMatch):
            width = max(240, self.view.viewport().width())
            doc = self._plain_document(option, index, width)
            return QSize(width, max(self._wide(30, 36), int(doc.size().height()) + self._wide(16, 14)))
        width = max(240, self.view.viewport().width())
        text_width, _ = self._widths(width, option, match)
        doc = self._document(match, option, text_width)
        minimum = self._wide(50, 48)
        document_height = doc.size().height()
        # Fit wide short rows without changing text position or v12/wrapped padding.
        if self.presentation_scale > 1.0 and document_height + self._wide(10, 8) <= minimum:
            return QSize(width, minimum)
        return QSize(width, max(minimum, int(document_height) + self._wide(20, 12)))

    def paint(self, painter, option, index):
        match = index.data(Qt.ItemDataRole.UserRole)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.icon = QIcon()  # Decoration is painted once below, at the wrapped row's top.
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not isinstance(match, SearchMatch):
            doc = self._plain_document(option, index, option.rect.width())
            painter.save()
            painter.setClipRect(option.rect)
            painter.translate(option.rect.x() + self._px(12), option.rect.y() + self._px(8))
            is_header = index.data(int(Qt.ItemDataRole.UserRole) + 1) == "header"
            if is_header:
                # Glyphs can extend left of their text origin into the row padding.
                doc.drawContents(painter)
            else:
                doc.drawContents(painter, QRectF(
                    0, 0, option.rect.width() - self._px(24), option.rect.height() - self._px(12),
                ))
            painter.restore()
            return
        painter.save()
        painter.setClipRect(option.rect)
        text_width, tag_width = self._widths(option.rect.width(), option, match)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        colors = search_palette_colors(self.palette)
        if icon is not None:
            icon_size = self._wide(27, 30)
            icon_y = option.rect.y() + (option.rect.height() - icon_size) / 2
            icon_rect = QRectF(option.rect.x() + self._wide(10, 12), icon_y,
                               icon_size, icon_size)
            painter.setPen(QPen(QColor(colors.border)))
            painter.setBrush(QColor(colors.surface_alt))
            painter.drawRoundedRect(icon_rect, self._px(6), self._px(6))
            glyph_size = self._wide(18, 20)
            icon.paint(painter, round(icon_rect.center().x() - glyph_size / 2),
                       round(icon_rect.center().y() - glyph_size / 2), glyph_size, glyph_size)
        doc = self._document(match, option, text_width)
        text_top = self._wide(10, 8)
        painter.translate(option.rect.x() + self._wide(47, 58), option.rect.y() + text_top)
        doc.drawContents(painter, QRectF(0, 0, text_width, option.rect.height() - text_top))
        painter.restore()
        painter.save()
        font = QFont(option.font)
        font.setPixelSize(self._wide(10, 12))
        # Keep the dark badge's measured and painted text width in sync.
        dark_badge = QColor(colors.surface).lightness() < 128
        if dark_badge:
            font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        tag_height = self._wide(20, 26)
        rect = QRectF(option.rect.x() + option.rect.width() - tag_width - self._wide(10, 12),
                      option.rect.y() + (option.rect.height() - tag_height) / 2,
                      tag_width, tag_height)
        # v13 dark-result-label addendum: keep the shared palette unchanged.
        painter.setPen(QPen(QColor("#547899" if dark_badge else colors.border)))
        painter.setBrush(QColor(colors.surface))
        painter.drawRoundedRect(rect, self._px(5), self._px(5))
        painter.setPen(QColor("#d9e7f8" if dark_badge else colors.text_muted))
        painter.drawText(rect.adjusted(self._wide(6, 8), 0, -self._wide(6, 8), 0), Qt.AlignmentFlag.AlignCenter,
                         self.destination_label(match))
        painter.restore()


__all__ = ["SearchResultDelegate", "highlight_html", "search_presentation_px"]
