from __future__ import annotations

import os
import signal
import subprocess
import ctypes
import hashlib
import json
import time
from ctypes import wintypes
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from threading import Lock

from douk_manager.config import AppConfig, ManagedPaths
from douk_manager.core.backup import BackupService
from douk_manager.core.download_summary import (
    DownloadSummary,
    NativeLogState,
    PlannedAccount,
    SummaryInputError,
    SummaryWriteError,
    format_summary_for_task_log,
    freeze_planned_accounts,
    locate_native_logs,
    parse_download_summary,
    snapshot_native_logs,
)
from douk_manager.core.task_dates import TaskDateError, validate_active
from douk_manager.core.json_store import read_json, write_json_atomic
from douk_manager.core.download_progress import DownloadProgressSnapshot, ProgressSampler
from douk_manager.core.interruption_probe import InterruptionProbe
from douk_manager.core.download_launch import check_launch_cancelled
from douk_manager.core.locks import critical_section
from douk_manager.core.log_stats import (
    LogStats,
    LogStatsLeakError,
    analyse_segments,
    render_report,
    self_check_text,
)
from douk_manager.ui_messages import format_information


class EngineError(RuntimeError):
    pass


def _log_stats_scope(task_log: Path) -> str:
    return os.path.normcase(os.path.abspath(os.path.normpath(os.fspath(task_log))))


class ProcessProbeState(Enum):
    SAFE = "SAFE"
    RUNNING = "RUNNING"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ProcessProbe:
    state: ProcessProbeState
    details: str
    matched_path: Path | None = None


BATCH_RUN_COMMAND = "5 1 1 Q"
MONITOR_RUN_COMMAND = "6"
ENGINE_MODE_BATCH = "batch"
ENGINE_MODE_MONITOR = "monitor"


@dataclass
class EngineRun:
    process: subprocess.Popen
    started_at: datetime
    task_log: Path
    planned_accounts: tuple[PlannedAccount, ...]
    native_log_snapshot: tuple[NativeLogState, ...]
    native_log_dir: Path
    mode: str = ENGINE_MODE_BATCH
    pause_after_exit: bool = False
    task_template: str = "current settings.json"
    completion_marker: Path | None = None
    review_control: Path | None = None
    engine_exit_code: int | None = None
    result_review_waiting: bool = False
    interruption_detected: bool = False
    resume_snapshot_id: str | None = None
    resume_run_id: str | None = None
    started_tick: float | None = None
    _summary_lock: Lock = field(
        default_factory=Lock, init=False, repr=False, compare=False
    )
    _summary_result: DownloadSummary | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _summary_write_error: SummaryWriteError | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _progress_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _progress_sampler: ProgressSampler | None = field(default=None, init=False, repr=False, compare=False)
    _progress_snapshot: DownloadProgressSnapshot | None = field(default=None, init=False, repr=False, compare=False)
    _progress_released: bool = field(default=False, init=False, repr=False, compare=False)
    _stop_probe: InterruptionProbe | None = field(default=None, init=False, repr=False, compare=False)
    _live_read: Future[bool] | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def selected_accounts(self) -> int:
        return len(self.planned_accounts)

    @property
    def running(self) -> bool:
        return self.process.poll() is None


@dataclass(frozen=True)
class EngineExitAssessment:
    """Describe process completion without claiming that downloads succeeded."""

    exit_code: int | None
    normal_exit: bool
    headline: str
    detail: str
    log_status: str


def assess_process_exit(exit_code: int | None) -> EngineExitAssessment:
    """Translate an engine exit code into an honest, user-facing result.

    DouK-Downloader can finish with exit code 0 even when an individual
    account request fails (for example, an HTTP 403 handled by the engine).
    Exit code 0 therefore confirms only that the process ended normally.
    """

    if exit_code == 0:
        return EngineExitAssessment(
            exit_code=exit_code,
            normal_exit=True,
            headline="下载进程已正常结束，退出码=0。",
            detail=(
                "这只表示下载器进程正常退出；不代表所有账号均获取或下载成功，"
                "请结合下载器窗口及原生日志确认结果。"
            ),
            log_status="normal_exit_download_result_unverified",
        )
    return EngineExitAssessment(
        exit_code=exit_code,
        normal_exit=False,
        headline=f"下载进程异常结束，退出码={exit_code}。",
        detail="队列已停止；剩余任务不会启动，请先检查下载器窗口和日志。",
        log_status="abnormal_exit",
    )


class EngineService:
    # These markers mean that the user explicitly stopped the downloader.
    # Generic network warnings such as “下载中断，正在重试” are deliberately
    # excluded so a transient retry cannot stop a healthy batch.
    _EXPLICIT_INTERRUPTION_MARKERS = (
        "用户主动中断",
        "用户中断",
        "手动中断",
        "用户主动退出",
        "手动退出",
        "用户主动终止",
        "用户终止",
        "手动终止",
        "主动终止",
        "用户取消",
        "手动取消",
        "用户退出",
        "keyboardinterrupt",
        "ctrl+c",
        "ctrl+break",
    )

    def __init__(
        self, paths: ManagedPaths, config: AppConfig, backup: BackupService
    ) -> None:
        self.paths = paths
        self.config = config
        self.backup = backup
        self.current: EngineRun | None = None
        self._live_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="download-log")
        self._log_stats_results: dict[str, tuple[LogStats, str]] = {}

    def probe_external_running(self) -> ProcessProbe:
        """Probe manager-owned engine processes without treating uncertainty as safe."""

        if self.current and self.current.running:
            return ProcessProbe(ProcessProbeState.RUNNING, "manager-owned engine process")
        try:
            if _windows_engine_mutex_exists(self.paths.engine_exe):
                return ProcessProbe(ProcessProbeState.RUNNING, "engine mutex is held")
        except Exception as exc:
            return ProcessProbe(ProcessProbeState.UNKNOWN, f"mutex probe failed: {exc}")

        if os.name != "nt" or not self.paths.engine_exe.name:
            return ProcessProbe(
                ProcessProbeState.UNKNOWN,
                "external process probe is unavailable on this platform",
            )

        escaped_name = self.paths.engine_exe.name.replace("'", "''")
        command = (
            f"$processes = @(Get-CimInstance Win32_Process -Filter \"Name='{escaped_name}'\" | "
            "Select-Object ProcessId, ExecutablePath); "
            "ConvertTo-Json -InputObject $processes -Compress"
        )
        try:
            completed = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", command],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            return ProcessProbe(ProcessProbeState.UNKNOWN, f"PowerShell timeout: {exc}")
        except (OSError, subprocess.SubprocessError) as exc:
            return ProcessProbe(ProcessProbeState.UNKNOWN, f"PowerShell launch failed: {exc}")

        stdout = getattr(completed, "stdout", None)
        stderr = getattr(completed, "stderr", None)
        returncode = getattr(completed, "returncode", None)
        if not isinstance(returncode, int):
            return ProcessProbe(ProcessProbeState.UNKNOWN, "PowerShell returned no reliable exit code")
        if returncode != 0:
            detail = str(stderr).strip() if stderr else "no stderr"
            return ProcessProbe(
                ProcessProbeState.UNKNOWN,
                f"PowerShell exited with code {returncode}: {detail}",
            )
        if not isinstance(stdout, str) or not isinstance(stderr, str):
            return ProcessProbe(ProcessProbeState.UNKNOWN, "PowerShell output was malformed")
        if stderr.strip():
            return ProcessProbe(
                ProcessProbeState.UNKNOWN,
                f"PowerShell reported stderr: {stderr.strip()}",
            )

        payload = stdout.strip().lstrip("\ufeff")
        if not payload:
            return ProcessProbe(ProcessProbeState.UNKNOWN, "PowerShell returned empty output")
        try:
            decoded = json.loads(payload)
        except (TypeError, json.JSONDecodeError) as exc:
            return ProcessProbe(
                ProcessProbeState.UNKNOWN,
                f"PowerShell returned malformed JSON: {exc}",
            )
        if isinstance(decoded, dict):
            processes = [decoded]
        elif isinstance(decoded, list):
            processes = decoded
        else:
            return ProcessProbe(
                ProcessProbeState.UNKNOWN,
                "PowerShell returned an unreliable process payload",
            )
        if not processes:
            return ProcessProbe(ProcessProbeState.SAFE, "no matching engine process")

        expected = os.path.normcase(os.path.normpath(str(self.paths.engine_exe)))
        for process in processes:
            if not isinstance(process, dict):
                return ProcessProbe(
                    ProcessProbeState.UNKNOWN,
                    "PowerShell returned a malformed process record",
                )
            process_id = process.get("ProcessId")
            executable_path = process.get("ExecutablePath")
            if not isinstance(process_id, int) or process_id < 1:
                return ProcessProbe(
                    ProcessProbeState.UNKNOWN,
                    "PowerShell returned a process without a reliable id",
                )
            if not isinstance(executable_path, str) or not executable_path.strip():
                return ProcessProbe(
                    ProcessProbeState.UNKNOWN,
                    f"PowerShell could not read executable path for process {process_id}",
                )
            line = executable_path.strip()
            if "\x00" in line or not os.path.isabs(line):
                return ProcessProbe(
                    ProcessProbeState.UNKNOWN,
                    f"PowerShell returned unreliable executable path: {line}",
                )
            normalized = os.path.normcase(os.path.normpath(line))
            if normalized == expected:
                return ProcessProbe(
                    ProcessProbeState.RUNNING,
                    f"matching engine executable path for process {process_id}: {line}",
                    Path(line),
                )
        return ProcessProbe(
            ProcessProbeState.SAFE,
            "no process matched the expected engine executable path",
        )

    def external_running(self) -> bool:
        probe = self.probe_external_running()
        return probe.state in (ProcessProbeState.RUNNING, ProcessProbeState.UNKNOWN)

    def validate_ready(self) -> int:
        if not self.paths.engine_exe.is_file():
            raise EngineError(f"下载引擎不存在：{self.paths.engine_exe}")
        active = read_json(self.paths.active_settings)
        if active.get("run_command") != BATCH_RUN_COMMAND:
            raise EngineError(
                f'正式 settings.json 的 run_command 必须为 "{BATCH_RUN_COMMAND}"。'
            )
        accounts = active.get("accounts_urls")
        if not isinstance(accounts, list):
            raise EngineError("正式 settings.json 缺少 accounts_urls。")
        selected_accounts = sum(
            1
            for account in accounts
            if isinstance(account, dict)
            and account.get("enable", True)
            and str(account.get("url", "")).strip()
        )
        if selected_accounts < 1:
            raise EngineError("正式 settings.json 没有启用且 URL 有效的账号。")
        return selected_accounts

    def start(
        self,
        *,
        pause_after_exit: bool = False,
        task_template: Path | None = None,
        runtime_options: dict | None = None,
        resume_service=None,
    ) -> EngineRun:
        if self.external_running():
            raise EngineError("下载引擎已经在运行。")
        display_template = (
            task_template.name if task_template else "current settings.json"
        )
        options = runtime_options or {}
        batch_accounts = options.get("batch_accounts", self.config.batch_accounts)
        rest_seconds = options.get("rest_seconds", self.config.rest_seconds)
        process = None
        activated = False
        task_log = self.paths.download_task_logs / f"DownloadTask_{datetime.now():%Y-%m-%d_%H-%M-%S-%f}.log"
        check_launch_cancelled()
        with critical_section(self.paths.lock_file):
            check_launch_cancelled()
            if self.external_running():
                raise EngineError("下载引擎已经在运行。")
            engine_mutex = _WindowsEngineMutex.acquire(self.paths.engine_exe)
            try:
                if not self.paths.engine_exe.is_file():
                    raise EngineError(f"Engine is missing: {self.paths.engine_exe}")
                if resume_service is not None:
                    configuration, options = resume_service.resume_inputs_locked(read_json(self.paths.master_settings))
                    try:
                        validate_active(configuration, "续跑")
                    except TaskDateError as exc:
                        raise EngineError(str(exc)) from exc
                    batch_accounts = options.get("batch_accounts", self.config.batch_accounts)
                    rest_seconds = options.get("rest_seconds", self.config.rest_seconds)
                    ctx = resume_service.context
                    # A durable intent exists before any active-file replacement.
                    activated = True
                    resume_service.activation.activate_locked(ctx.baseline.snapshot_id,
                        ctx.confirmed.resume_run_id, ctx.current_template_id, configuration)
                if type(batch_accounts) is not int or batch_accounts < 1 or type(rest_seconds) is not int or rest_seconds < 0:
                    raise EngineError("INVALID_RUNTIME_OPTIONS")
                active = read_json(self.paths.active_settings)
                if active.get("run_command") != BATCH_RUN_COMMAND:
                    raise EngineError(
                        f"settings.json run_command must be '{BATCH_RUN_COMMAND}'."
                    )
                try:
                    planned_accounts = freeze_planned_accounts(active)
                    validate_active(active, display_template)
                except (SummaryInputError, TaskDateError) as exc:
                    raise EngineError(str(exc)) from exc
                native_log_dir = self.paths.volume / "Log"
                native_log_snapshot = snapshot_native_logs(native_log_dir)
                selected_accounts = len(planned_accounts)
                snapshot = self.backup.create_critical_snapshot(
                    "BeforeDownload",
                    {
                        "task_template": display_template,
                        "selected_accounts": selected_accounts,
                        "batch_accounts": batch_accounts,
                        "rest_seconds": rest_seconds,
                        "run_command": BATCH_RUN_COMMAND,
                        "pause_after_exit": pause_after_exit,
                    },
                    keep_latest=5,
                )
                env = os.environ.copy()
                env["DOUK_ACCOUNT_BATCH_SIZE"] = str(batch_accounts)
                env["DOUK_ACCOUNT_REST_SECONDS"] = str(rest_seconds)
                env["DOUK_MANAGER_BACKUP"] = str(snapshot)
                creationflags = 0
                command = [str(self.paths.engine_exe)]
                popen_options = {}
                completion_marker: Path | None = None
                review_control: Path | None = None
                if os.name == "nt":
                    creationflags = (
                        subprocess.CREATE_NEW_CONSOLE
                        | subprocess.CREATE_NEW_PROCESS_GROUP
                    )
                    # Always use the small wrapper on Windows.  It writes a
                    # marker immediately after main.exe exits and then waits
                    # for a key.  The manager can therefore decide at runtime
                    # whether the black window should remain visible.
                    wrapper_stamp = f"download_{datetime.now():%Y%m%d_%H%M%S_%f}"
                    completion_marker = (
                        self.paths.data
                        / "RunWrappers"
                        / f"{wrapper_stamp}.exit"
                    )
                    review_control = (
                        self.paths.data / "RunWrappers" / f"{wrapper_stamp}.review"
                    )
                    self._write_result_review_control(
                        review_control, pause_after_exit
                    )
                    command = [
                        "cmd.exe",
                        "/d",
                        "/c",
                        str(
                            self._write_pause_wrapper(
                                completion_marker, review_control
                            )
                        ),
                    ]
                    popen_options = engine_mutex.popen_options()
                check_launch_cancelled()
                try:
                    process = subprocess.Popen(
                        command,
                        cwd=str(self.paths.engine_root),
                        env=env,
                        creationflags=creationflags,
                        **popen_options,
                    )
                    started_at = datetime.now()
                    # Retain ownership before subsequent logging/event IO can fail.
                    self.current = EngineRun(process=process, started_at=started_at, task_log=task_log,
                        started_tick=time.monotonic(),
                        planned_accounts=planned_accounts, native_log_snapshot=native_log_snapshot,
                        native_log_dir=native_log_dir, mode=ENGINE_MODE_BATCH,
                        pause_after_exit=pause_after_exit, task_template=display_template,
                        completion_marker=completion_marker, review_control=review_control)
                    if resume_service is not None:
                        self.current.resume_snapshot_id = ctx.baseline.snapshot_id
                        self.current.resume_run_id = ctx.confirmed.resume_run_id
                        ctx.run = self.current
                except OSError as exc:
                    raise EngineError(f"无法启动下载引擎：{exc}") from exc
            except Exception as exc:
                if activated and process is None:
                    resume_service.activation.recover_locked(engine_safe=True)
                if isinstance(exc, OSError):
                    raise EngineError(f"无法准备下载引擎启动：{exc}") from exc
                raise
            finally:
                engine_mutex.close()
        task_log.write_text(
            format_information(
                "Started",
                "Log scope: one downloader process",
                f"Task template: {display_template}",
                f"Engine: {self.paths.engine_exe}",
                f"Active settings: {self.paths.active_settings}",
                f"run_command: {BATCH_RUN_COMMAND}",
                f"Selected accounts: {selected_accounts}",
                f"Pause every accounts: {batch_accounts}",
                f"Pause seconds: {rest_seconds}",
                f"Pause after exit: {pause_after_exit}",
                f"Backup: {snapshot}",
                at=started_at,
                merge=True,
                include_date=True,
            )
            + "\n",
            encoding="utf-8",
        )
        return self.current

    def _snapshot_stop_probe(self, run: EngineRun) -> ProcessProbe:
        if self.current is not run or run.mode != ENGINE_MODE_BATCH:
            return ProcessProbe(ProcessProbeState.UNKNOWN, "snapshot run is not owned")
        if run.running:
            return ProcessProbe(ProcessProbeState.RUNNING, "download wrapper is still running")
        probe = self.probe_external_running()
        if self.current is not run:
            return ProcessProbe(ProcessProbeState.UNKNOWN, "snapshot run ownership changed during probe")
        return probe

    def snapshot_run_stopped(self, run: EngineRun) -> bool:
        """A wrapper exit alone does not prove that the engine stopped."""
        return self._snapshot_stop_probe(run).state is ProcessProbeState.SAFE

    def confirm_snapshot_stop(self, run: EngineRun) -> ProcessProbe:
        """Recheck an exited wrapper in the archive worker without stopping it again."""
        probe = self._snapshot_stop_probe(run)
        for delay in (0.15, 0.5):
            if probe.state is ProcessProbeState.SAFE or self.current is not run or run.running:
                break
            time.sleep(delay)
            probe = self._snapshot_stop_probe(run)
        return probe

    def stop_for_snapshot(self, run: EngineRun, *, timeout: float = 15.0) -> bool:
        if self.current is not run or run.mode != ENGINE_MODE_BATCH:
            raise EngineError("SNAPSHOT_RUN_NOT_OWNED")
        if run.running:
            self._terminate_process_tree(run.process, timeout=timeout, force=True)
        return self.snapshot_run_stopped(run)

    def start_monitor(self) -> EngineRun:
        """Launch the downloader's clipboard monitoring menu (run_command=6)."""

        if self.external_running():
            raise EngineError("下载引擎已经在运行，不能同时启动后台监听。")
        with critical_section(self.paths.lock_file):
            if self.external_running():
                raise EngineError("下载引擎已经在运行，不能同时启动后台监听。")
            if not self.paths.engine_exe.is_file():
                raise EngineError(f"下载引擎不存在：{self.paths.engine_exe}")
            engine_mutex = _WindowsEngineMutex.acquire(self.paths.engine_exe)
            try:
                self._set_run_command(MONITOR_RUN_COMMAND)
                creationflags = 0
                popen_options = {}
                if os.name == "nt":
                    creationflags = (
                        subprocess.CREATE_NEW_CONSOLE
                        | subprocess.CREATE_NEW_PROCESS_GROUP
                    )
                    popen_options = engine_mutex.popen_options()
                process = subprocess.Popen(
                    [str(self.paths.engine_exe)],
                    cwd=str(self.paths.engine_root),
                    env=os.environ.copy(),
                    creationflags=creationflags,
                    **popen_options,
                )
            except Exception as exc:
                # Do not leave the official settings in menu 6 when launch or
                # the atomic JSON write fails.  Best-effort restoration is
                # deliberately attempted before the error is surfaced.
                try:
                    self._set_run_command(BATCH_RUN_COMMAND)
                except Exception:
                    pass
                if isinstance(exc, EngineError):
                    raise
                raise EngineError(f"无法启动下载后台监听：{exc}") from exc
            finally:
                engine_mutex.close()

        started_at = datetime.now()
        task_log = (
            self.paths.download_task_logs
            / f"DownloadTask_{started_at:%Y-%m-%d_%H-%M-%S-%f}.log"
        )
        pending_run = EngineRun(
            process=process,
            started_at=started_at,
            task_log=task_log,
            planned_accounts=(),
            native_log_snapshot=(),
            native_log_dir=self.paths.volume / "Log",
            mode=ENGINE_MODE_MONITOR,
            task_template="后台剪贴板监听",
        )
        try:
            task_log.write_text(
                format_information(
                    "Started",
                    "Log scope: one downloader clipboard monitor process",
                    "Task template: 后台剪贴板监听",
                    f"Engine: {self.paths.engine_exe}",
                    f"Active settings: {self.paths.active_settings}",
                    f"run_command: {MONITOR_RUN_COMMAND}",
                    "Startup critical snapshot: already handled by manager startup",
                    at=started_at,
                    merge=True,
                    include_date=True,
                )
                + "\n",
                encoding="utf-8",
            )
            self.current = pending_run
        except Exception as exc:
            self.current = None
            try:
                self._request_monitor_stop(pending_run, timeout=15.0)
            except EngineError as cleanup_exc:
                raise EngineError(
                    "后台监听启动收尾失败，且新进程尚未确认退出；run_command 未恢复。"
                ) from cleanup_exc
            if self.external_running():
                raise EngineError(
                    "后台监听启动收尾失败，且仍检测到下载进程；run_command 未恢复。"
                ) from exc
            try:
                with critical_section(self.paths.lock_file):
                    if self.external_running():
                        raise EngineError(
                            "后台监听启动收尾失败，且仍检测到下载进程；run_command 未恢复。"
                        )
                    self._set_run_command(BATCH_RUN_COMMAND)
            except Exception as restore_exc:
                raise EngineError(
                    "后台监听启动失败，新进程已退出但 run_command 恢复失败。"
                ) from restore_exc
            raise EngineError(f"无法完成下载后台监听启动：{exc}") from exc
        return self.current

    def stop_monitor(self, *, timeout: float = 15.0) -> Path | None:
        run = self.current
        if run is not None and run.mode != ENGINE_MODE_MONITOR and run.running:
            raise EngineError("当前运行的是账号批量下载，不是后台监听。")
        if run is not None and run.running:
            self._request_monitor_stop(run, timeout=timeout)
        deadline = time.monotonic() + timeout
        while self.external_running() and time.monotonic() < deadline:
            time.sleep(0.1)
        if self.external_running():
            raise EngineError(
                "后台监听进程仍在运行，未恢复 run_command；请稍后重试或关闭监听窗口。"
            )
        with critical_section(self.paths.lock_file):
            changed = self._set_run_command(BATCH_RUN_COMMAND)
        if run is not None:
            with run.task_log.open("a", encoding="utf-8") as handle:
                handle.write(
                    format_information(
                        "Stopped",
                        f"run_command restored: {BATCH_RUN_COMMAND}",
                        merge=True,
                        include_date=True,
                    )
                    + "\n"
                )
        self.current = None
        return self.paths.active_settings if changed else None

    def dismiss_result_review(self, run: EngineRun, *, timeout: float = 5.0) -> None:
        """Close only the completed download wrapper and its console tree."""

        if run.completion_marker is None:
            return
        self._terminate_process_tree(run.process, timeout=timeout, force=True)

    def set_result_review(self, run: EngineRun, enabled: bool) -> None:
        """Persist the live result-review choice for the Windows wrapper."""

        run.pause_after_exit = bool(enabled)
        if run.review_control is not None:
            self._write_result_review_control(run.review_control, enabled)

    def cancel_batch(self, run: EngineRun | None = None, *, timeout: float = 15.0) -> Path:
        """Cancel the current manager-owned batch process tree.

        This is intentionally separate from queue pause: cancellation ends the
        current downloader process and the GUI discards every pending template.
        It never deletes a task template, result log, settings file or database.
        """

        target = run or self.current
        if target is None or target.mode != ENGINE_MODE_BATCH:
            raise EngineError("当前没有可取消的账号批量下载任务。")
        resuming = isinstance(getattr(target, "resume_run_id", None), str) and bool(target.resume_run_id)
        if target.running:
            if resuming:
                if self.current is not target:
                    raise EngineError("SNAPSHOT_RUN_NOT_OWNED")
                # Stop the tree while the wrapper PID still identifies its children.
                self._terminate_process_tree(target.process, timeout=timeout, force=True)
            elif _is_windows():
                try:
                    target.process.send_signal(signal.CTRL_BREAK_EVENT)
                    target.process.wait(timeout=min(2.0, timeout))
                except (AttributeError, OSError, ValueError, subprocess.TimeoutExpired):
                    self._terminate_process_tree(
                        target.process, timeout=max(1.0, timeout - 2.0), force=True
                    )
            else:
                self._terminate_process_tree(target.process, timeout=timeout, force=True)
        try:
            with target.task_log.open("a", encoding="utf-8") as handle:
                handle.write(
                    format_information(
                        "Cancelled",
                        "User cancelled the current batch and all pending manager queue tasks",
                        merge=True,
                        include_date=True,
                    )
                    + "\n"
                )
        finally:
            if self.current is target and not resuming:
                self.current = None
        return target.task_log

    def detect_interruption(self, run: EngineRun) -> bool:
        """Detect an explicit user-stop line in the native log delta.

        The manager still waits for the wrapper process to exit before it
        parses the final summary.  This lightweight probe only makes the
        native interruption evidence visible while that exit is pending; it
        never treats a generic retry/warning as a user cancellation.
        """

        if run.mode != ENGINE_MODE_BATCH:
            return False
        if run._stop_probe is None:
            run._stop_probe = InterruptionProbe(run.native_log_snapshot)
        return run._stop_probe.scan(run.native_log_dir, self._EXPLICIT_INTERRUPTION_MARKERS)

    def _read_live_log(self, run: EngineRun) -> bool:
        if run._progress_released:
            return False
        detected = run.interruption_detected or self.detect_interruption(run)
        self.sample_download_progress(run)
        return detected

    def poll_live_log(self, run: EngineRun) -> bool:
        """Consume only completed work. Coalesce ticks during a slow read."""
        previous = run._live_read
        detected = False
        if previous is not None:
            if not previous.done():
                return False
            run._live_read = None
            detected = previous.result()
        if not run._progress_released and not (detected and not run.interruption_detected):
            run._live_read = self._live_reader.submit(self._read_live_log, run)
        return detected

    def sample_download_progress(self, run: EngineRun, *, drain=False) -> DownloadProgressSnapshot | None:
        if run.mode != ENGINE_MODE_BATCH:
            return None
        if run._progress_released:
            return run._progress_snapshot
        if not run._progress_lock.acquire(blocking=drain):
            return run._progress_snapshot
        try:
            if run._progress_sampler is None:
                run._progress_sampler = ProgressSampler(
                    run, batch_size=self.config.batch_accounts, rest_seconds=self.config.rest_seconds
                )
            run._progress_snapshot = run._progress_sampler.sample(
                drain=drain, interrupted=run.interruption_detected,
                exited=run.engine_exit_code is not None or not run.running,
            )
            return run._progress_snapshot
        finally:
            if run._progress_released and run._progress_sampler is not None:
                run._progress_sampler.close()
            run._progress_lock.release()

    def release_download_progress(self, run: EngineRun) -> None:
        run._progress_released = True
        if run._progress_lock.acquire(blocking=False):
            try:
                if run._progress_sampler is not None:
                    run._progress_sampler.close()
            finally:
                run._progress_lock.release()

    def recover_batch_command_if_idle(self) -> bool:
        """Repair a stale run_command=6 left by an earlier abnormal exit."""

        if self.external_running() or not self.paths.active_settings.is_file():
            return False
        active = read_json(self.paths.active_settings)
        if active.get("run_command") != MONITOR_RUN_COMMAND:
            return False
        with critical_section(self.paths.lock_file):
            if self.external_running():
                return False
            self._set_run_command(BATCH_RUN_COMMAND)
        return True

    def _set_run_command(self, command: str) -> bool:
        active = read_json(self.paths.active_settings)
        if active.get("run_command") == command:
            return False
        active["run_command"] = command
        write_json_atomic(self.paths.active_settings, active)
        return True

    def summarize_finished_run(
        self, run: EngineRun, exit_code: int | None, ended_at: datetime
    ) -> DownloadSummary:
        with run._summary_lock:
            if run._summary_result is not None:
                return run._summary_result
            if run._summary_write_error is not None:
                raise run._summary_write_error

            located = None
            # A console close can return before the downloader flushes its
            # final native-log bytes.  Retry only the “not found yet” case,
            # and extend the observation end time on each attempt so the
            # freshly-written file is not rejected by its mtime window.
            retry_delays = (0.0, 0.15, 0.5, 1.0)
            for attempt, delay in enumerate(retry_delays):
                if delay:
                    time.sleep(delay)
                observation_end = max(ended_at, datetime.now())
                located = locate_native_logs(
                    run.native_log_snapshot,
                    run.native_log_dir,
                    run.started_at,
                    observation_end,
                    len(run.planned_accounts),
                    run.planned_accounts,
                )
                if (
                    located.reliable
                    or "未找到" not in located.reason
                    or attempt == len(retry_delays) - 1
                ):
                    break
            assert located is not None
            # No UI wait. Account for the last poll even if the wrapper exited
            # between ticks, then inspect any remaining bytes before final drain.
            try:
                pending = run._live_read
                if pending is not None and pending.result():
                    run.interruption_detected = True
                if not run.interruption_detected:
                    run.interruption_detected = self.detect_interruption(run)
            except Exception:
                # The best-effort live hint must never prevent the authoritative summary.
                import logging
                logging.getLogger(__name__).exception("下载结束时读取中断提示失败")
            self.sample_download_progress(run, drain=True)
            summary = parse_download_summary(run.planned_accounts, located, exit_code)
            block = format_summary_for_task_log(summary, ended_at)
            try:
                with run.task_log.open("a", encoding="utf-8", newline="") as handle:
                    handle.write("\n" + block)
            except (OSError, UnicodeError) as exc:
                error = SummaryWriteError("无法将账号汇总写入现有任务日志。")
                run._summary_write_error = error
                raise error from exc
            run._summary_result = summary
            return summary

    def analyse_run_logs(
        self,
        run_id: str,
        *,
        context=None,
        segments=None,
        located_reason: str = "",
    ) -> LogStats:
        """Analyse one already-located run without scanning the native-log directory."""

        if self.external_running():
            raise EngineError("下载引擎运行中或状态无法确认，不能分析原生日志。")
        current = self.current
        if segments is None:
            if current is None or _log_stats_scope(current.task_log) != str(run_id):
                raise EngineError("没有可分析的已完成下载任务。")
            summary = current._summary_result
            if summary is None:
                raise EngineError("下载账号汇总尚未完成，不能分析原生日志。")
            segments = summary.located.segments
            located_reason = summary.located.reason
        stats = analyse_segments(tuple(segments), context=context)
        self._log_stats_results[str(run_id)] = (stats, located_reason)
        return stats

    def export_diagnostic_report(self, run_id: str, *, context=None) -> Path:
        """Render cached whitelist statistics and atomically write a clean report."""

        if context is not None:
            context.raise_if_cancelled()
        cached = self._log_stats_results.get(str(run_id))
        if cached is None:
            raise EngineError("没有可导出的日志统计结果。")
        stats, located_reason = cached
        text = render_report(stats, located_reason=located_reason)
        check = self_check_text(text)
        if not check.clean:
            raise LogStatsLeakError(check)
        if context is not None:
            context.raise_if_cancelled()

        directory = self.paths.logs / "Diagnostics"
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{datetime.now():%Y-%m-%d_%H-%M-%S-%f}-diagnostic"
        target = directory / f"{stem}.txt"
        counter = 1
        while target.exists():
            target = directory / f"{stem}-{counter}.txt"
            counter += 1
        temporary = directory / f".{target.name}.{os.getpid()}.tmp"
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            if context is not None:
                context.raise_if_cancelled()
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return target

    def export_diagnostic_reports(
        self, run_id: str, *, context=None
    ) -> tuple[Path, Path]:
        """Export a Chinese/English report pair from cached statistics."""

        if context is not None:
            context.raise_if_cancelled()
        cached = self._log_stats_results.get(str(run_id))
        if cached is None:
            raise EngineError("没有可导出的日志统计结果。")
        stats, located_reason = cached
        reports = (
            ("zh-CN", render_report(stats, located_reason=located_reason, language="zh-CN")),
            ("en", render_report(stats, located_reason=located_reason, language="en")),
        )
        for _language, text in reports:
            check = self_check_text(text)
            if not check.clean:
                raise LogStatsLeakError(check)
        if context is not None:
            context.raise_if_cancelled()

        directory = self.paths.logs / "Diagnostics"
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{datetime.now():%Y-%m-%d_%H-%M-%S-%f}-diagnostic"
        counter = 0
        while True:
            unique_stem = stem if counter == 0 else f"{stem}-{counter}"
            targets = tuple(
                directory / f"{unique_stem}-{language}.txt"
                for language, _text in reports
            )
            if not any(target.exists() for target in targets):
                break
            counter += 1

        temporaries = tuple(
            directory / f".{target.name}.{os.getpid()}.tmp" for target in targets
        )
        created_temporaries: list[Path] = []
        finalised_targets: list[Path] = []
        try:
            for (_language, text), temporary in zip(
                reports, temporaries, strict=True
            ):
                with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                    created_temporaries.append(temporary)
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
            if context is not None:
                context.raise_if_cancelled()
            for temporary, target in zip(temporaries, targets, strict=True):
                os.replace(temporary, target)
                finalised_targets.append(target)
        except BaseException:
            for temporary in created_temporaries:
                temporary.unlink(missing_ok=True)
            for target in finalised_targets:
                target.unlink(missing_ok=True)
            raise
        chinese_target, english_target = targets
        return chinese_target, english_target

    def _request_monitor_stop(self, run: EngineRun, *, timeout: float) -> None:
        """Stop monitor gracefully, using its documented clipboard sentinel."""

        previous_clipboard: str | None = None
        clipboard_changed = False
        try:
            if _is_windows():
                # The downloader documents clipboard text ``close`` as the
                # monitor stop command.  It returns from the monitor to the
                # outer menu, so a second stage must also close that menu and
                # its console process.
                previous_clipboard = _get_windows_clipboard_text()
                _set_windows_clipboard_text("close")
                clipboard_changed = True
                # The original listener checks the clipboard once per second,
                # then returns to its interactive outer menu.  Do not replace
                # the console's stdin with a pipe: the packaged downloader
                # expects a real console input handle and can otherwise exit
                # immediately after launch.  Give ``close`` time to stop the
                # listener, then close only this manager-owned process tree.
                try:
                    run.process.wait(timeout=min(2.5, timeout))
                    return
                except subprocess.TimeoutExpired:
                    # At this point the documented ``close`` command has had
                    # more than two clipboard polling intervals to return the
                    # downloader to its idle main menu.  Do not leave that
                    # menu waiting on console input: close only the process
                    # tree that this manager launched.
                    self._terminate_process_tree(
                        run.process,
                        timeout=min(3.0, max(1.0, timeout - 2.5)),
                        force=True,
                    )
            else:
                run.process.terminate()
                run.process.wait(timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            raise EngineError(
                "后台监听尚未正常停止；已尝试剪贴板 close 并关闭该管理器启动的"
                "下载器进程树，请检查监听窗口后重试。"
            ) from exc
        finally:
            if _is_windows() and clipboard_changed:
                try:
                    _set_windows_clipboard_text(previous_clipboard or "")
                except OSError:
                    pass

    def _terminate_process_tree(
        self,
        process: subprocess.Popen,
        *,
        timeout: float,
        force: bool,
    ) -> None:
        """Terminate only one manager-owned process tree and wait for exit."""

        if process.poll() is not None:
            return
        if _is_windows():
            command = ["taskkill", "/PID", str(process.pid), "/T"]
            if force:
                command.append("/F")
            try:
                subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=max(1.0, timeout),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                process.terminate()
        else:
            process.terminate()
        try:
            process.wait(timeout=max(1.0, timeout))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3.0)

    @staticmethod
    def _write_result_review_control(path: Path, enabled: bool) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text("1\n" if enabled else "0\n", encoding="ascii")
        os.replace(temporary, path)

    def _write_pause_wrapper(
        self,
        completion_marker: Path | None = None,
        review_control: Path | None = None,
    ) -> Path:
        """Create an ASCII launcher whose wait state follows a control file."""

        wrapper_dir = self.paths.data / "RunWrappers"
        wrapper_dir.mkdir(parents=True, exist_ok=True)
        wrapper_path = wrapper_dir / "run_downloader_and_pause.cmd"
        engine_path = str(self.paths.engine_exe).replace("%", "%%")
        lines = [
                "@echo off",
                f'call "{engine_path}"',
                'set "DOUK_ENGINE_EXIT=%ERRORLEVEL%"',
        ]
        if completion_marker is not None:
            marker_path = str(completion_marker).replace("%", "%%")
            lines.append(f'>"{marker_path}" echo %DOUK_ENGINE_EXIT%')
        if review_control is not None:
            control_path = str(review_control).replace("%", "%%")
            lines.extend(
                (
                    'set "DOUK_RESULT_REVIEW=0"',
                    f'if exist "{control_path}" set /p DOUK_RESULT_REVIEW=<"{control_path}"',
                    'if "%DOUK_RESULT_REVIEW%"=="1" (',
                    "  echo.",
                    "  echo ============================================================",
                    "  echo DouK-Downloader finished. Exit code: %DOUK_ENGINE_EXIT%",
                    "  echo Review the download, skip and failure statistics above.",
                    "  echo Press any key to close this window...",
                    "  pause >nul",
                    ")",
                )
            )
        lines.extend(("exit /b %DOUK_ENGINE_EXIT%", ""))
        content = "\r\n".join(lines)
        temporary = wrapper_path.with_suffix(".tmp")
        temporary.write_text(content, encoding="ascii", newline="")
        os.replace(temporary, wrapper_path)
        return wrapper_path


class _SecurityAttributes(ctypes.Structure):
    _fields_ = (
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    )


def _is_windows() -> bool:
    return os.name == "nt"


def _get_windows_clipboard_text() -> str | None:
    if os.name != "nt":
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _set_windows_clipboard_text(value: str) -> None:
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    if not user32.OpenClipboard(None):
        raise OSError("无法打开 Windows 剪贴板")
    handle = None
    try:
        encoded = (value + "\x00").encode("utf-16-le")
        handle = kernel32.GlobalAlloc(0x0002, len(encoded))  # GMEM_MOVEABLE
        if not handle:
            raise OSError("无法分配剪贴板内存")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise OSError("无法锁定剪贴板内存")
        try:
            ctypes.memmove(pointer, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(handle)
        user32.EmptyClipboard()
        if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
            raise OSError("无法写入 Windows 剪贴板")
        handle = None  # ownership transferred to the clipboard
    finally:
        if handle:
            kernel32.GlobalFree(handle)
        user32.CloseClipboard()


class _WindowsEngineMutex:
    ERROR_ALREADY_EXISTS = 183

    def __init__(self, handle: int | None = None) -> None:
        self.handle = handle

    @classmethod
    def acquire(cls, engine_exe: Path) -> "_WindowsEngineMutex":
        if os.name != "nt":
            return cls()
        handle, already_exists = _create_windows_mutex(engine_exe, inheritable=True)
        if not handle:
            raise EngineError("无法创建下载引擎单实例互斥对象。")
        if already_exists:
            _close_windows_handle(handle)
            raise EngineError("下载引擎已经在运行。")
        return cls(handle)

    def popen_options(self) -> dict:
        if self.handle is None:
            return {}
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {"handle_list": [self.handle]}
        return {"startupinfo": startupinfo, "close_fds": True}

    def close(self) -> None:
        if self.handle is not None:
            _close_windows_handle(self.handle)
            self.handle = None


def _engine_mutex_name(engine_exe: Path) -> str:
    normalized = os.path.normcase(os.path.normpath(str(engine_exe.resolve())))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"Local\\DouKManager.Engine.{digest}"


def _create_windows_mutex(
    engine_exe: Path, *, inheritable: bool
) -> tuple[int | None, bool]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (
        ctypes.POINTER(_SecurityAttributes),
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    attributes = _SecurityAttributes(
        ctypes.sizeof(_SecurityAttributes), None, bool(inheritable)
    )
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(
        ctypes.byref(attributes) if inheritable else None,
        False,
        _engine_mutex_name(engine_exe),
    )
    return handle, ctypes.get_last_error() == _WindowsEngineMutex.ERROR_ALREADY_EXISTS


def _close_windows_handle(handle: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


def _windows_engine_mutex_exists(engine_exe: Path) -> bool:
    if os.name != "nt":
        return False
    handle, already_exists = _create_windows_mutex(engine_exe, inheritable=False)
    if handle:
        _close_windows_handle(handle)
    return already_exists
