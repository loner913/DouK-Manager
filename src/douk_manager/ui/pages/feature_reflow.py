"""Presentation-only reflow profiles for the V0.1.6 feature pages.

The functions in this module deliberately move existing ``QLayoutItem`` objects
instead of recreating controls.  Every button, editor, model-backed view and signal
connection therefore remains the original V0.1.6 instance; only its visual grouping
changes for the V0.1.7 Fluent shell.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from .account_audit_page import reflow_audit_page
from .collector_page import reflow_collector_page
from .download_results_page import reflow_download_results
from .settings_engine_page import add_engine_maintenance_folds, mount_settings_notice


class FeatureReflowError(RuntimeError):
    """Raised when a known V0.1.6 page no longer has the expected top-level shape."""


_LOGGER = logging.getLogger(__name__)


def _content_widget(page: QWidget) -> QWidget:
    if isinstance(page, QScrollArea) and page.widget() is not None:
        return page.widget()
    return page


def _root_layout(page: QWidget) -> QLayout:
    content = _content_widget(page)
    layout = content.layout()
    if layout is None:
        raise FeatureReflowError("feature page has no root layout")
    return layout


def _take_all(layout: QLayout) -> list[QLayoutItem]:
    items: list[QLayoutItem] = []
    while layout.count():
        item = layout.takeAt(0)
        if item is not None:
            items.append(item)
    return items


def _restore(layout: QLayout, items: Iterable[QLayoutItem]) -> None:
    for item in items:
        _add_item(layout, item)


def _add_item(layout: QLayout, item: QLayoutItem, stretch: int = 0) -> None:
    widget = item.widget()
    child_layout = item.layout()
    spacer = item.spacerItem()
    if widget is not None:
        if isinstance(layout, (QVBoxLayout, QHBoxLayout)):
            layout.addWidget(widget, stretch)
        else:
            layout.addWidget(widget)
        return
    if child_layout is not None:
        if isinstance(layout, (QVBoxLayout, QHBoxLayout)):
            layout.addLayout(child_layout, stretch)
        else:
            layout.addItem(item)
        return
    if spacer is not None:
        layout.addItem(spacer)


def _item_widget(item: QLayoutItem) -> QWidget | None:
    return item.widget()


def _mark_banner(item: QLayoutItem, kind: str = "info") -> None:
    widget = item.widget()
    if isinstance(widget, QLabel):
        widget.setProperty("legacyBanner", True)
        widget.setProperty("legacyBannerKind", kind)
        widget.setWordWrap(True)
        widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)


def _prepare_output(
    item: QLayoutItem,
    *,
    placeholder: str,
    minimum_height: int = 220,
) -> None:
    widget = item.widget()
    if isinstance(widget, QTextEdit):
        widget.setProperty("legacyOutput", True)
        widget.setPlaceholderText(placeholder)
        widget.setMinimumHeight(minimum_height)
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)


def _prepare_table(item: QLayoutItem, *, minimum_height: int = 360) -> None:
    widget = item.widget()
    if isinstance(widget, (QTableView, QTableWidget)):
        widget.setProperty("legacyDataView", True)
        widget.setMinimumHeight(minimum_height)
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)


def _card(
    parent: QWidget,
    title: str,
    items: Iterable[QLayoutItem],
    *,
    note: str = "",
    match_row_height: bool = False,
    compact: bool = False,
) -> QFrame:
    frame = QFrame(parent)
    frame.setProperty("legacySectionCard", True)
    if match_row_height:
        frame.setProperty("legacyMatchRowHeight", True)
        frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 12 if compact else 16, 18, 12 if compact else 18)
    layout.setSpacing(8 if compact else 12)

    if title:
        title_label = QLabel(title, frame)
        title_label.setProperty("legacySectionTitle", True)
        layout.addWidget(title_label)
    if note:
        note_label = QLabel(note, frame)
        note_label.setProperty("legacySectionNote", True)
        note_label.setWordWrap(True)
        layout.addWidget(note_label)

    for item in items:
        _add_item(layout, item, 1 if item.widget() and _is_expanding_widget(item.widget()) else 0)
    return frame


def _is_expanding_widget(widget: QWidget) -> bool:
    return isinstance(widget, (QTextEdit, QTableView, QTableWidget))


def _configure_root(layout: QLayout) -> None:
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(14)
    # Compact rows must start below the heading, even in a maximized window.
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)


def _require(items: list[QLayoutItem], minimum: int, title: str) -> None:
    if len(items) < minimum:
        raise FeatureReflowError(
            f"{title} top-level layout changed: expected >= {minimum}, got {len(items)}"
        )


def _reflow_task(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 5, "账号任务")
    intro, form, actions, master, output, *tail = items
    output.widget().setProperty("legacyFillAvailable", True)
    root.setAlignment(Qt.AlignmentFlag(0))
    _mark_banner(intro)
    _prepare_output(output, placeholder="任务预览、创建结果和运行信息会显示在这里。", minimum_height=420)

    content = _content_widget(page)
    _add_item(root, intro)
    root.addWidget(_card(content, "任务配置", (form,), compact=True))
    root.addWidget(
        _card(
            content,
            "任务操作",
            (actions,),
            compact=True,
        )
    )
    root.addWidget(_card(content, "主档 earliest", (master,), compact=True))
    output_card = _card(content, "预览与执行结果", (output,), compact=True)
    # Retain this page's declared output floor when shared polish resets the editor minimum.
    output_card.setMinimumHeight(output_card.minimumSizeHint().height())
    root.addWidget(output_card, 1)
    _restore(root, tail)


def _reflow_audit(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 11, "账号审计")
    reflow_audit_page(page, root, items)


def _reflow_batch(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 4, "批次生成")
    intro, form, actions, output, *tail = items
    output.widget().setProperty("legacyFillAvailable", True)
    root.setAlignment(Qt.AlignmentFlag(0))
    _mark_banner(intro)
    _prepare_output(output, placeholder="批次生成结果与任务文件列表会显示在这里。", minimum_height=420)
    content = _content_widget(page)
    _add_item(root, intro)
    root.addWidget(_card(content, "批次参数", (form, actions)))
    root.addWidget(_card(content, "生成结果", (output,)), 1)
    _restore(root, tail)


def _reflow_queue(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 5, "下载队列")
    if hasattr(page, "_queue_owner"):
        from .queue_page import arrange_queue_page

        _mark_banner(items[0])
        _add_item(root, items[0])
        arrange_queue_page(page, root, items)
        return
    intro, task_area, options, actions, output, *tail = items
    _mark_banner(intro)
    _prepare_output(output, placeholder="队列运行、下载结果汇总和后续动作信息会显示在这里。", minimum_height=220)
    content = _content_widget(page)
    _add_item(root, intro)

    columns = QHBoxLayout()
    columns.setSpacing(14)
    columns.addWidget(
        _card(content, "任务模板与顺序", (task_area,), match_row_height=True),
        7,
    )
    columns.addWidget(
        _card(content, "本次运行策略", (options,)),
        4,
    )
    root.addLayout(columns, 1)
    root.addWidget(_card(content, "快捷操作", (actions,)))
    root.addWidget(_card(content, "队列运行日志", (output,)))
    _restore(root, tail)


def _reflow_collector(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 4, "账号采集")
    reflow_collector_page(page, root, items)


def _reflow_watchlist(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 6, "观察名单")
    from .watchlist_page import reflow_watchlist_page

    root.setAlignment(Qt.AlignmentFlag(0))
    reflow_watchlist_page(page, root, items)


def _reflow_post(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 3, "截图与索引")
    if hasattr(page, "_post_owner"):
        from .post_page import reflow_post_page
        reflow_post_page(page, root, items)
        return
    paths, actions, output, *tail = items
    output.widget().setProperty("legacyFillAvailable", True)
    root.setAlignment(Qt.AlignmentFlag(0))
    _prepare_output(output, placeholder="截图归档、索引刷新与清理结果会显示在这里。", minimum_height=440)
    content = _content_widget(page)
    root.addWidget(_card(content, "路径与维护操作", (paths, actions)))
    root.addWidget(_card(content, "维护结果", (output,)), 1)
    _restore(root, tail)


def _reflow_results(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 5, "下载结果")
    reflow_download_results(page, root, items)


def _reflow_settings(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 10, "设置")
    warning, paths, startup, defaults, note, save_paths, save_all, update, rollback, output, *tail = items
    _mark_banner(warning, "warning")
    _mark_banner(note)
    _prepare_output(output, placeholder="保存、更新、回退和安全验证结果会显示在这里。", minimum_height=180)
    content = _content_widget(page)
    _add_item(root, warning)

    # Equal-width grid cells align both card edges; surplus height stays below
    # each form rather than being distributed between its heading and fields.
    columns = QGridLayout()
    columns.setSpacing(18)
    columns.setColumnStretch(0, 1)
    columns.setColumnStretch(1, 1)
    for item in (paths, startup, defaults, update, rollback):
        item.widget().setTitle("")
        item.widget().setProperty("compactSettingsGroup", True)
        item.widget().layout().setAlignment(Qt.AlignmentFlag.AlignTop)
    for row, column, title, contents in (
        (0, 0, "正式路径", (paths,)),
        (0, 1, "任务默认值", (defaults, note)),
        (1, 0, "观察数据恢复", (startup,)),
    ):
        card = _card(content, title, contents, match_row_height=True, compact=True)
        card.layout().setAlignment(Qt.AlignmentFlag.AlignTop)
        for item in contents:
            widget = item.widget()
            if widget is not None:
                widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        columns.addWidget(card, row, column)
    root.addLayout(columns)

    # Keep the action layout on a real, parented holder. QLayout.addItem() does
    # not reparent a QWidgetItem's widget, so explicitly move these original
    # buttons before adding their existing layout items to the holder.
    action_holder = QWidget(content)
    action_holder.setProperty("legacyLayoutHolder", True)
    action_layout = QHBoxLayout(action_holder)
    action_layout.setContentsMargins(0, 0, 0, 0)
    for action_item in (save_paths, save_all):
        action_widget = action_item.widget()
        if action_widget is None:
            raise FeatureReflowError("设置保存操作缺少按钮控件")
        action_widget.setParent(action_holder)
        action_layout.addItem(action_item)
    action_card = _card(
        content,
        "保存与重新验证",
        (),
        note="保存后重新检查路径与运行环境。",
        compact=True,
    )
    # Keep the description and actions on one compact row.
    description = QWidget(action_card)
    description.setProperty("legacyLayoutHolder", True)
    description_layout = QVBoxLayout(description)
    description_layout.setContentsMargins(0, 0, 0, 0)
    old_layout = action_card.layout()
    while old_layout.count():
        item = old_layout.takeAt(0)
        if item.widget() is not None:
            item.widget().setParent(description)
        description_layout.addItem(item)
    old_layout.addWidget(description, 1)
    old_layout.setDirection(QBoxLayout.Direction.LeftToRight)
    old_layout.addWidget(action_holder)
    root.addWidget(action_card)

    add_engine_maintenance_folds(content, root, update, rollback)
    result_card = _card(content, "操作结果", (output,), compact=True)
    mount_settings_notice(result_card, output.widget())
    root.addWidget(result_card)
    _restore(root, tail)


def _layout_item(layout: QLayout) -> QLayoutItem:
    """Wrap a layout in a temporary item accepted by the common card helper."""

    holder = QWidget()
    holder.setProperty("legacyLayoutHolder", True)
    holder.setLayout(layout)
    # QWidgetItem is created by QLayout when adding the holder.  Returning a tiny
    # ad-hoc layout item is unnecessary; use a one-widget layout and take it back.
    container = QVBoxLayout()
    container.setContentsMargins(0, 0, 0, 0)
    container.addWidget(holder)
    item = container.takeAt(0)
    if item is None:  # pragma: no cover - Qt guarantees the item above.
        raise FeatureReflowError("failed to wrap layout")
    return item


def _flatten_dashboard_group(group: QWidget, *, keep_heading: bool) -> None:
    if not isinstance(group, QGroupBox):
        return
    title = group.title()
    group.setTitle("")
    group.setProperty("compactSettingsGroup", True)
    inner = group.layout()
    inner.setContentsMargins(0, 0, 0, 0)
    inner.setSpacing(8)
    inner.setAlignment(Qt.AlignmentFlag.AlignTop)
    if keep_heading and title:
        heading = QLabel(title, group)
        heading.setObjectName("dashboardDetailHeading")
        inner.insertWidget(0, heading)


def _reflow_dashboard(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    _require(items, 7, "结果看板")
    controls, message, current, metrics, details, accounts, log_stats, *tail = items
    content = _content_widget(page)
    for index in range(details.layout().count()):
        _flatten_dashboard_group(details.layout().itemAt(index).widget(), keep_heading=True)
    _flatten_dashboard_group(accounts.widget(), keep_heading=False)
    _flatten_dashboard_group(log_stats.widget(), keep_heading=False)
    root.addWidget(_card(content, "任务与日志来源", (controls, message, current), compact=True))
    root.addWidget(_card(content, "任务概览", (metrics,), compact=True))
    root.addWidget(_card(content, "状态与完整性", (details,), compact=True))
    root.addWidget(_card(content, "账号关注与定位", (accounts,), compact=True))
    root.addWidget(_card(content, "运行日志统计", (log_stats,), compact=True))
    _restore(root, tail)
    root.addStretch(1)


def _generic_reflow(page: QWidget, root: QLayout, items: list[QLayoutItem]) -> None:
    content = _content_widget(page)
    for index, item in enumerate(items, start=1):
        widget = _item_widget(item)
        if isinstance(widget, QLabel) and index == 1:
            _mark_banner(item)
            _add_item(root, item)
            continue
        root.addWidget(_card(content, "" if len(items) == 1 else f"功能区 {index}", (item,)))


_REFLOWERS = {
    "account-task": _reflow_task,
    "account-audit": _reflow_audit,
    "batch-generation": _reflow_batch,
    "download-queue": _reflow_queue,
    "account-collector": _reflow_collector,
    "watchlist": _reflow_watchlist,
    "screenshot-index": _reflow_post,
    "download-results": _reflow_results,
    "result-dashboard": _reflow_dashboard,
    "settings": _reflow_settings,
}


def reflow_feature_page(page: QWidget, slug: str) -> str:
    """Apply one visual profile and return the profile name.

    Only top-level layout ownership changes.  The original controls themselves are
    reused, so V0.1.6 state, models, signal/slot connections and controller gates
    remain intact.
    """

    root = _root_layout(page)
    items = _take_all(root)
    _configure_root(root)
    if not items:
        return "empty"

    reflower = _REFLOWERS.get(slug)
    profile_name = slug
    if reflower is None:
        _LOGGER.warning(
            "No dedicated feature reflow profile for page slug %r; using generic reflow",
            slug,
        )
        reflower = _generic_reflow
        profile_name = "generic"
    try:
        reflower(page, root, items)
    except Exception:
        # A future V0.1.6 layout change must not make a feature page disappear.
        while root.count():
            root.takeAt(0)
        _restore(root, items)
        raise
    return profile_name


__all__ = ["FeatureReflowError", "reflow_feature_page"]
