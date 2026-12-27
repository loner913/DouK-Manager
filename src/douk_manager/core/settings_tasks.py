from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from douk_manager.operation import OperationContext, OperationProgress

from douk_manager.config import ManagedPaths
from douk_manager.core.backup import BackupService
from douk_manager.core.task_dates import TaskDateError, custom_start, date_groups, validate_active
from douk_manager.core.json_store import read_json, write_json_atomic
from douk_manager.core.locks import critical_section
from douk_manager.core.selector import Selection, compact_numbers, parse_selection, split_batches
from douk_manager.core.result_history import (
    PrivateReferenceDecision,
    RecentPrivateMatch,
)


class SettingsTaskError(RuntimeError):
    pass


@dataclass(frozen=True)
class EarliestRule:
    change: bool
    value: Any = None

    @classmethod
    def keep(cls) -> "EarliestRule":
        return cls(False, None)

    @classmethod
    def empty(cls) -> "EarliestRule":
        return cls(True, "")

    @classmethod
    def from_text(cls, text: str) -> "EarliestRule":
        try:
            return cls(True, custom_start(text))
        except TaskDateError as exc:
            raise SettingsTaskError(str(exc)) from exc


@dataclass(frozen=True)
class SelectionPreview:
    selection: Selection
    total_positions: int
    selected_positions: int
    selected_valid_urls: int
    selected_blank_urls: int
    unselected_positions: int
    compact: str
    dates: tuple[str, ...] = ()


@dataclass(frozen=True)
class GeneratedTask:
    task_path: Path
    preview: SelectionPreview
    active_path: Path | None = None
    backup_path: Path | None = None


@dataclass(frozen=True)
class ActivatedTask:
    active_path: Path
    vetoed_numbers: tuple[int, ...]
    backup_path: Path

    def __fspath__(self) -> str:
        return str(self.active_path)

    def __str__(self) -> str:
        return str(self.active_path)


@dataclass(frozen=True)
class SmartSelectionPreview:
    requested: SelectionPreview
    effective: SelectionPreview | None
    private_matches: tuple[RecentPrivateMatch, ...]
    validity_days: int
    decisions: tuple[PrivateReferenceDecision, ...] = ()

    @property
    def skipped_numbers(self) -> tuple[int, ...]:
        return tuple(match.a_number for match in self.private_matches)

    @property
    def included_numbers(self) -> tuple[int, ...]:
        excluded = set(self.skipped_numbers)
        return tuple(
            number for number in self.requested.selection.numbers if number not in excluded
        )


@dataclass(frozen=True)
class MasterEarliestPreview:
    expression: str
    requested_numbers: tuple[int, ...]
    changed_numbers: tuple[int, ...]
    unchanged_numbers: tuple[int, ...]
    enabled_numbers: tuple[int, ...]
    disabled_numbers: tuple[int, ...]
    valid_url_numbers: tuple[int, ...]
    blank_url_numbers: tuple[int, ...]
    before_values: tuple[tuple[Any, int], ...]
    after_value: Any
    master_total: int
    master_content_hash: str
    change: bool
    dates: tuple[str, ...] = ()


@dataclass(frozen=True)
class MasterEarliestResult:
    preview: MasterEarliestPreview
    backup_path: Path | None
    master_sha256_before: str
    master_sha256_after: str


def _json_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _verify_earliest_document(before, expected, actual, changed_numbers) -> None:
    if _json_value(actual) != _json_value(expected):
        raise SettingsTaskError("主档复读校验失败：写入结果与预览目标不一致。")
    old_accounts = before['accounts_urls']
    new_accounts = actual['accounts_urls']
    if len(old_accounts) != len(new_accounts):
        raise SettingsTaskError("主档安全检查失败：账号数组长度变化。")
    changed = set(changed_numbers)
    for number, (old, new) in enumerate(zip(old_accounts, new_accounts), 1):
        old_other = {key: value for key, value in old.items() if key != 'earliest'}
        new_other = {key: value for key, value in new.items() if key != 'earliest'}
        if _json_value(old_other) != _json_value(new_other):
            raise SettingsTaskError(f"主档安全检查失败：A{number}的enable/url或其他字段变化。")
        if number not in changed and _json_value(old) != _json_value(new):
            raise SettingsTaskError(f"主档安全检查失败：A{number}不在变更范围。")


class SettingsTaskService:
    def __init__(self, paths: ManagedPaths, backup: BackupService) -> None:
        self.paths = paths
        self.backup = backup

    def load_master(self) -> dict[str, Any]:
        document = read_json(self.paths.master_settings)
        self._accounts(document, "settings_master.json")
        return document

    def _read_master_earliest(self) -> tuple[dict[str, Any], str]:
        try:
            raw = self.paths.master_settings.read_bytes()
            document = json.loads(raw.decode('utf-8-sig'))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SettingsTaskError(f"无法读取主档：{exc}") from exc
        if not isinstance(document, dict):
            raise SettingsTaskError("settings_master.json顶层必须是对象。")
        self._accounts(document, 'settings_master.json')
        return document, hashlib.sha256(raw).hexdigest().upper()

    def master_account_count(self) -> int:
        document, _digest = self._read_master_earliest()
        return len(document['accounts_urls'])

    def _master_earliest_preview(self, document, digest, expression, rule) -> MasterEarliestPreview:
        if not isinstance(rule, EarliestRule):
            raise SettingsTaskError("earliest处理规则无效。")
        accounts = self._accounts(document, 'settings_master.json')
        selection = parse_selection(expression, len(accounts))
        dates = self.preview_dates(document, selection.numbers, rule, "主档")
        changed = tuple(number for number in selection.numbers if rule.change
                        and _json_value(accounts[number - 1].get('earliest')) != _json_value(rule.value))
        changed_set = set(changed)
        before: dict[str, tuple[Any, int]] = {}
        for number in changed:
            value = accounts[number - 1].get('earliest')
            key = _json_value(value)
            old = before.get(key, (copy.deepcopy(value), 0))
            before[key] = (old[0], old[1] + 1)
        return MasterEarliestPreview(
            expression=selection.normalized, requested_numbers=selection.numbers,
            changed_numbers=changed,
            unchanged_numbers=tuple(n for n in selection.numbers if n not in changed_set),
            enabled_numbers=tuple(n for n in changed if bool(accounts[n - 1].get('enable', True))),
            disabled_numbers=tuple(n for n in changed if not bool(accounts[n - 1].get('enable', True))),
            valid_url_numbers=tuple(n for n in changed if str(accounts[n - 1].get('url', '')).strip()),
            blank_url_numbers=tuple(n for n in changed if not str(accounts[n - 1].get('url', '')).strip()),
            before_values=tuple(before.values()), after_value=copy.deepcopy(rule.value),
            master_total=len(accounts), master_content_hash=digest, change=rule.change,
            dates=dates,
        )

    def preview_master_earliest(self, expression: str, rule: EarliestRule) -> MasterEarliestPreview:
        document, digest = self._read_master_earliest()
        return self._master_earliest_preview(document, digest, expression, rule)

    def persist_master_earliest(
        self, expression: str, rule: EarliestRule, *, expected_master_hash: str,
        context: OperationContext | None = None,
    ) -> MasterEarliestResult:
        if context is not None:
            context.raise_if_cancelled()
        with critical_section(self.paths.lock_file):
            if context is not None:
                context.raise_if_cancelled()
            document, digest = self._read_master_earliest()
            if not expected_master_hash or digest != expected_master_hash.upper():
                raise SettingsTaskError("主档在预览后已变化，请重新预览后再写入。")
            preview = self._master_earliest_preview(document, digest, expression, rule)
            if not preview.changed_numbers:
                return MasterEarliestResult(preview, None, digest, digest)
            expected = copy.deepcopy(document)
            for number in preview.changed_numbers:
                expected['accounts_urls'][number - 1]['earliest'] = copy.deepcopy(rule.value)
            _verify_earliest_document(document, expected, expected, preview.changed_numbers)
            if context is not None:
                context.report_progress(OperationProgress('master_earliest_backup', '正在创建主档修改前备份'))
            snapshot = self.backup.create_critical_snapshot(
                'BeforeChange', {'operation': 'persist_master_earliest',
                    'numbers': list(preview.changed_numbers), 'master_sha256_before': digest},
                keep_latest=20, context=context,
            )
            snapshot_master = snapshot / 'Volume/settings_master.json'
            if hashlib.sha256(snapshot_master.read_bytes()).hexdigest().upper() != digest:
                raise SettingsTaskError(f"备份中的主档与预览不一致，未写入。备份：{snapshot}")
            _current, current_hash = self._read_master_earliest()
            if current_hash != digest:
                raise SettingsTaskError(f"备份期间主档已变化，未写入，请重新预览。备份：{snapshot}")
            if context is not None:
                context.enter_critical_phase()
                context.report_progress(OperationProgress('master_earliest_write', '正在写入并复读校验主档', critical_to_completion=True))
            try:
                write_json_atomic(self.paths.master_settings, expected)
                verified, after_hash = self._read_master_earliest()
                _verify_earliest_document(document, expected, verified, preview.changed_numbers)
            except Exception as exc:
                try:
                    self.backup.restore_named_files(snapshot, ('settings_master.json',))
                    restored, restored_hash = self._read_master_earliest()
                    if restored_hash != digest or _json_value(restored) != _json_value(document):
                        raise SettingsTaskError('恢复后的主档与写入前不一致。')
                except Exception as recovery:
                    raise SettingsTaskError(
                        f"主档写入失败：{exc}；恢复失败：{recovery}。请保留现场，备份：{snapshot}"
                    ) from recovery
                raise SettingsTaskError(
                    f"主档写入失败：{exc}；已恢复写入前内容。恢复SHA-256：{restored_hash}；备份：{snapshot}"
                ) from exc
            return MasterEarliestResult(preview, snapshot, digest, after_hash)

    @staticmethod
    def _accounts(document: dict[str, Any], name: str) -> list[dict[str, Any]]:
        accounts = document.get("accounts_urls")
        if not isinstance(accounts, list):
            raise SettingsTaskError(f"{name} 缺少 accounts_urls 数组。")
        for index, account in enumerate(accounts, start=1):
            if not isinstance(account, dict):
                raise SettingsTaskError(f"{name} 的 A{index} 不是对象。")
        return accounts

    def preview(self, expression: str, rule=None) -> SelectionPreview:
        master = self.load_master()
        accounts = self._accounts(master, "settings_master.json")
        selection = self._master_enabled_selection(
            accounts, parse_selection(expression, len(accounts))
        )
        preview = self._preview_selection(accounts, selection)
        if rule is not None:
            preview = replace(preview, dates=self.preview_dates(master, selection.numbers, rule))
        return preview

    @staticmethod
    def _master_enabled_selection(
        accounts: list[dict[str, Any]], selection: Selection
    ) -> Selection:
        numbers = tuple(
            number
            for number in selection.numbers
            if bool(accounts[number - 1].get("enable", True))
        )
        return Selection(numbers, selection.duplicate_numbers, compact_numbers(numbers))

    @staticmethod
    def _preview_selection(
        accounts: list[dict[str, Any]], selection: Selection
    ) -> SelectionPreview:
        valid = sum(
            1
            for number in selection.numbers
            if str(accounts[number - 1].get("url", "")).strip()
        )
        return SelectionPreview(
            selection=selection,
            total_positions=len(accounts),
            selected_positions=len(selection.numbers),
            selected_valid_urls=valid,
            selected_blank_urls=len(selection.numbers) - valid,
            unselected_positions=len(accounts) - len(selection.numbers),
            compact=compact_numbers(selection.numbers),
        )

    def preview_with_private_filter(
        self,
        expression: str,
        private_matches: tuple[RecentPrivateMatch, ...],
        validity_days: int,
        decisions: tuple[PrivateReferenceDecision, ...] = (),
        rule: EarliestRule | None = None,
    ) -> SmartSelectionPreview:
        master = self.load_master()
        accounts = self._accounts(master, "settings_master.json")
        requested_selection = self._master_enabled_selection(
            accounts, parse_selection(expression, len(accounts))
        )
        requested = self._preview_selection(accounts, requested_selection)
        excluded = {match.a_number for match in private_matches}
        effective_numbers = tuple(
            number for number in requested_selection.numbers if number not in excluded
        )
        effective: SelectionPreview | None = None
        if effective_numbers:
            selection = Selection(
                effective_numbers,
                requested_selection.duplicate_numbers,
                compact_numbers(effective_numbers),
            )
            effective = self._preview_selection(accounts, selection)
            if rule is not None:
                effective = replace(effective, dates=self.preview_dates(master, selection.numbers, rule))
        return SmartSelectionPreview(
            requested=requested,
            effective=effective,
            private_matches=private_matches,
            validity_days=validity_days,
            decisions=decisions,
        )

    @staticmethod
    def preview_dates(document, numbers, rule, source="任务"):
        try:
            return date_groups(document["accounts_urls"], numbers, rule=rule, source=source)
        except TaskDateError as exc:
            raise SettingsTaskError(str(exc)) from exc

    def build_task_document(
        self,
        master: dict[str, Any],
        selection: Selection,
        task_earliest: EarliestRule,
    ) -> dict[str, Any]:
        task = copy.deepcopy(master)
        accounts = self._accounts(task, "任务配置")
        selected = set(selection.numbers)
        for position, account in enumerate(accounts, start=1):
            account["enable"] = bool(account.get("enable", True)) and position in selected
            if position in selected and task_earliest.change:
                account["earliest"] = task_earliest.value
        task["run_command"] = "5 1 1 Q"
        self.preview_dates(task, selection.numbers, task_earliest)
        return task

    def create_task(
        self,
        expression: str,
        *,
        task_earliest: EarliestRule | None = None,
        persist_master_earliest: bool = False,
        task_name: str | None = None,
        activate: bool = False,
        excluded_numbers: tuple[int, ...] = (),
    ) -> GeneratedTask:
        task_earliest = task_earliest or EarliestRule.keep()
        with critical_section(self.paths.lock_file):
            master = self.load_master()
            accounts = self._accounts(master, "settings_master.json")
            requested_selection = parse_selection(expression, len(accounts))
            excluded = set(excluded_numbers)
            effective_numbers = tuple(
                number for number in requested_selection.numbers if number not in excluded
            )
            if not effective_numbers:
                raise SettingsTaskError(
                    "智能跳过后没有剩余账号；可以选择强制包含全部账号，或取消创建。"
                )
            master_enabled_numbers = tuple(
                number
                for number in effective_numbers
                if bool(accounts[number - 1].get("enable", True))
            )
            if not master_enabled_numbers:
                raise SettingsTaskError("所选账号均被主档永久停用。")
            selection = Selection(
                master_enabled_numbers,
                requested_selection.duplicate_numbers,
                compact_numbers(master_enabled_numbers),
            )
            preview = self._preview_selection(accounts, selection)

            master_new = copy.deepcopy(master)
            if persist_master_earliest and task_earliest.change:
                master_accounts = self._accounts(master_new, "settings_master.json")
                for number in selection.numbers:
                    master_accounts[number - 1]["earliest"] = task_earliest.value
            task = self.build_task_document(master_new, selection, task_earliest)
            preview = replace(preview, dates=self.preview_dates(task, selection.numbers, task_earliest))

            safe_name = _safe_task_name(task_name or preview.compact.replace(",", "_"))
            task_path = _unique_task_path(self.paths.tasks, safe_name)
            write_json_atomic(task_path, task)

            backup_path: Path | None = None
            active_path: Path | None = None
            if activate or (persist_master_earliest and task_earliest.change):
                backup_path = self.backup.create_critical_snapshot(
                    "BeforeChange",
                    {
                        "operation": "create_task",
                        "selection": preview.compact,
                        "persist_master_earliest": persist_master_earliest,
                        "activate": activate,
                    },
                    keep_latest=20,
                )
            try:
                if persist_master_earliest and task_earliest.change:
                    # enable remains byte-for-byte equal at account-field level.
                    for old, new in zip(accounts, self._accounts(master_new, "主档")):
                        if old.get("enable", True) != new.get("enable", True):
                            raise SettingsTaskError("安全检查失败：主档 enable 被意外修改。")
                    write_json_atomic(self.paths.master_settings, master_new)
                if activate:
                    write_json_atomic(self.paths.active_settings, task)
                    active_path = self.paths.active_settings
            except Exception:
                if backup_path is not None:
                    self.backup.restore_named_files(
                        backup_path, ("settings_master.json", "settings.json")
                    )
                raise
            return GeneratedTask(task_path, preview, active_path, backup_path)

    def delete_tasks(
        self, task_paths: tuple[Path, ...], *, protected_paths: tuple[Path, ...] = ()
    ) -> tuple[Path, ...]:
        """Delete only explicitly named JSON templates inside Data/Tasks."""

        tasks_root = self.paths.tasks.resolve()
        protected = {path.resolve() for path in protected_paths}
        validated: list[Path] = []
        for raw_path in task_paths:
            path = raw_path.resolve()
            if path.parent != tasks_root or path.suffix.casefold() != ".json":
                raise SettingsTaskError(f"只能删除任务目录内的 JSON 模板：{raw_path}")
            if path in protected:
                raise SettingsTaskError(f"模板正在当前队列中使用，不能删除：{path.name}")
            if not path.is_file():
                raise SettingsTaskError(f"任务模板已不存在，请刷新列表：{path.name}")
            validated.append(path)
        with critical_section(self.paths.lock_file):
            for path in validated:
                path.unlink()
        return tuple(validated)

    def preview_existing_task(self, task_path: Path) -> dict:
        """Materialise the ordinary activation input without a backup or write."""
        return self.materialize_existing_task(read_json(task_path), self.load_master())[0]

    def materialize_existing_task(self, stored_task: dict, latest_master: dict):
        stored_accounts = self._accounts(stored_task, "任务模板")
        latest_accounts = self._accounts(latest_master, "settings_master.json")

        # A task file is a reusable selection/earliest template, not another
        # account master.  Always rebuild it on top of the latest official
        # master so renamed marks, corrected URLs and newly collected accounts
        # cannot be reverted by an old task JSON.
        task = copy.deepcopy(latest_master)
        active_accounts = self._accounts(task, "待激活 settings.json")
        vetoed_numbers: list[int] = []
        template_enabled_numbers: list[int] = []
        for position, active_account in enumerate(active_accounts):
            if position >= len(stored_accounts):
                active_account["enable"] = False
                continue
            stored_account = stored_accounts[position]
            template_enabled = bool(stored_account.get("enable", True))
            master_enabled = bool(latest_accounts[position].get("enable", True))
            if template_enabled:
                template_enabled_numbers.append(position + 1)
            if template_enabled and not master_enabled:
                vetoed_numbers.append(position + 1)
            active_account["enable"] = master_enabled and template_enabled
            if "earliest" in stored_account:
                active_account["earliest"] = copy.deepcopy(
                    stored_account["earliest"]
                )

        task["run_command"] = "5 1 1 Q"
        enabled = sum(bool(account.get("enable", True)) for account in active_accounts)
        if enabled < 1:
            if template_enabled_numbers and len(vetoed_numbers) == len(
                template_enabled_numbers
            ):
                raise SettingsTaskError("模板内账号均被主档永久停用。")
            raise SettingsTaskError("任务没有启用任何账号。")
        try:
            validate_active(task, "旧模板")
        except TaskDateError as exc:
            raise SettingsTaskError(str(exc)) from exc
        return task, tuple(vetoed_numbers), len(stored_accounts), len(latest_accounts)

    def activate_existing_task(self, task_path: Path) -> ActivatedTask:
        with critical_section(self.paths.lock_file):
            task, vetoed_numbers, stored_count, master_count = self.materialize_existing_task(
                read_json(task_path), self.load_master()
            )
            snapshot = self.backup.create_critical_snapshot(
                "BeforeChange",
                {
                    "operation": "activate_task",
                    "task": str(task_path),
                    "stored_accounts": stored_count,
                    "latest_master_accounts": master_count,
                    "account_identity_source": "latest_settings_master",
                    "vetoed_numbers": list(vetoed_numbers),
                },
                keep_latest=20,
            )
            try:
                write_json_atomic(self.paths.active_settings, task)
            except Exception:
                self.backup.restore_named_files(snapshot, ("settings.json",))
                raise
            return ActivatedTask(
                self.paths.active_settings,
                tuple(vetoed_numbers),
                snapshot,
            )

    def preview_batch_dates(self, start, end, size, rule):
        master = self.load_master()
        accounts = self._accounts(master, "settings_master.json")
        if end > len(accounts):
            raise SettingsTaskError(f"结束编号 A{end} 超过当前最大编号 A{len(accounts)}。")
        groups = []
        for first, last in split_batches(start, end, size):
            selected = self._master_enabled_selection(
                accounts, parse_selection(f"A{first}-A{last}", len(accounts)))
            if not selected.numbers:
                raise SettingsTaskError(f"批次 A{first}-A{last} 内账号均被主档永久停用。")
            groups.append(f"批次 A{first}-A{last}")
            groups.extend(self.preview_dates(master, selected.numbers, rule, groups[-1]))
        return tuple(groups)

    def generate_batches(
        self,
        start: int,
        end: int,
        batch_size: int,
        *,
        task_earliest: EarliestRule | None = None,
    ) -> tuple[GeneratedTask, ...]:
        task_earliest = task_earliest or EarliestRule.keep()
        with critical_section(self.paths.lock_file):
            master = self.load_master()
            accounts = self._accounts(master, "settings_master.json")
            total = len(accounts)
            if end > total:
                raise SettingsTaskError(f"结束编号 A{end} 超过当前最大编号 A{total}。")

            batches = tuple(split_batches(start, end, batch_size))
            # Validate every document before writing, but retain only lightweight plans.
            prepared: list[tuple[Selection, SelectionPreview, str]] = []
            for ordinal, (batch_start, batch_end) in enumerate(batches, start=1):
                expression = f"A{batch_start}-A{batch_end}"
                requested = parse_selection(expression, total)
                selection = self._master_enabled_selection(accounts, requested)
                if not selection.numbers:
                    raise SettingsTaskError(
                        f"批次 A{batch_start}-A{batch_end} 内账号均被主档永久停用；"
                        "未生成任何批次任务。"
                    )
                preview = self._preview_selection(accounts, selection)
                try:
                    task = self.build_task_document(master, selection, task_earliest)
                except SettingsTaskError as exc:
                    raise SettingsTaskError(f"批次 {expression} · {exc} 未生成任何批次任务。") from exc
                try:
                    json.dumps(task, ensure_ascii=False, indent=2)
                except (TypeError, ValueError) as exc:
                    raise SettingsTaskError(
                        f"批次 A{batch_start}-A{batch_end} 无法生成有效 JSON。"
                    ) from exc
                name = f"Batch_{ordinal:03d}_A{batch_start}-A{batch_end}"
                prepared.append((selection, preview, _safe_task_name(name)))

            planned = tuple(
                GeneratedTask(_unique_task_path(self.paths.tasks, name), preview)
                for _, preview, name in prepared
            )
            attempted_paths: list[Path] = []
            try:
                for (selection, _, _), generated in zip(prepared, planned):
                    task = self.build_task_document(master, selection, task_earliest)
                    attempted_paths.append(generated.task_path)
                    write_json_atomic(generated.task_path, task)
            except Exception as exc:
                residual = _remove_new_task_paths(attempted_paths)
                if residual:
                    raise SettingsTaskError(
                        "批次任务生成失败，且回滚后仍残留本次新建模板："
                        + "、".join(residual)
                    ) from exc
                raise
            return planned


def _safe_task_name(name: str) -> str:
    """Return a Windows-safe filename while preserving readable Unicode names."""

    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name))
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")
    cleaned = cleaned.rstrip(" .")[:120].rstrip(" .")
    if not cleaned:
        return "DouK_Task"

    # Windows reserves these names even when they have a file extension.
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    if cleaned.split(".", 1)[0].upper() in reserved:
        cleaned = f"Task_{cleaned}"
    return cleaned


def _unique_task_path(directory: Path, stem: str) -> Path:
    """任务模板永久保留；同名时递增编号，绝不覆盖旧模板。"""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}.json"
    suffix = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{suffix}.json"
        suffix += 1
    return candidate


def _remove_new_task_paths(paths: list[Path]) -> tuple[str, ...]:
    residual: list[str] = []
    for path in reversed(paths):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            residual.append(path.name)
    residual.reverse()
    return tuple(residual)
