"""Bounded handoff between the Qt queue owner and its launch worker."""
from __future__ import annotations

from contextvars import ContextVar
from threading import Event
from typing import Callable, TypeVar


_T = TypeVar("_T")
_preparing: ContextVar[DownloadLaunch | None] = ContextVar("download_launch", default=None)


class DownloadLaunch:
    def __init__(self) -> None:
        self.cancelled = Event()

    def owns_current_context(self) -> bool:
        return _preparing.get() is self

    def execute(self, start: Callable[[], _T]) -> _T:
        token = _preparing.set(self)
        try:
            check_launch_cancelled()
            return start()
        finally:
            _preparing.reset(token)


def check_launch_cancelled() -> None:
    launch = _preparing.get()
    if launch is not None and launch.cancelled.is_set():
        raise RuntimeError("启动准备已取消。")

