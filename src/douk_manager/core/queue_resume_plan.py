"""Pure snapshot-scoped planning. It never activates settings or starts work."""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import uuid4

from .interrupted_queue import (
    InterruptionPosition, QueueSnapshot, digest, freeze_json, identity_key,
    identifier, parse_json, require,
)
from .resume_dates import normalize_date_rules, apply_template_dates
from .task_dates import date_groups


@dataclass(frozen=True)
class PendingAccount:
    template_id: str
    ordinal: int
    a_number: int
    reason: str

    def to_dict(self) -> dict:
        return dict(template_id=self.template_id, ordinal=self.ordinal,
                    a_number=self.a_number, reason=self.reason)


@dataclass(frozen=True)
class ResumeTemplate:
    template_id: str
    ordinal: int
    numbers: tuple[int, ...]
    configuration_json: str = field(repr=False)
    run_options_json: str = field(repr=False)

    def configuration(self) -> dict:
        return parse_json(self.configuration_json)

    def run_options(self) -> dict:
        return parse_json(self.run_options_json)

    def to_dict(self) -> dict:
        return dict(template_id=self.template_id, ordinal=self.ordinal,
                    numbers=list(self.numbers), configuration=self.configuration(),
                    run_options=self.run_options())


@dataclass(frozen=True)
class ResumePlan:
    snapshot_id: str
    original_queue_id: str
    snapshot_digest: str
    position: InterruptionPosition
    templates: tuple[ResumeTemplate, ...]
    pending: tuple[PendingAccount, ...]
    master_scope: tuple[int, ...]
    master_scope_revision: str
    original_post_options_json: str = field(repr=False)
    configuration_overrides_json: str = field(repr=False)
    run_option_overrides_json: str = field(repr=False)
    review_reason: str | None = None
    conservative_reason: str | None = None
    date_rules_json: str = field(default="{}", repr=False)
    date_details_json: str = field(default='{"accounts":[]}', repr=False)

    def to_dict(self) -> dict:
        value = dict(snapshot_id=self.snapshot_id, original_queue_id=self.original_queue_id,
                    snapshot_digest=self.snapshot_digest, position=self.position.to_dict(),
                    templates=[t.to_dict() for t in self.templates],
                    pending=[p.to_dict() for p in self.pending], master_scope=list(self.master_scope),
                    master_scope_revision=self.master_scope_revision,
                    original_post_options=parse_json(self.original_post_options_json),
                    configuration_overrides=parse_json(self.configuration_overrides_json),
                    run_option_overrides=parse_json(self.run_option_overrides_json),
                    review_reason=self.review_reason, conservative_reason=self.conservative_reason)
        if parse_json(self.date_rules_json):
            value.update(date_rules=parse_json(self.date_rules_json), date_details=parse_json(self.date_details_json)["accounts"])
        return value

    @property
    def fingerprint(self) -> str:
        return digest(self.to_dict())


@dataclass(frozen=True)
class ConfirmedResumePlan:
    plan: ResumePlan
    confirmation_id: str
    resume_run_id: str
    expected_revision: int
    accepted_pending: bool
    plan_digest: str

    def __post_init__(self) -> None:
        require(isinstance(self.plan, ResumePlan), "INVALID_CONFIRMATION")
        identifier(self.confirmation_id)
        identifier(self.resume_run_id)
        require(type(self.expected_revision) is int and self.expected_revision >= 0, "INVALID_REVISION")
        require(type(self.accepted_pending) is bool, "INVALID_CONFIRMATION")


def _master_rows(master: dict) -> list:
    require(isinstance(master, dict) and isinstance(master.get("accounts_urls"), list), "INVALID_MASTER")
    return master["accounts_urls"]


def master_scope_revision(master: dict, numbers: tuple[int, ...]) -> str:
    rows = _master_rows(master)
    scoped = []
    for number in numbers:
        row = rows[number - 1] if number <= len(rows) else None
        scoped.append(dict(a_number=number, identity=identity_key(row),
                           enabled=isinstance(row, dict) and row.get("enable", True) is True))
    return digest(dict(accounts=scoped))


def _overrides(snapshot: QueueSnapshot, config: dict | None, runtime: dict | None) -> tuple[str, str]:
    config_json, runtime_json = freeze_json(config or {}), freeze_json(runtime or {})
    configs, runtimes = parse_json(config_json), parse_json(runtime_json)
    known = {t.template_id: t for t in snapshot.templates}
    require(set(configs) <= set(known) and set(runtimes) <= set(known), "INVALID_PARAMETER_TEMPLATE")
    reserved = {"cookie", "accounts_urls", "run_command", "token", "access_token", "refresh_token", "authorization", "password"}
    for tid, values in configs.items():
        require(isinstance(values, dict), "INVALID_PARAMETER_OVERRIDE")
        require(all(isinstance(k, str) and k.lower() not in reserved and k in known[tid].configuration()
                    for k in values), "INVALID_PARAMETER_OVERRIDE")
    for values in runtimes.values():
        require(isinstance(values, dict) and set(values) <= {"batch_accounts", "rest_seconds", "shutdown_after"},
                "INVALID_RUNTIME_OVERRIDE")
        for key, value in values.items():
            if key == "shutdown_after":
                require(type(value) is bool, "INVALID_RUNTIME_OVERRIDE")
            else:
                require(type(value) is int and value >= (1 if key == "batch_accounts" else 0), "INVALID_RUNTIME_OVERRIDE")
    return config_json, runtime_json


def build_resume_plan(snapshot: QueueSnapshot, position: InterruptionPosition, master: dict, *,
                      configuration_overrides: dict | None = None,
                      run_option_overrides: dict | None = None,
                      date_rules: dict | None = None) -> ResumePlan:
    require(isinstance(snapshot, QueueSnapshot) and isinstance(position, InterruptionPosition), "INVALID_PLAN_INPUT")
    rows = _master_rows(master)
    config_json, runtime_json = _overrides(snapshot, configuration_overrides, run_option_overrides)
    configs, runtimes = parse_json(config_json), parse_json(runtime_json)
    ids = tuple(t.template_id for t in snapshot.templates)
    dates = normalize_date_rules(date_rules, ids)
    date_details = []
    review = None
    start = position.processed_prefix_length(snapshot)
    conservative = None
    if start is None:
        review = "INCONSISTENT_COMPLETED_TEMPLATES"
    elif not position.engine_stopped:
        review = "STOP_NOT_CONFIRMED"
    elif not position.evidence_final:
        review = "FINAL_EVIDENCE_NOT_FIXED"
    elif position.kind == "unknown_template":
        review = "TEMPLATE_UNKNOWN"
    elif position.kind == "finished":
        if start != len(ids):
            review = "INCONSISTENT_FINISHED_QUEUE"
    elif position.kind == "within_template" and (start >= len(ids) or position.current_template_id != ids[start]):
        review = "TEMPLATE_UNKNOWN"
    elif position.kind == "between_templates" and (position.current_template_id is not None or position.last_confirmed_a_number is not None):
        review = "INCONSISTENT_POSITION"

    candidates: list[tuple] = []
    if review is None and position.kind != "finished":
        for offset, template in enumerate(snapshot.templates[start:]):
            numbers = template.effective_numbers
            if offset == 0 and position.kind == "within_template":
                anchor = position.last_confirmed_a_number
                if anchor is None or anchor not in numbers:
                    conservative = "CURRENT_TEMPLATE_FROM_FIRST_ACCOUNT"
                else:
                    index = numbers.index(anchor)
                    numbers = numbers[max(0, index - 9):]
            candidates.append((template, numbers))
    scope = tuple(sorted({number for _, numbers in candidates for number in numbers}))
    prepared, pending = [], []
    if review is None:
        ordinals = {template.template_id: template.ordinal for template in snapshot.templates}
        pending.extend(PendingAccount(tid, ordinals[tid], number, reason)
                       for tid, number, reason in position.skipped_pending)
    for template, numbers in candidates:
        configuration = template.configuration()
        original_rows = configuration["accounts_urls"]
        eligible = []
        for number in numbers:
            current = rows[number - 1] if number <= len(rows) else None
            reason = None
            if not isinstance(current, dict) or not identity_key(current):
                reason = "ACCOUNT_MISSING"
            elif identity_key(current) != identity_key(original_rows[number - 1]):
                reason = "IDENTITY_CHANGED"
            elif current.get("enable", True) is not True:
                reason = "PERMANENTLY_DISABLED"
            if reason:
                pending.append(PendingAccount(template.template_id, template.ordinal, number, reason))
            else:
                eligible.append(number)
        selected = set(eligible)
        for number, row in enumerate(original_rows, start=1):
            row["enable"] = number in selected
        configuration.update(configs.get(template.template_id, {}))
        if dates:
            date_details.extend(apply_template_dates(configuration, rows, template.template_id,
                template.ordinal, tuple(eligible), dates.get(template.template_id)))
        options = template.run_options()
        options["shutdown_after"] = False
        options.update(runtimes.get(template.template_id, {}))
        if eligible:
            prepared.append(ResumeTemplate(template.template_id, template.ordinal, tuple(eligible),
                                           freeze_json(configuration), freeze_json(options)))
    return ResumePlan(snapshot.snapshot_id, snapshot.original_queue_id, snapshot.fingerprint, position,
                      tuple(prepared), tuple(pending), scope, master_scope_revision(master, scope),
                      snapshot.original_post_options_json, config_json, runtime_json, review, conservative,
                      freeze_json(dates), freeze_json(dict(accounts=date_details)))


def validate_confirmation(confirmed: ConfirmedResumePlan, snapshot: QueueSnapshot, master: dict) -> None:
    require(isinstance(confirmed, ConfirmedResumePlan), "INVALID_CONFIRMATION")
    plan = confirmed.plan
    require(plan.snapshot_id == snapshot.snapshot_id and plan.original_queue_id == snapshot.original_queue_id
            and plan.snapshot_digest == snapshot.fingerprint, "SNAPSHOT_CHANGED")
    require(plan.fingerprint == confirmed.plan_digest, "PLAN_CHANGED")
    require(plan.review_reason is None and bool(plan.templates), "PLAN_NOT_RUNNABLE")
    require(not plan.pending or confirmed.accepted_pending, "PENDING_ACCOUNTS_REQUIRE_CONFIRMATION")
    require(master_scope_revision(master, plan.master_scope) == plan.master_scope_revision, "MASTER_CHANGED")
    rebuilt = build_resume_plan(snapshot, plan.position, master,
                                configuration_overrides=parse_json(plan.configuration_overrides_json),
                                run_option_overrides=parse_json(plan.run_option_overrides_json),
                                date_rules=parse_json(plan.date_rules_json))
    require(rebuilt.fingerprint == plan.fingerprint, "PLAN_CHANGED")
    for template in rebuilt.templates:
        date_groups(template.configuration()["accounts_urls"], template.numbers,
                    source=f"续跑模板 {template.ordinal}")


def confirm_resume_plan(plan: ResumePlan, snapshot: QueueSnapshot, master: dict, *, confirmation_id: str,
                        expected_revision: int, accept_pending: bool = False,
                        resume_run_id: str | None = None) -> ConfirmedResumePlan:
    confirmed = ConfirmedResumePlan(plan, confirmation_id, resume_run_id or str(uuid4()),
                                    expected_revision, accept_pending, plan.fingerprint)
    validate_confirmation(confirmed, snapshot, master)
    return confirmed
