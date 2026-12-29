"""Per-run, append-only stop detection, independent of account progress/summary."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .download_summary import NativeLogState
from .log_scan_budget import LogScanBudget


@dataclass
class _Cursor:
    offset: int
    modified: int
    tail: bytes = b""
    matched: bool = False


class InterruptionProbe:
    """Follow file identities across renames. Never join fragments across a rewrite."""

    def __init__(self, baseline: tuple[NativeLogState, ...]):
        self._files = {
            state.identity: _Cursor(state.size, state.mtime_ns)
            for state in baseline if state.identity and state.identity[1]
        }
        self._legacy = {str(state.path.resolve()).casefold(): state for state in baseline
                        if not state.identity or not state.identity[1]}

    def scan(self, directory: Path, markers: tuple[str, ...]) -> bool:
        if not directory.is_dir():
            return False
        root = directory.resolve()
        # All supported markers are ASCII or Chinese. Retain raw bytes so a
        # split UTF-8 character is decoded together with its suffix next time.
        overlap = max(64, *(len(word.encode("utf-8")) for word in markers))
        scan_budget = LogScanBudget()
        for path in root.glob("*.log"):
            try:
                path = path.resolve()
                if path.parent != root:
                    continue
                stat = path.stat()
                key = str(path).casefold()
                identity = (stat.st_dev, stat.st_ino) if stat.st_ino else key
                cursor = self._files.get(identity)
                if cursor is None:
                    old = self._legacy.pop(key, None)
                    cursor = _Cursor(old.size, old.mtime_ns) if old else _Cursor(0, -1)
                    self._files[identity] = cursor
                if stat.st_size == cursor.offset and stat.st_mtime_ns == cursor.modified:
                    if cursor.matched:
                        return True
                    continue
                with path.open("rb") as stream:
                    actual = os.fstat(stream.fileno())
                    if (actual.st_dev, actual.st_ino) != (stat.st_dev, stat.st_ino):
                        continue  # replaced between stat and open
                    if cursor.tail:
                        stream.seek(cursor.offset - len(cursor.tail))
                    if (actual.st_size < cursor.offset
                            or (cursor.tail and stream.read(len(cursor.tail)) != cursor.tail)):
                        cursor = self._files[identity] = _Cursor(0, -1)
                    stream.seek(cursor.offset)
                    while cursor.offset < actual.st_size:
                        scan_budget.checkpoint()
                        block = stream.read(min(64 * 1024, actual.st_size - cursor.offset))
                        if not block:
                            break
                        data = cursor.tail + block
                        cursor.tail = data[-overlap:]
                        cursor.offset += len(block)
                        text = data.decode("utf-8", errors="replace").casefold()
                        if any(marker in text for marker in markers):
                            cursor.matched = True
                            return True
                    if cursor.offset == actual.st_size:
                        cursor.modified = actual.st_mtime_ns
                    if cursor.matched:
                        return True
            except OSError:
                # Sharing violations and rotations are transient. Keep the last
                # consumed offset and let the next observation retry this file.
                continue
        return False

