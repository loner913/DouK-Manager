"""Read-only, bounded data for the modern command palette."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from douk_manager.config import ManagedPaths
from douk_manager.core.log_file_index import LogFile, LogFileIndex, LogSourceSnapshot
from douk_manager.core.search_paths import DirectoryIdentity, FileIdentity


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    master_file: FileIdentity
    master_version: str
    a_number: int


@dataclass(frozen=True, slots=True)
class SearchMatch:
    kind: str
    title: str
    subtitle: str
    payload: object
    identity: AccountIdentity | FileIdentity | LogFile | None = None


@dataclass(frozen=True, slots=True)
class SearchResults:
    account_matches: tuple[SearchMatch, ...]
    task_matches: tuple[SearchMatch, ...]
    account_more: int
    task_more: int
    account_readable: bool
    log_matches: tuple[SearchMatch, ...] = ()
    log_more: int = 0
    log_sources: tuple[LogSourceSnapshot, ...] = ()
    task_readable: bool = True


@dataclass(frozen=True, slots=True)
class _AccountRecord:
    match: SearchMatch
    url: str
    mark: str


@dataclass(frozen=True, slots=True)
class _TaskRecord:
    match: SearchMatch
    name: str


class SearchIndex:
    """Build on open; filter cached normalized fields with zero filesystem I/O."""

    RESULT_LIMIT = 50

    def __init__(self, paths: ManagedPaths) -> None:
        self.paths = paths
        self._accounts: tuple[_AccountRecord, ...] = ()
        self._by_number: dict[str, SearchMatch] = {}
        self._tasks: tuple[_TaskRecord, ...] = ()
        self.account_readable = False
        self.task_readable = True
        self.master_version: str | None = None
        # Isolated palette callers may supply only master_settings and tasks.
        self.log_index = LogFileIndex(paths) if all(hasattr(paths, attr) for attr in (
            "logs", "download_task_logs", "manager_logs", "collector_logs",
            "index_refresh_logs", "index_cleanup_logs", "volume",
        )) else None
        self._built = False

    @staticmethod
    def _string(value: object) -> str:
        return value if isinstance(value, str) else ""

    def rebuild(self) -> None:
        accounts: list[_AccountRecord] = []
        self.account_readable = False
        self.master_version = None
        try:
            master = self.paths.master_settings
            directory = DirectoryIdentity.capture(master.parent, master.parent)
            identity = FileIdentity.capture(directory, master)
            raw_bytes = identity.path.read_bytes()
            document = json.loads(raw_bytes.decode("utf-8-sig"))
            if not isinstance(document, dict) or not isinstance(document.get("accounts_urls"), list):
                raise ValueError("settings_master.json 缺少 accounts_urls 数组")
            if not identity.is_current(master.parent, master.parent):
                raise ValueError("主档读取期间已被替换")
            version = sha256(raw_bytes).hexdigest()
            for number, raw in enumerate(document["accounts_urls"], start=1):
                if not isinstance(raw, dict):
                    continue  # Preserve array slots; do not renumber later rows.
                url, mark = self._string(raw.get("url")), self._string(raw.get("mark"))
                match = SearchMatch("account", f"A{number}", mark or url or "主档账号", number,
                                    AccountIdentity(identity, version, number))
                accounts.append(_AccountRecord(match, url.casefold(), mark.casefold()))
            self.master_version = version
            self.account_readable = True
        except (OSError, ValueError, RuntimeError):
            accounts = []

        tasks: list[_TaskRecord] = []
        self.task_readable = True
        try:
            root = self.paths.tasks
            directory = DirectoryIdentity.capture(root, root.parent)
            for path in sorted(root.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
                if path.suffix.casefold() != ".json":
                    continue
                try:
                    identity = FileIdentity.capture(directory, path)
                except (OSError, ValueError, RuntimeError):
                    continue
                match = SearchMatch("task", path.stem, "任务模板 · 只读定位", path.stem, identity)
                tasks.append(_TaskRecord(match, path.stem.casefold()))
            if not directory.is_current(root, root.parent):
                raise ValueError("任务目录读取期间已被替换")
        except FileNotFoundError:
            tasks = []  # Missing directory is empty, never a request to create it.
        except (OSError, ValueError, RuntimeError):
            tasks = []
            self.task_readable = False

        self._accounts = tuple(accounts)
        self._by_number = {str(record.match.payload): record.match for record in accounts}
        self._tasks = tuple(tasks)
        if self.log_index is not None:
            self.log_index.rebuild()
        self._built = True

    def search(self, query: str) -> SearchResults:
        if not self._built:
            self.rebuild()
        needle = query.strip().casefold()
        account_matches: list[SearchMatch] = []
        task_matches: list[SearchMatch] = []
        numbered = re.fullmatch(r"a?([0-9]+)", needle)
        # String key avoids both A12/A120 overlap and arbitrarily long int input.
        number_text = (numbered.group(1).lstrip("0") or "0") if numbered else None
        exact = self._by_number.get(number_text) if number_text is not None else None
        if needle:
            if exact is not None:
                account_matches = [exact]
            elif not (numbered and needle.startswith("a")):
                account_matches = [record.match for record in self._accounts
                                   if needle in record.url or needle in record.mark]
                task_matches = [record.match for record in self._tasks if needle in record.name]
        log_results = self.log_index.search(needle) if self.log_index is not None else None
        return SearchResults(
            tuple(account_matches[:self.RESULT_LIMIT]), tuple(task_matches[:self.RESULT_LIMIT]),
            max(0, len(account_matches) - self.RESULT_LIMIT),
            max(0, len(task_matches) - self.RESULT_LIMIT), self.account_readable,
            tuple(SearchMatch("log", entry.name, f"{entry.source_title}日志 · {entry.display_path}",
                              entry, entry) for entry in log_results.files) if log_results else (),
            log_results.more if log_results else 0,
            self.log_index.snapshots if self.log_index is not None else (), self.task_readable,
        )

    def is_current(self, match: SearchMatch) -> bool:
        """Activation-time check; never route a False result by its old payload."""
        identity = match.identity
        if match.kind == "account" and isinstance(identity, AccountIdentity):
            master = self.paths.master_settings
            if identity.a_number != match.payload or not identity.master_file.is_current(master.parent, master.parent):
                return False
            if identity.master_file.path != master.absolute():
                return False
            try:
                data = master.read_bytes()
                return (sha256(data).hexdigest() == identity.master_version
                        and identity.master_file.is_current(master.parent, master.parent))
            except OSError:
                return False
        if match.kind == "task" and isinstance(identity, FileIdentity):
            return identity.is_current(self.paths.tasks, self.paths.tasks.parent)
        if match.kind == "log" and isinstance(identity, LogFile) and self.log_index is not None:
            return self.log_index.is_current(identity)
        return False


__all__ = ["SearchIndex", "SearchMatch", "SearchResults", "AccountIdentity"]
