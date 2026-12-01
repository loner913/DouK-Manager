from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QMargins, QSettings, QRect, QSize


UI_STATE_VERSION = 1
UI_STATE_PATH_ENV = "DOUK_MANAGER_UI_STATE_PATH"
DEFAULT_WINDOW_SIZE = QSize(1260, 820)
DEFAULT_WINDOW_FRACTION = 0.9
DEFAULT_MINIMUM_SIZE = QSize(1080, 700)
WINDOW_SCREEN_MARGIN = 16
SEARCH_LOG_DESTINATION_KEY = "ui/search/unified_log_destination"
SEARCH_LOG_RESTORE_WARNING = "上次选择无法恢复，已按首次使用的默认方式勾选。"
ENGINE_UPDATE_DETAILS_KEY = "ui/confirmations/engine_update/details_expanded"
ENGINE_UPDATE_DETAILS_RESTORE_WARNING = "上次详情状态无法恢复，已默认收起。"
REDUCED_MOTION_KEY = "ui/accessibility/reduce_motion"
REDUCED_MOTION_RESTORE_WARNING = "上次动效偏好无法恢复，已使用默认设置。"
QUEUE_RESULT_VIEW_KEY = "ui/queue/keep_console_after_download"
QUEUE_RESULT_VIEW_RESTORE_WARNING = "上次结果查看选择无法恢复，已默认勾选保留黑框。"


@dataclass(frozen=True)
class QueueResultViewLoad:
    checked: bool = True
    warning: str = ""


@dataclass(frozen=True)
class ReducedMotionLoad:
    enabled: bool = False
    warning: str = ""


@dataclass(frozen=True)
class EngineUpdateDetailsLoad:
    expanded: bool = False
    warning: str = ""


@dataclass(frozen=True)
class SearchLogPreferenceLoad:
    checked: bool = True
    warning: str = ""


@dataclass(frozen=True)
class WindowGeometryState:
    normal_geometry: QRect
    maximized: bool = False


@dataclass(frozen=True)
class SafeWindowPlacement:
    geometry: QRect
    minimum_size: QSize
    maximized: bool


class WindowStateStore:
    """Versioned UI-only state, separate from all downloader configuration."""

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings
        self._settings.setAtomicSyncRequired(True)

    @classmethod
    def default(cls) -> "WindowStateStore":
        override = os.environ.get(UI_STATE_PATH_ENV)
        if override:
            path = Path(override).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            return cls(QSettings(os.fspath(path), QSettings.Format.IniFormat))

        isolated_home = os.environ.get("DOUK_MANAGER_HOME")
        if isolated_home:
            path = Path(isolated_home).expanduser() / "Data" / "UI" / "window_state.ini"
            path.parent.mkdir(parents=True, exist_ok=True)
            return cls(QSettings(os.fspath(path), QSettings.Format.IniFormat))

        return cls(
            QSettings(
                QSettings.Format.IniFormat,
                QSettings.Scope.UserScope,
                "loner913",
                "DouK-Manager-UI",
            )
        )

    def load_theme_strategy(self) -> str:
        value = self._settings.value("ui/theme/strategy", "system")
        return value if value in ("system", "light", "dark") else "system"

    def save_theme_strategy(self, strategy: str) -> bool:
        if strategy not in ("system", "light", "dark"):
            return False
        self._settings.setValue("ui/theme/strategy", strategy)
        self._settings.sync()
        return self._settings.status() == QSettings.Status.NoError

    def load_search_log_destination(self) -> SearchLogPreferenceLoad:
        """Read only: absent is normal, invalid/error is warned, false is valid."""
        try:
            if self._settings.status() != QSettings.Status.NoError:
                return SearchLogPreferenceLoad(True, SEARCH_LOG_RESTORE_WARNING)
            present = self._settings.contains(SEARCH_LOG_DESTINATION_KEY)
            value = self._settings.value(SEARCH_LOG_DESTINATION_KEY) if present else None
            if self._settings.status() != QSettings.Status.NoError:
                return SearchLogPreferenceLoad(True, SEARCH_LOG_RESTORE_WARNING)
            if not present:
                return SearchLogPreferenceLoad()
            checked = _as_bool(value)
            if checked is None:
                return SearchLogPreferenceLoad(True, SEARCH_LOG_RESTORE_WARNING)
            return SearchLogPreferenceLoad(checked)
        except (OSError, RuntimeError, TypeError, ValueError):
            return SearchLogPreferenceLoad(True, SEARCH_LOG_RESTORE_WARNING)

    def save_search_log_destination(self, checked: bool) -> bool:
        """User-initiated UI-only write; never touch downloader configuration."""
        if not isinstance(checked, bool):
            return False
        try:
            self._settings.setValue(SEARCH_LOG_DESTINATION_KEY, checked)
            self._settings.sync()
            return self._settings.status() == QSettings.Status.NoError
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def load_queue_result_view(self) -> QueueResultViewLoad:
        """Restore a UI preference without writing or repairing its record."""
        try:
            if self._settings.status() != QSettings.Status.NoError:
                return QueueResultViewLoad(True, QUEUE_RESULT_VIEW_RESTORE_WARNING)
            present = self._settings.contains(QUEUE_RESULT_VIEW_KEY)
            value = self._settings.value(QUEUE_RESULT_VIEW_KEY) if present else None
            if self._settings.status() != QSettings.Status.NoError:
                return QueueResultViewLoad(True, QUEUE_RESULT_VIEW_RESTORE_WARNING)
            if not present:
                return QueueResultViewLoad()
            checked = _as_bool(value)
            return (QueueResultViewLoad(checked) if checked is not None else
                    QueueResultViewLoad(True, QUEUE_RESULT_VIEW_RESTORE_WARNING))
        except (OSError, RuntimeError, TypeError, ValueError):
            return QueueResultViewLoad(True, QUEUE_RESULT_VIEW_RESTORE_WARNING)

    def save_queue_result_view(self, checked: bool) -> bool:
        if not isinstance(checked, bool):
            return False
        try:
            self._settings.setValue(QUEUE_RESULT_VIEW_KEY, checked)
            self._settings.sync()
            return self._settings.status() == QSettings.Status.NoError
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def load_engine_update_details(self) -> EngineUpdateDetailsLoad:
        """Read the display preference without creating or repairing a record."""
        try:
            if self._settings.status() != QSettings.Status.NoError:
                return EngineUpdateDetailsLoad(False, ENGINE_UPDATE_DETAILS_RESTORE_WARNING)
            present = self._settings.contains(ENGINE_UPDATE_DETAILS_KEY)
            value = self._settings.value(ENGINE_UPDATE_DETAILS_KEY) if present else None
            if self._settings.status() != QSettings.Status.NoError:
                return EngineUpdateDetailsLoad(False, ENGINE_UPDATE_DETAILS_RESTORE_WARNING)
            if not present:
                return EngineUpdateDetailsLoad()
            expanded = _as_bool(value)
            if expanded is None:
                return EngineUpdateDetailsLoad(False, ENGINE_UPDATE_DETAILS_RESTORE_WARNING)
            return EngineUpdateDetailsLoad(expanded)
        except (OSError, RuntimeError, TypeError, ValueError):
            return EngineUpdateDetailsLoad(False, ENGINE_UPDATE_DETAILS_RESTORE_WARNING)

    def save_engine_update_details(self, expanded: bool) -> bool:
        if not isinstance(expanded, bool):
            return False
        try:
            self._settings.setValue(ENGINE_UPDATE_DETAILS_KEY, expanded)
            self._settings.sync()
            return self._settings.status() == QSettings.Status.NoError
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def load(self) -> WindowGeometryState | None:
        try:
            version = _as_int(self._settings.value("state/version"))
            if version != UI_STATE_VERSION:
                return None
            x = _as_int(self._settings.value("main_window/x"))
            y = _as_int(self._settings.value("main_window/y"))
            width = _as_int(self._settings.value("main_window/width"))
            height = _as_int(self._settings.value("main_window/height"))
            maximized = _as_bool(self._settings.value("main_window/maximized", False))
            if None in (x, y, width, height) or maximized is None:
                return None
            if width <= 0 or height <= 0:
                return None
            return WindowGeometryState(QRect(x, y, width, height), maximized)
        except (OverflowError, TypeError, ValueError):
            return None

    def load_reduced_motion(self) -> ReducedMotionLoad:
        """Read a display preference without creating or repairing its record."""
        try:
            if self._settings.status() != QSettings.Status.NoError:
                return ReducedMotionLoad(False, REDUCED_MOTION_RESTORE_WARNING)
            present = self._settings.contains(REDUCED_MOTION_KEY)
            value = self._settings.value(REDUCED_MOTION_KEY) if present else None
            if self._settings.status() != QSettings.Status.NoError:
                return ReducedMotionLoad(False, REDUCED_MOTION_RESTORE_WARNING)
            if not present:
                return ReducedMotionLoad()
            enabled = _as_bool(value)
            if enabled is None:
                return ReducedMotionLoad(False, REDUCED_MOTION_RESTORE_WARNING)
            return ReducedMotionLoad(enabled)
        except (OSError, RuntimeError, TypeError, ValueError):
            return ReducedMotionLoad(False, REDUCED_MOTION_RESTORE_WARNING)

    def save_reduced_motion(self, enabled: bool) -> bool:
        if not isinstance(enabled, bool):
            return False
        try:
            self._settings.setValue(REDUCED_MOTION_KEY, enabled)
            self._settings.sync()
            return self._settings.status() == QSettings.Status.NoError
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def save(self, state: WindowGeometryState) -> bool:
        geometry = state.normal_geometry
        if geometry.width() <= 0 or geometry.height() <= 0:
            return False
        self._settings.setValue("state/version", UI_STATE_VERSION)
        self._settings.setValue("main_window/x", geometry.x())
        self._settings.setValue("main_window/y", geometry.y())
        self._settings.setValue("main_window/width", geometry.width())
        self._settings.setValue("main_window/height", geometry.height())
        self._settings.setValue("main_window/maximized", state.maximized)
        self._settings.sync()
        return self._settings.status() == QSettings.Status.NoError


class SearchLogPreference:
    """One per main window; keep the visible session choice even on save failure."""

    def __init__(self, store: WindowStateStore | None = None) -> None:
        self.store = store
        loaded = store.load_search_log_destination() if store is not None else SearchLogPreferenceLoad()
        self.checked = loaded.checked
        self.warning = loaded.warning

    def set_checked(self, checked: bool) -> bool:
        self.checked = bool(checked)
        saved = self.store is not None and self.store.save_search_log_destination(self.checked)
        mode = "勾选" if self.checked else "未勾选"
        self.warning = "" if saved else (
            f"本次选择未能保存。当前仍按{mode}方式跳转；重启后可能恢复上次选择或默认勾选。"
        )
        return saved


class QueueResultViewPreference:
    """A session choice remains effective even if the UI-only save fails."""

    def __init__(self, store: WindowStateStore | None = None) -> None:
        self.store = store
        loaded = store.load_queue_result_view() if store is not None else QueueResultViewLoad()
        self.checked = loaded.checked
        self.warning = loaded.warning

    def set_checked(self, checked: bool) -> bool:
        self.checked = bool(checked)
        saved = self.store is not None and self.store.save_queue_result_view(self.checked)
        mode = "勾选" if self.checked else "未勾选"
        self.warning = "" if saved else (
            f"结果查看选择未能保存，当前仍为{mode}；重启后可能恢复上次选择或默认勾选。"
        )
        return saved


class EngineUpdateDetailsPreference:
    """Remember visibility only; retain the session choice if saving fails."""

    def __init__(self, store: WindowStateStore | None = None) -> None:
        self.store = store
        loaded = store.load_engine_update_details() if store is not None else EngineUpdateDetailsLoad()
        self.expanded = loaded.expanded
        self.warning = loaded.warning

    def set_expanded(self, expanded: bool) -> bool:
        self.expanded = bool(expanded)
        saved = self.store is not None and self.store.save_engine_update_details(self.expanded)
        mode = "展开" if self.expanded else "收起"
        self.warning = "" if saved else (
            f"详情状态未能保存。当前保持{mode}；重启后可能恢复上次状态或默认收起。"
        )
        return saved


class ReducedMotionPreference:
    """Keep the current session's choice even when its UI-only save fails."""

    def __init__(self, store: WindowStateStore | None = None) -> None:
        self.store = store
        loaded = store.load_reduced_motion() if store is not None else ReducedMotionLoad()
        self.enabled = loaded.enabled
        self.warning = loaded.warning

    def set_enabled(self, enabled: bool) -> bool:
        self.enabled = bool(enabled)
        saved = self.store is not None and self.store.save_reduced_motion(self.enabled)
        self.warning = "" if saved else "本次已生效，但偏好未保存；下次启动可能恢复默认。"
        return saved


def safe_window_placement(
    state: WindowGeometryState | None,
    available_geometries: Iterable[QRect],
    *,
    primary_index: int = 0,
    frame_margins: QMargins | None = None,
) -> SafeWindowPlacement:
    screens = tuple(
        QRect(rect)
        for rect in available_geometries
        if rect.width() > 0 and rect.height() > 0
    )
    if not screens:
        screens = (QRect(0, 0, DEFAULT_WINDOW_SIZE.width(), DEFAULT_WINDOW_SIZE.height()),)
    primary_index = min(max(0, primary_index), len(screens) - 1)
    candidate = state.normal_geometry if state is not None else None
    target, has_intersection = _target_screen(candidate, screens, primary_index)
    working_target = _inset_screen(target)
    margins = frame_margins or QMargins()
    frame_left = max(0, margins.left())
    frame_top = max(0, margins.top())
    frame_right = max(0, margins.right())
    frame_bottom = max(0, margins.bottom())
    client_area_width = max(1, working_target.width() - frame_left - frame_right)
    client_area_height = max(1, working_target.height() - frame_top - frame_bottom)

    minimum = QSize(
        min(DEFAULT_MINIMUM_SIZE.width(), client_area_width),
        min(DEFAULT_MINIMUM_SIZE.height(), client_area_height),
    )
    if candidate is None:
        requested_width = round(working_target.width() * DEFAULT_WINDOW_FRACTION)
        requested_height = round(working_target.height() * DEFAULT_WINDOW_FRACTION)
    else:
        requested_width = candidate.width()
        requested_height = candidate.height()
    width = min(max(requested_width, minimum.width()), client_area_width)
    height = min(max(requested_height, minimum.height()), client_area_height)

    client_left = working_target.left() + frame_left
    client_top = working_target.top() + frame_top
    client_right = working_target.right() - frame_right
    client_bottom = working_target.bottom() - frame_bottom

    if candidate is None or not has_intersection:
        x = client_left + (client_area_width - width) // 2
        y = client_top + (client_area_height - height) // 2
    else:
        x = min(
            max(candidate.x(), client_left),
            client_right - width + 1,
        )
        y = min(
            max(candidate.y(), client_top),
            client_bottom - height + 1,
        )

    return SafeWindowPlacement(
        QRect(x, y, width, height),
        minimum,
        state.maximized if state is not None else False,
    )


def _target_screen(
    candidate: QRect | None, screens: tuple[QRect, ...], primary_index: int
) -> tuple[QRect, bool]:
    if candidate is None:
        return screens[primary_index], False
    intersections = tuple(candidate.intersected(screen) for screen in screens)
    areas = tuple(rect.width() * rect.height() if not rect.isEmpty() else 0 for rect in intersections)
    largest = max(areas, default=0)
    if largest <= 0:
        return screens[primary_index], False
    return screens[areas.index(largest)], True


def _inset_screen(screen: QRect) -> QRect:
    if (
        screen.width() <= WINDOW_SCREEN_MARGIN * 2
        or screen.height() <= WINDOW_SCREEN_MARGIN * 2
    ):
        return QRect(screen)
    return screen.adjusted(
        WINDOW_SCREEN_MARGIN,
        WINDOW_SCREEN_MARGIN,
        -WINDOW_SCREEN_MARGIN,
        -WINDOW_SCREEN_MARGIN,
    )


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        return int(value.strip())
    return None


def _as_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "1"}:
            return True
        if normalized in {"false", "0"}:
            return False
    return None
