from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from douk_manager.config import AppConfig, EngineLayout, ManagedPaths
from douk_manager.controller import ManagerController
from douk_manager.core.backup import BackupService
from douk_manager.core.engine_update import (
    EngineUpdateError,
    EngineUpdateService,
    RollbackIntegrity,
)
from douk_manager.startup import StartupState


def make_install(base: Path) -> ManagedPaths:
    engine = base / "engine"
    volume = engine / "Volume"
    volume.mkdir(parents=True)
    (engine / "DouK-Downloader.exe").write_bytes(b"old synthetic executable")
    (engine / "lib").mkdir()
    (engine / "lib" / "runtime.pyd").write_bytes(b"old synthetic runtime")
    (engine / "encipher.py").write_bytes(b"user sidecar")
    (engine / "unrelated.txt").write_bytes(b"unrelated sibling")
    (volume / "nested").mkdir()
    (volume / "nested" / "user-data.bin").write_bytes(b"unique data")
    settings = {"accounts_urls": [], "run_command": "", "cookie": ""}
    for name in ("settings.json", "settings_master.json"):
        (volume / name).write_text(json.dumps(settings), encoding="utf-8")
    with closing(sqlite3.connect(volume / "DouK-Downloader.db")) as connection:
        connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO records(value) VALUES ('synthetic')")
        connection.commit()
    paths = ManagedPaths.from_config(
        AppConfig(
            engine_exe=str(engine / "DouK-Downloader.exe"),
            video_root=str(base / "videos"),
            index_root=str(base / "index"),
            old_screenshot_dir=str(base / "old"),
        ),
        base / "manager",
    )
    paths.ensure_manager_directories()
    return paths


def write_package(path: Path, members: dict[str, bytes] | None = None) -> None:
    if members is None:
        members = {
            "release/DouK-Downloader.exe": b"new synthetic executable",
            "release/lib/runtime.pyd": b"new synthetic runtime",
            "release/Volume/settings.json": b"packaged data must not be installed",
        }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, payload in members.items():
            package.writestr(name, payload)


def hashes(root: Path) -> dict[str, str]:
    return {
        item.relative_to(root).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
        for item in root.rglob("*")
        if item.is_file()
    }


def declare_synthetic_program(service: EngineUpdateService) -> None:
    """Explicitly identify only the two known program entries in this fixture."""
    engine = service.paths.engine_root
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    document = {
        "schema": 1,
        "engine_exe": str(service.paths.engine_exe.resolve()),
        "entries": {
            "DouK-Downloader.exe": {
                "kind": "file", "sha256": digest(engine / "DouK-Downloader.exe"),
            },
            "lib": {
                "kind": "directory", "directories": [],
                "files": {"runtime.pyd": digest(engine / "lib" / "runtime.pyd")},
            },
        },
    }
    path = service.sibling_ownership_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


class CxFreezeEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        # Fixtures stay in the repository for post-failure inspection.
        repo = Path(__file__).resolve().parents[1]
        output = Path(os.environ.get("DOUK_CXFREEZE_TEST_TMP", repo / ".test-runs")).resolve()
        if not output.is_relative_to(repo):
            raise RuntimeError("cx_Freeze test fixtures must stay inside the Manager repository")
        output.mkdir(parents=True, exist_ok=True)
        self.base = Path(tempfile.mkdtemp(prefix="cxfreeze-case-", dir=output))
        self.paths = make_install(self.base)
        self.service = EngineUpdateService(self.paths, BackupService(self.paths))
        declare_synthetic_program(self.service)
        self.archive = self.base / "engine.zip"
        self.before_volume = hashes(self.paths.volume)
        self.before_program = hashes(self.paths.engine_root)

    def assert_protected_unchanged(self) -> None:
        self.assertEqual(hashes(self.paths.volume), self.before_volume)
        self.assertEqual((self.paths.engine_root / "encipher.py").read_bytes(), b"user sidecar")
        self.assertEqual((self.paths.engine_root / "unrelated.txt").read_bytes(), b"unrelated sibling")

    def test_paths_follow_selected_executable_for_both_layouts(self) -> None:
        self.assertEqual(self.paths.engine_layout, EngineLayout.SIBLING_VOLUME)
        self.assertEqual(self.paths.volume, self.paths.engine_root / "Volume")
        old = ManagedPaths.from_config(
            AppConfig(engine_exe=str(self.base / "old-engine" / "main.exe")),
            self.base / "old-manager",
        )
        self.assertEqual(old.engine_layout, EngineLayout.LEGACY_INTERNAL)
        self.assertEqual(old.volume, old.engine_root / "_internal" / "Volume")

    def test_controller_update_then_rollback_preserves_volume_and_unrelated_files(self) -> None:
        write_package(self.archive)
        # Use the application's controller entry points, with only external
        # process/network checks stubbed; the update and backup services are real.
        owner = SimpleNamespace(
            engine_updates=self.service,
            engine=SimpleNamespace(external_running=Mock(return_value=False)),
            collector=SimpleNamespace(running=False, health=Mock(return_value=False)),
            logger=Mock(),
            require_safe_write=Mock(),
            _require_operational_ready_with_context=Mock(),
            _require_engine_change_processes_idle=Mock(),
        )
        preview = ManagerController.preview_engine_update(owner, self.archive)
        self.assertEqual(preview.layout, EngineLayout.SIBLING_VOLUME)
        self.assertTrue(preview.contains_packaged_volume)
        result = ManagerController.apply_engine_update(owner, self.archive)
        self.assertEqual(self.paths.engine_exe.read_bytes(), b"new synthetic executable")
        self.assertEqual((self.paths.engine_root / "lib" / "runtime.pyd").read_bytes(), b"new synthetic runtime")
        self.assertTrue(result.backup_path.is_dir())
        self.assert_protected_unchanged()
        point = ManagerController.preview_engine_rollback(owner, result.rollback_path)
        self.assertEqual(point.point.integrity, RollbackIntegrity.OK)
        restored = ManagerController.apply_engine_rollback(owner, result.rollback_path)
        self.assertTrue(restored.manifest_verified)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assert_protected_unchanged()

    def test_wrong_packages_are_rejected_without_touching_install(self) -> None:
        invalid = (
            {"release/readme.txt": b"not an engine"},
            {"release/DouK-Downloader.exe": b"new", "../escape.txt": b"escape"},
            {"one/DouK-Downloader.exe": b"one", "two/DouK-Downloader.exe": b"two"},
            {"main.exe": b"legacy", "_internal/runtime.dll": b"legacy runtime"},
            {"release/DouK-Downloader.exe": b"new", "release/Volume./settings.json": b"alias"},
            {"release/DouK-Downloader.exe": b"new", "release/CON.txt": b"reserved"},
            {"release/DouK-Downloader.exe": b"new", "release/lib/a": b"a", "release/LIB/b": b"b"},
        )
        for index, members in enumerate(invalid):
            with self.subTest(index=index):
                archive = self.base / f"bad-{index}.zip"
                write_package(archive, members)
                with self.assertRaises(EngineUpdateError):
                    self.service.apply(archive)
                self.assertEqual(hashes(self.paths.engine_root), self.before_program)
                self.assert_protected_unchanged()

    def test_update_move_failure_restores_original_install(self) -> None:
        write_package(self.archive)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move
        calls = 0

        def fail_after_two_moves(journal, source, target):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("synthetic update move failure")
            return real_move(journal, source, target)

        with patch.object(self.service, "_record_move", side_effect=fail_after_two_moves):
            with self.assertRaises(EngineUpdateError):
                self.service.apply(self.archive)
        self.assertEqual(calls, 3)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()
        self.assertTrue(list((self.paths.updates / "EngineRollback").glob("*/update-failed.json")))

    def test_rollback_move_failure_restores_current_program_and_source(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        current = hashes(self.paths.engine_root)
        point_before = hashes(result.rollback_path)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move
        calls = 0

        def fail_after_two_moves(journal, source, target):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("synthetic rollback move failure")
            return real_move(journal, source, target)

        with patch.object(self.service, "_record_move", side_effect=fail_after_two_moves):
            with self.assertRaises(EngineUpdateError):
                self.service.apply_rollback(result.rollback_path)
        self.assertEqual(calls, 3)
        self.assertEqual(hashes(self.paths.engine_root), current)
        self.assertEqual(hashes(result.rollback_path), point_before)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()
        self.assertTrue(list((self.paths.updates / "EngineSuperseded").glob("*/rollback-failed.json")))

    def test_missing_ownership_rejects_preview_and_update(self) -> None:
        other_paths = make_install(self.base / "undeclared")
        other = EngineUpdateService(other_paths, BackupService(other_paths))
        before = hashes(other_paths.engine_root)
        write_package(self.archive)
        with self.assertRaises(EngineUpdateError):
            other.preview(self.archive)
        with self.assertRaises(EngineUpdateError):
            other.apply(self.archive)
        self.assertEqual(hashes(other_paths.engine_root), before)
        self.assertFalse(other.sibling_ownership_path.exists())

    def test_ownership_for_another_installation_is_rejected(self) -> None:
        ownership = json.loads(self.service.sibling_ownership_path.read_text(encoding="utf-8"))
        ownership["engine_exe"] = str(self.base / "different" / "DouK-Downloader.exe")
        self.service.sibling_ownership_path.write_text(json.dumps(ownership), encoding="utf-8")
        write_package(self.archive)
        with self.assertRaises(EngineUpdateError):
            self.service.apply(self.archive)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assert_protected_unchanged()

    def test_unowned_same_name_is_refused_before_any_replacement(self) -> None:
        write_package(self.archive, {
            "release/DouK-Downloader.exe": b"new synthetic executable",
            "release/lib/runtime.pyd": b"new synthetic runtime",
            "release/unrelated.txt": b"must not overwrite user file",
        })
        with self.assertRaises(EngineUpdateError):
            self.service.apply(self.archive)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assert_protected_unchanged()

    def test_unlisted_file_inside_program_directory_blocks_update(self) -> None:
        (self.paths.engine_root / "lib" / "user-file.txt").write_bytes(b"not declared")
        before = hashes(self.paths.engine_root)
        write_package(self.archive)
        with self.assertRaises(EngineUpdateError):
            self.service.apply(self.archive)
        self.assertEqual(hashes(self.paths.engine_root), before)
        self.assert_protected_unchanged()

    def test_unlisted_file_inside_program_directory_blocks_rollback(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        (self.paths.engine_root / "lib" / "user-file.txt").write_bytes(b"added after update")
        before = hashes(self.paths.engine_root)
        point_before = hashes(result.rollback_path)
        with self.assertRaises(EngineUpdateError):
            self.service.apply_rollback(result.rollback_path)
        self.assertEqual(hashes(self.paths.engine_root), before)
        self.assertEqual(hashes(result.rollback_path), point_before)
        self.assert_protected_unchanged()

    def test_file_added_during_update_is_restored_with_original_program(self) -> None:
        write_package(self.archive)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move

        def add_file_before_move(journal, source, target):
            if source == self.paths.engine_root / "lib":
                (source / "late-user-file.txt").write_bytes(b"new unrelated file")
            return real_move(journal, source, target)

        with patch.object(self.service, "_record_move", side_effect=add_file_before_move):
            with self.assertRaises(EngineUpdateError):
                self.service.apply(self.archive)
        self.assertEqual(self.paths.engine_exe.read_bytes(), b"old synthetic executable")
        self.assertEqual((self.paths.engine_root / "lib" / "runtime.pyd").read_bytes(), b"old synthetic runtime")
        self.assertEqual((self.paths.engine_root / "lib" / "late-user-file.txt").read_bytes(), b"new unrelated file")
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()

    def test_file_added_to_new_program_during_update_is_preserved_in_staging(self) -> None:
        write_package(self.archive)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move

        def add_file_after_move(journal, source, target):
            result = real_move(journal, source, target)
            if target == self.paths.engine_root / "lib":
                (target / "late-user-file.txt").write_bytes(b"preserve this file")
            return result

        with patch.object(self.service, "_record_move", side_effect=add_file_after_move):
            with self.assertRaises(EngineUpdateError) as error:
                self.service.apply(self.archive)
        self.assertIn("暂存现场", str(error.exception))
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        preserved = list((self.paths.updates / "EngineStaging").rglob("late-user-file.txt"))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_bytes(), b"preserve this file")
        self.assert_protected_unchanged()

    def test_file_added_during_rollback_is_restored_with_current_program(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        point_before = hashes(result.rollback_path)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move

        def add_file_before_move(journal, source, target):
            if source == self.paths.engine_root / "lib":
                (source / "late-user-file.txt").write_bytes(b"new unrelated file")
            return real_move(journal, source, target)

        with patch.object(self.service, "_record_move", side_effect=add_file_before_move):
            with self.assertRaises(EngineUpdateError):
                self.service.apply_rollback(result.rollback_path)
        self.assertEqual(self.paths.engine_exe.read_bytes(), b"new synthetic executable")
        self.assertEqual((self.paths.engine_root / "lib" / "runtime.pyd").read_bytes(), b"new synthetic runtime")
        self.assertEqual((self.paths.engine_root / "lib" / "late-user-file.txt").read_bytes(), b"new unrelated file")
        self.assertEqual(hashes(result.rollback_path), point_before)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()

    def test_history_changed_during_rollback_is_returned_to_history(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        current = hashes(self.paths.engine_root)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        real_move = self.service._record_move

        def add_file_before_move(journal, source, target):
            if source == result.rollback_path / "lib":
                (source / "late-history-file.txt").write_bytes(b"unexpected history file")
            return real_move(journal, source, target)

        with patch.object(self.service, "_record_move", side_effect=add_file_before_move):
            with self.assertRaises(EngineUpdateError):
                self.service.apply_rollback(result.rollback_path)
        self.assertEqual(hashes(self.paths.engine_root), current)
        self.assertEqual((result.rollback_path / "lib" / "late-history-file.txt").read_bytes(), b"unexpected history file")
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()

    def test_modified_history_program_is_rejected(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        (result.rollback_path / "lib" / "runtime.pyd").write_bytes(b"altered history")
        before = hashes(self.paths.engine_root)
        preview = self.service.preview_rollback(result.rollback_path)
        self.assertEqual(preview.point.integrity, RollbackIntegrity.HASH_MISMATCH)
        with self.assertRaises(EngineUpdateError):
            self.service.apply_rollback(result.rollback_path)
        self.assertEqual(hashes(self.paths.engine_root), before)
        self.assert_protected_unchanged()

    def test_unverified_sibling_history_cannot_be_forced(self) -> None:
        point = self.paths.updates / "EngineRollback" / "no-ownership"
        (point / "lib").mkdir(parents=True)
        (point / "DouK-Downloader.exe").write_bytes(b"unknown previous executable")
        (point / "lib" / "runtime.pyd").write_bytes(b"unknown previous runtime")
        preview = self.service.preview_rollback(point)
        self.assertEqual(preview.point.integrity, RollbackIntegrity.UNREADABLE)
        with self.assertRaises(EngineUpdateError):
            self.service.apply_rollback(point, accept_unverified=True)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assert_protected_unchanged()

    def test_superseded_point_can_restore_newer_program(self) -> None:
        write_package(self.archive)
        result = self.service.apply(self.archive)
        restored = self.service.apply_rollback(result.rollback_path)
        newer = self.service.preview_rollback(restored.superseded_path)
        self.assertEqual(newer.point.integrity, RollbackIntegrity.OK)
        self.service.apply_rollback(restored.superseded_path)
        self.assertEqual(self.paths.engine_exe.read_bytes(), b"new synthetic executable")
        self.assertEqual((self.paths.engine_root / "lib" / "runtime.pyd").read_bytes(), b"new synthetic runtime")
        self.assert_protected_unchanged()

    def test_ownership_write_failure_restores_update_and_rollback(self) -> None:
        write_package(self.archive)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        with patch("douk_manager.core.engine_update.write_json_atomic", side_effect=OSError("synthetic ownership write failure")):
            with self.assertRaises(EngineUpdateError):
                self.service.apply(self.archive)
        self.assertEqual(hashes(self.paths.engine_root), self.before_program)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()

        result = self.service.apply(self.archive)
        current = hashes(self.paths.engine_root)
        point_before = hashes(result.rollback_path)
        ownership_before = self.service.sibling_ownership_path.read_bytes()
        with patch("douk_manager.core.engine_update.write_json_atomic", side_effect=OSError("synthetic ownership write failure")):
            with self.assertRaises(EngineUpdateError):
                self.service.apply_rollback(result.rollback_path)
        self.assertEqual(hashes(self.paths.engine_root), current)
        self.assertEqual(hashes(result.rollback_path), point_before)
        self.assertEqual(self.service.sibling_ownership_path.read_bytes(), ownership_before)
        self.assert_protected_unchanged()


class EngineOwnershipRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        checkout = Path(__file__).resolve().parents[1]
        storage = checkout / ".test-runs"
        storage.mkdir(exist_ok=True)
        if storage.resolve() != storage:
            raise RuntimeError("Registration fixtures must stay inside the Manager checkout")
        self.base = Path(tempfile.mkdtemp(prefix="engine-registration-", dir=storage))
        engine = self.base / "engine"
        (engine / "lib" / "empty").mkdir(parents=True)
        self.members = {
            "release/DouK-Downloader.exe": b"trusted executable",
            "release/lib/runtime.pyd": b"trusted runtime",
            "release/lib/empty/": b"",
        }
        for name, data in self.members.items():
            if not name.endswith("/"):
                (engine / name.removeprefix("release/")).write_bytes(data)
        self.archive = self.base / "trusted-engine.zip"
        self.paths = ManagedPaths.from_config(
            AppConfig(engine_exe=str(engine / "DouK-Downloader.exe")),
            self.base / "manager",
        )
        self.service = EngineUpdateService(self.paths, BackupService(self.paths))

    def package_digest(self) -> str:
        write_package(self.archive, self.members)
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def test_controller_registers_an_install_before_volume_exists(self) -> None:
        controller = ManagerController.__new__(ManagerController)
        controller.startup_state = StartupState.DEGRADED_READ_ONLY
        controller.engine_updates = self.service
        controller.logger = Mock()
        digest = self.package_digest()
        result = controller.register_engine_installation(
            self.archive, f"sha256:{digest}", engine_exe=self.paths.engine_exe
        )
        self.assertFalse(self.paths.volume.exists())
        self.assertFalse(result.already_registered)
        self.assertEqual(result.file_count, 2)
        ownership = self.service._load_sibling_ownership()
        self.assertEqual(ownership["source_archive_sha256"], digest)
        self.assertEqual(set(ownership["entries"]), {"DouK-Downloader.exe", "lib"})
        self.assertEqual(ownership["entries"]["lib"]["directories"], ["empty"])

    def test_registration_leaves_other_files_and_data_out_of_the_record(self) -> None:
        engine = self.paths.engine_root
        self.paths.volume.mkdir()
        (self.paths.volume / "local-data.bin").write_bytes(b"user data")
        (engine / "encipher.py").write_bytes(b"user sidecar")
        (engine / "notes.txt").write_bytes(b"user notes")
        self.members["release/Volume/settings.json"] = b"packaged data"
        self.members["release/encipher.py"] = b"packaged sidecar"
        digest = self.package_digest()
        before = hashes(engine)
        result = self.service.register_installation(self.archive, digest)
        self.assertEqual(set(result.program_entries), {"DouK-Downloader.exe", "lib"})
        self.assertEqual(hashes(engine), before)

    def test_registration_rejects_an_untrusted_zip_digest(self) -> None:
        self.package_digest()
        with self.assertRaisesRegex(EngineUpdateError, "校验码不一致"):
            self.service.register_installation(self.archive, "0" * 64)
        self.assertFalse(self.service.sibling_ownership_path.exists())

    def test_registration_requires_every_packaged_program_file(self) -> None:
        self.members["release/lib/missing.dll"] = b"packaged dependency"
        digest = self.package_digest()
        with self.assertRaisesRegex(EngineUpdateError, "与 ZIP 不一致"):
            self.service.register_installation(self.archive, digest)
        self.assertFalse(self.service.sibling_ownership_path.exists())

    def test_registration_rejects_an_extra_file_inside_a_program_directory(self) -> None:
        extra = self.paths.engine_root / "lib" / "personal.txt"
        extra.write_bytes(b"unowned data")
        with self.assertRaisesRegex(EngineUpdateError, "与 ZIP 不一致"):
            self.service.register_installation(self.archive, self.package_digest())
        self.assertEqual(extra.read_bytes(), b"unowned data")
        self.assertFalse(self.service.sibling_ownership_path.exists())

    def test_registration_is_repeatable_and_keeps_the_original_record(self) -> None:
        digest = self.package_digest()
        self.service.register_installation(self.archive, digest)
        path = self.service.sibling_ownership_path
        before = path.read_bytes(), path.stat().st_mtime_ns
        self.assertTrue(self.service.register_installation(self.archive, digest).already_registered)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

        self.members["release/DouK-Downloader.exe"] = b"different trusted executable"
        self.paths.engine_exe.write_bytes(self.members["release/DouK-Downloader.exe"])
        with self.assertRaisesRegex(EngineUpdateError, "已有程序归属记录"):
            self.service.register_installation(self.archive, self.package_digest())
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
