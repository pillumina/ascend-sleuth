# -*- coding: utf-8 -*-
"""执行包生命周期：扫描、读取、恢复、派生、重跑与导出/导入。

只复用 ``package.py`` 的 build/verify 与 RSIStore；不新建持久化系统。原始包只读；
所有修改都先恢复成草稿，再由 build_package 生成新包。
"""

from __future__ import annotations

import hashlib
import copy
import re
import uuid
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .context import RUNTIME_DIRNAME, Workspace, WorkspaceError, sha256_text, write_text_atomic
from . import package as package_mod
from .integrity import exclusive, file_sha, digest, dependencies, execution_files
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
    if not package_mod.PACKAGE_ID_RE.fullmatch(str(package_id)):
        raise WorkspaceError("E_PACKAGE", "不合法或未发布的 Package ID")
    return ws.runtime_path("packages", package_id)


def _load(ws: Workspace, package_id: str) -> Dict[str, Any]:
    path = _package_dir(ws, package_id) / "package.yaml"
    if not path.is_file():
        raise WorkspaceError("E_NO_PACKAGE", f"执行包 {package_id!r} 不存在")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise WorkspaceError("E_PACKAGE", "执行包清单不是对象")
    if data.get("id") != package_id:
        raise WorkspaceError("E_PACKAGE", "请求 ID 与已发布执行包清单不一致")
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


def _run_plans(ws: Workspace, package_id: str) -> List[Dict[str, Any]]:
    rows = []
    root = ws.runtime_path("runs", "x").parent
    if root.is_dir():
        for item in sorted(root.glob("*/run.yaml")):
            try:
                data = yaml.safe_load(item.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                continue
            if data.get("parentPackageId") == package_id:
                rows.append({"runId": data.get("runId"), "status": data.get("status") or "prepared",
                             "createdAt": data.get("createdAt"),
                             "recordedEventId": data.get("recordedEventId"),
                             "path": str(item.parent)})
    return rows


def _readable_name(raw: Dict[str, Any], package_id: str) -> str:
    goal = " ".join(str(raw.get("goal") or "").split())
    algorithm = str((raw.get("algorithm") or {}).get("id") or "")
    return (str(raw.get("experimentName") or "").strip()
            or goal[:80] or algorithm or str(raw.get("draftId") or package_id))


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

    for rel, expected in (raw.get("files") or {}).items():
        path = (pkg_dir / rel).resolve()
        if not path.is_relative_to(pkg_dir.resolve()) or path.is_symlink():
            checks.append({"id": "files", "status": "inconsistent", "detail": "包文件路径越界"})
        elif not path.is_file() or file_sha(path) != expected:
            checks.append({"id": "files", "status": "inconsistent", "detail": "执行文件缺失或变化：" + rel})
    if raw.get("files") and set(execution_files(pkg_dir)) != set(raw["files"]):
        checks.append({"id": "files", "status": "inconsistent", "detail": "包包含清单外文件或缺文件"})
    if not raw.get("files"):
        checks.append({"id": "files", "status": "needs_rebind", "detail": "历史包没有执行文件摘要清单"})
    recorded_dependencies = (raw.get("snapshot") or {}).get("dependencies")
    if recorded_dependencies != dependencies(ws.root):
        checks.append({"id": "dependencies", "status": "needs_rebind", "detail": "代码或评测依赖已变化/未记录"})
    seed = raw.get("seed") or {}
    seed_path = pkg_dir / "seed" / "seed.json"
    if seed_path.is_file():
        try:
            meta = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
            candidate = meta.get("file")
            candidate_path = (pkg_dir / str(candidate or "")).resolve()
            if not candidate_path.is_relative_to(pkg_dir.resolve()):
                raise ValueError("Seed path outside package")
            content = candidate_path.read_bytes() if candidate else b""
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

    evaluator = (raw.get("snapshot") or {}).get("evaluatorSha")
    if isinstance(evaluator, dict) and evaluator.get("sha256"):
        current = package_mod._evaluator_binding(
            ws, {"target": {"evalProfile": evaluator.get("profile")}})
        if current.get("sha256") == evaluator.get("sha256"):
            checks.append({"id": "evaluator", "status": "ok",
                           "detail": f"evaluator 摘要一致：{evaluator.get('profile')}"})
        else:
            checks.append({"id": "evaluator", "status": "needs_rebind",
                           "detail": "Evaluator/Gate 源码已变化"})
    else:
        checks.append({"id": "evaluator", "status": "needs_rebind",
                       "detail": "包内没有 evaluator 摘要，不能宣称完全可复现"})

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
        "experimentName": _readable_name(raw, package_id),
        "displayName": raw.get("displayName") or _readable_name(raw, package_id),
        "experimentKind": raw.get("experimentKind") or "unknown",
        "agentTaskPath": str(pkg_dir / "AGENT-TASK.md"),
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
        "runPlans": _run_plans(ws, package_id),
        "provenance": raw.get("provenance"),
        "immutable": True,
    }


def scan_packages(ws: Workspace) -> Dict[str, Any]:
    root = ws.runtime_path("packages", "x").parent
    rows = []
    if root.is_dir():
        for item in sorted(root.iterdir()):
            if (package_mod.PACKAGE_ID_RE.fullmatch(item.name) and item.is_dir()
                    and (item / "package.yaml").is_file()):
                try:
                    rows.append(inspect_package(ws, item.name))
                except Exception as exc:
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
        "experimentName": _readable_name(raw, package_id),
        "displayName": raw.get("displayName") or _readable_name(raw, package_id),
        "experimentKind": raw.get("experimentKind") or "unknown",
        "agentTaskPath": str(pkg_dir / "AGENT-TASK.md"),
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
    if inspect_package(ws, package_id)["integrity"]["status"] == "inconsistent":
        raise WorkspaceError("E_PACKAGE_TAMPERED", "历史包内容缺失或变化，不能从当前文件补历史")
    snapshot = raw.get("snapshot") or {}
    draft = copy.deepcopy(snapshot.get("draft") or {})
    spec = raw.get("experimentSpec") or {}
    if spec.get("arms"):
        arms = []
        for arm in spec["arms"]:
            arms.append({"name": arm.get("name"), "loop": arm.get("loop"),
                         "recipe": arm.get("recipe") or "",
                         "params": dict(arm.get("params") or {}),
                         "budget": dict(arm.get("budget") or {}),
                         "roles": dict(arm.get("roles") or {})})
        draft["arms"] = arms
        draft["primaryArm"] = spec.get("primary_arm") or ""
        draft["composition"] = spec.get("composition") or "parallel"
    restored_id = str(draft.get("id") or raw.get("draftId") or package_id) + "-restored"
    draft["id"] = (restored_id if package_mod.NAME_RE.fullmatch(restored_id)
                   else "restored-" + sha256_text(package_id)[:24])
    draft["experimentName"] = raw.get("experimentName") or draft.get("experimentName") or ""
    kind = raw.get("experimentKind") or draft.get("experimentKind")
    if not kind:
        task_path = _package_dir(ws, package_id) / "AGENT-TASK.md"
        kind = "functional" if task_path.is_file() and "--driver functional" in task_path.read_text(
            encoding="utf-8") else "unknown"
    draft["experimentKind"] = kind
    seed = dict(draft.get("seed") or {})
    seed_path = _package_dir(ws, package_id) / "seed"
    candidate = (_package_dir(ws, package_id) / str((raw.get("seed") or {}).get("file"))) if (raw.get("seed") or {}).get("file") else None
    if raw.get("seed") and (not candidate or not candidate.is_file()):
        raise WorkspaceError("E_FROZEN_SEED", "缺少冻结 Seed，不能恢复为活文件引用")
    if candidate and candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
        original = seed.get("path")
        seed = {"kind": "inline", "text": text,
                "target": seed.get("target") or draft.get("target"),
                "region": seed.get("region"),
                "originalPath": original,
                "originalRev": seed.get("rev"),
                "originalSelection": seed.get("selection"),
                "selection": None,
                "scope": seed.get("scope") or raw.get("seed", {}).get("scope"),
                "restoredFrom": str(original or "")}
        draft["seed"] = seed
    draft["seedSource"] = {
        "path": seed.get("path") or seed.get("originalPath"),
        "rev": seed.get("rev") or seed.get("originalRev"),
        "region": seed.get("region"),
        "selection": seed.get("selection"),
        "scope": seed.get("scope"),
        "target": draft.get("target"),
        "component": draft.get("component"),
        "mutationScope": (seed.get("scope") or {}).get("mutationScope"),
    }
    draft["mutationScope"] = copy.deepcopy(spec.get("mutation_scope") or {})
    draft["frozenEffective"] = copy.deepcopy(raw.get("effective") or {})
    policy_file = _package_dir(ws, package_id) / "config" / "policy.yaml"
    if policy_file.is_file():
        draft["frozenPolicy"] = yaml.safe_load(policy_file.read_text(encoding="utf-8"))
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
    draft = copy.deepcopy(restored["draft"])
    before = {}
    applied = []
    for path, value in (changes or {}).items():
        before[path] = _read_path(draft, str(path))
        _set_path(draft, str(path), value)
        applied.append({"path": path, "before": before[path], "after": value})
    draft["id"] = "derived-" + sha256_text(package_id + json.dumps(changes, sort_keys=True))[:24]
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


def _deep_diff(before: Any, after: Any, path: str = "") -> List[Dict[str, Any]]:
    if type(before) is not type(after) and not (
            isinstance(before, (int, float)) and isinstance(after, (int, float))):
        return [{"path": path or "$", "before": before, "after": after, "changed": True}]
    if isinstance(before, dict):
        rows = []
        for key in sorted(set(before) | set(after)):
            rows.extend(_deep_diff(before.get(key), after.get(key),
                                   f"{path}.{key}".lstrip(".")))
        return rows
    if isinstance(before, list):
        rows = []
        for index in range(max(len(before), len(after))):
            old = before[index] if index < len(before) else None
            new = after[index] if index < len(after) else None
            rows.extend(_deep_diff(old, new, f"{path}.{index}".lstrip(".")))
        return rows
    if before != after:
        return [{"path": path or "$", "before": before, "after": after, "changed": True}]
    return []


def build_derived(ws: Workspace, package_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    raw = _load(ws, package_id)
    if inspect_package(ws, package_id)["integrity"]["status"] != "reproducible":
        raise WorkspaceError("E_PACKAGE_NOT_RUNNABLE", "父包需要重新绑定，拒绝隐式改变派生条件")
    derived = derive_draft(ws, package_id, changes)
    # 冻结原包的有效配置与样本条件，派生不重新读当前工作区默认值。
    if isinstance(raw.get("effective"), dict):
        frozen = json.loads(json.dumps(raw["effective"]))
        for path, value in (changes or {}).items():
            if path == "override.seed":
                frozen["randomSeed"] = value
                for arm in derived["draft"].get("arms") or []:
                    if "seed" in arm.get("params", {}):
                        arm["params"]["seed"] = value
            elif path.startswith("override.params."):
                frozen.setdefault("params", {})[path.rsplit(".", 1)[-1]] = value
                for arm in derived["draft"].get("arms") or []:
                    if arm["name"] == derived["draft"].get("primaryArm") or len(derived["draft"]["arms"]) == 1:
                        arm.setdefault("params", {})[path.rsplit(".", 1)[-1]] = value
            elif path.startswith("override.budget."):
                frozen.setdefault("budget", {})[path.rsplit(".", 1)[-1]] = value
                for arm in derived["draft"].get("arms") or []:
                    if arm["name"] == derived["draft"].get("primaryArm"):
                        arm.setdefault("budget", {})[path.rsplit(".", 1)[-1]] = value
        derived["draft"]["frozenEffective"] = frozen
    changed = [item for item in _deep_diff(
        derive_draft(ws, package_id, {})["draft"], derived["draft"])
        if item["path"] not in ("id", "frozenEffective", "seedSource")
        and not item["path"].startswith(("seedSource.", "sourcePackage."))]
    provenance = {
        "parentPackageId": package_id,
        "parentPackageDigest": raw.get("digest"),
        "changedVariables": [item["path"] for item in changed],
        "changes": changed,
        "requestedChanges": changes,
        "derivedAt": _now(),
    }
    built = package_mod.build_package(ws, derived["draft"], provenance=provenance)
    return {"schema": SCHEMA, **built, "provenance": provenance,
            "draftDiff": derived["draftDiff"], "source": derived["source"]}


def rerun_plan(ws: Workspace, package_id: str) -> Dict[str, Any]:
    info = inspect_package(ws, package_id)
    if info["integrity"]["status"] != "reproducible":
        raise WorkspaceError("E_PACKAGE_NOT_RUNNABLE",
                             "执行包完整性/准备状态不允许重跑：" +
                             info["integrity"]["status"])
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    run_id = f"R-{stamp}-{uuid.uuid4().hex[:12]}"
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
            "status": "prepared",
            "packagePath": str(target), "originalPackagePath": str(source),
            "functional": False}
    (target / "run.yaml").write_text(yaml.safe_dump(meta, allow_unicode=True,
                                                    sort_keys=False), encoding="utf-8")
    task = ""
    if (source / "AGENT-TASK.md").is_file():
        task = (source / "AGENT-TASK.md").read_text(encoding="utf-8").replace(
            source.as_posix(), target.as_posix()).replace(str(source), str(target))
        task = (f'python scripts/rsi_workspace.py run --run {run_id} '
                f'--driver functional --root "{ws.root}" --base "{ws.base}"\n'
                '确定性功能验证；不代表模型效果，不产生发布授权。\n')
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


def import_directory(ws: Workspace, source_dir: str) -> Dict[str, Any]:
    """把一个包含 package.yaml 的本地目录纳入统一 packages 存储。

    不改清单内容，因此 Package ID、摘要和历史绑定保持不变；只拒绝符号链接、
    清单外路径和摘要不一致，复制后仍由 inspect_package 判断是否可复现。
    """
    source = Path(source_dir).expanduser().absolute()
    if source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction()):
        raise WorkspaceError("E_SYMLINK", "导入源不能是符号链接或目录联接")
    source = source.resolve()
    manifest_path = source / "package.yaml"
    if not source.is_dir() or not manifest_path.is_file():
        raise WorkspaceError("E_NO_PACKAGE", "目录不存在或缺少 package.yaml")
    # Walk without following links, including Windows junctions.
    import os
    total = 0
    for directory, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            item = Path(directory) / name
            if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                raise WorkspaceError("E_SYMLINK", "目录包含符号链接或目录联接")
            if item.is_file():
                size = item.stat().st_size
                total += size
                if size > 20 * 1024 * 1024 or total > 200 * 1024 * 1024:
                    raise WorkspaceError("E_EXPORT", "目录包超过导入大小限制")
    manifest_bytes = manifest_path.read_bytes()
    raw = yaml.safe_load(manifest_bytes.decode("utf-8"))
    if not isinstance(raw, dict):
        raise WorkspaceError("E_PACKAGE", "package.yaml 不是对象")
    claimed = str(raw.get("digest") or "")
    if not claimed or claimed != _manifest_digest(raw):
        raise WorkspaceError("E_PACKAGE_TAMPERED", "目录包清单摘要与内容不一致")
    package_id = str(raw.get("id") or "")
    target = _package_dir(ws, package_id)
    expected = raw.get("files")
    if not isinstance(expected, dict) or execution_files(source) != expected:
        raise WorkspaceError("E_PACKAGE_TAMPERED", "目录包内容与文件清单不一致")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(".import-" + uuid.uuid4().hex)
    try:
        shutil.copytree(source, staging, symlinks=True)
        if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
               for p in staging.rglob("*")):
            raise WorkspaceError("E_SYMLINK", "复制期间出现链接")
        if (execution_files(staging) != expected or
                (staging / "package.yaml").read_bytes() != manifest_bytes):
            raise WorkspaceError("E_PACKAGE_TAMPERED", "复制期间目录包发生变化")
        with exclusive(ws.runtime_path("locks", "package.lock")):
            if target.exists():
                existing = _load(ws, package_id)
                if existing.get("digest") != claimed or execution_files(target) != expected:
                    raise WorkspaceError("E_PACKAGE_EXISTS", "同名包已存在但内容不一致")
                reused = True
            else:
                staging.rename(target)
                reused = False
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {"schema": SCHEMA, "packageId": package_id, "path": str(target),
            "reused": reused, "integrity": inspect_package(ws, package_id)["integrity"],
            "note": "目录包已复制；原目录与包身份不变。"}


def import_package(ws: Workspace, archive_path: str,
                   root: Optional[str] = None, base: Optional[str] = None) -> Dict[str, Any]:
    source = Path(archive_path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() != ".zip":
        raise WorkspaceError("E_ARGS", "导入源必须是 .zip")
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        if len(names) != len({name.casefold() for name in names}):
            raise WorkspaceError("E_EXPORT", "压缩包含重复文件")
        total = sum(max(0, item.file_size) for item in infos)
        if total > 200 * 1024 * 1024:
            raise WorkspaceError("E_EXPORT", "压缩包解压后超过 200MB 限制")
        for item in infos:
            mode = (item.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise WorkspaceError("E_EXPORT", f"压缩包含符号链接：{item.filename}")
            if item.file_size > 20 * 1024 * 1024:
                raise WorkspaceError("E_EXPORT", f"单个文件超过 20MB：{item.filename}")
        names_set = set(names)
        if "export.yaml" not in names_set:
            raise WorkspaceError("E_EXPORT", "缺少 export.yaml")
        export = yaml.safe_load(archive.read("export.yaml").decode("utf-8")) or {}
        for name in names_set:
            win = PureWindowsPath(name)
            if (name.startswith("/") or ".." in Path(name).parts or "\\" in name
                    or win.drive or win.is_absolute() or ":" in name
                    or any(part.endswith((".", " ")) or
                           part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
                           for part in name.split("/"))):
                raise WorkspaceError("E_EXPORT", f"压缩包含不安全路径：{name}")
        allowed = {"export.yaml", *[str(item.get("path") or "")
                                    for item in export.get("files") or []]}
        for item in export.get("files") or []:
            name = str(item.get("path") or "")
            if name not in names:
                raise WorkspaceError("E_EXPORT", f"导出清单缺少文件：{name}")
            got = hashlib.sha256(archive.read(name)).hexdigest()
            if got != item.get("sha256"):
                raise WorkspaceError("E_EXPORT_TAMPERED", f"导出内容摘要不一致：{name}")
        for name in names_set - allowed:
            raise WorkspaceError("E_EXPORT", f"压缩包含清单外文件：{name}")
        target_root = Path(root).expanduser().resolve() if root else ws.root
        target_base = Path(base).expanduser().resolve() if base else ws.base
        manifest_bytes = archive.read("package.yaml")
        candidate_manifest = yaml.safe_load(manifest_bytes.decode("utf-8"))
        if not isinstance(candidate_manifest, dict) or not package_mod.PACKAGE_ID_RE.fullmatch(str(candidate_manifest.get("id") or "")):
            raise WorkspaceError("E_EXPORT", "不合法的 Package ID")
        if not candidate_manifest.get("digest") or _manifest_digest(candidate_manifest) != candidate_manifest["digest"]:
            raise WorkspaceError("E_PACKAGE_TAMPERED", "导入清单摘要无效")
        tmp = target_base / RUNTIME_DIRNAME / "packages" / (".import-" + uuid.uuid4().hex)
        tmp.parent.mkdir(parents=True, exist_ok=True)
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        for name in sorted(names_set & allowed):
            if name == "export.yaml":
                continue
            out = tmp / name
            try:
                out.resolve().relative_to(tmp.resolve())
            except ValueError as exc:
                raise WorkspaceError("E_EXPORT", f"解压路径越界：{name}") from exc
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
    raw["id"] = new_id = "imported-" + _manifest_digest(raw)[:24]
    raw["digest"] = _manifest_digest(raw)
    final = target_base / RUNTIME_DIRNAME / "packages" / new_id
    if not final.resolve().is_relative_to((target_base / RUNTIME_DIRNAME / "packages").resolve()):
        raise WorkspaceError("E_EXPORT", "导入目标越界")
    write_text_atomic(tmp / "package.yaml", yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
    with exclusive(target_base / RUNTIME_DIRNAME / "locks" / ("import-" + new_id + ".lock")):
        if final.exists():
            shutil.rmtree(tmp)
            raise WorkspaceError("E_PACKAGE_EXISTS", f"导入目标已存在：{new_id}")
        tmp.rename(final)
    return {"schema": SCHEMA, "packageId": new_id,
            "path": str(final), "remapped": {"root": str(target_root), "base": str(target_base)},
            "source": export, "integrity": inspect_package(Workspace(target_root, target_base), new_id)["integrity"],
            "note": "导入包按新路径重算清单摘要；仍可能因样本/代码变化需要重新绑定。"}
