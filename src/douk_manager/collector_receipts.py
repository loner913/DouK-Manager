"""Bounded, session-scoped observations of existing collector results.

This module never executes collector business, changes HTTP results or reads a
master document.  Records are a separate, versioned line in the owned worker log.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

PREFIX = "[DOUK_RECEIPT_V1] "
UNAVAILABLE = "[DOUK_RECEIPT_UNAVAILABLE]"
MAX_READ = 64 * 1024
MAX_EVENT = 16 * 1024
MAX_BUFFER = 128 * 1024
_ID = re.compile(r"[0-9a-f]{32}\Z")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,79}\Z")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _integer(value, minimum=0) -> bool:
    return type(value) is int and minimum <= value <= 1_000_000_000


def _identity(number, url) -> str | None:
    if isinstance(number, str) and re.fullmatch(r"A[1-9][0-9]*", number):
        number = int(number[1:])
    if not _integer(number, 1) or not isinstance(url, str) or not url:
        return None
    # An opaque equality key, not a displayed URL or an authentication secret.
    return hashlib.sha256((str(number) + "\0" + url.strip().rstrip("/")).encode("utf-8")).hexdigest()


def _result(code="PENDING") -> dict:
    return dict(code=code, write="unknown", json="unknown", excel="unknown",
                screenshot="pending", json_index=None, json_position=None, excel_row=None,
                backup_updated=False, restore_json=None, restore_excel=None)


def validate_event(event: object) -> dict:
    keys = {"version", "session", "seq", "request", "order", "operation", "phase", "relation", "number", "result"}
    if not isinstance(event, dict) or set(event) != keys or type(event["version"]) is not int or event["version"] != 1:
        raise ValueError("invalid receipt protocol")
    if not all(isinstance(event[k], str) and _ID.fullmatch(event[k]) for k in ("session", "request")):
        raise ValueError("invalid receipt identity")
    if not _integer(event["seq"], 1) or not _integer(event["order"], 1):
        raise ValueError("invalid receipt sequence")
    if event["operation"] not in ("add", "screenshot") or event["phase"] not in ("started", "finished"):
        raise ValueError("invalid receipt kind")
    if event["relation"] is not None and (not isinstance(event["relation"], str) or not _ID.fullmatch(event["relation"])):
        raise ValueError("invalid receipt relation")
    if event["number"] is not None and not _integer(event["number"], 1):
        raise ValueError("invalid receipt number")
    result = event["result"]
    if not isinstance(result, dict) or set(result) != set(_result()):
        raise ValueError("invalid receipt fields")
    if not isinstance(result["code"], str) or not _CODE.fullmatch(result["code"]):
        raise ValueError("invalid result code")
    if result["write"] not in ("unknown", "verified", "not_started", "failed"):
        raise ValueError("invalid write evidence")
    if any(result[k] not in ("unknown", "verified", "not_written", "restored") for k in ("json", "excel")):
        raise ValueError("invalid file evidence")
    if result["screenshot"] not in ("pending", "saved", "failed", "not_requested"):
        raise ValueError("invalid screenshot evidence")
    if any(result[k] is not None and not _integer(result[k]) for k in ("json_index", "excel_row")):
        raise ValueError("invalid file position")
    position = result["json_position"]
    if position is not None and (not isinstance(position, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}\[[0-9]{1,10}\]", position)):
        raise ValueError("invalid JSON position")
    if type(result["backup_updated"]) is not bool or any(result[k] is not None and type(result[k]) is not bool for k in ("restore_json", "restore_excel")):
        raise ValueError("invalid recovery evidence")
    if result["write"] == "verified":
        if not (event["operation"] == "add" and event["phase"] == "finished" and result["code"] == "ADDED"
                and event["number"] is not None and result["json_index"] == event["number"] - 1
                and position is not None and int(position.rsplit("[", 1)[1][:-1]) == result["json_index"]
                and _integer(result["excel_row"], 1) and result["json"] == result["excel"] == "verified"):
            raise ValueError("inconsistent successful receipt")
    elif "verified" in (result["json"], result["excel"]):
        raise ValueError("unverified file completion")
    for key, flag in (("json", "restore_json"), ("excel", "restore_excel")):
        if result[key] == "restored" and result[flag] is not True:
            raise ValueError("unproven restoration")
    if result["screenshot"] == "saved" and not (event["operation"] == "screenshot" and event["phase"] == "finished" and result["code"] == "SCREENSHOT_SAVED" and event["number"] is not None):
        raise ValueError("unproven screenshot")
    return event


class ReceiptPublisher:
    """Observe accepted /add and /account-screenshot requests only."""
    def __init__(self, session: str, write_line: Callable[[str], object]):
        if not isinstance(session, str) or not _ID.fullmatch(session):
            raise ValueError("invalid observer session")
        self.session = session
        self._write_line = write_line
        self._lock = threading.RLock()
        self._seq = 0
        self._order = 0
        self._added: OrderedDict[str, str] = OrderedDict()

    def _emit(self, request: dict, phase: str, result: dict, number=None):
        self._seq += 1
        event = dict(version=1, session=self.session, seq=self._seq,
                     request=request["request"], order=request["order"],
                     operation=request["operation"], phase=phase,
                     relation=request["relation"], number=number, result=result)
        validate_event(event)
        line = PREFIX + json.dumps(event, ensure_ascii=True, separators=(",", ":")) + "\n"
        if len(line.encode("utf-8")) > MAX_EVENT:
            raise ValueError("receipt too large")
        self._write_line(line)

    def begin(self, route: str, payload: dict) -> dict | None:
        if route not in ("/add", "/account-screenshot") or not isinstance(payload, dict):
            return None
        with self._lock:
            self._order += 1
            operation = "add" if route == "/add" else "screenshot"
            key = _identity(payload.get("number_text"), payload.get("expected_url")) if operation == "screenshot" else None
            request = dict(request=uuid.uuid4().hex, order=self._order, operation=operation,
                           relation=self._added.get(key), identity=key)
            self._emit(request, "started", _result())
            return request

    def complete(self, request: dict | None, response: dict) -> None:
        if request is None or not isinstance(response, dict):
            return
        with self._lock:
            code = response.get("code", "UNKNOWN_ERROR")
            code = code if isinstance(code, str) and _CODE.fullmatch(code) else "UNKNOWN_ERROR"
            result = _result(code)
            data = response.get("data")
            data = data if isinstance(data, dict) else {}
            number = data.get("number") if _integer(data.get("number"), 1) else None
            if request["operation"] == "add":
                if response.get("ok") is True and code == "ADDED":
                    result.update(write="verified", json="verified", excel="verified",
                                  json_index=data.get("json_index"), json_position=data.get("json_position"), excel_row=data.get("excel_row"),
                                  backup_updated=bool(data.get("backup_settings") and data.get("backup_excel")))
                    key = _identity(number, data.get("url"))
                    if key is not None:
                        self._added[key] = request["request"]
                        self._added.move_to_end(key)
                        while len(self._added) > 128:
                            self._added.popitem(last=False)
                else:
                    details = response.get("details")
                    details = details if isinstance(details, dict) else {}
                    restore = details.get("restore")
                    restore = restore if isinstance(restore, dict) else {}
                    if response.get("stage") == "precheck":
                        result.update(write="not_started", json="not_written", excel="not_written")
                    elif response.get("stage") == "write":
                        result["write"] = "failed"
                    for field, source in (("json", "settings_restored"), ("excel", "excel_restored")):
                        flag = restore.get(source)
                        result["restore_" + field] = flag if type(flag) is bool else None
                        if flag is True:
                            result[field] = "restored"
                    result["screenshot"] = "not_requested"
            else:
                result["screenshot"] = "saved" if response.get("ok") is True and code == "SCREENSHOT_SAVED" else "failed"
            self._emit(request, "finished", result, number)


class ReceiptStream:
    def __init__(self, session: str):
        self.session = session
        self.buffer = b""
        self.dropping = False
        self.problem = ""

    def feed(self, chunk: bytes) -> list[dict]:
        if not isinstance(chunk, bytes) or len(chunk) > MAX_READ:
            raise ValueError("receipt read exceeds bound")
        self.buffer += chunk
        events = []
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if self.dropping:
                self.dropping = False
                continue
            if line.startswith(UNAVAILABLE.encode()):
                self.problem = "回执记录不可用，结果待核对。"
            if not line.startswith(PREFIX.encode()):
                continue
            try:
                if len(line) > MAX_EVENT:
                    raise ValueError("oversize receipt")
                event = validate_event(json.loads(line[len(PREFIX):].decode("utf-8")))
                if event["session"] == self.session:
                    events.append(event)
            except (ValueError, UnicodeError, TypeError):
                self.problem = "回执记录不完整或无效，结果待核对。"
        if len(self.buffer) > MAX_BUFFER:
            if self.buffer.startswith(PREFIX.encode()):
                self.problem = "回执记录超过长度限制，结果待核对。"
            self.buffer = b""
            self.dropping = True
        return events


class ReceiptState:
    def __init__(self, session: str):
        self.session = session
        self.seq = 0
        self.requests: OrderedDict[str, dict] = OrderedDict()
        self.latest: str | None = None
        self.problem = ""

    def accept(self, event: dict, received_at: str | None = None) -> None:
        validate_event(event)
        if event["session"] != self.session:
            return
        if event["seq"] <= self.seq:
            return
        if event["seq"] != self.seq + 1:
            self.problem = "回执序号不连续，结果待核对。"
        self.seq = event["seq"]
        request_id = event["request"]
        if event["phase"] == "started":
            self.requests[request_id] = copy.deepcopy(event)
            if event["operation"] == "add":
                current = self.requests.get(self.latest, {})
                if event["order"] > current.get("order", 0):
                    self.latest = request_id
            while len(self.requests) > 128:
                self.requests.popitem(last=False)
            return
        initial = self.requests.get(request_id)
        if not initial or initial["phase"] != "started" or any(initial[k] != event[k] for k in ("operation", "order", "relation")):
            self.problem = "回执缺少对应请求，结果待核对。"
            return
        completed = copy.deepcopy(event)
        completed["received_at"] = received_at or utc_now()
        self.requests[request_id] = completed
        if event["operation"] == "screenshot":
            target = self.requests.get(event["relation"])
            if target and target["operation"] == "add" and target["phase"] == "finished" and target["result"]["write"] == "verified":
                if event["result"]["screenshot"] == "saved" and event["number"] != target["number"]:
                    self.problem = "截图与正式账号不一致，结果待核对。"
                    return
                # An old screenshot can update its own request, never replace a newer add.
                target["result"]["screenshot"] = event["result"]["screenshot"]
                target["screenshot_code"] = event["result"]["code"]

    def snapshot(self) -> dict:
        return dict(session=self.session, latest=copy.deepcopy(self.requests.get(self.latest)), problem=self.problem)


class ReceiptLog:
    """Read one bound local log with a fixed byte budget, never search history."""
    def __init__(self, path: Path, session: str, *, root: Path, offset: int = 0):
        if not _ID.fullmatch(session) or not path.resolve().is_relative_to(root.resolve()) or offset < 0:
            raise ValueError("invalid receipt log binding")
        self.path = path
        self.root = root
        self.session = session
        self.offset = offset
        self.stream = ReceiptStream(session)
        self.state = ReceiptState(session)
        self._identity = None
        self._lock = threading.RLock()

    def read(self) -> dict:
        with self._lock:
            try:
                if not self.path.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError("receipt log outside binding")
                info = self.path.stat()
                identity = (info.st_dev, info.st_ino)
                if self._identity is not None and identity != self._identity or info.st_size < self.offset:
                    raise ValueError("receipt log replaced or truncated")
                self._identity = identity
                with self.path.open("rb") as stream:
                    stream.seek(self.offset)
                    chunk = stream.read(MAX_READ)
                self.offset += len(chunk)
                for event in self.stream.feed(chunk):
                    self.state.accept(event)
                if self.stream.problem:
                    self.state.problem = self.stream.problem
            except (OSError, ValueError):
                self.state.problem = "采集回执无法读取，结果待核对；请查看采集日志。"
            return self.state.snapshot()

    def snapshot(self) -> dict:
        with self._lock:
            return self.state.snapshot()
