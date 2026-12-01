"""Immutable activity data; no widgets, business payloads, or persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .operation import OperationProgress


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    phase: str
    message: str
    current: int | None
    total: int | None
    critical_to_completion: bool

    @classmethod
    def from_progress(cls, value: object) -> ProgressSnapshot | None:
        """Copy only the existing protocol's scalar fields, without coercion."""
        if not isinstance(value, OperationProgress):
            return None
        if not isinstance(value.phase, str) or not isinstance(value.message, str):
            return None
        if any(
            number is not None and type(number) is not int
            for number in (value.current, value.total)
        ):
            return None
        if type(value.critical_to_completion) is not bool:
            return None
        return cls(
            value.phase, value.message, value.current, value.total,
            value.critical_to_completion,
        )


@dataclass(frozen=True, slots=True)
class TaskEntry:
    task_id: str
    generation: int
    kind: str
    title: str
    state: str
    resource_keys: tuple[str, ...]
    started_at: datetime
    progress: ProgressSnapshot | None
    can_cancel: bool


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    task_id: str
    generation: int
    kind: str
    action: str
    result: str
    started_at: datetime
    finished_at: datetime
    # These require an actual action preview/receipt; task progress is not one.
    target_count: int | None = None
    evidence_ref: str | None = None


@dataclass(frozen=True, slots=True)
class ActivitySnapshot:
    # Includes terminal records still awaiting their original thread cleanup.
    tasks: tuple[TaskEntry, ...]
    recent: tuple[HistoryRecord, ...]
    is_closing: bool
