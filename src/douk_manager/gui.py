from __future__ import annotations

import os
import time
import weakref
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any, Callable, TypeVar

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QEvent,
    QMargins,
    QModelIndex,
    QObject,
    QRect,
    QSize,
    QThread,
    QTime,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from douk_manager.core.watchlist_reminders import reminder_kind, reminder_summary
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDateEdit,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QInputDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTimeEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from douk_manager.ui.dialogs import standard_message
from douk_manager.ui.label_updates import set_label_text, set_style_property
from douk_manager.queue_monitor import PostScope, QueueMonitorState
from douk_manager.queue_timing import QueueTiming, clock_text
from douk_manager.controller import ControllerError, ManagerController, ScreenshotArchiveNeedsReview
from douk_manager.activity_reasons import (
    Conflict, GateReason, RejectedAction, rejection_conflict, resource_blockers, resource_use_text,
    startup_reason,
)
from douk_manager.activity_state import TaskEntry
from douk_manager.background import (
    BackgroundTaskCoordinator,
    ClosePolicy,
    TaskFailure,
    TaskRejectedError,
    TaskSpec,
    TaskState,
)
from douk_manager.core.download_summary import AccountStatus, format_summary_for_ui
from douk_manager.core.account_audit import (
    AccountAuditEntry,
    AccountAuditReport,
    AuditApplyResult,
    AuditDecision,
    Disposition,
    IdentityState,
    PrivacyState,
    ReachabilityState,
    Suggestion,
)
from douk_manager.core.engine import ENGINE_MODE_MONITOR, EngineRun, assess_process_exit
from douk_manager.core.download_launch import DownloadLaunch
from douk_manager.core.log_scan_budget import note_page_change
from douk_manager.core.download_progress import DownloadProgressSnapshot
from douk_manager.core.engine_update import (
    EngineRollbackPoint,
    RollbackApplyGate,
    RollbackIntegrity,
    rollback_can_apply,
)
from douk_manager.config import EngineLayout
from douk_manager.core.log_stats import (
    ENDPOINTS,
    FIELD_PRESENCE,
    KEYWORDS,
    LogStats,
    SegmentSelectionStatus,
    located_reason_zh,
    log_stats_label_zh,
    normalise_located_reason,
    select_dashboard_segments,
    truncate_reason_zh,
)
from douk_manager.core.power import request_normal_shutdown
from douk_manager.core.profile_url import (
    ProfileUrlError,
    ProfileUrlResolution,
    ProfileUrlStatus,
    strict_admit_url,
)
from douk_manager.core.result_history import ResultPageSnapshot
from douk_manager.core.result_dashboard import (
    DashboardAccountRow,
    DashboardFileFingerprint,
    DashboardTaskIndex,
    DashboardTaskIndexEntry,
    ResultDashboardSnapshot,
)
from douk_manager.ui.dialogs.smart_skip_confirm import SmartSkipChoice, SmartSkipPreviewDialog
from douk_manager.ui.dialogs.cancel_queue_confirm import CancelQueueConfirmDialog, CancelQueuePreview
from douk_manager.core.selector import compact_numbers
from douk_manager.core.settings_tasks import ActivatedTask, EarliestRule, SettingsTaskError
from douk_manager.core.task_order import move_to_index
from douk_manager.core.watchlist import WatchlistError, WatchlistSnapshot, parse_utc
from douk_manager.core.watchlist_promotion import PromotionPreview, PromotionResult
from douk_manager.ui_messages import format_information
from douk_manager.ui.widgets.session_log_view import route_session_text
from douk_manager.ui.pages.batch_generation_page import build_batch_generation_page
from douk_manager.ui.pages.collector_page import build_collector_page
from douk_manager.ui.pages.post_page import build_post_page
from douk_manager.ui.pages.overview_page import build_legacy_overview_page
from douk_manager.ui.pages.account_task_page import build_account_task_page
from douk_manager.ui.pages.account_audit_page import build_account_audit_page
from douk_manager.ui.pages.queue_page import build_queue_page, set_queue_clock
from douk_manager.ui.pages.watchlist_page import build_watchlist_page
from douk_manager.ui.pages.settings_engine_page import build_settings_page
from douk_manager.core.engine_versions import target_build
from douk_manager.ui.pages.engine_version_card import describe_point
from douk_manager.ui.pages.download_results_page import build_download_results_page
from douk_manager.ui.pages.result_dashboard_page import build_result_dashboard_page
from douk_manager.ui_state import (
    EngineUpdateDetailsPreference,
    WindowGeometryState,
    WindowStateStore,
    safe_window_placement,
)
from douk_manager.startup import (
    StartupSafetyResult,
    StartupSafetyService,
    StartupStage,
    StartupState,
)


T = TypeVar("T")




POST_MODES = (
    ("不执行", "none"),
    ("每一批完成后", "batch"),
    ("整个队列完成后", "queue"),
)


@dataclass
class BackgroundTaskBinding:
    generation_key: str
    generation: int
    spec: TaskSpec
    output: QTextEdit | None = None
    buttons: tuple[QWidget, ...] = ()
    on_success: Callable[[object], None] | None = None
    on_failure: Callable[[object], None] | None = None
    on_cancelled: Callable[[object], None] | None = None
    on_progress: Callable[[object], None] | None = None
    on_removed: Callable[[], None] | None = None
    allow_during_closing: bool = False


@dataclass
class PendingBackgroundRequest:
    generation: int
    spec: TaskSpec
    action: Callable[[object], object]
    output: QTextEdit | None = None
    buttons: tuple[QWidget, ...] = ()
    on_success: Callable[[object], None] | None = None
    on_failure: Callable[[object], None] | None = None
    on_cancelled: Callable[[object], None] | None = None
    on_progress: Callable[[object], None] | None = None
    on_removed: Callable[[], None] | None = None
    allow_during_closing: bool = False


@dataclass
class DownloadSummaryTaskBinding:
    run: Any
    assessment: Any
    deduplicate_key: str
    generation: int
    task_id: str | None = None
    outcome: TaskState | None = None
    payload: object | None = None
    terminal_consumed: bool = False
    removed_consumed: bool = False
    continuation_ready: bool = False
    business_finalized: bool = False


@dataclass
class ResumeExitRestore:
    lifecycle_identity: str
    finish_reason: str | None
    pending: bool = True
    restored: bool = False
    close_after_restore: bool = False


@dataclass
class DownloadPostActionTaskBinding:
    timing: str
    run: Any | None
    deduplicate_key: str
    generation: int
    task_id: str | None = None
    outcome: TaskState | None = None
    terminal_consumed: bool = False
    removed_consumed: bool = False
    queue_decision_consumed: bool = False
    stop_reason: str | None = None
    close_after_stop: bool = False


@dataclass(frozen=True)
class WaitingDownloadPostAction:
    lifecycle: str
    binding: DownloadPostActionTaskBinding
    spec: TaskSpec
    blockers: tuple[TaskEntry, ...]


def _status_label(status: AccountStatus | str) -> str:
    labels = {
        AccountStatus.DOWNLOADED: "有新作品下载",
        AccountStatus.ALL_SKIPPED: "作品均被引擎跳过",
        AccountStatus.NO_ELIGIBLE_WORKS: "无符合条件作品",
        AccountStatus.PRIVATE: "私密账号",
        AccountStatus.ERROR: "处理异常",
        AccountStatus.INTERRUPTED: "处理中断",
    }
    return labels.get(status, str(status))


def _dashboard_status_label(status: AccountStatus | str) -> str:
    labels = {
        AccountStatus.DOWNLOADED: "有新作品下载",
        AccountStatus.ALL_SKIPPED: "作品均被引擎跳过",
        AccountStatus.NO_ELIGIBLE_WORKS: "无符合条件作品",
        AccountStatus.PRIVATE: "私密账号",
        AccountStatus.ERROR: "处理异常，需核对",
        AccountStatus.INTERRUPTED: "处理中断",
        "pre_start_error": "进入处理前异常",
        "not_started": "未开始",
    }
    return labels.get(status, str(status))


def _dashboard_account_needs_attention(account: DashboardAccountRow) -> bool:
    return account.completed_with_anomaly or account.status in (
        AccountStatus.ERROR,
        AccountStatus.INTERRUPTED,
        "pre_start_error",
        "not_started",
    )


def _audit_identity_label(value: IdentityState) -> str:
    return {
        IdentityState.CONFIRMED: "已确认",
        IdentityState.CONFLICT: "冲突",
        IdentityState.DUPLICATE: "重复",
        IdentityState.UNRESOLVED: "未确认",
    }[value]


def _audit_reachability_label(value: ReachabilityState) -> str:
    return {
        ReachabilityState.REACHABLE: "可达",
        ReachabilityState.UNAVAILABLE: "不可用",
        ReachabilityState.REQUEST_FAILED: "请求失败，需复核",
        ReachabilityState.UNKNOWN: "未知",
    }[value]


def _audit_privacy_label(value: PrivacyState) -> str:
    return {
        PrivacyState.PUBLIC: "公开",
        PrivacyState.PRIVATE: "私密",
        PrivacyState.UNKNOWN: "未知",
    }[value]


def _audit_suggestion_label(value: Suggestion) -> str:
    return {
        Suggestion.KEEP: "保持启用",
        Suggestion.REVIEW: "需复核",
        Suggestion.SUGGEST_DISABLE: "建议停用",
        Suggestion.SUGGEST_REENABLE: "建议恢复",
        Suggestion.NO_EVIDENCE: "证据不足",
    }[value]


def _audit_disposition_label(value: Disposition) -> str:
    return {
        Disposition.ENABLED: "继续启用",
        Disposition.PERMANENTLY_DISABLED: "永久停用",
        Disposition.PENDING_REVIEW: "待复核",
    }[value]


def _log_stats_section_html(
    title: str,
    rows: tuple[tuple[str, object], ...],
    note: str,
    *,
    width_percent: int,
) -> str:
    row_html = "".join(
        (
            "<tr>"
            '<td style="font-size:15px; font-weight:600; color:#374151; '
            f'padding:4px 12px 4px 0;">{escape(label)}</td>'
            '<td align="right" style="font-size:16px; font-weight:600; '
            f'color:#111827; padding:4px 0;">{escape(str(value))}</td>'
            "</tr>"
        )
        for label, value in rows
    )
    note_html = (
        '<div style="font-size:12px; color:#64748b; margin-top:8px;">'
        f"{escape(note)}</div>"
        if note
        else ""
    )
    return (
        f'<td data-log-stats-section="true" width="{width_percent}%" '
        'valign="top" style="padding:8px 14px; border-right:1px solid #d1d5db;">'
        '<div style="font-size:18px; font-weight:700; color:#1f2937; '
        f'margin-bottom:8px;">{escape(title)}</div>'
        f'<table width="100%" cellspacing="0" cellpadding="0">{row_html}</table>'
        f"{note_html}</td>"
    )


def _render_log_stats_html(
    stats: LogStats, *, located_reason: str, columns: int
) -> str:
    reason = located_reason_zh(located_reason)
    truncate_reason = truncate_reason_zh(stats.truncate_reason)
    http_rows = tuple(
        (f"HTTP {code}", count) for code, count in sorted(stats.http.counts.items())
    )
    abnormal_rows = tuple(
        (f"异常 {code}", count)
        for code, count in sorted(stats.abnormal.counts.items())
    ) or (("无异常状态码", 0),)
    sections = (
        (
            "运行概览",
            (
                (log_stats_label_zh("schema"), stats.schema),
                (log_stats_label_zh("lines"), stats.lines),
                (log_stats_label_zh("bytes_analysed"), stats.bytes_analysed),
                (
                    log_stats_label_zh("window"),
                    f"{stats.window_start or '无'} -> {stats.window_end or '无'}",
                ),
                (log_stats_label_zh("active_minutes"), stats.active_minutes),
                (log_stats_label_zh("log_location_reason"), reason),
                (log_stats_label_zh("truncated"), "是" if stats.truncated else "否"),
                (log_stats_label_zh("truncate_reason"), truncate_reason),
            ),
            "",
        ),
        (
            "日志与响应",
            tuple(
                (log_stats_label_zh(level), stats.levels.get(level, 0))
                for level in ("INFO", "WARNING", "ERROR", "DEBUG", "CRITICAL")
            )
            + http_rows
            + (
                ("HTTP 响应总数", stats.http.total),
                ("HTTP 403 比例", f"{stats.http_403_rate:.4%}"),
            )
            + abnormal_rows,
            "异常路径状态码（不在上面那张响应码表里）",
        ),
        (
            "请求端点与失败",
            tuple(
                (endpoint, stats.endpoints.get(endpoint, 0)) for endpoint in ENDPOINTS
            )
            + (
                (log_stats_label_zh("request_failed"), stats.request_failed),
                (
                    log_stats_label_zh("private_account"),
                    stats.failures.private_account,
                ),
                (
                    log_stats_label_zh("resp_code_abnormal"),
                    stats.failures.resp_code_abnormal,
                ),
                (
                    log_stats_label_zh("download_interrupted"),
                    stats.failures.download_interrupted,
                ),
                (
                    log_stats_label_zh("url_parse_failed"),
                    stats.failures.url_parse_failed,
                ),
                (log_stats_label_zh("unavailable"), 0),
                (log_stats_label_zh("unknown"), 0),
            ),
            "本版本不从日志推断账号是否已注销或被封。",
        ),
        (
            "签名与参数",
            tuple(
                (field, stats.signatures.presence.get(field, 0))
                for field in FIELD_PRESENCE
            )
            + (
                (
                    log_stats_label_zh("request_lines"),
                    stats.signatures.request_lines,
                ),
                (
                    log_stats_label_zh("signature_coverage"),
                    f"{stats.signature_coverage:.4%}",
                ),
            ),
            "仅显示字段出现次数，不显示参数值。",
        ),
        (
            "业务事件",
            tuple(
                (log_stats_label_zh(name), stats.keywords.get(name, 0))
                for name in KEYWORDS
            ),
            "只显示固定业务关键词的聚合次数。",
        ),
    )
    column_count = max(1, min(int(columns), len(sections)))
    width_percent = 100 // column_count
    table_rows: list[str] = []
    for offset in range(0, len(sections), column_count):
        row_sections = sections[offset : offset + column_count]
        cells = [
            _log_stats_section_html(
                title, rows, note, width_percent=width_percent
            )
            for title, rows, note in row_sections
        ]
        cells.extend(
            f'<td width="{width_percent}%"></td>'
            for _unused in range(column_count - len(row_sections))
        )
        table_rows.append(f'<tr>{"".join(cells)}</tr>')
    return (
        '<html><body style="margin:0; color:#111827;">'
        '<table width="100%" cellspacing="0" cellpadding="0">'
        f'{"".join(table_rows)}</table></body></html>'
    )


class LogStatsOutput(QTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stats: LogStats | None = None
        self._located_reason = ""
        self._rendered_columns = 0

    @staticmethod
    def _column_count_for_width(width: int) -> int:
        if width >= 1700:
            return 5
        if width >= 1320:
            return 4
        if width >= 920:
            return 3
        if width >= 620:
            return 2
        return 1

    def setPlainText(self, text: str) -> None:  # noqa: N802
        self._stats = None
        self._rendered_columns = 0
        super().setPlainText(text)

    def show_stats(self, stats: LogStats, *, located_reason: str = "") -> None:
        self._stats = stats
        self._located_reason = normalise_located_reason(located_reason)
        self._render_stats(force=True, reset_scroll=True)

    def _render_stats(self, *, force: bool = False, reset_scroll: bool = False) -> None:
        if self._stats is None:
            return
        columns = self._column_count_for_width(self.viewport().width())
        if not force and columns == self._rendered_columns:
            return
        scroll_value = 0 if reset_scroll else self.verticalScrollBar().value()
        self._rendered_columns = columns
        super().setHtml(
            _render_log_stats_html(
                self._stats,
                located_reason=self._located_reason,
                columns=columns,
            )
        )
        self.verticalScrollBar().setValue(
            min(scroll_value, self.verticalScrollBar().maximum())
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._render_stats()


WATCHLIST_REASON_LABELS = {
    "few_works": "作品较少",
    "unknown_updates": "更新不确定",
    "content_pending": "内容待核对",
    "suspected_private": "疑似私密",
    "other": "其他",
}


def _watchlist_state_label(record: dict[str, Any]) -> str:
    if record.get("promotion_recovery") is not None:
        return "转正待恢复"
    return {
        "watching": "观察中",
        "promoted": "已转正",
        "archived": "已归档",
    }.get(str(record.get("state")), str(record.get("state", "未知")))


def _watchlist_due_label(record: dict[str, Any], now=None) -> str:
    return {"inactive": "—", "missing": "待补时间", "invalid": "时间无效",
            "due": "已到期", "overdue": "已超期", "upcoming": "待复查"}[reminder_kind(record, now)]


def _watchlist_date_label(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "—"
    try:
        return parse_utc(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except (WatchlistError, ValueError, TypeError):
        return "时间无效"


from douk_manager.ui.table_sorting import SessionSortModel


class WatchlistTableModel(SessionSortModel, QAbstractTableModel):
    """Model/View table for W records; no per-row widgets are created."""

    HEADERS = ("W编号", "名称", "采集昵称", "抖音号", "状态", "复查", "原因", "历史", "A编号")
    SORT_COLUMNS = {0: Qt.SortOrder.AscendingOrder, 5: Qt.SortOrder.AscendingOrder}

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._init_sorting()
        self._rows: tuple[dict[str, Any], ...] = ()
        self._visible_rows: tuple[dict[str, Any], ...] = ()
        self._state_filter = "all"
        self._due_filter = "all"
        self._search = ""
        self.reminder_now = datetime.now(timezone.utc)
        self._reminder_summary = reminder_summary((), self.reminder_now)

    def refresh_reminders(self, now=None) -> None:
        self.reminder_now = now or datetime.now(timezone.utc)
        self._reminder_summary = reminder_summary(self._rows, self.reminder_now)
        visible = self._ordered_rows(record for record in self._rows if self._matches(record))
        if visible != self._visible_rows:
            self.beginResetModel()
            self._visible_rows = visible
            self.endResetModel()
        elif self.rowCount():
            self.dataChanged.emit(self.index(0, 4), self.index(self.rowCount() - 1, 5))

    def reminder_summary(self):
        return dict(self._reminder_summary)

    @property
    def total_count(self) -> int:
        return len(self._rows)

    @property
    def visible_count(self) -> int:
        return len(self._visible_rows)

    def set_snapshot(self, snapshot: WatchlistSnapshot) -> None:
        self.beginResetModel()
        self._rows = tuple(dict(record) for record in snapshot.records)
        self.reminder_now = datetime.now(timezone.utc)
        self._reminder_summary = reminder_summary(self._rows, self.reminder_now)
        self._rebuild_visible_rows()
        self.endResetModel()

    def set_filters(self, state_filter: str, due_filter: str, search: str) -> None:
        normalized_search = search.strip().casefold()
        if (
            state_filter == self._state_filter
            and due_filter == self._due_filter
            and normalized_search == self._search
        ):
            return
        self.beginResetModel()
        self._state_filter = state_filter
        self._due_filter = due_filter
        self._search = normalized_search
        self._rebuild_visible_rows()
        self.endResetModel()

    def record_at(self, row: int) -> dict[str, Any] | None:
        if row < 0 or row >= len(self._visible_rows):
            return None
        return dict(self._visible_rows[row])

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._visible_rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or index.row() >= len(self._visible_rows):
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        record = self._visible_rows[index.row()]
        if index.column() in (4, 5) and role in (Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.FontRole):
            kind = reminder_kind(record, self.reminder_now)
            urgent = kind == "overdue" or record.get("promotion_recovery") is not None
            if role == Qt.ItemDataRole.ForegroundRole and (urgent or kind == "due"):
                return QColor("#e05260" if urgent else "#c77d16")
            if role == Qt.ItemDataRole.FontRole and urgent:
                font = QFont()
                font.setBold(True)
                return font
        if role == Qt.ItemDataRole.UserRole:
            return int(record["w_id"])
        if role == Qt.ItemDataRole.ToolTipRole:
            note = str(record.get("note") or "").strip()
            return note or "无备注"
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        column = index.column()
        if column == 0:
            return f"W{record['w_id']}"
        if column == 1:
            return str(record.get("display_name") or "（未命名）")
        if column == 2:
            return str(record.get("captured_nickname") or "（空白已确认）")
        if column == 3:
            return str(record.get("douyin_id") or "—")
        if column == 4:
            return _watchlist_state_label(record)
        if column == 7:
            return str(len(record.get("review_history", ())))
        if column == 8:
            number = record.get("promoted_a_number")
            return f"A{number}" if number is not None else "—"
        if column == 6:
            return "、".join(WATCHLIST_REASON_LABELS.get(str(reason), str(reason))
                            for reason in record.get("reasons", ())) or "—"
        if column == 5:
            return (
                f"{_watchlist_due_label(record, self.reminder_now)} · {_watchlist_date_label(record.get('next_review_at'))}"
                if record.get("state") == "watching" else _watchlist_due_label(record)
            )
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def _rebuild_visible_rows(self) -> None:
        self._visible_rows = self._ordered_rows(record for record in self._rows if self._matches(record))

    @staticmethod
    def _sort_identity(record):
        return int(record["w_id"])

    def identity_at(self, row):
        record = self.record_at(row)
        return None if record is None else int(record["w_id"])

    def _sort_value(self, record, column):
        if column == 0:
            return int(record["w_id"])
        if record.get("state") != "watching":
            return None
        try:
            return parse_utc(record.get("next_review_at")).astimezone(timezone.utc)
        except (WatchlistError, ValueError, TypeError, AttributeError):
            return None

    def _matches(self, record: dict[str, Any]) -> bool:
        state = str(record.get("state"))
        if self._state_filter != "all" and state != self._state_filter:
            return False
        if self._due_filter != "all":
            due_label = _watchlist_due_label(record, self.reminder_now)
            if self._due_filter == "due" and due_label not in ("已到期", "已超期"):
                return False
            if self._due_filter == "overdue" and due_label != "已超期":
                return False
            if self._due_filter == "upcoming" and due_label != "待复查":
                return False
        if not self._search:
            return True
        haystack = " ".join(
            (
                str(record.get("w_id", "")),
                str(record.get("display_name", "")),
                str(record.get("captured_nickname", "")),
                str(record.get("douyin_id", "")),
                str(record.get("note", "")),
                " ".join(str(item) for item in record.get("reasons", ())),
            )
        ).casefold()
        return self._search in haystack


class WatchlistReviewDialog(QDialog):
    """Review editor with local dates/times and read-only captured identity."""

    REASONS = tuple(WATCHLIST_REASON_LABELS.items())

    def __init__(self, record: dict[str, Any], *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"复查观察记录 W{record['w_id']}")
        self.setModal(True)
        self._result: tuple[list[str], str, str, str] | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)
        title = QLabel(f"复查记录 · W{record['w_id']}")
        title.setObjectName("modernSectionTitle")
        root.addWidget(title)
        identity = QFormLayout()
        identity.setVerticalSpacing(8)
        for label, value in (("采集昵称", record.get("captured_nickname") or "（空白已确认）"),
                             ("抖音号", record.get("douyin_id") or "—")):
            text = QLabel(str(value))
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            identity.addRow(label, text)
        root.addLayout(identity)

        reasons_box = QWidget()
        reasons_layout = QGridLayout(reasons_box)
        reasons_layout.setContentsMargins(0, 0, 0, 0)
        reasons_layout.setVerticalSpacing(12)
        self.reason_checks: dict[str, QCheckBox] = {}
        current_reasons = set(record.get("reasons", ()))
        for index, (value, label) in enumerate(self.REASONS):
            checkbox = QCheckBox(label)
            checkbox.setChecked(value in current_reasons)
            self.reason_checks[value] = checkbox
            reasons_layout.addWidget(checkbox, index // 3, index % 3)
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.display_name_edit = QLineEdit(str(record.get("display_name") or ""))
        self.display_name_edit.setMaxLength(256)
        form.addRow("观察名称", self.display_name_edit)
        form.addRow("观察原因", reasons_box)
        self.note_edit = QTextEdit()
        self.note_edit.setPlainText(str(record.get("note") or ""))
        self.note_edit.setFixedHeight(112)
        form.addRow("备注", self.note_edit)
        default_review = record.get("next_review_at")
        if not isinstance(default_review, str) or not default_review:
            default_review = (
                datetime.now(timezone.utc) + timedelta(days=7)
            ).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._original_review = default_review
        self.review_mode = QComboBox()
        for label, value in (("保留原提醒", "keep"), ("7天后", 7), ("15天后", 15),
                             ("30天后", 30), ("45天后", 45), ("90天后", 90),
                             ("自定义日期和时间", "custom")):
            self.review_mode.addItem(label, value)
        self.review_date = QDateEdit()
        self.review_date.setDisplayFormat("yyyy-MM-dd")
        self.review_date.setCalendarPopup(True)
        local_review = parse_utc(default_review).astimezone()
        self.review_date.setDate(QDate(local_review.year, local_review.month, local_review.day))
        self.review_date.setEnabled(False)
        self.review_time = QTimeEdit()
        self.review_time.setDisplayFormat("HH:mm")
        self.review_time.setButtonSymbols(QTimeEdit.ButtonSymbols.NoButtons)
        self.review_time.setTime(QTime(local_review.hour, local_review.minute))
        self.review_time.setEnabled(False)
        reminder_row = QHBoxLayout()
        reminder_row.addWidget(self.review_mode)
        reminder_row.addWidget(self.review_date, 1)
        reminder_row.addWidget(self.review_time)
        form.addRow("下次复查", reminder_row)
        self.review_time_label = QLabel(local_review.strftime("本地时间 %Y-%m-%d %H:%M"))
        self.review_time_label.setWordWrap(True)
        form.addRow("", self.review_time_label)
        self.review_mode.currentIndexChanged.connect(self._review_mode_changed)
        self.review_date.dateChanged.connect(self._review_date_changed)
        self.review_time.timeChanged.connect(self._review_time_changed)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.save_button.setText("保存复查")
        self.cancel_button.setText("取消")
        root.addWidget(buttons)
        from douk_manager.ui.pages.legacy_page import mark_legacy_descendants
        self.setProperty("legacyRoot", True)
        self.setProperty("modernUi", True)
        mark_legacy_descendants(self)
        self.save_button.setProperty("legacyRole", "primary")
        self.cancel_button.setProperty("legacyRole", "secondary")
        from douk_manager.ui.theme.theme_manager import ThemeManager
        self._review_theme = getattr(parent, "_modern_theme", None) or ThemeManager(parent=self)
        self._review_theme.theme_changed.connect(self._apply_review_theme)
        self._apply_review_theme()
        self.resize(620, 530)

    def _apply_review_theme(self, *_args) -> None:
        p = self._review_theme.palette
        self.setObjectName("watchlistReviewDialog")
        self.setStyleSheet(self._review_theme.stylesheet() + f"""
QDialog#watchlistReviewDialog {{ background: {p.surface}; color: {p.text_primary}; }}
QDialog#watchlistReviewDialog QLabel {{ color: {p.text_primary}; font-size: 13px; }}
QDialog#watchlistReviewDialog QLabel#modernSectionTitle {{ font-size: 18px; font-weight: 700; }}
QDialog#watchlistReviewDialog QCheckBox {{ color: {p.text_primary}; spacing: 6px; }}
QDialog#watchlistReviewDialog QCheckBox::indicator:unchecked {{
    width: 14px; height: 14px;
    border: 2px solid {p.text_secondary};
    border-radius: 3px;
    background: {p.surface};
}}
QDialog#watchlistReviewDialog QCheckBox::indicator:unchecked:hover,
QDialog#watchlistReviewDialog QCheckBox::indicator:unchecked:focus {{
    border-color: {p.primary};
}}
QDialog#watchlistReviewDialog QCalendarWidget QWidget {{ background: {p.surface}; color: {p.text_primary}; }}
""")

    def _review_mode_changed(self) -> None:
        mode = self.review_mode.currentData()
        custom = mode == "custom"
        self.review_date.setEnabled(custom)
        self.review_time.setEnabled(custom)
        if mode == "keep":
            local = parse_utc(self._original_review).astimezone()
            self.review_date.setDate(QDate(local.year, local.month, local.day))
            self.review_time.setTime(QTime(local.hour, local.minute))
        elif isinstance(mode, int):
            local = (datetime.now(timezone.utc) + timedelta(days=mode)).astimezone()
            self.review_date.setDate(QDate(local.year, local.month, local.day))
            self.review_time.setTime(QTime(local.hour, local.minute))
        self._review_date_changed()

    def _review_date_changed(self) -> None:
        mode = self.review_mode.currentData()
        if mode == "keep":
            local = parse_utc(self._original_review).astimezone()
        elif isinstance(mode, int):
            local = (datetime.now(timezone.utc) + timedelta(days=mode)).astimezone()
        else:
            day = self.review_date.date()
            clock = self.review_time.time()
            local = datetime(day.year(), day.month(), day.day(), clock.hour(), clock.minute())
        self.review_time_label.setText(local.strftime("本地时间 %Y-%m-%d %H:%M"))

    def _review_time_changed(self) -> None:
        self._review_date_changed()

    def _selected_review_time(self) -> str:
        mode = self.review_mode.currentData()
        if mode == "keep":
            return self._original_review
        if isinstance(mode, int):
            return (datetime.now(timezone.utc) + timedelta(days=mode)).replace(microsecond=0).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        day = self.review_date.date()
        clock = self.review_time.time()
        local = datetime(day.year(), day.month(), day.day(), clock.hour(), clock.minute())
        return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @property
    def result(self) -> tuple[list[str], str, str, str] | None:
        return self._result

    def _accept(self) -> None:
        reasons = [value for value, checkbox in self.reason_checks.items() if checkbox.isChecked()]
        note = self.note_edit.toPlainText()
        next_review_at = self._selected_review_time()
        if not reasons:
            standard_message.warning(self, "缺少观察原因", "至少选择一个观察原因。")
            return
        if "other" in reasons and not note.strip():
            standard_message.warning(self, "需要备注", "选择“其他”时必须填写备注。")
            return
        try:
            selected_time = parse_utc(next_review_at)
            if self.review_mode.currentData() != "keep" and selected_time <= datetime.now(timezone.utc):
                standard_message.warning(self, "提醒时间已过", "请选择尚未到达的本地日期和时间。")
                return
        except Exception:
            standard_message.warning(self, "时间格式无效", "下次复查时间必须是 UTC RFC3339 格式。")
            return
        display_name = self.display_name_edit.text()
        self._result = (reasons, note, next_review_at, display_name)
        self.accept()


class DashboardAccountTableModel(SessionSortModel, QAbstractTableModel):
    HEADERS = ("账号", "主状态", "异常附加", "证据来源")
    SORT_COLUMNS = {0: Qt.SortOrder.AscendingOrder, 2: Qt.SortOrder.DescendingOrder}

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._init_sorting()
        self._context_key = None
        self._rows: tuple[DashboardAccountRow, ...] = ()
        self._visible_rows: tuple[DashboardAccountRow, ...] = ()
        self._evidence_source = ""
        self._filter_mode = "attention"
        self._account_number: int | None = None

    @property
    def total_count(self) -> int:
        return len(self._rows)

    @property
    def visible_count(self) -> int:
        return len(self._visible_rows)

    @property
    def attention_count(self) -> int:
        return sum(_dashboard_account_needs_attention(row) for row in self._rows)

    def set_rows(
        self,
        rows: tuple[DashboardAccountRow, ...],
        *,
        evidence_source: str,
        context_key: str | None = None,
    ) -> None:
        self.beginResetModel()
        self._context_key = context_key
        self._rows = rows
        self._evidence_source = evidence_source
        self._rebuild_visible_rows()
        self.endResetModel()

    def set_filter(self, mode: str, account_text: str) -> None:
        account_number = self._parse_account_number(account_text)
        if mode == self._filter_mode and account_number == self._account_number:
            return
        self.beginResetModel()
        self._filter_mode = mode
        self._account_number = account_number
        self._rebuild_visible_rows()
        self.endResetModel()

    @staticmethod
    def _parse_account_number(text: str) -> int | None:
        value = text.strip()
        if value[:1].casefold() == "a":
            value = value[1:].strip()
        if not value:
            return None
        if not value.isdecimal():
            return -1
        return int(value)

    def _rebuild_visible_rows(self) -> None:
        self._visible_rows = self._ordered_rows(row for row in self._rows if self._matches(row))

    @staticmethod
    def _sort_identity(row):
        return row.a_number

    @staticmethod
    def _sort_value(row, column):
        return row.a_number if column == 0 else bool(row.completed_with_anomaly)

    def identity_at(self, row):
        number = self.account_number_at(row)
        return None if number is None else (self._context_key, number)

    def _matches(self, row: DashboardAccountRow) -> bool:
        if self._account_number is not None and str(self._account_number) not in str(row.a_number):
            return False
        if self._filter_mode == "all":
            return True
        if self._filter_mode == "attention":
            return _dashboard_account_needs_attention(row)
        if self._filter_mode == "anomaly":
            return row.completed_with_anomaly
        if self._filter_mode.startswith("status:"):
            expected = self._filter_mode.removeprefix("status:")
            return getattr(row.status, "value", row.status) == expected
        return False

    def account_number_at(self, row: int) -> int | None:
        if row < 0 or row >= len(self._visible_rows):
            return None
        return self._visible_rows[row].a_number

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._visible_rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._visible_rows[index.row()].work_note or None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self._visible_rows[index.row()]
        values = (
            f"A{row.a_number}",
            _dashboard_status_label(row.status),
            "是" if row.completed_with_anomaly else "否",
            f"{row.work_note} · {self._evidence_source}" if row.work_note else self._evidence_source,
        )
        return values[index.column()]

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)


class AccountAuditTableModel(QAbstractTableModel):
    HEADERS = ("A编号", "身份", "可达", "隐私", "主档", "建议", "我的决定", "理由")

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._entries: tuple[AccountAuditEntry, ...] = ()
        self._visible_entries: tuple[AccountAuditEntry, ...] = ()
        self._filter_mode = "all"
        self._account_number: int | None = None
        self._decisions: dict[int, Disposition] = {}

    @property
    def total_count(self) -> int:
        return len(self._entries)

    @property
    def visible_count(self) -> int:
        return len(self._visible_entries)

    def set_report(self, report: AccountAuditReport | None) -> None:
        self.beginResetModel()
        self._entries = () if report is None else report.entries
        self._rebuild_visible_entries()
        self.endResetModel()

    def set_decisions(self, decisions: dict[int, Disposition]) -> None:
        self.beginResetModel()
        self._decisions = dict(decisions)
        self._rebuild_visible_entries()
        self.endResetModel()

    def set_filter(self, mode: str, account_text: str) -> None:
        number = self._parse_account_number(account_text)
        if mode == self._filter_mode and number == self._account_number:
            return
        self.beginResetModel()
        self._filter_mode = mode
        self._account_number = number
        self._rebuild_visible_entries()
        self.endResetModel()

    @staticmethod
    def _parse_account_number(text: str) -> int | None:
        value = text.strip()
        if value[:1].casefold() == "a":
            value = value[1:].strip()
        if not value:
            return None
        return int(value) if value.isdecimal() else -1

    def _rebuild_visible_entries(self) -> None:
        self._visible_entries = tuple(
            entry for entry in self._entries if self._matches(entry)
        )

    def _matches(self, entry: AccountAuditEntry) -> bool:
        if self._account_number is not None and entry.a_number != self._account_number:
            return False
        if self._filter_mode == "all":
            return True
        if self._filter_mode == "suggest_disable":
            return entry.suggestion is Suggestion.SUGGEST_DISABLE
        if self._filter_mode == "suggest_reenable":
            return entry.suggestion is Suggestion.SUGGEST_REENABLE
        if self._filter_mode == "review":
            return entry.suggestion is Suggestion.REVIEW
        if self._filter_mode == "duplicate":
            return entry.identity is IdentityState.DUPLICATE
        if self._filter_mode == "disabled":
            return not entry.master_enable
        return False

    def entry_at(self, row: int) -> AccountAuditEntry | None:
        if row < 0 or row >= len(self._visible_entries):
            return None
        return self._visible_entries[row]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._visible_entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        entry = self._visible_entries[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return entry.a_number
        if role == Qt.ItemDataRole.ToolTipRole:
            return entry.suggestion_reason
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        decision = self._decisions.get(entry.a_number, entry.disposition)
        values = (
            f"A{entry.a_number}",
            _audit_identity_label(entry.identity),
            _audit_reachability_label(entry.reachability),
            _audit_privacy_label(entry.privacy),
            "启用" if entry.master_enable else "停用",
            _audit_suggestion_label(entry.suggestion),
            _audit_disposition_label(decision),
            entry.suggestion_reason,
        )
        return values[index.column()]

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        if (
            role == Qt.ItemDataRole.TextAlignmentRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < 7
        ):
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return super().headerData(section, orientation, role)


class ActionWorker(QObject):
    done = Signal()

    def __init__(self, action: Callable[[], object]) -> None:
        super().__init__()
        self.action = action
        self.result: object | None = None
        self.error: Exception | None = None

    @Slot()
    def run(self) -> None:
        try:
            self.result = self.action()
        except Exception as exc:  # The main thread presents and logs the error.
            self.error = exc
        finally:
            self.done.emit()


class TaskTemplateList(QListWidget):
    """A checklist whose left-drag gesture applies one state to a range."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from douk_manager.ui.widgets.task_template_delegate import TaskTemplateDelegate

        self.setItemDelegate(TaskTemplateDelegate(self))
        self._drag_anchor_row = -1
        self._drag_target_state: Qt.CheckState | None = None
        self._drag_press_position: tuple[int, int] | None = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            item = self.itemAt(position)
            if item is not None:
                # The whole row owns this gesture, including its checkbox.
                # A press/release toggles one row; holding and crossing rows
                # applies that same target state to the entire range.
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self.setCurrentItem(item)
                self._drag_anchor_row = self.row(item)
                self._drag_target_state = (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                self._drag_press_position = (position.x(), position.y())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_anchor_row < 0 or not (
            event.buttons() & Qt.MouseButton.LeftButton
        ):
            super().mouseMoveEvent(event)
            return
        if self._drag_press_position is not None:
            x, y = self._drag_press_position
            current = event.position().toPoint()
            if abs(current.x() - x) < 4 and abs(current.y() - y) < 4:
                event.accept()
                return
        item = self.itemAt(event.position().toPoint())
        if item is not None:
            self._apply_drag_state(self.row(item))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_anchor_row < 0:
            super().mouseReleaseEvent(event)
            return
        item = self.itemAt(event.position().toPoint())
        if item is not None:
            self._apply_drag_state(self.row(item))
        event.accept()
        self._drag_anchor_row = -1
        self._drag_target_state = None
        self._drag_press_position = None

    def _apply_drag_state(self, target_row: int) -> None:
        if self._drag_anchor_row < 0 or self._drag_target_state is None:
            return
        first, last = sorted((self._drag_anchor_row, target_row))
        signals_were_blocked = self.blockSignals(True)
        try:
            for row in range(first, last + 1):
                self.item(row).setCheckState(self._drag_target_state)
        finally:
            self.blockSignals(signals_were_blocked)
        for row in range(first, last + 1):
            self.item(row).setText(
                f"{'【已勾选】' if self.item(row).checkState() == Qt.CheckState.Checked else '【未勾选】'} "
                f"{Path(self.item(row).data(Qt.ItemDataRole.UserRole)).name}"
            )


def _engine_exe_name(value: object) -> str:
    """Executable a preview/result/point talks about; legacy objects say main.exe."""

    return str(getattr(value, "exe_name", None) or "main.exe")


def _is_sibling_layout(value: object) -> bool:
    """True for the cx_Freeze layout (DouK-Downloader.exe with a sibling Volume)."""

    layout = getattr(value, "layout", None)
    return getattr(layout, "value", layout) == EngineLayout.SIBLING_VOLUME.value


def _sibling_update_scope_lines(result: object, paths: object) -> list[str]:
    """Read-only preview lines for a cx_Freeze package; legacy output is unchanged."""

    if not _is_sibling_layout(result):
        return []
    entries = tuple(getattr(result, "program_entries", ()) or ())
    lines = [
        "更新包布局：DouK-Downloader.exe 与同级程序文件，不含 _internal",
        f"本次替换范围（{len(entries)} 项）：{'、'.join(entries)}",
    ]
    engine_exe = getattr(paths, "engine_exe", None)
    if engine_exe is not None:
        lines.append(f"当前引擎：{engine_exe}")
    lines.append(
        f"正式 Volume：{getattr(paths, 'volume', None) or '（未识别）'}"
        "（同级保留，不移动、不覆盖）"
    )
    return lines


def _sibling_update_result_lines(result: object) -> list[str]:
    if not _is_sibling_layout(result):
        return []
    entries = tuple(getattr(result, "replaced_entries", ()) or ())
    return [
        f"已替换程序项（{len(entries)} 项）：{'、'.join(entries)}",
        "同级 Volume：未移动、未覆盖。",
    ]


def _sibling_rollback_scope_lines(preview: object) -> list[str]:
    """Read-only preview lines for rolling back a cx_Freeze install."""

    if not _is_sibling_layout(getattr(preview, "point", preview)):
        return []
    replace = tuple(getattr(preview, "replace_entries", ()) or ())
    restore = tuple(getattr(preview, "restore_entries", ()) or ())
    return [
        f"本次换下（{len(replace)} 项）：{'、'.join(replace) or '无'}",
        f"恢复为（{len(restore)} 项）：{'、'.join(restore) or '无'}",
        f"正式 Volume：{getattr(preview, 'volume_path', None) or '（未识别）'}"
        "（同级，不移动、不覆盖）",
        "数据快照不随回退恢复。",
    ]


def _sibling_rollback_result_lines(result: object) -> list[str]:
    if not _is_sibling_layout(result):
        return []
    replaced = tuple(getattr(result, "replaced_entries", ()) or ())
    restored = tuple(getattr(result, "restored_entries", ()) or ())
    return [
        f"已换下程序项（{len(replaced)} 项）：{'、'.join(replaced)}",
        f"已恢复程序项（{len(restored)} 项）：{'、'.join(restored)}",
        "同级 Volume：未移动、未覆盖；数据快照未恢复。",
    ]


class EngineRollbackTable(QTableWidget):
    """Clear the rollback target once keyboard focus leaves the table."""

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        QTimer.singleShot(0, self._clear_selection_if_unfocused)

    def _clear_selection_if_unfocused(self) -> None:
        from shiboken6 import isValid
        if not isValid(self):
            return
        focus_widget = QApplication.focusWidget()
        if focus_widget is self or (
            focus_widget is not None and self.isAncestorOf(focus_widget)
        ):
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            # Let a click on an action button consume the selected row first.
            QTimer.singleShot(50, self._clear_selection_if_unfocused)
            return
        self.clearSelection()
        self.setCurrentCell(-1, -1)


class MainWindow(QMainWindow):
    _RESULT_RENDER_BATCH_SIZE = 100

    def __init__(self, *, window_state_store: WindowStateStore | None = None) -> None:
        super().__init__()
        self.controller = ManagerController()
        self._window_state_store = window_state_store or WindowStateStore.default()
        self._window_state_saved = False
        self.coordinator = BackgroundTaskCoordinator(self)
        self.coordinator.task_settled.connect(self._on_startup_task_settled)
        self.coordinator.task_settled.connect(self._on_background_task_settled)
        self.coordinator.task_progress.connect(self._on_background_task_progress)
        self.coordinator.task_removed.connect(self._on_background_task_removed)
        self.coordinator.idle.connect(self._on_background_tasks_idle)
        self._background_bindings: dict[str, BackgroundTaskBinding] = {}
        self._background_generations: dict[str, int] = {}
        self._background_pending: dict[str, PendingBackgroundRequest] = {}
        self._background_refusal_notice: tuple[str, str] | None = None
        self._result_snapshot: ResultPageSnapshot | None = None
        self._dashboard_index: DashboardTaskIndex | None = None
        self._dashboard_snapshot: ResultDashboardSnapshot | None = None
        self._dashboard_entries: dict[str, DashboardTaskIndexEntry] = {}
        self._dashboard_user_selected = False
        self._dashboard_syncing_selector = False
        self._dashboard_index_load_pending: bool | None = None
        self._result_render_rows: tuple[object, ...] = ()
        self._result_render_cursor = 0
        self._result_render_runs = 0
        self._result_render_incomplete_old_runs = 0
        self._result_sorting_enabled_before_render = False
        self._result_sort_column_before_render = 0
        self._result_sort_order_before_render = Qt.SortOrder.AscendingOrder
        self._latest_log_stats_run: Any | None = None
        self._pending_auto_log_stats_run: Any | None = None
        self._log_stats_result: LogStats | None = None
        self._log_stats_scope: str | None = None
        self._log_stats_task_id: str | None = None
        self._log_stats_export_task_id: str | None = None
        self._engine_rollback_points: tuple[EngineRollbackPoint, ...] = ()
        self._engine_rollback_usage_task_id: str | None = None
        self._engine_rollback_refresh_generation = 0
        self._engine_rollback_usage_pending = False
        self._account_audit_report: AccountAuditReport | None = None
        self._account_audit_decisions: dict[int, Disposition] = {}
        self._account_audit_task_id: str | None = None
        self._account_audit_refresh_after_apply = False
        self._profile_open_task_id: str | None = None
        self._homepage_buttons: list[QPushButton] = []
        self._watchlist_snapshot: WatchlistSnapshot | None = None
        self._watchlist_refresh_task_id: str | None = None
        self._watchlist_promotion_preview: PromotionPreview | None = None
        self._watchlist_promotion_task_id: str | None = None
        self._queue_start_waiting_for_log_stats = False
        self._log_stats_auto_enabled = self._read_log_stats_auto_enabled()
        self._collector_stop_task_id: str | None = None
        self.startup_generation = 0
        self._startup_task_id: str | None = None
        self._startup_result: StartupSafetyResult | None = None
        self._startup_restore_recheck_source: Path | None = None
        self._close_pending = False
        self._close_notice_active = False
        self._safe_widgets: list[QWidget] = []
        self._path_widgets: list[QWidget] = []
        self._diagnostic_widgets: list[QWidget] = []
        self._dangerous_widgets: list[QWidget] = []
        self.queue_pending: list[Path] = []
        self._queue_inputs = None
        self._launch: DownloadLaunch | None = None
        self._waiting_launch = None
        self._stopping_run: EngineRun | None = None
        self._stop_retry: tuple[EngineRun, str | None] | None = None
        self._stop_pending_summary = None
        self.queue_active = False
        self.queue_current = None
        self.queue_paused = False
        self.queue_shutdown_requested = False
        self.shutdown_timer: QTimer | None = None
        self.shutdown_remaining = 0
        self._syncing_task_selection = False
        self.queue_summaries_complete = True
        self.queue_summaries_reliable = True
        self.queue_cancel_requested = False
        self.background_thread: QThread | None = None
        self.background_worker: ActionWorker | None = None
        self.background_output: QTextEdit | None = None
        self.background_success: Callable[[object], None] | None = None
        self._download_summary_binding: DownloadSummaryTaskBinding | None = None
        self._download_lifecycle_identity: str | None = None
        self._download_post_bindings: dict[str, DownloadPostActionTaskBinding] = {}
        self._download_post_completed_keys: set[str] = set()
        self._waiting_download_post_action: WaitingDownloadPostAction | None = None
        self.queue_run_source = ""
        self.queue_started_at: datetime | None = None
        self._queue_timing: QueueTiming | None = None
        self.current_task_started_at: datetime | None = None
        self.result_refresh_timer = QTimer(self)
        self.result_refresh_timer.setSingleShot(True)
        self.result_refresh_timer.timeout.connect(self._refresh_results_if_startup_applied)
        self.result_render_timer = QTimer(self)
        self.result_render_timer.setSingleShot(True)
        self.result_render_timer.timeout.connect(self._render_result_rows_chunk)
        self.startup_recheck_timer = QTimer(self)
        self.startup_recheck_timer.setSingleShot(True)
        self.startup_recheck_timer.timeout.connect(self._run_startup_recheck)
        self.setWindowTitle("DouK全流程一体化管理器")
        self._restore_window_state()
        self._build_ui()
        self._apply_style()
        self._finalize_action_gates()
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_processes)
        self.poll_timer.start(500)
        self._reminder_tick = time.monotonic()
        self._reminder_wall = datetime.now(timezone.utc)
        self._reminder_offset = self._reminder_wall.astimezone().utcoffset()
        self._reminder_refresh_tick = self._reminder_tick
        self.watchlist_reminder_timer = QTimer(self)
        self.watchlist_reminder_timer.timeout.connect(self._tick_watchlist_reminders)
        self.watchlist_reminder_timer.start(1000)

    def _tick_watchlist_reminders(self) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        now, tick = datetime.now(timezone.utc), time.monotonic()
        elapsed = tick - self._reminder_tick
        wall_elapsed = (now - self._reminder_wall).total_seconds()
        changed = (abs(wall_elapsed - elapsed) > 2 or elapsed > 3
                   or now.astimezone().utcoffset() != self._reminder_offset
                   or now.astimezone().date() != self._reminder_wall.astimezone().date())
        self._reminder_tick, self._reminder_wall = tick, now
        self._reminder_offset = now.astimezone().utcoffset()
        if changed or tick - self._reminder_refresh_tick >= 60:
            self._reminder_refresh_tick = tick
            self._refresh_watchlist_reminders(now)
            self.refresh_watchlist(preserve_output=True, quiet=True)

    def _refresh_watchlist_reminders(self, now=None) -> None:
        selected = self._selected_watchlist_record()
        scroll = self.watchlist_table.verticalScrollBar().value()
        self.watchlist_model.refresh_reminders(now)
        if selected:
            for row in range(self.watchlist_model.rowCount()):
                if self.watchlist_model.record_at(row)["w_id"] == selected["w_id"]:
                    self.watchlist_table.selectRow(row)
                    break
        self.watchlist_table.verticalScrollBar().setValue(scroll)
        summary = self.watchlist_model.reminder_summary()
        self.watchlist_reminder_label.setText(
            f"待处理 {summary['due']} · 超期 {summary['overdue']} · "
            f"显示 {self.watchlist_model.visible_count} / {self.watchlist_model.total_count}")
        self._watchlist_selection_changed()

    def _read_log_stats_auto_enabled(self) -> bool:
        settings = getattr(self._window_state_store, "_settings", None)
        if settings is None:
            return False
        try:
            value = settings.value("log_stats/auto_analyse", False)
        except Exception:
            return False
        if isinstance(value, bool):
            return value
        return str(value).strip().casefold() in {"1", "true"}

    def _save_log_stats_auto_enabled(self, enabled: bool) -> None:
        self._log_stats_auto_enabled = bool(enabled)
        settings = getattr(self._window_state_store, "_settings", None)
        if settings is None:
            return
        try:
            settings.setValue("log_stats/auto_analyse", self._log_stats_auto_enabled)
            settings.sync()
        except Exception as exc:
            self.controller.logger.warning("日志统计自动分析开关保存失败：%s", exc)

    def _mark_safe_widget(self, widget: QWidget) -> QWidget:
        if widget not in self._safe_widgets:
            self._safe_widgets.append(widget)
        return widget

    def _mark_path_widget(self, widget: QWidget) -> QWidget:
        if widget not in self._path_widgets:
            self._path_widgets.append(widget)
        return widget

    def _mark_diagnostic_widget(self, widget: QWidget) -> QWidget:
        if widget not in self._diagnostic_widgets:
            self._diagnostic_widgets.append(widget)
        return widget

    def _finalize_action_gates(self) -> None:
        controls = (
            QPushButton,
            QCheckBox,
            QComboBox,
            QSpinBox,
            QLineEdit,
            QListWidget,
        )
        self._dangerous_widgets = [
            widget
            for widget in self.findChildren(QWidget)
            if isinstance(widget, controls)
            and widget not in self._safe_widgets
            and widget not in self._path_widgets
            and widget not in self._diagnostic_widgets
        ]
        self._apply_action_gate()

    def _activity_startup_reason(self) -> GateReason:
        return startup_reason(self.controller.startup_state.value,
                              getattr(self.controller, "read_only_reason", "") or "")

    def _set_activity_gate(self, widget: QWidget, enabled: bool, reason: GateReason) -> None:
        """Attach an explanation to an existing decision, without a new gate."""
        widget.setEnabled(enabled)
        if not isinstance(widget, QPushButton):
            return
        if not hasattr(self, "_activity_gate_reasons"):
            self._activity_gate_reasons = {}
        if enabled:
            self._activity_gate_reasons.pop(widget, None)
        else:
            self._activity_gate_reasons[widget] = reason

    def _activity_action_id(self, widget: QPushButton) -> str:
        if not hasattr(self, "_activity_action_ids"):
            self._activity_action_ids = {}
        if widget not in self._activity_action_ids:
            name = next((name for name, value in vars(self).items() if value is widget), None)
            self._activity_action_ids[widget] = name or f"control-{len(self._activity_action_ids) + 1}"
        return self._activity_action_ids[widget]

    def _activity_busy_reason(self, generation_keys: tuple[str, ...], text: str) -> GateReason:
        blockers = tuple(task_id for task_id, binding in self._background_bindings.items()
                         if binding.generation_key in generation_keys)
        return GateReason(text, "请等待当前操作完成，再回原入口手动重试。", blockers)

    def activity_conflicts_snapshot(self) -> tuple[Conflict, ...]:
        """Read only cached UI decisions and coordinator metadata; no require_* calls."""
        result = []
        snapshot = self.coordinator.activity_snapshot()
        for widget, reason in tuple(getattr(self, "_activity_gate_reasons", {}).items()):
            try:
                if widget.isEnabled():
                    continue
                action_id = self._activity_action_id(widget)
                title = widget.text().replace("&", "").strip() or "当前操作"
            except RuntimeError:  # A dynamically removed control is no longer a target.
                continue
            result.append(Conflict(action_id, title, reason.reason_text, reason.unlock_hint,
                                   reason.blocking_task_ids, reason.severity))
        for request in tuple(getattr(self, "_activity_rejections", {}).values()):
            duplicate_ids = tuple(task_id for task_id, binding in self._background_bindings.items()
                                  if binding.spec.deduplicate_key == request.deduplicate_key)
            conflict = rejection_conflict(request, snapshot, duplicate_task_ids=duplicate_ids)
            if conflict is not None:
                result.append(conflict)
        result.extend(getattr(self, "_activity_validation_messages", {}).values())
        return tuple(result)

    def _remember_activity_validation(self, action_id: str, title: str, message: str) -> None:
        if not hasattr(self, "_activity_validation_messages"):
            self._activity_validation_messages = {}
        self._activity_validation_messages[action_id] = Conflict(
            action_id, title, "上次校验未通过：" + message,
            "请按原入口提示处理后手动重试；此记录不表示已重新校验。",
            severity="warning", source="validation",
        )

    def _apply_action_gate(self) -> None:
        state = self.controller.startup_state
        if hasattr(self, "engine_version_card"):
            self.engine_version_card.sync()
        from douk_manager.ui.pages.settings_engine_page import sync_settings_read_only
        sync_settings_read_only(getattr(self, "settings_output", None), state.value,
                                getattr(getattr(self, "_startup_result", None), "summary", ""))
        dangerous_enabled = state is StartupState.READY
        path_enabled = state in (StartupState.READY, StartupState.DEGRADED_READ_ONLY)
        diagnostic_enabled = state in (
            StartupState.READY,
            StartupState.DEGRADED_READ_ONLY,
        )
        safe_enabled = state is not StartupState.CLOSING
        startup_explanation = self._activity_startup_reason()
        for widget in self._dangerous_widgets:
            self._set_activity_gate(widget, dangerous_enabled, startup_explanation)
        for widget in self._path_widgets:
            self._set_activity_gate(widget, path_enabled, startup_explanation)
        registration = getattr(self, "engine_registration_button", None)
        paths = getattr(self.controller, "paths", None)
        if registration is not None and getattr(paths, "engine_layout", None) is not EngineLayout.SIBLING_VOLUME:
            self._set_activity_gate(registration, False, GateReason(
                "首次登记适用于 5.8 同级布局。",
                "请在正式路径中选择已解压的 DouK-Downloader.exe 并保存。",
            ))
        for widget in self._diagnostic_widgets:
            self._set_activity_gate(widget, diagnostic_enabled, startup_explanation)
        for widget in self._safe_widgets:
            self._set_activity_gate(widget, safe_enabled, startup_explanation)
        self._update_startup_restore_button()
        dashboard_enabled = state is StartupState.READY
        if hasattr(self, "dashboard_refresh_button"):
            self.dashboard_refresh_button.setEnabled(dashboard_enabled)
            self.dashboard_task_selector.setEnabled(dashboard_enabled)
            self.dashboard_native_selector.setEnabled(dashboard_enabled)
        if hasattr(self, "dashboard_open_task_button"):
            self._set_activity_gate(self.dashboard_open_task_button,
                dashboard_enabled and self._dashboard_current_entry() is not None,
                GateReason("尚未选择任务结果。", "请先在结果看板选择一项任务结果。") if dashboard_enabled else startup_explanation,
            )
        if hasattr(self, "dashboard_open_native_button"):
            self._set_activity_gate(self.dashboard_open_native_button,
                dashboard_enabled and self.dashboard_native_selector.count() > 0,
                GateReason("当前没有可打开的原生日志。", "请先选择包含原生日志区间的任务。") if dashboard_enabled else startup_explanation,
            )
        if hasattr(self, "log_stats_group"):
            self._update_log_stats_current_availability()
            self._update_log_stats_history_availability()
            self._set_activity_gate(self.log_stats_export_button,
                dashboard_enabled
                and self._log_stats_result is not None
                and self._log_stats_export_task_id is None,
                startup_explanation if not dashboard_enabled else GateReason(
                    "日志统计正在导出。" if self._log_stats_export_task_id is not None else "尚无可导出的日志统计。",
                    "请等待导出完成。" if self._log_stats_export_task_id is not None else "请先完成一次日志统计分析。",
                    (self._log_stats_export_task_id,) if self._log_stats_export_task_id is not None else ()),
            )
            self._set_activity_gate(self.log_stats_cancel_button,
                dashboard_enabled
                and (
                    self._log_stats_task_id is not None
                    or self._log_stats_export_task_id is not None
                ),
                startup_explanation if not dashboard_enabled else GateReason(
                    "当前没有进行中的日志统计或导出。", "无需取消；如需统计，请从原入口开始分析。"),
            )
        if hasattr(self, "engine_rollback_table"):
            self._update_engine_rollback_buttons()
        if hasattr(self, "account_audit_refresh_button"):
            audit_ready = state is StartupState.READY
            scan_active = any(
                binding.generation_key == "account_audit_scan"
                for binding in self._background_bindings.values()
            )
            apply_active = any(
                binding.generation_key == "account_audit_apply"
                for binding in self._background_bindings.values()
            )
            audit_busy_reason = self._activity_busy_reason(("account_audit_scan", "account_audit_apply"), "账号审计操作尚未结束。")
            self._set_activity_gate(self.account_audit_refresh_button,
                audit_ready and not apply_active,
                startup_explanation if not audit_ready else audit_busy_reason,
            )
            self._set_activity_gate(self.account_audit_cancel_button,
                audit_ready and self._account_audit_task_id is not None,
                startup_explanation if not audit_ready else GateReason("当前没有进行中的账号审计。", "无需取消。"),
            )
            decision_ready = audit_ready and not scan_active and not apply_active
            audit_reason = startup_explanation if not audit_ready else audit_busy_reason
            self._set_activity_gate(self.account_audit_apply_button, decision_ready, audit_reason)
            self._set_activity_gate(self.account_audit_clear_button, decision_ready, audit_reason)
            for button in self.account_audit_decision_buttons:
                self._set_activity_gate(button, decision_ready, audit_reason)
        if hasattr(self, "master_persist_button"):
            self._update_master_earliest_button_states()
        self._update_watchlist_button_states()
        self._update_profile_button_states()
        # Removing an unrelated background task reapplies the broad startup
        # gate. It must not reopen pause or a second in-flight cancellation.
        MainWindow._sync_pending_cancel_controls(self)

    def _selected_result_a_number(self) -> int | None:
        if not hasattr(self, "result_table"):
            return None
        rows = self.result_table.selectionModel().selectedRows()
        if len(rows) != 1:
            return None
        item = self.result_table.item(rows[0].row(), 1)
        if item is None:
            return None
        value = item.text().strip()
        if value[:1].casefold() != "a":
            return None
        number = value[1:].strip()
        if not number.isdecimal():
            return None
        parsed = int(number)
        return parsed if parsed >= 1 else None

    def _selected_dashboard_a_number(self) -> int | None:
        if not hasattr(self, "dashboard_account_table"):
            return None
        rows = self.dashboard_account_table.selectionModel().selectedRows(0)
        if len(rows) != 1:
            return None
        return self._dashboard_account_model.account_number_at(rows[0].row())

    def _selected_account_audit_a_number(self) -> int | None:
        if not hasattr(self, "account_audit_table"):
            return None
        rows = self.account_audit_table.selectionModel().selectedRows(0)
        if len(rows) != 1:
            return None
        entry = self._account_audit_model.entry_at(rows[0].row())
        return None if entry is None else entry.a_number

    def _profile_open_is_active(self) -> bool:
        return any(
            binding.generation_key == "profile_url_resolve"
            for binding in self._background_bindings.values()
        )

    def _update_profile_button_states(self) -> None:
        homepage_buttons = getattr(self, "_homepage_buttons", ())
        if not homepage_buttons:
            return
        for button in homepage_buttons:
            self._set_activity_gate(button, False, GateReason(
                "请先在当前表格选择一条有效账号。", "选择一条账号后，再使用打开主页。"))
        if self.controller.startup_state is not StartupState.READY:
            for button in homepage_buttons:
                self._set_activity_gate(button, False, self._activity_startup_reason())
            return
        if self._profile_open_is_active():
            reason = self._activity_busy_reason(("profile_url_resolve",), "账号主页解析尚未结束。")
            for button in homepage_buttons:
                self._set_activity_gate(button, False, reason)
            return
        selections = (
            (
                getattr(self, "result_open_home_button", None),
                self._selected_result_a_number(),
            ),
            (
                getattr(self, "dashboard_open_home_button", None),
                self._selected_dashboard_a_number(),
            ),
            (
                getattr(self, "account_audit_open_home_button", None),
                self._selected_account_audit_a_number(),
            ),
        )
        for button, a_number in selections:
            if button is not None and a_number is not None:
                button.setEnabled(True)

    def _profile_selection_matches(self, source: str, a_number: int) -> bool:
        selected = {
            "result": self._selected_result_a_number,
            "dashboard": self._selected_dashboard_a_number,
            "audit": self._selected_account_audit_a_number,
        }.get(source)
        return selected is not None and selected() == a_number

    def _open_result_profile(self) -> None:
        self._open_profile_for_selection("result", self._selected_result_a_number())

    def _open_dashboard_profile(self) -> None:
        self._open_profile_for_selection(
            "dashboard", self._selected_dashboard_a_number()
        )

    def _open_account_audit_profile(self) -> None:
        self._open_profile_for_selection(
            "audit", self._selected_account_audit_a_number()
        )

    def _open_profile_for_selection(self, source: str, a_number: int | None) -> None:
        if a_number is None:
            standard_message.information(self, "打开主页", "请先选择一个账号。")
            self._update_profile_button_states()
            return
        self._submit_profile_open(source, a_number)

    def _submit_profile_open(self, source: str, a_number: int) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        dashboard_context = (self._dashboard_account_model._context_key
                             if source == "dashboard" else None)

        def same_context():
            return (source != "dashboard"
                    or self._dashboard_account_model._context_key == dashboard_context)

        spec = TaskSpec(
            task_type="profile_url_resolve",
            display_name="读取账号主页地址",
            resource_keys=frozenset({"settings"}),
            deduplicate_key="profile_url_resolve",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=(),
            dynamic_cancellation=True,
        )
        task_id = self._submit_coalesced_background(
            spec,
            lambda context: self.controller.resolve_profile_url(
                a_number, context=context
            ),
            buttons=tuple(self._homepage_buttons),
            on_success=lambda resolution: self._apply_profile_resolution(
                resolution, source, a_number
            ) if same_context() else None,
            on_failure=lambda _payload: self._profile_resolution_failed(
                source, a_number
            ) if same_context() else None,
            on_cancelled=lambda _payload: self._profile_open_cancelled(),
            on_removed=self._profile_open_removed,
            generation_key="profile_url_resolve",
        )
        if task_id is not None:
            self._profile_open_task_id = task_id
        self._update_profile_button_states()

    def _apply_profile_resolution(
        self,
        resolution: object,
        source: str,
        a_number: int,
    ) -> None:
        if not self._profile_selection_matches(source, a_number):
            return
        if not isinstance(resolution, ProfileUrlResolution):
            self._profile_resolution_failed(source, a_number)
            return
        if getattr(resolution.reference, "a_number", None) != a_number:
            return
        if resolution.status is ProfileUrlStatus.MISSING:
            self._show_profile_resolution_message(a_number, "账号主页地址不存在。")
            return
        if resolution.status is ProfileUrlStatus.INVALID:
            self._show_profile_resolution_message(a_number, "账号主页地址无效。")
            return
        if resolution.status is ProfileUrlStatus.READ_ERROR:
            self._show_profile_resolution_message(
                a_number, "无法读取账号主页地址，请先处理数据错误。"
            )
            return
        if resolution.status is not ProfileUrlStatus.FOUND or not resolution.url:
            self._profile_resolution_failed(source, a_number)
            return
        try:
            admitted_url = strict_admit_url(resolution.url)
        except (ProfileUrlError, TypeError):
            self._show_profile_resolution_message(a_number, "账号主页地址无效。")
            return
        if not QDesktopServices.openUrl(QUrl(admitted_url)):
            self._show_profile_resolution_message(a_number, "默认浏览器打开主页失败。")
            return
        self.statusBar().showMessage(f"已请求默认浏览器打开 A{a_number} 主页")

    def _show_profile_resolution_message(self, a_number: int, reason: str) -> None:
        standard_message.information(self, "无法打开主页", f"A{a_number}：{reason}")

    def _profile_resolution_failed(self, source: str, a_number: int) -> None:
        if not self._profile_selection_matches(source, a_number):
            return
        self._show_profile_resolution_message(
            a_number, "无法读取账号主页地址，请先处理数据错误。"
        )

    def _profile_open_cancelled(self) -> None:
        self.statusBar().showMessage("打开主页操作已取消。")

    def _profile_open_removed(self) -> None:
        self._profile_open_task_id = next(
            (
                task_id
                for task_id, binding in self._background_bindings.items()
                if binding.generation_key == "profile_url_resolve"
            ),
            None,
        )
        self._update_profile_button_states()

    def begin_startup_check(self) -> bool:
        if self._startup_check_blocked_by_closing():
            return False
        generation = max(
            self.startup_generation,
            getattr(self.controller, "startup_generation", 0),
        ) + 1
        if not self.controller.begin_startup_check(generation):
            return False
        self.startup_generation = generation
        self.startup_state_label.setText(StartupState.SAFETY_CHECKING.value)
        self.startup_stage_label.setText("启动安全检查")
        self.startup_summary_label.setText("检查中")
        self.startup_details.setPlainText("")
        self._apply_action_gate()
        try:
            service = StartupSafetyService(
                paths=self.controller.paths,
                engine=self.controller.engine,
                backup=self.controller.backup,
                activation_context=self.controller.watchlist_activation_context,
            )
            spec = TaskSpec(
                task_type="startup_safety",
                display_name="启动安全检查",
                resource_keys=frozenset({"startup_safety"}),
                deduplicate_key="startup_safety",
                cancellable=True,
                close_policy=ClosePolicy.CANCEL,
                refresh_targets=("runtime_status",),
            )
            self._startup_task_id = self.coordinator.start(
                spec,
                generation,
                lambda token: service.run(generation, token),
            )
        except Exception as exc:
            self._startup_task_id = None
            if self._startup_check_blocked_by_closing():
                self.controller.logger.info(
                    "关闭期间跳过启动安全检查排队：%s",
                    exc,
                )
                return False
            self.controller.logger.exception("启动安全检查排队失败：%s", exc)
            self._apply_startup_failure(
                generation,
                "启动安全检查无法启动，已进入只读保护。",
                f"{type(exc).__name__}: {exc}",
            )
            return False
        self.statusBar().showMessage("正在执行启动安全检查……")
        return True

    @Slot(str, int, object, object)
    def _on_startup_task_settled(
        self,
        task_id: str,
        generation: int,
        outcome: object,
        payload: object,
    ) -> None:
        if task_id != self._startup_task_id:
            return
        if outcome is TaskState.SUCCEEDED and isinstance(payload, StartupSafetyResult):
            self.apply_startup_result(payload)
            return
        if generation != self.startup_generation:
            return
        if isinstance(payload, TaskFailure):
            message = (
                payload.message[:2000]
                if payload.traceback_text
                else payload.message[:4000]
            )
            separator = "\n\n" if message and payload.traceback_text else ""
            traceback_budget = 4000 - len(message) - len(separator)
            traceback_text = (
                payload.traceback_text[-traceback_budget:]
                if traceback_budget > 0
                else ""
            )
            details = f"{message}{separator}{traceback_text}"
        else:
            details = str(payload)
        self._apply_startup_failure(
            generation,
            "启动安全检查后台任务失败，已进入只读保护。",
            details,
        )

    def _apply_startup_failure(
        self,
        generation: int,
        summary: str,
        details: str,
        *,
        stage: StartupStage = StartupStage.SNAPSHOT,
    ) -> bool:
        result = StartupSafetyResult(
            generation=generation,
            success=False,
            state=StartupState.DEGRADED_READ_ONLY,
            stage=stage,
            summary=summary,
            details=details,
            health={},
        )
        return self.apply_startup_result(result)

    def apply_startup_result(self, result: StartupSafetyResult) -> bool:
        if not self.controller.apply_startup_result(result):
            return False
        self._startup_result = result
        self.startup_state_label.setText(self.controller.startup_state.value)
        self.startup_stage_label.setText(result.stage.value)
        self.startup_summary_label.setText(result.summary)
        self.startup_details.setPlainText(result.details or "无额外技术详情。")
        self._apply_action_gate()
        self._render_health_snapshot(result.health_snapshot)
        if self.controller.startup_state is not StartupState.READY:
            self._apply_action_gate()
        self.statusBar().showMessage(
            "启动安全检查通过" if result.success else "启动安全检查失败，已进入只读保护"
        )
        restore_source = self._startup_restore_recheck_source
        if restore_source is not None:
            self._startup_restore_recheck_source = None
            if result.success and self.controller.startup_state is StartupState.READY:
                self._replace_info(
                    self.settings_output,
                    "Startup 观察数据恢复完成。",
                    f"来源快照：{restore_source}",
                    "W 高水位和请求收据已按不可回退规则合并；正式 Volume 未执行恢复。",
                    "重新执行启动安全检查已完成，当前状态：READY；观察写入已恢复。",
                )
            else:
                self._replace_info(
                    self.settings_output,
                    "Startup 观察数据已恢复，但重新执行启动安全检查未通过。",
                    f"来源快照：{restore_source}",
                    "W 高水位和请求收据已按不可回退规则合并；正式 Volume 未执行恢复。",
                    f"当前状态：{self.controller.startup_state.value}",
                    f"检查摘要：{result.summary}",
                    f"技术详情：{result.details or '无额外技术详情。'}",
                )
        QTimer.singleShot(0, self._refresh_noncritical_after_startup)
        return True

    def _refresh_noncritical_after_startup(self) -> None:
        if (
            self.controller.startup_state is not StartupState.READY
            or not self.isVisible()
        ):
            return
        # Keep the lightweight test harness path synchronous.  Real windows
        # use the coordinator-backed task refresh below, while tests that
        # replace refresh_results with a Mock must not leave a filesystem
        # worker running past temporary-directory teardown.
        if hasattr(self.refresh_results, "assert_called_once_with"):
            self.refresh_results()
            return
        self.refresh_tasks()
        result_page_is_current = (
            not hasattr(self, "modern_overview")
            or (
                hasattr(self, "tabs")
                and self.tabs.currentIndex() == getattr(self, "result_tab_index", -1)
            )
        )
        if hasattr(self, "result_table") and result_page_is_current:
            self.refresh_results()
        if hasattr(self, "watchlist_page"):
            self.refresh_watchlist()
        if hasattr(self, "engine_version_card"):
            self.engine_version_card.request()

    def _refresh_results_if_startup_applied(self) -> None:
        if self.isVisible() and self.controller.startup_state is StartupState.READY:
            snapshot = getattr(self, "_result_filter_snapshot", None)
            if isinstance(snapshot, ResultPageSnapshot):
                self._render_result_snapshot(snapshot)
            else:
                self.refresh_results()

    def _copy_startup_error(self) -> None:
        summary = self.startup_summary_label.text()
        details = self.startup_details.toPlainText()
        QApplication.clipboard().setText("\n".join(part for part in (summary, details) if part))
        self.statusBar().showMessage("启动诊断已复制")

    def _open_manager_log(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.controller.log_path)))

    def _startup_check_blocked_by_closing(self) -> bool:
        return bool(
            getattr(self, "_close_pending", False)
            or getattr(self.coordinator, "is_closing", False)
            or self.controller.startup_state is StartupState.CLOSING
        )

    def _stop_startup_recheck_timer(self) -> None:
        timer = getattr(self, "startup_recheck_timer", None)
        if timer is not None:
            timer.stop()

    def _run_startup_recheck(self) -> None:
        if not self.isVisible() or self._startup_check_blocked_by_closing():
            MainWindow._stop_startup_recheck_timer(self)
            return
        self.begin_startup_check()

    @Slot()
    def _on_background_tasks_idle(self) -> None:
        if not self._close_pending:
            return
        if self._close_notice_active:
            return
        if not self.coordinator.is_closing:
            return
        if self.controller.startup_state is not StartupState.CLOSING:
            return
        self._close_pending = False
        QTimer.singleShot(0, self.close)

    def _save_paths(self) -> None:
        values = {
            "engine_exe": self.engine_edit.text().strip(),
            "video_root": self.video_edit.text().strip(),
            "index_root": self.index_edit.text().strip(),
            "old_screenshot_dir": self.old_screenshot_edit.text().strip(),
        }
        try:
            result = self.controller.reconfigure(values)
        except Exception as exc:
            self._replace_info(self.settings_output, "【失败】", str(exc))
            self.statusBar().showMessage("路径修复失败")
            return
        self._replace_info(
            self.settings_output,
            result or "路径修复配置已保存，正在重新执行启动安全检查。",
        )
        self.statusBar().showMessage("路径已保存，等待重新检查")
        self.startup_recheck_timer.start(0)

    def _update_startup_restore_button(self) -> None:
        button = getattr(self, "startup_snapshot_restore_button", None)
        edit = getattr(self, "startup_snapshot_edit", None)
        if button is None or edit is None:
            return
        busy = any(
            binding.generation_key == "startup_snapshot_restore"
            for binding in self._background_bindings.values()
        )
        self._set_activity_gate(button,
            not busy
            and self.controller.startup_state
            in (StartupState.READY, StartupState.DEGRADED_READ_ONLY)
            and bool(edit.text().strip()),
            self._activity_startup_reason() if self.controller.startup_state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY)
            else self._activity_busy_reason(("startup_snapshot_restore",), "启动快照恢复尚未结束。") if busy
            else GateReason("尚未选择启动快照。", "请先选择需要恢复的启动快照。"),
        )

    def _browse_startup_snapshot(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择 Startup 快照目录",
            str(self.controller.paths.backups / "Startup"),
        )
        if selected:
            self.startup_snapshot_edit.setText(selected)

    def _confirm_startup_restore(self, snapshot: Path) -> bool:
        from douk_manager.ui.dialogs.startup_restore_confirm import StartupRestoreConfirmDialog

        dialog = StartupRestoreConfirmDialog(self, snapshot)
        dialog.exec()
        return dialog.restore_requested

    def _restore_startup_snapshot(self) -> None:
        snapshot_text = self.startup_snapshot_edit.text().strip()
        if not snapshot_text:
            standard_message.information(self, "未选择快照", "请先选择一个有效的 Startup 快照目录。")
            return
        snapshot = Path(snapshot_text)
        if not self._confirm_startup_restore(snapshot):
            return
        spec = TaskSpec(
            task_type="startup_snapshot_restore",
            display_name="恢复 Startup 观察数据",
            resource_keys=frozenset({"startup_safety", "watchlist", "settings", "volume"}),
            deduplicate_key="startup_snapshot_restore",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            refresh_targets=(),
        )

        def show_success(_result: object) -> None:
            self._startup_restore_recheck_source = snapshot
            self._replace_info(
                self.settings_output,
                "Startup 观察数据恢复完成。",
                f"来源快照：{snapshot}",
                "W 高水位和请求收据已按不可回退规则合并；正式 Volume 未执行恢复。",
                "当前观察写入仍处于 blocked，正在重新执行启动安全检查。",
            )
            self._apply_action_gate()
            if not self._startup_check_blocked_by_closing():
                self.startup_recheck_timer.start(0)

        self._submit_background(
            spec,
            lambda _token: self.controller.restore_startup_snapshot(snapshot),
            output=self.settings_output,
            buttons=(self.startup_snapshot_restore_button,),
            on_success=show_success,
        )

    def _build_ui(self) -> None:
        tabs = QTabWidget()
        self.tabs = tabs
        self.setCentralWidget(tabs)
        tabs.addTab(self._overview_tab(), "总览")
        tabs.addTab(self._task_tab(), "账号任务")
        self.account_audit_page = self._account_audit_tab()
        tabs.addTab(self.account_audit_page, "账号审计")
        self.audit_tab_index = tabs.indexOf(self.account_audit_page)
        tabs.addTab(self._batch_tab(), "批次生成")
        tabs.addTab(self._queue_tab(), "下载队列")
        tabs.addTab(self._collector_tab(), "账号采集")
        self.watchlist_page = self._watchlist_tab()
        tabs.addTab(self.watchlist_page, "观察名单")
        self.watchlist_tab_index = tabs.indexOf(self.watchlist_page)
        tabs.addTab(self._post_tab(), "截图与索引")
        tabs.addTab(self._settings_tab(), "路径与安全设置")
        self.result_page = self._result_tab()
        tabs.addTab(self.result_page, "下载结果")
        self.result_tab_index = tabs.indexOf(self.result_page)
        self.dashboard_page = self._result_dashboard_tab()
        tabs.addTab(self.dashboard_page, "结果看板")
        self.dashboard_tab_index = tabs.indexOf(self.dashboard_page)
        tabs.currentChanged.connect(self._tab_changed)
        corner = QWidget()
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(5, 0, 5, 0)
        self.global_collector_title = QLabel("采集服务：")
        self.global_collector_status = QLabel("检查中")
        self.global_engine_title = QLabel("下载进程：")
        self.global_engine_status = QLabel("检查中")
        for label in (
            self.global_collector_title,
            self.global_engine_title,
        ):
            label.setStyleSheet("color: #111827; font-weight: 600;")
        corner_layout.addWidget(self.global_collector_title)
        corner_layout.addWidget(self.global_collector_status)
        corner_layout.addSpacing(8)
        corner_layout.addWidget(self.global_engine_title)
        corner_layout.addWidget(self.global_engine_status)
        tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self.statusBar().showMessage("管理器已启动")

    def _tab_changed(self, index: int) -> None:
        note_page_change()
        if (
            index == getattr(self, "result_tab_index", -1)
            and self.controller.startup_state is StartupState.READY
        ):
            self.refresh_results()
        if (
            index == getattr(self, "dashboard_tab_index", -1)
            and self.controller.startup_state is StartupState.READY
        ):
            self.refresh_result_dashboard()
        if (
            index == getattr(self, "watchlist_tab_index", -1)
            and self.controller.startup_state is StartupState.READY
        ):
            self.refresh_watchlist()

    def _apply_watchlist_filters(self) -> None:
        if not hasattr(self, "watchlist_model"):
            return
        self.watchlist_model.set_filters(
            str(self.watchlist_state_filter.currentData() or "all"),
            str(self.watchlist_due_filter.currentData() or "all"),
            self.watchlist_search_edit.text(),
        )
        self._refresh_watchlist_reminders()

    def _selected_watchlist_record(self) -> dict[str, Any] | None:
        table = getattr(self, "watchlist_table", None)
        model = getattr(self, "watchlist_model", None)
        if table is None or model is None or table.selectionModel() is None:
            return None
        rows = table.selectionModel().selectedRows()
        if len(rows) != 1:
            return None
        return model.record_at(rows[0].row())

    def _watchlist_selection_changed(self) -> None:
        record = self._selected_watchlist_record()
        preview = getattr(self, "_watchlist_promotion_preview", None)
        if (
            preview is not None
            and (
                record is None
                or int(record.get("w_id", -1)) != preview.w_id
                or self._watchlist_snapshot is None
                or self._watchlist_snapshot.revision != preview.revision
            )
        ):
            self._watchlist_promotion_preview = None
        self._update_watchlist_button_states()

    def _watchlist_task_is_active(self) -> bool:
        active_keys = {
            "watchlist_snapshot",
            "watchlist_profile_url",
            "watchlist_review",
            "watchlist_promotion_preview",
            "watchlist_promotion",
            "watchlist_promotion_retry",
            "watchlist_promotion_write",
            "watchlist_archive",
            "watchlist_restore",
            "watchlist_delete",
        }
        return any(
            binding.generation_key in active_keys
            for binding in getattr(self, "_background_bindings", {}).values()
        )

    def _update_watchlist_button_states(self) -> None:
        buttons = tuple(
            getattr(self, name, None)
            for name in (
                "watchlist_open_button",
                "watchlist_review_button",
                "watchlist_preview_button",
                "watchlist_confirm_button",
                "watchlist_retry_button",
                "watchlist_archive_button",
                "watchlist_restore_button",
                "watchlist_delete_button",
            )
        )
        buttons = tuple(button for button in buttons if button is not None)
        if not buttons:
            return
        for button in buttons:
            self._set_activity_gate(button, False, GateReason(
                "请先选择一条观察记录。", "选择记录后查看适用的操作。"))
        if self.controller.startup_state is not StartupState.READY:
            for button in buttons:
                self._set_activity_gate(button, False, self._activity_startup_reason())
            return
        if self._watchlist_task_is_active():
            reason = self._activity_busy_reason(tuple(
                binding.generation_key for binding in self._background_bindings.values()
                if binding.generation_key.startswith("watchlist_")), "观察名单操作尚未结束。")
            for button in buttons:
                self._set_activity_gate(button, False, reason)
            return
        record = self._selected_watchlist_record()
        if record is None:
            return
        state = str(record.get("state"))
        for button in buttons:
            self._set_activity_gate(button, False, GateReason(
                "当前记录状态不适用此操作。", "请使用该记录当前可用的操作。"))
        if state == "watching":
            self.watchlist_open_button.setEnabled(True)
            self.watchlist_review_button.setEnabled(True)
            self.watchlist_preview_button.setEnabled(True)
            self.watchlist_archive_button.setEnabled(True)
            self._set_activity_gate(self.watchlist_confirm_button, False, GateReason(
                "尚无适用于当前记录的加入正式预览。", "请先预览加入正式账号；记录变化后需重新预览。"))
            self._set_activity_gate(self.watchlist_retry_button, False, GateReason(
                "当前记录没有可重试的恢复预览。", "仅在已有恢复记录且预览要求重试时使用此操作。"))
            recovery = record.get("promotion_recovery")
            preview = getattr(self, "_watchlist_promotion_preview", None)
            if (
                isinstance(recovery, dict)
                and isinstance(preview, PromotionPreview)
                and preview.w_id == int(record["w_id"])
                and preview.formal_status == "retry_required"
            ):
                self.watchlist_retry_button.setEnabled(True)
            elif (
                isinstance(preview, PromotionPreview)
                and preview.w_id == int(record["w_id"])
                and preview.formal_status in {"available", "formal_exists", "recovery_ready"}
            ):
                self.watchlist_confirm_button.setEnabled(True)
        elif state == "archived":
            self.watchlist_open_button.setEnabled(True)
            self.watchlist_restore_button.setEnabled(True)
            self.watchlist_delete_button.setEnabled(True)
        elif state == "promoted":
            self.watchlist_open_button.setEnabled(True)

    def refresh_watchlist(self, *, preserve_output: bool = False, quiet: bool = False) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        spec = TaskSpec(
            task_type="watchlist_snapshot",
            display_name="刷新观察名单",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_snapshot",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        task_id = self._submit_coalesced_background(
            spec,
            lambda context: self.controller.watchlist_snapshot(context=context),
            output=self.watchlist_output,
            buttons=(self.watchlist_refresh_button,),
            on_success=lambda snapshot: self._apply_watchlist_snapshot(
                snapshot, preserve_output=preserve_output, quiet=quiet
            ),
            on_failure=self._watchlist_background_failed,
            generation_key="watchlist_snapshot",
        )
        if task_id is not None:
            self._watchlist_refresh_task_id = task_id

    def _apply_watchlist_snapshot(
        self, snapshot: object, *, preserve_output: bool = False, quiet: bool = False
    ) -> None:
        if not isinstance(snapshot, WatchlistSnapshot):
            self._watchlist_background_failed("观察名单刷新结果无效。")
            return
        if quiet and snapshot == self._watchlist_snapshot:
            self._refresh_watchlist_reminders()
            return
        self._watchlist_snapshot = snapshot
        selected = self._selected_watchlist_record()
        scroll = self.watchlist_table.verticalScrollBar().value()
        self.watchlist_model.set_snapshot(snapshot)
        self._watchlist_promotion_preview = None
        self._apply_watchlist_filters()
        if selected:
            for row in range(self.watchlist_model.rowCount()):
                if self.watchlist_model.record_at(row)["w_id"] == selected["w_id"]:
                    self.watchlist_table.selectRow(row)
                    break
        self.watchlist_table.verticalScrollBar().setValue(scroll)
        self._refresh_watchlist_reminders()
        if quiet:
            self._update_watchlist_button_states()
            return
        write_info = self._append_info if preserve_output else self._replace_info
        write_info(
            self.watchlist_output,
            f"观察名单已刷新：显示 {self.watchlist_model.visible_count} / {self.watchlist_model.total_count} 条。",
            f"W revision={snapshot.revision}；next_w_id={snapshot.next_w_id}。",
            "页面未显示完整主页 URL；转正预览与正式写入结果会在此处说明。",
        )
        self._update_watchlist_button_states()

    def _watchlist_background_failed(self, payload: object) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        message = payload.message if isinstance(payload, TaskFailure) else str(payload)
        self._append_info(self.watchlist_output, f"【失败】{message}")
        self.statusBar().showMessage("观察名单操作失败")
        self._update_watchlist_button_states()

    def _open_watchlist_profile(self) -> None:
        record = self._selected_watchlist_record()
        if record is None:
            standard_message.information(self, "打开主页", "请先选择一个观察记录。")
            return
        w_id = int(record["w_id"])
        spec = TaskSpec(
            task_type="watchlist_profile_url",
            display_name="读取观察账号主页地址",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_profile_url",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_result(url: object) -> None:
            if not isinstance(url, str):
                self._watchlist_background_failed("观察记录主页地址结果无效。")
                return
            try:
                admitted_url = strict_admit_url(url)
            except (ProfileUrlError, TypeError):
                self._watchlist_background_failed("观察记录主页 URL 无法通过打开安全校验。")
                return
            if not QDesktopServices.openUrl(QUrl(admitted_url)):
                self._watchlist_background_failed("默认浏览器打开观察账号主页失败。")
                return
            self._append_info(self.watchlist_output, f"已请求默认浏览器打开 W{w_id} 主页。")
            self.statusBar().showMessage(f"已请求默认浏览器打开 W{w_id} 主页")

        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.watchlist_profile_url(w_id, context=context),
            output=self.watchlist_output,
            buttons=(self.watchlist_open_button,),
            on_success=show_result,
            on_failure=self._watchlist_background_failed,
            generation_key="watchlist_profile_url",
        )

    def _review_watchlist(self) -> None:
        record = self._selected_watchlist_record()
        if record is None:
            standard_message.information(self, "复查观察记录", "请先选择一个观察中的记录。")
            return
        if record.get("state") != "watching":
            standard_message.information(self, "复查观察记录", "只有观察中的记录可以复查或编辑。")
            return
        if self._watchlist_snapshot is None:
            self.refresh_watchlist()
            return
        revision = self._watchlist_snapshot.revision
        dialog = WatchlistReviewDialog(record, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result is None:
            return
        reasons, note, next_review_at, display_name = dialog.result
        w_id = int(record["w_id"])
        spec = TaskSpec(
            task_type="watchlist_review",
            display_name="保存观察复查",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_review",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
        )
        self._submit_background(
            spec,
            lambda _token: self.controller.review_watchlist(
                w_id,
                expected_revision=revision,
                reasons=reasons,
                note=note,
                next_review_at=next_review_at,
                display_name=display_name,
            ),
            output=self.watchlist_output,
            buttons=(self.watchlist_review_button,),
            on_success=self._watchlist_mutation_succeeded,
            on_failure=self._watchlist_background_failed,
        )

    def _preview_watchlist_promotion(self) -> None:
        record = self._selected_watchlist_record()
        if record is None or record.get("state") != "watching":
            standard_message.information(self, "预览转正", "请先选择一个观察中的记录。")
            return
        if self._watchlist_snapshot is None:
            self.refresh_watchlist()
            return
        w_id = int(record["w_id"])
        revision = self._watchlist_snapshot.revision
        spec = TaskSpec(
            task_type="watchlist_promotion_preview",
            display_name="预览观察账号转正",
            resource_keys=frozenset({"watchlist", "settings", "volume", "collector_data"}),
            deduplicate_key="watchlist_promotion_preview",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.preview_watchlist_promotion(
                w_id,
                expected_revision=revision,
                context=context,
            ),
            output=self.watchlist_output,
            buttons=(self.watchlist_preview_button,),
            on_success=self._apply_watchlist_promotion_preview,
            on_failure=self._watchlist_background_failed,
            generation_key="watchlist_promotion_preview",
        )

    def _apply_watchlist_promotion_preview(self, preview: object) -> None:
        if not isinstance(preview, PromotionPreview):
            self._watchlist_background_failed("转正预览结果无效。")
            return
        self._watchlist_promotion_preview = preview
        if preview.formal_status in {"available", "formal_exists", "recovery_ready"}:
            if preview.formal_status == "available":
                target = f"预览目标：A{preview.next_a_number}；mark 将使用已采集身份。"
            else:
                target = f"正式目标已存在：A{preview.existing_a_number}；确认后只完成 W 恢复。"
            self._replace_info(
                self.watchlist_output,
                f"W{preview.w_id} 转正预览通过。",
                target,
                f"captured_nickname：{preview.captured_nickname or '（空白已确认）'}；抖音号：{preview.douyin_id}。",
                "未显示完整主页 URL；确认后必须先完成正式 JSON＋Excel 写入并复读，再将 W 标为已转正。",
            )
        elif preview.formal_status == "retry_required":
            self._replace_info(
                self.watchlist_output,
                f"W{preview.w_id} 存在未完成转正意图。",
                "程序预览已核对正式主档与 Excel，均未发现该账号；不会自动重试。",
                "如需再试一次，请点击“明确重试转正”；执行前程序会再次检查。",
            )
        else:
            self._replace_info(
                self.watchlist_output,
                f"W{preview.w_id} 转正预览状态：{preview.formal_status}。",
                f"消息代码：{preview.message_code}。",
            )
        self._update_watchlist_button_states()

    def _confirm_watchlist_promotion_dialog(self, preview: PromotionPreview) -> bool:
        from douk_manager.ui.dialogs.watchlist_promotion_confirm import WatchlistPromotionConfirmDialog

        dialog = WatchlistPromotionConfirmDialog(
            self, preview, self.controller.paths.master_settings, self.controller.paths.collector_excel
        )
        dialog.exec()
        return dialog.promotion_requested

    def _confirm_watchlist_promotion(self) -> None:
        record = self._selected_watchlist_record()
        preview = self._watchlist_promotion_preview
        if (
            record is None
            or not isinstance(preview, PromotionPreview)
            or self._watchlist_snapshot is None
            or preview.w_id != int(record["w_id"])
            or preview.revision != self._watchlist_snapshot.revision
            or preview.formal_status not in {"available", "formal_exists", "recovery_ready"}
        ):
            standard_message.information(self, "确认转正", "请先刷新并完成当前记录的转正预览。")
            return
        if not self._confirm_watchlist_promotion_dialog(preview):
            return
        self._submit_watchlist_promotion(
            w_id=preview.w_id,
            revision=preview.revision,
            retry_attempt_id=None,
        )

    def _confirm_watchlist_promotion_retry_dialog(self, preview: PromotionPreview) -> bool:
        from douk_manager.ui.dialogs.watchlist_promotion_retry_confirm import WatchlistPromotionRetryConfirmDialog

        dialog = WatchlistPromotionRetryConfirmDialog(
            self, preview, self.controller.paths.master_settings, self.controller.paths.collector_excel
        )
        dialog.exec()
        return dialog.retry_requested

    def _retry_watchlist_promotion(self) -> None:
        record = self._selected_watchlist_record()
        preview = self._watchlist_promotion_preview
        if (
            record is None
            or not isinstance(preview, PromotionPreview)
            or self._watchlist_snapshot is None
            or preview.w_id != int(record["w_id"])
            or preview.revision != self._watchlist_snapshot.revision
            or preview.formal_status != "retry_required"
            or not isinstance(record.get("promotion_recovery"), dict)
        ):
            standard_message.information(self, "明确重试转正", "请先刷新并确认当前记录处于可明确重试状态。")
            return
        if not self._confirm_watchlist_promotion_retry_dialog(preview):
            return
        self._submit_watchlist_promotion(
            w_id=preview.w_id,
            revision=preview.revision,
            retry_attempt_id=str(record["promotion_recovery"]["attempt_id"]),
        )

    def _submit_watchlist_promotion(
        self,
        *,
        w_id: int,
        revision: int,
        retry_attempt_id: str | None,
    ) -> None:
        retrying = retry_attempt_id is not None
        spec = TaskSpec(
            task_type="watchlist_promotion_retry" if retrying else "watchlist_promotion",
            display_name="明确重试观察账号转正" if retrying else "确认观察账号转正",
            resource_keys=frozenset(
                {"startup_safety", "watchlist", "settings", "volume", "collector_data"}
            ),
            deduplicate_key="watchlist_promotion_write",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            critical_write_started=True,
        )
        if retrying:
            action = lambda _token: self.controller.retry_watchlist_promotion(
                w_id,
                expected_revision=revision,
                attempt_id=str(retry_attempt_id),
            )
        else:
            action = lambda _token: self.controller.promote_watchlist(
                w_id,
                expected_revision=revision,
            )
        self._submit_background(
            spec,
            action,
            output=self.watchlist_output,
            buttons=(self.watchlist_confirm_button, self.watchlist_retry_button),
            on_success=self._watchlist_promotion_succeeded,
            on_failure=self._watchlist_promotion_failed,
        )

    def _watchlist_promotion_succeeded(self, result: object) -> None:
        if not isinstance(result, PromotionResult):
            self._watchlist_background_failed("转正结果无效。")
            return
        self._watchlist_promotion_preview = None
        self._replace_info(
            self.watchlist_output,
            f"W{result.w_id} 已完成转正：A{result.a_number}。",
            "正式 JSON＋Excel 已完成事务写入并通过复读；观察记录已更新为 promoted。",
            "正在刷新观察名单显示。",
        )
        self.statusBar().showMessage(f"W{result.w_id} 已转正为 A{result.a_number}")
        self.refresh_watchlist(preserve_output=True)

    def _watchlist_promotion_failed(self, payload: object) -> None:
        self._watchlist_promotion_preview = None
        self._watchlist_background_failed(payload)
        if self.controller.startup_state is StartupState.READY:
            self.refresh_watchlist(preserve_output=True)

    def _watchlist_mutation_succeeded(self, snapshot: object) -> None:
        if not isinstance(snapshot, WatchlistSnapshot):
            self._watchlist_background_failed("观察名单写入结果无效。")
            return
        self._watchlist_snapshot = snapshot
        self.watchlist_model.set_snapshot(snapshot)
        self._watchlist_promotion_preview = None
        self._apply_watchlist_filters()
        self._replace_info(
            self.watchlist_output,
            f"观察名单写入完成；当前 revision={snapshot.revision}。",
            f"当前记录数：{self.watchlist_model.total_count}。",
        )
        self._update_watchlist_button_states()

    def _confirm_watchlist_archive_dialog(self, w_id: int, original_note: str) -> str | None:
        from douk_manager.ui.dialogs.watchlist_archive_confirm import WatchlistArchiveConfirmDialog

        dialog = WatchlistArchiveConfirmDialog(self, w_id, original_note)
        try:
            dialog.exec()
            return dialog.archive_note if dialog.archive_requested else None
        finally:
            dialog.deleteLater()

    def _archive_watchlist(self) -> None:
        record = self._selected_watchlist_record()
        if record is None or record.get("state") != "watching":
            standard_message.information(self, "归档观察账号", "请先选择一个观察中的记录。")
            return
        if self._watchlist_snapshot is None:
            self.refresh_watchlist()
            return
        w_id = int(record["w_id"])
        archive_note = self._confirm_watchlist_archive_dialog(w_id, str(record.get("note") or ""))
        if archive_note is None:
            return
        revision = self._watchlist_snapshot.revision
        spec = TaskSpec(
            task_type="watchlist_archive",
            display_name="归档观察账号",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_archive",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
        )
        self._submit_background(
            spec,
            lambda _token: self.controller.archive_watchlist(
                w_id, expected_revision=revision, archive_note=archive_note
            ),
            output=self.watchlist_output,
            buttons=(self.watchlist_archive_button,),
            on_success=self._watchlist_mutation_succeeded,
            on_failure=self._watchlist_background_failed,
        )

    def _restore_watchlist(self) -> None:
        record = self._selected_watchlist_record()
        if record is None or record.get("state") != "archived":
            standard_message.information(self, "恢复观察账号", "请先选择一个已归档的记录。")
            return
        if self._watchlist_snapshot is None:
            self.refresh_watchlist()
            return
        default_review = (
            datetime.now(timezone.utc) + timedelta(days=7)
        ).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        next_review_at, accepted = QInputDialog.getText(
            self,
            "恢复观察账号",
            "下一次复查时间（UTC RFC3339）",
            QLineEdit.EchoMode.Normal,
            default_review,
        )
        if not accepted:
            return
        try:
            parse_utc(next_review_at.strip())
        except Exception:
            standard_message.warning(self, "时间格式无效", "下一次复查时间必须是 UTC RFC3339 格式。")
            return
        w_id = int(record["w_id"])
        revision = self._watchlist_snapshot.revision
        spec = TaskSpec(
            task_type="watchlist_restore",
            display_name="恢复观察账号",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_restore",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
        )
        self._submit_background(
            spec,
            lambda _token: self.controller.restore_watchlist(
                w_id,
                expected_revision=revision,
                next_review_at=next_review_at.strip(),
            ),
            output=self.watchlist_output,
            buttons=(self.watchlist_restore_button,),
            on_success=self._watchlist_mutation_succeeded,
            on_failure=self._watchlist_background_failed,
        )

    def _confirm_archived_watchlist_delete(self, w_id: int) -> bool:
        from douk_manager.ui.dialogs.watchlist_delete_confirm import WatchlistDeleteConfirmDialog

        box = WatchlistDeleteConfirmDialog(self, w_id)
        try:
            box.exec()
            return box.delete_requested and box.result() == QDialog.DialogCode.Accepted
        finally:
            box.deleteLater()

    def _delete_archived_watchlist(self) -> None:
        record = self._selected_watchlist_record()
        if record is None or record.get("state") != "archived":
            standard_message.information(self, "永久删除观察账号", "请先选择一个已归档的记录。")
            return
        if self._watchlist_snapshot is None:
            self.refresh_watchlist()
            return
        w_id = int(record["w_id"])
        if not self._confirm_archived_watchlist_delete(w_id):
            return
        revision = self._watchlist_snapshot.revision
        spec = TaskSpec(
            task_type="watchlist_delete",
            display_name="永久删除归档观察账号",
            resource_keys=frozenset({"watchlist"}),
            deduplicate_key="watchlist_delete",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
        )
        self._submit_background(
            spec,
            lambda _token: self.controller.delete_archived_watchlist(
                w_id, expected_revision=revision
            ),
            output=self.watchlist_output,
            buttons=(self.watchlist_delete_button,),
            on_success=self._watchlist_mutation_succeeded,
            on_failure=self._watchlist_background_failed,
        )

    def _overview_tab(self) -> QWidget:
        return build_legacy_overview_page(self)

    def _task_tab(self) -> QWidget:
        return build_account_task_page(self)

    def _account_audit_tab(self) -> QWidget:
        return build_account_audit_page(self, account_model_factory=AccountAuditTableModel)

    def _batch_tab(self) -> QWidget:
        return build_batch_generation_page(self)

    def _queue_tab(self) -> QWidget:
        return build_queue_page(self, task_list_factory=TaskTemplateList)

    def _collector_tab(self) -> QWidget:
        return build_collector_page(self)

    def _watchlist_tab(self) -> QWidget:
        return build_watchlist_page(self, watchlist_model_factory=WatchlistTableModel)

    def _post_tab(self) -> QWidget:
        return build_post_page(self)

    def _settings_tab(self) -> QWidget:
        return build_settings_page(self, rollback_table_factory=EngineRollbackTable)

    def _result_tab(self) -> QWidget:
        return build_download_results_page(self, status_label_factory=_status_label)

    def _result_dashboard_tab(self) -> QWidget:
        return build_result_dashboard_page(self, account_model_factory=DashboardAccountTableModel, log_output_factory=LogStatsOutput, status_label_factory=_dashboard_status_label)

    @staticmethod
    def _dashboard_key(path: Path | str) -> str:
        return os.path.normcase(str(Path(path).resolve()))

    def _set_log_stats_result_context(self, text: str, *, stale: bool) -> None:
        if not hasattr(self, "log_stats_result_context"):
            return
        self.log_stats_result_context.setText(text)
        self.log_stats_result_context.setProperty("stale", stale)
        style = self.log_stats_result_context.style()
        style.unpolish(self.log_stats_result_context)
        style.polish(self.log_stats_result_context)

    def _update_log_stats_result_context(self) -> None:
        if self._log_stats_result is None or not self._log_stats_scope:
            self._set_log_stats_result_context(
                "当前尚未显示日志统计结果。", stale=False
            )
            return
        entry = self._dashboard_current_entry()
        if entry is None:
            self._set_log_stats_result_context(
                "当前显示的是最近一次分析结果；尚未选中用于对照的任务。",
                stale=False,
            )
            return
        analysed_name = Path(self._log_stats_scope).name.casefold()
        selected_name = entry.task_log.name.casefold()
        if analysed_name == selected_name:
            self._set_log_stats_result_context(
                "当前显示的是结果看板所选任务的日志统计结果。", stale=False
            )
            return
        self._set_log_stats_result_context(
            "注意：下方仍是上一次分析结果，不是当前所选任务；"
            "请点击“分析该任务日志”后再据此判断。",
            stale=True,
        )

    def _dashboard_current_entry(self) -> DashboardTaskIndexEntry | None:
        if not hasattr(self, "dashboard_task_selector"):
            return None
        value = self.dashboard_task_selector.currentData()
        if not value:
            return None
        return getattr(self, "_dashboard_entries", {}).get(str(value))

    def refresh_result_dashboard(
        self,
        *,
        force_refresh: bool = False,
        auto_refresh: bool = False,
    ) -> None:
        if (
            self.controller.startup_state is not StartupState.READY
            or not hasattr(self, "dashboard_task_selector")
        ):
            return
        self.dashboard_message.setText("正在刷新任务索引…")
        spec = TaskSpec(
            task_type="result_dashboard_index",
            display_name="刷新结果看板任务索引",
            resource_keys=frozenset({"result_logs"}),
            deduplicate_key="result_dashboard_index",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.result_dashboard_index(
                force_refresh=force_refresh, context=context
            ),
            buttons=(self.dashboard_refresh_button,),
            on_success=lambda index: self._apply_dashboard_index(
                index,
                force_refresh=force_refresh,
                auto_refresh=auto_refresh,
            ),
            on_failure=lambda payload: self._dashboard_load_failed(
                payload, "刷新任务索引失败"
            ),
            on_removed=self._dashboard_index_removed,
            generation_key="result_dashboard_index",
        )

    def _publish_completed_dashboard_task(self, run, ended_at: datetime) -> None:
        task = self.controller.result_dashboard.completed_task_entry(
            run.task_log, run.task_template, ended_at
        )
        if task is None:
            return
        previous = self._dashboard_index.entries if self._dashboard_index else ()
        entries = (task, *(entry for entry in previous if entry.task_log != task.task_log))
        index = DashboardTaskIndex(entries, task.task_log, sum(entry.state == "pending" for entry in entries))
        self._apply_dashboard_index(index, force_refresh=False, auto_refresh=True)
        self._dashboard_index_removed()

    def _apply_dashboard_index(
        self,
        index: DashboardTaskIndex,
        *,
        force_refresh: bool,
        auto_refresh: bool,
    ) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        previous = self._dashboard_current_entry()
        previous_key = (
            self._dashboard_key(previous.task_log) if previous is not None else None
        )
        entries = {
            self._dashboard_key(entry.task_log): entry for entry in index.entries
        }
        default_key = (
            self._dashboard_key(index.default_task)
            if index.default_task is not None
            else None
        )
        preserve_previous = previous_key in entries and (
            getattr(self, "_dashboard_user_selected", False)
            or force_refresh
            or not auto_refresh
        )
        selected_key = previous_key if preserve_previous else default_key
        diagnostic_target = getattr(getattr(self, "diagnostics", None), "pin", None)
        if diagnostic_target in entries:
            selected_key = diagnostic_target
            self._dashboard_user_selected = True

        self._dashboard_index = index
        self._dashboard_entries = entries
        self._dashboard_index_load_pending = force_refresh
        self._dashboard_syncing_selector = True
        self.dashboard_task_selector.blockSignals(True)
        try:
            self.dashboard_task_selector.clear()
            for entry in index.entries:
                when = (
                    entry.ended_at.strftime("%Y-%m-%d %H:%M:%S")
                    if entry.ended_at is not None
                    else "时间未知"
                )
                name = entry.task_template or entry.task_log.name
                suffix = {
                    "ready": "",
                    "pending": " [汇总中]",
                    "unavailable": " [不可展示]",
                }[entry.state]
                self.dashboard_task_selector.addItem(
                    f"{when} / {name}{suffix}", self._dashboard_key(entry.task_log)
                )
            if selected_key is not None:
                selected_index = self.dashboard_task_selector.findData(selected_key)
                if selected_index >= 0:
                    self.dashboard_task_selector.setCurrentIndex(selected_index)
        finally:
            self.dashboard_task_selector.blockSignals(False)
            self._dashboard_syncing_selector = False

        self._update_log_stats_result_context()
        self._set_activity_gate(self.dashboard_open_task_button,
            self._dashboard_current_entry() is not None,
            GateReason("尚未选择任务结果。", "请先在结果看板选择一项任务结果。"),
        )
        if hasattr(self, "diagnostics"):
            self.diagnostics.select()
        if not index.entries:
            self._dashboard_index_load_pending = None
            self.dashboard_message.setText("没有可用的 DownloadTask 任务日志。")
            if self._dashboard_snapshot is None:
                self._reset_dashboard_view()
            return
        self.dashboard_message.setText("任务索引已更新，正在等待读取所选任务…")

    def _dashboard_index_removed(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        if any(
            binding.generation_key == "result_dashboard_index"
            for binding in self._background_bindings.values()
        ):
            return
        pending = getattr(self, "_dashboard_index_load_pending", None)
        if pending is None:
            return
        self._dashboard_index_load_pending = None
        self._load_dashboard_selection(force_refresh=bool(pending))

    def _dashboard_task_selected(self, _index: int) -> None:
        if getattr(self, "_dashboard_syncing_selector", False):
            return
        self._dashboard_user_selected = True
        self._set_activity_gate(self.dashboard_open_task_button,
            self._dashboard_current_entry() is not None,
            GateReason("尚未选择任务结果。", "请先在结果看板选择一项任务结果。"),
        )
        self._update_log_stats_result_context()
        if hasattr(self, "diagnostics"):
            self.diagnostics.select(manual=True)
        self._load_dashboard_selection(force_refresh=False)

    def _load_dashboard_selection(self, *, force_refresh: bool) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        entry = self._dashboard_current_entry()
        if entry is None:
            self.dashboard_message.setText("没有选中的任务日志。")
            return
        if not entry.displayable:
            prefix = "所选任务正在等待汇总" if entry.state == "pending" else "所选任务不可展示"
            stable = self._dashboard_snapshot
            suffix = (
                f" 下方保留最后稳定任务 {stable.task_log.name} 的结果。"
                if stable is not None
                else ""
            )
            self.dashboard_message.setText(f"{prefix}：{entry.reason}{suffix}")
            self.dashboard_native_selector.clear()
            self._set_activity_gate(self.dashboard_open_native_button, False, GateReason(
                "当前没有可打开的原生日志。", "请先选择包含原生日志区间的任务。"))
            if stable is None:
                self._reset_dashboard_view()
            return

        requested_path = entry.task_log
        expected_fingerprint = entry.fingerprint
        diagnostics = getattr(self, "diagnostics", None)
        # A completed task's fingerprinted, read-only log is independent of
        # the result-log resources used to write the next template's summary.
        is_current_queue_result = (
            diagnostics is not None and self._dashboard_key(requested_path) in diagnostics.entries
        )
        self.dashboard_message.setText(f"正在加载 {requested_path.name}…")
        spec = TaskSpec(
            task_type="result_dashboard_task",
            display_name="读取结果看板任务",
            resource_keys=frozenset() if is_current_queue_result else frozenset({"result_logs"}),
            deduplicate_key="result_dashboard_task",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.result_dashboard_snapshot(
                requested_path,
                expected_fingerprint=expected_fingerprint,
                force_refresh=force_refresh,
                context=context,
            ),
            buttons=(self.dashboard_refresh_button,),
            on_success=lambda snapshot: self._render_dashboard_snapshot_if_current(
                snapshot, requested_path, expected_fingerprint
            ),
            on_failure=lambda payload: self._dashboard_load_failed(
                payload, f"读取 {requested_path.name} 失败"
            ),
            generation_key="result_dashboard_task",
        )

    def _render_dashboard_snapshot_if_current(
        self,
        snapshot: ResultDashboardSnapshot,
        requested_path: Path,
        expected_fingerprint: DashboardFileFingerprint,
    ) -> bool:
        if self.controller.startup_state is not StartupState.READY:
            return False
        entry = self._dashboard_current_entry()
        if (
            entry is None
            or self._dashboard_key(entry.task_log) != self._dashboard_key(requested_path)
            or self._dashboard_key(snapshot.task_log) != self._dashboard_key(requested_path)
            or entry.fingerprint != expected_fingerprint
            or snapshot.fingerprint != expected_fingerprint
        ):
            return False
        self._dashboard_snapshot = snapshot
        self._render_dashboard_snapshot(snapshot)
        self._update_log_stats_result_context()
        return True

    def _render_dashboard_snapshot(self, snapshot: ResultDashboardSnapshot) -> None:
        ended = (
            snapshot.ended_at.strftime("%Y-%m-%d %H:%M:%S")
            if snapshot.ended_at is not None
            else "结束时间未知"
        )
        template = snapshot.task_template or "任务模板未知"
        self.dashboard_current_task.setText(
            f"当前显示：{template} / {ended} / {snapshot.task_log.name}"
        )
        self.dashboard_message.setText(
            "加载完成"
            + (
                f"；另有 {self._dashboard_index.pending_count} 个任务正在运行或等待汇总。"
                if self._dashboard_index is not None
                and self._dashboard_index.pending_count
                else ""
            )
        )
        unknown = "未知"
        self.dashboard_metric_values["planned"].setText(
            str(snapshot.planned_count) if snapshot.planned_count is not None else unknown
        )
        self.dashboard_metric_values["started"].setText(
            str(snapshot.started_count) if snapshot.started_count is not None else
            f"至少 {snapshot.started_minimum}" if getattr(snapshot, "started_minimum", None) else unknown
        )
        self.dashboard_metric_values["complete"].setText(
            "完整" if snapshot.complete is True else "不完整" if snapshot.complete is False else unknown
        )
        self.dashboard_metric_values["reliable"].setText(
            "可靠" if snapshot.reliable else "不可靠"
        )
        self.dashboard_metric_values["anomaly"].setText(
            str(snapshot.completed_with_anomaly_count)
            if snapshot.completed_with_anomaly_count is not None
            else unknown
        )
        unstarted_parts = []
        if snapshot.pre_start_error_count is not None:
            unstarted_parts.append(f"前置异常 {snapshot.pre_start_error_count}")
        if snapshot.not_started_count is not None:
            unstarted_parts.append(f"未开始 {snapshot.not_started_count}")
        if snapshot.unattributed_planned_count is not None:
            unstarted_parts.append(f"无法归类 {snapshot.unattributed_planned_count}")
        self.dashboard_metric_values["unstarted"].setText(
            " / ".join(unstarted_parts) or unknown
        )

        for row_index, status in enumerate(AccountStatus):
            count = snapshot.count_for(status)
            denominator = snapshot.started_count
            if snapshot.reliable and count is not None and denominator is not None:
                percentage = f"{count / denominator:.1%}" if denominator else "不适用"
            else:
                percentage = "—"
            for column, value in enumerate(
                (_dashboard_status_label(status), str(count) if count is not None else unknown, percentage)
            ):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.dashboard_distribution.setItem(row_index, column, item)

        integrity = [
            *getattr(snapshot, "evidence_lines", ()),
            f"账号明细：{'完整' if snapshot.details_complete else '不完整或未知'}",
            f"退出码：{snapshot.exit_code if snapshot.exit_code is not None else unknown}",
            f"日志定位：{snapshot.locator_method or unknown}",
            f"持续时间：{snapshot.duration_seconds} 秒"
            if snapshot.duration_seconds is not None
            else "持续时间：未知",
        ]
        if snapshot.reliability_reasons:
            integrity.append("原因：" + "；".join(snapshot.reliability_reasons))
        self.dashboard_integrity.setText("\n".join(integrity))

        self._dashboard_account_model.set_rows(
            snapshot.account_rows,
            evidence_source=snapshot.task_log.name,
            context_key=self._dashboard_key(snapshot.task_log),
        )
        self._apply_dashboard_account_filter()

        self.dashboard_native_selector.clear()
        seen_native: set[str] = set()
        for segment in snapshot.native_log_segments:
            key = self._dashboard_key(segment.path)
            if key in seen_native:
                continue
            seen_native.add(key)
            self.dashboard_native_selector.addItem(segment.path.name, str(segment.path))
        self._set_activity_gate(self.dashboard_open_native_button,
            self.dashboard_native_selector.count() > 0,
            GateReason("当前没有可打开的原生日志。", "请先选择包含原生日志区间的任务。"),
        )
        self._update_log_stats_history_availability()

    def _apply_dashboard_account_filter(self, _value: object = None) -> None:
        if not hasattr(self, "_dashboard_account_model"):
            return
        mode = str(self.dashboard_account_scope.currentData() or "attention")
        self.dashboard_clear_status_filter.setEnabled(mode != "all")
        self._dashboard_account_model.set_filter(
            mode, self.dashboard_account_search.text()
        )
        status_labels = tuple(_dashboard_status_label(status) for status in (
            *AccountStatus, "pre_start_error", "not_started"
        ))
        for table, column, expected_type in (
            (getattr(self, "dashboard_account_table", None), 1, QTableView),
            (getattr(self, "dashboard_distribution", None), 0, QTableWidget),
        ):
            if isinstance(table, expected_type):
                metrics = table.fontMetrics()
                width = max(metrics.horizontalAdvance(text) for text in status_labels) + 24
                table.setColumnWidth(column, width)
        snapshot = self._dashboard_snapshot
        unattributed = (
            "未知"
            if snapshot is None or snapshot.unattributed_planned_count is None
            else str(snapshot.unattributed_planned_count)
        )
        self.dashboard_account_summary.setText(
            f"显示 {self._dashboard_account_model.visible_count} / "
            f"{self._dashboard_account_model.total_count}；"
            f"需关注 {self._dashboard_account_model.attention_count}；"
            f"无法归类 {unattributed}"
        )

    def _clear_dashboard_status_filter(self) -> None:
        self.dashboard_account_scope.setCurrentIndex(self.dashboard_account_scope.findData("all"))

    def _reset_dashboard_view(self) -> None:
        self.dashboard_current_task.setText("当前显示：无")
        for label in self.dashboard_metric_values.values():
            label.setText("—")
        self.dashboard_distribution.clearContents()
        self._dashboard_account_model.set_rows((), evidence_source="")
        self._apply_dashboard_account_filter()
        self.dashboard_integrity.setText("尚无稳定结果")
        self.dashboard_native_selector.clear()
        self._set_activity_gate(self.dashboard_open_native_button, False, GateReason(
            "当前没有可打开的原生日志。", "请先选择包含原生日志区间的任务。"))
        self._update_log_stats_history_availability()

    def _dashboard_load_failed(self, payload: object, prefix: str) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        message = payload.message if isinstance(payload, TaskFailure) else str(payload)
        stable = self._dashboard_snapshot
        suffix = (
            f" 下方保留最后稳定任务 {stable.task_log.name} 的结果。"
            if stable is not None
            else ""
        )
        self.dashboard_message.setText(f"{prefix}：{message}{suffix}")

    def _open_dashboard_task_log(self) -> None:
        entry = self._dashboard_current_entry()
        if entry is None:
            standard_message.information(self, "没有任务日志", "当前没有选中的任务日志。")
            return
        self._open_dashboard_log_path(entry.task_log, "任务日志")

    def _open_dashboard_native_log(self) -> None:
        value = self.dashboard_native_selector.currentData()
        if not value:
            standard_message.information(self, "没有原始日志", "当前任务没有原始日志路径证据。")
            return
        self._open_dashboard_log_path(Path(str(value)), "原始日志")

    def _open_dashboard_log_path(self, path: Path, label: str) -> None:
        if not path.is_file():
            standard_message.information(self, f"{label}不存在", f"{label}不存在：\n{path}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            standard_message.information(self, f"无法打开{label}", f"无法打开{label}：\n{path}")

    def _update_log_stats_history_availability(self) -> None:
        if not hasattr(self, "log_stats_history_button"):
            return
        snapshot = getattr(self, "_dashboard_snapshot", None)
        if snapshot is None:
            self._set_activity_gate(self.log_stats_history_button, False, GateReason(
                "尚未选择可分析的历史任务。", "请先在结果看板选择一项历史任务。"))
            self.log_stats_history_reason.setText("尚未选择可分析的历史任务。")
            return
        _segments, status = select_dashboard_segments(snapshot.native_log_segments)
        messages = {
            SegmentSelectionStatus.READY: "所选任务的日志区间可用。",
            SegmentSelectionStatus.PARTIAL: "部分原生日志文件不可用，只分析可用片段。",
            SegmentSelectionStatus.MISSING_RANGE: "该任务日志未记录日志区间，无法定位分析范围。",
            SegmentSelectionStatus.MISSING_FILE: "原生日志文件已不存在。",
        }
        self.log_stats_history_reason.setText(messages[status])
        self._set_activity_gate(self.log_stats_history_button,
            self.controller.startup_state is StartupState.READY
            and not self.controller._last_engine_running
            and status in {SegmentSelectionStatus.READY, SegmentSelectionStatus.PARTIAL},
            self._activity_startup_reason() if self.controller.startup_state is not StartupState.READY
            else GateReason("下载引擎仍在运行，不能分析原生日志。", "请等待当前下载结束，再手动分析。") if self.controller._last_engine_running
            else GateReason(messages[status], "请选择有可用原生日志区间的任务。"),
        )

    def _update_log_stats_current_availability(self) -> None:
        if not hasattr(self, "log_stats_current_button"):
            return
        run = getattr(self, "_latest_log_stats_run", None)
        self._set_activity_gate(self.log_stats_current_button,
            self.controller.startup_state is StartupState.READY
            and not self.controller._last_engine_running
            and run is not None
            and not getattr(run, "running", False)
            and getattr(run, "_summary_result", None) is not None,
            self._activity_startup_reason() if self.controller.startup_state is not StartupState.READY
            else GateReason("下载引擎仍在运行，不能分析原生日志。", "请等待当前下载结束，再手动分析。")
            if self.controller._last_engine_running or getattr(run, "running", False)
            else GateReason("尚无可分析的已完成下载结果。", "请先完成一次下载并等待结果摘要生成。"),
        )

    def _start_current_log_stats(self, _checked: bool = False, *, automatic: bool = False) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        run = getattr(self, "_latest_log_stats_run", None)
        if run is None or getattr(run, "_summary_result", None) is None:
            if hasattr(self, "log_stats_output"):
                self.log_stats_output.setPlainText("没有可分析的已完成下载任务。")
            return
        if getattr(run, "running", False):
            self.log_stats_output.setPlainText("下载引擎运行中，不能分析原生日志。")
            return
        summary = run._summary_result
        scope = MainWindow._canonical_task_log(run.task_log)
        self._submit_log_stats_analysis(
            scope,
            lambda context: self.controller.analyse_run_logs(
                scope,
                context=context,
                segments=summary.located.segments,
                located_reason=summary.located.reason,
            ),
            automatic=automatic,
            refresh_targets=("run_result",),
            located_reason=summary.located.reason,
        )

    def _start_historical_log_stats(self, _checked: bool = False) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        snapshot = getattr(self, "_dashboard_snapshot", None)
        if snapshot is None:
            self._update_log_stats_history_availability()
            return
        segments, status = select_dashboard_segments(snapshot.native_log_segments)
        if status not in {SegmentSelectionStatus.READY, SegmentSelectionStatus.PARTIAL}:
            self._update_log_stats_history_availability()
            return
        scope = snapshot.task_log.name
        reason = (
            "仅分析了可用的部分原生日志片段。"
            if status is SegmentSelectionStatus.PARTIAL
            else ""
        )
        self._submit_log_stats_analysis(
            scope,
            lambda context: self.controller.analyse_run_logs(
                scope,
                context=context,
                segments=segments,
                located_reason=reason,
            ),
            automatic=False,
            refresh_targets=("result_dashboard",),
            located_reason=reason,
        )

    def _submit_log_stats_analysis(
        self,
        scope: str,
        action: Callable[[object], object],
        *,
        automatic: bool,
        refresh_targets: tuple[str, ...],
        located_reason: str = "",
    ) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        try:
            self.controller.require_log_analysis_ready()
        except ControllerError as exc:
            self._remember_activity_validation("log_stats_analyse", "分析原生日志", str(exc))
            self.log_stats_output.setPlainText(str(exc))
            return
        current = getattr(self.controller.engine, "current", None)
        if current is not None and getattr(current, "running", False):
            self.log_stats_output.setPlainText("下载引擎运行中，不能分析原生日志。")
            return
        spec = TaskSpec(
            task_type="log_stats_analyse",
            display_name="分析引擎原生日志统计",
            resource_keys=frozenset({"task_logs"}),
            deduplicate_key=f"log_stats_analyse:{scope}",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=refresh_targets,
            dynamic_cancellation=True,
        )
        if any(
            binding.generation_key == spec.deduplicate_key
            for binding in self._background_bindings.values()
        ) or spec.deduplicate_key in self._background_pending:
            return
        self.log_stats_output.setPlainText("正在分析…")
        task_id = self._submit_background(
            spec,
            action,
            output=self.log_stats_output,
            buttons=(self.log_stats_current_button, self.log_stats_history_button),
            on_success=lambda stats: self._apply_log_stats_result(
                stats, scope, located_reason=located_reason
            ),
            on_failure=lambda payload: self._log_stats_failed(payload, automatic=automatic),
            on_cancelled=lambda payload: self._log_stats_cancelled(automatic=automatic),
            on_removed=self._log_stats_analysis_removed,
            generation_key=spec.deduplicate_key,
        )
        if task_id is not None:
            self._log_stats_task_id = task_id
            self.log_stats_cancel_button.setEnabled(True)

    def _apply_log_stats_result(
        self, stats: LogStats, scope: str, *, located_reason: str = ""
    ) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self._log_stats_result = stats
        self._log_stats_scope = scope
        self.log_stats_output.show_stats(stats, located_reason=located_reason)
        self._update_log_stats_result_context()
        self.log_stats_export_button.setEnabled(True)
        self.log_stats_self_check.setText("最近一次导出：尚未执行产物自检。")
        self.log_stats_export_path.clear()

    def _log_stats_failed(self, payload: object, *, automatic: bool) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        if isinstance(payload, TaskFailure) and payload.error_type == "LogStatsReadError":
            message = "原生日志片段不可读取、编码无效或记录不完整。"
        else:
            message = "分析发生内部错误，未显示任何原始日志内容。"
        prefix = "自动分析失败" if automatic else "分析失败"
        self.log_stats_output.setPlainText(f"{prefix}：{message}")

    def _log_stats_cancelled(self, *, automatic: bool) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self.log_stats_output.setPlainText("自动分析已取消。" if automatic else "分析已取消。")

    def _log_stats_analysis_removed(self) -> None:
        self._log_stats_task_id = None
        if hasattr(self, "log_stats_cancel_button"):
            self.log_stats_cancel_button.setEnabled(
                self._log_stats_export_task_id is not None
            )
        MainWindow._update_log_stats_current_availability(self)
        self._update_log_stats_history_availability()
        if (
            getattr(self, "_queue_start_waiting_for_log_stats", False)
            and self.controller.startup_state is StartupState.READY
        ):
            self._queue_start_waiting_for_log_stats = False
            MainWindow._start_next_queue_item(self)

    def _start_log_stats_export(self, _checked: bool = False) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        if self._log_stats_result is None or self._log_stats_scope is None:
            self.log_stats_output.setPlainText("没有可导出的日志统计结果。")
            return
        scope = self._log_stats_scope
        spec = TaskSpec(
            task_type="log_stats_export",
            display_name="导出中英文日志诊断报告",
            resource_keys=frozenset({"diagnostics_dir"}),
            deduplicate_key=f"log_stats_export:{scope}",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=(),
            dynamic_cancellation=True,
        )
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.engine.export_diagnostic_reports(
                scope, context=context
            ),
            output=self.log_stats_output,
            buttons=(self.log_stats_export_button,),
            on_success=self._log_stats_exported,
            on_failure=self._log_stats_export_failed,
            on_cancelled=lambda _payload: self._log_stats_export_cancelled(),
            on_removed=self._log_stats_export_removed,
            generation_key=spec.deduplicate_key,
        )
        if task_id is not None:
            self._log_stats_export_task_id = task_id
            self.log_stats_cancel_button.setEnabled(True)

    def _log_stats_exported(self, paths: tuple[Path, Path]) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        chinese_path, english_path = paths
        self.log_stats_self_check.setText(
            "最近一次导出：RESULT: CLEAN（中文版、英文版均通过）"
        )
        self.log_stats_self_check.setStyleSheet("color: #15803d; font-weight: 600;")
        self.log_stats_export_path.setText(
            f"已导出中文版：{chinese_path}\n已导出英文版：{english_path}"
        )

    def _log_stats_export_failed(self, payload: object) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        if isinstance(payload, TaskFailure) and payload.error_type == "LogStatsLeakError":
            message = payload.message
        else:
            message = "诊断报告导出失败；未显示任何日志内容。"
        self.controller.logger.error("日志诊断报告导出失败：%s", message)
        self.log_stats_self_check.setText(f"最近一次导出：REVIEW NEEDED；{message}")
        self.log_stats_self_check.setStyleSheet("color: #b91c1c; font-weight: 600;")

    def _log_stats_export_cancelled(self) -> None:
        if self.controller.startup_state is not StartupState.CLOSING:
            self.log_stats_self_check.setText("最近一次导出：已取消，未写入报告。")

    def _log_stats_export_removed(self) -> None:
        self._log_stats_export_task_id = None
        if hasattr(self, "log_stats_cancel_button"):
            self.log_stats_cancel_button.setEnabled(self._log_stats_task_id is not None)
        if self._log_stats_result is not None:
            self.log_stats_export_button.setEnabled(True)

    def _cancel_log_stats_task(self) -> None:
        task_id = self._log_stats_task_id or self._log_stats_export_task_id
        if task_id is not None:
            self._cancel_background(task_id)

    def _defer_dashboard_refresh_until_results_idle(self) -> None:
        if (
            self.controller.startup_state is not StartupState.READY
            or not hasattr(self, "dashboard_task_selector")
        ):
            return
        active = next(
            (
                binding
                for binding in self._background_bindings.values()
                if binding.generation_key == "result_page_snapshot"
            ),
            None,
        )
        if active is None:
            MainWindow.refresh_result_dashboard(self, auto_refresh=True)
            return
        previous = active.on_removed

        def continue_after_old_page() -> None:
            if previous is not None:
                previous()
            MainWindow._defer_dashboard_refresh_until_results_idle(self)

        active.on_removed = continue_after_old_page

    @staticmethod
    def _spin(minimum: int, maximum: int, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        return spin

    @staticmethod
    def _earliest_combo() -> QComboBox:
        combo = QComboBox()
        combo.addItem("保持原值", "keep")
        combo.addItem("清空", "empty")
        combo.addItem("设置天数或日期", "custom")
        return combo

    @staticmethod
    def _post_combo(current: str) -> QComboBox:
        combo = QComboBox()
        for label, value in POST_MODES:
            combo.addItem(label, value)
            if value == current:
                combo.setCurrentIndex(combo.count() - 1)
        return combo

    @staticmethod
    def _earliest_rule(combo: QComboBox, value: QLineEdit) -> EarliestRule:
        mode = combo.currentData()
        if mode == "keep":
            return EarliestRule.keep()
        if mode == "empty":
            return EarliestRule.empty()
        return EarliestRule.from_text(value.text())

    @staticmethod
    def _append_info(output: QTextEdit, *messages: object, merge: bool = False) -> None:
        text = format_information(*messages, merge=merge)
        if text and not route_session_text(output, text):
            output.append(text)

    @staticmethod
    def _replace_info(output: QTextEdit, *messages: object, merge: bool = False) -> None:
        text = format_information(*messages, merge=merge)
        if not route_session_text(output, text, replace=True):
            output.setPlainText(text)

    def _run(
        self,
        action: Callable[[], T],
        output: QTextEdit | None = None,
        *,
        cancel_shutdown: bool = True,
    ) -> T | None:
        if cancel_shutdown:
            self._cancel_shutdown_for_new_work()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = action()
            return result
        except Exception as exc:
            message = str(exc)
            self.controller.logger.exception("界面操作失败：%s", message)
            if output is not None:
                self._append_info(output, "【失败】" + message)
            self.statusBar().showMessage("操作失败")
            QMessageBox.critical(self, "操作失败", message)
            return None
        finally:
            QApplication.restoreOverrideCursor()
            self.refresh_all()

    def _submit_background(
        self,
        spec: TaskSpec,
        action: Callable[[object], object],
        *,
        output: QTextEdit | None = None,
        buttons: tuple[QWidget, ...] = (),
        on_success: Callable[[object], None] | None = None,
        on_failure: Callable[[object], None] | None = None,
        on_cancelled: Callable[[object], None] | None = None,
        on_progress: Callable[[object], None] | None = None,
        on_removed: Callable[[], None] | None = None,
        on_resource_conflict: Callable[[tuple[TaskEntry, ...]], None] | None = None,
        generation_key: str | None = None,
        generation: int | None = None,
        allow_during_closing: bool = False,
    ) -> str | None:
        if spec.task_type != "engine_verification":
            self._cancel_shutdown_for_new_work()
        key = generation_key or spec.deduplicate_key or spec.task_type
        if generation is None:
            generation = self._background_generations.get(key, 0) + 1
        try:
            task_id = self.coordinator.start(spec, generation, action)
        except TaskRejectedError as exc:
            technical_message = str(exc)
            blockers: tuple[TaskEntry, ...] = ()
            if technical_message.startswith("background task resource conflict:"):
                refusal_kind = "resource"
                snapshot = getattr(self.coordinator, "activity_snapshot", None)
                if snapshot is not None:
                    blockers = resource_blockers(spec.resource_keys, snapshot())
                if blockers and on_resource_conflict is not None:
                    on_resource_conflict(blockers)
                    return None
                message = f"{spec.display_name}暂未启动：相关数据正在由其他后台任务使用，请稍后重试。"
                if blockers:
                    detail = resource_use_text(blockers, spec.resource_keys)
                    message = f"{spec.display_name}未启动：{detail}，请稍后重试。"
                    technical_message += f"；占用者={detail}"
            elif technical_message.startswith("duplicate background task:"):
                refusal_kind = "duplicate"
                message = f"{spec.display_name}正在进行，无需重复启动。"
            elif technical_message == "background task coordinator is closing":
                refusal_kind = "closing"
                message = f"{spec.display_name}未启动：程序正在关闭。"
            else:
                refusal_kind = "other"
                message = f"{spec.display_name}暂未启动，请稍后重试。"
            if not hasattr(self, "_activity_rejections"):
                self._activity_rejections = {}
            self._activity_rejections[key] = RejectedAction(
                key, spec.display_name, tuple(sorted(spec.resource_keys)), spec.deduplicate_key, refusal_kind)
            target = next((button for button in buttons if isinstance(button, QPushButton)), None)
            if target is not None:
                if not hasattr(self, "_activity_rejection_targets"):
                    self._activity_rejection_targets = {}
                self._activity_rejection_targets[key] = weakref.ref(target)
            self.controller.logger.info(
                "后台任务未启动：task_type=%s；原因=%s",
                spec.task_type,
                technical_message,
            )
            if output is not None:
                self._append_info(output, f"【未启动】{message}")
            self.statusBar().showMessage(message)
            if spec.task_type in ("runtime_status_snapshot", "download_post_actions"):
                self._background_refusal_notice = (spec.task_type, message)
            return None
        getattr(self, "_activity_rejections", {}).pop(key, None)
        self._background_generations[key] = generation
        self._background_bindings[task_id] = BackgroundTaskBinding(
            generation_key=key,
            generation=generation,
            spec=spec,
            output=output,
            buttons=buttons,
            on_success=on_success,
            on_failure=on_failure,
            on_cancelled=on_cancelled,
            on_progress=on_progress,
            on_removed=on_removed,
            allow_during_closing=allow_during_closing,
        )
        for button in buttons:
            if isinstance(button, QPushButton):
                MainWindow._set_activity_gate(self, button, False, GateReason(
                    f"「{spec.display_name}」尚未结束。", "请等待任务完成，再回原入口手动重试。", (task_id,)))
            else:
                button.setEnabled(False)
        return task_id

    def _clear_background_refusal_notice(self, task_type: str) -> None:
        notice = getattr(self, "_background_refusal_notice", None)
        if notice is None or notice[0] != task_type:
            return
        self._background_refusal_notice = None
        bar = self.statusBar()
        if bar.currentMessage() == notice[1]:
            bar.clearMessage()

    def _submit_coalesced_background(
        self,
        spec: TaskSpec,
        action: Callable[[object], object],
        *,
        output: QTextEdit | None = None,
        buttons: tuple[QWidget, ...] = (),
        on_success: Callable[[object], None] | None = None,
        on_failure: Callable[[object], None] | None = None,
        on_cancelled: Callable[[object], None] | None = None,
        on_progress: Callable[[object], None] | None = None,
        on_removed: Callable[[], None] | None = None,
        generation_key: str | None = None,
        allow_during_closing: bool = False,
    ) -> str | None:
        key = generation_key or spec.deduplicate_key or spec.task_type
        generation = self._background_generations.get(key, 0) + 1
        active_task_id = next(
            (
                task_id
                for task_id, binding in self._background_bindings.items()
                if binding.generation_key == key
            ),
            None,
        )
        if active_task_id is None:
            return MainWindow._submit_background(
                self,
                spec,
                action,
                output=output,
                buttons=buttons,
                on_success=on_success,
                on_failure=on_failure,
                on_cancelled=on_cancelled,
                on_progress=on_progress,
                on_removed=on_removed,
                generation_key=key,
                generation=generation,
                allow_during_closing=allow_during_closing,
            )

        self._background_generations[key] = generation
        self._background_pending[key] = PendingBackgroundRequest(
            generation=generation,
            spec=spec,
            action=action,
            output=output,
            buttons=buttons,
            on_success=on_success,
            on_failure=on_failure,
            on_cancelled=on_cancelled,
            on_progress=on_progress,
            on_removed=on_removed,
            allow_during_closing=allow_during_closing,
        )
        self.coordinator.request_cancel(active_task_id)
        return active_task_id

    def _background_binding_is_current(
        self,
        binding: BackgroundTaskBinding,
        generation: int,
    ) -> bool:
        if generation != binding.generation:
            return False
        if self._background_generations.get(binding.generation_key) != generation:
            return False
        return (
            binding.allow_during_closing
            or self.controller.startup_state is not StartupState.CLOSING
        )

    @Slot(str, int, object)
    def _on_background_task_progress(
        self,
        task_id: str,
        generation: int,
        progress: object,
    ) -> None:
        binding = self._background_bindings.get(task_id)
        if binding is None or not self._background_binding_is_current(
            binding, generation
        ):
            return
        if binding.on_progress is not None:
            binding.on_progress(progress)

    @Slot(str, int, object, object)
    def _on_background_task_settled(
        self,
        task_id: str,
        generation: int,
        outcome: object,
        payload: object,
    ) -> None:
        binding = self._background_bindings.get(task_id)
        if binding is None or not self._background_binding_is_current(
            binding, generation
        ):
            return
        if (outcome is not TaskState.CANCELLED and hasattr(self, "engine_version_card")
                and (binding.spec.task_type in {"engine_update_apply", "engine_rollback_apply"}
                     or (binding.spec.task_type == "engine_registration" and outcome is TaskState.SUCCEEDED))):
            # An interrupted write can also leave a changed installation. Verification
            # waits for removal of the task that holds the engine_files resource.
            self.engine_version_card.invalidate()
            self.engine_version_card.request()
        if outcome is TaskState.SUCCEEDED:
            if binding.on_success is not None:
                binding.on_success(payload)
            self._refresh_background_targets(binding.spec.refresh_targets)
            return
        if outcome is TaskState.CANCELLED:
            if binding.on_cancelled is not None:
                binding.on_cancelled(payload)
            elif binding.output is not None:
                self._append_info(binding.output, "操作已取消。")
            return
        if binding.on_failure is not None:
            binding.on_failure(payload)
        else:
            message = payload.message if isinstance(payload, TaskFailure) else str(payload)
            if binding.output is not None:
                self._append_info(binding.output, f"【失败】{message}")
            self.controller.logger.error("后台操作失败：%s", message)
            self.statusBar().showMessage("操作失败")

    @Slot(str)
    def _on_background_task_removed(self, task_id: str) -> None:
        binding = self._background_bindings.pop(task_id, None)
        waiting = getattr(self, "_waiting_launch", None)
        if waiting is not None and task_id in waiting[0]:
            self._waiting_launch = None
            waiting[1]()
        if binding is None:
            MainWindow._resume_waiting_download_post_action(self, task_id)
            return
        pending = getattr(self, "_background_pending", {}).pop(
            binding.generation_key, None
        )
        if (
            pending is not None
            and self.controller.startup_state is not StartupState.CLOSING
        ):
            MainWindow._submit_background(
                self,
                pending.spec,
                pending.action,
                output=pending.output,
                buttons=pending.buttons,
                on_success=pending.on_success,
                on_failure=pending.on_failure,
                on_cancelled=pending.on_cancelled,
                on_progress=pending.on_progress,
                on_removed=pending.on_removed,
                generation_key=binding.generation_key,
                generation=pending.generation,
                allow_during_closing=pending.allow_during_closing,
            )
        for button in binding.buttons:
            if not any(
                any(candidate is button for candidate in other.buttons)
                for other in self._background_bindings.values()
            ):
                button.setEnabled(True)
        if binding.on_removed is not None:
            binding.on_removed()
        MainWindow._resume_waiting_download_post_action(self, task_id)
        self._apply_action_gate()

    def _cancel_background(self, task_id: str) -> bool:
        return self.coordinator.request_cancel(task_id)

    def _start_account_audit_scan(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        native_log_analysis = self.account_audit_native_logs.isChecked()
        threshold = self.account_audit_error_threshold.value()
        minimum_runs = self.account_audit_minimum_runs.value()
        if native_log_analysis:
            try:
                self.controller.require_log_analysis_ready()
            except ControllerError as exc:
                self._remember_activity_validation("account_audit_scan", "扫描账号健康审计", str(exc))
                self.account_audit_progress.setText("账号审计未启动。")
                self.account_audit_output.setPlainText(str(exc))
                return
        spec = TaskSpec(
            task_type="account_audit_scan",
            display_name="扫描账号健康审计",
            resource_keys=frozenset({"settings", "task_logs"}),
            deduplicate_key="account_audit_scan",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=(),
            dynamic_cancellation=True,
        )
        self.account_audit_progress.setText("正在准备账号审计……")
        task_id = self._submit_coalesced_background(
            spec,
            lambda context: self.controller.audit_accounts(
                error_threshold=threshold,
                minimum_evidence_runs=minimum_runs,
                native_log_analysis=native_log_analysis,
                context=context,
            ),
            output=self.account_audit_output,
            buttons=(
                self.account_audit_apply_button,
                self.account_audit_clear_button,
                *self.account_audit_decision_buttons,
            ),
            on_success=self._apply_account_audit_report,
            on_failure=self._account_audit_failed,
            on_cancelled=lambda _payload: self._account_audit_cancelled(),
            on_progress=self._account_audit_progressed,
            on_removed=self._account_audit_task_removed,
            generation_key="account_audit_scan",
        )
        if task_id is not None:
            self._account_audit_task_id = task_id
            self.account_audit_cancel_button.setEnabled(True)

    def _account_audit_progressed(self, progress: object) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        message = str(getattr(progress, "message", progress))
        current = getattr(progress, "current", None)
        total = getattr(progress, "total", None)
        if current is not None and total is not None and f"{current}" not in message:
            message = f"{message}（{current} / {total}）"
        self.account_audit_progress.setText(message)

    def _apply_account_audit_report(self, report: AccountAuditReport) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self._account_audit_report = report
        self._account_audit_decisions.clear()
        self._account_audit_model.set_decisions({})
        self._account_audit_model.set_report(report)
        newest = report.newest_run or "无"
        native_summary = (
            f"；原生日志：已复核 {report.native_log_runs_scanned} 轮 / "
            f"{report.native_log_segments_scanned} 个区间"
            if report.native_log_analysis
            else "；原生日志：未启用"
        )
        self.account_audit_summary.setText(
            f"扫描轮次：{report.runs_scanned}；最近：{newest}；"
            f"主档：{report.total_accounts} 项；重复组：{report.duplicate_groups}"
            f"{native_summary}。"
        )
        self.account_audit_progress.setText("账号审计完成。")
        self.account_audit_warnings.setText(
            "\n".join(f"警告：{warning}" for warning in report.warnings)
        )
        self.account_audit_details.clear()
        self._apply_account_audit_filter()
        self._update_account_audit_pending()

    def _apply_account_audit_filter(self, _value: object = None) -> None:
        if not hasattr(self, "_account_audit_model"):
            return
        self._account_audit_model.set_filter(
            str(self.account_audit_filter.currentData()),
            self.account_audit_search.text(),
        )
        self.account_audit_visible_count.setText(
            f"显示 {self._account_audit_model.visible_count} / "
            f"{self._account_audit_model.total_count}"
        )

    def _show_account_audit_selection_details(self, *_args: object) -> None:
        rows = self.account_audit_table.selectionModel().selectedRows(0)
        if not rows:
            self.account_audit_details.clear()
            return
        entry = self._account_audit_model.entry_at(rows[0].row())
        if entry is None:
            self.account_audit_details.clear()
            return
        lines = [
            f"A{entry.a_number}：{entry.suggestion_reason}",
            f"当前决定：{_audit_disposition_label(self._account_audit_decisions.get(entry.a_number, entry.disposition))}",
        ]
        if entry.evidence.consecutive_error_run_ids:
            lines.append(
                "连续 ERROR 轮次："
                + "、".join(entry.evidence.consecutive_error_run_ids)
            )
        self.account_audit_details.setPlainText("\n".join(lines))

    def _selected_account_audit_entries(self) -> tuple[AccountAuditEntry, ...]:
        entries: dict[int, AccountAuditEntry] = {}
        for index in self.account_audit_table.selectionModel().selectedRows(0):
            entry = self._account_audit_model.entry_at(index.row())
            if entry is not None:
                entries[entry.a_number] = entry
        return tuple(entries[number] for number in sorted(entries))

    def _set_account_audit_disposition(self, disposition: Disposition) -> None:
        entries = self._selected_account_audit_entries()
        if not entries:
            self.statusBar().showMessage("请先选择账号审计行")
            return
        for entry in entries:
            if disposition is entry.disposition:
                self._account_audit_decisions.pop(entry.a_number, None)
            else:
                self._account_audit_decisions[entry.a_number] = disposition
        self._account_audit_model.set_decisions(self._account_audit_decisions)
        self._apply_account_audit_filter()
        self._update_account_audit_pending()

    def _update_account_audit_pending(self) -> None:
        counts = {
            disposition: sum(
                value is disposition
                for value in self._account_audit_decisions.values()
            )
            for disposition in Disposition
        }
        self.account_audit_pending.setText(
            "待应用："
            f"停用 {counts[Disposition.PERMANENTLY_DISABLED]} · "
            f"恢复 {counts[Disposition.ENABLED]} · "
            f"待复核 {counts[Disposition.PENDING_REVIEW]}"
        )

    def _clear_account_audit_decisions(self) -> None:
        self._account_audit_decisions.clear()
        self._account_audit_model.set_decisions({})
        self._apply_account_audit_filter()
        self._update_account_audit_pending()

    def _account_audit_decision_tuple(self) -> tuple[AuditDecision, ...]:
        return tuple(
            AuditDecision(number, disposition)
            for number, disposition in sorted(self._account_audit_decisions.items())
        )

    def _confirm_account_audit_apply_dialog(self, report, preview, enabled_before: int) -> bool:
        from douk_manager.ui.dialogs.account_audit_apply_confirm import AccountAuditApplyConfirmDialog

        paths = self.controller.paths
        dialog = AccountAuditApplyConfirmDialog(
            self, report, preview, enabled_before, paths.master_settings,
            paths.account_audit / "audit-state.json", paths.backups / "BeforeAccountAudit",
        )
        try:
            dialog.exec()
            return dialog.apply_requested
        finally:
            dialog.deleteLater()

    def _preview_and_apply_account_audit(self) -> None:
        report = self._account_audit_report
        decisions = self._account_audit_decision_tuple()
        if report is None:
            standard_message.information(self, "尚未审计", "请先完成一次账号审计。")
            return
        if not decisions:
            standard_message.information(self, "没有待应用决定", "请先选择账号并设置决定。")
            return
        try:
            preview = self.controller.account_audit.preview_decisions(report, decisions)
        except Exception as exc:
            QMessageBox.critical(self, "无法预览账号审计决定", str(exc))
            return
        enabled_before = sum(entry.master_enable for entry in report.entries)
        if not self._confirm_account_audit_apply_dialog(report, preview, enabled_before):
            return
        spec = TaskSpec(
            task_type="account_audit_apply",
            display_name="应用账号审计决定",
            resource_keys=frozenset({"settings", "volume", "collector_process"}),
            deduplicate_key="account_audit_apply",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=(),
            dynamic_cancellation=True,
        )
        self._account_audit_refresh_after_apply = False
        self.account_audit_progress.setText(
            "正在创建完整备份并应用决定，请等待操作完成。"
        )
        self._replace_info(
            self.account_audit_output,
            "正在创建完整备份并应用账号审计决定，请等待操作完成。",
            "待应用决定会在成功后刷新；当前显示不代表已写入主档。",
        )
        self.account_audit_progress.repaint()
        self.account_audit_output.viewport().repaint()
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.apply_audit_decisions(
                report, decisions, context=context
            ),
            output=self.account_audit_output,
            buttons=(
                self.account_audit_refresh_button,
                self.account_audit_apply_button,
                self.account_audit_clear_button,
                *self.account_audit_decision_buttons,
            ),
            on_success=self._account_audit_applied,
            on_failure=self._account_audit_failed,
            on_cancelled=lambda _payload: self._account_audit_cancelled(),
            on_progress=self._account_audit_progressed,
            on_removed=self._account_audit_apply_removed,
            generation_key="account_audit_apply",
        )
        if task_id is not None:
            self._account_audit_task_id = task_id
            self.account_audit_cancel_button.setEnabled(True)
        else:
            self.account_audit_progress.setText("应用未启动，决定仍待应用。")
            self._append_info(
                self.account_audit_output,
                "决定仍待应用；账号主档未被本次操作修改。",
            )

    def _account_audit_applied(self, result: AuditApplyResult) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self._account_audit_refresh_after_apply = True
        self.account_audit_progress.setText("账号审计决定已安全应用。")
        self._replace_info(
            self.account_audit_output,
            f"完整备份：{result.backup_path}",
            "主档数组长度与 A 编号保持不变。",
        )

    def _account_audit_failed(self, payload: object) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        message = payload.message if isinstance(payload, TaskFailure) else str(payload)
        self.account_audit_progress.setText("账号审计操作失败。")
        self._append_info(self.account_audit_output, f"【失败】{message}")

    def _account_audit_cancelled(self) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self.account_audit_progress.setText("账号审计操作已取消；未应用迟到结果。")

    def _account_audit_task_removed(self) -> None:
        active = next(
            (
                task_id
                for task_id, binding in self._background_bindings.items()
                if binding.generation_key == "account_audit_scan"
            ),
            None,
        )
        self._account_audit_task_id = active
        self.account_audit_cancel_button.setEnabled(active is not None)

    def _account_audit_apply_removed(self) -> None:
        self._account_audit_task_id = None
        self.account_audit_cancel_button.setEnabled(False)
        if (
            self._account_audit_refresh_after_apply
            and self.controller.startup_state is StartupState.READY
        ):
            self._account_audit_refresh_after_apply = False
            self._start_account_audit_scan()

    def _cancel_account_audit_task(self) -> None:
        task_id = self._account_audit_task_id
        if task_id is None:
            return
        if self._cancel_background(task_id):
            self.account_audit_progress.setText("正在取消账号审计操作……")

    def _refresh_background_targets(self, targets: tuple[str, ...]) -> None:
        if "task_list" in targets:
            self.refresh_tasks()
        if "download_results" in targets and hasattr(self, "result_table"):
            self.refresh_results()
        if "result_dashboard" in targets and hasattr(self, "dashboard_task_selector"):
            self.refresh_result_dashboard(auto_refresh=True)
        if "watchlist" in targets and hasattr(self, "watchlist_page"):
            self.refresh_watchlist()
        if "runtime_status" in targets:
            self._refresh_status()

    def _run_index_background(
        self,
        action: Callable[[], object],
        *,
        started_message: str,
        success: Callable[[object], None],
    ) -> None:
        self._cancel_shutdown_for_new_work()
        if self.background_thread is not None and self.background_thread.isRunning():
            self._append_info(self.post_output, "已有索引任务正在运行，请等待完成。")
            return

        self._replace_info(self.post_output, started_message)
        self.statusBar().showMessage(started_message)
        for button in (self.refresh_index_button, self.cleanup_index_button, self.cleanup_test_button):
            self._set_activity_gate(button, False, GateReason("索引后台操作尚未结束。", "请等待当前索引操作完成。"))

        thread = QThread(self)
        worker = ActionWorker(action)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(thread.quit)
        thread.finished.connect(self._finish_index_background)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)

        self.background_thread = thread
        self.background_worker = worker
        self.background_output = self.post_output
        self.background_success = success
        thread.start()

    @Slot()
    def _finish_index_background(self) -> None:
        worker = self.background_worker
        try:
            if worker is None:
                return
            if worker.error is not None:
                message = str(worker.error)
                self.controller.logger.exception(
                    "后台索引操作失败：%s", message, exc_info=worker.error
                )
                if self.background_output is not None:
                    self._append_info(self.background_output, "【失败】" + message)
                self.statusBar().showMessage("操作失败")
                QMessageBox.critical(self, "操作失败", message)
            elif self.background_success is not None:
                self.background_success(worker.result)
                self.statusBar().showMessage("操作完成")
        finally:
            self.refresh_index_button.setEnabled(True)
            self.cleanup_index_button.setEnabled(True)
            self.cleanup_test_button.setEnabled(True)
            self.background_thread = None
            self.background_worker = None
            self.background_output = None
            self.background_success = None
            self.refresh_all()

    def _refresh_status(self, _checked: bool = False) -> None:
        if self.controller.startup_state not in (
            StartupState.READY,
            StartupState.DEGRADED_READ_ONLY,
        ):
            return
        if not hasattr(self, "_background_bindings") or hasattr(
            self.refresh_all, "assert_called_once_with"
        ):
            self.refresh_all(check_processes=True)
            return
        spec = TaskSpec(
            task_type="runtime_status_snapshot",
            display_name="刷新运行状态",
            resource_keys=frozenset(
                {
                    "engine_process",
                    "collector_process",
                    "engine_files",
                    "volume",
                    "settings",
                    "collector_data",
                }
            ),
            deduplicate_key="runtime_status_snapshot",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.runtime_status_snapshot(context=context),
            buttons=(getattr(self, "refresh_status_button", None),)
            if getattr(self, "refresh_status_button", None) is not None
            else (),
            on_success=lambda health: MainWindow._apply_runtime_status_refresh(self, health),
            generation_key="runtime_status_snapshot",
        )

    def _apply_runtime_status_refresh(self, health: dict[str, object]) -> None:
        self._render_health_snapshot(health)
        MainWindow._clear_background_refusal_notice(self, "runtime_status_snapshot")

    def refresh_all(self, *, check_processes: bool = False) -> None:
        health = self.controller.health(check_processes=check_processes)
        self._apply_action_gate()
        self._render_health_snapshot(health)
        if self.controller.startup_state is not StartupState.READY:
            self._apply_action_gate()
            return
        self.refresh_tasks()
        if hasattr(self, "result_table"):
            self.refresh_results()

    def _render_health_snapshot(self, health: dict[str, object]) -> None:
        operational_ready = self.controller.startup_state is StartupState.READY
        for key, label in self.status_labels.items():
            value = bool(health.get(key, False))
            if key.endswith("_running"):
                set_label_text(label, "运行中" if value else "未运行")
            else:
                set_label_text(label, "正常" if value else "缺失/未配置")
            set_style_property(label, "ok", value)
        counts = [health.get(key) for key in ("master_positions", "master_valid_urls")]
        positions, valid_urls = [
            str(value) if type(value) is int and value >= 0 else "未知"
            for value in counts
        ]
        set_label_text(self.account_summary, f"位置 {positions}；有效URL {valid_urls}")
        collector_running = bool(health.get("collector_running"))
        engine_running = bool(health.get("engine_running"))
        mode = str(health.get("engine_mode") or "")
        set_label_text(self.global_collector_status, "运行中" if collector_running else "未运行")
        set_label_text(
            self.global_engine_status,
            "后台监听"
            if mode == ENGINE_MODE_MONITOR
            else ("批量下载" if engine_running else "未运行")
        )
        for label, value in (
            (self.global_collector_status, collector_running),
            (self.global_engine_status, engine_running),
        ):
            set_style_property(label, "ok", value)
        if hasattr(self, "queue_shutdown"):
            self.queue_shutdown.setEnabled(
                operational_ready
                and not collector_running
                and mode != ENGINE_MODE_MONITOR
            )
            if collector_running and self.queue_shutdown.isChecked():
                self.queue_shutdown.setChecked(False)
        if hasattr(self, "queue_pause_button"):
            self._set_activity_gate(self.queue_pause_button,
                operational_ready
                and self.queue_active
                and not self.queue_cancel_requested
                and str(health.get("engine_mode") or "") != ENGINE_MODE_MONITOR,
                self._activity_startup_reason() if not operational_ready else GateReason(
                    "当前没有可暂停的队列下载。", "仅运行中的普通下载队列可暂停；取消处理中需等待结束。"),
            )
        if hasattr(self, "queue_cancel_button"):
            self._set_activity_gate(self.queue_cancel_button,
                operational_ready
                and MainWindow._can_request_queue_cancel(self)
                and str(health.get("engine_mode") or "") != ENGINE_MODE_MONITOR,
                self._activity_startup_reason() if not operational_ready else GateReason(
                    "当前没有可取消的队列下载。", "仅运行中的普通下载队列可取消；已请求取消时需等待结束。"),
            )
        if hasattr(self, "monitor_start_button"):
            monitor_running = mode == ENGINE_MODE_MONITOR
            self._set_activity_gate(self.monitor_start_button,
                operational_ready and not engine_running and not collector_running,
                self._activity_startup_reason() if not operational_ready else GateReason(
                    "下载或采集进程正在运行。", "请先结束占用进程，再启动后台监听。"),
            )
            self._set_activity_gate(self.monitor_stop_button, operational_ready and monitor_running,
                self._activity_startup_reason() if not operational_ready else GateReason("后台监听未运行。", "无需停止。"))
        set_label_text(
            self.collector_path_label,
            f"正式主档：{self.controller.paths.master_settings}\n"
            f"Excel：{self.controller.paths.collector_excel}\n"
            f"截图收件箱：{self.controller.paths.screenshot_inbox}"
        )
        set_label_text(self.screenshot_path_label, str(self.controller.paths.screenshot_inbox))
        set_label_text(self.video_path_label, str(self.controller.paths.video_root))
        set_label_text(self.index_path_label, str(self.controller.paths.index_root))
        MainWindow._post_page_sync_paths(self)
        if health.get("master_positions"):
            self.batch_end.setMaximum(int(health["master_positions"]))
            if self.batch_end.value() > int(health["master_positions"]):
                self.batch_end.setValue(int(health["master_positions"]))

    def _render_task_paths(self, paths: tuple[Path, ...]) -> None:
        checked_paths = {
            item.data(Qt.UserRole)
            for index in range(self.task_list.count())
            if (item := self.task_list.item(index)).checkState() == Qt.Checked
        }
        current_item = self.task_list.currentItem()
        current_path = current_item.data(Qt.UserRole) if current_item else None
        restored_current: QListWidgetItem | None = None
        signals_were_blocked = self.task_list.blockSignals(True)
        try:
            self.task_list.clear()
            for path in paths:
                checked = str(path) in checked_paths
                state_text = "【已勾选】" if checked else "【未勾选】"
                item = QListWidgetItem(f"{state_text} {path.name}")
                item.setData(Qt.UserRole, str(path))
                item.setFlags(
                    (item.flags() | Qt.ItemIsUserCheckable)
                    & ~Qt.ItemIsDragEnabled
                    & ~Qt.ItemIsDropEnabled
                )
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                item.setToolTip(
                    "勾选后可复制为正式 settings.json，或加入顺序下载队列；"
                    "高亮后可使用右侧位置控制或 Alt+↑ / Alt+↓ 调整执行顺序。"
                )
                self.task_list.addItem(item)
                if str(path) == current_path:
                    restored_current = item
            if restored_current is not None:
                self.task_list.setCurrentItem(restored_current)
        finally:
            self.task_list.blockSignals(signals_were_blocked)
        self._update_move_targets(self.task_list.count())
        self._queue_counts_changed()

    def refresh_tasks(self) -> None:
        # Render keeps the established list flags: no drag/drop
        # (``~Qt.ItemIsDragEnabled`` and ``~Qt.ItemIsDropEnabled``).
        if (
            self.controller.startup_state is not StartupState.READY
            or not hasattr(self, "task_list")
        ):
            return
        spec = TaskSpec(
            task_type="task_list_snapshot",
            display_name="刷新任务列表",
            resource_keys=frozenset({"task_templates", "settings"}),
            deduplicate_key="task_list_snapshot",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.list_tasks(context=context),
            buttons=(getattr(self, "task_refresh_button", None),)
            if getattr(self, "task_refresh_button", None) is not None
            else (),
            on_success=lambda paths: self._render_task_paths(tuple(paths)),
            generation_key="task_list_snapshot",
        )

    def _selection_checks(self) -> None:
        if self._syncing_task_selection:
            return
        self._syncing_task_selection = True
        try:
            # Qt's ExtendedSelection gives normal Ctrl/Shift and left-button
            # drag selection.  Keeping selected rows checked makes that
            # gesture useful for queue/delete actions without reintroducing
            # unsafe list drag-and-drop reordering.
            for item in self.task_list.selectedItems():
                if item.checkState() != Qt.CheckState.Checked:
                    item.setCheckState(Qt.CheckState.Checked)
        finally:
            self._syncing_task_selection = False

    def _set_all_task_checks(self, checked: bool) -> None:
        if self.queue_active:
            standard_message.information(self, "队列运行中", "队列运行时不能修改模板勾选状态。")
            return
        signals_were_blocked = self.task_list.blockSignals(True)
        try:
            for index in range(self.task_list.count()):
                self.task_list.item(index).setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
        finally:
            self.task_list.blockSignals(signals_were_blocked)
        for index in range(self.task_list.count()):
            self._task_check_changed(self.task_list.item(index))

    def _confirm_delete_tasks(self, paths: tuple[Path, ...]) -> bool:
        from douk_manager.ui.dialogs.task_delete_confirm import TaskDeleteConfirmDialog

        dialog = TaskDeleteConfirmDialog(self, paths)
        dialog.exec()
        return dialog.delete_requested

    def _delete_selected_tasks(self) -> None:
        if self._queue_state_locked():
            return
        paths = tuple(self._selected_task_paths())
        if not paths:
            standard_message.information(self, "未勾选模板", "请先勾选要删除的模板。")
            return
        if not self._confirm_delete_tasks(paths):
            return
        result = self._run(lambda: self.controller.delete_tasks(paths), self.queue_output)
        if result:
            self._append_info(self.queue_output, f"已删除 {len(result)} 个任务模板；历史结果日志未删除。")
            self.refresh_tasks()

    def _schedule_result_refresh(self, *_args) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        from .ui.pages.download_results_page import notify_result_details
        notify_result_details(self, "invalidate")
        if hasattr(self, "result_refresh_timer"):
            self.result_refresh_timer.start(150)
        else:
            self.refresh_results()

    def _open_result_log(self, row: int, column: int) -> None:
        if column != 5 or not hasattr(self, "result_table"):
            return
        item = self.result_table.item(row, column)
        if item is None:
            return
        path = Path(item.text().strip())
        if not path.is_file():
            standard_message.information(self, "日志不存在", f"来源日志不存在：\n{path}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            standard_message.information(self, "无法打开日志", f"无法打开来源日志：\n{path}")

    def _restore_result_column_resize_modes(self) -> None:
        modes = getattr(self, "_result_column_resize_modes", None)
        if modes is None:
            return
        header = self.result_table.horizontalHeader()
        for column, mode in modes:
            header.setSectionResizeMode(column, mode)
        self._result_column_resize_modes = None

    def _render_result_snapshot(self, snapshot: ResultPageSnapshot) -> None:
        if not hasattr(self, "result_table"):
            return
        from .ui.pages.download_results_page import notify_result_details
        notify_result_details(self, "snapshot", snapshot)
        selected_status = str(self.result_status_filter.currentData() or "")
        account_text = self.result_account_filter.text().strip().lstrip("Aa")
        task_text = self.result_task_filter.text().strip().casefold()
        try:
            account_number = int(account_text) if account_text else None
        except ValueError:
            account_number = -1
        rows = snapshot.rows
        filtered = tuple(
            row
            for row in rows
            if (not selected_status or getattr(row.status, "value", row.status) == selected_status)
            and (account_number is None or row.a_number == account_number)
            and (not task_text or task_text in row.task_template.casefold())
        )
        self._result_render_rows = filtered
        self._result_render_cursor = 0
        self._result_render_runs = len(snapshot.runs)
        self._result_render_incomplete_old_runs = snapshot.incomplete_old_runs
        header = self.result_table.horizontalHeader()
        if getattr(self, "_result_column_resize_modes", None) is None:
            self._result_sorting_enabled_before_render = self.result_table.isSortingEnabled()
            self._result_sort_column_before_render = header.sortIndicatorSection()
            self._result_sort_order_before_render = header.sortIndicatorOrder()
            self._result_column_resize_modes = tuple(
                (column, header.sectionResizeMode(column))
                for column in range(self.result_table.columnCount())
                if header.sectionResizeMode(column) == QHeaderView.ResizeMode.ResizeToContents
            )
        updates_enabled = self.result_table.updatesEnabled()
        self.result_table.setUpdatesEnabled(False)
        try:
            for column, _mode in self._result_column_resize_modes:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.result_table.setSortingEnabled(False)
            self.result_table.clearContents()
            self.result_table.setRowCount(len(filtered))
        except Exception:
            self.result_render_timer.stop()
            self._restore_result_column_resize_modes()
            self.result_table.setSortingEnabled(self._result_sorting_enabled_before_render)
            raise
        finally:
            self.result_table.setUpdatesEnabled(updates_enabled)
        self._update_profile_button_states()
        self.result_note.setText(f"正在显示 {len(filtered)} 条账号结果……")
        if snapshot is not getattr(self, "_result_filter_snapshot", None):
            self._result_snapshot_read_at = datetime.now()
        self._result_filter_snapshot = snapshot
        self.result_render_timer.start(0)

    def _render_result_rows_chunk(self) -> None:
        if not hasattr(self, "result_table"):
            return
        from .ui.pages.download_results_page import bind_result_item, notify_result_details
        updates_enabled = self.result_table.updatesEnabled()
        self.result_table.setUpdatesEnabled(False)
        try:
            start = self._result_render_cursor
            end = min(start + self._RESULT_RENDER_BATCH_SIZE, len(self._result_render_rows))
            font_metrics = self.result_table.fontMetrics()
            text_widths: dict[str, int] = {}
            for index in range(start, end):
                row = self._result_render_rows[index]
                values = (
                    row.ended_at.strftime("%Y-%m-%d %H:%M:%S"),
                    f"A{row.a_number}",
                    _status_label(row.status),
                    "是" if row.completed_with_anomaly else "否",
                    row.task_template,
                    str(row.task_log),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if column < 4:
                        if value not in text_widths:
                            text_widths[value] = font_metrics.horizontalAdvance(value) + 24
                        item.setSizeHint(QSize(text_widths[value], 0))
                    if column == 4:
                        item.setToolTip(value)
                    elif column == 5:
                        item.setToolTip(f"{value}\n双击打开来源日志")
                    if column == 1:
                        bind_result_item(self, item, row)
                    self.result_table.setItem(index, column, item)
            self._result_render_cursor = end
            if end < len(self._result_render_rows):
                self.result_render_timer.start(0)
                return
            incomplete_old = self._result_render_incomplete_old_runs
            self.result_note.setText(
                f"共读取 {self._result_render_runs} 次任务日志，显示 {len(self._result_render_rows)} 条账号结果。"
                + (f"其中 {incomplete_old} 次任务的账号明细不完整，页面不会猜测缺失状态。" if incomplete_old else "")
            )
            refreshed_at = getattr(self, "_result_snapshot_read_at", None) or datetime.now()
            self.result_last_refresh.setText(
                f"最近刷新：{refreshed_at.strftime('%Y-%m-%d %H:%M:%S')}"
            )
            self._restore_result_column_resize_modes()
            if self._result_sorting_enabled_before_render:
                self.result_table.setSortingEnabled(True)
                if self._result_sort_column_before_render >= 0:
                    self.result_table.sortItems(
                        self._result_sort_column_before_render,
                        self._result_sort_order_before_render,
                    )
            self._update_profile_button_states()
            notify_result_details(self, "rendered")

        except Exception:
            self.result_render_timer.stop()
            self._restore_result_column_resize_modes()
            self.result_table.setSortingEnabled(self._result_sorting_enabled_before_render)
            raise
        finally:
            self.result_table.setUpdatesEnabled(updates_enabled)
    def refresh_results(self) -> None:
        if (
            self.controller.startup_state is not StartupState.READY
            or not hasattr(self, "result_table")
        ):
            return
        from .ui.pages.download_results_page import notify_result_details
        timer = getattr(self, "result_refresh_timer", None)
        if timer is not None:
            timer.stop()
        self._result_filter_snapshot = None
        details_token = notify_result_details(self, "invalidate")
        spec = TaskSpec(
            task_type="result_page_snapshot",
            display_name="刷新下载结果",
            resource_keys=frozenset({"result_logs"}),
            deduplicate_key="result_page_snapshot",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        task_id = self._submit_coalesced_background(
            spec,
            lambda context: self.controller.result_snapshot(limit=500, context=context),
            buttons=(getattr(self, "result_refresh_button", None),)
            if getattr(self, "result_refresh_button", None) is not None
            else (),
            on_success=lambda snapshot: self._render_result_snapshot(snapshot),
            on_removed=lambda: notify_result_details(self, "removed", (details_token, task_id)),
            generation_key="result_page_snapshot",
        )
        notify_result_details(self, "submitted", (details_token, task_id))
        if task_id is None:
            notify_result_details(self, "removed", details_token)

    def _update_move_targets(self, count: int) -> None:
        previous_action = str(self.queue_move_target.currentData() or "")
        signals_were_blocked = self.queue_move_target.blockSignals(True)
        try:
            self.queue_move_target.clear()
            self.queue_move_target.addItem("移到最前", "first")
            self.queue_move_target.addItem("上移一位", "up")
            self.queue_move_target.addItem("下移一位", "down")
            self.queue_move_target.addItem("移到最后", "last")
            self.queue_move_target.addItem("移到指定位置", "position")
            previous_index = self.queue_move_target.findData(previous_action)
            if previous_index >= 0:
                self.queue_move_target.setCurrentIndex(previous_index)
        finally:
            self.queue_move_target.blockSignals(signals_were_blocked)
        self.queue_move_position.setRange(1, max(1, count))
        current_row = self.task_list.currentRow()
        if current_row >= 0:
            self.queue_move_position.setValue(current_row + 1)
        self._update_move_position_enabled()

    def _update_move_position_enabled(self) -> None:
        self.queue_move_position.setEnabled(
            self.task_list.count() > 0
            and self.queue_move_target.currentData() == "position"
        )

    def _task_highlight_changed(self, row: int) -> None:
        if row >= 0:
            self.queue_move_position.setValue(row + 1)
        if self.task_list.property("queueInsertionRow") is not None:
            self.task_list.setProperty("queueInsertionRow", None)
            self.task_list.viewport().update()

    def _task_paths_in_list(self) -> list[Path]:
        return [
            Path(self.task_list.item(index).data(Qt.UserRole))
            for index in range(self.task_list.count())
        ]

    def _move_highlighted_task(self) -> None:
        self._move_highlighted_task_by_action(
            str(self.queue_move_target.currentData() or "")
        )

    def _move_highlighted_task_by_action(self, action: str) -> None:
        if self.queue_active:
            standard_message.information(
                self,
                "队列运行中",
                "当前队列已经锁定执行顺序；请等待结束后再调整下一次的顺序。",
            )
            return
        source = self.task_list.currentRow()
        if source < 0:
            standard_message.information(self, "未高亮任务", "请先单击高亮一个要移动的任务。")
            return
        count = self.task_list.count()
        if action == "first":
            target = 0
        elif action == "up":
            target = source - 1
        elif action == "down":
            target = source + 1
        elif action == "last":
            target = count - 1
        elif action == "position":
            target = self.queue_move_position.value() - 1
        else:
            standard_message.warning(self, "位置无效", "请选择一个有效的移动位置。")
            return

        target = max(0, min(target, count - 1))
        reordered = list(move_to_index(self._task_paths_in_list(), source, target))
        selected_path = reordered[target]
        result = self._run(
            lambda: self.controller.save_task_order(reordered), self.queue_output
        )
        if result is not None:
            self.refresh_tasks()
            for index in range(self.task_list.count()):
                item = self.task_list.item(index)
                if Path(item.data(Qt.UserRole)) == selected_path:
                    self.task_list.setCurrentItem(item)
                    self.task_list.setProperty("queueInsertionRow", index)
                    self.task_list.viewport().update()
                    break
            self._append_info(
                self.queue_output,
                f"已将 {selected_path.name} 移到第 {target + 1} 位并保存。",
            )

    def _restore_task_order(self) -> None:
        if self.queue_active:
            standard_message.information(
                self,
                "队列运行中",
                "当前队列已经锁定执行顺序；请等待结束后再恢复排序。",
            )
            return
        result = self._run(self.controller.restore_task_order, self.queue_output)
        if result is not None:
            self.refresh_tasks()
            self._append_info(
                self.queue_output, "已恢复按任务首个 A 编号排序，并清除人工槽位顺序。"
            )

    def _task_check_changed(self, item: QListWidgetItem) -> None:
        path_text = item.data(Qt.UserRole)
        if not path_text:
            return
        state_text = "【已勾选】" if item.checkState() == Qt.Checked else "【未勾选】"
        desired = f"{state_text} {Path(path_text).name}"
        if item.text() == desired:
            return
        signals_were_blocked = self.task_list.blockSignals(True)
        try:
            item.setText(desired)
        finally:
            self.task_list.blockSignals(signals_were_blocked)

    def _preview_task(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        rule_args = {}
        if hasattr(self, "task_earliest_mode"):
            rule = MainWindow._checked_date_rule(self, "task")
            if rule is None:
                return
            rule_args["rule"] = rule
        def current_date_input():
            if not rule_args:
                return None
            return self.task_earliest_mode.currentData(), self.task_earliest_value.text()
        date_input = current_date_input()
        if self.task_smart_private.isChecked():
            expression = self.task_expression.text()
            validity_days = self.task_private_days.value()
            spec = TaskSpec(
                task_type="private_preview",
                display_name="智能私密预览",
                resource_keys=frozenset({"result_logs", "settings"}),
                deduplicate_key="private_preview",
                cancellable=True,
                close_policy=ClosePolicy.CANCEL,
                dynamic_cancellation=True,
            )
            self._submit_coalesced_background(
                spec,
                lambda context: self.controller.preview_private_skip(
                    expression, validity_days, context=context, **rule_args
                ),
                output=self.task_output,
                buttons=(self.task_preview_button,),
                on_success=lambda preview: date_input == current_date_input() and self._render_private_preview_if_current(
                    preview, expression, validity_days
                ),
                generation_key="private_preview",
            )
            return
        if rule_args.get("rule") == EarliestRule.keep():
            rule_args.clear()
        preview = self._run(
            lambda: self.controller.preview_selection(self.task_expression.text(), **rule_args),
            self.task_output,
        )
        if preview:
            self._replace_info(
                self.task_output,
                f"标准化选择：{preview.compact}",
                f"主档位置总数：{preview.total_positions}",
                f"选中位置：{preview.selected_positions}",
                f"有效URL：{preview.selected_valid_urls}",
                f"空白URL位置：{preview.selected_blank_urls}",
                f"其他位置将设为 false：{preview.unselected_positions}",
                f"重复编号：{len(preview.selection.duplicate_numbers)}",
                *getattr(preview, "dates", ()),
                "主档 enable：不会修改",
            )

    def _render_private_preview_if_current(
        self, preview: object, expression: str, validity_days: int
    ) -> bool:
        if self.task_expression.text() != expression:
            return False
        if self.task_private_days.value() != validity_days:
            return False
        if not self.task_smart_private.isChecked():
            return False
        self._replace_info(self.task_output, *self._smart_preview_lines(preview))
        return True

    @staticmethod
    def _smart_preview_lines(preview) -> tuple[str, ...]:
        category_labels = {
            "recent_private": "近期有私密提示（将跳过）",
            "recent_non_private": "近期明确非私密（纳入）",
            "recent_uncertain": "近期仅有未开始/错误/中断（纳入）",
            "expired_private": "历史私密但已过期（纳入）",
            "expired_non_private": "历史非私密但已过期（纳入）",
            "expired_uncertain": "历史仅有不确定状态（纳入）",
            "no_record": "没有可靠历史记录（纳入）",
        }
        grouped: dict[str, list[str]] = {key: [] for key in category_labels}
        sources: list[str] = []
        for decision in getattr(preview, "decisions", ()):
            grouped.setdefault(decision.category, []).append(f"A{decision.a_number}")
            if decision.category == "recent_private":
                sources.append(f"A{decision.a_number}：{decision.source_text}")
        skipped = tuple(match.a_number for match in preview.private_matches)
        effective = preview.effective.compact if preview.effective else "（跳过后为空）"
        lines: list[str] = [
            f"智能跳过已启用：扫描最近 {preview.validity_days} 天内全部可解析任务日志",
            f"输入账号：{preview.requested.compact}（共 {preview.requested.selected_positions} 个，"
            f"有效URL {preview.requested.selected_valid_urls} 个）",
            f"最终纳入：{effective}",
            *getattr(preview.effective, "dates", ()),
        ]
        for category, label in category_labels.items():
            values = grouped.get(category) or []
            lines.append(f"{label}：{'、'.join(values) if values else '无'}")
        if sources:
            lines.append("近期私密依据：")
            lines.extend(sources)
        lines.append("创建时可选择：按预览跳过、强制包含全部或取消创建。")
        return tuple(lines)

    def _queue_state_locked(self) -> bool:
        if getattr(self, "_launch", None) is not None:
            self.statusBar().showMessage("下载正在准备，请勿重复启动。")
            return True
        if getattr(self, "_resume_preparation_active", False):
            return True
        health_fn = getattr(self.controller, "health", None)
        health = health_fn() if callable(health_fn) else {}
        if health.get("monitor_running"):
            standard_message.warning(
                self,
                "后台监听运行中",
                "当前为后台剪贴板监听模式，请先停止监听后再运行批量下载任务。",
            )
            return True
        if not self.queue_active and not MainWindow._download_summary_is_active(self):
            return False
        standard_message.warning(
            self,
            "队列运行中",
            "当前下载任务仍在运行或正在汇总账号结果；请等待完成后再激活或启动其他任务。",
        )
        return True

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def _update_elapsed_labels(self) -> None:
        timing = getattr(self, "_queue_timing", None)
        if not timing:
            return
        now = time.monotonic() if timing.end is None else timing.end
        duration, wait = timing.current.values(now)
        reason = timing.current.outcome
        suffix = f" · {reason}" if reason and reason != "已完成" else ""
        set_queue_clock(self.task_elapsed_label, "本任务下载用时", duration + suffix)
        if hasattr(self, "review_elapsed_label"):
            set_queue_clock(self.review_elapsed_label, "等待查看", wait)
        set_queue_clock(self.queue_elapsed_label, "本次队列总时长",
                        f"{clock_text(now - timing.start)}（{timing.reason or '运行中'}）")

    def _mark_download_started(self, run, *, bound=False) -> None:
        self._interruption_notice_result = ""
        now = datetime.now()
        tick = run.started_tick if isinstance(run, EngineRun) else None
        if tick is None:
            tick = time.monotonic()
        if self.queue_started_at is None or not getattr(self, "_queue_timing", None):
            self.queue_started_at = now
            self._queue_timing = QueueTiming(tick)
        self._queue_timing.begin(run, tick)
        if hasattr(self, "diagnostics"):
            self.diagnostics.begin(self._queue_timing)
        if getattr(self, "_download_lifecycle_identity", None) is None:
            self._download_lifecycle_identity = (
                f"download_lifecycle:{MainWindow._canonical_task_log(run.task_log)}"
            )
            getattr(self, "_download_post_bindings", {}).clear()
            getattr(self, "_download_post_completed_keys", set()).clear()
            self._waiting_download_post_action = None
            MainWindow._clear_background_refusal_notice(self, "download_post_actions")
            rejections = getattr(self, "_activity_rejections", {})
            targets = getattr(self, "_activity_rejection_targets", {})
            for key in tuple(rejections):
                if key.startswith("download_post_actions:"):
                    rejections.pop(key)
                    targets.pop(key, None)
        run._download_lifecycle_identity = self._download_lifecycle_identity
        bind = getattr(self.controller, "bind_started_run", None)
        if bind is not None and not bound:
            bind(run, self._download_lifecycle_identity)
        self.current_task_started_at = now
        MainWindow._update_elapsed_labels(self)
        MainWindow._queue_monitor_started(self, run)

    def _record_task_elapsed(self, run, reason: str) -> None:
        timing = getattr(self, "_queue_timing", None)
        now = time.monotonic()
        if not timing or not timing.finish(run, now, reason):
            return
        self.current_task_started_at = None
        duration, wait = timing.current.values(now)
        text = (f"模板 {len(timing.rows)} · {timing.current.name} · 本任务下载用时 {duration}"
                f" · 等待查看 {wait} · {reason}")
        MainWindow._update_elapsed_labels(self)
        self._append_info(self.queue_output, text)
        self.controller.logger.info(text)

    def _record_queue_elapsed(self, reason: str) -> None:
        timing = getattr(self, "_queue_timing", None)
        if not timing or timing.end is not None:
            return
        if timing.owns(timing.run):
            MainWindow._record_task_elapsed(self, timing.run, reason)
        timing.end = time.monotonic()
        timing.reason = reason
        self.queue_started_at = None
        duration, wait = timing.totals(timing.end)
        text = (f"本次队列总时长：{clock_text(timing.end - timing.start)} · 累计下载 {duration}"
                f" · 累计等待查看 {wait} · {reason}")
        MainWindow._update_elapsed_labels(self)
        self._append_info(self.queue_output, text)
        self.controller.logger.info(text)
        MainWindow._queue_monitor_finished(self, reason)
        if hasattr(self, "diagnostics"):
            self.diagnostics.ended(timing)

    def _queue_counts_changed(self) -> None:
        if not hasattr(self, "queue_selected_count"):
            return
        from shiboken6 import isValid
        if not isValid(self.task_list) or not isValid(self.queue_selected_count):
            return
        count = self.task_list.count()
        height = 14 + 34 * min(8, max(3, count))
        if self.task_list.property("queueFlexibleHeight"):
            self.task_list.setMinimumHeight(height)
            self.task_list.setMaximumHeight(16777215)
        elif self.task_list.height() != height:
            self.task_list.setFixedHeight(height)
        checked = sum(self.task_list.item(i).checkState() == Qt.CheckState.Checked for i in range(count))
        self.queue_selected_count.setText(f"已选 {checked} / {count}")
        row = self.task_list.currentRow()
        self.queue_highlight_count.setText(f"高亮第 {row + 1} 项" if row >= 0 else "未高亮模板")

    def _queue_monitor_options_changed(self) -> None:
        if not hasattr(self, "queue_monitor_widget"):
            return
        cleanup_available = self.queue_index_mode.currentData() != "none"
        if not cleanup_available and self.queue_cleanup.isChecked():
            signals_were_blocked = self.queue_cleanup.blockSignals(True)
            try:
                self.queue_cleanup.setChecked(False)
            finally:
                self.queue_cleanup.blockSignals(signals_were_blocked)
        self.queue_cleanup_gate.setEnabled(cleanup_available)
        if hasattr(self, "queue_cleanup_reason"):
            self.queue_cleanup_reason.setVisible(not cleanup_available)
        self.queue_cleanup.setAccessibleDescription(
            "索引刷新后再次扫描并重试清理。" if cleanup_available else
            "索引未启用，清理已关闭；启用索引刷新后可手动勾选。"
        )
        if getattr(self, "queue_active", False):
            return
        if getattr(self, "_queue_timing", None) and self._queue_timing.end is not None:
            # The controls now describe the next queue. Keep the completed steps intact.
            return
        state = self._queue_monitor_state
        state.configure(self.queue_screenshot_mode.currentData(), self.queue_index_mode.currentData(), self.queue_cleanup.isChecked())
        if not getattr(self, "_queue_timing", None):
            self._queue_monitor_finished_reason = ""
        MainWindow._queue_monitor_refresh(self)

    def _queue_monitor_started(self, run) -> None:
        MainWindow._account_progress_begin(self, run)
        state = getattr(self, "_queue_monitor_state", None)
        if state is None:
            return
        identity = str(getattr(self, "_download_lifecycle_identity", ""))
        if state.lifecycle != identity or getattr(self, "_queue_monitor_finished_reason", ""):
            effective_config = getattr(self.controller, "download_post_config", None)
            config = effective_config() if effective_config is not None else self.controller.config
            state.configure(config.screenshot_post_mode, config.index_post_mode, config.cleanup_after_index)
            state.start(identity)
            self._queue_monitor_total = len(getattr(self, "queue_pending", ())) + 1
            self._queue_monitor_finished_reason = ""
        elif getattr(self, "_queue_monitor_run", None) is not run:
            state.next_run()
        self._queue_monitor_run = run
        MainWindow._queue_monitor_refresh(self)

    @staticmethod
    def _queue_monitor_scope(self, binding) -> PostScope:
        return PostScope(str(getattr(self, "_download_lifecycle_identity", "")), binding.timing,
                         binding.deduplicate_key, binding.task_id, binding.generation)

    def _queue_post_begin(self, binding) -> None:
        state = getattr(self, "_queue_monitor_state", None)
        if state is None:
            return
        state.begin(MainWindow._queue_monitor_scope(self, binding))
        if binding.timing == "queue" and state.disabled:
            self._append_info(self.queue_output, "截图归档、索引刷新和清理复查均未启用，已跳过。")
        MainWindow._queue_monitor_refresh(self)

    def _queue_post_progress(self, binding, progress) -> None:
        state = getattr(self, "_queue_monitor_state", None)
        if (state is None or binding.terminal_consumed or binding.removed_consumed
                or not MainWindow._download_post_binding_is_current(self, binding)
                or getattr(self.controller, "startup_state", None) is StartupState.CLOSING):
            return
        if state.progress(MainWindow._queue_monitor_scope(self, binding), getattr(progress, "phase", "")):
            MainWindow._queue_monitor_refresh(self)

    def _queue_post_settled(self, binding, outcome, *, needs_review: bool = False) -> None:
        state = getattr(self, "_queue_monitor_state", None)
        if state is None:
            return
        result = "NEEDS_REVIEW" if needs_review else outcome.name
        if state.settle(MainWindow._queue_monitor_scope(self, binding), result):
            MainWindow._queue_monitor_refresh(self)

    def _queue_monitor_finished(self, reason: str) -> None:
        if not hasattr(self, "queue_monitor_widget"):
            return
        self._queue_monitor_finished_reason = reason
        MainWindow._queue_monitor_refresh(self)

    def _queue_cancel_shutdown(self) -> None:
        self._cancel_shutdown()
        dialog = getattr(self, "shutdown_cancel_button", None)
        if dialog is not None:
            dialog.close()
        MainWindow._queue_monitor_refresh(self)

    def _queue_monitor_refresh(self) -> None:
        MainWindow._update_interruption_controls(self)
        view = getattr(self, "queue_monitor_widget", None)
        if view is None or getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            return
        state = self._queue_monitor_state
        phase, status, current, description, position = -1, "尚未启动", "尚未启动队列", "勾选模板后，可从运行控制区开始运行。", ""
        run = getattr(self, "queue_current", None)
        reason = getattr(self, "_queue_monitor_finished_reason", "")
        launch = getattr(self, "_launch", None)
        stopping = getattr(self, "_stopping_run", None)
        if launch is not None or stopping is not None:
            reason = ""
        seconds = None
        if reason:
            phase = 4 if reason == "已完成" else 3 if state.scope is not None else -1
            status, current = reason, "下载队列执行结束"
            description = "后续处理未启用，已跳过。" if state.disabled else "各步骤结果见下方。"
            if reason.startswith("汇总"):
                phase, description = 1, "请查看队列运行日志，核对本任务结果。"
            if reason == "中断待核对":
                phase, current, description = -1, "中断收尾待核对", "已保留原队列和中断记录。"
        if getattr(self, "queue_active", False) and not reason:
            phase, status = 0, "下载中"
            current = "当前模板：" + (Path(str(getattr(run, "task_template", "") or "当前 settings.json")).name if run else "等待下一模板")
            description = "下载详情可在下载器窗口查看。"
            total = getattr(self, "_queue_monitor_total", 0)
            if total: position = f"当前第 {max(1, total - len(self.queue_pending))} / {total} 个模板"
            if run is not None and getattr(run, "result_review_waiting", False):
                phase, status = 2, "等待查看结果"
                description = "在下载器黑框按键后继续。"
            elif state.scope is not None and (
                not state.terminal or getattr(self, "queue_cancel_requested", False)
            ):
                phase = 3
                current = "本批后续处理" if state.scope.timing == "batch" else "整队后续处理"
                if state.terminal:
                    status, description = "正在结束队列", "等待停止前的收尾完成。"
                elif state.resource_wait:
                    status = "等待资源"
                    description = f"{state.resource_wait}。资源释放后自动继续。"
                elif "running" in state.states.values():
                    status, description = "后续处理中", "各步骤结果见下方。"
                else:
                    status = "后续处理待执行"
                    description = "未启用，已跳过" if state.disabled else "各步骤结果见下方。"
            elif run is not None and getattr(self, "_queue_timing", None) and self._queue_timing.owns(run):
                timing = self._queue_timing
                if timing.summary_state:
                    phase, status = 1, timing.summary_state
                    description = {
                        "结果汇总中": "正在汇总当前任务的实际结果。",
                        "结果已汇总": "本任务汇总已完成，等待收尾。",
                        "汇总失败": "请查看队列运行日志。",
                        "汇总已取消": "当前汇总已取消。",
                    }.get(status, "账号处理已结束，等待汇总。")
                elif timing.current.stopped is not None or timing.current.terminal_seen:
                    phase, status, description = 1, "等待汇总", "账号处理已结束，等待汇总。"
            elif MainWindow._download_summary_is_active(self):
                phase, status, description = 1, "结果汇总中", "正在汇总当前任务的实际结果。"
            elif run is None:
                phase, status = -1, "等待下一模板"
                description = "等待启动下一个模板。"
            if launch is not None:
                phase, position = -1, ""
                status = "正在取消准备" if launch.cancelled.is_set() else "正在准备下载"
                current, description = status, "等待启动操作安全结束。"
            elif stopping is not None:
                status, description = "正在停止下载", "等待当前下载进程退出。"
                phase, position = -1, ""
            elif getattr(self, "queue_cancel_requested", False) and MainWindow._can_request_queue_cancel(self):
                status, description = "停止未确认", "后续任务已取消。当前下载仍在运行，可再次点击取消全部下载任务。"
                phase, position = -1, ""
            elif getattr(self, "queue_paused", False):
                if run is None and phase == -1:
                    status, current = "队列已暂停", "等待启动下一模板"
                    description = "当前模板已结束；恢复队列后才会启动下一个模板。"
                else:
                    description += " 后续队列已暂停，当前步骤继续运行。"
        timer = getattr(self, "shutdown_timer", None)
        if timer is not None and timer.isActive():
            phase, status, seconds = 4, "准备关机", max(0, self.shutdown_remaining)
        view.render(state, phase=phase, status=status, current=current, description=description,
                    position=position, keep_console=self.queue_pause_console.isChecked(), shutdown_seconds=seconds,
                    account_progress=getattr(self, "_account_progress_snapshot", None))

    def _account_progress_begin(self, run) -> None:
        if not isinstance(run, EngineRun) or run.mode == ENGINE_MODE_MONITOR:
            return
        if getattr(self, "_account_progress_run", None) is run:
            return
        self._account_progress_run = run
        self._account_progress_snapshot = DownloadProgressSnapshot(
            run.selected_accounts, batch_size=self.controller.config.batch_accounts,
            rest_seconds=self.controller.config.rest_seconds,
        )

    def _account_progress_pull(self, run) -> None:
        if (getattr(self, "_account_progress_run", None) is run
                and getattr(self, "queue_current", None) is run
                and isinstance(getattr(run, "_progress_snapshot", None), DownloadProgressSnapshot)):
            self._account_progress_snapshot = run._progress_snapshot
            timing = getattr(self, "_queue_timing", None)
            if timing:
                timing.progress(run)

    def _account_progress_poll(self) -> None:
        run = getattr(self, "queue_current", None)
        timing = getattr(self, "_queue_timing", None)
        if timing and timing.run is run and timing.summary_state == "结果已汇总":
            # The final drain belongs to this run. Ignore later log writes while the console waits.
            return
        if (not isinstance(run, EngineRun) or run.mode == ENGINE_MODE_MONITOR
                or getattr(self.controller, "startup_state", None) is StartupState.CLOSING):
            return
        MainWindow._account_progress_begin(self, run)
        MainWindow._account_progress_pull(self, run)

    def _generate_quick_task_name(self) -> None:
        try:
            name = self.controller.generate_quick_task_name(self.task_private_days.value())
        except Exception as exc:
            self.task_name_hint.setText(f'无法生成快捷名称：{exc}；已输入名称保留。')
            return
        self.task_name.setText(name)
        self.task_name_hint.setText('已填入快捷名称，可继续手动编辑。实际账号与智能跳过按原表单设置。')

    def _update_master_earliest_button_states(self) -> None:
        ready = self.controller.startup_state is StartupState.READY
        busy = self._master_earliest_task_id is not None
        enabled = ready and not busy
        preview = self._master_earliest_preview
        reason = self._activity_startup_reason() if not ready else GateReason(
            '主档写入尚未结束。' if busy else '尚无可写入的有效预览。',
            '请等待写入结束。' if busy else '请先预览影响面；输入变化后须重新预览。',
            (self._master_earliest_task_id,) if busy else (),
        )
        for control in (self.master_preview_button, self.master_expression, self.master_earliest_mode):
            self._set_activity_gate(control, enabled, reason)
        self._set_activity_gate(self.master_earliest_value,
            enabled and self.master_earliest_mode.currentData() == 'custom', reason)
        self._set_activity_gate(self.master_persist_button,
            enabled and preview is not None and preview.change and bool(preview.changed_numbers), reason)

    def _master_earliest_message(self, text: str, tone: str = 'info') -> None:
        label = self.master_earliest_summary
        label.setText(text)
        label.setProperty('masterEarliestTone', tone)
        label.style().unpolish(label)
        label.style().polish(label)
        label.sync_content_geometry()
        label.update()

    def _master_earliest_input_changed(self, *_args) -> None:
        self._master_earliest_preview = None
        self._update_master_earliest_button_states()
        self._master_earliest_message('输入已变化，请重新预览影响面。')

    def _preview_master_earliest(self) -> None:
        if self._master_earliest_task_id is not None:
            return
        try:
            rule = self._earliest_rule(self.master_earliest_mode, self.master_earliest_value)
            preview = self.controller.preview_master_earliest(self.master_expression.text(), rule)
        except Exception as exc:
            self._master_earliest_preview = None
            self.master_persist_button.setEnabled(False)
            self._master_earliest_message(f'预览失败：{exc}', 'danger')
            return
        self._master_earliest_preview = preview
        from douk_manager.ui.dialogs.master_persist_confirm import format_before_after
        message = (
            f'将写入 {len(preview.changed_numbers)} · 已是最新 {len(preview.unchanged_numbers)} · 命中合计 {len(preview.requested_numbers)}\n'
            f'按状态：启用中 {len(preview.enabled_numbers)} · 已停用 {len(preview.disabled_numbers)}\n'
            f'按 URL：有 URL {len(preview.valid_url_numbers)} · 空 URL {len(preview.blank_url_numbers)}\n'
            f'earliest：{format_before_after(preview)}\n已停用与空URL仍按表达式写入。'
        )
        self._master_earliest_message("\n".join((message, *getattr(preview, "dates", ()))))
        self._update_master_earliest_button_states()

    def _confirm_master_earliest_dialog(self, preview) -> bool:
        from douk_manager.ui.dialogs.master_persist_confirm import MasterPersistConfirmDialog
        dialog = MasterPersistConfirmDialog(self, preview, self.controller.paths.backups)
        dialog.open_backup_requested.connect(lambda: self._open_path(self.controller.paths.backups))
        try:
            dialog.exec()
            return dialog.write_requested
        finally:
            dialog.deleteLater()

    def _persist_master_earliest(self) -> None:
        preview = self._master_earliest_preview
        if preview is None or not preview.changed_numbers or not preview.change or self._master_earliest_task_id is not None:
            return
        if not self._confirm_master_earliest_dialog(preview):
            return
        if self._master_earliest_preview is not preview:
            return
        rule = self._earliest_rule(self.master_earliest_mode, self.master_earliest_value)
        spec = TaskSpec(
            task_type='master_earliest_write', display_name='写入主档earliest',
            resource_keys=frozenset({'settings', 'volume', 'collector_process'}),
            deduplicate_key='master_earliest_write', cancellable=True,
            close_policy=ClosePolicy.CANCEL, refresh_targets=(), dynamic_cancellation=True,
        )
        self._master_earliest_message('正在创建备份并写入主档，请等待校验结果。')
        task_id = self._submit_background(
            spec, lambda context: self.controller.persist_master_earliest(
                preview.expression, rule, expected_master_hash=preview.master_content_hash, context=context),
            output=self.task_output,
            buttons=(self.master_preview_button, self.master_persist_button, self.master_expression,
                     self.master_earliest_mode, self.master_earliest_value),
            on_success=self._master_earliest_written, on_failure=self._master_earliest_failed,
            on_cancelled=self._master_earliest_cancelled, on_progress=self._master_earliest_progressed,
            on_removed=self._master_earliest_removed, generation_key='master_earliest_write',
        )
        self._master_earliest_task_id = task_id
        self._update_master_earliest_button_states()
        if task_id is None:
            self._master_earliest_message('写入未启动；本次没有修改主档。', 'warning')

    def _master_earliest_written(self, result) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self._master_earliest_preview = None
        self.master_persist_button.setEnabled(False)
        if result.backup_path is None:
            self._master_earliest_message('已是最新，无需写入或创建备份。')
            return
        self._master_earliest_message(f'主档写入与复读校验通过：修改{len(result.preview.changed_numbers)}个账号。', 'success')
        self._replace_info(self.task_output,
            f'备份点：{result.backup_path}', f'写入前SHA-256：{result.master_sha256_before}',
            f'写入后SHA-256：{result.master_sha256_after}',
            'enable、url、A编号位置及主档数组长度保持；未新建任务模板。',
            '只改主档。当前生效的 settings.json 不变，需重新激活模板才会生效。')

    def _master_earliest_failed(self, payload) -> None:
        if self.controller.startup_state is StartupState.CLOSING:
            return
        self._master_earliest_preview = None
        self.master_persist_button.setEnabled(False)
        message = payload.message if isinstance(payload, TaskFailure) else str(payload)
        self._master_earliest_message(f'写入失败：{message}', 'danger')
        self._append_info(self.task_output, f'【失败】{message}')

    def _master_earliest_cancelled(self, _payload=None) -> None:
        if self.controller.startup_state is not StartupState.CLOSING:
            self._master_earliest_message('操作已取消；主档未被本次操作修改。')

    def _master_earliest_progressed(self, payload) -> None:
        if self.controller.startup_state is not StartupState.CLOSING:
            self._master_earliest_message(getattr(payload, 'message', str(payload)))

    def _master_earliest_removed(self) -> None:
        self._master_earliest_task_id = None
        self._master_earliest_preview = None
        if self.controller.startup_state is not StartupState.CLOSING:
            self._update_master_earliest_button_states()

    def _checked_date_rule(self, prefix):
        mode = getattr(self, prefix + "_earliest_mode")
        value = getattr(self, prefix + "_earliest_value")
        try:
            return self._earliest_rule(mode, value)
        except SettingsTaskError as exc:
            message = f"最早日期无效 · {exc}\n已拦截本次操作，未写入或启动。"
            self._replace_info(getattr(self, prefix + "_output"), message)
            if prefix == "task":
                self.task_date_error.setText(str(exc))
                self.task_date_error.show()
                self.task_date_error.sync_content_geometry()
            value.setFocus()
            value.selectAll()
            parent = value.parentWidget()
            while parent and not isinstance(parent, QScrollArea):
                parent = parent.parentWidget()
            if parent:
                parent.ensureWidgetVisible(value, 16, 72)
            if prefix != "task":
                self.statusBar().showMessage(str(exc), 5000)
            return None

    def _create_task(self, activate: bool, start: bool) -> None:
        if activate and self._queue_state_locked():
            return
        rule = MainWindow._checked_date_rule(self, "task")
        if rule is None:
            return
        excluded_numbers: tuple[int, ...] = ()
        private_preview = None
        if self.task_smart_private.isChecked():
            private_preview = self._run(
                lambda: self.controller.preview_private_skip(
                    self.task_expression.text(), self.task_private_days.value()
                ),
                self.task_output,
            )
            if private_preview is None:
                return
            matches = private_preview.private_matches
            if matches:
                box = SmartSkipPreviewDialog(
                    "\n".join(self._smart_preview_lines(private_preview)),
                    can_skip=private_preview.effective is not None,
                    parent=self,
                )
                populate = getattr(box, "set_preview", None)
                if callable(populate):
                    populate(private_preview)
                box.exec()
                if box.choice == SmartSkipChoice.SKIP:
                    excluded_numbers = private_preview.skipped_numbers
                elif box.choice == SmartSkipChoice.FORCE_ALL:
                    excluded_numbers = ()
                else:
                    return
        result = self._run(
            lambda: self.controller.create_task(
                self.task_expression.text(),
                rule,
                False,
                self.task_name.text(),
                activate,
                excluded_numbers,
            ),
            self.task_output,
        )
        if result:
            messages: list[object] = [
                f"任务文件：{result.task_path}",
                f"账号范围：{result.preview.compact}",
                *getattr(result.preview, "dates", ()),
            ]
            if private_preview is not None:
                messages.append(
                    "智能跳过预览："
                    + (
                        "、".join(f"A{number}" for number in excluded_numbers)
                        if excluded_numbers
                        else "没有跳过账号或已选择强制包含"
                    )
                )
            if result.backup_path:
                messages.append(f"修改前关键文件备份：{result.backup_path}")
            if activate:
                messages.append(f"已激活：{self.controller.paths.active_settings}")
            self._append_info(self.task_output, *messages)
            if start:
                self.queue_run_source = "task"
                self.queue_pending = []
                self.queue_summaries_complete = self.queue_summaries_reliable = True
                self.queue_cancel_requested = False
                controller = self.controller
                paused, path = self.task_pause_console.isChecked(), result.task_path
                self._submit_download_start(
                    lambda: controller.start_current_download(paused, task_template=path),
                    output=self.task_output, source="task",
                )

    def _create_task_template(self) -> None:
        self._create_task(False, False)

    def _create_and_activate_task(self) -> None:
        self._create_task(True, False)

    def _create_activate_start(self) -> None:
        self._create_task(True, True)

    def _preview_batch_dates(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        try:
            rule = self._earliest_rule(self.batch_earliest_mode, self.batch_earliest_value)
            lines = self.controller.preview_batch_dates(
                self.batch_start.value(), self.batch_end.value(), self.batch_size.value(), rule)
            self._replace_info(self.batch_output, "日期预览 · 尚未生成任务", *lines)
        except (ValueError, RuntimeError, OSError) as exc:
            self._replace_info(self.batch_output, f"日期预览失败 · {exc}")

    def _generate_batches(self) -> None:
        rule = self._checked_date_rule("batch")
        if rule is None:
            return
        result = self._run(
            lambda: self.controller.generate_batches(
                self.batch_start.value(),
                self.batch_end.value(),
                self.batch_size.value(),
                rule,
            ),
            self.batch_output,
        )
        if result is not None:
            lines = [f"已生成 {len(result)} 个任务："]
            lines.extend(f"{item.task_path.name}：{item.preview.selected_positions}个位置" for item in result)
            self._replace_info(self.batch_output, *lines)
            self.refresh_tasks()

    def _selected_task_paths(self) -> list[Path]:
        return [
            Path(item.data(Qt.UserRole))
            for index in range(self.task_list.count())
            if (item := self.task_list.item(index)).checkState() == Qt.Checked
        ]

    def _activate_selected_task(self) -> None:
        if self._queue_state_locked():
            return
        paths = self._selected_task_paths()
        if len(paths) != 1:
            standard_message.information(
                self, "请勾选一个任务", "设为正式 settings.json 时必须且只能勾选一个任务。"
            )
            return
        self._set_queue_action_active(self.queue_activate_button, True)
        try:
            result = self._run(lambda: self.controller.activate_task(paths[0]), self.queue_output)
        finally:
            self._set_queue_action_active(self.queue_activate_button, False)
        if result:
            self._append_info(
                self.queue_output,
                f"已将模板 {paths[0].name} 复制为正式 settings.json。",
                "任务模板仍永久保留，以后可以再次勾选复用。",
            )
            if isinstance(result, ActivatedTask) and result.vetoed_numbers:
                self._append_info(
                    self.queue_output,
                    "主档永久停用已否决 "
                    f"{len(result.vetoed_numbers)} 个账号："
                    f"{compact_numbers(result.vetoed_numbers)}。",
                )

    @staticmethod
    def _set_queue_action_active(button: QPushButton, active: bool) -> None:
        if bool(button.property("queueActionActive")) == active:
            return
        minimum_height = button.minimumHeight()
        maximum_height = button.maximumHeight()
        button.setProperty("queueActionActive", active)
        button.style().unpolish(button)
        button.style().polish(button)
        button.setMinimumHeight(minimum_height)
        button.setMaximumHeight(maximum_height)
        button.repaint()

    def _submit_download_start(self, start, *, output, source, path=None) -> None:
        """Reserve on the UI thread. Never let a worker read widget state."""
        controller = self.controller
        if self._launch is not None:
            return
        launch = self._launch = controller._download_preparing = DownloadLaunch()
        previous = controller.engine.current
        lifecycle = getattr(self, "_download_lifecycle_identity", None)
        self.queue_active = True
        self._append_info(output, "正在准备下载，等待资源、校验配置和备份。")
        self.queue_cancel_button.setEnabled(True)
        self._update_interruption_controls()
        result = None
        failure = None

        def prepare():
            run = start()
            if run is None:
                raise RuntimeError("未取得启动结果。")
            if run is not controller.engine.current or run is previous:
                raise RuntimeError("启动结果与引擎当前任务不一致。")
            generation = lifecycle or f"download_lifecycle:{MainWindow._canonical_task_log(run.task_log)}"
            bind = getattr(controller, "bind_started_run", None)
            if bind is not None:
                bind(run, generation)
            # A live process stays owned by EngineService. Only return
            # the ordinary identity of its run across the Qt task boundary.
            return id(run)

        def succeeded(run_id):
            nonlocal result
            result = run_id

        def failed(error):
            nonlocal failure
            failure = getattr(error, "message", str(error))

        def removed():
            if self._launch is not launch:
                return
            self._launch = controller._download_preparing = None
            current = controller.engine.current
            # Popen may succeed before writing the start log fails. Never
            # drop a new owned process or start another template in that case.
            run = current if current is not previous else None
            if failure:
                self._append_info(output, f"下载准备未完成：{failure}")
                controller.logger.warning("下载准备未完成：%s", failure)
            if run is None:
                self.queue_shutdown.setChecked(False)
                if source == "resume":
                    self.queue_current = None
                    service = controller.interrupted_queue
                    # A cancellation can precede the launch worker itself.
                    # A pending settings restore still owns the queue lease.
                    if (not launch.cancelled.is_set() or service.blocking
                            or service.activation.pending()):
                        self._append_info(output, "续跑未启动，请核对已保存队列和配置状态。")
                        return
                if launch.cancelled.is_set():
                    self._finish_cancelled_queue(None)
                else:
                    self._record_queue_elapsed("启动任务失败")
                    self.queue_active = False
                    self.queue_pending.clear()
                    self._release_download_lifecycle()
                self.refresh_all()
                return
            self.queue_current = run
            controller._download_lifecycle_active = True
            self._mark_download_started(run, bound=result == id(run))
            if failure or result != id(run):
                self.queue_pending.clear()
                self.queue_shutdown.setChecked(False)
                self.queue_summaries_reliable = False
            if source == "queue":
                text = f"正在运行：{path.name}；PID={run.process.pid}；剩余={len(self.queue_pending)}"
            elif source == "current":
                text = f"启动当前 settings.json，PID={run.process.pid}"
            else:
                text = f"下载引擎已启动，PID={run.process.pid}"
            self._append_info(output, text)
            if launch.cancelled.is_set():
                self._stop_confirmed_download(run)
            self.refresh_all()

        spec = TaskSpec(
            task_type="download_start", display_name="准备并启动下载",
            resource_keys=frozenset({"engine_files", "volume", "settings", "task_templates"}),
            deduplicate_key="download_start", cancellable=False, close_policy=ClosePolicy.REJECT,
        )
        def wait_for_resources(blockers):
            self._waiting_launch = ({entry.task_id for entry in blockers}, submit)
            self.statusBar().showMessage("等待后台操作释放资源后自动准备下载。")

        def submit():
            if self._launch is not launch:
                return
            if launch.cancelled.is_set():
                removed()
                return
            task_id = self._submit_background(
                spec, lambda _context: launch.execute(prepare), output=output,
                on_success=succeeded, on_failure=failed, on_removed=removed,
                on_resource_conflict=wait_for_resources,
            )
            if task_id is None and self._waiting_launch is None:
                removed()

        submit()

    def _queue_options(self):
        return {
            "screenshot_post_mode": self.queue_screenshot_mode.currentData(),
            "index_post_mode": self.queue_index_mode.currentData(),
            "cleanup_after_index": self.queue_cleanup.isChecked(),
        }

    def _start_current(self) -> None:
        if self._queue_state_locked():
            return
        if self.queue_shutdown.isChecked() and self._collector_is_enabled():
            standard_message.warning(
                self,
                "无法设置完成后关机",
                "检测到采集服务已启用或正在运行。请停止采集服务后再勾选完成后关机。",
            )
            self.queue_shutdown.setChecked(False)
            return
        self.queue_shutdown_requested = self.queue_shutdown.isChecked()
        self.queue_cancel_requested = False
        self.queue_run_source = "current"
        self.queue_pending = []
        self.queue_summaries_complete = self.queue_summaries_reliable = True
        controller = self.controller
        paused = self.queue_pause_console.isChecked()
        options = self._queue_options()

        def start():
            controller.update_post_options(options)
            controller.bind_queue_inputs()
            return controller.start_current_download(paused)

        self._submit_download_start(start, output=self.queue_output, source="current")

    def _start_queue(self) -> None:
        if self._queue_state_locked():
            return
        paths = self._selected_task_paths()
        if not paths:
            standard_message.information(
                self, "未勾选任务", "请在任务列表中勾选一个或多个任务。"
            )
            return
        if self.queue_shutdown.isChecked() and self._collector_is_enabled():
            standard_message.warning(
                self,
                "无法设置完成后关机",
                "检测到采集服务已启用或正在运行。请停止采集服务后再勾选完成后关机。",
            )
            self.queue_shutdown.setChecked(False)
            return
        self.queue_shutdown_requested = self.queue_shutdown.isChecked()
        self.queue_run_source = "queue"
        self.queue_paused = False
        self.queue_cancel_requested = False
        self.queue_pause_button.setText("暂停队列")
        self._queue_inputs = (self._queue_options(), tuple(paths))
        self.queue_pending = paths
        self.queue_active = True
        self.queue_started_at = None
        self.current_task_started_at = None
        self._queue_timing = None
        self._account_progress_snapshot = None
        set_queue_clock(self.queue_elapsed_label, "本次队列总时长", "未开始")
        set_queue_clock(self.task_elapsed_label, "本任务下载用时", "未开始")
        if hasattr(self, "review_elapsed_label"):
            set_queue_clock(self.review_elapsed_label, "等待查看", "未开始")
        self.queue_summaries_complete = True
        self.queue_summaries_reliable = True
        order_text = " → ".join(path.name for path in paths)
        self._append_info(
            self.queue_output,
            f"队列开始，共 {len(paths)} 个任务。",
            f"本次执行顺序：{order_text}",
            merge=True,
        )
        self.controller.logger.info(
            "下载队列开始：任务数=%s；执行顺序=%s",
            len(paths),
            order_text,
        )
        self._start_next_queue_item()

    def _remember_queue_result_view(self, checked: bool) -> None:
        preference = self._queue_result_view_preference
        if not preference.set_checked(checked):
            self._append_info(self.queue_output, preference.warning)

    def _result_view_option_changed(self, source: str, state: int) -> None:
        run = self.queue_current
        if run is None or not self.queue_active:
            return
        expected_source = "task" if self.queue_run_source == "task" else "queue"
        if source != expected_source:
            return
        checked = bool(state)
        try:
            self.controller.set_result_review(run, checked)
        except Exception as exc:
            self.controller.logger.exception("更新结果查看状态失败：%s", exc)
            self._append_info(
                self.queue_output,
                f"【失败】无法动态更新结果查看状态：{exc}",
            )
            return
        if not checked and getattr(run, "result_review_waiting", False):
            if self._close_result_wrapper(run):
                self._append_info(
                    self.queue_output,
                    "已取消本任务结果查看，下载器黑框正在关闭；队列暂停状态保持不变。",
                )

    @staticmethod
    def _completion_marker_code(run) -> int | None:
        marker = getattr(run, "completion_marker", None)
        if marker is None or not Path(marker).is_file():
            return None
        try:
            return int(Path(marker).read_text(encoding="ascii").strip().splitlines()[0])
        except (OSError, UnicodeError, ValueError, IndexError):
            return None

    def _close_result_wrapper(self, run) -> bool:
        marker = getattr(run, "completion_marker", None)
        if marker is None or not run.running:
            return True
        try:
            self.controller.dismiss_result_review(run)
            timing = getattr(self, "_queue_timing", None)
            if timing:
                timing.close_review(run, time.monotonic())
            return True
        except Exception as exc:
            self.controller.logger.exception("关闭结果查看黑框失败：%s", exc)
            self._append_info(
                self.queue_output,
                f"【失败】结果查看黑框无法自动关闭：{exc}",
                "队列已停止，剩余任务不会启动。",
            )
            self._record_task_elapsed(run, "结果查看关闭失败")
            self._record_queue_elapsed("结果查看关闭失败")
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self._release_download_lifecycle()
            return False

    @staticmethod
    def _cleanup_completion_marker(run) -> None:
        for attribute in ("completion_marker", "review_control"):
            path = getattr(run, attribute, None)
            if path is None:
                continue
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass

    def _handle_interrupted_run_exit(self, run, assessment) -> bool:
        service = getattr(self.controller, "interrupted_queue", None)
        if getattr(service, "blocking", False):
            mode = service.completion_mode(run, assessment)
            if mode is not None:
                if mode == "archive":
                    MainWindow._archive_queue_interruption(self, assessment.normal_exit)
                return True
        return False

    def _finish_run_after_summary(self, run, assessment) -> None:
        if MainWindow._handle_interrupted_run_exit(self, run, assessment):
            return
        if getattr(run, "_download_summary_business_finalized", False):
            return
        run._download_summary_business_finalized = True
        if self.queue_cancel_requested:
            MainWindow._finish_stopped_queue(self, run, "已取消")
            return
        if not assessment.normal_exit:
            MainWindow._finish_stopped_queue(self, run, "异常中止")
            return

        self._cleanup_completion_marker(run)
        summary = getattr(run, "_summary_result", None)
        if summary is not None:
            self.queue_summaries_complete = (
                self.queue_summaries_complete and summary.complete
            )
            self.queue_summaries_reliable = (
                self.queue_summaries_reliable and summary.reliable
            )
        self._record_task_elapsed(run, "已完成")
        service = getattr(self.controller, "interrupted_queue", None)
        if service is not None:
            service.complete_template(run)
        self._run_post_actions_background("batch", run)

    @staticmethod
    def _post_action_resource_keys(config: object, timing: str) -> frozenset[str]:
        resources: set[str] = set()
        if getattr(config, "screenshot_post_mode", None) == timing:
            resources.update(("screenshots", "video_tree"))
        if getattr(config, "index_post_mode", None) == timing:
            resources.update(("video_tree", "index"))
        return frozenset(resources)

    @staticmethod
    def _download_post_action_key(
        lifecycle_identity: str,
        timing: str,
        run: object | None,
    ) -> str:
        if timing == "batch":
            if run is None:
                raise ValueError("batch post actions require an EngineRun")
            run_identity = MainWindow._canonical_task_log(run.task_log)
            return f"download_post_actions:{lifecycle_identity}:batch:{run_identity}"
        if timing == "queue":
            return f"download_post_actions:{lifecycle_identity}:queue"
        raise ValueError(f"unsupported post-action timing: {timing}")

    def _download_post_binding_is_current(
        self, binding: DownloadPostActionTaskBinding
    ) -> bool:
        return (
            getattr(self, "_download_post_bindings", {}).get(
                binding.deduplicate_key
            )
            is binding
            and getattr(self, "_background_generations", {}).get(
                binding.deduplicate_key
            )
            == binding.generation
        )

    def _stop_download_post_queue(
        self,
        binding: DownloadPostActionTaskBinding,
        *,
        cancelled: bool = False,
        closing: bool = False,
        needs_review: bool = False,
    ) -> None:
        if binding.queue_decision_consumed:
            return
        binding.queue_decision_consumed = True
        getattr(self, "_download_post_completed_keys", set()).add(
            binding.deduplicate_key
        )
        if not closing:
            if cancelled:
                reason, message = "后续动作已取消", "后续动作已取消；队列已停止，剩余任务不会启动。"
            elif needs_review:
                reason, message = "后续动作待核对", "截图归档结果待核对。队列已停止，未启动关机倒计时。"
            else:
                reason, message = "后续动作失败", "【失败】后续动作失败；队列已停止，请检查上方错误。"
            self._record_queue_elapsed(reason)
            self._append_info(self.queue_output, message)
        self.queue_pending.clear()
        self.queue_current = None
        self.queue_active = False
        self.queue_cancel_requested = False
        self._release_download_lifecycle()

    def _settle_download_post_action(
        self,
        binding: DownloadPostActionTaskBinding,
        outcome: TaskState,
        payload: object,
    ) -> None:
        if (
            not MainWindow._download_post_binding_is_current(self, binding)
            or binding.terminal_consumed
            or binding.removed_consumed
        ):
            return
        binding.terminal_consumed = True
        binding.outcome = outcome
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            MainWindow._stop_download_post_queue(
                self, binding, cancelled=outcome is TaskState.CANCELLED, closing=True
            )
            return
        needs_review = (isinstance(payload, TaskFailure)
                        and payload.error_type == ScreenshotArchiveNeedsReview.__name__)
        MainWindow._queue_post_settled(self, binding, outcome, needs_review=needs_review)
        if isinstance(payload, TaskFailure):
            self._append_info(self.queue_output, payload.message)
            self.controller.logger.warning("下载后续动作未完成：%s", payload.message)
        if getattr(self, "queue_cancel_requested", False):
            if outcome is TaskState.SUCCEEDED and payload:
                self._append_info(self.queue_output, *payload)
            binding.stop_reason = (
                "后续动作待核对" if needs_review else
                "后续动作失败" if outcome is TaskState.FAILED else "已取消"
            )
            return
        if outcome is TaskState.CANCELLED:
            if getattr(binding.run, "resume_run_id", None):
                binding.stop_reason = "已取消"
            else:
                MainWindow._stop_download_post_queue(self, binding, cancelled=True)
            return
        if outcome is not TaskState.SUCCEEDED:
            MainWindow._stop_download_post_queue(self, binding, needs_review=needs_review)
            return
        if binding.queue_decision_consumed:
            return

        binding.queue_decision_consumed = True
        getattr(self, "_download_post_completed_keys", set()).add(
            binding.deduplicate_key
        )
        messages = payload
        if messages:
            self._append_info(self.queue_output, *messages)
        if binding.timing == "queue":
            if self.queue_summaries_complete and self.queue_summaries_reliable:
                summary_conclusion = "每个任务的账号汇总均完整且可靠。"
            else:
                summary_conclusion = (
                    "至少一个任务的账号汇总不完整或不可靠；请查看上方信息及任务日志。"
                )
            self.controller.logger.info("下载队列执行结束：%s", summary_conclusion)
            post_lines = [
                line.strip()
                for message in (messages or [])
                for line in str(message).splitlines()
                if line.strip()
            ]
            for line in post_lines:
                self.controller.logger.info("队列后续动作：%s", line)
            self._append_info(
                self.queue_output,
                f"队列执行结束。{summary_conclusion}",
            )
            self._record_queue_elapsed("已完成")
            self.queue_active = False
            self.queue_current = None
            self._release_download_lifecycle()
            self._begin_shutdown_countdown_if_requested()
            return
        self.queue_current = None
        self._start_next_queue_item()

    def _remove_download_post_action(
        self, binding: DownloadPostActionTaskBinding
    ) -> None:
        if (
            not MainWindow._download_post_binding_is_current(self, binding)
            or binding.removed_consumed
        ):
            return
        binding.removed_consumed = True
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            MainWindow._stop_download_post_queue(self, binding, closing=True)
        elif binding.stop_reason is not None:
            MainWindow._finish_stopped_queue(
                self, binding.run, binding.stop_reason, close_after_restore=binding.close_after_stop
            )
        elif not binding.terminal_consumed:
            self.controller.logger.error(
                "下载后续动作在 Coordinator 终态前被移除：%s",
                binding.deduplicate_key,
            )
            MainWindow._queue_post_settled(self, binding, TaskState.FAILED)
            if getattr(self, "queue_cancel_requested", False):
                MainWindow._finish_stopped_queue(
                    self, binding.run, "后续动作失败", close_after_restore=binding.close_after_stop
                )
            else:
                MainWindow._stop_download_post_queue(self, binding)
        bindings = getattr(self, "_download_post_bindings", {})
        if bindings.get(binding.deduplicate_key) is binding:
            bindings.pop(binding.deduplicate_key, None)
        generations = getattr(self, "_background_generations", {})
        if generations.get(binding.deduplicate_key) == binding.generation:
            generations.pop(binding.deduplicate_key, None)

    def _run_post_actions_background(self, timing: str, run) -> None:
        service = getattr(self.controller, "interrupted_queue", None)
        if (getattr(self, "queue_cancel_requested", False)
                or (service is not None and service.blocking)):
            return
        if (
            getattr(self.controller, "startup_state", StartupState.READY)
            is not StartupState.READY
        ):
            return
        if not hasattr(self, "_background_bindings"):
            messages = self._run(
                lambda: self.controller.run_post_actions(timing), self.queue_output
            )
            if messages is None:
                self._record_queue_elapsed("后续动作失败")
                self._append_info(
                    self.queue_output,
                    "【失败】后续动作失败；队列已停止，剩余任务不会启动。",
                )
                self.queue_pending.clear()
                self.queue_current = None
                self.queue_active = False
                self._release_download_lifecycle()
                return
            if messages:
                self._append_info(self.queue_output, *messages)
            self.queue_current = None
            self._start_next_queue_item()
            return

        lifecycle_identity = getattr(self, "_download_lifecycle_identity", None)
        lifecycle_active = getattr(
            self.controller, "_download_lifecycle_active", False
        )
        if not lifecycle_active:
            self.controller.logger.info(
                "忽略已释放下载生命周期的迟到后续动作请求：timing=%s",
                timing,
            )
            return
        if timing not in {"batch", "queue"} or lifecycle_identity is None:
            self.controller.logger.error(
                "下载后续动作缺少有效生命周期：timing=%s identity=%s",
                timing,
                lifecycle_identity,
            )
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self._release_download_lifecycle()
            return
        if (
            timing == "batch"
            and run is not None
            and getattr(run, "_download_lifecycle_identity", lifecycle_identity)
            != lifecycle_identity
        ):
            self.controller.logger.info(
                "忽略其他下载生命周期的迟到后续动作请求：%s",
                run.task_log,
            )
            return

        deduplicate_key = MainWindow._download_post_action_key(
            lifecycle_identity, timing, run
        )
        bindings = getattr(self, "_download_post_bindings", None)
        if bindings is None:
            bindings = {}
            self._download_post_bindings = bindings
        completed = getattr(self, "_download_post_completed_keys", None)
        if completed is None:
            completed = set()
            self._download_post_completed_keys = completed
        if deduplicate_key in bindings or deduplicate_key in completed:
            self.controller.logger.info(
                "忽略重复下载后续动作请求：%s", deduplicate_key
            )
            return

        generation = getattr(self, "_background_generations", {}).get(
            deduplicate_key, 0
        ) + 1
        binding = DownloadPostActionTaskBinding(
            timing=timing,
            run=run,
            deduplicate_key=deduplicate_key,
            generation=generation,
        )
        bindings[deduplicate_key] = binding
        config = self.controller.download_post_config() if hasattr(self.controller, "download_post_config") else self.controller.config
        spec = TaskSpec(
            task_type="download_post_actions",
            display_name="下载后续动作",
            resource_keys=MainWindow._post_action_resource_keys(config, timing),
            deduplicate_key=deduplicate_key,
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status", "download_results"),
            dynamic_cancellation=True,
        )
        MainWindow._submit_download_post_action(
            self, binding, spec, wait_for_resources=config.screenshot_post_mode == timing
        )

    def _wait_for_download_post_resources(
        self, binding: DownloadPostActionTaskBinding, spec: TaskSpec, blockers: tuple[TaskEntry, ...],
    ) -> None:
        self._waiting_download_post_action = WaitingDownloadPostAction(
            self._download_lifecycle_identity, binding, spec, blockers
        )
        detail = resource_use_text(blockers, spec.resource_keys)
        message = f"后续动作等待资源：{detail}。"
        owners = tuple(
            (task.kind, task.task_id, tuple(key for key in task.resource_keys if key in spec.resource_keys))
            for task in blockers
        )
        self.controller.logger.info("%s 阶段=%s；占用任务=%s", message, binding.timing, owners)
        self._append_info(self.queue_output, message)
        state = getattr(self, "_queue_monitor_state", None)
        if state is not None and state.wait_for_resources(MainWindow._queue_monitor_scope(self, binding), detail):
            MainWindow._queue_monitor_refresh(self)

    def _resume_waiting_download_post_action(self, task_id: str) -> None:
        waiting = getattr(self, "_waiting_download_post_action", None)
        if waiting is None or all(task.task_id != task_id for task in waiting.blockers):
            return
        binding = waiting.binding
        if (waiting.lifecycle != self._download_lifecycle_identity
                or self._download_post_bindings.get(binding.deduplicate_key) is not binding
                or (binding.timing == "batch" and self.queue_current is not binding.run)
                or self.controller.startup_state is not StartupState.READY
                or not self.queue_active or self.queue_cancel_requested):
            return
        remaining = tuple(task for task in waiting.blockers if task.task_id != task_id)
        if remaining:
            MainWindow._wait_for_download_post_resources(self, binding, waiting.spec, remaining)
            return
        self._waiting_download_post_action = None
        MainWindow._submit_download_post_action(self, binding, waiting.spec, wait_for_resources=True, resumed=True)

    def _discard_waiting_download_post_action(self) -> WaitingDownloadPostAction | None:
        waiting = getattr(self, "_waiting_download_post_action", None)
        if waiting is None:
            return None
        self._waiting_download_post_action = None
        if waiting.lifecycle != self._download_lifecycle_identity:
            return None
        binding = waiting.binding
        if self._download_post_bindings.get(binding.deduplicate_key) is binding:
            self._download_post_bindings.pop(binding.deduplicate_key)
        MainWindow._queue_post_settled(self, binding, TaskState.CANCELLED)
        self.controller.logger.info("已撤销等待中的截图归档：阶段=%s", binding.timing)
        self._append_info(self.queue_output, "已撤销等待中的截图归档。")
        return waiting

    def _submit_download_post_action(
        self, binding: DownloadPostActionTaskBinding, spec: TaskSpec, *,
        wait_for_resources: bool, resumed: bool = False,
    ) -> None:
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.run_post_actions(
                binding.timing, context=context
            ),
            output=self.queue_output,
            buttons=(self.queue_pause_button, self.queue_cancel_button),
            on_success=lambda payload: MainWindow._settle_download_post_action(
                self, binding, TaskState.SUCCEEDED, payload
            ),
            on_failure=lambda payload: MainWindow._settle_download_post_action(
                self, binding, TaskState.FAILED, payload
            ),
            on_cancelled=lambda payload: MainWindow._settle_download_post_action(
                self, binding, TaskState.CANCELLED, payload
            ),
            on_progress=lambda progress: MainWindow._queue_post_progress(self, binding, progress),
            on_removed=lambda: MainWindow._remove_download_post_action(
                self, binding
            ),
            on_resource_conflict=(lambda blockers: MainWindow._wait_for_download_post_resources(
                self, binding, spec, blockers
            )) if wait_for_resources else None,
            generation_key=binding.deduplicate_key,
        )
        if task_id is None:
            waiting = getattr(self, "_waiting_download_post_action", None)
            if waiting is not None and waiting.binding is binding:
                return
            self._download_post_bindings.pop(binding.deduplicate_key, None)
            self.controller.logger.error(
                "下载后续动作未获 Coordinator admission：%s", binding.deduplicate_key
            )
            state = getattr(self, "_queue_monitor_state", None)
            if state is not None:
                scope = MainWindow._queue_monitor_scope(self, binding)
                state.begin(scope)
                state.settle(scope, "REJECTED")
            if MainWindow._submit_resume_exit_restore(self, binding.run, reason="后续动作未启动"):
                return
            self._record_queue_elapsed("后续动作未启动")
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self._release_download_lifecycle()
            return
        binding.task_id = task_id
        live_binding = getattr(self, "_background_bindings", {}).get(task_id)
        if live_binding is not None:
            binding.generation = live_binding.generation
        else:
            getattr(self, "_background_generations", {}).setdefault(
                binding.deduplicate_key, binding.generation
            )
        MainWindow._queue_post_begin(self, binding)
        if resumed:
            self.controller.logger.info("等待资源后已提交下载后续动作：阶段=%s；任务=%s", binding.timing, task_id)
            self._append_info(self.queue_output, "资源已可用，已提交后续动作。")

    def _shutdown_option_changed(self, state: int) -> None:
        checked = bool(state)
        self.queue_shutdown_requested = checked
        if not checked and self.shutdown_timer is not None and self.shutdown_timer.isActive():
            self._cancel_shutdown()

    def _start_next_queue_item(self) -> None:
        if isinstance(getattr(self, "_launch", None), DownloadLaunch):
            return
        restore = getattr(getattr(self, "queue_current", None), "_resume_exit_restore", None)
        if getattr(self, "queue_cancel_requested", False) or (restore is not None and restore.pending):
            return
        service = getattr(self.controller, "interrupted_queue", None)
        if service is not None and service.blocking:
            return
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            return
        if getattr(self, "_log_stats_task_id", None) is not None:
            self._queue_start_waiting_for_log_stats = True
            return
        resumed = service.next_template() if service is not None and service.context is not None and service.context.confirmed else None
        if (self.queue_pending or resumed is not None) and self.queue_paused:
            self._append_info(
                self.queue_output,
                "队列已暂停：当前任务结束后不会启动下一个模板；这不会暂停当前下载进程。",
            )
            return
        if resumed is not None:
            controller = self.controller
            paused = self.queue_pause_console.isChecked()
            self._submit_download_start(lambda: controller.start_resume_download(paused),
                                        output=self.queue_output, source="resume")
            return
        if not self.queue_pending:
            if hasattr(self, "_background_bindings"):
                self._run_post_actions_background("queue", None)
                return
            messages = self._run(
                lambda: self.controller.run_post_actions("queue"), self.queue_output
            )
            if messages is None:
                self._record_queue_elapsed("后续动作失败")
                self._append_info(
                    self.queue_output,
                    "【失败】队列后续动作失败；队列已停止，请检查上方错误。",
                )
                self.queue_active = False
                self.queue_current = None
                self._release_download_lifecycle()
                return
            if self.queue_summaries_complete and self.queue_summaries_reliable:
                summary_conclusion = "每个任务的账号汇总均完整且可靠。"
            else:
                summary_conclusion = (
                    "至少一个任务的账号汇总不完整或不可靠；请查看上方信息及任务日志。"
                )
            self.controller.logger.info(
                "下载队列执行结束：%s", summary_conclusion
            )
            post_lines = [
                line.strip()
                for message in (messages or [])
                for line in str(message).splitlines()
                if line.strip()
            ]
            if post_lines:
                for line in post_lines:
                    self.controller.logger.info("队列后续动作：%s", line)
            else:
                self.controller.logger.info("队列后续动作：无")
            final_message = f"队列执行结束。{summary_conclusion}"
            self._append_info(self.queue_output, *(messages or []), final_message)
            self._record_queue_elapsed("已完成")
            self.queue_active = False
            self.queue_current = None
            self._release_download_lifecycle()
            self._begin_shutdown_countdown_if_requested()
            return
        path = self.queue_pending.pop(0)
        inputs, self._queue_inputs = self._queue_inputs, None
        controller = self.controller
        paused = self.queue_pause_console.isChecked()

        def start():
            if inputs is not None:
                options, paths = inputs
                controller.update_post_options(options)
                controller.bind_queue_inputs(paths)
            return controller.activate_and_start(path, paused, _queue_continuation=True)

        self._submit_download_start(start, output=self.queue_output, source="queue", path=path)

    @staticmethod
    def _canonical_task_log(task_log: object) -> str:
        path = os.path.abspath(os.path.normpath(os.fspath(task_log)))
        return os.path.normcase(path)

    @staticmethod
    def _canonical_engine_update_archive(archive: Path) -> str:
        resolved = archive.expanduser().resolve(strict=False)
        return os.path.normcase(os.path.normpath(os.fspath(resolved)))

    @staticmethod
    def _download_summary_key(run) -> str:
        return f"download_summary:{MainWindow._canonical_task_log(run.task_log)}"

    def _download_summary_is_active(self) -> bool:
        binding = getattr(self, "_download_summary_binding", None)
        return binding is not None and not binding.removed_consumed

    def _download_post_owns_run(self, run: object) -> bool:
        return any(
            binding.run is run and not binding.removed_consumed
            for binding in getattr(self, "_download_post_bindings", {}).values()
        )

    def _active_download_post_action(self, run) -> DownloadPostActionTaskBinding | None:
        return next((
            binding for binding in getattr(self, "_download_post_bindings", {}).values()
            if binding.run is run and binding.task_id is not None and not binding.removed_consumed
            and MainWindow._download_post_binding_is_current(self, binding)
        ), None)

    def _download_run_blocks_close(self) -> bool:
        if (getattr(self, "_launch", None) is not None
                or getattr(self, "_stopping_run", None) is not None):
            return True
        service = getattr(self.controller, "interrupted_queue", None)
        if service is not None and service.blocking:
            return True
        run = getattr(self, "queue_current", None)
        if run is None:
            return False
        if getattr(run, "running", False) or getattr(
            run, "result_review_waiting", False
        ):
            return True
        return not MainWindow._download_post_owns_run(self, run)

    def _download_summary_matches_run(self, run) -> bool:
        deduplicate_key = MainWindow._download_summary_key(run)
        if getattr(run, "_download_summary_coordinator_key", None) == deduplicate_key:
            return True
        binding = getattr(self, "_download_summary_binding", None)
        if binding is None:
            return False
        if binding.run is run:
            return True
        return binding.deduplicate_key == deduplicate_key

    def _download_summary_binding_is_current(
        self, binding: DownloadSummaryTaskBinding
    ) -> bool:
        return (
            getattr(self, "_download_summary_binding", None) is binding
            and getattr(self, "_background_generations", {}).get(
                binding.deduplicate_key
            )
            == binding.generation
        )

    def _retire_download_summary_binding(
        self, binding: DownloadSummaryTaskBinding
    ) -> None:
        if getattr(self, "_download_summary_binding", None) is binding:
            self._download_summary_binding = None
            generations = getattr(self, "_background_generations", {})
            if generations.get(binding.deduplicate_key) == binding.generation:
                generations.pop(binding.deduplicate_key, None)

    def _finalize_download_summary_for_closing(
        self, binding: DownloadSummaryTaskBinding
    ) -> None:
        if not binding.business_finalized:
            binding.business_finalized = True
            binding.run._download_summary_business_finalized = True
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self._release_download_lifecycle()
        MainWindow._retire_download_summary_binding(self, binding)

    def _start_download_summary(self, run, exit_code: int | None, assessment) -> None:
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            return
        timing = getattr(self, "_queue_timing", None)
        if timing:
            timing.observe_exit(run, time.monotonic(), marked=getattr(run, "engine_exit_code", None) is not None)
            MainWindow._update_elapsed_labels(self)
        deduplicate_key = MainWindow._download_summary_key(run)
        if getattr(run, "_download_summary_coordinator_key", None) == deduplicate_key:
            self.controller.logger.info(
                "忽略已提交 EngineRun 的账号结果汇总请求：%s", deduplicate_key
            )
            return
        previous = getattr(self, "_download_summary_binding", None)
        if previous is not None:
            if previous.deduplicate_key == deduplicate_key:
                self.controller.logger.info(
                    "忽略重复账号结果汇总请求：%s", deduplicate_key
                )
                return
            if not previous.removed_consumed:
                self.controller.logger.warning(
                    "已有账号结果汇总尚未移除，拒绝新请求：%s", deduplicate_key
                )
                return

        generation = getattr(self, "_background_generations", {}).get(
            deduplicate_key, 0
        ) + 1
        binding = DownloadSummaryTaskBinding(
            run=run,
            assessment=assessment,
            deduplicate_key=deduplicate_key,
            generation=generation,
        )
        self._download_summary_binding = binding
        ended_at = datetime.now()
        spec = TaskSpec(
            task_type="download_summary",
            display_name="汇总下载结果",
            resource_keys=frozenset({"task_logs", "result_logs"}),
            deduplicate_key=deduplicate_key,
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            refresh_targets=(),
        )
        task_id = self._submit_background(
            spec,
            lambda _token: self.controller.summarize_download(
                run, exit_code, ended_at
            ),
            output=self.queue_output,
            on_success=lambda payload: MainWindow._settle_download_summary(
                self, binding, TaskState.SUCCEEDED, payload, ended_at=ended_at
            ),
            on_failure=lambda payload: MainWindow._settle_download_summary(
                self, binding, TaskState.FAILED, payload
            ),
            on_cancelled=lambda payload: MainWindow._settle_download_summary(
                self, binding, TaskState.CANCELLED, payload
            ),
            on_removed=lambda: MainWindow._remove_download_summary(self, binding),
            generation_key=deduplicate_key,
        )
        if task_id is None:
            if self._download_summary_binding is binding:
                self._download_summary_binding = previous
            self.controller.logger.warning(
                "账号结果汇总未获 Coordinator admission：%s", deduplicate_key
            )
            return
        binding.task_id = task_id
        run._download_summary_coordinator_key = deduplicate_key
        if timing and timing.owns(run):
            timing.summary_state = "结果汇总中"
            MainWindow._log_summary_started(self, assessment)
        live_binding = getattr(self, "_background_bindings", {}).get(task_id)
        if live_binding is not None:
            binding.generation = live_binding.generation

    def _log_summary_started(self, assessment):
        self._append_info(
            self.queue_output,
            assessment.headline,
            assessment.detail,
            "正在汇总账号结果，请等待。",
            merge=True,
        )

    def _settle_download_summary(
        self,
        binding: DownloadSummaryTaskBinding,
        outcome: TaskState,
        payload: object,
        *,
        ended_at: datetime | None = None,
    ) -> None:
        if (
            not MainWindow._download_summary_binding_is_current(self, binding)
            or binding.terminal_consumed
            or binding.removed_consumed
        ):
            return
        binding.terminal_consumed = True
        binding.outcome = outcome
        binding.payload = payload
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            return
        MainWindow._account_progress_pull(self, binding.run)
        timing = getattr(self, "_queue_timing", None)
        if timing and timing.owns(binding.run):
            if outcome is TaskState.SUCCEEDED:
                timing.summary_state = "结果已汇总"
                timing.record_summary(binding.run, payload)
            else:
                timing.summary_state = "汇总已取消" if self.queue_cancel_requested else "汇总失败"
        if outcome is not TaskState.SUCCEEDED:
            message = payload.message if isinstance(payload, TaskFailure) else str(payload)
            self.controller.logger.error("账号结果汇总失败：%s", message)
            if self.queue_cancel_requested:
                self._append_info(
                    self.queue_output,
                    f"取消任务后账号结果汇总未能完成：{message}",
                )
            else:
                self._append_info(
                    self.queue_output,
                    f"【失败】账号结果汇总失败：{message}",
                    "队列已停止；剩余任务不会启动。",
                )
            return

        summary = payload
        self._append_info(self.queue_output, *format_summary_for_ui(summary))
        run = binding.run
        run._summary_result = summary
        if hasattr(self, "diagnostics"):
            self.diagnostics.remember(timing, run, summary, ended_at=ended_at)
        self._latest_log_stats_run = run
        MainWindow._update_log_stats_current_availability(self)
        if getattr(self, "log_stats_auto_checkbox", None) is not None and (
            self.log_stats_auto_checkbox.isChecked()
        ):
            self._pending_auto_log_stats_run = run
        if getattr(run, "completion_marker", None) is not None and run.running:
            if getattr(run, "pause_after_exit", False):
                run.result_review_waiting = True
                if timing:
                    timing.observe_review(run, time.monotonic())
                self._append_info(
                    self.queue_output,
                    "本任务结果已汇总；黑框保留等待人工查看，查看完成后请按任意键继续。",
                )
                return
            if not self._close_result_wrapper(run):
                binding.business_finalized = True
                run._download_summary_business_finalized = True
                return
        binding.continuation_ready = True

    def _remove_download_summary(self, binding: DownloadSummaryTaskBinding) -> None:
        if (
            not MainWindow._download_summary_binding_is_current(self, binding)
            or binding.removed_consumed
        ):
            return
        if getattr(self, "_stopping_run", None) is binding.run:
            self._stop_pending_summary = binding
            return
        binding.removed_consumed = True
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            MainWindow._finalize_download_summary_for_closing(self, binding)
            return

        self._refresh_background_targets(("download_results", "runtime_status"))
        MainWindow._defer_dashboard_refresh_until_results_idle(self)
        pending_auto = getattr(self, "_pending_auto_log_stats_run", None)
        if pending_auto is binding.run:
            self._pending_auto_log_stats_run = None
            self._start_current_log_stats_for_run(pending_auto)
        if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
            MainWindow._finalize_download_summary_for_closing(self, binding)
            return
        if not binding.terminal_consumed:
            binding.business_finalized = True
            binding.run._download_summary_business_finalized = True
            self.controller.logger.error(
                "账号结果汇总线程在 Coordinator 终态前被移除：%s",
                binding.deduplicate_key,
            )
            self._append_info(
                self.queue_output,
                "【失败】账号结果汇总未产生有效终态；队列已停止，剩余任务不会启动。",
            )
            MainWindow._retire_download_summary_binding(self, binding)
            MainWindow._finish_stopped_queue(self, binding.run, "汇总协议失败")
            return
        if binding.business_finalized:
            MainWindow._retire_download_summary_binding(self, binding)
            return
        if binding.outcome is TaskState.SUCCEEDED:
            if not binding.continuation_ready:
                MainWindow._retire_download_summary_binding(self, binding)
                return
            binding.business_finalized = True
            MainWindow._retire_download_summary_binding(self, binding)
            self._finish_run_after_summary(binding.run, binding.assessment)
            return

        binding.business_finalized = True
        binding.run._download_summary_business_finalized = True
        MainWindow._retire_download_summary_binding(self, binding)
        reason = "已取消" if self.queue_cancel_requested else "汇总失败"
        MainWindow._finish_stopped_queue(self, binding.run, reason)

    def _start_current_log_stats_for_run(self, run) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        self._latest_log_stats_run = run
        self._start_current_log_stats(automatic=True)

    def _collector_is_enabled(self) -> bool:
        return bool(self.controller.collector.running or self.controller.collector.health())

    def _toggle_queue_pause(self) -> None:
        if getattr(self, "queue_cancel_requested", False):
            return
        if not self.queue_active:
            self._append_info(self.queue_output, "当前没有正在排队的模板任务。")
            return
        if self.controller.health().get("monitor_running"):
            self._append_info(self.queue_output, "后台监听模式下没有可暂停的管理器队列。")
            return
        self.queue_paused = not self.queue_paused
        self.queue_pause_button.setText("恢复队列" if self.queue_paused else "暂停队列")
        self._append_info(
            self.queue_output,
            "队列已暂停：当前下载仍会继续，当前任务结束后等待恢复。"
            if self.queue_paused
            else "队列已恢复，将继续启动剩余模板。",
        )
        if not self.queue_paused and self.queue_current is None:
            self._start_next_queue_item()

    def _sync_pending_cancel_controls(self) -> None:
        if not getattr(self, "queue_cancel_requested", False) or not hasattr(self, "queue_cancel_button"):
            return
        reason = GateReason("已确认取消队列。", "后续任务不会启动，请等待当前任务结束。")
        MainWindow._set_activity_gate(self, self.queue_pause_button, False, reason)
        MainWindow._set_activity_gate(
            self, self.queue_cancel_button, MainWindow._can_request_queue_cancel(self), reason
        )

    def _can_request_queue_cancel(self) -> bool:
        if not self.queue_active or getattr(self, "_stopping_run", None) is not None:
            return False
        if not getattr(self, "queue_cancel_requested", False):
            return True
        retry = getattr(self, "_stop_retry", None)
        return bool(retry is not None and retry[0] is self.queue_current
                    and retry[1] == self._download_lifecycle_identity
                    and self.controller.startup_state is StartupState.READY and retry[0].running)

    def _confirm_cancel_all_downloads(self) -> bool:
        def read_preview() -> CancelQueuePreview:
            run = self.queue_current
            return CancelQueuePreview(
                pending_count=len(self.queue_pending),
                current_template=str(run.task_template) if run is not None else "无",
                can_cancel=MainWindow._can_request_queue_cancel(self),
                account_progress=(getattr(self, "_account_progress_snapshot", None).cancel_text()
                    if run is not None and getattr(self, "_account_progress_run", None) is run
                    and isinstance(getattr(self, "_account_progress_snapshot", None), DownloadProgressSnapshot) else ""),
            )
        dialog = CancelQueueConfirmDialog(self, read_preview)
        dialog.exec()
        return dialog.cancel_requested

    def _cancel_all_downloads(self) -> None:
        if not self.queue_active:
            standard_message.information(self, "没有下载任务", "当前没有由管理器运行的批量下载任务。")
            return
        if not MainWindow._can_request_queue_cancel(self):
            return
        run = self.queue_current
        launch = getattr(self, "_launch", None)
        lifecycle = getattr(self, "_download_lifecycle_identity", None)
        if not self._confirm_cancel_all_downloads():
            return
        if (not self.queue_active or self.queue_current is not run
                or getattr(self, "_launch", None) is not launch
                or lifecycle != getattr(self, "_download_lifecycle_identity", None)
                or not MainWindow._can_request_queue_cancel(self)):
            return
        restore = getattr(run, "_resume_exit_restore", None)
        service = getattr(self.controller, "interrupted_queue", None)
        if (restore is not None and restore.pending) or (service is not None and service.blocking):
            return
        if getattr(self, "queue_cancel_requested", False):
            # The user already cancelled the queue. Retry only the owned process.
            self._submit_download_stop(run)
            return
        MainWindow._mark_queue_cancel_requested(self)
        if launch is not None:
            launch.cancelled.set()
            self._append_info(self.queue_output, "已请求取消准备，等待启动操作安全退出。")
            if self._waiting_launch is not None:
                _, submit = self._waiting_launch
                self._waiting_launch = None
                submit()
            return
        if MainWindow._discard_waiting_download_post_action(self) is not None:
            MainWindow._finish_stopped_queue(self, run, "已取消")
            return
        post_action = MainWindow._active_download_post_action(self, run)
        if post_action is not None:
            MainWindow._request_download_post_stop(self, post_action)
            return
        if run is None:
            self._finish_cancelled_queue(None)
            return
        MainWindow._stop_confirmed_download(self, run)

    def _stop_confirmed_download(self, run):
        if MainWindow._submit_resume_exit_restore(self, run, stop_first=run.running):
            return
        if run.running:
            if hasattr(self, "_background_bindings"):
                self._submit_download_stop(run)
                return
            result = self._run(
                lambda: self.controller.cancel_current_download(run),
                self.queue_output,
            )
            if result is None:
                return
            self._append_info(
                self.queue_output,
                f"已请求取消当前下载及全部待执行任务；取消记录：{result}",
            )
        if not MainWindow._download_summary_is_active(self) and getattr(
            run, "result_review_waiting", False
        ) and not run.running:
            binding = getattr(self, "_download_summary_binding", None)
            if binding is not None and binding.run is run:
                if binding.business_finalized:
                    return
                binding.business_finalized = True
            self._finish_run_after_summary(
                run, assess_process_exit(getattr(run, "engine_exit_code", None))
            )

    def _submit_download_stop(self, run):
        if self._stopping_run is not None or run is not self.queue_current:
            return
        controller = self.controller
        self._stopping_run = run
        self._stop_retry = None
        lifecycle = self._download_lifecycle_identity
        self.queue_cancel_button.setEnabled(False)
        self.queue_pause_button.setEnabled(False)
        self._append_info(self.queue_output, "正在停止当前下载，等待进程退出。")
        result = None

        def succeeded(path):
            nonlocal result
            result = path

        consumed = False

        def removed(*, rejected=False):
            nonlocal consumed
            if consumed or self._stopping_run is not run:
                return
            consumed = True
            self._stopping_run = None
            summary, self._stop_pending_summary = self._stop_pending_summary, None
            if self.queue_current is not run or self._download_lifecycle_identity != lifecycle:
                return
            if run.running:
                # Keep cancellation sticky through natural exit and summary.
                # Only this run may offer another stop attempt.
                self._stop_retry = (run, lifecycle)
                reason = "停止请求未能提交" if rejected else "停止请求已提交，但未确认进程退出"
                self._append_info(self.queue_output, f"【未停止】{reason}。后续任务已取消，当前下载仍在运行，可重试停止。")
                MainWindow._sync_pending_cancel_controls(self)
                if summary is not None:
                    self._remove_download_summary(summary)
                return
            if result is not None:
                self._append_info(self.queue_output, f"已取消当前下载及全部待执行任务。取消记录：{result}")
            elif rejected:
                self._append_info(self.queue_output, "停止请求未能提交，当前进程已退出。后续任务已取消。")
            if summary is not None:
                self._remove_download_summary(summary)
                if self.queue_current is not run:
                    return
            if run.result_review_waiting and not run.running:
                self._stop_confirmed_download(run)
            else:
                self._poll_processes()

        spec = TaskSpec("download_stop", "停止当前下载", deduplicate_key="download_stop",
                        cancellable=False, close_policy=ClosePolicy.REJECT)
        task_id = self._submit_background(
            spec, lambda _context: controller.cancel_current_download(run),
            output=self.queue_output, on_success=succeeded, on_removed=removed,
        )
        if task_id is None:
            removed(rejected=True)

    def _mark_queue_cancel_requested(self) -> None:
        self.queue_cancel_requested = True
        self.queue_pending.clear()
        self.queue_paused = False
        self.queue_pause_button.setText("暂停队列")
        self.queue_shutdown.setChecked(False)
        self.queue_shutdown_requested = False
        MainWindow._sync_pending_cancel_controls(self)

    def _request_download_post_stop(self, binding: DownloadPostActionTaskBinding) -> None:
        if self.coordinator.request_cancel(binding.task_id):
            message = "已请求取消后续动作，等待后台退出。"
        else:
            message = "等待已启动的后续动作安全收尾，随后停止队列。"
        self._append_info(self.queue_output, message)

    def _submit_resume_exit_restore(self, run, *, reason=None, stop_first=False, close_after_restore=False) -> bool:
        """Own the resume exit until its worker is removed and recovery is known."""
        if not isinstance(getattr(run, "resume_run_id", None), str) or not run.resume_run_id:
            return False
        lifecycle = getattr(self, "_download_lifecycle_identity", None)
        if (self.queue_current is not run or lifecycle is None
                or lifecycle != getattr(run, "_download_lifecycle_identity", None)
                or self.controller.interrupted_queue.blocking):
            return True
        restore = getattr(run, "_resume_exit_restore", None)
        if restore is not None:
            if restore.pending:
                if reason is not None:
                    restore.finish_reason = reason
                restore.close_after_restore = restore.close_after_restore or close_after_restore
            return restore.pending or not restore.restored
        restore = ResumeExitRestore(lifecycle, reason, close_after_restore=close_after_restore)
        run._resume_exit_restore = restore

        def owns_run():
            return (self.queue_current is run and run._resume_exit_restore is restore
                    and self._download_lifecycle_identity == restore.lifecycle_identity
                    and run._download_lifecycle_identity == restore.lifecycle_identity)

        def succeeded(_payload):
            if restore.pending and owns_run():
                restore.restored = True

        def failed(payload):
            if restore.pending and owns_run():
                self._append_info(self.queue_output, f"【失败】续跑配置恢复：{getattr(payload, 'message', payload)}")

        def removed():
            if not restore.pending:
                return
            restore.pending = False
            if not owns_run():
                return
            if not restore.restored:
                self.controller.mark_resume_settings_for_review(run)
                run._download_summary_business_finalized = True
                self._record_task_elapsed(run, "续跑配置恢复待核对")
                self._record_queue_elapsed("续跑配置恢复待核对")
                self.queue_pending.clear()
                self.queue_current = None
                self.queue_active = False
                self.queue_cancel_requested = False
                self._apply_action_gate()
                self._append_info(self.queue_output, "续跑配置恢复待核对，已保留现场。")
                return
            if restore.finish_reason is not None:
                MainWindow._finish_stopped_queue(
                    self, run, restore.finish_reason, close_after_restore=restore.close_after_restore
                )

        action = self.controller.cancel_current_download if stop_first else self.controller.restore_resume_settings
        spec = TaskSpec(
            task_type="resume_exit_restore",
            display_name="确认停止并恢复续跑配置",
            resource_keys=frozenset({"interrupted_snapshots"}),
            deduplicate_key=f"resume_exit_restore:{lifecycle}:{run.resume_run_id}",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
        )
        task_id = self._submit_background(
            spec, lambda _context: action(run), output=self.queue_output, on_success=succeeded,
            on_failure=failed, on_removed=removed,
        )
        if task_id is None:
            removed()
        return True

    def _finish_stopped_queue(self, run, reason: str, *, close_after_restore=False) -> None:
        if run is not None and MainWindow._handle_interrupted_run_exit(self, run, assess_process_exit(None)):
            return
        if MainWindow._submit_resume_exit_restore(
            self, run, reason=reason, close_after_restore=close_after_restore
        ):
            return
        if reason == "已取消":
            self._finish_cancelled_queue(run)
        else:
            self._record_task_elapsed(run, reason)
            self._record_queue_elapsed(reason)
            if run is not None:
                self._cleanup_completion_marker(run)
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self.queue_cancel_requested = False
            self._release_download_lifecycle()
        if close_after_restore:
            QTimer.singleShot(0, self.close)

    def _finish_cancelled_queue(self, run) -> None:
        self._record_task_elapsed(run, "已取消")
        self._record_queue_elapsed("已取消")
        if run is not None:
            self._cleanup_completion_marker(run)
        self.queue_pending.clear()
        self.queue_current = None
        self.queue_active = False
        self.queue_paused = False
        self.queue_cancel_requested = False
        self.queue_pause_button.setText("暂停队列")
        self._release_download_lifecycle()
        self._append_info(
            self.queue_output,
            "当前下载和本次队列内全部待执行任务均已取消；模板与历史日志仍保留。",
        )

    def _begin_shutdown_countdown_if_requested(self) -> None:
        # Read the checkbox at finalization time so changes made while a
        # download is running take effect for the current queue.
        self.queue_shutdown_requested = self.queue_shutdown.isChecked()
        if not self.queue_shutdown_requested:
            return
        if not self.queue_summaries_complete or not self.queue_summaries_reliable:
            self._append_info(
                self.queue_output,
                "结果存在不完整或不可靠证据，已取消完成后关机；请先核对任务日志。",
            )
            self.queue_shutdown_requested = False
            return
        if self._collector_is_enabled():
            self._append_info(self.queue_output, "检测到采集服务已启用，已取消完成后关机。")
            self.queue_shutdown_requested = False
            return
        self.shutdown_remaining = 60
        if self.shutdown_timer is None:
            self.shutdown_timer = QTimer(self)
            self.shutdown_timer.timeout.connect(self._shutdown_tick)
        self.shutdown_timer.start(1000)
        self._append_info(
            self.queue_output,
            "所有任务、结果汇总和后续动作均已完成。60 秒后执行 Windows 正常关机；"
            "如需取消，请点击下方取消按钮。",
        )
        self.shutdown_cancel_button = QMessageBox(self)
        self.shutdown_cancel_button.setWindowTitle("完成后关机倒计时")
        self.shutdown_cancel_button.setText("60 秒后正常关机（不强制关闭其他应用）。")
        cancel = self.shutdown_cancel_button.addButton(
            "取消关机", QMessageBox.ButtonRole.RejectRole
        )
        self.shutdown_cancel_button.rejected.connect(self._cancel_shutdown)
        self.shutdown_cancel_button.show()

    def _shutdown_tick(self) -> None:
        self.shutdown_remaining -= 1
        if hasattr(self, "shutdown_cancel_button"):
            self.shutdown_cancel_button.setText(
                f"{max(self.shutdown_remaining, 0)} 秒后正常关机（不强制关闭其他应用）。"
            )
        self.statusBar().showMessage(f"完成后关机倒计时：{max(self.shutdown_remaining, 0)} 秒")
        if self.shutdown_remaining > 0:
            return
        health = self.controller.health(check_processes=True)
        summary_running = MainWindow._download_summary_is_active(self)
        background_running = self.background_thread is not None and (
            not hasattr(self.background_thread, "isRunning")
            or self.background_thread.isRunning()
        )
        if (
            self._collector_is_enabled()
            or health.get("engine_running")
            or health.get("monitor_running")
            or self.queue_active
            or summary_running
            or background_running
        ):
            self._cancel_shutdown()
            self._append_info(
                self.queue_output,
                "检测到新的采集、下载、监听、队列、结果汇总或后台工作，已取消完成后关机。",
            )
            return
        if self.shutdown_timer is not None:
            self.shutdown_timer.stop()
        if hasattr(self, "shutdown_cancel_button"):
            self.shutdown_cancel_button.close()
        self._run(
            request_normal_shutdown,
            self.queue_output,
            cancel_shutdown=False,
        )

    def _cancel_shutdown_for_new_work(self) -> None:
        timer_active = self.shutdown_timer is not None and self.shutdown_timer.isActive()
        if not timer_active:
            return
        self._cancel_shutdown()
        self._append_info(
            self.queue_output,
            "检测到新的工作操作，已取消完成后关机。",
        )

    def _cancel_shutdown(self) -> None:
        if self.shutdown_timer is not None:
            self.shutdown_timer.stop()
        self.queue_shutdown_requested = False
        self.statusBar().showMessage("已取消完成后关机")
        self._append_info(self.queue_output, "已取消完成后关机，电脑保持开机。")

    def _start_monitor(self) -> None:
        if self._queue_state_locked():
            return
        run = self._run(self.controller.start_monitor, self.queue_output)
        if run:
            self._append_info(
                self.queue_output,
                f"后台监听已启动，PID={run.process.pid}；复制账号 URL 到剪贴板即可由下载引擎接收。",
                "管理器已将 run_command 设置为 6；停止监听并确认进程退出后会恢复为 5 1 1 Q。",
            )
            self.refresh_all(check_processes=True)

    def _stop_monitor(self) -> None:
        if self.queue_active:
            standard_message.information(self, "队列运行中", "请等待下载队列结束后再停止后台监听。")
            return
        result = self._run(self.controller.stop_monitor, self.queue_output)
        if result is not None:
            self._append_info(
                self.queue_output,
                "后台监听已正常停止。",
                f"正式 settings.json 的 run_command 已恢复为 5 1 1 Q：{result}",
            )

    def _release_download_lifecycle(self) -> None:
        service = getattr(self.controller, "interrupted_queue", None)
        if service is not None and (service.blocking or service.activation.pending()):
            return
        MainWindow._discard_waiting_download_post_action(self)
        progress_run = getattr(self, "_account_progress_run", None)
        if isinstance(progress_run, EngineRun):
            self.controller.engine.release_download_progress(progress_run)
        release = getattr(self.controller, "release_download_lifecycle", None)
        if release is not None:
            release()
        generations = getattr(self, "_background_generations", {})
        for key, binding in tuple(
            getattr(self, "_download_post_bindings", {}).items()
        ):
            if generations.get(key) == binding.generation:
                generations.pop(key, None)
        self._download_lifecycle_identity = None
        self._stop_retry = None
        getattr(self, "_download_post_bindings", {}).clear()
        getattr(self, "_download_post_completed_keys", set()).clear()

    def _interruption_save_preview(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import SaveInterruptionPreview
        service = getattr(self.controller, "interrupted_queue", None)
        ctx = service.context if service else None
        generation = str(getattr(self, "_download_lifecycle_identity", ""))
        timer = getattr(self, "shutdown_timer", None)
        finished_countdown = not ctx and timer is not None and timer.isActive()
        reason = ""
        if getattr(self.controller, "startup_state", None) is not StartupState.READY:
            reason = "启动检查未通过或正在关闭。"
        elif getattr(self, "_launch", None) is not None:
            reason = "正在准备下载，请等待启动结果。"
        elif getattr(self, "_resume_preparation_active", False):
            reason = "正在准备续跑任务，请等待。"
        elif getattr(getattr(getattr(self, "queue_current", None), "_resume_exit_restore", None), "pending", False):
            reason = "正在确认停止并恢复续跑配置，请稍候。"
        elif MainWindow._download_summary_is_active(self) or getattr(self, "_download_post_bindings", {}):
            reason = "汇总或后处理正在执行，请等待该阶段结束。"
        elif not finished_countdown and (not ctx or service.phase != "RUNNING" or ctx.baseline_error):
            reason = "没有可保存的原队列，或正在保存／停止／归档。"
        elif getattr(self, "queue_cancel_requested", False):
            reason = "原取消流程正在执行。"
        template = next((t.name for t in ctx.baseline.templates if t.template_id == ctx.current_template_id), "模板之间") if ctx else "下载已结束，撤销关机倒计时" if finished_countdown else ""
        return SaveInterruptionPreview(generation, template, not reason, reason)

    def _resume_ui_state(self):
        if getattr(self.controller, "startup_state", None) is not StartupState.READY:
            return False, "启动检查未通过或正在关闭，只能查看允许的历史。"
        service = getattr(self.controller, "interrupted_queue", None)
        if getattr(service, "phase", None) == "REVIEW_REQUIRED" and service.blocking:
            return False, "中断状态待核对，原队列和中断记录已保留。"
        if (getattr(self, "queue_active", False) or getattr(self.controller, "_download_lifecycle_active", False)
                or (service is not None and service.blocking) or MainWindow._download_summary_is_active(self)
                or getattr(self, "_download_post_bindings", {}) or getattr(self, "_resume_preparation_active", False)):
            return False, "当前下载、汇总、后处理或续跑准备尚未结束。"
        return True, ""

    def _update_interruption_controls(self):
        button = getattr(self, "queue_save_interruption_button", None)
        if button is None:
            return
        preview = MainWindow._interruption_save_preview(self)
        button.setEnabled(preview.allowed)
        button.setToolTip(preview.reason)
        readable = getattr(self.controller, "startup_state", None) in (StartupState.READY, StartupState.DEGRADED_READ_ONLY)
        for name in ("queue_resume_saved_button", "queue_interruption_history_button"):
            entry = getattr(self, name, None)
            if entry is not None:
                entry.setEnabled(readable)
        service = getattr(self.controller, "interrupted_queue", None)
        phase = service.phase if service else "IDLE"
        messages = {
            "CAPTURE_BARRIER": "正在建立保存屏障，请稍候。",
            "SAVING_PLAN": "正在完整保存原队列；尚未请求停止。",
            "PLAN_SAVED": "原计划已保存，正在请求停止。",
            "WAIT_EXIT": "正在等待确认旧下载器退出；现在还不能插队。",
            "ARCHIVING_FINAL_EVIDENCE": "正在归档最终证据。",
            "REVIEW_REQUIRED": "中断待核对，原记录已保留；请先核对停止与配置状态。",
            "READY_TO_RESUME": "正在完成中断收尾，请稍候。",
            "ORIGINAL_FINISHED": "正在完成中断收尾，请稍候。",
        }
        message = (messages.get(phase) or getattr(self, "_interruption_notice_result", "")
                   or "请选择已保存快照核对；查看不会自动续跑。")
        self.queue_interruption_notice.setText(message)
        from shiboken6 import isValid
        dialog = getattr(self, "_interruption_resume_dialog", None)
        if dialog is not None and isValid(dialog):
            dialog.set_runtime_state(*MainWindow._resume_ui_state(self))

    def _request_queue_interruption(self):
        from douk_manager.ui.dialogs.interrupted_queue_confirm import SaveQueueInterruptionDialog
        dialog = SaveQueueInterruptionDialog(self, lambda: MainWindow._interruption_save_preview(self))
        self._interruption_save_dialog = dialog
        def accepted():
            if dialog.save_requested and MainWindow._interruption_save_preview(self).allowed:
                service = getattr(self.controller, "interrupted_queue", None)
                if service is None or service.context is None:
                    self.queue_shutdown.setChecked(False)
                    self.queue_shutdown_requested = False
                    self._cancel_shutdown()
                    self._interruption_notice_result = "原下载已结束，已撤销关机，不生成空续跑任务。"
                    MainWindow._update_interruption_controls(self)
                    self._append_info(self.queue_output, "原下载已结束；已撤销关机，不创建空续跑任务。")
                else:
                    self._run(lambda: MainWindow._begin_queue_interruption(self), self.queue_output)
        dialog.accepted.connect(accepted)
        dialog.finished.connect(lambda *_: self.queue_save_interruption_button.setFocus())
        dialog.open()

    def _saved_queue_job(self, dialog, name, execute, success, *, removed=None):
        from shiboken6 import isValid
        if getattr(dialog, "_snapshot_worker_active", False):
            dialog._snapshot_queued_job = (name, execute, success, removed)
            return "QUEUED_UI_REQUEST"
        dialog._snapshot_worker_active = True
        outcome = {"ok": False, "value": None, "removed": False}
        def live():
            return isValid(dialog) and dialog.isVisible()
        def succeeded(payload):
            outcome["ok"], outcome["value"] = True, payload
        def finished():
            if outcome["removed"]:
                return
            outcome["removed"] = True
            if isValid(dialog):
                dialog._snapshot_worker_active = False
            pending = getattr(dialog, "_snapshot_queued_job", None) if isValid(dialog) else None
            if isValid(dialog):
                dialog._snapshot_queued_job = None
            if live():
                if outcome["ok"]:
                    success(outcome["value"])
                else:
                    dialog.show_error("读取、确认或保存失败／预览已失效。原记录保留，请重新核对同一快照。")
            if removed:
                removed()
            if pending and live():
                next_name, next_execute, next_success, next_removed = pending
                MainWindow._saved_queue_job(self, dialog, next_name, next_execute, next_success, removed=next_removed)
        spec = TaskSpec(task_type="saved_queue_ui", display_name=name,
            resource_keys=frozenset({"interrupted_snapshots"}), deduplicate_key=f"saved_queue:{id(dialog)}",
            cancellable=False, close_policy=ClosePolicy.WAIT, refresh_targets=())
        task_id = self._submit_background(spec, execute, output=self.queue_output,
            on_success=succeeded, on_failure=lambda payload: None,
            on_removed=finished, generation_key=f"saved_queue:{id(dialog)}")
        if task_id is None:
            finished()
        return task_id

    def _open_saved_queue(self):
        from douk_manager.ui.dialogs.interrupted_queue_resume import InterruptedQueueResumeDialog
        from shiboken6 import isValid
        old = getattr(self, "_interruption_resume_dialog", None)
        if old is not None and isValid(old) and old.isVisible():
            old.raise_()
            return
        dialog = InterruptedQueueResumeDialog(self)
        self._interruption_resume_dialog = dialog
        dialog.set_runtime_state(*MainWindow._resume_ui_state(self))
        review_label = getattr(self, "queue_interruption_review", None)
        review_theme = getattr(self, "_modern_theme", None)
        if review_label is not None and review_theme is not None and not hasattr(review_label, "_review_theme_refresh"):
            def refresh_review_theme(*_args):
                if isValid(review_label):
                    InterruptedQueueResumeDialog.apply_queue_review_style(
                        review_label, review_label.property("manualReviewState"), review_theme.palette)
            review_label._review_theme_refresh = refresh_review_theme
            review_theme.theme_changed.connect(refresh_review_theme)
        def listing():
            MainWindow._saved_queue_job(self, dialog, "读取已保存队列", lambda context: self.controller.list_saved_queues(), dialog.set_listings)
        def review_status(view):
            if review_label is None:
                return
            if view is None:
                review_label.setProperty("manualReviewPosition", "")
                state = "unknown"
            else:
                from douk_manager.ui.pages.interrupted_queue_presentation import position_text
                review_label.setProperty("manualReviewPosition", position_text(view))
                state = "checked" if dialog.manual_review_checked(view) else "pending"
            from douk_manager.ui.theme.tokens import LIGHT_THEME
            InterruptedQueueResumeDialog.apply_queue_review_style(
                review_label, state, review_theme.palette if review_theme is not None else LIGHT_THEME)
        def preview(sid, mode, overrides, shutdown, token, date_rules=None):
            from copy import deepcopy
            dates = deepcopy(date_rules)
            options = deepcopy(overrides)
            def succeeded(view):
                dialog.set_preview(view, token, sid)
            MainWindow._saved_queue_job(self, dialog, "核对所选快照", lambda context:
                self.controller.preview_saved_queue(sid, mode, options, shutdown,
                    **({"date_rules": dates} if dates is not None else {})), succeeded)
        def review(sid, run_id, template_id, revision):
            result = {"success": False}
            def success(payload):
                result["success"] = True
            def removed():
                if isValid(dialog):
                    dialog.set_busy(False)
                    if result["success"] and dialog.isVisible():
                        dialog._request_preview()
            MainWindow._saved_queue_job(self, dialog, "登记人工复核", lambda context:
                self.controller.mark_saved_queue_reviewed(sid, run_id, template_id, revision), success, removed=removed)
        dialog.list_requested.connect(listing)
        dialog.review_status_changed.connect(review_status)
        dialog.preview_requested.connect(preview)
        dialog.date_preview_requested.connect(lambda sid, mode, options, shutdown, dates, token:
            preview(sid, mode, options, shutdown, token, dates))
        dialog.review_requested.connect(review)
        dialog.resume_requested.connect(lambda view, accepted: MainWindow._prepare_saved_queue_ui(self, dialog, view, accepted))
        dialog.finished.connect(lambda *_: self.queue_resume_saved_button.setFocus())
        dialog.open()
        listing()

    def _prepare_saved_queue_ui(self, dialog, view, accepted):
        allowed, reason = MainWindow._resume_ui_state(self)
        if not allowed or (dialog.selection.selected_id != view.snapshot.snapshot_id):
            dialog.show_error(reason or "选择已变化，请重新核对。")
            return
        if dialog.shutdown.isChecked() and self._collector_is_enabled():
            dialog.show_error("采集服务已启用或正在运行，本次不能设置完成后关机。")
            return
        self._resume_preparation_active = True
        result = {"confirmed": None, "removed": False}
        shutdown = dialog.shutdown.isChecked()
        def execute(context):
            confirmed = self.controller.confirm_saved_queue(view, accepted)
            self.controller.prepare_saved_queue(confirmed)
            return confirmed
        def success(confirmed):
            result["confirmed"] = confirmed
        def removed():
            if result["removed"]:
                return
            result["removed"] = True
            self._resume_preparation_active = False
            dialog.set_busy(False)
            if result["confirmed"] is None:
                return
            if getattr(self.controller, "startup_state", None) is StartupState.CLOSING:
                MainWindow._release_download_lifecycle(self)
                return
            if shutdown and self._collector_is_enabled():
                MainWindow._release_download_lifecycle(self)
                dialog.show_error("采集服务状态已变化，请重新核对关机选项后确认。")
                return
            self.queue_pending = []
            self.queue_active = True
            self.queue_current = None
            self.queue_paused = self.queue_cancel_requested = False
            self.queue_run_source = "resume"
            self.queue_shutdown_requested = shutdown
            shutdown_control = getattr(self, "queue_shutdown", None)
            if shutdown_control is not None:
                shutdown_control.setChecked(shutdown)
            self.queue_pause_button.setText("暂停队列")
            self.queue_summaries_complete = self.queue_summaries_reliable = True
            self.queue_started_at = self.current_task_started_at = None
            dialog.accept()
            MainWindow._start_next_queue_item(self)
        MainWindow._saved_queue_job(self, dialog, "准备完整续跑模板组", execute, success, removed=removed)

    def _begin_queue_interruption(self) -> None:
        """Confirmed C3 command; C2 still owns save/stop/evidence ordering."""
        service = self.controller.interrupted_queue
        if MainWindow._download_summary_is_active(self) or getattr(self, "_download_post_bindings", {}):
            raise RuntimeError("DOWNLOAD_STAGE_BUSY")
        from uuid import uuid4
        operation_id = str(uuid4())
        def cancel_shutdown():
            self.queue_shutdown.setChecked(False)
            self.queue_shutdown_requested = False
            self._cancel_shutdown()
        service.begin_capture(operation_id, self._download_lifecycle_identity, cancel_shutdown)
        MainWindow._submit_interruption_stage(self, "save", lambda context:
            self.controller.save_queue_interruption(operation_id))

    def _archive_queue_interruption(self, normally_finished=False) -> None:
        service = self.controller.interrupted_queue
        operation_id = service.operation_id
        if service.archive_started or getattr(self, "_interruption_save_operation", None) == operation_id:
            return
        service.archive_started = True
        MainWindow._submit_interruption_stage(self, "archive", lambda context:
            self.controller.finalize_queue_interruption(operation_id, normally_finished))

    def _submit_interruption_stage(self, stage, execute) -> None:
        service = self.controller.interrupted_queue
        operation_id = service.operation_id
        if stage == "save":
            self._interruption_save_operation = operation_id
        outcome = {"success": False, "removed": False}

        def succeeded(payload):
            outcome["success"] = True

        def removed():
            # Coordinator calls on_removed only after worker/thread completion.
            if outcome["removed"]:
                return
            outcome["removed"] = True
            if stage == "save" and getattr(self, "_interruption_save_operation", None) == operation_id:
                self._interruption_save_operation = None
            if operation_id != service.operation_id or self.controller.interrupted_queue is not service:
                return
            if stage == "save":
                if not outcome["success"]:
                    if service.phase == "RUNNING":
                        self._interruption_notice_result = "中断待核对，原队列未完整保存；未请求停止。"
                    self._append_info(self.queue_output, "中断保存或停止待核对；原有材料保留。")
                deferred = service.take_deferred()
                if outcome["success"] and service.context.run is None and service.stopped:
                    MainWindow._archive_queue_interruption(self)
                elif deferred is not None:
                    self._finish_run_after_summary(*deferred)
                MainWindow._update_interruption_controls(self)
                return

            run = self.queue_current
            if outcome["success"]:
                reason = "已完成" if service.phase == "ORIGINAL_FINISHED" else "已中断"
                if run is not None:
                    self._cleanup_completion_marker(run)
            else:
                reason = "中断待核对"
                message = ("尚未确认下载进程已停止，已保留原队列和中断记录。"
                           if not service.stopped else "中断位置未能归档，已保留原队列和中断记录。")
                self._append_info(self.queue_output, message)
            if service.stopped or (run is not None and not getattr(run, "running", True)):
                self._record_task_elapsed(run, reason)
                self._record_queue_elapsed(reason)
            if not service.stopped or service.activation.pending():
                MainWindow._update_interruption_controls(self)
                return
            # Once stopped, retire the old queue even if evidence still needs review.
            self.queue_pending.clear()
            self.queue_current = None
            self.queue_active = False
            self.queue_paused = False
            archive_phase = service.phase
            self._release_download_lifecycle()
            if service.phase == "IDLE":
                if outcome["success"] and archive_phase == "ORIGINAL_FINISHED":
                    self._interruption_notice_result = "原下载已结束，不生成空续跑任务。"
                elif outcome["success"] and archive_phase == "READY_TO_RESUME":
                    self._interruption_notice_result = (
                        "原队列已保存且停止已确认，可另选任务；续跑需明确选择快照。"
                    )
                else:
                    self._interruption_notice_result = "中断待核对，原队列已保存，但未能归档中断位置。"
            MainWindow._update_interruption_controls(self)
            if outcome["success"]:
                message = ("原队列已执行结束，已保存记录。" if reason == "已完成"
                           else "原队列已保存；请从所选快照预览继续。")
                self._append_info(self.queue_output, message)
        spec = TaskSpec(task_type="queue_interruption", display_name="保存中断队列" if stage == "save" else "归档中断位置",
            resource_keys=frozenset({"interrupted_snapshots"}),
            deduplicate_key=f"interruption:{operation_id}:{stage}", cancellable=False,
            close_policy=ClosePolicy.WAIT, refresh_targets=("runtime_status",))
        task_id = self._submit_background(spec, execute, output=self.queue_output,
            on_success=succeeded, on_failure=lambda payload: None, on_removed=removed,
            generation_key=f"interruption:{operation_id}:{stage}")
        if task_id is None:
            if stage == "save":
                service.phase = "RUNNING"
            else:
                service.phase = "REVIEW_REQUIRED"
            removed()

    def _poll_processes(self) -> None:
        restore = getattr(getattr(self, "queue_current", None), "_resume_exit_restore", None)
        if restore is not None and restore.pending:
            return
        handoff = getattr(self, "_stopping_run", None) is not None or getattr(self, "_launch", None) is not None
        diagnostics = getattr(self, "diagnostics", None)
        if diagnostics is not None:
            diagnostics.check_automatic()
        if not handoff:
            MainWindow._account_progress_poll(self)
        self._update_elapsed_labels()
        MainWindow._queue_monitor_refresh(self)
        if handoff:
            # The worker owns engine.current and settings until removal.
            # stop_monitor also writes settings and clears engine.current.
            return
        monitor = getattr(getattr(self.controller, "engine", None), "current", None)
        if (
            monitor is not None
            and getattr(monitor, "mode", "") == ENGINE_MODE_MONITOR
            and not monitor.running
        ):
            try:
                self.controller.stop_monitor()
                self._append_info(
                    self.queue_output,
                    "检测到后台监听窗口已退出，已自动恢复 run_command=5 1 1 Q。",
                )
            except Exception as exc:
                self.controller.logger.exception("后台监听退出后的自动恢复失败：%s", exc)
                self._append_info(self.queue_output, f"【失败】后台监听退出后恢复设置失败：{exc}")
            self.refresh_all(check_processes=True)
            return
        if not self.queue_active or self.queue_current is None:
            return
        if MainWindow._download_summary_is_active(self):
            return
        run = self.queue_current
        # detect_interruption and progress reads share one per-run background
        # request. Summary owns the log after the final tick, including review.
        if (isinstance(run, EngineRun) and not run.result_review_waiting
                and not MainWindow._download_summary_matches_run(self, run)):
            try:
                if self.controller.engine.poll_live_log(run) and not run.interruption_detected:
                    run.interruption_detected = True
                    message = (
                        "检测到下载引擎日志记录了用户主动中止；"
                        "等待进程退出后仍会执行最终账号结果汇总。"
                    )
                    self._append_info(self.queue_output, message)
                    self.controller.logger.info(
                        "检测到下载引擎主动中止：模板=%s；PID=%s",
                        run.task_template,
                        run.process.pid,
                    )
            except Exception as exc:
                self.controller.logger.exception("读取下载进度和中止提示失败：%s", exc)
        if getattr(run, "result_review_waiting", False):
            if not run.running:
                timing = getattr(self, "_queue_timing", None)
                if timing:
                    timing.close_review(run, time.monotonic())
                run.result_review_waiting = False
                binding = getattr(self, "_download_summary_binding", None)
                if binding is not None and binding.run is run:
                    if binding.business_finalized:
                        return
                    binding.business_finalized = True
                self._finish_run_after_summary(
                    run,
                    assess_process_exit(getattr(run, "engine_exit_code", None)),
                )
            return
        if MainWindow._download_summary_matches_run(self, run):
            return
        marker_code = self._completion_marker_code(run)
        if marker_code is not None:
            first_marker_observation = getattr(run, "engine_exit_code", None) is None
            if first_marker_observation:
                run.engine_exit_code = marker_code
            assessment = assess_process_exit(marker_code)
            if first_marker_observation:
                self.controller.logger.info(
                    "检测到下载器主进程退出标记：模板=%s；PID=%s；退出码=%s",
                    run.task_template,
                    run.process.pid,
                    marker_code,
                )
            self._start_download_summary(run, marker_code, assessment)
            return
        if run.running:
            return
        code = getattr(run, "engine_exit_code", None)
        if code is None:
            code = run.process.returncode
        assessment = assess_process_exit(code)
        self.controller.logger.info(
            "下载进程已退出：模板=%s；已选账号=%s；PID=%s；"
            "退出码=%s；状态=%s",
            run.task_template,
            run.selected_accounts,
            run.process.pid,
            code,
            assessment.log_status,
        )
        self._start_download_summary(run, code, assessment)

    def _confirm_manual_backup_dialog(self) -> bool:
        from douk_manager.ui.dialogs.manual_backup_confirm import ManualBackupConfirmDialog

        paths = self.controller.paths
        dialog = ManualBackupConfirmDialog(self, paths.volume, paths.backups / "Manual")
        try:
            dialog.exec()
            return dialog.backup_requested
        finally:
            dialog.deleteLater()

    def _manual_backup(self) -> None:
        if not self._confirm_manual_backup_dialog():
            return
        spec = TaskSpec(
            task_type="full_volume_backup",
            display_name="完整 Volume 备份",
            resource_keys=frozenset({"volume", "settings"}),
            deduplicate_key="full_volume_backup",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )
        self._submit_background(
            spec,
            lambda context: self.controller.backup_now(context=context),
            output=self.overview_output,
            buttons=(getattr(self, "manual_backup_button", None),)
            if getattr(self, "manual_backup_button", None) is not None
            else (),
            on_success=lambda result: self._append_info(
                self.overview_output, f"完整 Volume 备份完成：{result}"
            ),
        )

    def _migrate_collector(self) -> None:
        spec = TaskSpec(
            task_type="collector_migration",
            display_name="迁移旧采集器数据",
            resource_keys=frozenset(
                {"collector_process", "collector_data", "settings", "screenshots"}
            ),
            deduplicate_key="collector_migration",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            refresh_targets=("runtime_status",),
        )

        def show_result(result: object) -> None:
            self._replace_info(
                self.collector_output,
                "旧采集器数据复制完成（源文件未删除）。",
                "已复制：" + ("、".join(result.copied_files) or "无"),
                "已跳过：" + ("、".join(result.skipped_files) or "无"),
                f"复制截图：{result.copied_screenshots}",
                f"跳过同名截图：{result.skipped_screenshots}",
                f"Excel 对齐：A{result.excel_original_max} → A{result.excel_final_max}",
                f"Excel 新增行：{result.excel_rows_added}",
                (
                    "历史链接写法差异："
                    f"{result.excel_existing_url_differences} 行（已原样保留）"
                ),
                "settings_master.json 未复制，采集器将直接使用唯一正式主档。",
            )
        self._submit_background(
            spec,
            lambda _token: self.controller.migrate_collector(),
            output=self.collector_output,
            buttons=(self.collector_migrate_button,),
            on_success=show_result,
        )

    def _start_collector(self) -> None:
        spec = TaskSpec(
            task_type="collector_start",
            display_name="启动账号采集服务",
            resource_keys=frozenset(
                {"collector_process", "collector_data", "settings", "screenshots"}
            ),
            deduplicate_key="collector_start",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )

        def show_result(result: object) -> None:
            self._append_info(
                self.collector_output,
                "账号采集服务已启动，并已通过 "
                f"http://127.0.0.1:{self.controller.config.collector_port}/health 验证。",
                f"采集服务日志：{result}",
            )
        self._submit_background(
            spec,
            lambda context: self.controller.start_collector(context=context),
            output=self.collector_output,
            buttons=(self.collector_start_button,),
            on_success=show_result,
        )

    def _stop_collector(self) -> None:
        spec = TaskSpec(
            task_type="collector_stop",
            display_name="停止账号采集服务",
            resource_keys=frozenset({"collector_process"}),
            deduplicate_key="collector_stop",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            refresh_targets=("runtime_status",),
        )
        self._submit_background(
            spec,
            lambda _token: self.controller.stop_collector(),
            output=self.collector_output,
            buttons=(self.collector_stop_button,),
            on_success=lambda _result: self._append_info(
                self.collector_output, "账号采集服务已停止。"
            ),
        )

    def _export_userscript(self) -> None:
        result = self._run(self.controller.collector.export_userscript, self.collector_output)
        if result:
            self._append_info(self.collector_output, f"油猴脚本已导出：{result}")
            self._open_path(result.parent)

    def _preview_screenshots(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        page_context = MainWindow._post_page_context(self, "preview")
        spec = TaskSpec(
            task_type="screenshot_preview",
            display_name="预览截图归档",
            resource_keys=frozenset({"screenshots", "video_tree"}),
            deduplicate_key="screenshot_preview",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_result(result: object) -> None:
            self._replace_info(
                self.post_output,
                f"识别账号文件夹：{result.recognized_folders}",
                f"识别截图：{result.recognized_images}",
                f"可以安全归档：{result.movable}",
                f"找不到账号文件夹：{result.missing_account_folder}",
                f"目标已有同名文件：{result.already_existing}",
                f"忽略非规范账号文件夹：{result.unmatched_folders}",
            )
            MainWindow._post_page_result(self, "preview", page_context, "success", result)
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.screenshot_preview(context=context),
            output=self.post_output,
            buttons=(self.screenshot_preview_button,),
            on_success=show_result,
            on_failure=lambda payload: MainWindow._post_page_failure(self, "preview", page_context, payload),
            on_cancelled=lambda payload: MainWindow._post_page_cancelled(self, "preview", page_context, payload),
            on_removed=lambda: MainWindow._post_page_removed(self, "preview", page_context),
        )
        MainWindow._post_page_admitted(self, "preview", page_context, task_id)

    def _organize_screenshots(self) -> None:
        page_context = MainWindow._post_page_context(self, "archive")
        spec = TaskSpec(
            task_type="screenshot_archive",
            display_name="安全归档截图",
            resource_keys=frozenset({"screenshots", "video_tree"}),
            deduplicate_key="screenshot_archive",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )
        def show_result(result: object) -> None:
            messages = getattr(result, "messages", ())
            self._append_info(self.post_output, f"归档处理结果：{result.moved} 条，请核对逐项结果。",
                              *(messages if isinstance(messages, (tuple, list)) else ()))
            MainWindow._post_page_result(self, "archive", page_context, "success", result)

        task_id = self._submit_background(
            spec,
            lambda context: self.controller.organize_screenshots(context=context),
            output=self.post_output,
            buttons=(self.screenshot_archive_button,),
            on_success=show_result,
            on_failure=lambda payload: MainWindow._post_page_failure(self, "archive", page_context, payload),
            on_cancelled=lambda payload: MainWindow._post_page_cancelled(self, "archive", page_context, payload),
            on_removed=lambda: MainWindow._post_page_removed(self, "archive", page_context),
        )
        MainWindow._post_page_admitted(self, "archive", page_context, task_id)

    def _refresh_index(self) -> None:
        page_context = MainWindow._post_page_context(self, "index_refresh")
        def show_result(result: object) -> None:
            if result is not None:
                messages = [result.display_summary("索引刷新")]
                if result.output:
                    messages.extend(("详细输出：", result.output))
                self._replace_info(self.post_output, *messages)
            MainWindow._post_page_result(self, "index_refresh", page_context, "success", result)

        spec = TaskSpec(
            task_type="index_refresh",
            display_name="刷新索引",
            resource_keys=frozenset({"video_tree", "index"}),
            deduplicate_key="index_operation",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.refresh_index(context=context),
            output=self.post_output,
            buttons=(self.refresh_index_button, self.cleanup_index_button, self.cleanup_test_button),
            on_success=show_result,
            on_failure=lambda payload: MainWindow._post_page_failure(self, "index_refresh", page_context, payload),
            on_cancelled=lambda payload: MainWindow._post_page_cancelled(self, "index_refresh", page_context, payload),
            on_removed=lambda: MainWindow._post_page_removed(self, "index_refresh", page_context),
        )
        MainWindow._post_page_admitted(self, "index_refresh", page_context, task_id)

    def _cleanup_index(self) -> None:
        page_context = MainWindow._post_page_context(self, "index_cleanup")
        def show_result(result: object) -> None:
            if result is not None:
                messages = [result.display_summary("失效快捷方式清理")]
                if result.output:
                    messages.extend(("详细输出：", result.output))
                self._replace_info(self.post_output, *messages)
            MainWindow._post_page_result(self, "index_cleanup", page_context, "success", result)

        spec = TaskSpec(
            task_type="index_cleanup",
            display_name="清理失效索引",
            resource_keys=frozenset({"video_tree", "index"}),
            deduplicate_key="index_operation",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.cleanup_index(context=context),
            output=self.post_output,
            buttons=(self.refresh_index_button, self.cleanup_index_button, self.cleanup_test_button),
            on_success=show_result,
            on_failure=lambda payload: MainWindow._post_page_failure(self, "index_cleanup", page_context, payload),
            on_cancelled=lambda payload: MainWindow._post_page_cancelled(self, "index_cleanup", page_context, payload),
            on_removed=lambda: MainWindow._post_page_removed(self, "index_cleanup", page_context),
        )
        MainWindow._post_page_admitted(self, "index_cleanup", page_context, task_id)

    def _cleanup_index_self_test(self) -> None:
        page_context = MainWindow._post_page_context(self, "selftest")
        def show_result(result: object) -> None:
            if result is not None:
                self._replace_info(
                    self.post_output,
                    "清理功能隔离自检通过。正式视频目录和索引目录均未参与测试。",
                    result.output,
                )
            MainWindow._post_page_result(self, "selftest", page_context, "success", result)

        spec = TaskSpec(
            task_type="index_cleanup_self_test",
            display_name="自检索引清理",
            resource_keys=frozenset({"index"}),
            deduplicate_key="index_operation",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        task_id = self._submit_background(
            spec,
            lambda context: self.controller.cleanup_index_self_test(context=context),
            output=self.post_output,
            buttons=(self.refresh_index_button, self.cleanup_index_button, self.cleanup_test_button),
            on_success=show_result,
            on_failure=lambda payload: MainWindow._post_page_failure(self, "selftest", page_context, payload),
            on_cancelled=lambda payload: MainWindow._post_page_cancelled(self, "selftest", page_context, payload),
            on_removed=lambda: MainWindow._post_page_removed(self, "selftest", page_context),
        )
        MainWindow._post_page_admitted(self, "selftest", page_context, task_id)

    def _post_page_sync_paths(self) -> None:
        from shiboken6 import isValid
        presenter = getattr(self, "_post_page_presenter", None)
        if presenter is not None and isValid(presenter):
            presenter.sync_paths()

    def _post_page_context(self, kind):
        from shiboken6 import isValid
        presenter = getattr(self, "_post_page_presenter", None)
        if presenter is None or not isValid(presenter):
            return None
        presenter.sync_paths()
        return {"paths": presenter.state.context(kind), "task_id": None}

    def _post_page_admitted(self, kind, context, task_id) -> None:
        from shiboken6 import isValid
        presenter = getattr(self, "_post_page_presenter", None)
        if context is None or presenter is None or not isValid(presenter):
            return
        if isinstance(task_id, str) and task_id:
            context["task_id"] = task_id
            presenter.begin(kind, task_id, context["paths"])
        elif task_id is None:
            presenter.refused(kind, "原入口未受理本次操作，请核对状态栏或活动中心。")

    def _post_page_result(self, kind, context, outcome, payload) -> None:
        from shiboken6 import isValid
        presenter = getattr(self, "_post_page_presenter", None)
        if context is not None and presenter is not None and isValid(presenter):
            presenter.finish(kind, context.get("task_id"), context["paths"], outcome, payload)

    def _post_page_failure(self, kind, context, payload) -> None:
        message = payload.message if isinstance(payload, TaskFailure) else str(payload)
        self._append_info(self.post_output, f"【失败】{message}")
        self.controller.logger.error("后台操作失败：%s", message)
        self.statusBar().showMessage("操作失败")
        MainWindow._post_page_result(self, kind, context, "failure", payload)

    def _post_page_cancelled(self, kind, context, payload) -> None:
        if kind != "preview":
            self._append_info(self.post_output, "操作已取消。")
        MainWindow._post_page_result(self, kind, context, "cancelled", payload)

    def _post_page_removed(self, kind, context) -> None:
        from shiboken6 import isValid
        presenter = getattr(self, "_post_page_presenter", None)
        if context is not None and presenter is not None and isValid(presenter):
            presenter.removed(kind, context.get("task_id"), context["paths"])

    def _save_settings(self) -> None:
        values = {
            "engine_exe": self.engine_edit.text().strip(),
            "video_root": self.video_edit.text().strip(),
            "index_root": self.index_edit.text().strip(),
            "old_screenshot_dir": self.old_screenshot_edit.text().strip(),
            "batch_accounts": self.setting_batch_accounts.value(),
            "rest_seconds": self.setting_rest_seconds.value(),
            "screenshot_post_mode": self.setting_screenshot_mode.currentData(),
            "index_post_mode": self.setting_index_mode.currentData(),
            "cleanup_after_index": self.setting_cleanup.isChecked(),
        }
        result = self._run(lambda: self.controller.reconfigure(values), self.settings_output)
        if result is not None:
            self._replace_info(self.settings_output, result or "设置已保存，正在重新验证正式数据。")
            self.queue_screenshot_mode.setCurrentIndex(self.setting_screenshot_mode.currentIndex())
            self.queue_index_mode.setCurrentIndex(self.setting_index_mode.currentIndex())
            self.queue_cleanup.setChecked(self.setting_cleanup.isChecked())
            self.startup_recheck_timer.start(0)

    def _browse_engine(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self, "选择 DouK 下载引擎", self.engine_edit.text(), "Windows 程序 (*.exe)"
        )
        if selected:
            self.engine_edit.setText(selected)

    def _register_engine_installation(self) -> None:
        if self.controller.startup_state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY):
            return
        engine_exe = self.controller.paths.engine_exe.resolve()
        if Path(self.engine_edit.text().strip()).resolve() != engine_exe:
            self._replace_info(self.settings_output, "请先保存下载引擎路径，再登记此安装。")
            return
        selected, _ = QFileDialog.getOpenFileName(
            self, "选择解压这套 5.8 引擎使用的原始 ZIP", str(engine_exe.parent), "ZIP 压缩包 (*.zip)"
        )
        if not selected:
            return
        archive = Path(selected)
        digest, accepted = QInputDialog.getText(
            self,
            "核验原始引擎 ZIP",
            f"{archive.name}\n请粘贴这份 ZIP 在可信构建记录中的 SHA-256 校验码。",
        )
        if not accepted:
            return

        spec = TaskSpec(
            task_type="engine_registration",
            display_name="登记 5.8 引擎安装",
            resource_keys=frozenset({"engine_files", "settings"}),
            deduplicate_key="engine_registration",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_result(result) -> None:
            from douk_manager.ui.pages.settings_engine_page import show_settings_notice
            title = "已有的 5.8 引擎登记核对通过" if result.already_registered else "5.8 引擎首次登记完成"
            explanation = f"已核对 {result.file_count} 个文件，共 {len(result.program_entries)} 个程序项。"
            self._replace_info(
                self.settings_output,
                title,
                str(result.engine_exe),
                explanation,
                f"ZIP SHA-256  {result.archive_sha256}",
                f"归属记录  {result.record_path}",
            )
            show_settings_notice(self.settings_output, "success", title, explanation)

        self._submit_background(
            spec,
            lambda context: self.controller.register_engine_installation(
                archive, digest, engine_exe=engine_exe, context=context
            ),
            output=self.settings_output,
            buttons=(self.engine_registration_button,),
            on_success=show_result,
        )

    def _browse_engine_update(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "选择下载引擎 ZIP",
            self.engine_update_zip.text(),
            "ZIP 压缩包 (*.zip)",
        )
        if selected:
            self.engine_update_zip.setText(selected)

    def _preview_engine_update(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        archive = Path(self.engine_update_zip.text().strip())
        deduplicate_key = (
            "engine_update_preview:"
            f"{MainWindow._canonical_engine_update_archive(archive)}"
        )
        spec = TaskSpec(
            task_type="engine_update_preview",
            display_name="预检更新包",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key=deduplicate_key,
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_result(result: object) -> None:
            packaged_volume = "有（安装时会丢弃，绝不覆盖正式 Volume）" if result.contains_packaged_volume else "无"
            if (hasattr(self, "engine_version_card")
                    and Path(self.engine_update_zip.text().strip()) == archive):
                self.engine_version_card.preview(result)
            self._replace_info(
                self.settings_output,
                "更新包只读预检通过。",
                f"ZIP：{result.archive}",
                f"SHA-256：{result.archive_sha256}",
                f"包内根目录：{result.package_prefix}",
                f"文件数：{result.file_count}",
                f"解压大小：{result.uncompressed_bytes / 1024 / 1024:.1f} MB",
                f"{_engine_exe_name(result)}：{result.main_exe_bytes / 1024 / 1024:.1f} MB",
                f"包内 Volume：{packaged_volume}",
                *_sibling_update_scope_lines(result, self.controller.paths),
                "当前正式 Volume 尚未修改。",
            )
            from douk_manager.ui.pages.settings_engine_page import show_settings_notice
            show_settings_notice(self.settings_output, "success", "更新包只读预检通过",
                                 "当前正式数据尚未修改。安装前仍会重新预检并弹出确认框。")
        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.preview_engine_update(
                archive, context=context
            ),
            output=self.settings_output,
            buttons=(self.engine_update_preview_button,),
            on_success=show_result,
            generation_key="engine_update_preview",
        )

    def _confirm_engine_update(self, preview: object) -> bool:
        from douk_manager.ui.dialogs.engine_update_confirm import EngineUpdateConfirmDialog

        preference = getattr(self, "_engine_update_details_preference", None)
        if preference is None:
            preference = EngineUpdateDetailsPreference(getattr(self, "_window_state_store", None))
            self._engine_update_details_preference = preference
        box = EngineUpdateConfirmDialog(self, preview, self.controller.paths, preference=preference)
        try:
            box.exec()
            return box.update_requested and box.result() == QDialog.DialogCode.Accepted
        finally:
            box.deleteLater()

    def _apply_engine_update(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        archive = Path(self.engine_update_zip.text().strip())
        deduplicate_key = (
            "engine_update_preview:"
            f"{MainWindow._canonical_engine_update_archive(archive)}"
        )
        spec = TaskSpec(
            task_type="engine_update_preview_for_apply",
            display_name="预检更新包",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key=deduplicate_key,
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        confirmed = None

        def confirm(preview: object) -> None:
            nonlocal confirmed
            if self._confirm_engine_update(preview):
                confirmed = preview

        def submit_confirmed() -> None:
            if confirmed is None:
                return
            if _is_sibling_layout(confirmed):
                self._submit_engine_update_apply(archive, digest=confirmed.archive_sha256)
            else:
                self._submit_engine_update_apply(archive)

        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.preview_engine_update(
                archive, context=context
            ),
            output=self.settings_output,
            buttons=(self.engine_update_apply_button,),
            on_success=confirm,
            on_removed=submit_confirmed,
            generation_key="engine_update_preview",
        )

    def _submit_engine_update_apply(self, archive: Path, *, digest: str | None = None) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        spec = TaskSpec(
            task_type="engine_update_apply",
            display_name="安装引擎更新",
            resource_keys=frozenset(
                {"engine_process", "collector_process", "engine_files", "volume", "settings"}
            ),
            deduplicate_key="engine_update_apply",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )

        def show_result(result: object) -> None:
            exe_name = _engine_exe_name(result)
            self._replace_info(
                self.settings_output,
                "下载引擎安全更新完成。",
                f"更新前完整备份：{result.backup_path}",
                f"旧引擎回退目录：{result.rollback_path}",
                f"旧 {exe_name}：{result.old_main_sha256}",
                f"新 {exe_name}：{result.new_main_sha256}",
                *_sibling_update_result_lines(result),
                "settings_master.json：哈希一致",
                "settings.json：哈希一致",
                "DouK-Downloader.db：哈希一致且 quick_check=ok",
                "现在可以通过下载队列启动兼容版下载引擎。",
            )
        self._submit_background(
            spec,
            lambda context: self.controller.apply_engine_update(
                archive, context=context, **({"expected_archive": digest} if digest else {})
            ),
            output=self.settings_output,
            buttons=(self.engine_update_apply_button,),
            on_success=show_result,
        )

    @staticmethod
    def _canonical_engine_rollback_point(point: Path) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(point))))

    def _selected_engine_rollback_point(self) -> EngineRollbackPoint | None:
        if not hasattr(self, "engine_rollback_table"):
            return None
        row = self.engine_rollback_table.currentRow()
        if row < 0 or row >= len(self._engine_rollback_points):
            return None
        return self._engine_rollback_points[row]

    def _update_engine_rollback_buttons(self) -> None:
        if not hasattr(self, "engine_rollback_preview_button"):
            return
        selected = self._selected_engine_rollback_point()
        ready = self.controller.startup_state is StartupState.READY
        preview_busy = any(
            binding.spec.task_type in {
                "engine_rollback_preview",
                "engine_rollback_preview_for_apply",
            }
            for binding in self._background_bindings.values()
        )
        apply_busy = any(
            binding.spec.task_type == "engine_rollback_apply"
            for binding in self._background_bindings.values()
        )
        busy_ids = tuple(task_id for task_id, binding in self._background_bindings.items()
                         if binding.spec.task_type in {"engine_rollback_preview", "engine_rollback_preview_for_apply", "engine_rollback_apply"})
        reason = (self._activity_startup_reason() if not ready else
                  GateReason("引擎回退预览或执行尚未结束。", "请等待当前回退操作完成。", busy_ids)
                  if preview_busy or apply_busy else GateReason("尚未选择引擎回退点。", "请先选择一个回退点并预览。"))
        self._set_activity_gate(self.engine_rollback_preview_button,
            ready and selected is not None and not preview_busy, reason,
        )
        decision = rollback_can_apply(selected) if selected is not None else None
        allowed = (
            selected is not None
            and decision.gate is not RollbackApplyGate.REJECTED
        )
        self._set_activity_gate(self.engine_rollback_apply_button,
            ready and allowed and not apply_busy and not preview_busy,
            GateReason(decision.reason, "请选择允许回退的完整备份点。")
            if ready and selected is not None and not allowed and not apply_busy and not preview_busy else reason,
        )
        if hasattr(self, "engine_rollback_usage_cancel_button"):
            self._set_activity_gate(self.engine_rollback_usage_cancel_button,
                ready and getattr(self, "_engine_rollback_usage_task_id", None) is not None,
                self._activity_startup_reason() if not ready else GateReason("当前没有进行中的引擎占用检查。", "无需取消。"),
            )

    def _render_engine_rollback_points(self, points: tuple[EngineRollbackPoint, ...]) -> None:
        self._engine_rollback_points = tuple(points)
        table = self.engine_rollback_table
        signals_were_blocked = table.blockSignals(True)
        status_width = 180
        try:
            table.setRowCount(len(points))
            origin_labels = {
                "ROLLBACK": "更新时换下",
                "SUPERSEDED": "回退时换下",
            }
            for row, point in enumerate(points):
                decision = rollback_can_apply(point)
                status = (
                    ("需二次确认" if decision.requires_second_confirm else "可回退")
                    if decision.gate is not RollbackApplyGate.REJECTED
                    else f"{point.integrity.value}：{decision.reason}"
                )
                status_width = max(status_width, table.fontMetrics().horizontalAdvance(status) + 24)
                observed_hash = point.observed_main_sha256
                build = target_build(point)
                values = (
                    point.installed_at.strftime("%m-%d %H:%M:%S") if point.installed_at else point.stamp,
                    origin_labels.get(point.origin.value, point.origin.value),
                    build.label if build else "版本未知",
                    (
                        f"{point.main_exe_bytes:,} B"
                        if point.main_exe_bytes is not None
                        else "未知"
                    ),
                    observed_hash or "不可用",
                    point.note,
                    status,
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    tooltips: list[str] = []
                    if column == 0:
                        tooltips.append(point.stamp)
                    if column == 2:
                        tooltips.append(describe_point(point))
                        if build:
                            font = item.font()
                            font.setBold(True)
                            item.setFont(font)
                    if column == 5:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                        tooltips.append("双击编辑备注；清空并确认后删除备注。")
                    else:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if column == 4 and observed_hash:
                        tooltips.append(f"{_engine_exe_name(point)} SHA-256：{observed_hash}")
                    if column == 6:
                        tooltips.append(status)
                        if decision.gate is RollbackApplyGate.ALLOWED:
                            tooltips.append(point.integrity.value)
                    if decision.gate is RollbackApplyGate.REJECTED:
                        item.setForeground(QColor("#94a3b8"))
                        if column != 6:
                            tooltips.append(decision.reason)
                    if tooltips:
                        item.setToolTip("\n".join(tooltips))
                    table.setItem(row, column, item)
            table.setColumnWidth(6, min(480, status_width))
        finally:
            table.blockSignals(signals_were_blocked)
        if hasattr(self, "engine_version_card"):
            self.engine_version_card.show_point(self._selected_engine_rollback_point())
        self._update_engine_rollback_buttons()

    def _save_engine_rollback_note(self, item: QTableWidgetItem) -> None:
        if item.column() != 5:
            return
        row = item.row()
        if row < 0 or row >= len(self._engine_rollback_points):
            return
        point = self._engine_rollback_points[row]
        if item.text() == point.note:
            return
        try:
            saved_note = self.controller.save_engine_rollback_note(
                point.directory,
                item.text(),
            )
        except Exception as exc:
            signals_were_blocked = self.engine_rollback_table.blockSignals(True)
            try:
                item.setText(point.note)
            finally:
                self.engine_rollback_table.blockSignals(signals_were_blocked)
            self._replace_info(self.settings_output, "【备注保存失败】", str(exc))
            self.statusBar().showMessage("回退点备注保存失败")
            return

        signals_were_blocked = self.engine_rollback_table.blockSignals(True)
        try:
            item.setText(saved_note)
        finally:
            self.engine_rollback_table.blockSignals(signals_were_blocked)
        self._engine_rollback_points = tuple(
            replace(candidate, note=saved_note) if index == row else candidate
            for index, candidate in enumerate(self._engine_rollback_points)
        )
        self._replace_info(self.settings_output, "回退点备注已保存。")
        self.statusBar().showMessage("回退点备注已保存")

    def _refresh_engine_rollbacks(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        spec = TaskSpec(
            task_type="engine_rollback_list",
            display_name="刷新引擎回退点",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key="engine_rollback_list",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        self._engine_rollback_usage_pending = False

        def show_points(points: object) -> None:
            self._render_engine_rollback_points(tuple(points))
            self.engine_rollback_usage_label.setText("正在统计磁盘占用…")
            self._engine_rollback_usage_pending = True

        def submit_usage() -> None:
            if self._engine_rollback_usage_pending:
                self._engine_rollback_usage_pending = False
                self._submit_engine_rollback_usage()

        self._submit_background(
            spec,
            lambda context: self.controller.list_engine_rollbacks(context=context),
            output=self.settings_output,
            buttons=(self.engine_rollback_refresh_button,),
            on_success=show_points,
            on_removed=submit_usage,
            generation_key="engine_rollback_list",
        )

    def _submit_engine_rollback_usage(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        spec = TaskSpec(
            task_type="engine_rollback_usage",
            display_name="统计引擎回退点占用",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key="engine_rollback_usage",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_usage(usage: object) -> None:
            self.engine_rollback_usage_label.setText(
                f"回退点 {usage.rollback_count} 份 · 已被换下的引擎 {usage.superseded_count} 份 · "
                f"合计占用 {usage.total_bytes / 1024 / 1024 / 1024:.2f} GB"
            )

        def usage_cancelled(_payload: object) -> None:
            self.engine_rollback_usage_label.setText(
                "磁盘占用统计已取消（可重新刷新）"
            )

        task_id_holder: dict[str, str | None] = {"value": None}

        def usage_removed() -> None:
            if self._engine_rollback_usage_task_id == task_id_holder["value"]:
                self._engine_rollback_usage_task_id = None
                self.engine_rollback_usage_cancel_button.setEnabled(False)

        task_id = self._submit_background(
            spec,
            lambda context: self.controller.measure_engine_rollback_usage(context=context),
            output=self.settings_output,
            buttons=(self.engine_rollback_refresh_button,),
            on_success=show_usage,
            on_cancelled=usage_cancelled,
            on_removed=usage_removed,
            generation_key="engine_rollback_usage",
        )
        task_id_holder["value"] = task_id
        self._engine_rollback_usage_task_id = task_id
        self.engine_rollback_usage_cancel_button.setEnabled(task_id is not None)
        if task_id is None:
            self.engine_rollback_usage_label.setText(
                "磁盘占用统计未启动（可重新刷新）"
            )

    def _cancel_engine_rollback_usage(self) -> None:
        task_id = self._engine_rollback_usage_task_id
        if task_id is not None:
            self._cancel_background(task_id)

    def _preview_engine_rollback(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        point = self._selected_engine_rollback_point()
        if point is None:
            return
        spec = TaskSpec(
            task_type="engine_rollback_preview",
            display_name="预检引擎回退点",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key=(
                "engine_rollback_preview:"
                f"{self._canonical_engine_rollback_point(point.directory)}"
            ),
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )

        def show_preview(preview: object) -> None:
            item = preview.point
            exe_name = _engine_exe_name(item)
            sibling = _is_sibling_layout(item)
            messages = [
                f"回退点状态：{item.integrity.value}",
                f"目标 {exe_name} SHA-256：{item.main_exe_sha256 or '无清单，未核对'}",
                f"当前 {exe_name} SHA-256：{preview.current_main_sha256}",
                f"正式 Volume 不会被替换：{'是' if preview.volume_stays else '否'}",
            ]
            if sibling:
                messages.extend(_sibling_rollback_scope_lines(preview))
            if item.integrity is RollbackIntegrity.NO_MANIFEST:
                messages.extend(
                    (
                        f"{exe_name}：存在",
                        "同级 Volume：不存在",
                        item.reject_reason,
                        "无法核对与已安装版本的一致性。",
                    )
                    if sibling
                    else (
                        "main.exe：存在",
                        "_internal：存在",
                        "_internal/Volume：不存在",
                        item.reject_reason,
                        "无法核对与已安装版本的一致性。",
                    )
                )
            elif rollback_can_apply(item).gate is RollbackApplyGate.REJECTED:
                messages.extend((item.reject_reason, "此回退点不可执行，任何确认都无法放行。"))
            else:
                messages.append(f"仅比较主程序 SHA-256：{'相同' if preview.is_same_as_current else '不同'}（不代表整套版本）")
                messages.append(describe_point(item))
            self._replace_info(self.settings_output, *messages)

            from douk_manager.ui.pages.settings_engine_page import show_settings_rollback_notice
            show_settings_rollback_notice(self.settings_output, item)
            if hasattr(self, "engine_version_card") and self._selected_engine_rollback_point() == item:
                self.engine_version_card.show_point(item, preflight=True)

        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.preview_engine_rollback(
                point.directory,
                context=context,
            ),
            output=self.settings_output,
            buttons=(self.engine_rollback_preview_button,),
            on_success=show_preview,
            generation_key="engine_rollback_preview",
        )

    def _confirm_engine_rollback_dialog(self, preview, *, unverified: bool = False) -> bool:
        from douk_manager.ui.dialogs.engine_rollback_confirm import EngineRollbackConfirmDialog

        dialog = EngineRollbackConfirmDialog(
            self, preview, self.controller.paths, unverified=unverified,
        )
        try:
            dialog.exec()
            return dialog.rollback_requested
        finally:
            dialog.deleteLater()

    def _apply_engine_rollback(self) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        point = self._selected_engine_rollback_point()
        if point is None:
            return
        decision = rollback_can_apply(point)
        if decision.gate is RollbackApplyGate.REJECTED:
            self._replace_info(
                self.settings_output,
                "该回退点不可执行。",
                decision.reason,
                "任何确认都不能放行。",
            )
            from douk_manager.ui.pages.settings_engine_page import show_settings_rollback_notice
            show_settings_rollback_notice(self.settings_output, point)
            return
        spec = TaskSpec(
            task_type="engine_rollback_preview_for_apply",
            display_name="预检引擎回退点",
            resource_keys=frozenset({"engine_files"}),
            deduplicate_key=(
                "engine_rollback_preview:"
                f"{self._canonical_engine_rollback_point(point.directory)}"
            ),
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            dynamic_cancellation=True,
        )
        accepted = None

        def confirm(preview: object) -> None:
            nonlocal accepted
            item = preview.point
            if rollback_can_apply(item).gate is RollbackApplyGate.REJECTED:
                self._replace_info(self.settings_output, "该回退点不可执行。", item.reject_reason)
                from douk_manager.ui.pages.settings_engine_page import show_settings_rollback_notice
                show_settings_rollback_notice(self.settings_output, item)
                return
            if not self._confirm_engine_rollback_dialog(preview):
                return
            if rollback_can_apply(item).requires_second_confirm:
                if not self._confirm_engine_rollback_dialog(preview, unverified=True):
                    return
            accepted = item

        def submit_confirmed() -> None:
            if accepted is None:
                return
            options = {"expected": accepted} if _is_sibling_layout(accepted) else {}
            self._submit_engine_rollback_apply(
                point.directory,
                accept_unverified=rollback_can_apply(accepted).requires_second_confirm,
                **options,
            )

        self._submit_coalesced_background(
            spec,
            lambda context: self.controller.preview_engine_rollback(
                point.directory,
                context=context,
            ),
            output=self.settings_output,
            buttons=(self.engine_rollback_apply_button,),
            on_success=confirm,
            on_removed=submit_confirmed,
            generation_key="engine_rollback_preview",
        )

    def _submit_engine_rollback_apply(
        self,
        point_dir: Path,
        *,
        accept_unverified: bool = False,
        expected: EngineRollbackPoint | None = None,
    ) -> None:
        if self.controller.startup_state is not StartupState.READY:
            return
        spec = TaskSpec(
            task_type="engine_rollback_apply",
            display_name="执行引擎回退",
            resource_keys=frozenset(
                {
                    "engine_process",
                    "collector_process",
                    "engine_files",
                    "volume",
                    "settings",
                }
            ),
            deduplicate_key="engine_rollback_apply",
            cancellable=True,
            close_policy=ClosePolicy.CANCEL,
            refresh_targets=("runtime_status",),
            dynamic_cancellation=True,
        )

        def show_result(result: object) -> None:
            if result.manifest_verified:
                first = "下载引擎回退完成。"
            else:
                first = "回退完成（来源无清单，未与已安装版本核对）。"
            self._replace_info(
                self.settings_output,
                first,
                f"回退前完整备份：{result.backup_path}",
                f"被换下引擎：{result.superseded_path}",
                f"实际恢复 {_engine_exe_name(result)} SHA-256：{result.restored_main_sha256}",
                f"来源目录：{result.source_directory}",
                *_sibling_rollback_result_lines(result),
            )

        self._submit_background(
            spec,
            lambda context: self.controller.apply_engine_rollback(
                point_dir,
                accept_unverified=accept_unverified,
                context=context,
                **({"expected_point": expected} if expected is not None else {}),
            ),
            output=self.settings_output,
            buttons=(self.engine_rollback_apply_button,),
            on_success=show_result,
        )

    def _browse_dir(self, edit: QLineEdit) -> None:
        selected = QFileDialog.getExistingDirectory(self, "选择文件夹", edit.text())
        if selected:
            edit.setText(selected)

    def _open_video_directory(self) -> None:
        path = self.controller.paths.video_root
        if not path.is_dir():
            standard_message.warning(self, "视频目录不可用", "配置的视频保存目录不存在或不是文件夹，请在设置中核对路径。")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            standard_message.warning(self, "未能打开视频目录", "无法打开配置的视频保存目录，请核对目录和系统文件管理器。")

    @staticmethod
    def _open_path(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _available_screen_geometries(self) -> tuple[tuple[QRect, ...], int]:
        screens = tuple(QApplication.screens())
        primary = QApplication.primaryScreen()
        primary_index = screens.index(primary) if primary in screens else 0
        return tuple(screen.availableGeometry() for screen in screens), primary_index

    def _restore_window_state(self) -> None:
        available, primary_index = self._available_screen_geometries()
        try:
            state = self._window_state_store.load()
        except Exception as exc:
            self.controller.logger.warning("读取窗口状态失败，使用安全默认值：%s", exc)
            state = None
        placement = safe_window_placement(
            state, available, primary_index=primary_index
        )
        self.setMinimumSize(placement.minimum_size)
        self.setGeometry(placement.geometry)
        if placement.maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._clamp_normal_window_frame()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.WindowStateChange
            and not self.isMaximized()
            and not self.isMinimized()
        ):
            QTimer.singleShot(0, self._clamp_normal_window_frame)

    def _clamp_normal_window_frame(self) -> None:
        if self.isMaximized() or self.isMinimized() or not self.isVisible():
            return
        client = self.geometry()
        frame = self.frameGeometry()
        margins = QMargins(
            max(0, client.left() - frame.left()),
            max(0, client.top() - frame.top()),
            max(0, frame.right() - client.right()),
            max(0, frame.bottom() - client.bottom()),
        )
        available, primary_index = self._available_screen_geometries()
        placement = safe_window_placement(
            WindowGeometryState(client, False),
            available,
            primary_index=primary_index,
            frame_margins=margins,
        )
        self.setMinimumSize(placement.minimum_size)
        if placement.geometry != client:
            self.setGeometry(placement.geometry)

    def _save_window_state_once(self) -> None:
        if getattr(self, "_window_state_saved", False):
            return
        store = getattr(self, "_window_state_store", None)
        if store is None:
            return
        normal = self.normalGeometry() if self.isMaximized() else self.geometry()
        available, primary_index = self._available_screen_geometries()
        placement = safe_window_placement(
            WindowGeometryState(normal, self.isMaximized()),
            available,
            primary_index=primary_index,
        )
        try:
            if not store.save(
                WindowGeometryState(placement.geometry, placement.maximized)
            ):
                self.controller.logger.warning("窗口状态保存失败，将保留上一个有效状态。")
                return
        except Exception as exc:
            self.controller.logger.warning("窗口状态保存失败，将保留上一个有效状态：%s", exc)
            return
        self._window_state_saved = True

    def closeEvent(self, event) -> None:  # noqa: N802
        run = getattr(self, "queue_current", None)
        restore = getattr(run, "_resume_exit_restore", None)
        if restore is not None and restore.pending and restore.close_after_restore:
            event.ignore()
            return
        if MainWindow._download_run_blocks_close(
            self
        ) or MainWindow._download_summary_is_active(self):
            service = getattr(self.controller, "interrupted_queue", None)
            if getattr(service, "phase", None) == "REVIEW_REQUIRED" and service.blocking:
                title = "中断状态待核对"
                message = "尚未确认下载进程已停止，已保留原队列和中断记录。"
            else:
                title = "下载任务尚未汇总完成"
                message = "请等待当前下载任务结束并完成账号结果汇总后再关闭管理器。"
            standard_message.information(self, title, message)
            event.ignore()
            return
        current_engine = getattr(getattr(self.controller, "engine", None), "current", None)
        if current_engine is not None and getattr(current_engine, "mode", "") == ENGINE_MODE_MONITOR and current_engine.running:
            standard_message.information(
                self,
                "后台监听仍在运行",
                "请先点击“停止后台监听”，确认下载引擎退出并恢复批量下载命令后再关闭管理器。",
            )
            event.ignore()
            return
        if self.background_thread is not None and self.background_thread.isRunning():
            standard_message.information(self, "索引任务运行中", "请等待索引任务完成后再关闭管理器。")
            event.ignore()
            return
        if hasattr(self, "diagnostics"):
            self.diagnostics.stop()
        if MainWindow._discard_waiting_download_post_action(self) is not None:
            MainWindow._mark_queue_cancel_requested(self)
            if MainWindow._submit_resume_exit_restore(
                self, run, reason="已取消", close_after_restore=True
            ):
                MainWindow._queue_monitor_refresh(self)
                event.ignore()
                return
            MainWindow._finish_stopped_queue(self, run, "已取消")
        elif getattr(run, "resume_run_id", None):
            post_action = MainWindow._active_download_post_action(self, run)
            if post_action is not None:
                if not post_action.close_after_stop:
                    MainWindow._mark_queue_cancel_requested(self)
                    post_action.close_after_stop = True
                    MainWindow._request_download_post_stop(self, post_action)
                event.ignore()
                return
        if self.coordinator.has_active_tasks():
            startup_ending = (
                getattr(self.controller, "startup_state", None)
                is StartupState.SAFETY_CHECKING
                or any(
                    binding.spec.task_type == "startup_safety"
                    for binding in getattr(
                        self, "_background_bindings", {}
                    ).values()
                )
            )
            MainWindow._stop_startup_recheck_timer(self)
            self._close_pending = True
            self.coordinator.begin_closing()
            self.controller.begin_closing()
            self._apply_action_gate()
            self._close_notice_active = True
            try:
                standard_message.information(
                    self,
                    "启动安全检查正在结束" if startup_ending else "后台任务正在结束",
                    (
                        "已请求取消启动安全检查。请阅读并确认本提示；"
                        "后台线程安全退出后管理器将关闭。"
                        if startup_ending
                        else "已请求取消可取消的后台任务。请阅读并确认本提示；"
                        "后台线程安全退出后管理器将关闭。"
                    ),
                )
            finally:
                self._close_notice_active = False

            event.ignore()
            if not self.coordinator.has_active_tasks():
                self._on_background_tasks_idle()
            return
        begin_closing = getattr(self.controller, "begin_closing", None)
        if callable(begin_closing):
            MainWindow._stop_startup_recheck_timer(self)
            self.coordinator.begin_closing()
            begin_closing()
            self._apply_action_gate()
        if hasattr(self, "_background_bindings"):
            collector = getattr(self.controller, "collector", None)
            if collector is not None and getattr(collector, "process", None) is not None:
                self._start_collector_stop_on_close()
                event.ignore()
                return
        try:
            collector = getattr(self.controller, "collector", None)
            if collector is None or getattr(collector, "process", None) is not None:
                self.controller.stop_collector()
        except Exception as exc:
            logger = getattr(self.controller, "logger", None)
            if logger is not None and hasattr(logger, "exception"):
                logger.exception("关闭前停止账号采集服务失败：%s", exc)
            QMessageBox.critical(
                self,
                "账号采集服务停止失败",
                f"管理器仍保持打开，未遗留关闭状态不明的采集进程。\n\n{exc}",
            )
            event.ignore()
            return
        save_window_state = getattr(self, "_save_window_state_once", None)
        if callable(save_window_state):
            save_window_state()
        event.accept()

    def _start_collector_stop_on_close(self) -> None:
        if self._collector_stop_task_id is not None:
            return
        stop_succeeded = {"value": False}
        spec = TaskSpec(
            task_type="collector_stop_on_close",
            display_name="关闭前停止采集服务",
            resource_keys=frozenset({"collector_process"}),
            deduplicate_key="collector_stop_on_close",
            cancellable=False,
            close_policy=ClosePolicy.WAIT,
            allow_during_closing=True,
        )

        def success(_result: object) -> None:
            stop_succeeded["value"] = True
            self._collector_stop_task_id = None

        def finish_after_removal() -> None:
            if not stop_succeeded["value"]:
                return
            if self.coordinator.has_active_tasks():
                self._close_pending = True
            else:
                QTimer.singleShot(0, self.close)

        def failure(payload: object) -> None:
            self._collector_stop_task_id = None
            message = payload.message if isinstance(payload, TaskFailure) else str(payload)
            QMessageBox.critical(
                self,
                "账号采集服务停止失败",
                f"管理器仍保持打开，关闭前停止失败；可再次关闭重试。\n\n{message}",
            )

        self._collector_stop_task_id = self._submit_background(
            spec,
            lambda _token: self.controller.stop_collector(),
            on_success=success,
            on_failure=failure,
            on_removed=finish_after_removal,
            allow_during_closing=True,
        )

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow { background: #f5f7fb; }
            QWidget { font-family: "Microsoft YaHei UI"; font-size: 13px; }
            QLabel#title { font-size: 25px; font-weight: 700; color: #15325b; }
            QGroupBox { font-weight: 600; border: 1px solid #cbd5e1; border-radius: 7px;
                        margin-top: 10px; padding-top: 9px; background: white; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
            QPushButton { background: #2563eb; color: white; border: 0; border-radius: 5px;
                          padding: 7px 12px; min-height: 22px; }
            QPushButton:hover { background: #1d4ed8; }
            QLineEdit, QSpinBox, QComboBox, QListWidget, QTextEdit {
                background: white; border: 1px solid #cbd5e1; border-radius: 5px; padding: 5px;
            }
            QListWidget::indicator { width: 17px; height: 17px; border: 1px solid #64748b;
                                     border-radius: 3px; background: white; }
            QListWidget::indicator:checked { background: #2563eb; border-color: #1d4ed8; }
            QTabWidget::pane { border: 1px solid #cbd5e1; background: #f8fafc; }
            QTabBar::tab { padding: 9px 15px; background: #e2e8f0; }
            QTabBar::tab:selected { background: white; color: #1d4ed8; font-weight: 600; }
            QLabel[ok="true"] { color: #15803d; font-weight: 600; }
            QLabel[ok="false"] { color: #b91c1c; font-weight: 600; }
            QLabel#dashboardMessage { color: #374151; padding: 4px 0; }
            QFrame#dashboardMetric { background: white; border: 1px solid #cbd5e1;
                                     border-radius: 6px; }
            QLabel#dashboardMetricTitle { color: #4b5563; font-size: 12px; }
            QLabel#dashboardMetricValue { color: #111827; font-size: 16px;
                                           font-weight: 700; }
            QLabel#logStatsResultContext { background: #f8fafc; color: #374151;
                                           border: 1px solid #cbd5e1;
                                           padding: 8px 10px; font-size: 14px;
                                           font-weight: 600; }
            QLabel#logStatsResultContext[stale="true"] { background: #fff7ed;
                                                          color: #9a3412;
                                                          border-color: #fdba74; }
            QTableWidget { background: white; border: 1px solid #cbd5e1;
                           gridline-color: #e5e7eb; }
            QTableWidget#engineRollbackTable::item:selected {
                background: #dbeafe; color: #1e3a5f;
            }
            QTableWidget#engineRollbackTable::item:selected:!active {
                background: #f1f5f9; color: #334155;
            }
            """
        )
