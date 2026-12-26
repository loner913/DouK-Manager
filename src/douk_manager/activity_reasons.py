"""Read-only activity explanations, detached from widgets and task callbacks."""

from __future__ import annotations

from dataclasses import dataclass

from .activity_state import ActivitySnapshot, TaskEntry


_RESOURCE_LABELS = {
    'collector_data': '采集数据',
    'collector_process': '采集进程',
    'diagnostics_dir': '诊断目录',
    'engine_files': '引擎文件',
    'engine_process': '下载进程',
    'index': '索引',
    'result_logs': '结果日志',
    'screenshots': '截图',
    'settings': '正式主档',
    'startup_safety': '启动安全检查',
    'task_logs': '原生日志',
    'task_templates': '任务模板',
    'video_tree': '视频目录',
    'volume': 'Volume',
    'watchlist': '观察名单',
}
_ACTIVE_STATES = frozenset({'RUNNING', 'CANCELLING'})


def resource_labels(keys: tuple[str, ...]) -> tuple[str, ...]:
    """Unknown internal keys must not become user-facing text."""
    return tuple(dict.fromkeys(_RESOURCE_LABELS.get(k, '其他受保护资源') for k in keys))


def resource_blockers(keys: tuple[str, ...] | frozenset[str], snapshot: ActivitySnapshot) -> tuple[TaskEntry, ...]:
    return tuple(
        task for task in snapshot.tasks
        if task.state in _ACTIVE_STATES and set(task.resource_keys).intersection(keys)
    )


def resource_use_text(blockers: tuple[TaskEntry, ...], keys: tuple[str, ...] | frozenset[str]) -> str:
    parts = []
    for task in blockers:
        shared = tuple(key for key in task.resource_keys if key in keys)
        parts.append(f'「{task.title}」正在使用' + '、'.join(resource_labels(shared)))
    return '；'.join(parts)


@dataclass(frozen=True, slots=True)
class GateReason:
    reason_text: str
    unlock_hint: str
    blocking_task_ids: tuple[str, ...] = ()
    severity: str = 'info'


@dataclass(frozen=True, slots=True)
class Conflict:
    action_id: str
    blocked_action: str
    reason_text: str
    unlock_hint: str
    blocking_task_ids: tuple[str, ...] = ()
    severity: str = 'info'
    source: str = 'gate'


@dataclass(frozen=True, slots=True)
class RejectedAction:
    action_id: str
    title: str
    resource_keys: tuple[str, ...]
    deduplicate_key: str | None
    reason_kind: str


def startup_reason(state: str, read_only_reason: str = '') -> GateReason:
    if state == 'CLOSING':
        return GateReason('程序正在关闭。', '关闭期间不能启动此操作。', severity='warning')
    if state == 'DEGRADED_READ_ONLY':
        detail = read_only_reason.strip() or '启动安全检查未通过，当前处于只读模式。'
        return GateReason(detail, '请先查看启动诊断，处理原因后重新检查。', severity='warning')
    return GateReason('启动安全检查尚未完成。', '请等待检查完成；若进入只读模式，请查看启动诊断。')


def rejection_conflict(
    request: RejectedAction,
    snapshot: ActivitySnapshot,
    *,
    duplicate_task_ids: tuple[str, ...] = (),
) -> Conflict | None:
    """Explain a real refusal; never admit, queue, retry or cancel anything."""
    if request.reason_kind == 'closing':
        if not snapshot.is_closing:
            return None
        reason = startup_reason('CLOSING')
        return Conflict(request.action_id, request.title, reason.reason_text,
                        reason.unlock_hint, severity=reason.severity, source='rejection')
    if request.reason_kind == 'duplicate':
        blockers = tuple(task for task in snapshot.tasks
                         if task.state in _ACTIVE_STATES and task.task_id in duplicate_task_ids)
        if not blockers:
            return None
        text = f'「{request.title}」正在进行，无需重复启动。'
    elif request.reason_kind == 'resource':
        blockers = resource_blockers(request.resource_keys, snapshot)
        if not blockers:
            return None
        text = resource_use_text(blockers, request.resource_keys) + f'。「{request.title}」未启动。'
    else:
        return Conflict(request.action_id, request.title, '上次操作暂未启动。',
                        '请回到原入口检查提示，再手动重试。', severity='warning', source='rejection')
    return Conflict(request.action_id, request.title, text,
                    '请等待任务完成，或在允许时取消占用任务，再回原入口手动重试。',
                    tuple(task.task_id for task in blockers), 'warning', 'rejection')
