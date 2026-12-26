"""Display-only clock for one queue. Never drives cancellation or continuation."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .core.download_progress import DownloadProgressSnapshot
from .core.download_summary import DownloadSummary, _has_traceable_partial_details


def clock_text(seconds: float) -> str:
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


@dataclass(frozen=True)
class QueueMetric:
    value: int | None = None
    complete: bool = False


_UNKNOWN_METRICS = (QueueMetric(),) * 4


def template_metrics(summary: DownloadSummary | None, progress: DownloadProgressSnapshot | None):
    works = _UNKNOWN_METRICS[:3]
    if summary is not None and summary.located.reliable and (
        (summary.complete and summary.reliable) or _has_traceable_partial_details(summary)
    ):
        complete = (summary.complete and summary.reliable and not summary.lower_bound
                    and not summary.unidentified and not summary.unclassified)
        columns = []
        for field_name in ("filtered", "downloaded", "skipped"):
            values = [getattr(row.works, field_name) for row in summary.started_outcomes
                      if row.works is not None and getattr(row.works, field_name) is not None]
            columns.append(QueueMetric(sum(values), complete and len(values) == summary.started_count)
                           if values else QueueMetric())
        works = tuple(columns)
    files = QueueMetric()
    if (progress is not None and progress.logged_total == progress.planned and not progress.mismatch
            and (summary is None or (summary.located.reliable and summary.planned_count == progress.planned))):
        complete = (progress.files_complete and summary is not None
                    and summary.exit_code == 0)
        if progress.files or complete:
            files = QueueMetric(progress.files, complete)
    return (*works, files)


@dataclass
class TemplateTiming:
    name: str
    start: float
    stopped: float | None = None
    engine_seconds: int | None = None
    terminal_seen: bool = False
    estimate_allowed: bool = False
    review_enabled: bool = False
    review_start: float | None = None
    review_end: float | None = None
    outcome: str = ""
    processed: int | None = None
    lower_bound: bool = False
    metrics: tuple[QueueMetric, ...] = _UNKNOWN_METRICS

    def download(self, now):
        if self.engine_seconds is not None:
            return self.engine_seconds, "引擎自报"
        if self.terminal_seen and self.stopped is None:
            return None, "未确认"
        if self.stopped is None:
            return max(0, now - self.start), "计时中"
        if self.estimate_allowed:
            return max(0, self.stopped - self.start), "估算"
        return None, "未确认"

    def review(self, now):
        if self.review_start is not None:
            end = now if self.review_end is None else self.review_end
            return max(0, end - self.review_start), "观测中" if self.review_end is None else "观测值"
        if self.stopped is None:
            return None, "未开始"
        if self.review_enabled:
            return None, "未确认"
        return 0, "未等待"

    def values(self, now):
        download, source = self.download(now)
        wait, evidence = self.review(now)
        duration = source if download is None else f"{clock_text(download)}（{source}）"
        if evidence == "未等待":
            review = "— 未等待"
        elif wait is None:
            review = evidence
        else:
            review = ("少于 1 秒" if wait < 1 else clock_text(wait)) + f"（{evidence}）"
        return duration, review


@dataclass
class QueueTiming:
    start: float
    rows: list[TemplateTiming] = field(default_factory=list)
    run: object | None = None
    end: float | None = None
    reason: str = ""
    summary: DownloadSummary | None = None
    summary_state: str = ""

    @property
    def current(self) -> TemplateTiming:
        return self.rows[-1]

    def begin(self, run, now):
        if self.run is run or self.end is not None:
            return
        self.run = run
        self.summary = None
        self.summary_state = ""
        name = Path(str(getattr(run, "task_template", "") or "当前 settings.json")).name
        self.rows.append(TemplateTiming(name, now, review_enabled=bool(getattr(run, "pause_after_exit", False))))

    def owns(self, run):
        return self.run is run and self.end is None and bool(self.rows) and not self.current.outcome

    def observe_exit(self, run, now, *, marked):
        if not self.owns(run):
            return
        row = self.current
        if row.stopped is None:
            row.stopped = now
            row.review_enabled = bool(getattr(run, "pause_after_exit", False))
            row.estimate_allowed = marked
        self.progress(run)

    def progress(self, run):
        if not self.owns(run):
            return
        sample = getattr(run, "_progress_snapshot", None)
        if not isinstance(sample, DownloadProgressSnapshot):
            return
        row = self.current
        row.terminal_seen = sample.terminal_count is not None and not sample.mismatch and not sample.unavailable
        row.engine_seconds = sample.engine_seconds if row.terminal_seen else None
        if sample.logged_total is not None:
            row.processed = sample.completed
            row.lower_bound = sample.mismatch or sample.limited or sample.unavailable or sample.interrupted

    def observe_review(self, run, now):
        if self.owns(run) and self.current.review_start is None:
            self.current.review_start = now
            self.current.review_enabled = True

    def close_review(self, run, now):
        if self.owns(run) and self.current.review_start is not None and self.current.review_end is None:
            self.current.review_end = now

    def record_summary(self, run, summary: DownloadSummary) -> None:
        if self.owns(run) and self.summary is None:
            self.summary = summary
            self.current.metrics = template_metrics(summary, getattr(run, "_progress_snapshot", None))

    def finish(self, run, now, reason):
        if not self.owns(run):
            return False
        if self.current.stopped is None:
            self.observe_exit(run, now, marked=False)
        self.close_review(run, now)
        if self.summary is None:
            self.current.metrics = template_metrics(self.summary, getattr(run, "_progress_snapshot", None))
        self.current.outcome = reason
        return True

    def metric_totals(self):
        totals = []
        for column in zip(*(row.metrics for row in self.rows)):
            values = [metric.value for metric in column if metric.value is not None]
            unconfirmed = sum(not metric.complete for metric in column)
            totals.append((sum(values) if values else None, unconfirmed))
        return totals

    def totals(self, now):
        def total(readings, review=False):
            known = [v for v, _ in readings if v is not None]
            missing = sum(label == "未确认" for _, label in readings)
            if not known:
                return "未确认" if missing else "未开始"
            if review and all(label == "未等待" for _, label in readings):
                return "— 未等待"
            result = clock_text(sum(known))
            if review and sum(known) < 1 and any(label.startswith("观测") for _, label in readings):
                result = "少于 1 秒"
            if any(label == "估算" for _, label in readings):
                result += "（含估算）"
            if any(label in ("计时中", "观测中") for _, label in readings):
                result += "（进行中）"
            if missing:
                result += f"（已知小计，{missing} 项未确认）"
            return result
        return total([r.download(now) for r in self.rows]), total([r.review(now) for r in self.rows], True)

    def queue_text(self, planned):
        count = sum(bool(r.outcome) for r in self.rows)
        prefix = "至少 " if any(r.processed is None or r.lower_bound for r in self.rows) else ""
        people = sum(r.processed or 0 for r in self.rows)
        text = f"{prefix}{people:,}" if any(r.processed is not None for r in self.rows) else "未确认"
        return f"整队已结束 {count} / {planned} 个模板　·　处理人次 {text}（含当前模板，重复账号按次计）"

