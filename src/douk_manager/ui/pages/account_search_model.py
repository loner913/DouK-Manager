"""One audit table: current master fields plus version-bound audit evidence."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json

from PySide6.QtCore import Qt
from douk_manager.gui import AccountAuditTableModel, _audit_disposition_label
from douk_manager.core.search_paths import DirectoryIdentity, FileIdentity


@dataclass(frozen=True)
class MasterRow:
    a_number: int
    mark: str
    url: str
    master_enable: bool


class AccountSearchModel(AccountAuditTableModel):
    HEADERS = ("A编号", "主档备注 / 主页 URL", "主档启用", "身份", "可达", "隐私",
               "建议", "我的决定", "理由 / 证据")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.master_version = None
        self.report = None
        self.read_error = ""
        self._audit_by_number = {}

    @property
    def audit_current(self):
        return (not self.read_error and self.master_version is not None and self.report is not None
                and self.report.master_sha256.casefold() == self.master_version.casefold())

    def refresh_master(self, path):
        """Explicit entry/manual refresh only. No log scan, repair or watcher."""
        try:
            parent = path.parent
            directory = DirectoryIdentity.capture(parent, parent)
            identity = FileIdentity.capture(directory, path)
            raw = path.read_bytes()
            version = sha256(raw).hexdigest()
            if not self.read_error and version == self.master_version:
                # A matching digest can reuse the rows, never the path identity.
                if not identity.is_current(parent, parent):
                    raise ValueError("主档读取期间变化")
                return False
            doc = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(doc, dict) or not isinstance(doc.get("accounts_urls"), list):
                raise ValueError("主档缺少 accounts_urls 数组")
            if not identity.is_current(parent, parent):
                raise ValueError("主档读取期间变化")
            rows = tuple(MasterRow(i, str(value.get("mark", "")), str(value.get("url", "")),
                                   value.get("enable", True) is not False)
                         for i, value in enumerate(doc["accounts_urls"], 1) if isinstance(value, dict))
            error = ""
        except (OSError, ValueError, RuntimeError) as exc:
            rows, version, error = (), None, f"主档不可读／无效：{exc}"
        changed = version != self.master_version or error != self.read_error
        if changed:
            self.beginResetModel()
            self._entries = rows
            self.master_version, self.read_error = version, error
            self._rebuild_visible_entries()
            self.endResetModel()
        return changed

    def set_report(self, report):
        self.beginResetModel()
        self.report = report
        self._audit_by_number = {} if report is None else {e.a_number: e for e in report.entries}
        self._rebuild_visible_entries()
        self.endResetModel()

    def _matches(self, row):
        if self._account_number is not None and row.a_number != self._account_number:
            return False
        if self._filter_mode == "all":
            return True
        if self._filter_mode == "disabled":
            return not row.master_enable
        entry = self._audit_by_number.get(row.a_number) if self.audit_current else None
        return entry is not None and super()._matches(entry)

    def master_at(self, row):
        return self._visible_entries[row] if 0 <= row < len(self._visible_entries) else None

    def entry_at(self, row):
        master = self.master_at(row)
        return self._audit_by_number.get(master.a_number) if master and self.audit_current else None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (role == Qt.ItemDataRole.TextAlignmentRole
                and orientation == Qt.Orientation.Horizontal
                and 0 <= section < len(self.HEADERS)):
            return Qt.AlignmentFlag.AlignCenter
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = self.master_at(index.row()) if index.isValid() else None
        if row is None:
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.UserRole:
            return row.a_number
        entry = self.entry_at(index.row())
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{row.mark}\n{row.url}\n" + (entry.suggestion_reason if entry else "审计过期" if self.report else "尚未审计")
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        column = index.column()
        if column < 3:
            return (f"A{row.a_number}", f"{row.mark}\n{row.url}".strip(),
                    "启用" if row.master_enable else "停用")[column]
        if column == 7:
            decision = self._decisions.get(row.a_number)
            return _audit_disposition_label(decision) if decision is not None else (
                _audit_disposition_label(entry.disposition) if entry else "—")
        if not entry:
            return "过期" if self.report else "尚未审计"
        from douk_manager.gui import (_audit_identity_label, _audit_reachability_label,
                                      _audit_privacy_label, _audit_suggestion_label)
        return {3: _audit_identity_label(entry.identity), 4: _audit_reachability_label(entry.reachability),
                5: _audit_privacy_label(entry.privacy), 6: _audit_suggestion_label(entry.suggestion),
                8: entry.suggestion_reason}.get(column)
