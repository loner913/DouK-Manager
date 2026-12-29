"""Per-window UI transcripts. No business services, Qt or history loading."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import stat
import uuid


DISPLAY_BLOCK_LIMIT = 5000


@dataclass(frozen=True)
class SessionLogSnapshot:
    total: int
    current: int
    kept: int
    saved: int
    first: int
    clipped: int
    prior: int
    failed: bool
    error: str
    path: Path


class SessionLog:
    """A confirmed-prefix transcript; a failed writer never silently resumes."""

    def __init__(self, manager_logs: Path, boundary: Path, kind: str, *, session_id: str | None = None):
        if kind not in ("queue", "collector"):
            raise ValueError("Unknown UI log channel")
        self.boundary = Path(boundary).resolve()
        self.directory = Path(manager_logs) / "UiSessions"
        identity = session_id or uuid.uuid4().hex
        if not identity or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in identity):
            raise ValueError("Invalid UI log session identity")
        prefix = "QueueUi" if kind == "queue" else "CollectorUi"
        self.path = self.directory / f"{prefix}_{identity}.log"
        self.kind = kind
        self.total = self.current = self.saved = 0
        self._kept = 0
        self.failed = False
        self.error = ""
        self._file_identity = None
        self._confirmed_size = 0
        self._mtime_ns = None

    @staticmethod
    def _count(text: str) -> int:
        return text.count("\n") + 1 if text else 0

    def snapshot(self) -> SessionLogSnapshot:
        kept = self._kept
        return SessionLogSnapshot(self.total, self.current, kept, self.saved,
                                  self.total-kept+1 if kept else 0,
                                  self.current-kept, self.total-self.current,
                                  self.failed, self.error, self.path)

    def _fail(self, error: object) -> None:
        self.failed = True
        self.error = str(error) or "无法确认会话全文已完整保存。"

    def _safe_directory(self, *, create=False) -> None:
        if create:
            if not self.directory.resolve().is_relative_to(self.boundary):
                raise OSError("会话日志目录超出管理器数据边界。")
            self.directory.mkdir(parents=True, exist_ok=True)
        directory = self.directory.resolve(strict=True)
        if not directory.is_relative_to(self.boundary):
            raise OSError("会话日志目录边界已改变。")
        if self.path.is_symlink() or not self.path.resolve().is_relative_to(directory):
            raise OSError("会话日志文件路径不安全。")

    @staticmethod
    def _identity(info):
        if not stat.S_ISREG(info.st_mode):
            raise OSError("会话日志目标不是普通文件。")
        return info.st_dev, info.st_ino

    def _check_existing(self):
        self._safe_directory()
        info = self.path.stat()
        if (self._identity(info) != self._file_identity or info.st_size != self._confirmed_size
                or info.st_mtime_ns != self._mtime_ns):
            raise OSError("会话全文文件已被修改、替换或截断，完整性无法确认。")
        return info

    def _write(self, text: str, replace: bool) -> None:
        first = self._file_identity is None
        if first:
            self._safe_directory(create=True)
        else:
            self._check_existing()
        header = f"# DouK UI session: {self.kind}\n" if first else ""
        marker = "\n# --- 当前显示片段替换 ---\n" if replace else ""
        data = (header + marker + (text + "\n" if text else "")).encode("utf-8")
        with self.path.open("xb" if first else "r+b") as handle:
            info = os.fstat(handle.fileno())
            if not first and (self._identity(info) != self._file_identity or info.st_size != self._confirmed_size
                              or info.st_mtime_ns != self._mtime_ns):
                raise OSError("会话日志文件在写入前发生改变。")
            if not first:
                handle.seek(0, os.SEEK_END)
            if handle.write(data) != len(data):
                raise OSError("会话全文未完整写入。")
            handle.flush()
            expected_identity = self._identity(os.fstat(handle.fileno()))
        info = self.path.stat()
        if self._identity(info) != expected_identity or info.st_size != self._confirmed_size + len(data):
            raise OSError("无法确认会话全文写入结果。")
        self._file_identity = expected_identity
        self._confirmed_size = info.st_size
        self._mtime_ns = info.st_mtime_ns

    def record(self, text: str, *, replace: bool = False) -> SessionLogSnapshot:
        count = self._count(text)
        self.total += count
        self.current = count if replace else self.current + count
        if not self.failed and (text or (replace and self._file_identity is not None)):
            try:
                self._write(text, replace)
            except (OSError, UnicodeError) as exc:
                self._fail(exc)
            else:
                self.saved += count
        self._kept = count if replace else self._kept + count
        if not self.failed:
            self._kept = min(DISPLAY_BLOCK_LIMIT, self._kept)
        return self.snapshot()

    def openable_path(self) -> Path | None:
        """Do not turn an externally replaced transcript into this session's file."""
        if not self.saved or self._file_identity is None:
            return None
        try:
            self._safe_directory()
            info = self.path.stat()
            if self._identity(info) != self._file_identity:
                raise OSError("会话日志文件身份已改变。")
            if not self.failed:
                self._check_existing()
        except (OSError, UnicodeError) as exc:
            self._fail(exc)
            return None
        return self.path
