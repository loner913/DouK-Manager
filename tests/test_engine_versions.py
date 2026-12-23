"""Offline identities, maintenance gate regressions and settings interaction."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QSpinBox

from douk_manager.core import engine_versions as versions
from douk_manager.core.backup import BackupService
from douk_manager.core.engine_update import EngineUpdateService, EngineUpdateError
from douk_manager.operation import OperationContext, TaskCancelled
from tests.test_engine_cxfreeze import declare_synthetic_program, hashes, make_install, write_package
from tests.test_overview_local_integration import overview_window, settle
from tests.test_settings_engine_folds_integration import ready


class EngineIdentityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.paths = make_install(self.root)
        self.service = EngineUpdateService(self.paths, BackupService(self.paths))
        declare_synthetic_program(self.service)
        self.builds, self.zips = [], []
        for n, lib in enumerate((b"old synthetic runtime", b"other synthetic runtime"), 1):
            archive = self.root / str(n) / "identical.zip"
            archive.parent.mkdir()
            write_package(archive, {"DouK-Downloader.exe": self.paths.engine_exe.read_bytes(),
                                    "lib/runtime.pyd": lib})
            self.zips.append(archive)
            analysis = self.service._analyse(archive)
            entries = self.service._program_entries_from_archive(analysis)
            sizes = {i.filename: i.file_size for i, _ in analysis.members}
            self.builds.append(versions.Build(
                n, str(n), f"{n:040x}", analysis.preview.archive_sha256,
                versions.fingerprint(entries), versions.fingerprint(sizes), 2, "", "合成",
            ))
        catalog = patch.object(versions, "BUILDS", self.builds)
        catalog.start()
        self.addCleanup(catalog.stop)

    def test_preview_update_rollback_and_reupdate_same_exe(self):
        first, second = self.builds
        service = self.service
        self.assertEqual(versions.verify(service).build, first)
        before = hashes(self.root)
        preview = versions.compare_preview(service, service.preview(self.zips[1]), None)
        self.assertEqual(preview.comparison, versions.Comparison(first, second, 1, True))
        self.assertEqual(before, hashes(self.root))
        update = service.apply(self.zips[1], expected_archive=second.archive)
        versions.remember_install(service, update)
        self.assertTrue(versions.verify(service).installed)
        self.assertEqual(versions.verify(service).build, second)
        point = versions.compare_preview(service, service.preview_rollback(update.rollback_path), None)
        self.assertEqual(point.comparison, versions.Comparison(second, first, 1, True))
        self.assertEqual(versions.archive_build(point.point.archive_sha256), second)
        self.assertEqual(versions.target_build(point.point), first)
        rollback = service.apply_rollback(update.rollback_path, expected_point=point.point)
        versions.remember_install(service, rollback)
        self.assertEqual(versions.verify(service).build, first)
        self.assertIn("仅记录", versions.verify(service).events[0])
        self.assertEqual(versions.target_build(service.preview_rollback(rollback.superseded_path).point), second)
        service.apply(self.zips[1])
        self.assertEqual(versions.verify(service).build, second)
        self.assertEqual(hashes(self.paths.volume), {k[14:]: v for k, v in before.items()
                                                     if k.startswith("engine/Volume/")})

    def test_unrelated_sibling_and_volume_never_participate(self):
        (self.paths.engine_root / "user.txt").write_text("test")
        (self.paths.volume / "extra.txt").write_text("test")
        self.assertEqual(versions.verify(self.service).build, self.builds[0])
        for name in ["lib/runtime.pyd", "lib/extra.dll"]:
            with self.subTest(name=name):
                path = self.paths.engine_root / name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b"changed")
                self.assertEqual(versions.verify(self.service).state, "文件有变化")
                self.assertRaises(EngineUpdateError, self.service.preview, self.zips[1])
                if original:
                    path.write_bytes(original)

    def test_duplicate_inventory_and_unknown_build(self):
        for catalog in ([], [self.builds[0], replace(self.builds[0], archive="f" * 64)]):
            with patch.object(versions, "BUILDS", catalog):
                self.assertEqual(versions.verify(self.service).state, "来源未知")
                self.assertIsNone(versions.verify(self.service).build)

    def test_bad_registration_never_repaired_by_verify(self):
        for raw in ("{", "[]", json.dumps({"entries": {}})):
            self.service.sibling_ownership_path.write_text(raw)
            self.assertEqual(versions.verify(self.service).state, "未核验")
            self.assertEqual(self.service.sibling_ownership_path.read_text(), raw)

    def test_progress_and_cancellation(self):
        progress = []
        context = OperationContext(progress_callback=progress.append, progress_interval_seconds=0)
        self.assertEqual(versions.verify(self.service, context).count, 2)
        self.assertEqual(progress[-1].current, 2)
        context.request_cancel()
        self.assertRaises(TaskCancelled, versions.verify, self.service, context)

    def test_different_archive_after_confirmation_never_moves_files(self):
        preview = self.service.preview(self.zips[0])
        self.zips[0].write_bytes(self.zips[1].read_bytes())
        before = hashes(self.root)
        with self.assertRaisesRegex(EngineUpdateError, "确认后"):
            self.service.apply(self.zips[0], expected_archive=preview.archive_sha256)
        self.assertEqual(before, hashes(self.root))

    def test_changed_point_after_confirmation_never_moves_files(self):
        result = self.service.apply(self.zips[1])
        target = self.service.preview_rollback(result.rollback_path).point
        (result.rollback_path / "lib/runtime.pyd").write_bytes(b"changed")
        # Acquire the normal process lock once before taking the baseline.
        from douk_manager.core.locks import critical_section
        with critical_section(self.paths.lock_file):
            pass
        before = hashes(self.root)
        self.assertRaises(EngineUpdateError, self.service.apply_rollback, result.rollback_path,
                          expected_point=target)
        self.assertEqual(before, hashes(self.root))

    def test_unwritable_display_receipt_preserves_success(self):
        result = self.service.apply(self.zips[1])
        with patch("douk_manager.core.json_store.write_json_atomic", side_effect=OSError):
            versions.remember_install(self.service, result)
        self.assertEqual(versions.verify(self.service).build, self.builds[1])
        self.assertFalse(versions.verify(self.service).installed)


class EngineCardTests(unittest.TestCase):
    def test_confirmed_identity_belongs_to_one_request_only(self):
        from types import SimpleNamespace
        from douk_manager.config import EngineLayout
        from douk_manager.core.engine_update import RollbackIntegrity
        from tests.test_cross_page_table_width import rollback_point
        with overview_window(populate=False) as window:
            ready(window)
            point = replace(rollback_point(RollbackIntegrity.OK), layout=EngineLayout.SIBLING_VOLUME)
            window._render_engine_rollback_points((point,))
            window.engine_rollback_table.setCurrentCell(0, 0)
            window.engine_update_zip.setText("same.zip")
            with patch.object(window, "_submit_coalesced_background") as dispatch, \
                 patch.object(window, "_submit_background") as write, \
                 patch.object(window, "_confirm_engine_update", side_effect=[True, False]), \
                 patch.object(window, "_confirm_engine_rollback_dialog", return_value=True), \
                 patch.object(window.controller, "apply_engine_update") as update, \
                 patch.object(window.controller, "apply_engine_rollback") as rollback:
                window._apply_engine_update()
                first = dispatch.call_args.kwargs
                window._apply_engine_update()
                second = dispatch.call_args.kwargs
                for callbacks, digest in ((first, "a" * 64), (second, "b" * 64)):
                    callbacks["on_success"](SimpleNamespace(layout=EngineLayout.SIBLING_VOLUME,
                                                             archive_sha256=digest))
                second["on_removed"]()
                write.assert_not_called()
                first["on_removed"]()
                write.call_args.args[1](None)
                update.assert_called_once_with(Path("same.zip"), context=None, expected_archive="a" * 64)
                window._apply_engine_rollback()
                callbacks = dispatch.call_args.kwargs
                callbacks["on_success"](SimpleNamespace(point=point))
                callbacks["on_removed"]()
                write.call_args.args[1](None)
                rollback.assert_called_once_with(point.directory, context=None, accept_unverified=False,
                                                 expected_point=point)

    def test_startup_and_writes_recheck_but_cancellation_keeps_previous_build(self):
        from douk_manager.background import TaskSpec, TaskState
        from douk_manager.gui import BackgroundTaskBinding
        from douk_manager.startup import StartupState
        with overview_window(populate=False) as window:
            ready(window)
            card = window.engine_version_card
            result = versions.Verification("已核验", "合成", versions.BUILDS[0], 2, "09:42")
            with patch("douk_manager.ui.pages.engine_version_card.verify", return_value=result) as worker, \
                 patch.object(window, "refresh_tasks"), patch.object(window, "refresh_watchlist"):
                window.controller.startup_state = StartupState.DEGRADED_READ_ONLY
                window._refresh_noncritical_after_startup()
                self.assertFalse(card.pending)
                window.controller.startup_state = StartupState.READY
                window._refresh_noncritical_after_startup()
                settle(window)
                worker.assert_called_once()
                for kind in ("engine_registration", "engine_update_apply", "engine_rollback_apply"):
                    worker.reset_mock()
                    spec = TaskSpec(kind, kind, frozenset({"engine_files"}))
                    window._background_generations[kind] = 1
                    window._background_bindings[kind] = BackgroundTaskBinding(kind, 1, spec)
                    window._on_background_task_settled(kind, 1, TaskState.CANCELLED, None)
                    self.assertEqual(card.current, result.build)
                    self.assertFalse(card.pending)
                    window._on_background_task_settled(kind, 1, TaskState.SUCCEEDED, None)
                    self.assertTrue(card.pending)
                    self.assertIsNone(card.current)
                    card.start()
                    worker.assert_not_called()
                    window._on_background_task_removed(kind)
                    settle(window)
                    worker.assert_called_once()
                    self.assertEqual(card.current, result.build)

    def test_history_disclosure_and_invalidation_at_narrow_width(self):
        from douk_manager.core.engine_update import RollbackIntegrity
        from tests.test_cross_page_table_width import rollback_point
        from tests.test_settings_engine_folds_layout import folds, pump
        with overview_window(populate=False) as window:
            window.resize(1090, 990)
            ready(window)
            card = window.engine_version_card
            _, fold = folds(window)
            table = window.engine_rollback_table
            card.render(versions.Verification("来源未知", "合成", events=("仅记录",)))
            window._render_engine_rollback_points((rollback_point(RollbackIntegrity.OK),))
            table.setFocus()
            table.setCurrentCell(0, 0)
            card.point_toggle.click()
            card.history_toggle.click()
            for _ in range(4):
                pump()
            self.assertTrue(card.point_info.isVisible() and card.events.isVisible())
            self.assertGreaterEqual(table.columnWidth(2), 120)
            self.assertLessEqual(table.geometry().bottom(), fold.original.layout().itemAt(2).widget().y())
            self.assertLess(fold.original.geometry().bottom(), fold.body.layout().itemAt(1).widget().y())
            card.invalidate()
            self.assertEqual(table.rowCount(), 0)
            self.assertFalse(window.engine_rollback_apply_button.isEnabled())
            self.assertTrue(card.point_info.isHidden() and card.events.isHidden())
            self.assertTrue(card.refresh_history)

    def test_only_default_inputs_and_separate_save(self):
        with overview_window(populate=False) as window:
            ready(window)
            for spin, low, high in [(window.setting_batch_accounts, 1, 100000),
                                    (window.setting_rest_seconds, 0, 86400)]:
                self.assertEqual(spin.buttonSymbols(), QSpinBox.ButtonSymbols.NoButtons)
                spin.setValue(low - 1)
                self.assertEqual(spin.value(), low)
                spin.setValue(high + 1)
                self.assertEqual(spin.value(), high)
            self.assertNotEqual(window._spin(1, 50, 2).buttonSymbols(), QSpinBox.ButtonSymbols.NoButtons)
            with patch.object(window.controller, "reconfigure", return_value="") as save:
                window._save_paths()
                window.startup_recheck_timer.stop()
                for field in ("batch_accounts", "rest_seconds"):
                    self.assertNotIn(field, save.call_args.args[0])
                window._save_settings()
                window.startup_recheck_timer.stop()
                self.assertEqual(save.call_args.args[0]["batch_accounts"], 100000)
                self.assertEqual(save.call_args.args[0]["rest_seconds"], 86400)

    def test_manual_refresh_busy_and_stale_service(self):
        with overview_window(populate=False) as window:
            ready(window)
            card = window.engine_version_card
            result = versions.Verification("已核验", "合成", versions.BUILDS[0], 2, "09:42")
            with patch.object(window, "_submit_background", return_value="synthetic") as submit:
                card.render(result)
                card.check.click()
                card.dispatch.stop()
                card.start()
                self.assertFalse(card.check.isEnabled())
                card.check.click()
                self.assertEqual(submit.call_count, 1)
                callbacks = submit.call_args.kwargs
                from douk_manager.operation import OperationProgress
                callbacks["on_progress"](OperationProgress("engine_verification", "合成", 1, 2))
                self.assertEqual(card.values[2].text(), "1 / 2 核验中")
                self.assertIn("上次核验通过", card.message.text())
                original = window.controller.engine_updates
                window.controller.engine_updates = EngineUpdateService(original.paths, original.backup)
                card.sync()
                callbacks["on_success"](result)
                callbacks["on_removed"]()
                self.assertIsNone(card.current)
                self.assertTrue(card.check.isEnabled())
                card.render(result)
                card.toggle.click()
                self.assertFalse(card.extra.isHidden())
                self.assertEqual(result.build.archive, card.archive_value.text())
                self.assertIn(result.build.run, card.run_value.text())
                self.assertIn(result.build.commit, card.run_value.text())
                card.toggle.click()
                self.assertTrue(card.extra.isHidden())
                self.assertEqual(submit.call_count, 1)

    def test_details_follow_build_and_compact_status_after_each_refresh(self):
        with overview_window(populate=False) as window:
            ready(window)
            card = window.engine_version_card
            build = versions.BUILDS[0]
            for state in ("已核验", "文件有变化", "来源未知", "已核验"):
                full = state == "已核验"
                card.render(versions.Verification(state, "合成结果", build if full else None))
                arrow = "down" if full else "right"
                self.assertEqual(card.toggle.direction, arrow)
                card.toggle.click()
                self.assertEqual(card.toggle.direction, "up")
                self.assertEqual(card.status_detail.isHidden(), full)
                self.assertEqual(card.archive_value.isHidden(), not full)
                self.assertEqual(card.archive_value.text(), build.archive if full else "")
                if full:
                    self.assertEqual(card.run_value.font().pixelSize(), 16)
                    self.assertEqual(card.run_value.minimumHeight(), 34)
                else:
                    self.assertIn("合成结果", card.status_detail.text())
                card.toggle.click()
                self.assertEqual(card.toggle.direction, arrow)
                self.assertTrue(card.extra.isHidden())

    def test_background_check_is_explicit_not_on_every_refresh(self):
        with overview_window(populate=False) as window:
            ready(window)
            card = window.engine_version_card
            with patch("douk_manager.ui.pages.engine_version_card.verify", return_value=versions.Verification(
                    "来源未知", "合成")) as worker:
                for _ in range(3):
                    window._apply_action_gate()
                worker.assert_not_called()
                card.check.click()
                settle(window)
                worker.assert_called_once()
                self.assertEqual(card.compact_badge.accessibleName(), "来源未知")
                self.assertTrue(card.compact_badge.isVisible())
                self.assertFalse(card.fields.isVisible())
                self.assertTrue(card.check.isEnabled())

