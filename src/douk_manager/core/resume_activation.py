"""Recoverable ownership of one temporary settings file, never of a database.

All *_locked calls run inside the existing configuration lock and idle-process
check. This module does not acquire that lock again or launch any process.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import uuid4

from .interrupted_queue import exact, freeze_json, identifier, parse_json, require


class ResumeActivation:
    POINTER = ".active-transaction.json"

    def __init__(self, store, active_settings: Path):
        self.store = store
        self.active_settings = Path(active_settings).absolute()
        self.pointer = store.root / self.POINTER

    @staticmethod
    def _hash(raw):
        return hashlib.sha256(raw).hexdigest()

    def _safe_active(self):
        require(self.active_settings.name == "settings.json", "INVALID_ACTIVE_TARGET")
        for path in (self.active_settings, *self.active_settings.parents):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            require(not path.is_symlink() and not (getattr(info, "st_file_attributes", 0) & 0x400), "UNSAFE_PATH")

    def _atomic(self, path, raw):
        if path == self.active_settings:
            self._safe_active()
        else:
            self.store._safe(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4()}.preparing")
        # Retain failed writes for diagnosis. Never overwrite a historical file.
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        require(temporary.read_bytes() == raw, "ACTIVATION_READBACK_FAILED")
        os.replace(temporary, path)
        require(path.read_bytes() == raw, "ACTIVATION_READBACK_FAILED")

    def _pointer_value(self):
        self.store._safe(self.pointer)
        if not self.pointer.exists():
            return None
        value = parse_json(self.pointer.read_bytes())
        exact(value, {"schema_version", "snapshot_id", "run_id", "template_id", "transaction_id", "closed"})
        require(type(value["schema_version"]) is int and value["schema_version"] == 1
                and type(value["closed"]) is bool, "INVALID_ACTIVATION_POINTER")
        for key in ("snapshot_id", "run_id", "template_id", "transaction_id"):
            identifier(value[key])
        return value

    def pending(self):
        value = self._pointer_value()
        if value is not None and value["closed"]:
            directory, intent, before = self._intent(value)
            require(self.store._read_json(directory / "restored.json") ==
                    {"before_sha256": intent["before_sha256"]}, "ACTIVATION_RESTORE_UNCONFIRMED")
        return bool(value is not None and not value["closed"])

    def _directory(self, value):
        return self.store.runtime_directory(value["snapshot_id"], value["run_id"]) / "activation" / value["transaction_id"]

    def _intent(self, value):
        directory = self._directory(value)
        intent = self.store._read_json(directory / "intent.json")
        exact(intent, {"schema_version", "snapshot_id", "run_id", "template_id", "transaction_id", "before_sha256", "target_sha256"})
        require(intent["schema_version"] == 1, "INVALID_ACTIVATION_INTENT")
        require(all(intent[k] == value[k] for k in ("snapshot_id", "run_id", "template_id", "transaction_id")), "ACTIVATION_OWNER_CHANGED")
        before_path = directory / "before-settings.json"
        self.store._safe(before_path)
        before = before_path.read_bytes()
        require(self._hash(before) == intent["before_sha256"], "ACTIVATION_BEFORE_CHANGED")
        parse_json(before.decode("utf-8-sig"))
        return directory, intent, before

    def activate_locked(self, snapshot_id, run_id, template_id, configuration):
        require(not self.pending(), "ACTIVATION_UNRESOLVED")
        snapshot = self.store.load_snapshot(snapshot_id)
        require(template_id in {t.template_id for t in snapshot.templates}, "INVALID_EVENT_TEMPLATE")
        identifier(run_id)
        self._safe_active()
        before = self.active_settings.read_bytes()
        parse_json(before.decode("utf-8-sig"))
        target = (freeze_json(configuration) + "\n").encode("utf-8")
        value = dict(schema_version=1, snapshot_id=snapshot_id, run_id=run_id,
                     template_id=template_id, transaction_id=str(uuid4()), closed=False)
        directory = self._directory(value)
        self.store._mkdir(directory)
        with (directory / "before-settings.json").open("xb") as stream:
            stream.write(before)
            stream.flush()
            os.fsync(stream.fileno())
        intent = {k: v for k, v in value.items() if k != "closed"}
        intent.update(before_sha256=self._hash(before), target_sha256=self._hash(target))
        self.store._write_json(directory / "intent.json", intent)
        self._intent(value)
        self._atomic(self.pointer, (freeze_json(value) + "\n").encode("utf-8"))
        require(self._hash(self.active_settings.read_bytes()) == intent["before_sha256"], "ACTIVATION_OWNER_CHANGED")
        self._atomic(self.active_settings, target)
        self.store._write_json(directory / "published.json", {"target_sha256": intent["target_sha256"]})
        return value["transaction_id"]

    def recover_locked(self, *, engine_safe: bool, expected_owner=None):
        value = self._pointer_value()
        if expected_owner is not None:
            run_id, snapshot_id, template_id = expected_owner
            require(value is not None and value["run_id"] == run_id
                    and (snapshot_id is None or value["snapshot_id"] == snapshot_id)
                    and (template_id is None or value["template_id"] == template_id),
                    "ACTIVATION_OWNER_CHANGED")
        if value is None or value["closed"]:
            if value is not None:
                self.pending()  # Validate the durable restoration proof, too.
            return False
        require(engine_safe is True, "ACTIVATION_PROCESS_UNCONFIRMED")
        directory, intent, before = self._intent(value)
        marker = directory / "restored.json"
        has_proof = os.path.lexists(marker)
        if has_proof:
            require(self.store._read_json(marker) == {"before_sha256": intent["before_sha256"]},
                    "ACTIVATION_RESTORE_UNCONFIRMED")
        self._safe_active()
        current = self._hash(self.active_settings.read_bytes())
        require(current in {intent["before_sha256"], intent["target_sha256"]}, "ACTIVATION_OWNER_CHANGED")
        if current != intent["before_sha256"]:
            self._atomic(self.active_settings, before)
        require(self._hash(self.active_settings.read_bytes()) == intent["before_sha256"], "ACTIVATION_RESTORE_FAILED")
        if not has_proof:
            self.store._write_json(marker, {"before_sha256": intent["before_sha256"]})
        value["closed"] = True
        self._atomic(self.pointer, (freeze_json(value) + "\n").encode("utf-8"))
        return True
