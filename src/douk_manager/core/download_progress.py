"""Read-only, per-run account progress; never a download-success verdict."""
from __future__ import annotations

import codecs
import hashlib
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .download_summary import _FILTERED_RE, _RUN_ANCHOR_RE, _START_RE
from .log_scan_budget import LogScanBudget

_TERMINAL = re.compile(r"^程序共处理\s*(\d+)\s*个账号[，,]\s*成功\s*(\d+)\s*个[，,]\s*失败\s*(\d+)\s*个")
_DURATION = re.compile(r"[，,]\s*耗时\s*(\d{1,9})\s*分钟\s*([0-5]?\d)\s*秒")
_SENSITIVE = re.compile(r"昵称\s*[:：]|标题\s*[:：]|文件路径|URL\s*[:：]|Headers\s*[:：]", re.I)
_WORK = re.compile(
    r"^【(视频|图集|实况)】.+? (文件下载成功|文件下载失败|下载中断[，,].*|.+[，,]跳过下载)$"
)
_FILE = re.compile(r"^【[^】]{1,12}】.+ 文件下载成功$")
_LIMIT = 64 * 1024


@dataclass(frozen=True)
class DownloadProgressSnapshot:
    planned: int
    completed: int = 0
    logged_total: int | None = None
    current: int = 0
    files: int = 0
    work_type: str = ""
    work_status: str = ""
    last_activity: float | None = None
    terminal_count: int | None = None
    unavailable: bool = False
    issue: str = ""
    interrupted: bool = False
    batch_size: int = 50
    rest_seconds: int = 150
    skipped_lines: int = 0
    limited: bool = False
    engine_seconds: int | None = None

    @property
    def mismatch(self) -> bool:
        return bool(self.issue) or (self.logged_total is not None and self.logged_total != self.planned)

    @property
    def percentage(self) -> float | None:
        if self.mismatch or self.planned <= 0:
            return None
        return self.completed * 100 / self.planned

    @property
    def finished(self) -> bool:
        return (not self.mismatch and not self.unavailable and not self.interrupted and not self.limited
                and self.planned > 0 and self.terminal_count == self.planned)

    @property
    def files_complete(self) -> bool:
        return self.finished and self.logged_total == self.planned and not self.skipped_lines

    def quiet(self, now: float) -> bool:
        return (not self.mismatch and not self.unavailable and not self.interrupted
                and not self.limited and self.terminal_count is None and self.current > 0
                and self.batch_size > 0 and self.current % self.batch_size == 0
                and self.rest_seconds > 0 and self.last_activity is not None
                and now - self.last_activity >= 15)

    def cancel_text(self) -> str:
        suffix = "；总数待核对" if self.mismatch else "；上次确认值" if self.unavailable or self.limited else ""
        return f"账号处理：已确认 {self.completed} / {self.planned} 个{suffix}（不代表下载成功）。"


class ProgressParser:
    """Only counters and hashes survive parsing; raw identity/title text does not."""
    def __init__(self, planned: int, *, batch_size=50, rest_seconds=150):
        self.value = DownloadProgressSnapshot(max(0, planned), batch_size=batch_size, rest_seconds=rest_seconds)
        self.source: str | None = None
        self._out_of_order = False
        self._files: set[bytes] = set()

    def unavailable(self, value=True):
        self.value = replace(self.value, unavailable=value)

    def invalidate(self, reason: str):
        # All reasons are internal constants, never exception/log contents.
        self.value = replace(self.value, issue=reason)

    def skip_line(self, source):
        if self.source == source and self.value.terminal_count is None:
            self.value = replace(self.value, skipped_lines=self.value.skipped_lines + 1, limited=True)

    def line(self, raw: str, now: float, source: str = "synthetic"):
        text = raw.split("]: ", 1)[-1].strip().lstrip("\ufeff")
        if not text or _SENSITIVE.search(text) or self.value.mismatch:
            return
        anchor = _RUN_ANCHOR_RE.fullmatch(text)
        if anchor:
            total = int(re.search(r"\d+", anchor.group()).group())
            if self.source is not None and (self.source != source or self.value.logged_total != total):
                self.invalidate("日志归属或总数发生变化")
                return
            self.source = source
            self.value = replace(self.value, logged_total=total, last_activity=now)
            return
        if self.source != source:
            return
        start = _START_RE.fullmatch(text)
        terminal = _TERMINAL.match(text)
        if self.value.limited and not (start or terminal):
            return
        if start:
            index = int(start.group(1))
            if not 1 <= index <= self.value.planned or self.value.terminal_count is not None:
                self.invalidate("账号位置超出计划或收尾后出现新账号")
                return
            elif self.value.limited and (self._out_of_order or index != self.value.current + 1):
                # A discontinuity cannot establish the missing positions.
                self._out_of_order = True
                return
            else:
                if index > self.value.current:
                    self.value = replace(self.value, work_type="", work_status="")
                self.value = replace(self.value, limited=False, current=max(index, self.value.current),
                                     completed=max(index - 1, self.value.completed))
        elif terminal:
            count, success, failed = map(int, terminal.groups())
            if (count != success + failed or count > self.value.planned or count < self.value.completed
                    or (self.value.terminal_count is not None and count != self.value.terminal_count)):
                self.invalidate("账号收尾计数存在矛盾")
                return
            else:
                duration = _DURATION.fullmatch(text[terminal.end():])
                seconds = int(duration[1]) * 60 + int(duration[2]) if duration else None
                if self.value.terminal_count is None:
                    completed = self.value.completed if self._out_of_order else count
                    self.value = replace(self.value, completed=completed, terminal_count=count,
                                         limited=self._out_of_order, engine_seconds=seconds)
        elif _FILTERED_RE.fullmatch(text):
            # The authority regex is reused, but this is a work count, not accounts.
            pass
        else:
            work = _WORK.fullmatch(text)
            if work:
                kind, status = work.groups()
                if status.startswith("下载中断"):
                    status = "下载中断"
                elif status.endswith("跳过下载"):
                    status = "跳过下载"
                self.value = replace(self.value, work_type=kind, work_status=status)
            if _FILE.fullmatch(text):
                key = hashlib.sha256(text.encode("utf-8")).digest()
                self._files.add(key)
                self.value = replace(self.value, files=len(self._files))
        # A poll assigns the same timestamp to every line in its input.
        if self.value.last_activity != now:
            self.value = replace(self.value, last_activity=now)


class _Cursor:
    def __init__(self, offset, stat):
        self.offset = offset
        self.identity = stat.st_dev, stat.st_ino, stat.st_ctime_ns
        self.decoder = codecs.getincrementaldecoder("utf-8-sig")("replace")
        self.pending = ""
        self.pending_cr = False
        self.discard = False
        self.tail = b""
        self.head = b""


class ProgressSampler:
    """No persistent file handles. GUI polls read at most 64 KiB in total."""
    def __init__(self, run, *, batch_size=50, rest_seconds=150):
        self.parser = ProgressParser(run.selected_accounts, batch_size=batch_size, rest_seconds=rest_seconds)
        self.directory = run.native_log_dir
        self.started_at = run.started_at.timestamp()
        self.baseline = {str(x.path.resolve()).casefold(): x for x in run.native_log_snapshot}
        self.cursors: dict[str, _Cursor] = {}
        self.closed = False

    def sample(self, *, drain=False, now=None, interrupted=False, exited=False):
        now = time.monotonic() if now is None else now
        if self.closed:
            return self.parser.value
        budget = _LIMIT
        drain_budget = LogScanBudget() if drain else None
        had_readable = False
        try:
            root = self.directory.resolve()
            paths = sorted(self.directory.glob("*.log"))
            if not self.directory.is_dir() or not paths:
                self.parser.unavailable(self.parser.source is not None)
            elif len(paths) > 64:
                self.parser.invalidate("日志候选过多，归属待核对")
            else:
                for path in paths:
                    resolved = path.resolve()
                    if resolved.parent != root:
                        continue
                    key = str(resolved).casefold()
                    previous = self.baseline.get(key)
                    stat = resolved.stat()
                    if previous is None and stat.st_mtime < self.started_at:
                        continue
                    cursor = self.cursors.get(key)
                    if cursor is None:
                        offset = previous.size if previous is not None else 0
                        if stat.st_size < offset:
                            self.parser.invalidate("启动日志已截断或替换")
                            continue
                        cursor = self.cursors[key] = _Cursor(offset, stat)
                    if cursor.identity != (stat.st_dev, stat.st_ino, stat.st_ctime_ns) or stat.st_size < cursor.offset:
                        self.parser.invalidate("日志已轮转、截断或替换")
                        continue
                    with resolved.open("rb") as handle:
                        if cursor.head:
                            if handle.read(len(cursor.head)) != cursor.head:
                                self.parser.invalidate("日志内容已替换")
                                continue
                        if cursor.tail:
                            handle.seek(cursor.offset - len(cursor.tail))
                            if handle.read(len(cursor.tail)) != cursor.tail:
                                self.parser.invalidate("已读取日志内容已变化")
                                continue
                        elif cursor.offset:
                            handle.seek(cursor.offset - 1)
                            cursor.discard = handle.read(1) != b"\n"
                        handle.seek(cursor.offset)
                        remaining = stat.st_size - cursor.offset
                        while remaining > 0 and (drain or budget > 0):
                            if drain_budget is not None:
                                drain_budget.checkpoint()
                            chunk = handle.read(min(_LIMIT, remaining, _LIMIT if drain else budget))
                            if not chunk:
                                break
                            cursor.offset += len(chunk)
                            remaining -= len(chunk)
                            budget -= len(chunk)
                            self._feed(cursor, chunk, now, key)
                        if cursor.offset:
                            handle.seek(max(0, cursor.offset - 32))
                            cursor.tail = handle.read(min(32, cursor.offset))
                            handle.seek(0)
                            cursor.head = handle.read(min(64, cursor.offset))
                        had_readable = True
                    if not drain and budget <= 0:
                        break
                # Losing the associated file does not turn silence into success.
                if self.parser.source is not None and not any(str(p.resolve()).casefold() == self.parser.source for p in paths):
                    self.parser.unavailable(True)
                elif had_readable:
                    self.parser.unavailable(False)
        except (OSError, ValueError):
            self.parser.unavailable(True)
        if drain:
            for key, cursor in self.cursors.items():
                if cursor.pending and not cursor.discard:
                    self.parser.line(cursor.pending, now, key)
                    cursor.pending = ""
                    cursor.pending_cr = False
        self.parser.value = replace(self.parser.value, interrupted=(interrupted or exited) and self.parser.value.terminal_count is None)
        return self.parser.value

    def _feed(self, cursor, chunk, now, source):
        # Check complete and split lines identically. Never feed a discarded suffix.
        lines = cursor.decoder.decode(chunk).split("\n")
        for index, part in enumerate(lines):
            complete = index < len(lines) - 1
            if not cursor.discard:
                line = cursor.pending + ("\r" if cursor.pending_cr else "") + part
                cursor.pending = ""
                cursor.pending_cr = False
                if len(line.removesuffix("\r")) > _LIMIT:
                    self.parser.skip_line(source)
                    cursor.discard = True
                elif complete:
                    self.parser.line(line.removesuffix("\r"), now, source)
                else:
                    cursor.pending_cr = line.endswith("\r")
                    cursor.pending = line.removesuffix("\r")
            if complete:
                cursor.discard = False

    def close(self):
        self.closed = True
        self.cursors.clear()
