from __future__ import annotations

import logging
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from douk_manager.config import AppConfig, ManagedPaths, application_root, update_config
from douk_manager.core.backup import BackupService
from douk_manager.core.collector_service import FormalCollectorService
from douk_manager.core.account_audit import (
    AccountAuditReport,
    AccountAuditService,
    AuditApplyResult,
    AuditDecision,
)
from douk_manager.core.download_summary import DownloadSummary
from douk_manager.core.engine import (
    BATCH_RUN_COMMAND,
    ENGINE_MODE_MONITOR,
    MONITOR_RUN_COMMAND,
    EngineRun,
    EngineService,
    ProcessProbeState,
)
from douk_manager.core.engine_update import (
    EngineOwnershipRegistration,
    EnginePackagePreview,
    EngineRollbackPoint,
    EngineRollbackPreview,
    EngineRollbackResult,
    EngineRollbackUsage,
    EngineUpdateResult,
    EngineUpdateService,
)
from douk_manager.core.json_store import read_json
from douk_manager.core.interrupted_queue import QueueTemplate, InterruptedQueueError
from douk_manager.core.interrupted_snapshot_store import InterruptedSnapshotStore
from douk_manager.core.resume_activation import ResumeActivation
from douk_manager.core.queue_interruption_service import QueueInterruptionService
from douk_manager.core.locks import LockBusyError, critical_section
from douk_manager.core.selector import compact_numbers
from douk_manager.core.settings_tasks import (
    ActivatedTask,
    EarliestRule,
    GeneratedTask,
    MasterEarliestPreview,
    MasterEarliestResult,
    SettingsTaskService,
)
from douk_manager.core.task_naming import quick_task_name
from douk_manager.core.task_order import TaskOrderService
from douk_manager.core.profile_url import (
    FormalAccountRef,
    ProfileUrlResolution,
    ProfileUrlResolver,
    ProfileUrlError,
    strict_admit_url,
)
from douk_manager.core.result_history import RecentPrivateMatch, ResultHistoryService
from douk_manager.core.watchlist import WatchlistService, WatchlistSnapshot
from douk_manager.core.watchlist_session import ManagerInstanceLease
from douk_manager.core.watchlist_promotion import (
    PromotionPreview,
    PromotionResult,
    WatchlistPromotionService,
)
from douk_manager.core.result_dashboard import (
    DashboardFileFingerprint,
    ResultDashboardService,
)
from douk_manager.integrations.collector import CollectorService, MigrationResult
from douk_manager.integrations.indexer import IndexResult, IndexService
from douk_manager.integrations.screenshots import (
    ScreenshotArchiveIncomplete,
    ScreenshotPreview,
    ScreenshotResult,
    ScreenshotService,
    archive_counts,
)
from douk_manager.operation import OperationProgress
from douk_manager.logging_setup import setup_logging
from douk_manager.startup import (
    StartupSafetyResult,
    StartupState,
    WatchlistActivationContext,
)

if TYPE_CHECKING:
    from douk_manager.operation import OperationContext


class ControllerError(RuntimeError):
    pass


class ScreenshotArchiveNeedsReview(ControllerError):
    """The archive ran, but its result cannot be accepted as complete."""


class ManagerController:
    _DEGRADED_PATH_FIELDS = frozenset(
        {"engine_exe", "video_root", "index_root", "old_screenshot_dir"}
    )

    def __init__(self) -> None:
        self.root = application_root()
        default_paths = ManagedPaths.from_config(AppConfig(), self.root)
        self.watchlist_activation_context = WatchlistActivationContext.capture(
            default_paths
        )
        default_paths.ensure_manager_directories()
        self.config = AppConfig.load(default_paths.config_file)
        self.paths = ManagedPaths.from_config(self.config, self.root)
        self.paths.ensure_manager_directories()
        self.logger, self.log_path = setup_logging(self.paths.manager_logs)
        self.startup_backup: Path | None = None
        self.instance_lease = ManagerInstanceLease(self.paths.instance_lock_file)
        self.instance_session_error = ""
        try:
            self.instance_lease.acquire()
        except LockBusyError as exc:
            self.instance_session_error = (
                "当前管理器运行目录已被另一个管理器会话占用。"
            )
            self.logger.warning("管理器实例锁获取失败：%s", exc)
        self.read_only_reason = self.instance_session_error
        self.startup_state = (
            StartupState.DEGRADED_READ_ONLY
            if self.instance_session_error
            else StartupState.BOOTSTRAPPING
        )
        self.startup_generation = 0
        self._startup_result: StartupSafetyResult | None = None
        self._last_collector_running = False
        self._last_engine_running = False
        self._download_lifecycle_active = False
        self._build_services()

    def _build_services(self) -> None:
        self.backup = BackupService(self.paths)
        self.tasks = SettingsTaskService(self.paths, self.backup)
        self.task_order = TaskOrderService(self.paths)
        self.results = ResultHistoryService(self.paths.download_task_logs)
        self.profile_url_resolver = ProfileUrlResolver(
            self.paths.master_settings,
            lock_path=self.paths.lock_file,
        )
        self.account_audit = AccountAuditService(
            self.results,
            paths=self.paths,
            backup=self.backup,
        )
        self.result_dashboard = ResultDashboardService(self.paths.download_task_logs)
        self.engine = EngineService(self.paths, self.config, self.backup)
        store = InterruptedSnapshotStore(self.paths.data / "InterruptedSnapshots")
        self.interrupted_queue = QueueInterruptionService(store, ResumeActivation(store, self.paths.active_settings))
        self.engine_updates = EngineUpdateService(
            self.paths,
            self.backup,
            process_guard=lambda: self._require_engine_change_processes_idle("回退"),
        )
        self.collector = CollectorService(
            self.config,
            self.paths,
            instance_lease=getattr(self, "instance_lease", None),
        )
        self.watchlist = WatchlistService(self.paths)
        self.formal_collector = FormalCollectorService(self.paths)
        self.watchlist_promotion = WatchlistPromotionService(
            self.paths,
            watchlist=self.watchlist,
            formal=self.formal_collector,
        )
        self.screenshots = ScreenshotService()
        self.indexer = IndexService()

    def _current_startup_state(self) -> StartupState:
        # Older tests construct partial controllers with __new__. Real instances
        # always receive BOOTSTRAPPING in __init__ and cannot use this fallback.
        return getattr(self, "startup_state", StartupState.READY)

    def begin_startup_check(self, generation: int) -> bool:
        if getattr(self, "instance_session_error", ""):
            self.startup_state = StartupState.DEGRADED_READ_ONLY
            self.read_only_reason = self.instance_session_error
            return False
        if self._current_startup_state() in (
            StartupState.SAFETY_CHECKING,
            StartupState.CLOSING,
        ):
            return False
        current_generation = getattr(self, "startup_generation", 0)
        if generation <= current_generation:
            return False
        self.startup_generation = generation
        self.startup_state = StartupState.SAFETY_CHECKING
        self.startup_backup = None
        return True

    def _manager_session_is_valid(self) -> bool:
        lease = getattr(self, "instance_lease", None)
        if lease is None:
            return True
        return lease.active and lease.manager_is_still_owner()

    def apply_startup_result(self, result: StartupSafetyResult) -> bool:
        if self._current_startup_state() is StartupState.CLOSING:
            return False
        if self._current_startup_state() is not StartupState.SAFETY_CHECKING:
            return False
        if result.generation != getattr(self, "startup_generation", 0):
            return False

        self._startup_result = result
        self.startup_backup = result.startup_backup
        if result.watchlist_installation_id:
            self.config.watchlist_installation_id = result.watchlist_installation_id
        probe = result.process_probe
        if probe is not None:
            self._last_engine_running = probe.state.name != "SAFE"
        if (
            result.success
            and result.state is StartupState.READY
            and self._manager_session_is_valid()
        ):
            self.startup_state = StartupState.READY
            self.read_only_reason = ""
        else:
            self.startup_state = StartupState.DEGRADED_READ_ONLY
            self.read_only_reason = result.summary or result.details
            if result.success and not self._manager_session_is_valid():
                self.read_only_reason = "当前管理器会话已失效，已保持只读保护。"
        return True

    def begin_closing(self) -> bool:
        if self._current_startup_state() is StartupState.CLOSING:
            if getattr(getattr(self, "collector", None), "process", None) is None:
                self._release_instance_session()
            return False
        self.startup_state = StartupState.CLOSING
        if getattr(getattr(self, "collector", None), "process", None) is None:
            self._release_instance_session()
        return True

    def _release_instance_session(self) -> None:
        lease = getattr(self, "instance_lease", None)
        if lease is not None:
            lease.release()

    def startup_error_text(self) -> str:
        result = getattr(self, "_startup_result", None)
        if result is not None and not result.success:
            return "\n".join(part for part in (result.summary, result.details) if part)
        return self.read_only_reason

    def require_operational_ready(self, operation: str) -> None:
        state = self._current_startup_state()
        if state is StartupState.READY:
            return
        if state is StartupState.DEGRADED_READ_ONLY:
            reason = self.startup_error_text() or "启动安全检查未通过。"
        elif state is StartupState.CLOSING:
            reason = "应用正在关闭。"
        else:
            reason = "启动安全检查尚未完成。"
        raise ControllerError(f"{operation}不可用：{reason}")

    def _require_operational_ready_with_context(
        self,
        operation: str,
        *,
        context: OperationContext | None = None,
    ) -> None:
        if context is not None:
            context.raise_if_cancelled()
        try:
            self.require_operational_ready(operation)
        except ControllerError:
            if context is not None:
                context.raise_if_cancelled()
            raise
        if context is not None:
            context.raise_if_cancelled()

    def _require_runtime_diagnostic(
        self,
        *,
        context: OperationContext | None = None,
    ) -> None:
        if context is not None:
            context.raise_if_cancelled()
        state = self._current_startup_state()
        if state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY):
            if context is not None:
                context.raise_if_cancelled()
            raise ControllerError(f"刷新运行状态不可用：当前状态为 {state.value}。")
        if context is not None:
            context.raise_if_cancelled()

    def require_managed_runtime_control(self, operation: str, *, managed: bool) -> None:
        state = self._current_startup_state()
        if state not in (StartupState.READY, StartupState.CLOSING):
            raise ControllerError(f"{operation}不可用：当前状态为 {state.value}。")
        if not managed:
            raise ControllerError(f"{operation}不可用：没有管理器持有的运行任务。")

    def health(
        self,
        *,
        check_processes: bool = False,
        context: OperationContext | None = None,
    ) -> dict[str, Any]:
        if context is not None:
            context.raise_if_cancelled()
        result: dict[str, Any] = self.paths.health()
        if context is not None:
            context.raise_if_cancelled()
        if check_processes:
            self._last_collector_running = self.collector.health()
        else:
            if self.collector.process is not None:
                self._last_collector_running = self.collector.running
        if context is not None:
            context.raise_if_cancelled()
        if check_processes:
            self._last_engine_running = self.engine.external_running()
        else:
            if self.engine.current is not None:
                self._last_engine_running = self.engine.current.running
        if context is not None:
            context.raise_if_cancelled()
        result["collector_running"] = self._last_collector_running
        result["engine_running"] = self._last_engine_running
        current = self.engine.current
        if current is not None and current.running:
            result["engine_mode"] = current.mode
        elif result["engine_running"] and self.paths.active_settings.is_file():
            try:
                command = read_json(self.paths.active_settings).get("run_command")
            except Exception:
                command = None
            result["engine_mode"] = (
                ENGINE_MODE_MONITOR if command == MONITOR_RUN_COMMAND else "batch"
            )
        else:
            result["engine_mode"] = ""
        if context is not None:
            context.raise_if_cancelled()
        result["monitor_running"] = result["engine_mode"] == ENGINE_MODE_MONITOR
        result["startup_backup"] = str(self.startup_backup or "")
        result["read_only_reason"] = self.read_only_reason
        if self.paths.master_settings.is_file():
            try:
                master = read_json(self.paths.master_settings)
                accounts = master.get("accounts_urls", [])
                result["master_positions"] = len(accounts) if isinstance(accounts, list) else 0
                result["master_valid_urls"] = (
                    sum(
                        1
                        for item in accounts
                        if isinstance(item, dict) and str(item.get("url", "")).strip()
                    )
                    if isinstance(accounts, list)
                    else 0
                )
            except Exception as exc:
                result["master_error"] = str(exc)
        if context is not None:
            context.raise_if_cancelled()
        return result

    def runtime_status_snapshot(
        self,
        *,
        context: OperationContext | None = None,
    ) -> dict[str, Any]:
        self._require_runtime_diagnostic(context=context)
        return self.health(check_processes=True, context=context)

    def try_startup_backup(self) -> str:
        required = self.paths.health()
        if not all(
            required.get(key, False)
            for key in (
                "engine_exe",
                "volume",
                "master_settings",
                "active_settings",
                "database",
            )
        ):
            self.read_only_reason = "下载引擎或唯一正式 Volume 尚未完整识别。"
            return self.read_only_reason
        self._last_engine_running = self.engine.external_running()
        if self._last_engine_running:
            self.read_only_reason = "检测到下载引擎正在运行，未执行启动前备份。"
            return self.read_only_reason
        try:
            with critical_section(self.paths.lock_file, timeout=5.0):
                service = getattr(self, "interrupted_queue", None)
                if service is not None:
                    service.activation.recover_locked(engine_safe=not self.engine.external_running())
                if self._observation_files_are_configured():
                    watchlist = WatchlistService(self.paths)
                    watchlist.block_writes(locked=True)
                    self.startup_backup = self.backup.create_startup_snapshot(
                        "Startup",
                        {"operation": "application_start"},
                        keep_latest=BackupService.STARTUP_KEEP_LATEST,
                    )
                    watchlist.mark_ready(locked=True)
                else:
                    self.startup_backup = self.backup.create_critical_snapshot(
                        "Startup",
                        {"operation": "application_start"},
                        keep_latest=3,
                    )
            if self.engine.recover_batch_command_if_idle():
                self.logger.warning(
                    "检测到上次后台监听遗留 run_command=%s，已恢复为 %s。",
                    MONITOR_RUN_COMMAND,
                    BATCH_RUN_COMMAND,
                )
            self.read_only_reason = ""
            self.logger.info("启动前关键文件备份完成：%s", self.startup_backup)
            return f"启动前关键文件备份完成：{self.startup_backup}"
        except Exception as exc:
            self.read_only_reason = f"启动前备份失败：{exc}"
            self.logger.exception("启动前备份失败")
            return self.read_only_reason

    def _observation_files_are_configured(self) -> bool:
        return any(
            path.exists()
            for path in (
                getattr(self.paths, "watchlist", None),
                getattr(self.paths, "watchlist_w_watermark", None),
                getattr(self.paths, "watchlist_control", None),
            )
            if path is not None
        )

    def require_download_lifecycle_idle(self) -> None:
        launch = getattr(self, "_download_preparing", None)
        if launch is not None and not launch.owns_current_context():
            raise ControllerError("下载正在准备，禁止修改配置或重新备份。")
        if getattr(self, "_download_lifecycle_active", False):
            raise ControllerError("下载账号结果汇总或后续动作尚未完成，禁止修改配置或重新备份。")

    def require_safe_write(self) -> None:
        self.require_operational_ready("写入正式数据")
        service = getattr(self, "interrupted_queue", None)
        if service is not None and service.activation.pending():
            raise ControllerError("ACTIVATION_UNRESOLVED")
        self.require_download_lifecycle_idle()
        if self.engine.external_running():
            raise ControllerError("下载引擎正在运行，禁止修改配置或重新备份。")
        if self.startup_backup is None:
            message = self.try_startup_backup()
            if self.startup_backup is None:
                raise ControllerError(message)
        if self.read_only_reason:
            raise ControllerError(self.read_only_reason)

    def require_collector_start(self) -> None:
        self.require_operational_ready("启动账号采集服务")
        if getattr(self, "_download_lifecycle_active", False):
            return
        if self.engine.external_running():
            return
        self.require_safe_write()

    def watchlist_snapshot(
        self,
        *,
        context: OperationContext | None = None,
    ) -> WatchlistSnapshot:
        self._require_operational_ready_with_context("刷新观察名单", context=context)
        snapshot = self.watchlist.snapshot()
        if context is not None:
            context.raise_if_cancelled()
        return snapshot

    def watchlist_profile_url(
        self,
        w_id: int,
        *,
        context: OperationContext | None = None,
    ) -> str:
        """Return one W homepage only after the strict open-entry check."""

        self._require_operational_ready_with_context("读取观察账号主页地址", context=context)
        record = next(
            (item for item in self.watchlist.snapshot().records if item["w_id"] == w_id),
            None,
        )
        if record is None:
            raise ControllerError("观察记录不存在。")
        try:
            normalized = strict_admit_url(record["url"])
        except (ProfileUrlError, TypeError) as exc:
            raise ControllerError("观察记录主页 URL 无法通过打开安全校验。") from exc
        if normalized != record["url"]:
            raise ControllerError("观察记录主页 URL 未规范化，已拒绝打开。")
        if context is not None:
            context.raise_if_cancelled()
        return normalized

    def preview_watchlist_promotion(
        self,
        w_id: int,
        *,
        expected_revision: int | None = None,
        context: OperationContext | None = None,
    ) -> PromotionPreview:
        self._require_operational_ready_with_context("预览观察账号转正", context=context)
        result = self.watchlist_promotion.preview(
            w_id,
            expected_revision=expected_revision,
        )
        if context is not None:
            context.raise_if_cancelled()
        return result

    def promote_watchlist(
        self,
        w_id: int,
        *,
        expected_revision: int,
        context: OperationContext | None = None,
    ) -> PromotionResult:
        self._require_operational_ready_with_context("确认观察账号转正", context=context)
        self.require_safe_write()
        return self.watchlist_promotion.promote(
            w_id,
            expected_revision=expected_revision,
            context=context,
        )

    def retry_watchlist_promotion(
        self,
        w_id: int,
        *,
        expected_revision: int,
        attempt_id: str,
        context: OperationContext | None = None,
    ) -> PromotionResult:
        self._require_operational_ready_with_context("明确重试观察账号转正", context=context)
        self.require_safe_write()
        return self.watchlist_promotion.retry(
            w_id,
            expected_revision=expected_revision,
            attempt_id=attempt_id,
            context=context,
        )

    def review_watchlist(
        self,
        w_id: int,
        *,
        expected_revision: int,
        reasons: list[str],
        note: str,
        next_review_at: str,
        action: str = "review",
        display_name: str | None = None,
        context: OperationContext | None = None,
    ) -> WatchlistSnapshot:
        self._require_operational_ready_with_context("保存观察复查", context=context)
        self.require_safe_write()
        result = self.watchlist.record_review(
            w_id,
            expected_revision=expected_revision,
            reasons=reasons,
            note=note,
            next_review_at=next_review_at,
            action=action,
            display_name=display_name,
        )
        if context is not None:
            context.raise_if_cancelled()
        return result

    def archive_watchlist(
        self,
        w_id: int,
        *,
        expected_revision: int,
        archive_note: str | None = None,
        context: OperationContext | None = None,
    ) -> WatchlistSnapshot:
        self._require_operational_ready_with_context("归档观察账号", context=context)
        self.require_safe_write()
        return self.watchlist.archive(w_id, expected_revision=expected_revision, archive_note=archive_note)

    def restore_watchlist(
        self,
        w_id: int,
        *,
        expected_revision: int,
        next_review_at: str,
        context: OperationContext | None = None,
    ) -> WatchlistSnapshot:
        self._require_operational_ready_with_context("恢复观察账号", context=context)
        self.require_safe_write()
        return self.watchlist.restore(
            w_id,
            expected_revision=expected_revision,
            next_review_at=next_review_at,
        )

    def delete_archived_watchlist(
        self,
        w_id: int,
        *,
        expected_revision: int,
        request_id: str | None = None,
        context: OperationContext | None = None,
    ) -> WatchlistSnapshot:
        self._require_operational_ready_with_context("永久删除观察账号", context=context)
        self.require_safe_write()
        return self.watchlist.delete_archived(
            w_id,
            request_id=request_id or str(uuid.uuid4()),
            expected_revision=expected_revision,
        )

    def reconfigure(self, values: dict[str, Any]) -> str:
        has_startup_state = hasattr(self, "startup_state")
        state = self._current_startup_state()
        if has_startup_state and state not in (
            StartupState.READY,
            StartupState.DEGRADED_READ_ONLY,
        ):
            raise ControllerError("正式路径只可在就绪或只读修复状态下修改。")
        if state is StartupState.DEGRADED_READ_ONLY:
            invalid_fields = set(values) - self._DEGRADED_PATH_FIELDS
            if invalid_fields:
                names = "、".join(sorted(invalid_fields))
                raise ControllerError(f"只读修复状态只能修改正式路径：{names}")
        self.require_download_lifecycle_idle()
        current_engine = self.engine.current
        if (
            state is StartupState.DEGRADED_READ_ONLY
            and current_engine is not None
            and current_engine.running
        ):
            raise ControllerError("下载引擎仍由管理器持有，请先在就绪状态停止后再修复路径。")
        if state is not StartupState.DEGRADED_READ_ONLY and self.engine.external_running():
            raise ControllerError("下载引擎正在运行，禁止切换正式路径或重建服务。")
        if self.collector.running:
            if state is StartupState.DEGRADED_READ_ONLY:
                raise ControllerError("账号采集服务仍由管理器持有，请先在就绪状态停止后再修复路径。")
            self.collector.stop()
        self._last_collector_running = False
        self._last_engine_running = False
        self.config = update_config(self.config, values)
        new_paths = ManagedPaths.from_config(self.config, self.root)
        new_paths.ensure_manager_directories()
        self.config.save(new_paths.config_file)
        self.paths = new_paths
        self.startup_backup = None
        self._build_services()
        logged_config = asdict(self.config)
        logged_config["watchlist_installation_id"] = bool(
            self.config.watchlist_installation_id
        )
        self.logger.info("路径和任务设置已保存：%s", logged_config)
        if has_startup_state:
            if state is StartupState.READY:
                self.startup_state = StartupState.DEGRADED_READ_ONLY
                self.read_only_reason = "正式路径已更改，等待重新执行启动安全检查。"
            return ""
        self.read_only_reason = ""
        return self.try_startup_backup()

    def update_post_options(self, values: dict[str, Any]) -> bool:
        """保存本次队列选项，不重建路径，也不制造一次多余的启动备份。"""
        self.require_operational_ready("保存队列后续动作")
        self.require_download_lifecycle_idle()
        screenshot_mode = values.get(
            "screenshot_post_mode", self.config.screenshot_post_mode
        )
        index_mode = values.get("index_post_mode", self.config.index_post_mode)
        valid_modes = {"none", "batch", "queue"}
        if screenshot_mode not in valid_modes or index_mode not in valid_modes:
            raise ControllerError("后续动作模式无效。")
        allowed_values = {
            key: value
            for key, value in values.items()
            if key
            in {"screenshot_post_mode", "index_post_mode", "cleanup_after_index"}
        }
        self.config = update_config(self.config, allowed_values)
        self.config.save(self.paths.config_file)
        self.engine.config = self.config
        self.collector.config = self.config
        self.logger.info("本次队列后续动作已保存：%s", allowed_values)
        return True

    def preview_selection(self, expression: str, rule=EarliestRule.keep()):
        return self.tasks.preview(expression, rule)

    def preview_batch_dates(self, start, end, size, rule):
        self.require_operational_ready("预览批次日期")
        return self.tasks.preview_batch_dates(start, end, size, rule)

    def preview_private_skip(
        self,
        expression: str,
        validity_days: int,
        *,
        rule: EarliestRule | None = None,
        context: OperationContext | None = None,
    ):
        self._require_operational_ready_with_context(
            "智能私密预览", context=context
        )
        if validity_days < 1 or validity_days > 3650:
            raise ControllerError("私密账号参考期限必须是 1 到 3650 天的整数。")
        requested = self.tasks.preview(expression)
        decisions = self.results.classify_private_reference(
            requested.selection.numbers, validity_days, context=context
        )
        matches = tuple(
            RecentPrivateMatch(
                a_number=decision.a_number,
                ended_at=decision.row.ended_at,
                task_template=decision.row.task_template,
                task_log=decision.row.task_log,
            )
            for decision in decisions
            if decision.category == "recent_private" and decision.row is not None
        )
        args = (expression, matches, validity_days, decisions)
        if rule is None:
            return self.tasks.preview_with_private_filter(*args)
        return self.tasks.preview_with_private_filter(*args, rule=rule)

    def preview_master_earliest(self, expression: str, rule: EarliestRule) -> MasterEarliestPreview:
        self.require_operational_ready('预览主档earliest')
        return self.tasks.preview_master_earliest(expression, rule)

    def persist_master_earliest(
        self, expression: str, rule: EarliestRule, *, expected_master_hash: str,
        context: OperationContext | None = None,
    ) -> MasterEarliestResult:
        self._require_operational_ready_with_context('写入主档earliest', context=context)
        self.require_download_lifecycle_idle()
        if self.engine.external_running():
            raise ControllerError('下载引擎正在运行，禁止写入主档earliest。')
        if self.collector.running or self.collector.health():
            raise ControllerError('账号采集服务运行时不能写入主档earliest。')
        if context is not None:
            context.raise_if_cancelled()
        result = self.tasks.persist_master_earliest(
            expression, rule, expected_master_hash=expected_master_hash, context=context,
        )
        self.logger.info('主档earliest：修改=%s；备份=%s；写后SHA=%s',
            len(result.preview.changed_numbers), result.backup_path, result.master_sha256_after)
        return result

    def generate_quick_task_name(self, days: int) -> str:
        self.require_operational_ready('生成快捷名称')
        return quick_task_name(self.tasks.master_account_count(), days)

    def create_task(
        self,
        expression: str,
        rule: EarliestRule,
        persist_master: bool,
        task_name: str,
        activate: bool,
        excluded_numbers: tuple[int, ...] = (),
    ) -> GeneratedTask:
        self.require_safe_write()
        result = self.tasks.create_task(
            expression,
            task_earliest=rule,
            persist_master_earliest=persist_master,
            task_name=task_name or None,
            activate=activate,
            excluded_numbers=excluded_numbers,
        )
        self.logger.info(
            "任务已创建：%s；选择=%s；激活=%s；主档earliest=%s",
            result.task_path,
            result.preview.compact,
            activate,
            persist_master,
        )
        return result

    def delete_tasks(
        self, paths: tuple[Path, ...], *, protected_paths: tuple[Path, ...] = ()
    ) -> tuple[Path, ...]:
        self.require_safe_write()
        result = self.tasks.delete_tasks(paths, protected_paths=protected_paths)
        self.logger.info("任务模板已删除：%s", [path.name for path in result])
        return result

    def result_runs(self, *, limit: int = 500):
        return self.results.list_runs(limit=limit)

    def result_rows(self, *, limit: int = 500):
        return self.results.list_account_rows(limit=limit)

    def resolve_profile_url(
        self,
        a_number: int,
        *,
        context: OperationContext | None = None,
    ) -> ProfileUrlResolution:
        """Resolve one formal A number without exposing its URL to the UI."""
        self._require_operational_ready_with_context(
            "读取账号主页地址", context=context
        )
        resolver = getattr(self, "profile_url_resolver", None)
        if resolver is None:
            resolver = ProfileUrlResolver(
                self.paths.master_settings,
                lock_path=self.paths.lock_file,
            )
        result = resolver.resolve(FormalAccountRef(a_number))
        if context is not None:
            context.raise_if_cancelled()
        return result

    def result_snapshot(
        self,
        *,
        limit: int = 500,
        context: OperationContext | None = None,
    ):
        self._require_operational_ready_with_context(
            "刷新下载结果", context=context
        )
        return self.results.page_snapshot(limit=limit, context=context)

    def result_dashboard_index(
        self,
        *,
        force_refresh: bool = False,
        context: OperationContext | None = None,
    ):
        self._require_operational_ready_with_context(
            "刷新结果看板任务索引", context=context
        )
        return self.result_dashboard.task_index(
            force_refresh=force_refresh, context=context
        )

    def result_dashboard_snapshot(
        self,
        task_log: Path,
        *,
        expected_fingerprint: DashboardFileFingerprint | None = None,
        force_refresh: bool = False,
        context: OperationContext | None = None,
    ):
        self._require_operational_ready_with_context(
            "读取结果看板任务", context=context
        )
        return self.result_dashboard.selected_task(
            task_log,
            expected_fingerprint=expected_fingerprint,
            force_refresh=force_refresh,
            context=context,
        )

    def require_log_analysis_ready(
        self,
        *,
        context: OperationContext | None = None,
    ) -> None:
        self._require_operational_ready_with_context(
            "分析引擎原生日志",
            context=context,
        )
        if self.engine.external_running():
            raise ControllerError("下载引擎运行中或状态无法确认，不能分析原生日志。")

    def analyse_run_logs(
        self,
        run_id: str,
        *,
        context: OperationContext | None = None,
        segments=None,
        located_reason: str = "",
    ) -> Any:
        self.require_log_analysis_ready(context=context)
        return self.engine.analyse_run_logs(
            run_id,
            context=context,
            segments=segments,
            located_reason=located_reason,
        )

    def generate_batches(
        self, start: int, end: int, size: int, rule: EarliestRule
    ) -> tuple[GeneratedTask, ...]:
        self.require_safe_write()
        result = self.tasks.generate_batches(start, end, size, task_earliest=rule)
        self.logger.info("批次任务已生成：%s 个；A%s-A%s；每批%s", len(result), start, end, size)
        return result

    def list_tasks(
        self, *, context: OperationContext | None = None
    ) -> tuple[Path, ...]:
        self._require_operational_ready_with_context(
            "刷新任务列表", context=context
        )
        result = self.task_order.list_tasks(context=context)
        if self.task_order.last_warning:
            self.logger.warning(self.task_order.last_warning)
        return result

    def save_task_order(self, ordered_paths: list[Path]) -> tuple[Path, ...]:
        self.require_operational_ready("保存任务队列顺序")
        result = self.task_order.save_manual_order(ordered_paths)
        self.logger.info("任务队列顺序已保存：%s", [path.name for path in result])
        return result

    def restore_task_order(self) -> tuple[Path, ...]:
        self.require_operational_ready("恢复任务队列顺序")
        result = self.task_order.restore_natural_order()
        self.logger.info("任务队列已恢复按 A 编号排序")
        return result

    def audit_accounts(
        self,
        *,
        error_threshold: int = 5,
        minimum_evidence_runs: int = 3,
        native_log_analysis: bool = False,
        context: OperationContext | None = None,
    ) -> AccountAuditReport:
        self._require_operational_ready_with_context(
            "扫描账号健康审计", context=context
        )
        if native_log_analysis:
            self.require_log_analysis_ready(context=context)
        evidence_since = self._account_audit_evidence_since()
        return self.account_audit.build_current_report(
            evidence_since=evidence_since,
            error_threshold=error_threshold,
            minimum_evidence_runs=minimum_evidence_runs,
            native_log_analysis=native_log_analysis,
            context=context,
        )

    def _account_audit_evidence_since(self) -> datetime | None:
        raw = self.config.evidence_since
        if not isinstance(raw, str):
            raise ControllerError(
                "账号审计证据起始时间点配置无效；请使用无时区 ISO 8601 日期时间或留空。"
            )
        value = raw.strip()
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ControllerError(
                "账号审计证据起始时间点配置无效；请使用无时区 ISO 8601 日期时间或留空。"
            ) from exc
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            raise ControllerError(
                "账号审计证据起始时间点配置无效；请使用无时区 ISO 8601 日期时间或留空。"
            )
        return parsed

    def apply_audit_decisions(
        self,
        report: AccountAuditReport,
        decisions: tuple[AuditDecision, ...],
        *,
        context: OperationContext | None = None,
    ) -> AuditApplyResult:
        self._require_operational_ready_with_context(
            "应用账号审计决定", context=context
        )
        self.require_download_lifecycle_idle()
        if self.engine.external_running():
            raise ControllerError("下载引擎正在运行，禁止应用账号审计决定。")
        if self.collector.running or self.collector.health():
            raise ControllerError("账号采集服务运行时不能应用账号审计决定。")
        if context is not None:
            context.raise_if_cancelled()
        result = self.account_audit.apply_decisions(
            report,
            decisions,
            context=context,
        )
        self.logger.info(
            "账号审计决定已应用：停用=%s；恢复=%s；待复核=%s；备份=%s",
            compact_numbers(result.preview.to_disable),
            compact_numbers(result.preview.to_enable),
            compact_numbers(result.preview.to_pending),
            result.backup_path,
        )
        return result

    def _log_activation_result(
        self,
        prefix: str,
        template: Path,
        result: ActivatedTask,
    ) -> None:
        self.logger.info("%s：%s", prefix, template)
        if result.vetoed_numbers:
            self.logger.warning(
                "主档永久停用否决：数量=%s；A编号=%s",
                len(result.vetoed_numbers),
                compact_numbers(result.vetoed_numbers),
            )

    def activate_task(self, path: Path) -> ActivatedTask:
        self.require_safe_write()
        result = self.tasks.activate_existing_task(path)
        self._log_activation_result("任务已激活", path, result)
        return result

    def start_current_download(
        self,
        pause_after_exit: bool = False,
        *,
        task_template: Path | None = None,
    ) -> EngineRun:
        self.require_safe_write()
        result = self.engine.start(
            pause_after_exit=pause_after_exit,
            task_template=task_template,
        )
        self._last_engine_running = True
        self.logger.info(
            "下载任务已启动：模板=%s；已选账号=%s；PID=%s；"
            "每%s个账号暂停%s秒；结束后保留窗口=%s；任务日志=%s",
            result.task_template,
            result.selected_accounts,
            result.process.pid,
            self.config.batch_accounts,
            self.config.rest_seconds,
            pause_after_exit,
            result.task_log,
        )
        self._download_lifecycle_active = True
        return result

    def start_monitor(self) -> EngineRun:
        self.require_safe_write()
        if self.collector.health() or self.collector.running:
            raise ControllerError("采集服务运行时不能启动后台监听。")
        result = self.engine.start_monitor()
        self._last_engine_running = True
        self.logger.info(
            "后台剪贴板监听已启动：PID=%s；run_command=%s；任务日志=%s",
            result.process.pid,
            MONITOR_RUN_COMMAND,
            result.task_log,
        )
        return result

    def stop_monitor(self) -> Path | None:
        run = getattr(self.engine, "current", None)
        self.require_managed_runtime_control(
            "停止后台监听",
            managed=run is not None and getattr(run, "mode", None) == ENGINE_MODE_MONITOR,
        )
        result = self.engine.stop_monitor()
        self._last_engine_running = False
        self.logger.info(
            "后台剪贴板监听已停止；run_command 已恢复为 %s；配置=%s",
            BATCH_RUN_COMMAND,
            result,
        )
        return result

    def dismiss_result_review(self, run: EngineRun) -> None:
        self.engine.dismiss_result_review(run)

    def set_result_review(self, run: EngineRun, enabled: bool) -> None:
        self.engine.set_result_review(run, enabled)

    def cancel_current_download(self, run: EngineRun | None = None) -> Path:
        current = getattr(self.engine, "current", None)
        target = run or current
        self.require_managed_runtime_control(
            "取消当前下载",
            managed=target is not None and target is current,
        )
        result = self.engine.cancel_batch(run)
        if target is not None and isinstance(getattr(target, "resume_run_id", None), str) and target.resume_run_id:
            self.restore_resume_settings(target)
            if self.engine.current is target:
                self.engine.current = None
        self._last_engine_running = False
        self.logger.info("用户取消当前下载及全部待执行队列任务：任务日志=%s", result)
        return result

    def summarize_download(
        self, run: EngineRun, exit_code: int | None, ended_at: datetime
    ) -> DownloadSummary:
        result = self.engine.summarize_finished_run(run, exit_code, ended_at)
        started = getattr(result, "started_text", None)
        self.logger.info(
            "下载账号汇总完成：模板=%s；计划=%s；实际开始=%s；完整=%s；可靠=%s；任务日志=%s",
            run.task_template,
            result.planned_count,
            started if isinstance(started, str) else result.started_count,
            result.complete,
            result.reliable,
            run.task_log,
        )
        return result

    def release_download_lifecycle(self) -> None:
        service = getattr(self, "interrupted_queue", None)
        if service is not None:
            service.release()
        self._download_lifecycle_active = False

    def bind_queue_inputs(self, task_paths=()) -> bool:
        """Capture inputs without changing ordinary queue activation behaviour."""
        service = getattr(self, "interrupted_queue", None)
        if service is None:
            return False
        try:
            options = {"batch_accounts": self.config.batch_accounts, "rest_seconds": self.config.rest_seconds}
            documents = [(p.name, self.tasks.preview_existing_task(p)) for p in task_paths]
            if not documents:
                documents = [("current settings.json", read_json(self.paths.active_settings))]
            templates = tuple(QueueTemplate.capture(str(uuid.uuid4()), index, name, document,
                tuple(n for n, row in enumerate(document["accounts_urls"], 1) if row.get("enable", True)
                      and isinstance(row.get("url"), str) and row["url"].strip()), options)
                for index, (name, document) in enumerate(documents, 1))
            post = {key: getattr(self.config, key) for key in
                    ("screenshot_post_mode", "index_post_mode", "cleanup_after_index")}
            post.update({key: str(getattr(self.paths, key)) for key in
                         ("screenshot_inbox", "video_root", "index_root", "index_refresh_logs", "index_cleanup_logs")})
            service.bind(templates, task_paths, post)
            return True
        except Exception:
            # Ordinary download still follows its original path. Capture is
            # unavailable rather than invented from a later edited template.
            self.logger.warning("QUEUE_BASELINE_UNAVAILABLE")
            return False

    def bind_started_run(self, run, generation):
        service = getattr(self, "interrupted_queue", None)
        if service is None:
            return
        if service.context is None:
            self.bind_queue_inputs()
        if service.context is not None:
            try:
                service.bind_run(run, read_json(self.paths.active_settings), generation)
            except Exception:
                service.context.baseline_error = "ORIGINAL_INPUT_CHANGED"
                self.logger.warning("QUEUE_BASELINE_CHANGED")

    def list_saved_queues(self):
        self._require_runtime_diagnostic()
        return self.interrupted_queue.list_saved()

    def preview_saved_queue(self, snapshot_id, mode="original", overrides=None, shutdown=False, date_rules=None):
        self._require_runtime_diagnostic()
        if mode not in {"original", "current", "custom"} or type(shutdown) is not bool:
            raise ControllerError("INVALID_RESUME_PARAMETERS")
        snapshot = self.interrupted_queue.store.load_snapshot(snapshot_id)
        from .core.resume_dates import normalize_date_rules
        dates = normalize_date_rules(date_rules, (t.template_id for t in snapshot.templates))
        if mode == "custom" and (not isinstance(overrides, dict) or
                set(overrides) - {t.template_id for t in snapshot.templates}):
            raise ControllerError("INVALID_PARAMETER_TEMPLATE")
        current = (self.config.batch_accounts, self.config.rest_seconds) if mode == "current" else ()
        options = {}
        for template in snapshot.templates:
            value = dict((overrides or {}).get(template.template_id, {})) if mode == "custom" else {}
            if mode == "current":
                value.update(batch_accounts=current[0], rest_seconds=current[1])
            if set(value) - {"batch_accounts", "rest_seconds"}:
                raise ControllerError("INVALID_RESUME_PARAMETERS")
            value["shutdown_after"] = shutdown
            options[template.template_id] = value
        return self.interrupted_queue.preview_saved(snapshot_id, self.tasks.load_master(),
            run_overrides=options, current_options=current, **({"date_rules": dates} if dates else {}))

    def confirm_saved_queue(self, preview, accepted_pending=False):
        self.require_operational_ready("确认续跑")
        if preview.current_options and preview.current_options != (self.config.batch_accounts, self.config.rest_seconds):
            raise ControllerError("CURRENT_PARAMETERS_CHANGED")
        return self.interrupted_queue.confirm_saved(preview, self.tasks.load_master(), accepted_pending=accepted_pending)

    def mark_saved_queue_reviewed(self, snapshot_id, run_id, template_id, expected_revision):
        self.require_operational_ready("登记中断作品人工复核")
        return self.interrupted_queue.mark_reviewed(snapshot_id, run_id, template_id, expected_revision=expected_revision)

    def prepare_saved_queue(self, confirmed):
        self.require_safe_write()
        result = self.interrupted_queue.prepare(confirmed, self.tasks.load_master)
        self._download_lifecycle_active = True
        return result

    def start_resume_download(self, pause_after_exit=False):
        self.require_operational_ready("续跑已确认队列")
        service = self.interrupted_queue
        if service.context is None or service.context.confirmed is None:
            raise ControllerError("RESUME_CONTEXT_REQUIRED")
        if service.phase != "RUNNING":
            raise ControllerError("RESUME_START_REQUIRES_REVIEW")
        if service.activation.pending():
            raise ControllerError("ACTIVATION_UNRESOLVED")
        try:
            run = self.engine.start(pause_after_exit=pause_after_exit, resume_service=service)
            self._download_lifecycle_active = True
            service.resume_started(run)
            return run
        except Exception:
            current = getattr(self.engine, "current", None)
            owned = current is not None and getattr(current, "resume_run_id", None) == service.context.confirmed.resume_run_id
            service.phase = "REVIEW_REQUIRED"
            service.stopped = not owned
            if owned:
                self._download_lifecycle_active = True
            else:
                self._download_lifecycle_active = False
                try:
                    from douk_manager.core.interrupted_queue import RuntimeEvent
                    service.store.append_event(service.context.baseline.snapshot_id,
                        RuntimeEvent("RUN_STATUS", service.context.confirmed.resume_run_id, "FAILED"),
                        expected_revision=service.store.revision(service.context.baseline.snapshot_id))
                except Exception:
                    pass
            raise ControllerError("RESUME_START_REQUIRES_REVIEW") from None

    def save_queue_interruption(self, operation_id):
        try:
            self.require_managed_runtime_control("保存并中断", managed=self.interrupted_queue.context is not None)
            return self.interrupted_queue.save_and_request_stop(operation_id, self.engine.stop_for_snapshot)
        except Exception:
            if self.interrupted_queue.phase == "CAPTURE_BARRIER":
                self.interrupted_queue.phase = "RUNNING"
            raise ControllerError("INTERRUPTION_SAVE_OR_STOP_FAILED") from None

    def restore_resume_settings(self, run):
        if not isinstance(getattr(run, "resume_run_id", None), str) or not run.resume_run_id:
            return
        service = self.interrupted_queue
        stopped = False
        try:
            with critical_section(self.paths.lock_file):
                probe = self.engine.confirm_snapshot_stop(run)
                stopped = probe.state is ProcessProbeState.SAFE
                if not stopped:
                    self.logger.warning("续跑恢复前未确认下载进程已停止（%s）：%s",
                                        probe.state.value, probe.details)
                    raise ControllerError("RESUME_STOP_NOT_CONFIRMED")
                service.activation.recover_locked(
                    engine_safe=stopped,
                    expected_owner=(run.resume_run_id, getattr(run, "resume_snapshot_id", None),
                                    getattr(run, "interrupted_template_id", None)),
                )
        except Exception as exc:
            detail = str(exc) if isinstance(exc, InterruptedQueueError) else type(exc).__name__
            self.logger.warning("续跑配置恢复失败（停止已确认=%s）：%s", stopped, detail)
            self.mark_resume_settings_for_review(run, stopped=stopped)
            raise ControllerError("RESUME_ACTIVATION_REQUIRES_REVIEW") from None

    def mark_resume_settings_for_review(self, run, *, stopped=False):
        service = self.interrupted_queue
        if service.phase == "RUNNING" and service.context is not None and service.context.run is run:
            service.phase, service.stopped = "REVIEW_REQUIRED", stopped
        self.read_only_reason = "RESUME_ACTIVATION_REQUIRES_REVIEW"
        if getattr(self, "startup_state", None) is not StartupState.CLOSING:
            self.startup_state = StartupState.DEGRADED_READ_ONLY

    def finalize_queue_interruption(self, operation_id, normally_finished=False):
        service = self.interrupted_queue
        run = service.context.run
        stopped = run is None
        try:
            if run is not None:
                probe = self.engine.confirm_snapshot_stop(run)
                stopped = probe.state is ProcessProbeState.SAFE
                if stopped:
                    self.restore_resume_settings(run)
                else:
                    self.logger.warning("中断后未确认下载进程已停止（%s）：%s",
                                        probe.state.value, probe.details)
            result = service.finalize(operation_id, stopped=stopped, normally_finished=normally_finished)
            if run is not None and self.engine.current is run:
                self.engine.current = None
            return result
        except Exception:
            service.phase = "REVIEW_REQUIRED"
            service.stopped = stopped
            raise ControllerError("INTERRUPTION_FINAL_EVIDENCE_REQUIRES_REVIEW") from None

    def download_post_config(self):
        service = getattr(self, "interrupted_queue", None)
        options = service.post_options() if service else None
        return SimpleNamespace(**options) if options is not None else self.config

    def activate_and_start(
        self,
        task_path: Path,
        pause_after_exit: bool = False,
        *,
        _queue_continuation: bool = False,
    ) -> EngineRun:
        if _queue_continuation and getattr(self, "_download_lifecycle_active", False):
            result = self.tasks.activate_existing_task(task_path)
            self._log_activation_result("队列任务已激活", task_path, result)
            return self.engine.start(
                pause_after_exit=pause_after_exit,
                task_template=task_path,
            )
        self.activate_task(task_path)
        return self.start_current_download(
            pause_after_exit,
            task_template=task_path,
        )

    def backup_now(
        self,
        category: str = "Manual",
        *,
        context: OperationContext | None = None,
    ) -> Path:
        self.require_safe_write()
        with critical_section(self.paths.lock_file):
            kwargs = {"category": category, "metadata": {"operation": "manual_full_volume"}}
            if context is not None:
                kwargs["context"] = context
            result = self.backup.create_full_snapshot(**kwargs)
        self.logger.info("手动完整 Volume 备份完成：%s", result)
        return result

    def restore_startup_snapshot(
        self,
        snapshot: Path,
        *,
        context: OperationContext | None = None,
    ) -> None:
        """Restore observation data from one user-selected Startup snapshot."""

        if context is not None:
            context.raise_if_cancelled()
        state = self._current_startup_state()
        if state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY):
            raise ControllerError(f"恢复 Startup 观察数据不可用：当前状态为 {state.value}。")
        if getattr(self, "instance_session_error", "") or not self._manager_session_is_valid():
            raise ControllerError("当前管理器会话无效，不能恢复 Startup 观察数据。")
        self.require_download_lifecycle_idle()
        if self.engine.external_running():
            raise ControllerError("下载引擎正在运行，禁止恢复 Startup 观察数据。")
        if self.collector.running or self.collector.health():
            raise ControllerError("账号采集服务运行时不能恢复 Startup 观察数据。")
        if context is not None:
            context.raise_if_cancelled()
        self.backup.restore_startup_snapshot(Path(snapshot))
        self.startup_backup = None
        if self._current_startup_state() is StartupState.CLOSING:
            self.logger.info(
                "Startup 观察数据恢复在关闭期间完成，保持 CLOSING：%s",
                snapshot,
            )
            return
        self.startup_state = StartupState.DEGRADED_READ_ONLY
        self.read_only_reason = "Startup 观察数据已恢复，等待重新执行启动安全检查。"
        self.logger.info("Startup 观察数据恢复完成，等待重新执行启动安全检查：%s", snapshot)

    def register_engine_installation(
        self,
        archive: Path,
        expected_sha256: str,
        *,
        engine_exe: Path,
        context: OperationContext | None = None,
    ) -> EngineOwnershipRegistration:
        # A fresh engine may not have produced Volume yet. Registration only
        # writes the Manager's own program ownership record.
        state = self._current_startup_state()
        if state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY):
            raise ControllerError(f"首次登记引擎不可用：当前状态为 {state.value}。")
        if getattr(self, "instance_session_error", "") or not self._manager_session_is_valid():
            raise ControllerError("当前管理器会话无效，不能登记引擎程序文件。")
        self.require_download_lifecycle_idle()
        service = self.engine_updates
        if service.paths.engine_exe.resolve() != engine_exe.resolve():
            raise ControllerError("已保存的引擎路径发生变化，请重新选择本次登记的 ZIP。")
        result = service.register_installation(archive, expected_sha256, context=context)
        self.logger.info(
            "5.8 引擎首次登记核对通过：EXE=%s；ZIP SHA-256=%s；文件=%s；归属记录=%s",
            result.engine_exe, result.archive_sha256, result.file_count, result.record_path,
        )
        return result

    def preview_engine_update(
        self,
        archive: Path,
        *,
        context: OperationContext | None = None,
    ) -> EnginePackagePreview:
        self._require_operational_ready_with_context(
            "预检下载引擎更新包", context=context
        )
        from douk_manager.core.engine_versions import compare_preview
        service = self.engine_updates
        return compare_preview(service, service.preview(archive, context=context), context)

    def apply_engine_update(
        self,
        archive: Path,
        *,
        context: OperationContext | None = None,
        expected_archive: str | None = None,
    ) -> EngineUpdateResult:
        self.require_safe_write()
        if self.engine.external_running():
            raise ControllerError("下载引擎正在运行，禁止更新。")
        if self.collector.running or self.collector.health():
            raise ControllerError("账号采集服务运行时不能更新下载引擎。")
        from douk_manager.core.engine_versions import remember_install
        service = self.engine_updates
        options = {} if expected_archive is None else {"expected_archive": expected_archive}
        if context is not None:
            options["context"] = context
        result = service.apply(archive, **options)
        remember_install(service, result)
        self.logger.info(
            "下载引擎安全更新完成：ZIP=%s；备份=%s；旧引擎=%s",
            result.archive,
            result.backup_path,
            result.rollback_path,
        )
        return result

    def list_engine_rollbacks(
        self,
        *,
        context: OperationContext | None = None,
    ) -> tuple[EngineRollbackPoint, ...]:
        self._require_operational_ready_with_context(
            "列举下载引擎回退点",
            context=context,
        )
        return self.engine_updates.list_rollback_points(context=context)

    def preview_engine_rollback(
        self,
        point_dir: Path,
        *,
        context: OperationContext | None = None,
    ) -> EngineRollbackPreview:
        self._require_operational_ready_with_context(
            "预检下载引擎回退点",
            context=context,
        )
        from douk_manager.core.engine_versions import compare_preview
        service = self.engine_updates
        return compare_preview(service, service.preview_rollback(point_dir, context=context), context)

    def measure_engine_rollback_usage(
        self,
        *,
        context: OperationContext | None = None,
    ) -> EngineRollbackUsage:
        self._require_operational_ready_with_context(
            "统计下载引擎回退点占用",
            context=context,
        )
        return self.engine_updates.measure_rollback_usage(context=context)

    def save_engine_rollback_note(self, point_dir: Path, note: str) -> str:
        self.require_operational_ready("保存下载引擎回退点备注")
        return self.engine_updates.set_rollback_note(point_dir, note)

    def apply_engine_rollback(
        self,
        point_dir: Path,
        *,
        accept_unverified: bool = False,
        context: OperationContext | None = None,
        expected_point: EngineRollbackPoint | None = None,
    ) -> EngineRollbackResult:
        self.require_safe_write()
        self._require_engine_change_processes_idle("回退")
        if context is not None:
            context.raise_if_cancelled()
        # Repeat immediately before the service takes its process lock. This
        # catches a process that appeared while the preflight checks ran.
        self._require_engine_change_processes_idle("回退")
        from douk_manager.core.engine_versions import remember_install
        service = self.engine_updates
        result = service.apply_rollback(
            point_dir,
            accept_unverified=accept_unverified,
            context=context,
            **({"expected_point": expected_point} if expected_point is not None else {}),
        )
        remember_install(service, result)
        self.logger.info(
            "下载引擎回退完成：备份=%s；被换下引擎=%s；来源清单=%s；清单已核对=%s",
            result.backup_path,
            result.superseded_path,
            result.source_had_manifest,
            result.manifest_verified,
        )
        return result

    def _require_engine_change_processes_idle(self, operation: str) -> None:
        if self.engine.external_running():
            raise ControllerError(f"下载引擎正在运行，禁止{operation}。")
        if self.collector.running or self.collector.health():
            raise ControllerError(f"账号采集服务运行时不能{operation}下载引擎。")

    # Descriptive aliases keep the controller vocabulary explicit at call sites.
    list_engine_rollback_points = list_engine_rollbacks
    preview_engine_rollback_point = preview_engine_rollback
    apply_engine_rollback_point = apply_engine_rollback

    def start_collector(self, *, context: OperationContext | None = None) -> Path:
        self.require_collector_start()
        if context is None:
            self.collector.start()
        else:
            self.collector.start(context=context)
        self._last_collector_running = True
        log_path = self.collector.last_log_path or self.paths.logs
        self.logger.info(
            "账号采集服务已启动并通过健康检查：http://127.0.0.1:%s/health；日志=%s",
            self.config.collector_port,
            log_path,
        )
        return log_path

    def stop_collector(self) -> None:
        self.require_managed_runtime_control(
            "停止账号采集服务",
            managed=getattr(self.collector, "process", None) is not None,
        )
        try:
            self.collector.stop()
        finally:
            if self._current_startup_state() is StartupState.CLOSING:
                self._release_instance_session()
        self._last_collector_running = False
        self.logger.info("账号采集服务已停止")

    def collector_observation_snapshot(self, *, read: bool = False) -> dict:
        collector = self.collector
        reader = getattr(collector, "receipt_snapshot", None)
        snapshot = reader(read=read) if callable(reader) else None
        snapshot = snapshot if isinstance(snapshot, dict) else dict(session="", latest=None, problem="")
        binding = getattr(collector, "receipt_binding", None)
        return dict(receipt=snapshot, owned=collector.running,
                    binding=binding() if callable(binding) else None,
                    start_state=getattr(collector, "receipt_start_state", "not_started"),
                    checked_at=getattr(collector, "receipt_health_checked_at", ""))

    def check_collector_service(self, context: OperationContext | None = None) -> dict:
        if self.startup_state not in (StartupState.READY, StartupState.DEGRADED_READ_ONLY):
            raise ControllerError("当前启动状态不允许检查采集服务。")
        if context is not None:
            context.raise_if_cancelled()
        responding = self.collector.health()
        if context is not None:
            context.raise_if_cancelled()
        from datetime import datetime, timezone
        return dict(owned=self.collector.running, responding=responding,
                    checked_at=datetime.now(timezone.utc).isoformat())

    def migrate_collector(self) -> MigrationResult:
        self.require_safe_write()
        if self.collector.running or self.collector.health():
            raise ControllerError("账号采集服务正在运行，请先停止服务再迁移旧数据。")
        with critical_section(self.paths.lock_file):
            result = self.collector.migrate_old_data(Path(self.config.old_screenshot_dir))
        self.logger.info("旧采集器数据迁移：%s", result)
        return result

    def screenshot_preview(
        self, *, context: OperationContext | None = None
    ) -> ScreenshotPreview:
        self._require_operational_ready_with_context(
            "预览截图归档", context=context
        )
        return self.screenshots.preview(
            self.paths.screenshot_inbox, self.paths.video_root, context=context
        )

    def organize_screenshots(
        self, *, context: OperationContext | None = None
    ) -> ScreenshotResult:
        self.require_operational_ready("整理截图")
        return self._organize_screenshots(context=context)

    def _organize_screenshots(
        self, *, context: OperationContext | None = None, post_options: dict | None = None
    ) -> ScreenshotResult:
        options = post_options or {}
        result = self.screenshots.execute(
            Path(options.get("screenshot_inbox", self.paths.screenshot_inbox)),
            Path(options.get("video_root", self.paths.video_root)), context=context
        )
        self.logger.info("截图归档完成：移动%s张", result.moved)
        return result

    def refresh_index(self, *, context: OperationContext | None = None) -> IndexResult:
        self.require_operational_ready("刷新索引")
        return self._refresh_index(context=context)

    def _refresh_index(
        self, *, context: OperationContext | None = None, post_options: dict | None = None
    ) -> IndexResult:
        options = post_options or {}
        arguments = (
            Path(options.get("video_root", self.paths.video_root)),
            Path(options.get("index_root", self.paths.index_root)),
            Path(options.get("index_refresh_logs", self.paths.index_refresh_logs)),
        )
        result = (
            self.indexer.refresh(*arguments)
            if context is None
            else self.indexer.refresh(*arguments, context=context)
        )
        for line in result.display_lines("索引刷新"):
            self.logger.info(line)
        return result

    def cleanup_index(self, *, context: OperationContext | None = None) -> IndexResult:
        self.require_operational_ready("清理失效索引")
        return self._cleanup_index(context=context)

    def _cleanup_index(
        self, *, context: OperationContext | None = None, post_options: dict | None = None
    ) -> IndexResult:
        options = post_options or {}
        arguments = (
            Path(options.get("video_root", self.paths.video_root)),
            Path(options.get("index_root", self.paths.index_root)),
            Path(options.get("index_cleanup_logs", self.paths.index_cleanup_logs)),
        )
        result = (
            self.indexer.cleanup(*arguments)
            if context is None
            else self.indexer.cleanup(*arguments, context=context)
        )
        for line in result.display_lines("失效快捷方式清理"):
            self.logger.info(line)
        return result

    def cleanup_index_self_test(
        self, *, context: OperationContext | None = None
    ) -> IndexResult:
        self.require_operational_ready("执行索引清理自检")
        result = (
            self.indexer.cleanup_self_test()
            if context is None
            else self.indexer.cleanup_self_test(context=context)
        )
        self.logger.info("失效快捷方式清理隔离自检通过")
        return result

    def run_post_actions(
        self,
        timing: str,
        *,
        context: OperationContext | None = None,
        post_options: dict | None = None,
    ) -> list[str]:
        if context is not None:
            context.raise_if_cancelled()
        if timing not in {"batch", "queue"}:
            raise ControllerError(f"下载后续动作时机无效：{timing}")
        try:
            self.require_operational_ready("执行下载后续动作")
            if not getattr(self, "_download_lifecycle_active", False):
                raise ControllerError("当前没有可执行后续动作的下载生命周期。")
        except ControllerError:
            if context is not None:
                context.raise_if_cancelled()
            raise
        if context is not None:
            context.raise_if_cancelled()

        service = getattr(self, "interrupted_queue", None)
        if post_options is None and service is not None:
            post_options = service.post_options()
        if service is not None and service.context is not None and service.context.confirmed and service.context.run is not None:
            self.restore_resume_settings(service.context.run)
        config = SimpleNamespace(**post_options) if post_options is not None else self.config
        run_screenshots = config.screenshot_post_mode == timing
        run_index = config.index_post_mode == timing
        run_cleanup = run_index and bool(config.cleanup_after_index)
        messages: list[str] = []
        steps = (("screenshots", run_screenshots, self._organize_screenshots, "截图归档", "正在截图归档", "截图归档已完成"),
                 ("index", run_index, self._refresh_index, "索引刷新", "正在刷新索引", "索引刷新已完成"),
                 ("cleanup", run_cleanup, self._cleanup_index, "失效快捷方式清理", "正在清理复查", "清理复查已完成"))
        for action, enabled, execute, label, running_text, completed_text in steps:
            if context is not None:
                context.raise_if_cancelled()
            tracked = service is not None and service.context is not None
            if tracked:
                key = (timing, service.context.current_template_id if timing == "batch" else None, action)
                status = service.post_states().get(key)
                if status in {"COMPLETED", "DISABLED"}:
                    if context is not None and enabled:
                        phase = "completed" if status == "COMPLETED" else "disabled"
                        text = completed_text if status == "COMPLETED" else f"{label}未启用"
                        context.report_progress(OperationProgress(f"queue_post:{action}:{phase}", text))
                    continue
                if status in {"RUNNING", "FAILED", "UNCERTAIN"}:
                    raise ControllerError("POST_ACTION_REQUIRES_REVIEW")
                service.post_event(timing, action, "RUNNING" if enabled else "DISABLED")
            if not enabled:
                continue
            phase, text = "completed", completed_text
            try:
                if context is not None:
                    context.report_progress(OperationProgress(f"queue_post:{action}:running", running_text))
                kwargs = {"context": context}
                if post_options is not None:
                    kwargs["post_options"] = post_options
                try:
                    result = execute(**kwargs)
                except ScreenshotArchiveIncomplete as exc:
                    raise ScreenshotArchiveNeedsReview(str(exc)) from exc
                if action == "screenshots":
                    archived, retained = archive_counts(result)
                    planned = getattr(getattr(result, "preview", None), "movable", None)
                    if (archived is None or retained is None or type(planned) is not int
                            or archived + retained != planned):
                        raise ScreenshotArchiveNeedsReview("截图归档结果不完整，请核对收件箱和归档目录。")
                    if retained:
                        raise ScreenshotArchiveNeedsReview(
                            f"已归档 {archived} 张，{retained} 张已复制但源图未删除，请核对两处图片。"
                        )
                    if archived:
                        messages.append(f"截图归档：{archived}张")
                    else:
                        phase, text = "empty", "无可归档截图"
                        messages.append(text)
                else:
                    messages.append(result.display_summary(label))
                if tracked:
                    service.post_event(timing, action, "COMPLETED")
            except Exception:
                if tracked:
                    try:
                        service.post_event(timing, action, "FAILED")
                    except Exception:
                        pass  # Durable RUNNING/incomplete append remains uncertain.
                raise
            if context is not None:
                context.report_progress(OperationProgress(f"queue_post:{action}:{phase}", text))
        return messages
