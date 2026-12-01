"""Six log sources, indexed by filename only. No log body or external action."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re

from douk_manager.config import ManagedPaths
from douk_manager.core.search_paths import DirectoryIdentity, FileIdentity, UnsafeSearchPath


_STAMP = re.compile(
    r"_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})"
    r"(?:-(\d{3,6}))?\.(?:log|txt)$", re.IGNORECASE,
)
_NATIVE_STAMP = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2}) (\d{2})\.(\d{2})\.(\d{2})\.log$",
    re.IGNORECASE,
)


def filename_time_key(name: str) -> tuple[int, ...] | None:
    """Validate calendar and clock; no mtime/ctime fallback or local timezone."""
    match = _STAMP.search(name) or _NATIVE_STAMP.fullmatch(name)
    if match is None:
        return None
    parts = tuple(int(value) for value in match.groups()[:6])
    fraction = match.group(7) if match.re is _STAMP else None
    microsecond = int((fraction or "").ljust(6, "0"))
    try:
        datetime(*parts, microsecond=microsecond)
    except ValueError:
        return None
    return (*parts, microsecond)


@dataclass(frozen=True, slots=True)
class LogSource:
    id: str
    title: str
    directory: Path
    boundary: Path
    display_path: str
    extensions: tuple[str, ...]


def log_sources(paths: ManagedPaths) -> tuple[LogSource, ...]:
    return (
        LogSource("download", "下载任务", paths.download_task_logs, paths.logs,
                  "Logs/DownloadTasks", (".log",)),
        LogSource("manager", "管理器", paths.manager_logs, paths.logs,
                  "Logs/Manager", (".log",)),
        LogSource("collector", "采集", paths.collector_logs, paths.logs,
                  "Logs/Collector", (".log",)),
        LogSource("refresh", "索引刷新", paths.index_refresh_logs, paths.logs,
                  "Logs/IndexRefresh", (".txt", ".log")),
        LogSource("cleanup", "索引清理", paths.index_cleanup_logs, paths.logs,
                  "Logs/IndexCleanup", (".txt", ".log")),
        LogSource("native", "引擎原生", paths.volume / "Log", paths.volume,
                  "Volume/Log", (".log",)),
    )


@dataclass(frozen=True, slots=True)
class LogFile:
    source_id: str
    name: str
    source_title: str
    display_path: str
    identity: FileIdentity
    time_key: tuple[int, ...] | None
    search_text: str

    @property
    def key(self) -> tuple[str, str]:
        return self.source_id, self.identity.key

    @property
    def time_label(self) -> str:
        if self.time_key is None:
            return "时间未识别"
        year, month, day, hour, minute, second, _ = self.time_key
        return f"{year:04}-{month:02}-{day:02} {hour:02}:{minute:02}:{second:02}"


@dataclass(frozen=True, slots=True)
class LogSourceSnapshot:
    source: LogSource
    directory_identity: DirectoryIdentity | None
    files: tuple[LogFile, ...]
    status: str  # ready (possibly empty), missing, unreadable, unsafe
    omitted: int = 0  # vanished, non-regular or unsafe candidates, not search truncation


@dataclass(frozen=True, slots=True)
class LogSearchResults:
    files: tuple[LogFile, ...]
    more: int
    total: int


def _sort_key(entry: LogFile) -> tuple:
    return (entry.time_key is None,
            tuple(-value for value in entry.time_key) if entry.time_key else (),
            entry.name.casefold(), entry.name)


class LogFileIndex:
    RESULT_LIMIT = 50

    def __init__(self, paths: ManagedPaths) -> None:
        self.paths = paths
        self.snapshots: tuple[LogSourceSnapshot, ...] = ()
        self._files: tuple[LogFile, ...] = ()
        self._built = False

    @staticmethod
    def _scan(source: LogSource) -> LogSourceSnapshot:
        try:
            directory = DirectoryIdentity.capture(source.directory, source.boundary)
            candidates = sorted(source.directory.iterdir(), key=lambda p: (p.name.casefold(), p.name))
        except FileNotFoundError:
            return LogSourceSnapshot(source, None, (), "missing")
        except (UnsafeSearchPath, RuntimeError):
            return LogSourceSnapshot(source, None, (), "unsafe")
        except OSError:
            return LogSourceSnapshot(source, None, (), "unreadable")

        files: list[LogFile] = []
        seen: set[tuple[int, int] | str] = set()
        omitted = 0
        for path in candidates:
            if path.suffix.casefold() not in source.extensions:
                continue
            try:
                identity = FileIdentity.capture(directory, path)
            except (OSError, ValueError, RuntimeError):
                omitted += 1
                continue
            physical_key = ((identity.device, identity.inode) if identity.inode else identity.key)
            if physical_key in seen:
                continue
            seen.add(physical_key)
            files.append(LogFile(
                source.id, path.name, source.title, source.display_path, identity,
                filename_time_key(path.name),
                " ".join((path.name, source.title + "日志", source.display_path)).casefold(),
            ))
        if not directory.is_current(source.directory, source.boundary):
            return LogSourceSnapshot(source, None, (), "unsafe")
        return LogSourceSnapshot(source, directory, tuple(sorted(files, key=_sort_key)), "ready", omitted)

    def rebuild(self) -> None:
        self.snapshots = tuple(self._scan(source) for source in log_sources(self.paths))
        self._files = tuple(entry for snapshot in self.snapshots for entry in snapshot.files)
        self._built = True

    def search(self, query: str) -> LogSearchResults:
        if not self._built:
            self.rebuild()
        needle = query.strip().casefold()
        matches = [entry for entry in self._files if needle and needle in entry.search_text]
        return LogSearchResults(tuple(matches[:self.RESULT_LIMIT]),
                                max(0, len(matches) - self.RESULT_LIMIT), len(matches))

    def files_for_source(self, source_id: str) -> tuple[LogFile, ...]:
        """Full cached list, never capped at the search panel's 50 rows."""
        if not self._built:
            self.rebuild()
        return next((snapshot.files for snapshot in self.snapshots
                     if snapshot.source.id == source_id), ())

    def is_current(self, entry: LogFile) -> bool:
        source = next((source for source in log_sources(self.paths) if source.id == entry.source_id), None)
        return source is not None and entry.identity.is_current(source.directory, source.boundary)


__all__ = ["LogFileIndex", "LogFile", "LogSource", "LogSourceSnapshot",
           "LogSearchResults", "filename_time_key", "log_sources"]
