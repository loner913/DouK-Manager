"""Read-only projection of an account result and its own snapshot evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ...core.result_history import AccountHistoryRow, ResultPageSnapshot


def result_identity(row: AccountHistoryRow) -> tuple[str, datetime, int]:
    # Lexical identity only: projecting a snapshot never probes the filesystem.
    return str(row.task_log), row.ended_at, row.a_number


@dataclass(frozen=True)
class ResultDetail:
    identity: tuple[str, datetime, int]
    account: str
    ended: str
    status: str
    anomaly: bool
    template: str
    source: str
    complete: bool | None
    reliable: bool | None
    exit_code: int | None


def project_result_detail(row: AccountHistoryRow, snapshot: ResultPageSnapshot,
                          status_label: str) -> ResultDetail:
    matches = tuple(run for run in snapshot.runs
                    if str(run.task_log) == str(row.task_log) and run.ended_at == row.ended_at
                    and row in run.account_rows)
    parent = matches[0] if len(matches) == 1 else None
    return ResultDetail(result_identity(row), f"A{row.a_number}",
                        row.ended_at.strftime("%Y-%m-%d %H:%M:%S"), status_label,
                        row.completed_with_anomaly, row.task_template or "日志未记录",
                        str(row.task_log), parent.complete if parent else None,
                        parent.reliable if parent else None, parent.exit_code if parent else None)


def result_detail_mode(width: int, pinned: bool) -> str:
    if width < 1280:
        return "stack"
    return "dock" if width >= 1920 and pinned else "overlay"
