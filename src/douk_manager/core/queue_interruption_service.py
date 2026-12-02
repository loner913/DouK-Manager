"""Queue-scoped barriers and resume ownership. No Qt or process launching."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from .interrupted_evidence import evidence_position, final_evidence
from .interrupted_queue import (InterruptedQueueError, QueueSnapshot, RuntimeEvent, PostStatus, digest, freeze_json,
                                parse_json, project_post_states, require, identifier)
from .queue_resume_plan import validate_confirmation, build_resume_plan, confirm_resume_plan


@dataclass(frozen=True)
class SavedQueueSummary:
    snapshot_id: str | None
    name: str
    created_at: str
    state: str
    review_reason_code: str | None = None


@dataclass(frozen=True)
class SavedQueuePreview:
    snapshot: object = field(repr=False)
    plan: object = field(repr=False)
    revision: int
    state: str
    evidence: dict = field(repr=False)
    events: tuple = field(repr=False)
    history: tuple = field(repr=False)
    current_options: tuple = ()
    post_states: tuple = ()


@dataclass
class QueueContext:
    baseline: QueueSnapshot = field(repr=False)
    paths: tuple = field(default=(), repr=False)
    generation: str = ""
    completed: list = field(default_factory=list)
    current_template_id: str | None = None
    run: object = field(default=None, repr=False)
    events: list = field(default_factory=list, repr=False)
    confirmed: object = field(default=None, repr=False)
    baseline_error: str | None = None
    skipped_pending: tuple[tuple[str, int, str], ...] = ()


class QueueInterruptionService:
    def __init__(self, store, activation):
        self.store, self.activation = store, activation
        self.context = None
        self.phase = "IDLE"
        self.operation_id = None
        self.saved = None
        self.deferred = None
        self.stopped = False
        self.archive_started = False
        self._lock = RLock()

    @property
    def blocking(self):
        return self.phase in {"CAPTURE_BARRIER", "SAVING_PLAN", "PLAN_SAVED", "WAIT_EXIT", "ARCHIVING_FINAL_EVIDENCE"} or (
            self.phase == "REVIEW_REQUIRED" and not self.stopped)

    @staticmethod
    def _has_resumed(snapshot, events):
        return any(event.kind == "RUN_STATUS" and event.run_id != snapshot.source_run_id
                   and event.status in {"RUNNING", "FINISHED", "INTERRUPTED"} for event in events)

    def list_saved(self):
        result = []
        for item, snapshot in self.store.iter_snapshot_listings():
            name, created, state = "待核对记录", "", item.state
            reason = getattr(item, "review_reason_code", None)
            if state != "REVIEW_REQUIRED" or not isinstance(reason, str) or reason not in {
                "ORIGINAL_TEMPLATE_MISSING", "GROUP_CONTENT_CHANGED", "DUPLICATE_SNAPSHOT_ID"
            }:
                reason = None
            if snapshot is not None:
                try:
                    name = snapshot.templates[0].name if snapshot.templates else "已保存队列"
                    created = snapshot.created_at
                    events = self.store._read_snapshot_events(snapshot, self.store.root / item.entry_name)
                    if self._has_resumed(snapshot, events):
                        state = "HISTORICAL"
                except (ValueError, OSError):
                    state = "REVIEW_REQUIRED"
                    reason = None
            result.append(SavedQueueSummary(item.snapshot_id, name, created, state, reason))
        return tuple(result)

    def preview_saved(self, snapshot_id, master, *, run_overrides=None, current_options=(), date_rules=None):
        identifier(snapshot_id)
        try:
            lineage, superseded = self.store.read_preview_lineage(snapshot_id)
            snapshot = lineage[0]
            events = self.store._read_snapshot_events(snapshot)
        except (ValueError, OSError):
            raise InterruptedQueueError("SNAPSHOT_REQUIRES_REVIEW") from None
        evidence = self.store._read_snapshot_evidence(snapshot)
        position = evidence_position(snapshot, evidence)
        consumed = superseded or self._has_resumed(snapshot, events)
        history = []
        run_ids = dict.fromkeys(e.run_id for e in events if e.kind == "RUN_STATUS" and e.run_id != snapshot.source_run_id)
        for run_id in run_ids:
            group = self.store._read_prepared_group(snapshot, run_id)
            # Use the store's confined reader and expose only whitelisted facts.
            plan = self.store._read_json(group.directory / "plan.json")
            status = next(e.status for e in reversed(events) if e.kind == "RUN_STATUS" and e.run_id == run_id)
            history.append(dict(run_id=run_id, status=status,
                pending=tuple((p["ordinal"], p["a_number"], p["reason"]) for p in plan["pending"]),
                options=tuple((t["ordinal"], t["run_options"].get("batch_accounts"),
                               t["run_options"].get("rest_seconds")) for t in plan["templates"]),
                dates=tuple(plan.get("date_details", ()))))
        # A second interruption keeps original defaults in the child snapshot;
        # its source run's actual dates remain in the parent's prepared plan.
        parent_events = [self.store._read_snapshot_events(parent) for parent in lineage[1:]]
        for parent, saved_events in zip(lineage[1:], parent_events):
            parent_runs = {e.run_id for e in saved_events if e.kind == "RUN_STATUS"}
            if snapshot.source_run_id in parent_runs and snapshot.source_run_id != parent.source_run_id:
                group = self.store._read_prepared_group(parent, snapshot.source_run_id)
                prior = self.store._read_json(group.directory / "plan.json")
                if prior.get("date_details"):
                    status = next((e.status for e in reversed(events) if e.kind == "RUN_STATUS"
                                   and e.run_id == snapshot.source_run_id), "UNKNOWN")
                    history.append(dict(run_id=snapshot.source_run_id, status=status,
                        pending=tuple((p["ordinal"], p["a_number"], p["reason"]) for p in prior["pending"]),
                        options=tuple((t["ordinal"], t["run_options"].get("batch_accounts"),
                                       t["run_options"].get("rest_seconds")) for t in prior["templates"]),
                        dates=tuple(prior["date_details"])))
                break
        plan = build_resume_plan(snapshot, position, master, run_option_overrides=run_overrides, date_rules=date_rules)
        post_states = project_post_states(
            tuple(event for saved_events in reversed(parent_events) for event in saved_events) + events,
            recovering=True,
        )
        return SavedQueuePreview(snapshot, plan, len(events), "HISTORICAL" if consumed else "SAVED",
                                 evidence, events, tuple(history), tuple(current_options),
                                 tuple((key, str(getattr(value, "value", value))) for key, value in post_states.items()))

    def confirm_saved(self, preview, master, *, accepted_pending):
        require(isinstance(preview, SavedQueuePreview), "INVALID_PREVIEW")
        latest = self.preview_saved(preview.snapshot.snapshot_id, master,
            run_overrides=parse_json(preview.plan.run_option_overrides_json), current_options=preview.current_options,
            date_rules=parse_json(preview.plan.date_rules_json))
        require(latest.state != "HISTORICAL", "SNAPSHOT_SUPERSEDED")
        require(latest.revision == preview.revision, "STALE_REVISION")
        require(latest.plan.fingerprint == preview.plan.fingerprint, "PREVIEW_CHANGED")
        return confirm_resume_plan(preview.plan, preview.snapshot, master, confirmation_id=str(uuid4()),
                                   expected_revision=preview.revision, accept_pending=accepted_pending)

    def mark_reviewed(self, snapshot_id, run_id, template_id, *, expected_revision):
        snapshot = self.store.load_snapshot(snapshot_id)
        events = self.store.read_events(snapshot_id)
        require(run_id == snapshot.source_run_id or any(e.run_id == run_id for e in events), "REVIEW_TARGET_CHANGED")
        position = evidence_position(snapshot, self.store.read_final_evidence(snapshot_id))
        require(template_id is not None and template_id in {t.template_id for t in snapshot.templates}, "REVIEW_TARGET_CHANGED")
        if run_id == snapshot.source_run_id:
            require(template_id == position.current_template_id, "REVIEW_TARGET_CHANGED")
        else:
            require(template_id in self.store.load_prepared_group(snapshot_id, run_id).template_ids, "REVIEW_TARGET_CHANGED")
        return self.store.append_event(snapshot_id, RuntimeEvent("MANUAL_REVIEW", run_id, "CHECKED", template_id),
                                       expected_revision=expected_revision)

    def bind(self, templates, paths=(), post_options=None):
        with self._lock:
            require(not self.blocking, "INTERRUPTION_BUSY")
            require(self.context is None or self.phase != "RUNNING", "QUEUE_CONTEXT_ACTIVE")
            baseline = QueueSnapshot(str(uuid4()), str(uuid4()), str(uuid4()),
                                     datetime.now(timezone.utc).isoformat(), tuple(templates),
                                     freeze_json(post_options or {}))
            self.context = QueueContext(baseline, tuple(paths))
            self.phase, self.operation_id, self.saved, self.deferred = "RUNNING", None, None, None
            return baseline.original_queue_id

    def bind_run(self, run, configuration, generation):
        with self._lock:
            ctx = self.context
            require(ctx is not None and not self.blocking, "QUEUE_CONTEXT_REQUIRED")
            if ctx.confirmed is None:
                index = len(ctx.completed)
                require(index < len(ctx.baseline.templates), "INVALID_TEMPLATE_ORDER")
                template = ctx.baseline.templates[index]
                if digest(configuration) != digest(template.configuration()):
                    ctx.baseline_error = "ORIGINAL_INPUT_CHANGED"
            else:
                template = next(t for t in ctx.baseline.templates if t.template_id == ctx.current_template_id)
            ctx.current_template_id, ctx.run, ctx.generation = template.template_id, run, str(generation)
            run.interrupted_queue_id = ctx.baseline.original_queue_id
            run.interrupted_template_id = template.template_id

    def complete_template(self, run):
        ctx = self.context
        if ctx is None or ctx.run is not run or self.blocking:
            return
        ids = tuple(t.template_id for t in ctx.baseline.templates)
        tid = ctx.current_template_id
        if tid not in ctx.completed:
            skipped_ids = {entry[0] for entry in ctx.skipped_pending}
            require(set(ids[:ids.index(tid)]) == set(ctx.completed) | skipped_ids, "INVALID_TEMPLATE_ORDER")
            ctx.completed.append(tid)

    def begin_capture(self, operation_id, generation, cancel_shutdown):
        with self._lock:
            identifier(operation_id)
            ctx = self.context
            require(ctx is not None and self.phase == "RUNNING" and not ctx.baseline_error, "CAPTURE_NOT_AVAILABLE")
            require(str(generation) == ctx.generation, "STALE_QUEUE_GENERATION")
            require(not any(v == PostStatus.RUNNING for v in self.post_states().values()), "POST_ACTION_BUSY")
            cancel_shutdown()
            self.operation_id, self.phase, self.stopped = operation_id, "CAPTURE_BARRIER", False
            self.deferred, self.archive_started = None, False
            self.saved = replace(ctx.baseline, snapshot_id=str(uuid4()),
                                 source_run_id=(ctx.confirmed.resume_run_id if ctx.confirmed else ctx.baseline.source_run_id),
                                 created_at=datetime.now(timezone.utc).isoformat(),
                                 parent_snapshot_id=(ctx.baseline.snapshot_id if ctx.confirmed else None))
            return self.saved.snapshot_id

    def save_and_request_stop(self, operation_id, stop):
        with self._lock:
            require(operation_id == self.operation_id and self.phase == "CAPTURE_BARRIER", "STALE_OPERATION")
            self.phase = "SAVING_PLAN"
        try:
            self.store.capture_snapshot(self.saved)
            for event in self.context.events:
                self.store.append_event(self.saved.snapshot_id, event, expected_revision=self.store.revision(self.saved.snapshot_id))
        except Exception:
            self.phase = "RUNNING"  # Deferred normal decision is consumed by the GUI thread once.
            raise
        self.phase = "PLAN_SAVED"
        try:
            self.stopped = self.context.run is None or stop(self.context.run) is True
            self.phase = "WAIT_EXIT" if self.stopped else "REVIEW_REQUIRED"
        except Exception:
            self.phase = "REVIEW_REQUIRED"
            raise
        return self.phase

    def completion_mode(self, run, assessment):
        if self.context is None or self.context.run is not run or not self.blocking:
            return None
        self.deferred = (run, assessment)
        if self.stopped and self.phase == "WAIT_EXIT":
            return "archive"
        if self.phase == "REVIEW_REQUIRED" and self.saved is not None and not run.running:
            # The first check may have raced with child-process exit. The archive
            # worker still has to prove the stop before writing final evidence.
            return "archive"
        return "defer"

    def take_deferred(self):
        value, self.deferred = self.deferred, None
        return value

    def finalize(self, operation_id, *, stopped, normally_finished=False):
        require(operation_id == self.operation_id and self.saved is not None, "STALE_OPERATION")
        require(self.phase in {"WAIT_EXIT", "REVIEW_REQUIRED", "ARCHIVING_FINAL_EVIDENCE"}, "INVALID_CAPTURE_PHASE")
        require(stopped is True, "STOP_NOT_CONFIRMED")
        self.stopped, self.phase = True, "ARCHIVING_FINAL_EVIDENCE"
        ctx = self.context
        run = ctx.run
        current = ctx.current_template_id
        completed = list(ctx.completed)
        if current in completed:
            current = None  # Main/summary already completed, e.g. between templates.
        numbers = tuple(p.a_number for p in getattr(run, "planned_accounts", ())) if run else None
        value = final_evidence(self.saved, current_template_id=current, completed_template_ids=completed,
                               skipped_pending=ctx.skipped_pending,
                               summary=getattr(run, "_summary_result", None), engine_stopped=True,
                               normally_finished=normally_finished and current is not None,
                               execution_numbers=numbers,
                               progress=getattr(run, "_progress_snapshot", None),
                               progress_owned=(getattr(run, "interrupted_queue_id", None) == self.saved.original_queue_id
                                   and getattr(run, "interrupted_template_id", None) == current))
        self.store.publish_final_evidence(self.saved.snapshot_id, value)
        self.store.append_event(self.saved.snapshot_id, RuntimeEvent("RUN_STATUS", self.saved.source_run_id,
                                "FINISHED" if value["position"]["kind"] == "finished" else "INTERRUPTED"),
                                expected_revision=self.store.revision(self.saved.snapshot_id))
        self.phase = "ORIGINAL_FINISHED" if value["position"]["kind"] == "finished" else "READY_TO_RESUME"
        return self.phase

    def prepare(self, confirmed, master_provider):
        require(not self.blocking and not self.activation.pending(), "INTERRUPTION_BUSY")
        require(self.context is None or self.phase != "RUNNING", "QUEUE_CONTEXT_ACTIVE")
        snapshot = self.store.load_snapshot(confirmed.plan.snapshot_id)
        position = evidence_position(snapshot, self.store.read_final_evidence(snapshot.snapshot_id))
        require(position == confirmed.plan.position, "FINAL_POSITION_CHANGED")
        validate_confirmation(confirmed, snapshot, master_provider())
        group = self.store.prepare_resume_group(confirmed, master_provider=master_provider)
        self.context = QueueContext(snapshot, completed=list(position.completed_template_ids), confirmed=confirmed,
                                    skipped_pending=position.skipped_pending)
        self.phase, self.operation_id, self.saved, self.deferred = "RUNNING", None, None, None
        return group

    def next_template(self):
        ctx = self.context
        require(ctx is not None and ctx.confirmed is not None and not self.blocking, "RESUME_CONTEXT_REQUIRED")
        return next((t for t in ctx.confirmed.plan.templates if t.template_id not in ctx.completed), None)

    def resume_inputs_locked(self, master):
        ctx, template = self.context, self.next_template()
        require(template is not None, "RESUME_FINISHED")
        validate_confirmation(ctx.confirmed, ctx.baseline, master)
        configuration, options = self.store.read_prepared_template(ctx.baseline.snapshot_id,
                                                                 ctx.confirmed.resume_run_id, template.template_id)
        require(configuration == template.configuration() and options == template.run_options(), "PLAN_CHANGED")
        earlier = {t.template_id for t in ctx.baseline.templates[:template.ordinal - 1]}
        processed = set(ctx.completed) | {entry[0] for entry in ctx.skipped_pending}
        ctx.skipped_pending += tuple((p.template_id, p.a_number, p.reason) for p in ctx.confirmed.plan.pending
                                     if p.template_id in earlier - processed)
        ctx.current_template_id = template.template_id
        return configuration, options

    def resume_started(self, run):
        ctx = self.context
        ctx.run = run
        self.store.append_event(ctx.baseline.snapshot_id, RuntimeEvent("RUN_STATUS", ctx.confirmed.resume_run_id, "RUNNING"),
                                expected_revision=self.store.revision(ctx.baseline.snapshot_id))

    def post_options(self):
        ctx = self.context
        return parse_json(ctx.baseline.original_post_options_json) if ctx and ctx.confirmed else None

    def post_states(self):
        ctx = self.context
        if ctx is None:
            return {}
        events = self.store._lineage_events(ctx.baseline) if ctx.confirmed else ()
        return project_post_states(tuple(events) + tuple(ctx.events), recovering=False)

    def post_event(self, timing, action, status):
        ctx = self.context
        if ctx is None:
            return
        event = RuntimeEvent("POST_STATUS", ctx.confirmed.resume_run_id if ctx.confirmed else ctx.baseline.source_run_id,
                             status, ctx.current_template_id if timing == "batch" else None, timing, action)
        # Validate transitions before either memory or durable state changes.
        events = self.store._lineage_events(ctx.baseline) if ctx.confirmed else ()
        project_post_states(tuple(events) + tuple(ctx.events) + (event,), recovering=False)
        if ctx.confirmed:
            self.store.append_event(ctx.baseline.snapshot_id, event, expected_revision=self.store.revision(ctx.baseline.snapshot_id))
        else:
            ctx.events.append(event)

    def release(self):
        require(not self.blocking, "INTERRUPTION_BUSY")
        require(not self.activation.pending(), "ACTIVATION_UNRESOLVED")
        if self.context and self.context.confirmed and self.phase == "RUNNING":
            ctx = self.context
            status = "FINISHED" if self.next_template() is None else "FAILED"
            self.store.append_event(ctx.baseline.snapshot_id, RuntimeEvent("RUN_STATUS", ctx.confirmed.resume_run_id, status),
                                    expected_revision=self.store.revision(ctx.baseline.snapshot_id))
        self.context = None
        self.phase = "IDLE"
