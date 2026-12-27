from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, BinaryIO

from douk_manager.config import (
    LEGACY_ENGINE_EXE_NAME,
    SIBLING_ENGINE_EXE_NAME,
    EngineLayout,
    ManagedPaths,
)
from douk_manager.core.backup import BackupService, sha256_file, sqlite_quick_check
from douk_manager.core.json_store import JsonFileError, read_json, write_json_atomic
from douk_manager.core.locks import critical_section
from douk_manager.operation import TaskCancelled

if TYPE_CHECKING:
    from douk_manager.operation import OperationContext


class EngineUpdateError(RuntimeError):
    pass


class RollbackOrigin(str, Enum):
    """Identifies which managed history directory owns a rollback point."""

    ROLLBACK = "ROLLBACK"
    SUPERSEDED = "SUPERSEDED"


class RollbackIntegrity(str, Enum):
    OK = "OK"
    NO_MANIFEST = "NO_MANIFEST"
    MISSING_MAIN = "MISSING_MAIN"
    MISSING_INTERNAL = "MISSING_INTERNAL"
    HASH_MISMATCH = "HASH_MISMATCH"
    CONTAINS_VOLUME = "CONTAINS_VOLUME"
    UNREADABLE = "UNREADABLE"


class RollbackApplyGate(str, Enum):
    ALLOWED = "ALLOWED"
    ALLOWED_WITH_WARNING = "ALLOWED_WITH_WARNING"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class EngineRollbackPoint:
    directory: Path
    origin: RollbackOrigin
    stamp: str
    installed_at: datetime | None
    archive_name: str | None
    archive_sha256: str | None
    main_exe_sha256: str | None
    main_exe_bytes: int | None
    internal_file_count: int | None
    has_manifest: bool
    integrity: RollbackIntegrity
    reject_reason: str
    observed_main_sha256: str | None = None
    note: str = ""
    # cx_Freeze points add a program manifest; legacy points keep the defaults.
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL
    exe_name: str = LEGACY_ENGINE_EXE_NAME
    stored_entries: tuple[str, ...] = ()
    installed_entries: tuple[str, ...] = ()
    stored_fingerprints: dict[str, Any] | None = None


@dataclass(frozen=True)
class RollbackApplyDecision:
    gate: RollbackApplyGate
    reason: str
    requires_second_confirm: bool


@dataclass(frozen=True)
class EngineRollbackPreview:
    point: EngineRollbackPoint
    current_main_sha256: str
    current_internal_file_count: int
    volume_path: Path
    critical_files: dict[str, str]
    is_same_as_current: bool
    volume_stays: bool = True
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL
    exe_name: str = LEGACY_ENGINE_EXE_NAME
    # cx_Freeze only: current entries a rollback moves out / point entries it moves in.
    replace_entries: tuple[str, ...] = ()
    restore_entries: tuple[str, ...] = ()
    comparison: object | None = None


@dataclass(frozen=True)
class EngineRollbackResult:
    point: EngineRollbackPoint
    backup_path: Path
    superseded_path: Path
    restored_main_sha256: str
    replaced_main_sha256: str
    preserved_files: tuple[str, ...]
    source_had_manifest: bool
    observed_main_sha256: str
    observed_main_bytes: int
    source_directory: Path
    manifest_verified: bool
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL
    exe_name: str = LEGACY_ENGINE_EXE_NAME
    replaced_entries: tuple[str, ...] = ()
    restored_entries: tuple[str, ...] = ()


@dataclass(frozen=True)
class EngineRollbackUsage:
    rollback_count: int
    rollback_bytes: int
    superseded_count: int
    superseded_bytes: int
    total_bytes: int


_ROLLBACK_REASONS = {
    RollbackIntegrity.OK: "安装清单校验通过。",
    RollbackIntegrity.NO_MANIFEST: "缺少安装清单，无法核对与已安装版本的一致性。",
    RollbackIntegrity.MISSING_MAIN: "回退点缺少 main.exe。",
    RollbackIntegrity.MISSING_INTERNAL: "回退点缺少 _internal。",
    RollbackIntegrity.HASH_MISMATCH: "main.exe 与安装清单哈希不一致。",
    RollbackIntegrity.CONTAINS_VOLUME: "回退点包含正式 Volume，拒绝执行。",
    RollbackIntegrity.UNREADABLE: "回退点文件无法读取。",
}


def rollback_can_apply(point: EngineRollbackPoint) -> RollbackApplyDecision:
    """The one IO-free execution gate shared by UI and service callers."""

    if point.integrity is RollbackIntegrity.OK:
        return RollbackApplyDecision(
            RollbackApplyGate.ALLOWED,
            _ROLLBACK_REASONS[RollbackIntegrity.OK],
            False,
        )
    if point.integrity is RollbackIntegrity.NO_MANIFEST:
        return RollbackApplyDecision(
            RollbackApplyGate.ALLOWED_WITH_WARNING,
            _ROLLBACK_REASONS[RollbackIntegrity.NO_MANIFEST],
            True,
        )
    return RollbackApplyDecision(
        RollbackApplyGate.REJECTED,
        point.reject_reason or _ROLLBACK_REASONS.get(point.integrity, "回退点不可执行。"),
        False,
    )


@dataclass(frozen=True)
class EnginePackagePreview:
    archive: Path
    archive_sha256: str
    package_prefix: str
    file_count: int
    uncompressed_bytes: int
    main_exe_bytes: int
    contains_packaged_volume: bool
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL
    exe_name: str = LEGACY_ENGINE_EXE_NAME
    program_entries: tuple[str, ...] = (LEGACY_ENGINE_EXE_NAME, "_internal")
    comparison: object | None = None


@dataclass(frozen=True)
class EngineOwnershipRegistration:
    engine_exe: Path
    record_path: Path
    archive_sha256: str
    program_entries: tuple[str, ...]
    file_count: int
    already_registered: bool


@dataclass(frozen=True)
class EngineUpdateResult:
    archive: Path
    backup_path: Path
    rollback_path: Path
    archive_sha256: str
    old_main_sha256: str
    new_main_sha256: str
    preserved_files: tuple[str, ...]
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL
    exe_name: str = LEGACY_ENGINE_EXE_NAME
    replaced_entries: tuple[str, ...] = ()


@dataclass(frozen=True)
class _PackageAnalysis:
    preview: EnginePackagePreview
    members: tuple[tuple[zipfile.ZipInfo, PurePosixPath], ...]
    root_parts: tuple[str, ...]
    layout: EngineLayout = EngineLayout.LEGACY_INTERNAL


class EngineUpdateService:
    MAX_FILES = 100_000
    MAX_UNCOMPRESSED_BYTES = 8 * 1024 * 1024 * 1024
    CRITICAL_NAMES = (
        "settings_master.json",
        "settings.json",
        "DouK-Downloader.db",
    )
    ENGINE_SIDECAR_NAMES = ("encipher.py",)
    ROLLBACK_NOTES_SCHEMA = 1
    ROLLBACK_NOTES_FILENAME = "engine_rollback_notes.json"
    MAX_ROLLBACK_NOTE_CHARS = 200
    # cx_Freeze history points carry an explicit program manifest.
    SIBLING_MANIFEST_SCHEMA = 3
    SIBLING_OWNERSHIP_SCHEMA = 1
    _LAYOUT_LABELS = {
        EngineLayout.LEGACY_INTERNAL: "main.exe 与 _internal",
        EngineLayout.SIBLING_VOLUME: "DouK-Downloader.exe 与同级 Volume",
    }
    _RESERVED_POINT_NAMES = frozenset(
        {
            "update-manifest.json",
            "rollback-manifest.json",
            "update-failed.json",
            "rollback-failed.json",
        }
    )
    # Preview fields that describe the layout; kept out of the legacy audit dict.
    _PREVIEW_AUDIT_EXTRAS = frozenset({"layout", "exe_name", "program_entries", "comparison"})

    _ROLLBACK_ROOTS = (
        ("EngineRollback", RollbackOrigin.ROLLBACK, "update-manifest.json"),
        ("EngineSuperseded", RollbackOrigin.SUPERSEDED, "rollback-manifest.json"),
    )

    def __init__(
        self,
        paths: ManagedPaths,
        backup: BackupService,
        *,
        process_guard: Callable[[], None] | None = None,
    ) -> None:
        self.paths = paths
        self.backup = backup
        self._process_guard = process_guard

    def register_installation(
        self,
        archive: Path,
        expected_sha256: str,
        *,
        context: OperationContext | None = None,
    ) -> EngineOwnershipRegistration:
        """Register an unpacked cx_Freeze install against a trusted ZIP."""
        self._raise_if_cancelled(context)
        self._require_sibling_install("首次登记")
        self._ordinary_stat(self.paths.engine_root)
        digest = expected_sha256.strip().lower().removeprefix("sha256:").strip()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise EngineUpdateError("请填写从可信构建记录取得的 ZIP SHA-256 校验码。")
        if archive.suffix.casefold() != ".zip" or not archive.is_file():
            raise EngineUpdateError("请选择解压这套引擎时使用的原始 ZIP。")
        try:
            if self._sha256_file_with_context(archive, context=context) != digest:
                raise EngineUpdateError("ZIP 与可信构建记录的 SHA-256 校验码不一致。")
            analysis = self._analyse(archive, context=context)
            if analysis.preview.archive_sha256 != digest:
                raise EngineUpdateError("ZIP 在核验期间发生变化，首次登记已停止。")
            if analysis.layout is not EngineLayout.SIBLING_VOLUME:
                raise EngineUpdateError("首次登记需要 DouK-Downloader.exe 对应的同级布局 ZIP。")
            entries = self._program_entries_from_archive(analysis, context=context)
        except (OSError, zipfile.BadZipFile) as exc:
            raise EngineUpdateError(f"无法核对引擎 ZIP：{exc}") from exc

        record = self.sibling_ownership_path
        exe = self.paths.engine_exe.resolve()
        with critical_section(self.paths.lock_file):
            for name, expected in entries.items():
                self._raise_if_cancelled(context)
                installed = self._find_entry(self.paths.engine_root, name)
                if installed is None:
                    raise EngineUpdateError(f"安装目录缺少 ZIP 中的程序项：{name}。")
                if self._program_fingerprint(installed, context=context) != expected:
                    raise EngineUpdateError(f"安装目录的程序项与 ZIP 不一致：{name}。")

            # The ownership directory must stay in the Manager's own Updates tree.
            for directory in (self.paths.updates, record.parent):
                if os.path.lexists(directory) and not stat.S_ISDIR(self._ordinary_stat(directory).st_mode):
                    raise EngineUpdateError(f"归属记录目录无效：{directory}")
            already_registered = os.path.lexists(record)
            if already_registered:
                if not stat.S_ISREG(self._ordinary_stat(record).st_mode):
                    raise EngineUpdateError(f"已有程序归属记录无效：{record}")
                if self._load_sibling_ownership()["entries"] != entries:
                    raise EngineUpdateError("此安装已有程序归属记录，首次登记不能覆盖它。")
            else:
                if context is not None:
                    context.enter_critical_phase()
                try:
                    write_json_atomic(record, {
                        "schema": self.SIBLING_OWNERSHIP_SCHEMA,
                        "engine_exe": str(exe),
                        "source_archive_sha256": digest,
                        "entries": entries,
                    })
                except (OSError, JsonFileError) as exc:
                    raise EngineUpdateError(f"无法保存首次登记记录：{exc}") from exc

        return EngineOwnershipRegistration(
            engine_exe=exe,
            record_path=record,
            archive_sha256=digest,
            program_entries=tuple(sorted(entries, key=str.casefold)),
            file_count=sum(len(entry["files"]) if entry["kind"] == "directory" else 1 for entry in entries.values()),
            already_registered=already_registered,
        )

    def preview(
        self,
        archive: Path,
        *,
        context: OperationContext | None = None,
    ) -> EnginePackagePreview:
        analysis = self._analyse(archive, context=context)
        if analysis.layout is EngineLayout.SIBLING_VOLUME:
            self._require_sibling_install("预检")
            ownership = self._load_sibling_ownership()
            self._owned_collisions(analysis.preview.program_entries, ownership, context=context)
        return analysis.preview

    def apply(
        self,
        archive: Path,
        *,
        context: OperationContext | None = None,
        expected_archive: str | None = None,
    ) -> EngineUpdateResult:
        if context is not None:
            context.raise_if_cancelled()
        analysis = self._analyse(archive, context=context)
        if expected_archive is not None and analysis.preview.archive_sha256 != expected_archive:
            raise EngineUpdateError("更新包在确认后发生变化，请重新预检。")
        if analysis.layout is not self.paths.engine_layout:
            raise EngineUpdateError(
                "更新包布局与当前下载引擎布局不一致"
                f"（更新包：{self._layout_label(analysis.layout)}；"
                f"当前：{self._layout_label(self.paths.engine_layout)}），拒绝更新。"
            )
        if analysis.layout is EngineLayout.SIBLING_VOLUME:
            return self._apply_sibling_update(analysis, context=context)
        preview = analysis.preview
        self.backup.validate_live_data()
        if not self.paths.engine_exe.is_file():
            raise EngineUpdateError(f"当前下载引擎不存在：{self.paths.engine_exe}")
        current_internal = self.paths.engine_root / "_internal"
        if not current_internal.is_dir():
            raise EngineUpdateError(f"当前下载引擎缺少 _internal：{current_internal}")
        if self.paths.volume.resolve() != (current_internal / "Volume").resolve():
            raise EngineUpdateError("正式 Volume 位置与下载引擎目录不一致，拒绝更新。")

        critical_before = self._critical_hashes()
        sidecar_before = self._sidecar_hashes()
        old_main_sha256 = sha256_file(self.paths.engine_exe)
        backup_kwargs = {
            "category": "BeforeEngineUpdate",
            "metadata": {
                "archive": str(preview.archive),
                "archive_sha256": preview.archive_sha256,
                "old_main_sha256": old_main_sha256,
            },
            "keep_latest": 2,
        }
        backup_path = self.backup.create_full_snapshot(**backup_kwargs)
        if context is not None:
            context.raise_if_cancelled()

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
        staging = self.paths.updates / "EngineStaging" / f"{stamp}-{uuid.uuid4().hex}"
        rollback = self.paths.updates / "EngineRollback" / stamp
        staged_package: Path | None = None
        old_exe = rollback / self.paths.engine_exe.name
        old_internal = rollback / "_internal"
        try:
            staging.mkdir(parents=True)
            rollback.mkdir(parents=True)
            self._extract(analysis, staging)
            staged_package = staging.joinpath(*analysis.root_parts)
            new_exe = staged_package / "main.exe"
            new_internal = staged_package / "_internal"
            if not new_exe.is_file() or not new_internal.is_dir():
                raise EngineUpdateError("解压后的更新包结构无效。")

            packaged_volume = new_internal / "Volume"
            if packaged_volume.is_dir():
                shutil.rmtree(packaged_volume)
            elif packaged_volume.exists():
                packaged_volume.unlink()
            new_main_sha256 = sha256_file(new_exe)

            if context is not None:
                context.enter_critical_phase()

            shutil.move(str(self.paths.engine_exe), str(old_exe))
            shutil.move(str(current_internal), str(old_internal))
            shutil.move(str(new_internal), str(current_internal))
            self._move_live_volume(old_internal / "Volume", current_internal / "Volume")
            shutil.move(str(new_exe), str(self.paths.engine_exe))

            self._verify_after_update(
                critical_before,
                new_main_sha256,
                sidecar_before=sidecar_before,
            )
            manifest = {
                "schema": 1,
                "installed_at": datetime.now().isoformat(timespec="seconds"),
                "archive": str(preview.archive),
                "archive_sha256": preview.archive_sha256,
                "backup_path": str(backup_path),
                "engine_exe": str(self.paths.engine_exe),
                "old_main_sha256": old_main_sha256,
                "new_main_sha256": new_main_sha256,
                "critical_files": critical_before,
                "preview": {
                    key: str(value) if isinstance(value, Path) else value
                    for key, value in asdict(preview).items()
                    if key not in self._PREVIEW_AUDIT_EXTRAS
                },
            }
            manifest_path = rollback / "update-manifest.json"
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            if json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
                raise EngineUpdateError("更新清单复读校验失败。")
            return EngineUpdateResult(
                archive=preview.archive,
                backup_path=backup_path,
                rollback_path=rollback,
                archive_sha256=preview.archive_sha256,
                old_main_sha256=old_main_sha256,
                new_main_sha256=new_main_sha256,
                preserved_files=self.CRITICAL_NAMES,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            rollback_error = self._restore_failed_update(
                old_exe,
                old_internal,
                sidecar_before=sidecar_before,
            )
            if rollback_error:
                raise EngineUpdateError(
                    "下载引擎更新失败，自动回退也未完整完成。"
                    f"正式数据备份位于：{backup_path}；回退目录：{rollback}；"
                    f"原始错误：{exc}；回退错误：{rollback_error}"
                ) from exc
            if isinstance(exc, EngineUpdateError):
                raise
            raise EngineUpdateError(f"下载引擎更新失败，旧引擎已自动恢复：{exc}") from exc
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def list_rollback_points(
        self,
        *,
        context: OperationContext | None = None,
    ) -> tuple[EngineRollbackPoint, ...]:
        """Read both managed engine-history directories without changing them."""

        points: list[EngineRollbackPoint] = []
        notes = self._read_rollback_notes()
        for directory_name, origin, manifest_name in self._ROLLBACK_ROOTS:
            self._raise_if_cancelled(context)
            root = self.paths.updates / directory_name
            if not root.exists():
                continue
            try:
                candidates = sorted(root.iterdir(), key=lambda path: path.name)
            except OSError as exc:
                raise EngineUpdateError("回退点目录无法读取。") from exc
            for candidate in candidates:
                self._raise_if_cancelled(context)
                try:
                    if not candidate.is_dir():
                        continue
                    # A consumed point retains its manifest but no longer owns an engine.
                    if not self._point_owns_program(candidate, manifest_name):
                        continue
                except OSError:
                    pass
                points.append(
                    self._inspect_rollback_point(
                        candidate,
                        origin=origin,
                        manifest_name=manifest_name,
                        context=context,
                        note=notes.get(self._rollback_note_key(origin, candidate.name), ""),
                    )
                )
        return tuple(sorted(points, key=lambda point: point.stamp, reverse=True))

    def preview_rollback(
        self,
        point_dir: Path,
        *,
        context: OperationContext | None = None,
    ) -> EngineRollbackPreview:
        """Return a read-only preview, including hard-rejected candidates."""

        self._raise_if_cancelled(context)
        point_path, origin, manifest_name = self._rollback_location(point_dir)
        notes = self._read_rollback_notes()
        point = self._inspect_rollback_point(
            point_path,
            origin=origin,
            manifest_name=manifest_name,
            context=context,
            note=notes.get(self._rollback_note_key(origin, point_path.name), ""),
        )
        self._raise_if_cancelled(context)
        self.backup.validate_live_data()
        if point.layout is EngineLayout.SIBLING_VOLUME:
            return self._preview_sibling_rollback(point, context=context)
        if point.layout is not self.paths.engine_layout:
            raise EngineUpdateError("回退点布局与当前下载引擎布局不一致，拒绝回退。")
        current_internal = self.paths.engine_root / "_internal"
        if not self.paths.engine_exe.is_file():
            raise EngineUpdateError("当前下载引擎缺少 main.exe。")
        if not current_internal.is_dir():
            raise EngineUpdateError("当前下载引擎缺少 _internal。")
        if self.paths.volume.resolve() != (current_internal / "Volume").resolve():
            raise EngineUpdateError("正式 Volume 位置与下载引擎目录不一致，拒绝回退。")
        current_sha256 = self._sha256_file_with_context(
            self.paths.engine_exe,
            context=context,
        )
        current_file_count = self._count_files(current_internal, context=context)
        critical_files = self._critical_hashes()
        self._raise_if_cancelled(context)
        return EngineRollbackPreview(
            point=point,
            current_main_sha256=current_sha256,
            current_internal_file_count=current_file_count,
            volume_path=self.paths.volume,
            critical_files=critical_files,
            is_same_as_current=(
                point.main_exe_sha256 is not None
                and point.main_exe_sha256 == current_sha256
            ),
        )

    def measure_rollback_usage(
        self,
        *,
        context: OperationContext | None = None,
    ) -> EngineRollbackUsage:
        """Recursively stat both history roots; never mutate or prune them."""

        values: dict[RollbackOrigin, tuple[int, int]] = {}
        for directory_name, origin, manifest_name in self._ROLLBACK_ROOTS:
            self._raise_if_cancelled(context)
            root = self.paths.updates / directory_name
            if not root.exists():
                values[origin] = (0, 0)
                continue
            count = 0
            size = 0
            try:
                for candidate in root.iterdir():
                    self._raise_if_cancelled(context)
                    if not candidate.is_dir():
                        continue
                    # A consumed point retains only its audit manifest and no
                    # longer represents an engine copy.
                    if not self._point_owns_program(candidate, manifest_name):
                        continue
                    count += 1
                    for path in candidate.rglob("*"):
                        self._raise_if_cancelled(context)
                        if path.is_file():
                            size += path.stat().st_size
            except OSError as exc:
                raise EngineUpdateError("回退点磁盘占用无法读取。") from exc
            values[origin] = (count, size)
        rollback_count, rollback_bytes = values.get(RollbackOrigin.ROLLBACK, (0, 0))
        superseded_count, superseded_bytes = values.get(
            RollbackOrigin.SUPERSEDED,
            (0, 0),
        )
        return EngineRollbackUsage(
            rollback_count=rollback_count,
            rollback_bytes=rollback_bytes,
            superseded_count=superseded_count,
            superseded_bytes=superseded_bytes,
            total_bytes=rollback_bytes + superseded_bytes,
        )

    @property
    def rollback_notes_path(self) -> Path:
        return self.paths.data / self.ROLLBACK_NOTES_FILENAME

    def set_rollback_note(self, point_dir: Path, note: str) -> str:
        """Persist user metadata separately from immutable engine history."""

        point_path, origin, manifest_name = self._rollback_location(point_dir)
        normalized = self._normalize_rollback_note(note)
        try:
            is_visible_point = point_path.is_dir() and self._point_owns_program(
                point_path, manifest_name
            )
        except OSError as exc:
            raise EngineUpdateError("回退点状态无法读取，备注未保存。") from exc
        if not is_visible_point:
            raise EngineUpdateError("回退点已不在当前列表中，备注未保存。")

        key = self._rollback_note_key(origin, point_path.name)
        with critical_section(self.paths.lock_file, timeout=1.0):
            notes = self._read_rollback_notes()
            if normalized:
                notes[key] = normalized
            else:
                notes.pop(key, None)
            try:
                write_json_atomic(
                    self.rollback_notes_path,
                    {
                        "schema": self.ROLLBACK_NOTES_SCHEMA,
                        "notes": notes,
                    },
                )
            except (OSError, JsonFileError) as exc:
                raise EngineUpdateError("回退点备注保存失败。") from exc
        return normalized

    def apply_rollback(
        self,
        point_dir: Path,
        *,
        accept_unverified: bool = False,
        context: OperationContext | None = None,
        expected_point: EngineRollbackPoint | None = None,
    ) -> EngineRollbackResult:
        """Replace only engine program files and preserve the live Volume."""

        self._raise_if_cancelled(context)
        with critical_section(self.paths.lock_file):
            self._raise_if_cancelled(context)
            preview = self.preview_rollback(point_dir, context=context)
            if expected_point is not None and preview.point != expected_point:
                raise EngineUpdateError("回退点在确认后发生变化，请重新预检。")
            decision = rollback_can_apply(preview.point)
            if decision.gate is RollbackApplyGate.REJECTED:
                raise EngineUpdateError(decision.reason)
            if decision.requires_second_confirm and not accept_unverified:
                raise EngineUpdateError("无清单回退点缺少二次确认，拒绝执行。")

            # Recheck every mutable prerequisite while the process lock is held.
            self.backup.validate_live_data()
            if preview.point.layout is EngineLayout.SIBLING_VOLUME:
                return self._apply_sibling_rollback(
                    preview, decision=decision, context=context
                )
            current_internal = self.paths.engine_root / "_internal"
            if not self.paths.engine_exe.is_file():
                raise EngineUpdateError("当前下载引擎缺少 main.exe。")
            if not current_internal.is_dir():
                raise EngineUpdateError("当前下载引擎缺少 _internal。")
            if self.paths.volume.resolve() != (current_internal / "Volume").resolve():
                raise EngineUpdateError("正式 Volume 位置与下载引擎目录不一致，拒绝回退。")

            point = preview.point
            observed_main_sha256 = self._sha256_file_with_context(
                point.directory / "main.exe",
                context=context,
            )
            observed_main_bytes = (point.directory / "main.exe").stat().st_size
            if (
                decision.gate is RollbackApplyGate.ALLOWED
                and observed_main_sha256 != point.main_exe_sha256
            ):
                raise EngineUpdateError(_ROLLBACK_REASONS[RollbackIntegrity.HASH_MISMATCH])
            critical_before = self._critical_hashes()
            sidecar_before = self._sidecar_hashes()
            replaced_main_sha256 = sha256_file(self.paths.engine_exe)
            backup_path = self.backup.create_full_snapshot(
                category="BeforeEngineRollback",
                metadata={
                    "rollback_point": str(point.directory),
                    "target_main_sha256": observed_main_sha256,
                    "replaced_main_sha256": replaced_main_sha256,
                },
                keep_latest=2,
            )
            self._raise_if_cancelled(context)
            if self._process_guard is not None:
                self._process_guard()

            superseded = self._next_history_directory("EngineSuperseded")
            source_main_recovery = superseded / ".rollback-source-main"
            if context is not None:
                context.enter_critical_phase()
            try:
                superseded.mkdir(parents=True)
                shutil.copy2(point.directory / "main.exe", source_main_recovery)
                shutil.move(
                    str(self.paths.engine_exe),
                    str(superseded / self.paths.engine_exe.name),
                )
                shutil.move(str(current_internal), str(superseded / "_internal"))
                shutil.move(
                    str(point.directory / "_internal"),
                    str(current_internal),
                )
                self._move_live_volume(
                    superseded / "_internal" / "Volume",
                    current_internal / "Volume",
                )
                shutil.move(
                    str(point.directory / "main.exe"),
                    str(self.paths.engine_exe),
                )
                self._verify_after_rollback(
                    critical_before,
                    observed_main_sha256,
                    sidecar_before=sidecar_before,
                )
                manifest = {
                    "schema": 1,
                    "replaced_at": datetime.now().isoformat(timespec="seconds"),
                    "installed_at": datetime.now().isoformat(timespec="seconds"),
                    "source_origin": point.origin.value,
                    "source_directory": str(point.directory),
                    "source_had_manifest": point.has_manifest,
                    "manifest_verified": decision.gate is RollbackApplyGate.ALLOWED,
                    "observed_main_sha256": observed_main_sha256,
                    "observed_main_bytes": observed_main_bytes,
                    "restored_main_sha256": observed_main_sha256,
                    "replaced_main_sha256": replaced_main_sha256,
                    "backup_path": str(backup_path),
                    "critical_files": critical_before,
                }
                manifest_path = superseded / "rollback-manifest.json"
                manifest_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                if json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
                    raise EngineUpdateError("回退结果清单复读校验失败。")
                source_main_recovery.unlink()
            except Exception as exc:
                restore_error = self._restore_failed_rollback(
                    superseded,
                    point.directory,
                    critical_before=critical_before,
                    sidecar_before=sidecar_before,
                    source_main_recovery=source_main_recovery,
                )
                if restore_error:
                    raise EngineUpdateError(
                        "下载引擎回退失败，自动恢复也未完整完成。"
                        f"正式数据备份位于：{backup_path}；被换下引擎目录：{superseded}；"
                        f"原始错误：{exc}；恢复错误：{restore_error}"
                    ) from exc
                if isinstance(exc, EngineUpdateError):
                    raise
                raise EngineUpdateError(
                    f"下载引擎回退失败，原引擎已自动恢复：{exc}"
                ) from exc

            return EngineRollbackResult(
                point=point,
                backup_path=backup_path,
                superseded_path=superseded,
                restored_main_sha256=observed_main_sha256,
                replaced_main_sha256=replaced_main_sha256,
                preserved_files=self.CRITICAL_NAMES + self.ENGINE_SIDECAR_NAMES,
                source_had_manifest=point.has_manifest,
                observed_main_sha256=observed_main_sha256,
                observed_main_bytes=observed_main_bytes,
                source_directory=point.directory,
                manifest_verified=decision.gate is RollbackApplyGate.ALLOWED,
            )

    # ------------------------------------------------------------------
    # cx_Freeze layout: <root>\DouK-Downloader.exe with a sibling Volume
    # ------------------------------------------------------------------

    @classmethod
    def _layout_label(cls, layout: EngineLayout) -> str:
        return cls._LAYOUT_LABELS.get(layout, layout.value)

    def _require_sibling_install(self, action: str) -> None:
        """The cx_Freeze flows only drive an install that uses the same layout."""

        if self.paths.engine_layout is not EngineLayout.SIBLING_VOLUME:
            raise EngineUpdateError(
                f"当前下载引擎不是 {SIBLING_ENGINE_EXE_NAME} 同级 Volume 布局，拒绝{action}。"
            )
        if not self.paths.engine_exe.is_file():
            raise EngineUpdateError(f"当前下载引擎不存在：{self.paths.engine_exe}")
        if self.paths.engine_exe.name.casefold() != SIBLING_ENGINE_EXE_NAME.casefold():
            raise EngineUpdateError(
                f"当前下载引擎主程序不是 {SIBLING_ENGINE_EXE_NAME}，拒绝{action}。"
            )
        if self.paths.volume.resolve() != (self.paths.engine_root / "Volume").resolve():
            raise EngineUpdateError(f"正式 Volume 位置与下载引擎目录不一致，拒绝{action}。")

    @staticmethod
    def _find_entry(directory: Path, name: str) -> Path | None:
        """Locate a top-level entry the way Windows resolves names, ignoring case."""

        folded = name.casefold()
        try:
            for entry in directory.iterdir():
                if entry.name.casefold() == folded:
                    return entry
        except OSError as exc:
            raise EngineUpdateError(f"无法检查引擎目录中的同名项：{directory}") from exc
        return None

    def _is_protected_entry(self, name: str) -> bool:
        """Volume and sidecars are never part of a program replacement."""

        folded = name.casefold()
        return folded == "volume" or folded in {
            sidecar.casefold() for sidecar in self.ENGINE_SIDECAR_NAMES
        }

    @property
    def sibling_ownership_path(self) -> Path:
        """Manager-owned inventory bound to the selected installation path."""
        identity = os.path.normcase(str(self.paths.engine_exe.resolve()))
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        return self.paths.updates / "EngineOwnership" / f"{key}.json"

    @staticmethod
    def _ordinary_stat(path: Path) -> os.stat_result:
        result = path.lstat()
        if stat.S_ISLNK(result.st_mode) or (
            getattr(result, "st_file_attributes", 0) & 0x400
        ):
            raise EngineUpdateError(f"程序项包含链接或重解析点，拒绝替换：{path}")
        return result

    def _program_fingerprint(
        self, path: Path, *, context: OperationContext | None = None,
        observed: Callable[[Path, int], None] | None = None,
    ) -> dict[str, Any]:
        """Describe an entire program entry, including empty directories."""
        self._raise_if_cancelled(context)
        try:
            info = self._ordinary_stat(path)
            mode = info.st_mode
            if stat.S_ISREG(mode):
                digest = self._sha256_file_with_context(path, context=context)
                if observed:
                    observed(path, info.st_size)
                return {"kind": "file", "sha256": digest}
            if not stat.S_ISDIR(mode):
                raise EngineUpdateError(f"程序项不是普通文件或目录：{path}")
            files: dict[str, str] = {}
            directories: list[str] = []
            def raise_walk_error(error: OSError) -> None:
                raise error

            for current, dir_names, file_names in os.walk(
                path, followlinks=False, onerror=raise_walk_error
            ):
                self._raise_if_cancelled(context)
                base = Path(current)
                for name in sorted(dir_names):
                    child = base / name
                    if not stat.S_ISDIR(self._ordinary_stat(child).st_mode):
                        raise EngineUpdateError(f"程序目录项无效：{child}")
                    directories.append(child.relative_to(path).as_posix())
                for name in sorted(file_names):
                    child = base / name
                    child_info = self._ordinary_stat(child)
                    if not stat.S_ISREG(child_info.st_mode):
                        raise EngineUpdateError(f"程序文件项无效：{child}")
                    files[child.relative_to(path).as_posix()] = self._sha256_file_with_context(
                        child, context=context
                    )
                    if observed:
                        observed(child, child_info.st_size)
            return {"kind": "directory", "directories": sorted(directories), "files": files}
        except TaskCancelled:
            raise
        except OSError as exc:
            raise EngineUpdateError(f"无法核验程序归属：{path}：{exc}") from exc

    def _program_entries_from_archive(
        self,
        analysis: _PackageAnalysis,
        *,
        context: OperationContext | None = None,
    ) -> dict[str, Any]:
        entries: dict[str, Any] = {}
        root = tuple(part.casefold() for part in analysis.root_parts)
        with analysis.preview.archive.open("rb") as source:
            with zipfile.ZipFile(source) as archive:
                for info, path in analysis.members:
                    self._raise_if_cancelled(context)
                    prefix = tuple(part.casefold() for part in path.parts[:len(root)])
                    relative = path.parts[len(root):]
                    if prefix != root or not relative:
                        continue
                    name, *children = relative
                    if self._is_protected_entry(name) or name.casefold() in self._RESERVED_POINT_NAMES:
                        continue
                    if not children and not info.is_dir():
                        if name in entries:
                            raise EngineUpdateError(f"ZIP 程序项同时是文件和目录：{name}")
                        with archive.open(info) as member:
                            entries[name] = {
                                "kind": "file",
                                "sha256": self._sha256_stream_with_context(member, context=context),
                            }
                        continue
                    directory = entries.setdefault(name, {"kind": "directory", "directories": set(), "files": {}})
                    if directory["kind"] != "directory":
                        raise EngineUpdateError(f"ZIP 程序项同时是文件和目录：{name}")
                    directory_depth = len(children) if info.is_dir() else len(children) - 1
                    directory["directories"].update(
                        "/".join(children[:depth]) for depth in range(1, directory_depth + 1)
                    )
                    if not info.is_dir():
                        with archive.open(info) as member:
                            directory["files"]["/".join(children)] = self._sha256_stream_with_context(
                                member, context=context
                            )
            # Recheck the same file handle that supplied the member bytes.
            source.seek(0)
            if self._sha256_stream_with_context(source, context=context) != analysis.preview.archive_sha256:
                raise EngineUpdateError("ZIP 在核验期间发生变化，首次登记已停止。")
        for entry in entries.values():
            if entry["kind"] == "directory":
                entry["directories"] = sorted(entry["directories"])
        return entries

    def _load_sibling_ownership(self) -> dict[str, Any]:
        try:
            document = read_json(self.sibling_ownership_path)
        except JsonFileError as exc:
            raise EngineUpdateError("缺少可核验的当前引擎程序归属清单，拒绝替换同名项。") from exc
        entries = document.get("entries")
        names = self._entry_list(list(entries)) if isinstance(entries, dict) else None
        expected_exe = os.path.normcase(str(self.paths.engine_exe.resolve()))
        declared_exe = document.get("engine_exe")
        if (
            document.get("schema") != self.SIBLING_OWNERSHIP_SCHEMA
            or not isinstance(declared_exe, str)
            or os.path.normcase(declared_exe) != expected_exe
            or names is None
            or len({name.casefold() for name in names}) != len(names)
            or any(self._is_protected_entry(name) or name.casefold() in self._RESERVED_POINT_NAMES for name in names)
            or self.paths.engine_exe.name.casefold() not in {name.casefold() for name in names}
            or any(not isinstance(value, dict) for value in entries.values())
        ):
            raise EngineUpdateError("当前引擎程序归属清单无效，拒绝替换同名项。")
        return document

    def _owned_collisions(
        self,
        names: tuple[str, ...],
        ownership: dict[str, Any],
        *,
        context: OperationContext | None,
    ) -> list[Path]:
        declared = {name.casefold(): value for name, value in ownership["entries"].items()}
        found: list[Path] = []
        for name in names:
            self._raise_if_cancelled(context)
            if self._is_protected_entry(name) or name.casefold() in self._RESERVED_POINT_NAMES:
                raise EngineUpdateError(f"程序清单包含受保护项：{name}")
            existing = self._find_entry(self.paths.engine_root, name)
            if existing is None:
                continue
            expected = declared.get(existing.name.casefold())
            if expected is None or self._program_fingerprint(existing, context=context) != expected:
                raise EngineUpdateError(f"同名项归属无法确认或内容已变化，拒绝替换：{existing.name}")
            found.append(existing)
        return found

    def _next_sibling_ownership(
        self, ownership: dict[str, Any], removed: tuple[str, ...], added: dict[str, Any]
    ) -> dict[str, Any]:
        excluded = {name.casefold() for name in (*removed, *added)}
        entries = {
            name: value for name, value in ownership["entries"].items()
            if name.casefold() not in excluded
        }
        entries.update(added)
        return {
            "schema": self.SIBLING_OWNERSHIP_SCHEMA,
            "engine_exe": str(self.paths.engine_exe.resolve()),
            "entries": entries,
        }

    @staticmethod
    def _record_move(
        journal: list[tuple[Path, Path]], source: Path, target: Path
    ) -> None:
        shutil.move(str(source), str(target))
        journal.append((source, target))

    @staticmethod
    def _undo_moves(journal: list[tuple[Path, Path]]) -> str:
        """Replay a move journal backwards; returns "" or what could not be undone."""

        problems: list[str] = []
        for source, target in reversed(journal):
            try:
                if target.exists():
                    if source.exists():
                        problems.append(f"原位置与新位置同时存在，未覆盖：{source}")
                    else:
                        shutil.move(str(target), str(source))
                elif not source.exists():
                    problems.append(f"移动后的程序项缺失：{target}")
            except OSError as exc:
                problems.append(f"{target} -> {source}：{exc}")
        return "；".join(problems)

    @staticmethod
    def _write_manifest(
        path: Path, manifest: dict[str, Any], failure_message: str
    ) -> None:
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if json.loads(path.read_text(encoding="utf-8")) != manifest:
            raise EngineUpdateError(failure_message)

    @staticmethod
    def _write_failure_evidence(
        directory: Path, filename: str, payload: dict[str, Any]
    ) -> None:
        """Keep the failure next to the history point; it never masks the failure."""

        try:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / filename).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def _apply_sibling_update(
        self,
        analysis: _PackageAnalysis,
        *,
        context: OperationContext | None,
    ) -> EngineUpdateResult:
        """Replace the program entries of a cx_Freeze install; Volume never moves."""

        preview = analysis.preview
        self._require_sibling_install("更新")
        ownership = self._load_sibling_ownership()
        self._owned_collisions(preview.program_entries, ownership, context=context)
        self.backup.validate_live_data()
        critical_before = self._critical_hashes()
        sidecar_before = self._sidecar_hashes()
        old_main_sha256 = sha256_file(self.paths.engine_exe)
        backup_path = self.backup.create_full_snapshot(
            category="BeforeEngineUpdate",
            metadata={
                "archive": str(preview.archive),
                "archive_sha256": preview.archive_sha256,
                "old_main_sha256": old_main_sha256,
                "engine_layout": preview.layout.value,
            },
            keep_latest=2,
        )
        if context is not None:
            context.raise_if_cancelled()

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
        staging = self.paths.updates / "EngineStaging" / f"{stamp}-{uuid.uuid4().hex}"
        rollback = self.paths.updates / "EngineRollback" / stamp
        journal: list[tuple[Path, Path]] = []
        installed_entries = preview.program_entries
        stored_entries: tuple[str, ...] = ()
        preserve_staging = False
        try:
            staging.mkdir(parents=True)
            rollback.mkdir(parents=True)
            self._extract(analysis, staging)
            staged_package = staging.joinpath(*analysis.root_parts)
            new_exe = staged_package / preview.exe_name
            if not new_exe.is_file():
                raise EngineUpdateError("解压后的更新包结构无效。")
            for name in installed_entries:
                if not (staged_package / name).exists():
                    raise EngineUpdateError(f"解压后的更新包缺少程序项：{name}")
            staged_fingerprints = {
                name: self._program_fingerprint(staged_package / name, context=context)
                for name in installed_entries
            }
            if self._load_sibling_ownership() != ownership:
                raise EngineUpdateError("程序归属清单在更新期间发生变化，拒绝替换。")
            set_aside = self._owned_collisions(installed_entries, ownership, context=context)
            new_main_sha256 = sha256_file(new_exe)

            if context is not None:
                context.enter_critical_phase()

            stored: list[str] = []
            declared_ownership = {
                name.casefold(): fingerprint
                for name, fingerprint in ownership["entries"].items()
            }
            for existing in set_aside:
                self._record_move(journal, existing, rollback / existing.name)
                if self._program_fingerprint(rollback / existing.name, context=context) != declared_ownership[existing.name.casefold()]:
                    raise EngineUpdateError(f"程序项在移动期间发生变化，已停止更新：{existing.name}")
                stored.append(existing.name)
            for name in installed_entries:
                if self._find_entry(self.paths.engine_root, name) is not None:
                    raise EngineUpdateError(f"引擎目录仍存在同名程序项：{name}")
            for name in installed_entries:
                self._record_move(
                    journal, staged_package / name, self.paths.engine_root / name
                )
                if self._program_fingerprint(self.paths.engine_root / name, context=context) != staged_fingerprints[name]:
                    raise EngineUpdateError(f"新程序项在移动期间发生变化，已停止更新：{name}")
            stored_entries = tuple(stored)

            self._verify_after_update(
                critical_before,
                new_main_sha256,
                sidecar_before=sidecar_before,
                exe_name=preview.exe_name,
            )
            manifest = {
                "schema": self.SIBLING_MANIFEST_SCHEMA,
                "layout": preview.layout.value,
                "exe_name": preview.exe_name,
                "installed_at": datetime.now().isoformat(timespec="seconds"),
                "archive": str(preview.archive),
                "archive_sha256": preview.archive_sha256,
                "backup_path": str(backup_path),
                "engine_exe": str(self.paths.engine_exe),
                "old_main_sha256": old_main_sha256,
                "new_main_sha256": new_main_sha256,
                "critical_files": critical_before,
                "installed_entries": list(installed_entries),
                "stored_entries": list(stored_entries),
                "stored_fingerprints": {
                    existing.name: declared_ownership[existing.name.casefold()]
                    for existing in set_aside
                },
                "preview": {
                    key: str(value) if isinstance(value, Path) else value
                    for key, value in asdict(preview).items()
                    if key not in self._PREVIEW_AUDIT_EXTRAS
                },
            }
            self._write_manifest(
                rollback / "update-manifest.json", manifest, "更新清单复读校验失败。"
            )
            next_ownership = self._next_sibling_ownership(
                ownership, stored_entries, staged_fingerprints
            )
            write_json_atomic(self.sibling_ownership_path, next_ownership)
            return EngineUpdateResult(
                archive=preview.archive,
                backup_path=backup_path,
                rollback_path=rollback,
                archive_sha256=preview.archive_sha256,
                old_main_sha256=old_main_sha256,
                new_main_sha256=new_main_sha256,
                preserved_files=self.CRITICAL_NAMES,
                layout=preview.layout,
                exe_name=preview.exe_name,
                replaced_entries=installed_entries,
            )
        except TaskCancelled:
            self._undo_moves(journal)
            preserve_staging = bool(journal)
            raise
        except Exception as exc:
            preserve_staging = bool(journal)
            rollback_error = self._undo_moves(journal)
            self._write_failure_evidence(
                rollback,
                "update-failed.json",
                {
                    "schema": self.SIBLING_MANIFEST_SCHEMA,
                    "layout": EngineLayout.SIBLING_VOLUME.value,
                    "exe_name": preview.exe_name,
                    "failed_at": datetime.now().isoformat(timespec="seconds"),
                    "archive": str(preview.archive),
                    "archive_sha256": preview.archive_sha256,
                    "backup_path": str(backup_path),
                    "staging_path": str(staging) if preserve_staging else None,
                    "error": str(exc),
                    "restore_error": rollback_error,
                    "installed_entries": list(installed_entries),
                    "stored_entries": list(stored_entries),
                    "moves": [
                        [str(source), str(target)] for source, target in journal
                    ],
                },
            )
            if rollback_error:
                raise EngineUpdateError(
                    "下载引擎更新失败，自动回退也未完整完成。"
                    f"正式数据备份位于：{backup_path}；回退目录：{rollback}；"
                    f"暂存现场：{staging}；"
                    f"原始错误：{exc}；回退错误：{rollback_error}"
                ) from exc
            if isinstance(exc, EngineUpdateError):
                if preserve_staging:
                    raise EngineUpdateError(f"{exc}；暂存现场保留于：{staging}") from exc
                raise
            staging_note = f"；暂存现场保留于：{staging}" if preserve_staging else ""
            raise EngineUpdateError(
                f"下载引擎更新失败，旧引擎已自动恢复：{exc}{staging_note}"
            ) from exc
        finally:
            if staging.exists() and not preserve_staging:
                shutil.rmtree(staging, ignore_errors=True)

    def _point_owns_program(self, point_dir: Path, manifest_name: str) -> bool:
        """A consumed point keeps its manifest but no longer owns an engine."""

        if (point_dir / "main.exe").exists() or (point_dir / "_internal").exists():
            return True
        if (point_dir / SIBLING_ENGINE_EXE_NAME).exists():
            return True
        # No program marker left: only a cx_Freeze point that still holds
        # entries counts, so a manifest-only directory stays hidden.
        if (
            self._read_manifest_layout(point_dir / manifest_name)
            is not EngineLayout.SIBLING_VOLUME
        ):
            return False
        return bool(self._point_entries(point_dir))

    def _point_layout(self, point_dir: Path, manifest_name: str) -> EngineLayout | None:
        """Structural probe; the manifest is consulted only when no marker is left."""

        if (point_dir / "main.exe").exists() or (point_dir / "_internal").is_dir():
            return EngineLayout.LEGACY_INTERNAL
        if (point_dir / SIBLING_ENGINE_EXE_NAME).exists():
            return EngineLayout.SIBLING_VOLUME
        return self._read_manifest_layout(point_dir / manifest_name)

    @staticmethod
    def _read_manifest_layout(manifest_path: Path) -> EngineLayout | None:
        try:
            parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
            return None
        if not isinstance(parsed, dict):
            return None
        value = parsed.get("layout")
        for layout in EngineLayout:
            if layout.value == value:
                return layout
        return None

    def _point_entries(self, point_dir: Path) -> list[str]:
        """Entry names that belong to a history point, without manifests/evidence."""

        return [
            entry.name
            for entry in point_dir.iterdir()
            if entry.name.casefold() not in self._RESERVED_POINT_NAMES
        ]

    @classmethod
    def _entry_list(cls, value: object) -> tuple[str, ...] | None:
        """Validate a manifest's program-entry list; None when absent or malformed."""

        if not isinstance(value, list):
            return None
        names: list[str] = []
        for item in value:
            if (
                not isinstance(item, str)
                or not item
                or item in {".", ".."}
                or any(character in item for character in "/\\:")
                or not cls._safe_windows_component(item)
            ):
                return None
            names.append(item)
        return tuple(names)

    def _inspect_sibling_point(
        self,
        point_dir: Path,
        *,
        origin: RollbackOrigin,
        manifest_name: str,
        context: OperationContext | None,
        note: str = "",
    ) -> EngineRollbackPoint:
        self._raise_if_cancelled(context)
        manifest_path = point_dir / manifest_name
        manifest: dict[str, Any] | None = None
        manifest_present = False
        manifest_unreadable = False
        try:
            manifest_path.lstat()
        except FileNotFoundError:
            pass
        except OSError:
            manifest_present = True
            manifest_unreadable = True
        else:
            manifest_present = True
            try:
                parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
                manifest_unreadable = True
            else:
                if isinstance(parsed, dict):
                    manifest = parsed
                else:
                    manifest_unreadable = True

        installed_at = self._parse_datetime(
            manifest.get("installed_at") if manifest is not None else None
        )
        archive_name = None
        archive_sha256 = None
        expected_sha256 = None
        declared_stored: tuple[str, ...] | None = None
        declared_installed: tuple[str, ...] | None = None
        declared_fingerprints: object = None
        if manifest is not None:
            archive = manifest.get("archive")
            if archive:
                archive_name = Path(str(archive)).name
            raw_archive_sha = manifest.get("archive_sha256")
            if raw_archive_sha:
                archive_sha256 = str(raw_archive_sha)
            expected_key = (
                "old_main_sha256"
                if origin is RollbackOrigin.ROLLBACK
                else "replaced_main_sha256"
            )
            expected_sha256 = self._normalize_sha256(manifest.get(expected_key))
            declared_stored = self._entry_list(manifest.get("stored_entries"))
            declared_installed = self._entry_list(manifest.get("installed_entries"))
            declared_fingerprints = manifest.get("stored_fingerprints")
            if (
                expected_sha256 is None
                or declared_stored is None
                or declared_installed is None
                or manifest.get("schema") != self.SIBLING_MANIFEST_SCHEMA
                or not isinstance(declared_fingerprints, dict)
            ):
                manifest_unreadable = True
            elif (
                len({name.casefold() for name in declared_stored}) != len(declared_stored)
                or len({name.casefold() for name in declared_installed}) != len(declared_installed)
                or any(self._is_protected_entry(name) or name.casefold() in self._RESERVED_POINT_NAMES for name in (*declared_stored, *declared_installed))
                or set(declared_fingerprints) != set(declared_stored)
                or SIBLING_ENGINE_EXE_NAME.casefold() not in {name.casefold() for name in declared_stored}
            ):
                manifest_unreadable = True

        main_bytes: int | None = None
        observed_main_sha256: str | None = None
        internal_file_count: int | None = None
        stored_entries: tuple[str, ...] = ()
        missing: list[str] = []
        integrity = (
            RollbackIntegrity.UNREADABLE
            if manifest_unreadable
            else RollbackIntegrity.NO_MANIFEST
        )
        exe = point_dir / SIBLING_ENGINE_EXE_NAME
        try:
            try:
                exe_is_file = stat.S_ISREG(self._ordinary_stat(exe).st_mode)
            except FileNotFoundError:
                exe_is_file = False
            if exe_is_file:
                self._raise_if_cancelled(context)
                observed_main_sha256 = self._sha256_file_with_context(
                    exe,
                    context=context,
                )
                main_bytes = exe.stat().st_size
            present = self._point_entries(point_dir)
            if manifest_unreadable:
                integrity = RollbackIntegrity.UNREADABLE
            elif not exe_is_file:
                integrity = RollbackIntegrity.MISSING_MAIN
            elif any(name.casefold() == "volume" for name in present):
                integrity = RollbackIntegrity.CONTAINS_VOLUME
            elif manifest is None:
                # A warning cannot establish program ownership for this layout.
                integrity = RollbackIntegrity.UNREADABLE
            else:
                stored_entries = declared_stored
                missing = [
                    name
                    for name in declared_stored
                    if self._find_entry(point_dir, name) is None
                ]
                unexpected = {name.casefold() for name in present} != {
                    name.casefold() for name in declared_stored
                }
                if missing or unexpected or observed_main_sha256 != expected_sha256:
                    integrity = RollbackIntegrity.HASH_MISMATCH
                else:
                    integrity = RollbackIntegrity.OK
                    for name in declared_stored:
                        entry = self._find_entry(point_dir, name)
                        if entry is None or self._program_fingerprint(entry, context=context) != declared_fingerprints[name]:
                            integrity = RollbackIntegrity.HASH_MISMATCH
                            break
            if stored_entries and integrity not in (
                RollbackIntegrity.HASH_MISMATCH,
                RollbackIntegrity.CONTAINS_VOLUME,
            ):
                internal_file_count = self._count_program_files(
                    point_dir, stored_entries, context=context
                )
        except TaskCancelled:
            raise
        except (OSError, ValueError, EngineUpdateError):
            integrity = RollbackIntegrity.UNREADABLE

        reject_reason = _ROLLBACK_REASONS[integrity]
        if integrity is RollbackIntegrity.MISSING_MAIN:
            reject_reason = f"回退点缺少 {SIBLING_ENGINE_EXE_NAME}。"
        elif integrity is RollbackIntegrity.HASH_MISMATCH and missing:
            reject_reason = "回退点程序清单与目录内容不一致：" + "、".join(missing) + "。"
        elif integrity is RollbackIntegrity.UNREADABLE:
            reject_reason = "回退点缺少可核验的程序归属信息或程序文件无法读取。"

        return EngineRollbackPoint(
            directory=point_dir,
            origin=origin,
            stamp=point_dir.name,
            installed_at=installed_at,
            archive_name=archive_name,
            archive_sha256=archive_sha256,
            main_exe_sha256=expected_sha256,
            main_exe_bytes=main_bytes,
            internal_file_count=internal_file_count,
            has_manifest=manifest_present,
            integrity=integrity,
            reject_reason=reject_reason,
            observed_main_sha256=observed_main_sha256,
            note=note,
            layout=EngineLayout.SIBLING_VOLUME,
            exe_name=SIBLING_ENGINE_EXE_NAME,
            stored_entries=stored_entries,
            installed_entries=declared_installed or (),
            stored_fingerprints=declared_fingerprints if isinstance(declared_fingerprints, dict) else None,
        )

    def _sibling_replace_entries(
        self,
        point: EngineRollbackPoint,
        *,
        context: OperationContext | None,
    ) -> tuple[str, ...]:
        """Current entries a rollback sets aside.

        That is what the point installed when it was created, plus any current
        entry whose name collides with one the point is about to restore.
        """

        found: list[str] = []
        for name in (*point.installed_entries, *point.stored_entries):
            self._raise_if_cancelled(context)
            existing = self._find_entry(self.paths.engine_root, name)
            if existing is None or self._is_protected_entry(existing.name):
                continue
            if existing.name not in found:
                found.append(existing.name)
        return tuple(found)

    def _count_program_files(
        self,
        root: Path,
        names: tuple[str, ...],
        *,
        context: OperationContext | None,
    ) -> int:
        total = 0
        for name in names:
            entry = self._find_entry(root, name)
            if entry is None:
                continue
            if entry.is_dir():
                total += self._count_files(entry, context=context)
            else:
                total += 1
        return total

    def _preview_sibling_rollback(
        self,
        point: EngineRollbackPoint,
        *,
        context: OperationContext | None,
    ) -> EngineRollbackPreview:
        self._raise_if_cancelled(context)
        self._require_sibling_install("回退")
        current_sha256 = self._sha256_file_with_context(
            self.paths.engine_exe,
            context=context,
        )
        replace_entries = self._sibling_replace_entries(point, context=context)
        if point.integrity is RollbackIntegrity.OK:
            ownership = self._load_sibling_ownership()
            self._owned_collisions(replace_entries, ownership, context=context)
        critical_files = self._critical_hashes()
        self._raise_if_cancelled(context)
        return EngineRollbackPreview(
            point=point,
            current_main_sha256=current_sha256,
            current_internal_file_count=self._count_program_files(
                self.paths.engine_root, replace_entries, context=context
            ),
            volume_path=self.paths.volume,
            critical_files=critical_files,
            is_same_as_current=(
                point.main_exe_sha256 is not None
                and point.main_exe_sha256 == current_sha256
            ),
            layout=EngineLayout.SIBLING_VOLUME,
            exe_name=point.exe_name,
            replace_entries=replace_entries,
            restore_entries=point.stored_entries,
        )

    def _apply_sibling_rollback(
        self,
        preview: EngineRollbackPreview,
        *,
        decision: RollbackApplyDecision,
        context: OperationContext | None,
    ) -> EngineRollbackResult:
        """Swap program entries back; the sibling Volume is never opened for moving."""

        self._raise_if_cancelled(context)
        point = preview.point
        self._require_sibling_install("回退")
        ownership = self._load_sibling_ownership()
        current_entries = self._sibling_replace_entries(point, context=context)
        self._owned_collisions(current_entries, ownership, context=context)
        # Reinspect the source after preview; an altered history point is not
        # an ownership record and must never be moved into the live install.
        _, _, manifest_name = self._rollback_location(point.directory)
        current_point = self._inspect_rollback_point(
            point.directory, origin=point.origin, manifest_name=manifest_name,
            context=context, note=point.note,
        )
        if current_point.integrity is not RollbackIntegrity.OK or current_point != point:
            raise EngineUpdateError("回退点程序归属信息已变化或无法核验，拒绝回退。")
        point_exe = point.directory / point.exe_name
        observed_main_sha256 = self._sha256_file_with_context(
            point_exe,
            context=context,
        )
        observed_main_bytes = point_exe.stat().st_size
        critical_before = self._critical_hashes()
        sidecar_before = self._sidecar_hashes()
        replaced_main_sha256 = sha256_file(self.paths.engine_exe)
        backup_path = self.backup.create_full_snapshot(
            category="BeforeEngineRollback",
            metadata={
                "rollback_point": str(point.directory),
                "target_main_sha256": observed_main_sha256,
                "replaced_main_sha256": replaced_main_sha256,
                "engine_layout": EngineLayout.SIBLING_VOLUME.value,
            },
            keep_latest=2,
        )
        self._raise_if_cancelled(context)
        if self._process_guard is not None:
            self._process_guard()

        superseded = self._next_history_directory("EngineSuperseded")
        source_main_recovery = superseded / ".rollback-source-main"
        journal: list[tuple[Path, Path]] = []
        replaced_entries: tuple[str, ...] = ()
        restored_entries: tuple[str, ...] = ()
        if context is not None:
            context.enter_critical_phase()
        try:
            superseded.mkdir(parents=True)
            shutil.copy2(point_exe, source_main_recovery)
            if self._load_sibling_ownership() != ownership:
                raise EngineUpdateError("程序归属清单在回退期间发生变化，拒绝替换。")
            self._owned_collisions(current_entries, ownership, context=context)
            set_aside: list[str] = []
            declared_ownership = {
                name.casefold(): fingerprint
                for name, fingerprint in ownership["entries"].items()
            }
            for name in current_entries:
                if self._is_protected_entry(name):
                    continue
                self._record_move(
                    journal, self.paths.engine_root / name, superseded / name
                )
                if self._program_fingerprint(superseded / name, context=context) != declared_ownership[name.casefold()]:
                    raise EngineUpdateError(f"程序项在移动期间发生变化，已停止回退：{name}")
                set_aside.append(name)
            restored: list[str] = []
            source_fingerprints = {
                name.casefold(): fingerprint
                for name, fingerprint in point.stored_fingerprints.items()
            }
            for name in point.stored_entries:
                source = self._find_entry(point.directory, name)
                if source is None:
                    raise EngineUpdateError(f"回退点缺少程序项：{name}")
                if self._is_protected_entry(source.name) or source.name in restored:
                    continue
                target = self.paths.engine_root / source.name
                if target.exists():
                    raise EngineUpdateError(f"引擎目录已存在同名程序项，拒绝覆盖：{target}")
                self._record_move(journal, source, target)
                if self._program_fingerprint(target, context=context) != source_fingerprints[source.name.casefold()]:
                    raise EngineUpdateError(f"回退点程序在移动期间发生变化，已停止回退：{source.name}")
                restored.append(source.name)
            replaced_entries = tuple(set_aside)
            restored_entries = tuple(restored)
            self._verify_after_rollback(
                critical_before,
                observed_main_sha256,
                sidecar_before=sidecar_before,
                exe_name=point.exe_name,
            )
            manifest = {
                "schema": self.SIBLING_MANIFEST_SCHEMA,
                "layout": EngineLayout.SIBLING_VOLUME.value,
                "exe_name": point.exe_name,
                "replaced_at": datetime.now().isoformat(timespec="seconds"),
                "installed_at": datetime.now().isoformat(timespec="seconds"),
                "source_origin": point.origin.value,
                "source_directory": str(point.directory),
                "source_had_manifest": point.has_manifest,
                "manifest_verified": decision.gate is RollbackApplyGate.ALLOWED,
                "observed_main_sha256": observed_main_sha256,
                "observed_main_bytes": observed_main_bytes,
                "restored_main_sha256": observed_main_sha256,
                "replaced_main_sha256": replaced_main_sha256,
                "backup_path": str(backup_path),
                "critical_files": critical_before,
                # stored_entries now sit in this superseded point;
                # installed_entries are the ones this rollback put back.
                "stored_entries": list(replaced_entries),
                "installed_entries": list(restored_entries),
                "stored_fingerprints": {
                    name: declared_ownership[name.casefold()]
                    for name in replaced_entries
                },
            }
            self._write_manifest(
                superseded / "rollback-manifest.json",
                manifest,
                "回退结果清单复读校验失败。",
            )
            source_main_recovery.unlink()
            next_ownership = self._next_sibling_ownership(
                ownership, replaced_entries,
                {name: source_fingerprints[name.casefold()] for name in restored_entries},
            )
            write_json_atomic(self.sibling_ownership_path, next_ownership)
        except Exception as exc:
            restore_error = self._restore_failed_sibling_rollback(
                journal, source_main_recovery, point_exe, sidecar_before=sidecar_before
            )
            self._write_failure_evidence(
                superseded,
                "rollback-failed.json",
                {
                    "schema": self.SIBLING_MANIFEST_SCHEMA,
                    "layout": EngineLayout.SIBLING_VOLUME.value,
                    "exe_name": point.exe_name,
                    "failed_at": datetime.now().isoformat(timespec="seconds"),
                    "source_directory": str(point.directory),
                    "backup_path": str(backup_path),
                    "error": str(exc),
                    "restore_error": restore_error,
                    "replaced_entries": list(replaced_entries),
                    "restored_entries": list(restored_entries),
                    "moves": [
                        [str(source), str(target)] for source, target in journal
                    ],
                },
            )
            if restore_error:
                raise EngineUpdateError(
                    "下载引擎回退失败，自动恢复也未完整完成。"
                    f"正式数据备份位于：{backup_path}；被换下引擎目录：{superseded}；"
                    f"原始错误：{exc}；恢复错误：{restore_error}"
                ) from exc
            if isinstance(exc, EngineUpdateError):
                raise
            raise EngineUpdateError(
                f"下载引擎回退失败，原引擎已自动恢复：{exc}"
            ) from exc

        return EngineRollbackResult(
            point=point,
            backup_path=backup_path,
            superseded_path=superseded,
            restored_main_sha256=observed_main_sha256,
            replaced_main_sha256=replaced_main_sha256,
            preserved_files=self.CRITICAL_NAMES + self.ENGINE_SIDECAR_NAMES,
            source_had_manifest=point.has_manifest,
            observed_main_sha256=observed_main_sha256,
            observed_main_bytes=observed_main_bytes,
            source_directory=point.directory,
            manifest_verified=decision.gate is RollbackApplyGate.ALLOWED,
            layout=EngineLayout.SIBLING_VOLUME,
            exe_name=point.exe_name,
            replaced_entries=replaced_entries,
            restored_entries=restored_entries,
        )

    def _restore_failed_sibling_rollback(
        self,
        journal: list[tuple[Path, Path]],
        source_main_recovery: Path,
        point_exe: Path,
        *,
        sidecar_before: dict[str, str] | None = None,
    ) -> str:
        problems = [self._undo_moves(journal)]
        try:
            if source_main_recovery.is_file():
                if point_exe.exists():
                    source_main_recovery.unlink()
                else:
                    shutil.move(str(source_main_recovery), str(point_exe))
            self.backup.validate_live_data()
            if sidecar_before is not None:
                self._verify_sidecars(sidecar_before)
        except Exception as exc:  # pragma: no cover - catastrophic fallback reporting
            problems.append(str(exc))
        return "；".join(problem for problem in problems if problem)

    def _analyse(
        self,
        archive: Path,
        *,
        context: OperationContext | None = None,
    ) -> _PackageAnalysis:
        self._raise_if_cancelled(context)
        archive = archive.expanduser().resolve()
        self._raise_if_cancelled(context)
        if not archive.is_file():
            raise EngineUpdateError(f"更新包不存在：{archive}")
        if archive.suffix.lower() != ".zip":
            raise EngineUpdateError("下载引擎更新包必须是 ZIP 文件。")
        self._raise_if_cancelled(context)
        try:
            self._raise_if_cancelled(context)
            with zipfile.ZipFile(archive) as handle:
                self._raise_if_cancelled(context)
                infos = handle.infolist()
                self._raise_if_cancelled(context)
                bad = self._first_bad_zip_member(
                    handle,
                    infos,
                    context=context,
                )
        except TaskCancelled:
            raise
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            raise EngineUpdateError(f"无法读取有效 ZIP 更新包：{exc}") from exc
        self._raise_if_cancelled(context)
        if bad:
            raise EngineUpdateError(f"ZIP CRC 校验失败：{bad}")
        if len(infos) > self.MAX_FILES:
            raise EngineUpdateError("更新包文件数量超过安全限制。")
        self._raise_if_cancelled(context)

        members: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen: set[str] = set()
        total = 0
        for info in infos:
            self._raise_if_cancelled(context)
            path = self._safe_member_path(info)
            self._raise_if_cancelled(context)
            key = path.as_posix().casefold()
            if key in seen:
                raise EngineUpdateError(f"更新包包含重复路径：{path}")
            seen.add(key)
            total += info.file_size
            if total > self.MAX_UNCOMPRESSED_BYTES:
                raise EngineUpdateError("更新包解压大小超过安全限制。")
            members.append((info, path))
            self._raise_if_cancelled(context)

        self._raise_if_cancelled(context)
        file_paths = [path for info, path in members if not info.is_dir()]
        legacy_roots: set[tuple[str, ...]] = set()
        sibling_roots: set[tuple[str, ...]] = set()

        def holds_internal_files(root: tuple[str, ...]) -> bool:
            internal_prefix = tuple(part.casefold() for part in (*root, "_internal"))
            for candidate in file_paths:
                self._raise_if_cancelled(context)
                if (
                    tuple(
                        part.casefold()
                        for part in candidate.parts[: len(internal_prefix)]
                    )
                    == internal_prefix
                    and len(candidate.parts) > len(root) + 1
                ):
                    return True
            return False

        # PyInstaller package: main.exe with files under a sibling _internal.
        for path in file_paths:
            self._raise_if_cancelled(context)
            if path.name.casefold() != LEGACY_ENGINE_EXE_NAME.casefold():
                continue
            root = path.parts[:-1]
            if holds_internal_files(root):
                legacy_roots.add(root)
        # cx_Freeze package (upstream 5.8): DouK-Downloader.exe whose folder
        # holds no _internal; everything beside it is program files.
        for path in file_paths:
            self._raise_if_cancelled(context)
            if path.name.casefold() != SIBLING_ENGINE_EXE_NAME.casefold():
                continue
            root = path.parts[:-1]
            if not holds_internal_files(root):
                sibling_roots.add(root)
        self._raise_if_cancelled(context)
        if legacy_roots and not sibling_roots:
            if len(legacy_roots) != 1:
                raise EngineUpdateError(
                    "更新包必须且只能包含一套 main.exe 与对应的 _internal。"
                )
            root_parts = legacy_roots.pop()
            layout = EngineLayout.LEGACY_INTERNAL
        elif sibling_roots and not legacy_roots:
            if len(sibling_roots) != 1:
                raise EngineUpdateError(
                    "更新包必须且只能包含一套 DouK-Downloader.exe 及其同级程序文件。"
                )
            root_parts = sibling_roots.pop()
            layout = EngineLayout.SIBLING_VOLUME
        elif not sibling_roots:
            raise EngineUpdateError(
                "更新包必须且只能包含一套 main.exe 与对应的 _internal。"
            )
        else:
            raise EngineUpdateError(
                "更新包必须且只能包含一套下载引擎：main.exe 与对应的 _internal，"
                "或 DouK-Downloader.exe 及其同级程序文件。"
            )
        exe_name = (
            SIBLING_ENGINE_EXE_NAME
            if layout is EngineLayout.SIBLING_VOLUME
            else LEGACY_ENGINE_EXE_NAME
        )
        main_path = PurePosixPath(*root_parts, exe_name)
        main_key = main_path.as_posix().casefold()
        main_info = None
        for info, path in members:
            self._raise_if_cancelled(context)
            if path.as_posix().casefold() == main_key:
                main_info = info
                break
        if main_info is None or main_info.file_size <= 0:
            raise EngineUpdateError(f"更新包中的 {exe_name} 无效。")
        volume_parts = (
            (*root_parts, "Volume")
            if layout is EngineLayout.SIBLING_VOLUME
            else (*root_parts, "_internal", "Volume")
        )
        volume_prefix = tuple(part.casefold() for part in volume_parts)
        contains_volume = False
        for _, path in members:
            self._raise_if_cancelled(context)
            if (
                tuple(part.casefold() for part in path.parts[: len(volume_prefix)])
                == volume_prefix
            ):
                contains_volume = True
                break
        program_entries: tuple[str, ...] = (LEGACY_ENGINE_EXE_NAME, "_internal")
        if layout is EngineLayout.SIBLING_VOLUME:
            top = len(root_parts)
            names = {
                path.parts[top]
                for info, path in members
                if not info.is_dir() and len(path.parts) > top
            }
            # A packaged Volume is discarded at install time, never installed.
            names = {name for name in names if name.casefold() != "volume"}
            if len({name.casefold() for name in names}) != len(names):
                raise EngineUpdateError("更新包包含大小写冲突的同级程序项。")
            program_entries = tuple(sorted(names, key=str.casefold))
        prefix = PurePosixPath(*root_parts).as_posix() if root_parts else "."
        self._raise_if_cancelled(context)
        preview = EnginePackagePreview(
            archive=archive,
            archive_sha256=self._sha256_file_with_context(
                archive,
                context=context,
            ),
            package_prefix=prefix,
            file_count=sum(not info.is_dir() for info, _ in members),
            uncompressed_bytes=total,
            main_exe_bytes=main_info.file_size,
            contains_packaged_volume=contains_volume,
            layout=layout,
            exe_name=exe_name,
            program_entries=program_entries,
        )
        self._raise_if_cancelled(context)
        return _PackageAnalysis(preview, tuple(members), root_parts, layout)

    @staticmethod
    def _raise_if_cancelled(context: OperationContext | None) -> None:
        if context is not None:
            context.raise_if_cancelled()

    @classmethod
    def _first_bad_zip_member(
        cls,
        handle: zipfile.ZipFile,
        infos: list[zipfile.ZipInfo],
        *,
        context: OperationContext | None,
    ) -> str | None:
        chunk_size = 2**20
        for info in infos:
            cls._raise_if_cancelled(context)
            try:
                with handle.open(info.filename, "r") as source:
                    while True:
                        cls._raise_if_cancelled(context)
                        chunk = source.read(chunk_size)
                        cls._raise_if_cancelled(context)
                        if not chunk:
                            break
            except zipfile.BadZipFile:
                return info.filename
        return None

    @classmethod
    def _sha256_file_with_context(
        cls,
        path: Path,
        *,
        context: OperationContext | None,
    ) -> str:
        cls._raise_if_cancelled(context)
        with path.open("rb") as handle:
            return cls._sha256_stream_with_context(handle, context=context)

    @classmethod
    def _sha256_stream_with_context(
        cls,
        handle: BinaryIO,
        *,
        context: OperationContext | None = None,
    ) -> str:
        digest = hashlib.sha256()
        while True:
            cls._raise_if_cancelled(context)
            chunk = handle.read(1024 * 1024)
            cls._raise_if_cancelled(context)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _safe_windows_component(part: str) -> bool:
        return bool(part) and not (
            part.endswith((" ", "."))
            or any(ord(character) < 32 or character in '<>"|?*' for character in part)
            or PureWindowsPath(part).is_reserved()
        )

    @staticmethod
    def _safe_member_path(info: zipfile.ZipInfo) -> PurePosixPath:
        raw = info.filename.replace("\\", "/")
        path = PurePosixPath(raw)
        if path.is_absolute() or not path.parts:
            raise EngineUpdateError(f"更新包包含非法路径：{info.filename}")
        if any(
            part in {"", ".", ".."} or ":" in part
            or not EngineUpdateService._safe_windows_component(part)
            for part in path.parts
        ):
            raise EngineUpdateError(f"更新包包含非法路径：{info.filename}")
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise EngineUpdateError(f"更新包不允许符号链接：{info.filename}")
        return path

    @staticmethod
    def _extract(analysis: _PackageAnalysis, destination: Path) -> None:
        with analysis.preview.archive.open("rb") as source_file, zipfile.ZipFile(source_file) as handle:
            for info, relative in analysis.members:
                target = destination.joinpath(*relative.parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with handle.open(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
            source_file.seek(0)
            if hashlib.file_digest(source_file, "sha256").hexdigest() != analysis.preview.archive_sha256:
                raise EngineUpdateError("更新包在解压期间发生变化，请重新预检。")

    @staticmethod
    def _move_live_volume(source: Path, destination: Path) -> None:
        if not source.is_dir():
            raise EngineUpdateError(f"旧引擎中缺少正式 Volume：{source}")
        if destination.exists():
            raise EngineUpdateError(f"新引擎目标已存在 Volume：{destination}")
        shutil.move(str(source), str(destination))

    def _rollback_location(
        self,
        point_dir: Path,
    ) -> tuple[Path, RollbackOrigin, str]:
        point_path = Path(point_dir).expanduser().resolve()
        for directory_name, origin, manifest_name in self._ROLLBACK_ROOTS:
            root = (self.paths.updates / directory_name).resolve()
            if point_path.parent == root:
                return point_path, origin, manifest_name
        raise EngineUpdateError("回退点不在受管的引擎历史目录中。")

    def _inspect_rollback_point(
        self,
        point_dir: Path,
        *,
        origin: RollbackOrigin,
        manifest_name: str,
        context: OperationContext | None,
        note: str = "",
    ) -> EngineRollbackPoint:
        self._raise_if_cancelled(context)
        if self._point_layout(point_dir, manifest_name) is EngineLayout.SIBLING_VOLUME:
            return self._inspect_sibling_point(
                point_dir,
                origin=origin,
                manifest_name=manifest_name,
                context=context,
                note=note,
            )
        manifest_path = point_dir / manifest_name
        manifest_present = False
        manifest: dict[str, Any] | None = None
        manifest_unreadable = False
        try:
            manifest_path.lstat()
        except FileNotFoundError:
            pass
        except OSError:
            manifest_present = True
            manifest_unreadable = True
        else:
            manifest_present = True
            try:
                parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
                manifest_unreadable = True
            else:
                if isinstance(parsed, dict):
                    manifest = parsed
                else:
                    manifest_unreadable = True

        installed_at = self._parse_datetime(
            manifest.get("installed_at") if manifest is not None else None
        )
        archive_name = None
        archive_sha256 = None
        expected_sha256 = None
        if manifest is not None:
            archive = manifest.get("archive")
            if archive:
                archive_name = Path(str(archive)).name
            raw_archive_sha = manifest.get("archive_sha256")
            if raw_archive_sha:
                archive_sha256 = str(raw_archive_sha)
            expected_key = (
                "old_main_sha256"
                if origin is RollbackOrigin.ROLLBACK
                else "replaced_main_sha256"
            )
            raw_expected = manifest.get(expected_key)
            expected_sha256 = self._normalize_sha256(raw_expected)
            if expected_sha256 is None:
                manifest_unreadable = True

        integrity = (
            RollbackIntegrity.UNREADABLE
            if manifest_unreadable
            else RollbackIntegrity.NO_MANIFEST
        )
        main_bytes: int | None = None
        observed_main_sha256: str | None = None
        internal_file_count: int | None = None
        try:
            main = point_dir / "main.exe"
            internal = point_dir / "_internal"
            main_is_file = main.is_file()
            internal_is_dir = internal.is_dir()
            if main_is_file:
                self._raise_if_cancelled(context)
                observed_main_sha256 = self._sha256_file_with_context(
                    main,
                    context=context,
                )
                main_bytes = main.stat().st_size
            if manifest_unreadable:
                integrity = RollbackIntegrity.UNREADABLE
            elif not main_is_file:
                integrity = RollbackIntegrity.MISSING_MAIN
            elif not internal_is_dir:
                integrity = RollbackIntegrity.MISSING_INTERNAL
            elif (internal / "Volume").exists():
                integrity = RollbackIntegrity.CONTAINS_VOLUME
            else:
                self._raise_if_cancelled(context)
                internal_file_count = self._count_files(internal, context=context)
                if manifest is not None:
                    integrity = (
                        RollbackIntegrity.OK
                        if observed_main_sha256 == expected_sha256
                        else RollbackIntegrity.HASH_MISMATCH
                    )
                else:
                    integrity = RollbackIntegrity.NO_MANIFEST
        except TaskCancelled:
            raise
        except (OSError, ValueError):
            integrity = RollbackIntegrity.UNREADABLE

        return EngineRollbackPoint(
            directory=point_dir,
            origin=origin,
            stamp=point_dir.name,
            installed_at=installed_at,
            archive_name=archive_name,
            archive_sha256=archive_sha256,
            main_exe_sha256=expected_sha256,
            main_exe_bytes=main_bytes,
            internal_file_count=internal_file_count,
            has_manifest=manifest_present,
            integrity=integrity,
            reject_reason=_ROLLBACK_REASONS[integrity],
            observed_main_sha256=observed_main_sha256,
            note=note,
        )

    @staticmethod
    def _rollback_note_key(origin: RollbackOrigin, stamp: str) -> str:
        return f"{origin.value}:{stamp}"

    def _read_rollback_notes(self) -> dict[str, str]:
        path = self.rollback_notes_path
        try:
            if not path.exists():
                return {}
            if not path.is_file():
                raise EngineUpdateError("回退点备注记录无法读取。")
            document = read_json(path)
        except (OSError, JsonFileError) as exc:
            raise EngineUpdateError("回退点备注记录无法读取。") from exc

        raw_notes = document.get("notes")
        if document.get("schema") != self.ROLLBACK_NOTES_SCHEMA or not isinstance(
            raw_notes, dict
        ):
            raise EngineUpdateError("回退点备注记录格式无效，拒绝覆盖。")
        notes: dict[str, str] = {}
        for key, value in raw_notes.items():
            if (
                not isinstance(key, str)
                or not isinstance(value, str)
                or len(value) > self.MAX_ROLLBACK_NOTE_CHARS
            ):
                raise EngineUpdateError("回退点备注记录格式无效，拒绝覆盖。")
            notes[key] = value
        return notes

    def _normalize_rollback_note(self, note: str) -> str:
        if not isinstance(note, str):
            raise EngineUpdateError("回退点备注必须是文本。")
        normalized = " ".join(note.split())
        if len(normalized) > self.MAX_ROLLBACK_NOTE_CHARS:
            raise EngineUpdateError(
                f"回退点备注不能超过 {self.MAX_ROLLBACK_NOTE_CHARS} 个字符。"
            )
        return normalized

    @staticmethod
    def _normalize_sha256(value: object) -> str | None:
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in value)
        ):
            return None
        return value.lower()

    @staticmethod
    def _parse_datetime(value: object) -> datetime | None:
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    @staticmethod
    def _count_files(path: Path, *, context: OperationContext | None) -> int:
        count = 0
        for candidate in path.rglob("*"):
            if context is not None:
                context.raise_if_cancelled()
            if candidate.is_file():
                count += 1
        return count

    def _sidecar_hashes(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for name in self.ENGINE_SIDECAR_NAMES:
            path = self.paths.engine_root / name
            if path.is_file():
                values[name] = sha256_file(path)
        return values

    def _verify_sidecars(self, expected: dict[str, str]) -> None:
        for name, digest in expected.items():
            path = self.paths.engine_root / name
            if not path.is_file() or sha256_file(path) != digest:
                raise EngineUpdateError(f"引擎 sidecar {name} 在操作前后发生变化。")

    def _next_history_directory(self, name: str) -> Path:
        root = self.paths.updates / name
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
        candidate = root / stamp
        if candidate.exists():
            candidate = root / f"{stamp}-{uuid.uuid4().hex}"
        return candidate

    def _critical_hashes(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for name in self.CRITICAL_NAMES:
            path = self.paths.volume / name
            if not path.is_file():
                raise EngineUpdateError(f"正式 Volume 缺少关键文件：{path}")
            values[name] = sha256_file(path)
        return values

    def _verify_after_update(
        self,
        critical_before: dict[str, str],
        new_main_sha256: str,
        *,
        sidecar_before: dict[str, str] | None = None,
        exe_name: str = LEGACY_ENGINE_EXE_NAME,
    ) -> None:
        if not self.paths.engine_exe.is_file():
            raise EngineUpdateError(f"更新后 {exe_name} 缺失。")
        if sha256_file(self.paths.engine_exe) != new_main_sha256:
            raise EngineUpdateError(f"更新后 {exe_name} 哈希校验失败。")
        critical_after = self._critical_hashes()
        if critical_after != critical_before:
            raise EngineUpdateError("更新前后正式 Volume 关键文件哈希不一致。")
        read_json(self.paths.master_settings)
        read_json(self.paths.active_settings)
        sqlite_quick_check(self.paths.database)
        if sidecar_before is not None:
            self._verify_sidecars(sidecar_before)

    def _restore_failed_update(
        self,
        old_exe: Path,
        old_internal: Path,
        *,
        sidecar_before: dict[str, str] | None = None,
    ) -> str:
        current_internal = self.paths.engine_root / "_internal"
        try:
            if old_internal.is_dir():
                old_volume = old_internal / "Volume"
                current_volume = current_internal / "Volume"
                if current_volume.is_dir() and not old_volume.exists():
                    shutil.move(str(current_volume), str(old_volume))
                if current_internal.exists():
                    if (current_internal / "Volume").exists():
                        raise EngineUpdateError(
                            "回退时新 _internal 仍包含 Volume，拒绝删除。"
                        )
                    shutil.rmtree(current_internal)
                shutil.move(str(old_internal), str(current_internal))
            if old_exe.is_file():
                if self.paths.engine_exe.exists():
                    self.paths.engine_exe.unlink()
                shutil.move(str(old_exe), str(self.paths.engine_exe))
            self.backup.validate_live_data()
            if sidecar_before is not None:
                self._verify_sidecars(sidecar_before)
            return ""
        except Exception as exc:  # pragma: no cover - catastrophic fallback reporting
            return str(exc)

    def _verify_after_rollback(
        self,
        critical_before: dict[str, str],
        target_main_sha256: str,
        *,
        sidecar_before: dict[str, str] | None = None,
        exe_name: str = LEGACY_ENGINE_EXE_NAME,
    ) -> None:
        if not self.paths.engine_exe.is_file():
            raise EngineUpdateError(f"回退后 {exe_name} 缺失。")
        actual_sha256 = sha256_file(self.paths.engine_exe)
        if actual_sha256 != target_main_sha256:
            raise EngineUpdateError("回退后 main.exe 哈希校验失败。")
        if self._critical_hashes() != critical_before:
            raise EngineUpdateError("回退前后正式 Volume 关键文件哈希不一致。")
        read_json(self.paths.master_settings)
        read_json(self.paths.active_settings)
        sqlite_quick_check(self.paths.database)
        if sidecar_before is not None:
            self._verify_sidecars(sidecar_before)

    def _restore_failed_rollback(
        self,
        superseded: Path,
        point_dir: Path,
        *,
        critical_before: dict[str, str] | None = None,
        sidecar_before: dict[str, str] | None = None,
        source_main_recovery: Path | None = None,
    ) -> str:
        current_internal = self.paths.engine_root / "_internal"
        old_internal = superseded / "_internal"
        old_exe = superseded / self.paths.engine_exe.name
        point_internal = point_dir / "_internal"
        point_exe = point_dir / "main.exe"
        try:
            if source_main_recovery is not None and source_main_recovery.is_file():
                if point_exe.exists():
                    source_main_recovery.unlink()
                else:
                    shutil.move(str(source_main_recovery), str(point_exe))
            if old_internal.is_dir():
                old_volume = old_internal / "Volume"
                current_volume = current_internal / "Volume"
                if current_volume.is_dir() and not old_volume.exists():
                    shutil.move(str(current_volume), str(old_volume))
                if current_internal.exists():
                    if (current_internal / "Volume").exists():
                        raise EngineUpdateError(
                            "回退失败恢复时 _internal 仍包含 Volume，拒绝删除。"
                        )
                    if not point_internal.exists():
                        shutil.move(str(current_internal), str(point_internal))
                    else:
                        shutil.rmtree(current_internal)
                if current_internal.exists():
                    raise EngineUpdateError("回退失败恢复时当前 _internal 无法移除。")
                shutil.move(str(old_internal), str(current_internal))
            if self.paths.engine_exe.is_file() and not point_exe.exists() and old_exe.exists():
                shutil.move(str(self.paths.engine_exe), str(point_exe))
            if old_exe.is_file():
                if self.paths.engine_exe.exists():
                    self.paths.engine_exe.unlink()
                shutil.move(str(old_exe), str(self.paths.engine_exe))
            self.backup.validate_live_data()
            if critical_before is not None and self._critical_hashes() != critical_before:
                raise EngineUpdateError("恢复后正式 Volume 关键文件哈希不一致。")
            if sidecar_before is not None:
                self._verify_sidecars(sidecar_before)
            return ""
        except Exception as exc:  # pragma: no cover - catastrophic fallback reporting
            return str(exc)
