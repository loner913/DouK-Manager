"""Read-only installation identity. No result here grants write permission."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime

from douk_manager.config import EngineLayout
from douk_manager.operation import OperationProgress, TaskCancelled
from .engine_update import EngineUpdateError, RollbackIntegrity


@dataclass(frozen=True)
class Build:
    number: int
    run: str
    commit: str
    archive: str
    inventory: str
    sizes: str
    count: int
    release: str
    summary: str

    @property
    def label(self):
        return f"#{self.number} · {self.commit[:7]}"


# Public Windows X64 builds. Archive digest and two canonical inventories
# are computed from the same verified ZIP. Never trust a filename or EXE alone.
BUILDS = (
    Build(2, "49444987285", "eb9430a6a66ca709b9e64928448d53494f953a32",
          "ff02078f7551b5c2a5acd16133c8c8ed3ffa4eb5e2c5b2a4d9ec2566e285a75d",
          "44811e3425d6e9a346c198db0ed9b60edf92dbab9a641bf13f57b334eb9efb26",
          "c6fc44ccaaa3e738b91f2560aa41cba68b823513ff34fe6fd46c8a85218bb04c",
          1398, "v5.8-custom-20261215", "筛选后再探测原画，减少重复请求"),
    Build(3, "50000640088", "cbfbba0f79a204dc2a7d404d262a2abde0287965",
          "db50081a9fa8ae410b1a0fc1c8336ea91c9f1d522beb7a6bfc52de3e01ffac80",
          "8d3c3abc486f0df518e17e49a2eddaa7b96bc5bff21e15a730a6df137bd3c0bb",
          "2348bbf95605b78e77795df4de4083ebb8edd501bbc70559f8c85877eca5a2ae",
          1399, "", "视频下载恢复候选版"),
    Build(4, "50468367104", "70cd4031e538669bef517493893ac5e124e322ec",
          "4cc3f298bc4a66e20b57d923926b700ad16076dfda3a38f42c00aab356b4bd2c",
          "9c16b9bf8afb3863a377a4775c070c68ae8affa1c3531cc39f0a336549f22c40",
          "9b9157fcb2d04e2d64211036a1e3b8bd141f98ca77880db57cb25fe4031ca43b",
          1399, "", "视频恢复与空尾页保护"),
    Build(5, "50504972057", "bbfd50018c63f3d2b9ef1da35044e316b70be99e",
          "4f0a73d0b7f82053049fb384b73416072ef36c4a3a7f96d7d8914fdf35277d5b",
          "f33c2a7552cbab8871c0b509d308f1fbdfcc750a00e8cb49685a7ad3546ebcf6",
          "3f864ac5738e1993227083f5d6d785afc062bfe9f1afc865bee67875cff57df3",
          1399, "", "首次空值有限兼容"),
    Build(6, "50512026778", "c4cf80bbecda562fd05245d8563dc4a1b50a9887",
          "5da96eb0b9b8b15e8d591fcdd2d6df91384c96c75b5fb4bccb7306ce7e8800d1",
          "7c4357a8ef96bdee1977f57f5f68cec126a581b99a8c21c2cec1f3976e52fdc1",
          "5f8ae1395bfafd6b9e9726ae047ced75d671057df8784cee94ffc24ea7bda7e8",
          1399, "v5.8-custom-20261219", "视频下载中断后恢复，兼容首次作品列表为空的情况"),
    Build(9, "48489969659", "243ccfaaa46f3180f13e6cddf136228c3fe9f0bf",
          "552bbe8ed34412cac159ecee5363918da9d2bc8b62983d695ecbec6738ca2a59",
          "b03951fed98926cf5c468d5d985e51a0efcbc8f057f45d36e2a6a98acb2cd4fa",
          "67ea0776f01ce38d1852dc15360192ba014bb4d531641fe4af8ac63331513969",
          1403, "v5.8-custom-20261210", "批次休息和账号信息预取"),
)


def fingerprint(mapping):
    raw = json.dumps(mapping, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def unique(field, value):
    matches = [b for b in BUILDS if getattr(b, field) == value]
    return matches[0] if len(matches) == 1 else None


def archive_build(digest):
    return unique("archive", str(digest).lower())


def target_build(point):
    # The archive in update-manifest is the incoming build, not this point.
    entries = getattr(point, "stored_fingerprints", None)
    if entries and point.integrity is RollbackIntegrity.OK:
        return unique("inventory", fingerprint(entries))
    return None


def entry_files(entries):
    files = {}
    for name, entry in entries.items():
        if entry["kind"] == "file":
            files[name] = entry["sha256"]
        else:
            for child, digest in entry["files"].items():
                files[f"{name}/{child}"] = digest
    return files


@dataclass(frozen=True)
class Verification:
    state: str
    message: str
    build: Build | None = None
    count: int = 0
    checked: str = ""
    installed: str = ""
    events: tuple[str, ...] = ()


def _audit(service, context):
    if service.paths.engine_layout is not EngineLayout.SIBLING_VOLUME:
        return Verification("来源未知", "旧布局没有可信的整套程序登记。更新与回退沿用原检查。")
    record = service.sibling_ownership_path
    for path in (service.paths.engine_root, service.paths.updates, record.parent, record):
        service._ordinary_stat(path)
    ownership = service._load_sibling_ownership()
    expected = ownership["entries"]
    total = len(entry_files(expected))
    actual, sizes = {}, {}

    def observed(path, size):
        sizes[path.relative_to(service.paths.engine_root).as_posix()] = size
        if context:
            context.report_progress(OperationProgress(
                "engine_verification", "核对程序文件", len(sizes), total
            ))

    for name, wanted in expected.items():
        service._raise_if_cancelled(context)
        path = service._find_entry(service.paths.engine_root, name)
        if path is None:
            return Verification("文件有变化", f"缺少登记的程序项 {name}")
        actual[name] = service._program_fingerprint(path, context=context, observed=observed)
        if actual[name] != wanted:
            return Verification("文件有变化", f"程序项 {name} 与登记不一致，请检查安装目录。")
    if service._load_sibling_ownership() != ownership:
        return Verification("未核验", "登记在核验期间变化，请重新核验。")
    version = unique("inventory", fingerprint(actual))
    if version is None or archive_build(version.archive) != version:
        return Verification("来源未知", "程序与登记一致，无法唯一对应可信构建。", count=total)
    if version.sizes != fingerprint(sizes) or total != version.count:
        return Verification("文件有变化", "程序文件大小或数量与原包不一致。")
    return Verification("已核验", version.summary, version, total)


def history(service, context):
    """Read only transaction metadata. Never promote a consumed point to a target."""
    root = service.paths.updates
    service._ordinary_stat(root)
    events = []
    for folder, origin, manifest in service._ROLLBACK_ROOTS:
        parent = root / folder
        if not parent.exists():
            continue
        service._ordinary_stat(parent)
        for point in parent.iterdir():
            service._raise_if_cancelled(context)
            try:
                service._ordinary_stat(point)
                if not point.is_dir():
                    continue
                action = "更新" if origin.value == "ROLLBACK" else "回退"
                failed = point / ("update-failed.json" if action == "更新" else "rollback-failed.json")
                if failed.exists():
                    if service._ordinary_stat(failed).st_size > 2_000_000:
                        continue
                    data = json.loads(failed.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "restore_error" in data:
                        result = "恢复未完成" if data["restore_error"] else "恢复流程未报告错误"
                        events.append(f"{point.name}  {action}失败 · {result}")
                elif (service._ordinary_stat(point / manifest).st_size <= 2_000_000
                      and (point / manifest).is_file()
                      and not service._point_owns_program(point, manifest)):
                    events.append(f"{point.name}  {action}记录 · 无程序，仅记录")
            except (OSError, ValueError, EngineUpdateError):
                continue
    return tuple(sorted(events, reverse=True))


def verify(service, context=None):
    try:
        result = _audit(service, context)
    except TaskCancelled:
        raise
    except (OSError, EngineUpdateError, ValueError, KeyError, TypeError, AttributeError):
        result = Verification("未核验", "登记缺失、不可读取或无效，请检查路径和首次登记。")
    events, installed = (), ""
    try:
        events = history(service, context)
        if result.build:
            installed = installation_time(service, result.build)
    except (OSError, EngineUpdateError, ValueError, TypeError, KeyError):
        pass
    service._raise_if_cancelled(context)
    return replace(result, checked=datetime.now().isoformat(" ", timespec="seconds"),
                   events=events, installed=installed)


def _receipt_path(service):
    service._ordinary_stat(service.paths.updates)
    return service.paths.updates / ("installed-" + service.sibling_ownership_path.name)


def installation_time(service, build):
    path = _receipt_path(service)
    if service._ordinary_stat(path).st_size > 2048:
        return ""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and data.get("archive") == build.archive:
        return datetime.fromisoformat(data["time"]).isoformat(" ", timespec="seconds")
    return ""


def remember_install(service, result):
    """Best-effort timestamp, separate from authoritative ownership and backups."""
    from .json_store import write_json_atomic
    try:
        if result.layout is not EngineLayout.SIBLING_VOLUME:
            return
        if hasattr(result, "archive_sha256"):
            build = archive_build(result.archive_sha256)
        else:
            build = target_build(result.point)
        path = _receipt_path(service)
        if path.exists():
            service._ordinary_stat(path)
        write_json_atomic(path, {"archive": build.archive if build else "",
                                 "time": datetime.now().isoformat(timespec="seconds")})
    except Exception:
        # A display failure must not turn a completed transaction into a retry.
        return


@dataclass(frozen=True)
class Comparison:
    current: Build | None
    target: Build | None
    different: int | None = None
    same_exe: bool | None = None


def compare_preview(service, preview, context):
    """Bind both columns to this preflight. Never infer the target from the last ZIP."""
    if getattr(preview, "layout", None) is not EngineLayout.SIBLING_VOLUME:
        return preview
    try:
        current = _audit(service, context).build
        if hasattr(preview, "point"):
            target = target_build(preview.point)
            after = preview.point.stored_fingerprints
        else:
            target = archive_build(preview.archive_sha256)
            after = None
            if current and target:
                analysis = service._analyse(preview.archive, context=context)
                if analysis.preview.archive_sha256 != preview.archive_sha256:
                    return preview
                after = service._program_entries_from_archive(analysis, context=context)
        comparison = Comparison(current, target)
        if current and target and after:
            before = service._load_sibling_ownership()["entries"]
            if fingerprint(before) == current.inventory and fingerprint(after) == target.inventory:
                a, b = entry_files(before), entry_files(after)
                exe = service.paths.engine_exe.name
                changed = sum(a.get(k) != b.get(k) for k in a.keys() | b.keys())
                comparison = Comparison(current, target, changed, a[exe] == b[exe])
        return replace(preview, comparison=comparison)
    except TaskCancelled:
        raise
    except Exception:
        # Optional display evidence cannot change the original preflight decision.
        return preview

