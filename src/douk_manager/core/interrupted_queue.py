"""Immutable inputs for interrupted queues; no service or GUI dependencies."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import UUID


SCHEMA_VERSION = 1


class InterruptedQueueError(ValueError):
    """A fixed public code: never include configuration values or paths."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def require(condition: bool, code: str) -> None:
    if not condition:
        raise InterruptedQueueError(code)


def identifier(value: str) -> str:
    try:
        valid = isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        valid = False
    require(valid, "INVALID_ID")
    return value


def _pairs(items: list[tuple]) -> dict:
    result = {}
    for key, value in items:
        require(key not in result, "DUPLICATE_JSON_FIELD")
        result[key] = value
    return result


def _nonfinite(_value: str) -> None:
    raise InterruptedQueueError("INVALID_JSON")


def parse_json(raw: str | bytes) -> dict:
    try:
        result = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_nonfinite)
    except (ValueError, UnicodeError, TypeError):
        raise InterruptedQueueError("INVALID_JSON") from None
    require(isinstance(result, dict), "INVALID_JSON_OBJECT")
    return result


def freeze_json(value: dict) -> str:
    require(isinstance(value, dict), "INVALID_JSON_OBJECT")
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        raise InterruptedQueueError("INVALID_JSON") from None
    parse_json(raw)
    return raw


def digest(value: dict) -> str:
    return hashlib.sha256(freeze_json(value).encode("utf-8")).hexdigest()


def exact(document: dict, fields: set[str]) -> None:
    require(isinstance(document, dict) and set(document) == fields, "INVALID_SCHEMA")


def identity_key(row: dict) -> str:
    """Compare the frozen URL input, never an A position or mutable mark.

    Failed retrieval is not invalid identity: an unchanged nonempty URL input
    remains in scope even when the downloader could not recognise that input.
    A service may supply previously normalised URLs; this core does not infer
    identities from display names or perform URL/network resolution.
    """
    url = row.get("url") if isinstance(row, dict) else None
    return url.strip() if isinstance(url, str) else ""


def _check_archive_credentials(value) -> None:
    credentials = {"token", "access_token", "refresh_token", "authorization", "password",
                   "collector_token", "api_key", "api_secret"}
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and key.lower() == "cookie":
                continue  # The entire original Cookie value is intentionally opaque.
            require(not (isinstance(key, str) and key.lower() in credentials and bool(child)),
                    "UNARCHIVABLE_CREDENTIAL")
            _check_archive_credentials(child)
    elif isinstance(value, list):
        for child in value:
            _check_archive_credentials(child)


@dataclass(frozen=True)
class QueueTemplate:
    template_id: str
    ordinal: int
    name: str
    effective_numbers: tuple[int, ...]
    configuration_json: str = field(repr=False)
    run_options_json: str = field(default="{}", repr=False)

    def __post_init__(self) -> None:
        identifier(self.template_id)
        require(type(self.ordinal) is int and self.ordinal > 0, "INVALID_ORDINAL")
        require(isinstance(self.name, str) and bool(self.name), "INVALID_TEMPLATE_NAME")
        require(isinstance(self.effective_numbers, tuple), "INVALID_ACCOUNT_ORDER")
        require(all(type(n) is int and n > 0 for n in self.effective_numbers)
                and len(set(self.effective_numbers)) == len(self.effective_numbers), "INVALID_ACCOUNT_ORDER")
        document = self.configuration()
        object.__setattr__(self, "configuration_json", freeze_json(document))
        rows = document.get("accounts_urls")
        require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), "INVALID_ACCOUNT_TABLE")
        require(all(type(row.get("enable", True)) is bool for row in rows), "INVALID_ACCOUNT_TABLE")
        actual_order = tuple(n for n, row in enumerate(rows, start=1)
                             if row.get("enable", True) and identity_key(row))
        require(actual_order == self.effective_numbers, "INCONSISTENT_EFFECTIVE_ORDER")
        for n in self.effective_numbers:
            require(n <= len(rows) and bool(identity_key(rows[n - 1]))
                    and rows[n - 1].get("enable", True) is True, "INVALID_EFFECTIVE_ACCOUNT")
        # Cookie is deliberately preserved, including its whole value. Other
        # explicit credential fields are rejected, not recursively deleted.
        options = parse_json(self.run_options_json)
        for values in (document, options):
            _check_archive_credentials(values)
        object.__setattr__(self, "run_options_json", freeze_json(options))

    @classmethod
    def capture(cls, template_id: str, ordinal: int, name: str, configuration: dict,
                effective_numbers: tuple[int, ...], run_options: dict | None = None) -> QueueTemplate:
        return cls(template_id, ordinal, name, tuple(effective_numbers),
                   freeze_json(configuration), freeze_json(run_options or {}))

    def configuration(self) -> dict:
        return parse_json(self.configuration_json)

    def run_options(self) -> dict:
        return parse_json(self.run_options_json)

    def to_dict(self) -> dict:
        return dict(template_id=self.template_id, ordinal=self.ordinal, name=self.name,
                    effective_numbers=list(self.effective_numbers), configuration=self.configuration(),
                    run_options=self.run_options())

    @classmethod
    def from_dict(cls, value: dict) -> QueueTemplate:
        exact(value, {"template_id", "ordinal", "name", "effective_numbers", "configuration", "run_options"})
        require(isinstance(value["effective_numbers"], list), "INVALID_ACCOUNT_ORDER")
        return cls.capture(value["template_id"], value["ordinal"], value["name"],
                           value["configuration"], tuple(value["effective_numbers"]), value["run_options"])


@dataclass(frozen=True)
class QueueSnapshot:
    snapshot_id: str
    original_queue_id: str
    source_run_id: str
    created_at: str
    templates: tuple[QueueTemplate, ...]
    original_post_options_json: str = field(default="{}", repr=False)
    parent_snapshot_id: str | None = None

    def __post_init__(self) -> None:
        for value in (self.snapshot_id, self.original_queue_id, self.source_run_id):
            identifier(value)
        if self.parent_snapshot_id is not None:
            identifier(self.parent_snapshot_id)
            require(self.parent_snapshot_id != self.snapshot_id, "INVALID_LINEAGE")
        try:
            created = datetime.fromisoformat(self.created_at)
            require(created.utcoffset() is not None, "INVALID_TIME")
        except (ValueError, TypeError):
            raise InterruptedQueueError("INVALID_TIME") from None
        require(isinstance(self.templates, tuple) and bool(self.templates)
                and all(isinstance(t, QueueTemplate) for t in self.templates), "INVALID_TEMPLATE_GROUP")
        require(tuple(t.ordinal for t in self.templates) == tuple(range(1, len(self.templates) + 1))
                and len({t.template_id for t in self.templates}) == len(self.templates), "INVALID_TEMPLATE_GROUP")
        options = parse_json(self.original_post_options_json)
        _check_archive_credentials(options)
        object.__setattr__(self, "original_post_options_json", freeze_json(options))

    def original_signature(self) -> str:
        return digest(dict(templates=[t.to_dict() for t in self.templates],
                           original_post_options=parse_json(self.original_post_options_json)))

    def to_dict(self) -> dict:
        return dict(schema_version=SCHEMA_VERSION, snapshot_id=self.snapshot_id,
                    original_queue_id=self.original_queue_id, source_run_id=self.source_run_id,
                    created_at=self.created_at, parent_snapshot_id=self.parent_snapshot_id,
                    templates=[t.to_dict() for t in self.templates],
                    original_post_options=parse_json(self.original_post_options_json))

    @property
    def fingerprint(self) -> str:
        return digest(self.to_dict())

    @classmethod
    def from_dict(cls, value: dict) -> QueueSnapshot:
        exact(value, {"schema_version", "snapshot_id", "original_queue_id", "source_run_id",
                      "created_at", "parent_snapshot_id", "templates", "original_post_options"})
        require(type(value["schema_version"]) is int and value["schema_version"] == SCHEMA_VERSION,
                "UNSUPPORTED_SCHEMA")
        require(isinstance(value["templates"], list), "INVALID_TEMPLATE_GROUP")
        return cls(value["snapshot_id"], value["original_queue_id"], value["source_run_id"],
                   value["created_at"], tuple(QueueTemplate.from_dict(t) for t in value["templates"]),
                   freeze_json(value["original_post_options"]), value["parent_snapshot_id"])


@dataclass(frozen=True)
class InterruptionPosition:
    kind: str  # within_template / between_templates / finished / unknown_template
    completed_template_ids: tuple[str, ...] = ()
    current_template_id: str | None = None
    last_confirmed_a_number: int | None = None
    engine_stopped: bool = False
    evidence_final: bool = False
    skipped_pending: tuple[tuple[str, int, str], ...] = ()

    def __post_init__(self) -> None:
        require(isinstance(self.kind, str) and self.kind in
                {"within_template", "between_templates", "finished", "unknown_template"}, "INVALID_POSITION")
        require(isinstance(self.completed_template_ids, tuple), "INVALID_POSITION")
        for value in self.completed_template_ids:
            identifier(value)
        require(len(set(self.completed_template_ids)) == len(self.completed_template_ids), "INVALID_POSITION")
        if self.current_template_id is not None:
            identifier(self.current_template_id)
        require(self.last_confirmed_a_number is None or (type(self.last_confirmed_a_number) is int
                and self.last_confirmed_a_number > 0), "INVALID_POSITION")
        require(type(self.engine_stopped) is bool and type(self.evidence_final) is bool, "INVALID_POSITION")
        require(isinstance(self.skipped_pending, tuple), "INVALID_POSITION")
        for entry in self.skipped_pending:
            require(isinstance(entry, tuple) and len(entry) == 3, "INVALID_POSITION")
            template_id, a_number, reason = entry
            identifier(template_id)
            require(type(a_number) is int and a_number > 0 and isinstance(reason, str)
                    and reason in {"ACCOUNT_MISSING", "IDENTITY_CHANGED", "PERMANENTLY_DISABLED"}, "INVALID_POSITION")

    def processed_prefix_length(self, snapshot: QueueSnapshot) -> int | None:
        skipped = {}
        for template_id, number, _ in self.skipped_pending:
            skipped.setdefault(template_id, []).append(number)
        ids = tuple(template.template_id for template in snapshot.templates)
        completed = set(self.completed_template_ids)
        if completed & skipped.keys():
            return None
        processed = completed | skipped.keys()
        prefix = ids[:len(processed)]
        if (set(prefix) != processed
                or self.completed_template_ids != tuple(tid for tid in prefix if tid in completed)
                or tuple(skipped) != tuple(tid for tid in prefix if tid in skipped)):
            return None
        for template in snapshot.templates[:len(prefix)]:
            numbers = skipped.get(template.template_id)
            if numbers is not None:
                selected = set(numbers)
                if tuple(numbers) != tuple(n for n in template.effective_numbers if n in selected):
                    return None
        return len(prefix)

    def to_dict(self) -> dict:
        value = dict(kind=self.kind, completed_template_ids=list(self.completed_template_ids),
                     current_template_id=self.current_template_id, last_confirmed_a_number=self.last_confirmed_a_number,
                     engine_stopped=self.engine_stopped, evidence_final=self.evidence_final)
        if self.skipped_pending:
            value["skipped_pending"] = [list(entry) for entry in self.skipped_pending]
        return value


class PostStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    DISABLED = "DISABLED"


@dataclass(frozen=True)
class RuntimeEvent:
    kind: str
    run_id: str
    status: str
    template_id: str | None = None
    timing: str | None = None
    action: str | None = None
    reviewed: bool = False

    def __post_init__(self) -> None:
        identifier(self.run_id)
        if self.template_id is not None:
            identifier(self.template_id)
        require(type(self.reviewed) is bool and isinstance(self.kind, str) and isinstance(self.status, str)
                and (self.timing is None or isinstance(self.timing, str))
                and (self.action is None or isinstance(self.action, str)), "INVALID_EVENT")
        require(self.kind in {"RUN_STATUS", "POST_STATUS", "MANUAL_REVIEW"}, "INVALID_EVENT")
        if self.kind == "POST_STATUS":
            require(self.status in {s.value for s in PostStatus} and self.timing in {"batch", "queue"}
                    and self.action in {"screenshots", "index", "cleanup"}, "INVALID_POST_EVENT")
            require((self.timing == "batch") == (self.template_id is not None), "INVALID_POST_EVENT")
        else:
            allowed = {"PREPARED", "RUNNING", "FINISHED", "FAILED", "INTERRUPTED", "REVIEW_REQUIRED"}
            if self.kind == "MANUAL_REVIEW":
                allowed = {"UNREVIEWED", "CHECKED"}
            require(self.status in allowed and self.timing is None and self.action is None, "INVALID_EVENT")

    @property
    def post_key(self) -> tuple[str, str | None, str | None]:
        return (self.timing or "", self.template_id, self.action)

    def to_dict(self) -> dict:
        return dict(kind=self.kind, run_id=self.run_id, status=self.status, template_id=self.template_id,
                    timing=self.timing, action=self.action, reviewed=self.reviewed)

    @classmethod
    def from_dict(cls, value: dict) -> RuntimeEvent:
        exact(value, {"kind", "run_id", "status", "template_id", "timing", "action", "reviewed"})
        return cls(**value)


def project_post_states(events: tuple[RuntimeEvent, ...], *, recovering: bool = True) -> dict:
    result = {}
    for event in events:
        if event.kind != "POST_STATUS":
            continue
        key, previous = event.post_key, result.get(event.post_key)
        require(previous != PostStatus.COMPLETED, "POST_ALREADY_COMPLETED")
        allowed = {
            None: {PostStatus.PENDING, PostStatus.RUNNING, PostStatus.DISABLED, PostStatus.FAILED},
            PostStatus.PENDING: {PostStatus.RUNNING, PostStatus.DISABLED, PostStatus.FAILED},
            PostStatus.RUNNING: {PostStatus.COMPLETED, PostStatus.FAILED, PostStatus.UNCERTAIN},
            PostStatus.FAILED: {PostStatus.RUNNING} if event.reviewed else set(),
            PostStatus.UNCERTAIN: {PostStatus.RUNNING} if event.reviewed else set(),
            PostStatus.DISABLED: set(),
        }
        require(event.status in allowed.get(previous, set()), "INVALID_POST_TRANSITION")
        result[key] = PostStatus(event.status)
    if recovering:
        result = {key: PostStatus.UNCERTAIN if value == PostStatus.RUNNING else value for key, value in result.items()}
    return result
