"""Task-local recovery evidence. Keep only aggregates and fixed media categories."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .download_summary import AccountStatus, DownloadSummary, _START_RE
from .log_stats import _scan_segments


@dataclass(frozen=True)
class Diagnosis:
    state: str = "pending"
    anomalies: int = 0
    errors: int = 0
    zero: bool = False
    recovered: int = 0
    refreshed: int = 0
    attempted: int = 0
    both: int = 0
    backup: int = 0
    succeeded: int = 0
    failed: int = 0
    ambiguous_files: bool = False
    incomplete: bool = False
    non_video_downloads: tuple[str, ...] = ()

    @property
    def unique(self):
        return self.refreshed + self.attempted - self.both

    @property
    def unknown(self):
        return self.attempted - self.succeeded - self.failed


@dataclass(frozen=True)
class Source:
    """Keep no account marks, user settings, URLs, or original log messages."""
    segments: tuple
    planned: int
    accounts: frozenset[int]
    base: Diagnosis

    @classmethod
    def from_summary(cls, summary: DownloadSummary):
        started = summary.started_outcomes
        counts = summary.primary_status_counts
        errors = counts.get(AccountStatus.ERROR, 0)
        incomplete = bool(not summary.complete or not summary.reliable or summary.lower_bound
                          or summary.unidentified or summary.unclassified or summary.pre_start_errors
                          or summary.not_started or counts.get(AccountStatus.INTERRUPTED, 0))
        zero = bool(started and not incomplete and not errors and all(
            o.works and o.works.filtered == 0 for o in started))
        base = Diagnosis(anomalies=len(set(summary.completed_with_anomaly)),
                         errors=errors, zero=zero, incomplete=incomplete)
        return cls(tuple(summary.located.segments) if summary.located.reliable else (),
                   summary.planned_count, frozenset(o.task_index for o in started), base)


_PREFIX = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\[(?:INFO|WARNING|ERROR)\]:\s*")
_ANCHOR = re.compile(r"共有\s*(\d{1,9})\s*个账号的作品等待下载")
_END = re.compile(r"程序共处理\s*(\d{1,9})\s*个账号[，,]\s*成功\s*\d+\s*个[，,]\s*失败\s*\d+\s*个")
_ACTION = re.compile(r"作品 (\d{1,24}) 下载未完成，尝试(刷新原画地址|回退到接口最佳候选地址|切换同一画质的备用地址)")
_VIDEO = re.compile(r"【视频】(.{1,512}?) (文件下载成功|文件下载失败|下载中断，错误信息：.*)")
_NON_VIDEO_SUCCESS = re.compile(r"【(实况|图集)】.{1,512} 文件下载成功")
# Match whole decimal fields only. Never infer a work from a nearby line.
_ID = re.compile(r"(?<!\d)[0-9]{15,24}(?!\d)")
_LIMIT = 100_000


class _Evidence:
    def __init__(self, source):
        self.source = source
        self.started = set()
        self.current = None
        self.anchor = self.end = self.invalid = False
        self.refresh = set()
        self.fallback = set()
        self.backup = set()
        self.pending = set()
        self.results = {}
        self.interrupted = set()
        self.finished = {}
        self.last_index = 0
        self.recognised = False
        self.non_video_downloads = set()

    def line(self, raw):
        if self.invalid:
            return
        text = _PREFIX.sub("", raw, count=1).strip()
        if match := _ANCHOR.fullmatch(text):
            self.invalid = self.anchor or int(match[1]) != self.source.planned
            self.anchor = True
            return
        if not self.anchor:
            return
        if match := _START_RE.fullmatch(text):
            index = int(match[1])
            self.invalid = self.end or index <= self.last_index or index not in self.source.accounts
            self.last_index = index
            self.started.add(index)
            self.current = index
            return
        if match := _END.match(text):
            self.invalid = self.end or int(match[1]) != self.source.planned
            self.end = True
            self.current = None
            return
        if (len(self.finished) + len(self.interrupted) + len(self.pending)
                + len(self.refresh) + len(self.backup) >= _LIMIT):
            self.invalid = True
            return
        if match := _ACTION.fullmatch(text):
            if self.current is None:
                self.invalid = True
                return
            self.recognised = True
            work, action = match.groups()
            if action.startswith("刷新"):
                self.refresh.add(work)
            elif action.startswith("切换"):
                self.backup.add(work)
            else:
                self.fallback.add(work)
                self.pending.add((self.current, work))
            # A result before the most recent switch cannot settle it.
            self.results.pop((self.current, work), None)
            return
        if text.startswith("作品 ") and "下载未完成，尝试" in text:
            self.invalid = True
            return
        if not text.startswith("【视频】"):
            if match := _NON_VIDEO_SUCCESS.fullmatch(text):
                if self.current is None:
                    self.invalid = True
                else:
                    self.non_video_downloads.add(match[1])
            return
        match = _VIDEO.fullmatch(text)
        if not match:
            if "下载中断" in text or text.endswith(("文件下载成功", "文件下载失败")):
                self.invalid = True
            return
        if self.current is None:
            self.invalid = True
            return
        name, event = match.groups()
        key = self.current, name
        ids = _ID.findall(name)
        item = (self.current, ids[0]) if len(ids) == 1 else None
        if event.startswith("下载中断"):
            self.interrupted.add(key)
            self.results.pop(item, None)
            if key in self.finished:
                self.finished[key] = None
            return
        success = event == "文件下载成功"
        self.finished[key] = success if key not in self.finished else None
        if item in self.pending:
            self.results[item] = success if item not in self.results and self.finished[key] is not None else None

    def finish(self, truncated):
        base = self.source.base
        if (truncated or self.invalid or not self.end or not self.anchor
                or self.started != self.source.accounts):
            return replace(base, state="partial" if base.anomalies or base.errors else "unavailable")
        if not self.recognised and not self.finished and not self.interrupted and not base.zero:
            if self.non_video_downloads and not (base.incomplete or base.errors or base.anomalies):
                return replace(base, state="not_applicable",
                               non_video_downloads=tuple(sorted(self.non_video_downloads)))
            return replace(base, state="unavailable")
        # A work appearing in multiple accounts must settle independently.
        outcomes = {}
        for key in self.pending:
            value = self.results.get(key)
            work = key[1]
            if work in outcomes and outcomes[work] != value:
                value = None
            outcomes[work] = value
        recovered = sum(self.finished.get(key) is True for key in self.interrupted)
        return replace(base, state="done", refreshed=len(self.refresh), attempted=len(self.fallback),
                       both=len(self.refresh & self.fallback), backup=len(self.backup),
                       succeeded=sum(v is True for v in outcomes.values()),
                       failed=sum(v is False for v in outcomes.values()),
                       recovered=recovered, ambiguous_files=recovered != len(self.interrupted),
                       zero=base.zero and not (self.recognised or self.interrupted or self.finished))


def diagnose(source: Source, context=None) -> Diagnosis:
    if not source.segments:
        return replace(source.base, state="partial" if source.base.anomalies or source.base.errors else "unavailable")
    evidence = _Evidence(source)
    _, _, truncated, _ = _scan_segments(source.segments, evidence.line, context=context)
    return evidence.finish(truncated)

