"""Whitelisted final facts; raw native text and account identities stay private."""
from __future__ import annotations

import hashlib

from .interrupted_queue import InterruptionPosition, exact, require


def final_evidence(snapshot, *, current_template_id, completed_template_ids=(),
                   summary=None, engine_stopped=False, normally_finished=False, execution_numbers=None,
                   progress=None, progress_owned=False, skipped_pending=()):
    ids = tuple(t.template_id for t in snapshot.templates)
    completed = tuple(completed_template_ids)
    previous = InterruptionPosition("between_templates", completed, skipped_pending=skipped_pending)
    prefix_length = previous.processed_prefix_length(snapshot)
    require(prefix_length is not None, "INCONSISTENT_COMPLETED_TEMPLATES")
    template = next((t for t in snapshot.templates if t.template_id == current_template_id), None)
    numbers = tuple(execution_numbers) if execution_numbers is not None else (template.effective_numbers if template else ())
    require(template is None or numbers == tuple(n for n in template.effective_numbers if n in set(numbers)), "EVIDENCE_IDENTITY_CHANGED")
    gaps, facts, sources = [], [], []
    anchor = None
    reliable = (template is not None and summary is not None
                and getattr(summary, "reliable", False) is True
                and getattr(getattr(summary, "located", None), "reliable", False) is True
                and getattr(summary, "planned_count", None) == len(numbers))
    if reliable:
        indices = []
        for outcome in summary.started_outcomes:
            n, index = outcome.a_number, outcome.task_index
            require(type(index) is int and 1 <= index <= len(numbers)
                    and numbers[index - 1] == n, "EVIDENCE_IDENTITY_CHANGED")
            status = getattr(outcome.status, "value", outcome.status)
            require(status in {"downloaded", "all_skipped", "no_eligible_works", "private", "error", "interrupted"}, "INVALID_EVIDENCE_STATUS")
            facts.append(dict(task_index=index, a_number=n, status=status))
            indices.append(index)
        for number in summary.pre_start_errors:
            require(number in numbers, "EVIDENCE_IDENTITY_CHANGED")
            index = numbers.index(number) + 1
            facts.append(dict(task_index=index, a_number=number, status="pre_start_error"))
            indices.append(index)
        if indices:
            anchor = numbers[max(indices) - 1]
        for index, segment in enumerate(summary.located.segments, 1):
            # Only byte-range digests and ordinal source numbers are archived.
            # A native message containing a URL/Cookie is never copied verbatim.
            try:
                sha, remaining = hashlib.sha256(), segment.length
                with segment.path.open("rb") as stream:
                    stream.seek(segment.offset)
                    while remaining:
                        block = stream.read(min(65536, remaining))
                        if not block:
                            break
                        sha.update(block)
                        remaining -= len(block)
                if remaining:
                    gaps.append("SOURCE_TRUNCATED")
                else:
                    sources.append(dict(source_number=index, offset=segment.offset,
                                        bytes=segment.length, sha256=sha.hexdigest()))
            except OSError:
                gaps.append("SOURCE_UNAVAILABLE")
        if gaps:
            anchor = None
    else:
        gaps.append("FINAL_LOG_UNRELIABLE")
    if normally_finished and template is not None:
        require(prefix_length < len(ids) and template.template_id == ids[prefix_length],
                "INCONSISTENT_COMPLETED_TEMPLATES")
        completed += (template.template_id,)
        prefix_length += 1
        current_template_id = None
    if current_template_id is None:
        kind = "finished" if prefix_length == len(ids) else "between_templates"
    else:
        kind = "within_template" if template is not None else "unknown_template"
    position = InterruptionPosition(kind, completed, current_template_id if template is not None else None,
                                    anchor if kind == "within_template" else None,
                                    engine_stopped, True, skipped_pending)
    work_type = "未知"
    if (progress_owned is True and anchor is not None and kind == "within_template" and engine_stopped
            and getattr(progress, "unavailable", True) is False and getattr(progress, "mismatch", True) is False
            and getattr(progress, "planned", None) == len(numbers)
            and type(getattr(progress, "current", None)) is int and 1 <= progress.current <= len(numbers)
            and numbers[progress.current - 1] == anchor and getattr(progress, "work_type", None) in {"视频", "实况", "图集"}):
        work_type = progress.work_type
    return dict(schema_version=1, snapshot_id=snapshot.snapshot_id, snapshot_digest=snapshot.fingerprint,
                original_queue_id=snapshot.original_queue_id, source_run_id=snapshot.source_run_id,
                position=position.to_dict(), gaps=sorted(set(gaps)), facts=facts, sources=sources, work_type=work_type)


def evidence_position(snapshot, value):
    require(isinstance(value, dict), "INVALID_FINAL_EVIDENCE")
    keys = {"schema_version", "snapshot_id", "snapshot_digest", "original_queue_id", "source_run_id",
            "position", "gaps", "facts", "sources"}
    exact(value, keys | ({"work_type"} if "work_type" in value else set()))
    require(isinstance(value.get("work_type", "未知"), str)
            and value.get("work_type", "未知") in {"未知", "视频", "实况", "图集"}, "INVALID_WORK_TYPE")
    require(value["schema_version"] == 1 and all(value[k] == expected for k, expected in
            (("snapshot_id", snapshot.snapshot_id), ("snapshot_digest", snapshot.fingerprint),
             ("original_queue_id", snapshot.original_queue_id), ("source_run_id", snapshot.source_run_id))), "EVIDENCE_OWNER_CHANGED")
    position = dict(value["position"])
    position["completed_template_ids"] = tuple(position["completed_template_ids"])
    if "skipped_pending" in position:
        skipped = position["skipped_pending"]
        require(isinstance(skipped, list) and all(isinstance(entry, list) for entry in skipped), "INVALID_POSITION")
        position["skipped_pending"] = tuple(tuple(entry) for entry in skipped)
    return InterruptionPosition(**position)
