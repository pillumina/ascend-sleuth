# -*- coding: utf-8 -*-
"""执行包生命周期：扫描、读取、恢复、派生、重跑与导出/导入。

只复用 ``package.py`` 的 build/verify 与 RSIStore；不新建持久化系统。原始包只读；
所有修改都先恢复成草稿，再由 build_package 生成新包。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .context import RUNTIME_DIRNAME, Workspace, WorkspaceError, sha256_text
from . import package as package_mod
from .seeds import head_rev

SCHEMA = "rsi-package-lifecycle-v1"
EXPORT_SCHEMA = "rsi-package-export-v1"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _manifest_digest(body: Dict[str, Any]) -> str:
    data = dict(body)
    data.pop("digest", None)
    return sha256_text(json.dumps(data, sort_keys=True, ensure_ascii=False))


def _package_dir(ws: Workspace, package_id: str) -> Path:
    return ws.runtime_path("packages", package_id)


def _load(ws: Workspace, package_id: str) -> Dict[str, Any]:
    path = _package_dir(ws, package_id) / "package.yaml"
    if not path.is_file():
        raise WorkspaceError("E_NO_PACKAGE", f"执行包 {package_id!r} 不存在")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise WorkspaceError("E_PACKAGE", "执行包清单不是对象")
    return data


def _sample_digest(ws: Workspace, sample_id: str) -> str:
    store = ws.sample_store()
    path = store.path_for(sample_id)
    if not path.is_file():
        path = store.core_path_for(sample_id)
    return sha256_text(path.read_text(encoding="utf-8")) if path.is_file() else ""


def _runs_for(ws: Workspace, package_id: str, pkg_digest: str) -> List[Dict[str, Any]]:
    runs = []
    try:
        events = ws.store().read(kind="experiment")
    except Exception:
        return runs
    for event in events:
        data = event.get("data") or {}
        experiment = data.get("experiment") or {}
        snapshot = experiment.get("proposal_snapshot") or {}
        binding = snapshot.get("binding") or {}
        if binding.get("packageId") == package_id or (
                binding.get("packageDigest") and binding.get("packageDigest") == pkg_digest):
            runs.append({
                "eventId": event.get("event_id"),
                "experimentId": event.get("experiment_id") or experiment.get("experimentId"),
                "runId": binding.get("runId") or "",
                "origin": binding.get("origin") or "",
                "at": event.get("at"),
                "decision": (data.get("conclusion") or {}).get("decision"),
            })
    return runs


def inspect_package(ws: Workspace, package_id: str) -> Dict[str, Any]:
    raw = _load(ws, package_id)
    claimed = str(raw.get("digest") or "")
    actual = _manifest_digest(raw)
    pkg_dir = _package_dir(ws, package_id)
    checks: List[Dict[str, Any]] = []
    if not claimed or claimed != actual:
        checks.append({"id": "manifest", "status": "inconsistent",
                       "detail": "package.yaml 摘要与内容不一致"})
    else:
        checks.append({"id": "manifest", "status": "ok", "detail": "package.yaml 摘要一致"})

    seed = raw.get("seed") or {}
    seed_path = pkg_dir / "seed" / "seed.json"
    if seed_path.is_file():
        try:
            meta = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
            candidate = meta.get("file")
            content = (pkg_dir / candidate).read_bytes() if candidate else b""
            got = hashlib.sha256(content).hexdigest()
            expected = seed.get("sha256") or seed.get("digest")
            if expected and got == expected:
                checks.append({"id": "seed", "status": "ok",
                               "detail": "seed 内容摘要与清单一致"})
            else:
                checks.append({"id": "seed", "status": "inconsistent",
                               "detail": "seed 内容与清单摘要不一致"})
        except Exception as exc:
            checks.append({"id": "seed", "status": "missing",
                           "detail": f"seed 元数据不可读：{exc}"})
    elif seed:
        checks.append({"id": "seed", "status": "missing", "detail": "seed/seed.json 缺失"})

    for item in (raw.get("snapshot", {}) or {}).get("config") or []:
        path = pkg_dir / "config" / Path(str(item.get("path") or "")).name
        if not path.is_file():
            checks.append({"id": "config", "status": "missing",
                           "detail": f"配置快照缺失：{item.get('path')}"})
        elif sha256_text(path.read_text(encoding="utf-8")) != item.get("sha256"):
            checks.append({"id": "config", "status": "inconsistent",
                           "detail": f"配置快照内容已变：{item.get('path')}"})
        else:
            checks.append({"id": "config", "status": "ok",
                           "detail": f"配置快照一致：{item.get('path')}"})

    for item in (raw.get("snapshot", {}) or {}).get("samples") or []:
        got = _sample_digest(ws, str(item.get("id") or ""))
        if not got:
            checks.append({"id": "samples", "status": "missing",
                           "detail": f"样本不存在：{item.get('id')}"})
        elif item.get("sha256") and got != item.get("sha256"):
            checks.append({"id": "samples", "status": "needs_rebind",
                           "detail": f"样本内容已变：{item.get('id')}"})
        else:
            checks.append({"id": "samples", "status": "ok",
                           "detail": f"样本一致：{item.get('id')}"})

    old_head = (raw.get("snapshot") or {}).get("head")
    current = head_rev(ws)
    if old_head and old_head != current:
        checks.append({"id": "code", "status": "needs_rebind",
                       "detail": "包生成时的 HEAD 与当前检出不同；代码入口可能已变"})
    elif old_head:
        checks.append({"id": "code", "status": "ok", "detail": "HEAD 一致"})

    if (raw.get("snapshot") or {}).get("evaluatorSha"):
        checks.append({"id": "evaluator", "status": "ok", "detail": "evaluator 摘要已记录"})
    else:
        checks.append({"id": "evaluator", "status": "unknown",
                       "detail": "包内没有 evaluator 摘要，无法核验当前评分器"})

    bad = [c for c in checks if c["status"] in ("inconsistent",)]
    rebind = [c for c in checks if c["status"] in ("missing", "needs_rebind")]
    if bad:
        status = "inconsistent"
    elif rebind:
        status = "needs_rebind"
    elif raw.get("ready") is False or raw.get("blocking"):
        status = "blocked"
    else:
        status = "reproducible"
    runs = _runs_for(ws, package_id, claimed)
    return {
        "schema": SCHEMA,
        "packageId": package_id,
        "path": str(pkg_dir),
        "relativePath": ws.rel(pkg_dir),
        "createdAt": raw.get("createdAt"),
        "algorithm": raw.get("algorithm"),
        "target": raw.get("target"),
        "component": raw.get("component"),
        "seed": raw.get("seed"),
        "arms": (raw.get("experimentSpec") or {}).get("arms") or [],
        "samples": raw.get("samples") or [],
        "ready": bool(raw.get("ready")),
        "blocking": raw.get("blocking") or [],
        "digest": claimed,
        "integrity": {"status": status, "checks": checks},
        "runs": runs,
        "runCount": len(runs),
        "provenance": raw.get("provenance"),
        "immutable": True,
    }


def scan_packages(ws: Workspace) -> Dict[str, Any]:
    root = ws.runtime_path("packages", "x").parent
    rows = []
    if root.is_dir():
        for item in sorted(root.iterdir()):
            if item.is_dir() and (item / "package.yaml").is_file():
                try:
                    rows.append(inspect_package(ws, item.name))
                except WorkspaceError as exc:
                    rows.append({"packageId": item.name, "path": str(item),
                                 "integrity": {"status": "inconsistent",
                                               "checks": [{"id": "package",
                                                           "status": "inconsistent",
                                                           "detail": str(exc)}]},
                                 "runs": []})
    return {"schema": SCHEMA, "root": str(root), "count": len(rows), "packages": rows}


def package_detail(ws: Workspace, package_id: str) -> Dict[str, Any]:
    info = inspect_package(ws, package_id)
    pkg_dir = _package_dir(ws, package_id)
    raw = _load(ws, package_id)
    files = []
    for path in sorted(pkg_dir.rglob("*")):
        if path.is_file():
            files.append({"path": path.relative_to(pkg_dir).as_posix(),
                          "bytes": path.stat().st_size})
    return {
        **info,
        "files": files,
        "conditions": raw.get("snapshot", {}).get("draft") or {},
        "experimentSpec": raw.get("experimentSpec"),
        "effective": raw.get("effective"),
        "protocol": raw.get("protocol"),
        "dataset": raw.get("dataset"),
        "materials": raw.get("materials"),
        "commands": raw.get("commands"),
        "agentTask": (pkg_dir / "AGENT-TASK.md").read_text(encoding="utf-8")
                     if (pkg_dir / "AGENT-TASK.md").is_file() else "",
    }


def restore_draft(ws: Workspace, package_id: str) -> Dict[str, Any]:
    raw = _load(ws, package_id)
    snapshot = raw.get("snapshot") or {}
    draft = dict(snapshot.get("draft") or {})
    spec = raw.get("experimentSpec") or {}
    if spec.get("arms"):
        arms = []
        for arm in spec["arms"]:
            arms.append({"name": arm.get("name"), "loop": arm.get("loop"),
                         "recipe": arm.get("recipe") or "",
                         "params": dict(arm.get("params") or {}),
                         "budget": dict(arm.get("budget") or {}),
                         "roles": dict(arm.get("roles") or {})})
        if not (len(arms) == 2 and {a["name"] for a in arms} == {"control", "candidate"}):
            draft["arms"] = arms
        draft["primaryArm"] = spec.get("primary_arm") or ""
        draft["composition"] = spec.get("composition") or "parallel"
    draft["id"] = str(draft.get("id") or raw.get("draftId") or package_id) + "-restored"
    seed = dict(draft.get("seed") or {})
    seed_path = _package_dir(ws, package_id) / "seed"
    candidate = next(iter(sorted(seed_path.glob("candidate.*"))), None) if seed_path.is_dir() else None
    if candidate and candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
        original = seed.get("path")
        if not original or not (ws.root / original).is_file():
            seed = {"kind": "inline", "text": text, "target": draft.get("target"),
                    "restoredFrom": str(original or "")}
            draft["seed"] = seed
    draft["sourcePackage"] = {
        "packageId": package_id, "packageDigest": raw.get("digest"),
        "restoredAt": _now(),
    }
    return {"schema": SCHEMA, "draft": draft, "source": draft["sourcePackage"],
            "integrity": inspect_package(ws, package_id)["integrity"],
            "warnings": ["这是新草稿；保存/生成会创建新包，不改原始包。"],
            "runs": _runs_for(ws, package_id, raw.get("digest") or "")}


def _set_path(target: Any, path: str, value: Any) -> None:
    parts = [part for part in path.split(".") if part]
    if not parts:
        raise WorkspaceError("E_ARGS", "changed variable path 为空")
    cur = target
    for part in parts[:-1]:
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.setdefault(part, {})
        else:
            raise WorkspaceError("E_ARGS", f"无法写入路径 {path}")
    last = parts[-1]
    if isinstance(cur, list):
        index = int(last)
        while len(cur) <= index:
            cur.append(None)
        cur[index] = value
    elif isinstance(cur, dict):
        cur[last] = value
    else:
        raise WorkspaceError("E_ARGS", f"无法写入路径 {path}")


def derive_draft(ws: Workspace, package_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    restored = restore_draft(ws, package_id)
    draft = restored["draft"]
    before = {}
    applied = []
    for path, value in (changes or {}).items():
        before[path] = _read_path(draft, str(path))
        _set_path(draft, str(path), value)
        applied.append({"path": path, "before": before[path], "after": value})
    draft["id"] = f"{package_id}-derived-{sha256_text(json.dumps(changes, sort_keys=True))[:8]}"
    return {"schema": SCHEMA, "draft": draft, "changes": applied,
            "source": restored["source"], "before": before,
            "draftDiff": _diff_paths(restored["draft"], draft, [c["path"] for c in applied])}


def _read_path(target: Any, path: str) -> Any:
    cur = target
    for part in [p for p in path.split(".") if p]:
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _diff_paths(before: Dict[str, Any], after: Dict[str, Any],
                paths: List[str]) -> List[Dict[str, Any]]:
    rows = []
    for path in paths:
        old = _read_path(before, path)
        new = _read_path(after, path)
        rows.append({"path": path, "before": old, "after": new,
                     "changed": old != new})
    return rows


def build_derived(ws: Workspace, package_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    derived = derive_draft(ws, package_id, changes)
    provenance = {
        "parentPackageId": package_id,
        "parentPackageDigest": _load(ws, package_id).get("digest"),
        "changedVariables": [item["path"] for item in derived["changes"]],
        "changes": derived["changes"],
        "derivedAt": _now(),
    }
    built = package_mod.build_package(ws, derived["draft"], provenance=provenance)
    return {"schema": SCHEMA, **built, "provenance": provenance,
            "draftDiff": derived["draftDiff"], "source": derived["source"]}


def rerun_plan(ws: Workspace, package_id: str) -> Dict[str, Any]:
    info = inspect_package(ws, package_id)
    if info["integrity"]["status"] in ("inconsistent", "blocked"):
        raise WorkspaceError("E_PACKAGE_NOT_RUNNABLE",
                             "执行包完整性/准备状态不允许重跑：" +
                             info["integrity"]["status"])
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    run_id = f"R-{package_id}-{stamp}"
    target = ws.runtime_path("runs", run_id)
    if target.exists():
        raise WorkspaceError("E_RUN_EXISTS", f"Run 目录已存在：{run_id}")
    source = _package_dir(ws, package_id)
    target.mkdir(parents=True)
    for item in source.iterdir():
        if item.name in ("state.json", "state.json.lock"):
            continue
        dest = target / item.name
        if item.is_dir():
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)
    meta = {"schema": SCHEMA, "runId": run_id, "parentPackageId": package_id,
            "parentPackageDigest": info["digest"], "createdAt": _now(),
            "packagePath": str(target), "originalPackagePath": str(source)}
    (target / "run.yaml").write_text(yaml.safe_dump(meta, allow_unicode=True,
                                                    sort_keys=False), encoding="utf-8")
    task = ""
    if (source / "AGENT-TASK.md").is_file():
        task = (source / "AGENT-TASK.md").read_text(encoding="utf-8").replace(
            str(source), str(target))
        (target / "RUN-TASK.md").write_text(task, encoding="utf-8")
    return {"schema": SCHEMA, **meta, "task": task,
            "note": "这是独立 Run 副本；原包不变。结果记录时用 runId 绑定。"}


def export_package(ws: Workspace, package_id: str, destination: str) -> Dict[str, Any]:
    info = inspect_package(ws, package_id)
    source = _package_dir(ws, package_id)
    dest = Path(destination).expanduser().resolve()
    if dest.suffix.lower() != ".zip":
        raise WorkspaceError("E_ARGS", "导出目标必须是 .zip")
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = []
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                rel = path.relative_to(source).as_posix()
                archive.write(path, rel)
                files.append({"path": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        export = {"schema": EXPORT_SCHEMA, "packageId": package_id,
                  "packageDigest": info["digest"], "createdAt": _now(),
                  "sourceRoot": str(ws.root), "sourceBase": str(ws.base),
                  "files": files}
        archive.writestr("export.yaml", yaml.safe_dump(export, allow_unicode=True,
                                                      sort_keys=False))
    return {"schema": EXPORT_SCHEMA, "path": str(dest), "packageId": package_id,
            "packageDigest": info["digest"], "files": len(files),
            "status": info["integrity"]["status"]}


def import_package(ws: Workspace, archive_path: str,
                   root: Optional[str] = None, base: Optional[str] = None) -> Dict[str, Any]:
    source = Path(archive_path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() != ".zip":
        raise WorkspaceError("E_ARGS", "导入源必须是 .zip")
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        if "export.yaml" not in names:
            raise WorkspaceError("E_EXPORT", "缺少 export.yaml")
        export = yaml.safe_load(archive.read("export.yaml").decode("utf-8")) or {}
        for name in names:
            if name.startswith("/") or ".." in Path(name).parts:
                raise WorkspaceError("E_EXPORT", f"压缩包含不安全路径：{name}")
        for item in export.get("files") or []:
            name = str(item.get("path") or "")
            if name not in names:
                raise WorkspaceError("E_EXPORT", f"导出清单缺少文件：{name}")
            got = hashlib.sha256(archive.read(name)).hexdigest()
            if got != item.get("sha256"):
                raise WorkspaceError("E_EXPORT_TAMPERED", f"导出内容摘要不一致：{name}")
        target_root = Path(root).expanduser().resolve() if root else ws.root
        target_base = Path(base).expanduser().resolve() if base else ws.base
        tmp = target_base / RUNTIME_DIRNAME / "packages" / (".import-" + source.stem)
        tmp.parent.mkdir(parents=True, exist_ok=True)
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        for name in names:
            if name == "export.yaml":
                continue
            out = tmp / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(archive.read(name))
    manifest_path = tmp / "package.yaml"
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    claimed = str(raw.pop("digest", ""))
    actual = _manifest_digest(raw)
    if claimed and claimed != actual:
        raise WorkspaceError("E_PACKAGE_TAMPERED", "导入包清单摘要不一致")
    # 路径重映射只改清单，不静默改内容；摘要重算后标记 imported。
    raw["root"] = str(target_root)
    raw["base"] = str(target_base)
    raw["importedFrom"] = {"archive": str(source), "packageId": export.get("packageId"),
                           "packageDigest": export.get("packageDigest"),
                           "sourceRoot": export.get("sourceRoot"),
                           "sourceBase": export.get("sourceBase")}
    raw["digest"] = _manifest_digest(raw)
    new_id = f"{raw.get('id')}-imported-{raw['digest'][:8]}"
    raw["id"] = new_id
    final = target_base / RUNTIME_DIRNAME / "packages" / new_id
    if final.exists():
        shutil.rmtree(tmp)
        raise WorkspaceError("E_PACKAGE_EXISTS", f"导入目标已存在：{new_id}")
    tmp.rename(final)
    (final / "package.yaml").write_text(yaml.safe_dump(raw, allow_unicode=True,
                                                       sort_keys=False), encoding="utf-8")
    return {"schema": SCHEMA, "packageId": new_id,
            "path": str(final), "remapped": {"root": str(target_root), "base": str(target_base)},
            "source": export, "integrity": inspect_package(ws, new_id)["integrity"],
            "note": "导入包按新路径重算清单摘要；仍可能因样本/代码变化需要重新绑定。"}
