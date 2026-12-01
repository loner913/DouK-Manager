"""Explicit-root snapshot storage. Publishing files never launches a task."""
from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .interrupted_queue import (
    SCHEMA_VERSION, InterruptedQueueError, QueueSnapshot, RuntimeEvent,
    digest, exact, freeze_json, identifier, parse_json, project_post_states, require,
)
from .locks import LockBusyError, critical_section
from .queue_resume_plan import ConfirmedResumePlan, validate_confirmation


def _windows_publication_error(error):
    return os.name == "nt" and getattr(error, "winerror", None) in (5, 32)


@dataclass(frozen=True)
class SnapshotListing:
    snapshot_id: str | None
    state: str
    entry_name: str
    review_reason_code: str | None = None


@dataclass(frozen=True)
class PreparedResumeGroup:
    snapshot_id: str
    resume_run_id: str
    confirmation_id: str
    plan_digest: str
    template_ids: tuple[str, ...]
    directory: Path = field(repr=False)


class InterruptedSnapshotStore:
    def __init__(self, root: Path) -> None:
        require(Path(root).is_absolute(), "EXPLICIT_ABSOLUTE_ROOT_REQUIRED")
        self.root = Path(root).absolute()
        self._safe(self.root)

    def _safe(self, path: Path) -> Path:
        path = path.absolute()
        require(path.is_relative_to(self.root), "UNSAFE_PATH")
        for item in (path, *path.parents):
            try:
                stat = item.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                raise InterruptedQueueError("IO_READ_FAILED") from None
            require(not item.is_symlink() and not (getattr(stat, "st_file_attributes", 0) & 0x400), "UNSAFE_PATH")
        return path

    def _mkdir(self, path: Path) -> None:
        self._safe(path)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise InterruptedQueueError("IO_WRITE_FAILED") from None
        self._safe(path)

    @contextmanager
    def _locked(self):
        self._mkdir(self.root)
        try:
            with critical_section(self.root / ".interrupted.lock", timeout=5):
                yield
        except LockBusyError:
            raise InterruptedQueueError("STORE_BUSY") from None
        except OSError:
            raise InterruptedQueueError("IO_WRITE_FAILED") from None

    def _read_json(self, path: Path) -> dict:
        self._safe(path)
        try:
            return parse_json(path.read_bytes())
        except OSError:
            raise InterruptedQueueError("IO_READ_FAILED") from None

    def _write_json(self, path: Path, value: dict) -> None:
        self._mkdir(path.parent)
        self._safe(path)
        raw = (freeze_json(value) + "\n").encode("utf-8")
        try:
            with path.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            raise InterruptedQueueError("IO_WRITE_FAILED") from None
        require(self._read_json(path) == value, "READBACK_FAILED")

    def _publish(self, source: Path, target: Path) -> None:
        self._safe(source)
        self._safe(target)
        require(not target.exists(), "DESTINATION_EXISTS")
        for attempt in range(3):
            try:
                source.rename(target)
                return
            except OSError as error:
                # Windows may briefly deny a completed directory rename. Keep
                # the same atomic operation: never copy/overwrite or retry an
                # uncertain outcome, file event, or unrelated error.
                transient = _windows_publication_error(error)
                if not transient or attempt == 2 or not source.is_dir() or target.exists():
                    raise InterruptedQueueError("IO_PUBLISH_FAILED") from None
                self._safe(source)
                self._safe(target)
                time.sleep(0.05 * (attempt + 1))

    def _files(self, root: Path) -> dict[str, Path]:
        self._safe(root)
        result, todo = {}, [root]
        try:
            while todo:
                directory = todo.pop()
                for item in directory.iterdir():
                    self._safe(item)
                    if item.is_dir():
                        todo.append(item)
                    elif item.is_file():
                        result[item.relative_to(root).as_posix()] = item
                    else:
                        raise InterruptedQueueError("UNSAFE_PATH")
        except OSError:
            raise InterruptedQueueError("IO_READ_FAILED") from None
        return result

    def _file_record(self, root: Path, path: Path) -> dict:
        self._safe(path)
        try:
            raw = path.read_bytes()
        except OSError:
            raise InterruptedQueueError("IO_READ_FAILED") from None
        return dict(path=path.relative_to(root).as_posix(), sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))

    def _finish_group(self, directory: Path, header: dict) -> None:
        records = [self._file_record(directory, p) for _, p in sorted(self._files(directory).items())]
        self._write_json(directory / "manifest.json", dict(header, schema_version=SCHEMA_VERSION, files=records))

    def _verify_group(self, directory: Path, kind: str) -> dict:
        manifest = self._read_json(directory / "manifest.json")
        fields = {"schema_version", "kind", "snapshot_id", "files", "snapshot_digest"}
        if kind == "RESUME_GROUP":
            fields |= {"resume_run_id", "confirmation_id", "plan_digest", "expected_revision", "accepted_pending"}
        exact(manifest, fields)
        require(type(manifest["schema_version"]) is int and manifest["schema_version"] == SCHEMA_VERSION
                and manifest["kind"] == kind, "UNSUPPORTED_SCHEMA")
        identifier(manifest["snapshot_id"])
        require(isinstance(manifest["files"], list), "INVALID_MANIFEST")
        paths = []
        for record in manifest["files"]:
            exact(record, {"path", "sha256", "bytes"})
            name = record["path"]
            require(isinstance(name, str), "INVALID_MANIFEST")
            rel = PurePosixPath(name)
            require(not rel.is_absolute() and ".." not in rel.parts and "\\" not in name
                    and rel.as_posix() == name and ":" not in name and name != "manifest.json", "UNSAFE_PATH")
            paths.append(name)
            actual = self._file_record(directory, directory / rel)
            require(actual == record, "GROUP_CONTENT_CHANGED")
        require(len(set(paths)) == len(paths), "INVALID_MANIFEST")
        require(set(self._files(directory)) == set(paths) | {"manifest.json"}, "GROUP_FILESET_CHANGED")
        return manifest

    def _entries(self) -> list[Path]:
        self._safe(self.root)
        if not self.root.exists():
            return []
        try:
            return sorted((p for p in self.root.iterdir()
                           if p.name not in {".interrupted.lock", ".active-transaction.json"}), key=lambda p: p.name)
        except OSError:
            raise InterruptedQueueError("IO_READ_FAILED") from None

    def _lookup(self, snapshot_id: str, entries: list[Path] | None = None) -> Path:
        identifier(snapshot_id)
        if entries is None:
            entries = self._entries()
        candidates = [p for p in entries if not p.name.startswith(".") and p.name.endswith("-" + snapshot_id)]
        incomplete = [p for p in entries if p.name.startswith(".") and ("-" + snapshot_id + ".preparing-") in p.name]
        require(not incomplete or not candidates, "DUPLICATE_SNAPSHOT_ID")
        require(not incomplete, "SNAPSHOT_INCOMPLETE")
        require(bool(candidates), "SNAPSHOT_MISSING")
        require(len(candidates) == 1, "DUPLICATE_SNAPSHOT_ID")
        return self._safe(candidates[0])

    def _load_directory(self, directory: Path, snapshot_id: str) -> QueueSnapshot:
        original = directory / "original"
        manifest = self._verify_group(original, "SNAPSHOT")
        require(manifest["snapshot_id"] == snapshot_id, "SNAPSHOT_ID_MISMATCH")
        metadata = self._read_json(original / "queue.json")
        require(isinstance(metadata.get("templates"), list), "INVALID_TEMPLATE_GROUP")
        expected = {"queue.json"}
        for template in metadata["templates"]:
            require(isinstance(template, dict) and "configuration" not in template, "INVALID_SCHEMA")
            tid = identifier(template.get("template_id"))
            name = f"templates/{tid}.json"
            expected.add(name)
            template["configuration"] = self._read_json(original / name)
        require({r["path"] for r in manifest["files"]} == expected, "INVALID_TEMPLATE_GROUP")
        snapshot = QueueSnapshot.from_dict(metadata)
        require(snapshot.snapshot_id == snapshot_id and snapshot.fingerprint == manifest["snapshot_digest"], "SNAPSHOT_CHANGED")
        return snapshot

    @staticmethod
    def _load_lineage(snapshot_id: str, load) -> tuple[QueueSnapshot, ...]:
        result = load(snapshot_id)
        lineage = [result]
        current, seen = result, {snapshot_id}
        while current.parent_snapshot_id is not None:
            parent_id = current.parent_snapshot_id
            require(parent_id not in seen, "INVALID_LINEAGE")
            seen.add(parent_id)
            parent = load(parent_id)
            require(parent.original_queue_id == result.original_queue_id
                    and parent.original_signature() == result.original_signature(), "ORIGINAL_BASELINE_CHANGED")
            lineage.append(parent)
            current = parent
        return tuple(lineage)

    def load_snapshot(self, snapshot_id: str) -> QueueSnapshot:
        return self._load_lineage(snapshot_id, lambda sid: self._load_directory(self._lookup(sid), sid))[0]

    def capture_snapshot(self, snapshot: QueueSnapshot) -> Path:
        require(isinstance(snapshot, QueueSnapshot), "INVALID_SNAPSHOT")
        with self._locked():
            require(not any((not p.name.startswith(".") and p.name.endswith("-" + snapshot.snapshot_id))
                            or (p.name.startswith(".") and ("-" + snapshot.snapshot_id + ".preparing-") in p.name)
                            for p in self._entries()), "DUPLICATE_SNAPSHOT_ID")
            if snapshot.parent_snapshot_id is not None:
                parent = self.load_snapshot(snapshot.parent_snapshot_id)
                require(parent.original_queue_id == snapshot.original_queue_id
                        and parent.original_signature() == snapshot.original_signature(), "ORIGINAL_BASELINE_CHANGED")
            stamp = datetime.fromisoformat(snapshot.created_at).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            final = self.root / f"{stamp}-{snapshot.snapshot_id}"
            stage = self.root / f".{final.name}.preparing-{uuid4()}"
            self._mkdir(stage / "original")
            metadata = snapshot.to_dict()
            for template in metadata["templates"]:
                self._write_json(stage / "original/templates" / (template["template_id"] + ".json"), template.pop("configuration"))
            self._write_json(stage / "original/queue.json", metadata)
            self._finish_group(stage / "original", dict(kind="SNAPSHOT", snapshot_id=snapshot.snapshot_id,
                                                        snapshot_digest=snapshot.fingerprint))
            require(self._load_directory(stage, snapshot.snapshot_id) == snapshot, "READBACK_FAILED")
            self._publish(stage, final)
            return final

    @staticmethod
    def _listing_review_reason(directory: Path, error: Exception) -> str | None:
        code = getattr(error, "code", None)
        if code in ("GROUP_CONTENT_CHANGED", "DUPLICATE_SNAPSHOT_ID"):
            return code
        # Keep IO_READ_FAILED unchanged. Only the original file-not-found
        # context can identify a missing template; permissions are not absence.
        cause = error.__context__
        if code == "IO_READ_FAILED" and isinstance(cause, FileNotFoundError) and isinstance(cause.filename, str):
            missing = Path(cause.filename)
            if missing.parent == directory / "original/templates" and missing.suffix == ".json":
                try:
                    identifier(missing.stem)
                except InterruptedQueueError:
                    return None
                return "ORIGINAL_TEMPLATE_MISSING"
        return None

    def list_snapshots(self) -> tuple[SnapshotListing, ...]:
        return tuple(row for row, _ in self.iter_snapshot_listings())

    def iter_snapshot_listings(self) -> Iterator[tuple[SnapshotListing, QueueSnapshot | None]]:
        """Yield each row with its validated snapshot from this refresh."""
        entries, counts = self._entries(), {}
        loaded, failures, superseded = {}, {}, set()
        for path in entries:
            if not path.name.startswith(".") and len(path.name) >= 37:
                sid = path.name[-36:]
                counts[sid] = counts.get(sid, 0) + 1
            if path.name.startswith(".") or path.name[-37:-36] != "-":
                continue
            try:
                snapshot = self._load_directory(path, identifier(path.name[-36:]))
            except (InterruptedQueueError, OSError) as error:
                failures[path] = error
                continue
            loaded[path] = snapshot
            if snapshot.parent_snapshot_id is not None:
                superseded.add(snapshot.parent_snapshot_id)

        def load(sid):
            path = self._lookup(sid, entries)
            if path in failures:
                raise failures[path].with_traceback(None)
            return loaded[path]

        for path in entries:
            sid = None
            reason = None
            snapshot = None
            try:
                require(not path.name.startswith(".") and path.name[-37:-36] == "-", "INCOMPLETE_SNAPSHOT")
                sid = identifier(path.name[-36:])
                require(counts[sid] == 1, "DUPLICATE_SNAPSHOT_ID")
                snapshot = self._load_lineage(sid, load)[0]
                state = "HISTORICAL" if sid in superseded else "SAVED"
            except (InterruptedQueueError, OSError) as error:
                state = "REVIEW_REQUIRED"
                reason = self._listing_review_reason(path, error)
            yield SnapshotListing(sid, state, path.name, reason), snapshot

    def read_preview_lineage(self, snapshot_id: str) -> tuple[tuple[QueueSnapshot, ...], bool]:
        entries = self._entries()
        lineage = self._load_lineage(
            snapshot_id, lambda sid: self._load_directory(self._lookup(sid, entries), sid))
        for path in entries:
            if path.name.startswith(".") or path.name[-37:-36] != "-":
                continue
            try:
                # Metadata only selects candidates. A successor still needs full verification.
                metadata = self._read_json(path / "original/queue.json")
                if metadata.get("parent_snapshot_id") == snapshot_id:
                    candidate = self._load_directory(path, identifier(path.name[-36:]))
                    if candidate.parent_snapshot_id == snapshot_id:
                        return lineage, True
            except InterruptedQueueError:
                continue
        return lineage, False

    def _superseded(self, snapshot_id: str) -> bool:
        for path in self._entries():
            if path.name.startswith(".") or len(path.name) < 37 or path.name[-37:-36] != "-":
                continue
            try:
                other = self._load_directory(path, identifier(path.name[-36:]))
            except InterruptedQueueError:
                continue  # Unrelated broken records remain visible as REVIEW_REQUIRED.
            if other.parent_snapshot_id == snapshot_id:
                return True
        return False

    def _events(self, snapshot: QueueSnapshot, entry: Path | None = None) -> list[dict]:
        directory = (self._lookup(snapshot.snapshot_id) if entry is None else entry) / "events"
        self._safe(directory)
        if not directory.exists():
            return []
        records, seen = [], set()
        try:
            paths = sorted(directory.iterdir())
        except OSError:
            raise InterruptedQueueError("IO_READ_FAILED") from None
        for revision, path in enumerate(paths, start=1):
            require(path.name == f"{revision:08d}.json", "INCOMPLETE_EVENT_APPEND")
            value = self._read_json(path)
            exact(value, {"schema_version", "snapshot_id", "original_queue_id", "revision", "event_id", "event"})
            require(type(value["schema_version"]) is int and value["schema_version"] == SCHEMA_VERSION and type(value["revision"]) is int
                    and value["revision"] == revision and value["snapshot_id"] == snapshot.snapshot_id
                    and value["original_queue_id"] == snapshot.original_queue_id, "INVALID_EVENT_HISTORY")
            identifier(value["event_id"])
            require(value["event_id"] not in seen, "INVALID_EVENT_HISTORY")
            seen.add(value["event_id"])
            RuntimeEvent.from_dict(value["event"])
            records.append(value)
        return records

    def revision(self, snapshot_id: str) -> int:
        return len(self._events(self.load_snapshot(snapshot_id)))

    def read_events(self, snapshot_id: str) -> tuple[RuntimeEvent, ...]:
        return self._read_snapshot_events(self.load_snapshot(snapshot_id))

    def _read_snapshot_events(self, snapshot: QueueSnapshot, entry: Path | None = None) -> tuple[RuntimeEvent, ...]:
        return tuple(RuntimeEvent.from_dict(record["event"]) for record in self._events(snapshot, entry))

    def _lineage_events(self, snapshot: QueueSnapshot) -> tuple[RuntimeEvent, ...]:
        lineage = [snapshot]
        while lineage[-1].parent_snapshot_id is not None:
            lineage.append(self.load_snapshot(lineage[-1].parent_snapshot_id))
        return tuple(RuntimeEvent.from_dict(record["event"]) for item in reversed(lineage) for record in self._events(item))

    def post_states(self, snapshot_id: str, *, recovering: bool = True) -> dict:
        return project_post_states(self._lineage_events(self.load_snapshot(snapshot_id)), recovering=recovering)

    def append_event(self, snapshot_id: str, event: RuntimeEvent, *, expected_revision: int) -> int:
        require(isinstance(event, RuntimeEvent), "INVALID_EVENT")
        require(type(expected_revision) is int and expected_revision >= 0, "INVALID_REVISION")
        with self._locked():
            snapshot = self.load_snapshot(snapshot_id)
            records = self._events(snapshot)
            require(len(records) == expected_revision, "STALE_REVISION")
            require(event.template_id is None or event.template_id in {t.template_id for t in snapshot.templates}, "INVALID_EVENT_TEMPLATE")
            project_post_states(self._lineage_events(snapshot) + (event,), recovering=False)
            number = len(records) + 1
            directory = self._lookup(snapshot_id) / "events"
            temporary = directory / f".{number:08d}-{uuid4()}.preparing"
            self._write_json(temporary, dict(schema_version=SCHEMA_VERSION, snapshot_id=snapshot_id,
                                            original_queue_id=snapshot.original_queue_id, revision=number,
                                            event_id=str(uuid4()), event=event.to_dict()))
            self._publish(temporary, directory / f"{number:08d}.json")
            return number

    def _load_resume_directory(self, directory: Path, snapshot: QueueSnapshot) -> PreparedResumeGroup:
        manifest = self._verify_group(directory, "RESUME_GROUP")
        for key in ("resume_run_id", "confirmation_id"):
            identifier(manifest[key])
        require(directory.name == manifest["resume_run_id"] or
                directory.name.startswith("." + manifest["resume_run_id"] + ".preparing-"), "RUN_ID_MISMATCH")
        require(manifest["snapshot_id"] == snapshot.snapshot_id and manifest["snapshot_digest"] == snapshot.fingerprint,
                "SNAPSHOT_CHANGED")
        require(type(manifest["expected_revision"]) is int and manifest["expected_revision"] >= 0
                and type(manifest["accepted_pending"]) is bool, "INVALID_CONFIRMATION")
        plan = self._read_json(directory / "plan.json")
        require(plan.get("snapshot_id") == snapshot.snapshot_id and plan.get("snapshot_digest") == snapshot.fingerprint
                and plan.get("original_queue_id") == snapshot.original_queue_id, "PLAN_CHANGED")
        require(isinstance(plan.get("templates"), list) and bool(plan["templates"]), "INVALID_TEMPLATE_GROUP")
        expected, ids = {"plan.json"}, []
        for template in plan["templates"]:
            require(isinstance(template, dict) and "configuration" not in template, "INVALID_TEMPLATE_GROUP")
            tid = identifier(template.get("template_id"))
            require(tid not in ids and tid in {t.template_id for t in snapshot.templates}, "INVALID_TEMPLATE_GROUP")
            ids.append(tid)
            name = f"templates/{tid}.json"
            expected.add(name)
            template["configuration"] = self._read_json(directory / name)
        require({r["path"] for r in manifest["files"]} == expected and digest(plan) == manifest["plan_digest"], "PLAN_CHANGED")
        return PreparedResumeGroup(snapshot.snapshot_id, manifest["resume_run_id"], manifest["confirmation_id"],
                                   manifest["plan_digest"], tuple(ids), directory)

    def load_prepared_group(self, snapshot_id: str, resume_run_id: str) -> PreparedResumeGroup:
        identifier(resume_run_id)
        return self._read_prepared_group(self.load_snapshot(snapshot_id), resume_run_id)

    def _read_prepared_group(self, snapshot: QueueSnapshot, resume_run_id: str) -> PreparedResumeGroup:
        identifier(resume_run_id)
        return self._load_resume_directory(self._lookup(snapshot.snapshot_id) / "resumptions" / resume_run_id, snapshot)

    def runtime_directory(self, snapshot_id: str, run_id: str) -> Path:
        """Locate an owned sidecar without creating it or changing a file group."""
        identifier(run_id)
        self.load_snapshot(snapshot_id)
        return self._safe(self._lookup(snapshot_id) / "runtime" / run_id)

    def read_prepared_template(self, snapshot_id: str, run_id: str, template_id: str) -> tuple[dict, dict]:
        group = self.load_prepared_group(snapshot_id, run_id)
        require(template_id in group.template_ids, "INVALID_TEMPLATE_GROUP")
        plan = self._read_json(group.directory / "plan.json")
        metadata = next(t for t in plan["templates"] if t["template_id"] == template_id)
        return self._read_json(group.directory / "templates" / (template_id + ".json")), metadata["run_options"]

    def publish_final_evidence(self, snapshot_id: str, value: dict) -> None:
        from .interrupted_evidence import evidence_position
        snapshot = self.load_snapshot(snapshot_id)
        evidence_position(snapshot, value)
        with self._locked():
            parent = self._lookup(snapshot_id) / "evidence"
            final = parent / snapshot.source_run_id
            stage = parent / ("." + snapshot.source_run_id + ".preparing-" + str(uuid4()))
            require(not final.exists(), "FINAL_EVIDENCE_ALREADY_SAVED")
            self._write_json(stage / "final.json", value)
            self._write_json(stage / "manifest.json", dict(schema_version=1, snapshot_id=snapshot_id,
                                                         digest=digest(value)))
            require(self._read_json(stage / "final.json") == value, "READBACK_FAILED")
            self._publish(stage, final)

    def read_final_evidence(self, snapshot_id: str) -> dict:
        return self._read_snapshot_evidence(self.load_snapshot(snapshot_id))

    def _read_snapshot_evidence(self, snapshot: QueueSnapshot) -> dict:
        from .interrupted_evidence import evidence_position
        snapshot_id = snapshot.snapshot_id
        directory = self._lookup(snapshot_id) / "evidence" / snapshot.source_run_id
        manifest = self._read_json(directory / "manifest.json")
        exact(manifest, {"schema_version", "snapshot_id", "digest"})
        value = self._read_json(directory / "final.json")
        require(manifest == dict(schema_version=1, snapshot_id=snapshot_id, digest=digest(value)), "EVIDENCE_CHANGED")
        require(set(self._files(directory)) == {"final.json", "manifest.json"}, "GROUP_FILESET_CHANGED")
        evidence_position(snapshot, value)
        return value

    def prepare_resume_group(self, confirmed: ConfirmedResumePlan, *, master_provider) -> PreparedResumeGroup:
        require(isinstance(confirmed, ConfirmedResumePlan) and callable(master_provider), "INVALID_CONFIRMATION")
        with self._locked():
            snapshot = self.load_snapshot(confirmed.plan.snapshot_id)
            require(not self._superseded(snapshot.snapshot_id), "SNAPSHOT_SUPERSEDED")
            validate_confirmation(confirmed, snapshot, master_provider())
            parent = self._lookup(snapshot.snapshot_id) / "resumptions"
            self._safe(parent)
            events = self.read_events(snapshot.snapshot_id)
            statuses = {e.run_id: e.status for e in events if e.kind == "RUN_STATUS"}
            if parent.exists():
                for path in sorted(parent.iterdir()):
                    if path.name.startswith("."):
                        continue  # Preserved incomplete groups are never returned as prepared.
                    group = self._load_resume_directory(path, snapshot)
                    status = statuses.get(group.resume_run_id, "PREPARED")
                    if group.confirmation_id == confirmed.confirmation_id:
                        manifest = self._read_json(path / "manifest.json")
                        require(group.plan_digest == confirmed.plan_digest and manifest["expected_revision"] == confirmed.expected_revision
                                and manifest["accepted_pending"] == confirmed.accepted_pending, "CONFIRMATION_CONFLICT")
                        require(status == "PREPARED", "CONFIRMATION_ALREADY_USED")
                        return group
                    require(status == "FAILED", "SNAPSHOT_ALREADY_CLAIMED")
            require(self.revision(snapshot.snapshot_id) == confirmed.expected_revision, "STALE_REVISION")
            final = parent / confirmed.resume_run_id
            require(not final.exists(), "RUN_ID_EXISTS")
            stage = parent / f".{confirmed.resume_run_id}.preparing-{uuid4()}"
            self._mkdir(stage)
            metadata = confirmed.plan.to_dict()
            for template in metadata["templates"]:
                self._write_json(stage / "templates" / (template["template_id"] + ".json"), template.pop("configuration"))
            self._write_json(stage / "plan.json", metadata)
            self._finish_group(stage, dict(kind="RESUME_GROUP", snapshot_id=snapshot.snapshot_id,
                                           snapshot_digest=snapshot.fingerprint, resume_run_id=confirmed.resume_run_id,
                                           confirmation_id=confirmed.confirmation_id, plan_digest=confirmed.plan_digest,
                                           expected_revision=confirmed.expected_revision, accepted_pending=confirmed.accepted_pending))
            self._load_resume_directory(stage, snapshot)
            # The caller supplies fresh, scope-locked master input. Do not trust
            # the older preview or the value read before file generation.
            validate_confirmation(confirmed, snapshot, master_provider())
            require(self.revision(snapshot.snapshot_id) == confirmed.expected_revision, "STALE_REVISION")
            self._publish(stage, final)
            return self._load_resume_directory(final, snapshot)
