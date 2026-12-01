"""Queue presentation state. This module never schedules or cancels work."""
from __future__ import annotations

from dataclasses import dataclass


STAGES = ("screenshots", "index", "cleanup")
STAGE_LABELS = {"screenshots": "截图归档", "index": "索引刷新", "cleanup": "清理复查"}
STATE_LABELS = {
    "disabled": "未启用", "waiting": "待执行", "other": "本轮不执行",
    "running": "进行中", "completed": "已完成", "failed": "失败",
    "cancelled": "已取消", "not_run": "未执行",
}


@dataclass(frozen=True)
class PostScope:
    lifecycle: str
    timing: str
    run_identity: str
    task_id: str
    generation: int


class QueueMonitorState:
    def __init__(self) -> None:
        self.lifecycle = ""
        self.modes = dict.fromkeys(STAGES, "none")
        self.states = dict.fromkeys(STAGES, "disabled")
        self.completed: set[str] = set()
        self.scope: PostScope | None = None
        self.terminal = False

    @property
    def disabled(self) -> bool:
        return all(mode == "none" for mode in self.modes.values())

    def configure(self, screenshots: str, index: str, cleanup: bool) -> None:
        def mode(value: str) -> str:
            return value if value in ("batch", "queue") else "none"
        self.modes = {"screenshots": mode(screenshots), "index": mode(index),
                      "cleanup": mode(index) if cleanup else "none"}
        self.states = {key: "disabled" if value == "none" else "waiting"
                       for key, value in self.modes.items()}
        self.scope = None
        self.completed.clear()
        self.terminal = False

    def start(self, lifecycle: str) -> None:
        self.lifecycle = lifecycle
        self.scope = None
        self.completed.clear()
        self.terminal = False
        self.states = {key: "disabled" if mode == "none" else "waiting"
                       for key, mode in self.modes.items()}

    def begin(self, scope: PostScope) -> bool:
        if scope.lifecycle != self.lifecycle or scope.timing not in ("batch", "queue"):
            return False
        if self.scope == scope:
            return False
        self.scope = scope
        self.terminal = False
        self.states = {key: "disabled" if mode == "none" else
                       "waiting" if mode == scope.timing else "other"
                       for key, mode in self.modes.items()}
        return True

    def next_run(self) -> None:
        """A new template starts with its own batch display, within one lifecycle."""
        self.scope = None
        self.terminal = False
        self.completed = {key for key in self.completed if self.modes[key] != "batch"}
        self.states = {key: "disabled" if mode == "none" else "waiting"
                       for key, mode in self.modes.items()}

    def progress(self, scope: PostScope, phase: str) -> bool:
        if self.scope != scope or self.terminal:
            return False
        parts = phase.split(":")
        if len(parts) != 3 or parts[0] != "queue_post":
            return False
        _, stage, status = parts
        if stage not in STAGES or status not in ("running", "completed"):
            return False
        if self.modes[stage] != scope.timing or self.states[stage] == "completed":
            return False
        if self.states[stage] == status:
            return False
        self.states[stage] = status
        if status == "completed":
            self.completed.add(stage)
        return True

    def settle(self, scope: PostScope, outcome: str) -> bool:
        if self.scope != scope or self.terminal:
            return False
        self.terminal = True
        for key, mode in self.modes.items():
            if mode != scope.timing:
                continue
            if outcome == "SUCCEEDED":
                self.states[key] = "completed"
                self.completed.add(key)
            elif self.states[key] == "running":
                self.states[key] = "cancelled" if outcome == "CANCELLED" else "failed"
            elif self.states[key] != "completed":
                self.states[key] = "not_run"
        if scope.timing == "queue" and outcome == "SUCCEEDED":
            for key in self.completed:
                self.states[key] = "completed"
        return True
