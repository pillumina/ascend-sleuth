# -*- coding: utf-8 -*-
"""工作区的接口实现：HTTP 层只做路由，数据整理都在这里。

所有函数接收 ``Workspace`` 与一份 JSON payload，返回可序列化对象；错误由
``WorkspaceError`` 带 code 抛出，服务层转成 ``{ok:false,error}``。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .context import Workspace, WorkspaceError
from . import compare as compare_mod
from . import config as config_mod
from .dataset import inspect_dataset
from .datasets import (algorithm_data_flow, inspect_datasets, preview_dataset,
                       read_dataset_file)
from .changes import build_view, diff_view, node_detail
from .delivery import delivery_for, link_delivery, refresh_delivery
from . import package_lifecycle as lifecycle
from . import package_migrate as migration
from .pipeline import inspect_pipeline
from .materials import material_status
from .package import build_package, record_result
from .protocol import build_protocol
from .seeds import (head_rev, inspect_seed, list_candidates, list_target_files,
                    list_regions)


def _required(payload: Dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceError("E_ARGS", f"{key} 必填")
    return value.strip()


def api_bootstrap(ws: Workspace) -> Dict[str, Any]:
    algorithms, warnings = ws.algorithms()
    try:
        recipes = ws.recipes()
    except Exception as exc:
        recipes = {}
        warnings = list(warnings) + [f"recipe 读不出：{exc}"]

    samples: List[Dict[str, Any]] = []
    sample_warning = ""
    try:
        for sample in ws.samples():
            payload = sample.to_dict()
            expected = payload.get("expected") or {}
            samples.append({
                "id": sample.id, "status": sample.status, "origin": sample.origin,
                "purpose": sample.purpose, "objectType": sample.object_type,
                "source": sample.source,
                "title": str((sample.input or {}).get("title")
                             or (sample.input or {}).get("phenomenon")
                             or "")[:160],
                "hasGroundTruth": bool(str(expected.get("resolution") or "").strip()),
                "confidence": str(expected.get("confidence")
                                  or (sample.provenance or {}).get("confidence") or ""),
                "nonDiagnostic": bool(sample.non_diagnostic),
            })
    except Exception as exc:
        sample_warning = f"样本库读不出：{exc}"

    targets = []
    from ..evaluations.registry import get_eval_profile
    from ..targets.registry import TARGETS
    for target_id, spec in sorted(TARGETS.items()):
        try:
            profile = get_eval_profile(spec.eval_profile_id)
            ready = bool(profile.implemented)
        except Exception:
            profile = None
            ready = False
        targets.append({
            "id": target_id,
            "description": spec.description,
            "changeSurface": spec.change_surface,
            "evalProfile": profile.id if profile else spec.eval_profile_id,
            "evalReady": ready,
            "authority": spec.authority,
            "allowedPaths": list(spec.allowed_paths),
            "forbiddenPaths": list(spec.forbidden_paths),
            "requiredChecks": list(spec.required_checks),
        })

    global_cfg = config_mod.global_config(ws)
    store_info: Dict[str, Any] = {"base": str(ws.base), "path": ""}
    try:
        store = ws.store()
        store_info["path"] = str(store.path)
        store_info["backend"] = str(getattr(store.config, "backend", ""))
        store_info["experiments"] = len(store.read(kind="experiment"))
    except Exception as exc:
        store_info["error"] = str(exc)

    policy_summary: Dict[str, Any] = {}
    try:
        policy = ws.policy()
        policy_summary = {
            "role": ws.config().get("evolution", {}).get("role"),
            "recipe": (policy.get("experiment") or {}).get("recipe", ""),
            "loop": (policy.get("experiment") or {}).get("loop", ""),
            "autonomy": (policy.get("autonomy") or {}).get("default"),
            "primaryMetric": (policy.get("objective") or {}).get("primary"),
            "primaryCost": (policy.get("cost") or {}).get("primary_dimension"),
            "alpha": (policy.get("decision") or {}).get("alpha"),
            "fieldSamples": (policy.get("samples") or {}).get("field_eval"),
        }
    except Exception as exc:
        warnings = list(warnings) + [f"全局策略读不出：{exc}"]

    return {
        "schema": "rsi-workspace-v1",
        "root": str(ws.root),
        "base": str(ws.base),
        "runtime": str(ws.runtime),
        "head": head_rev(ws),
        "algorithms": [item.to_dict() for item in algorithms],
        "targets": targets,
        "recipes": [
            {"id": recipe.id, "loop": recipe.loop, "path": recipe.path,
             "params": recipe.params, "budget": recipe.budget,
             "description": recipe.description, "useWhen": recipe.use_when}
            for recipe in recipes.values()
        ],
        "samples": samples,
        "sampleCounts": {
            "total": len(samples),
            "byRole": _count(samples, "purpose"),
            "byStatus": _count(samples, "status"),
        },
        "globalConfig": global_cfg,
        "store": store_info,
        "policy": policy_summary,
        "warnings": list(warnings) + ([sample_warning] if sample_warning else []),
        "notes": [
            "算法声明来自 loops 注册表、recipes 与 config/rsi/algorithms/；新增算法不需要改通用代码。",
            "样本与实验记录只读；工作区不写 knowledge/、postmortems/ 与 RSIStore 以外的地方。",
        ],
    }


def _count(rows: List[Dict[str, Any]], key: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for row in rows:
        value = str(row.get(key) or "")
        out[value] = out.get(value, 0) + 1
    return out


def api_global_config(ws: Workspace) -> Dict[str, Any]:
    return config_mod.global_config(ws)


def api_global_validate(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return config_mod.validate_global_text(ws, str(payload.get("text") or ""))


def api_global_save(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return config_mod.save_global_text(
        ws, str(payload.get("text") or ""), str(payload.get("expectedSha") or ""))


def api_algorithm_config(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return config_mod.algorithm_config(
        ws, _required(payload, "algorithm"), str(payload.get("recipe") or ""),
        str(payload.get("file") or ""))


def api_algorithm_validate(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    file = str(payload.get("file") or "")
    if file:
        return config_mod.validate_config_file(
            ws, _required(payload, "algorithm"), str(payload.get("text") or ""), file)
    return config_mod.validate_recipe_text(
        ws, _required(payload, "algorithm"), str(payload.get("text") or ""),
        str(payload.get("recipe") or ""))


def api_algorithm_save(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    file = str(payload.get("file") or "")
    if file:
        return config_mod.save_config_file(
            ws, _required(payload, "algorithm"), str(payload.get("text") or ""),
            file, str(payload.get("expectedSha") or ""))
    return config_mod.save_recipe_text(
        ws, _required(payload, "algorithm"), str(payload.get("text") or ""),
        str(payload.get("expectedSha") or ""))


def api_effective(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    override = payload.get("override") or {}
    if not isinstance(override, dict):
        raise WorkspaceError("E_ARGS", "override 必须是对象")
    return config_mod.effective_config(
        ws, _required(payload, "algorithm"), override=override,
        recipe=str(payload.get("recipe") or ""),
        target=str(payload.get("target") or ""),
        component=str(payload.get("component") or ""))


def api_materials(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    descriptor = ws.algorithm(_required(payload, "algorithm"))
    dataset = {"checks": [], "summary": {}}
    draft = {
        "algorithm": descriptor.id,
        "target": str(payload.get("target") or ""),
        "seed": payload.get("seed") or {},
        "samples": payload.get("samples") or {},
        "materials": payload.get("materials") or {},
    }
    return material_status(ws, descriptor, draft, dataset)


def api_seed_files(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"files": list_target_files(ws, str(payload.get("target") or ""))}


def api_seed_candidates(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"candidates": list_candidates(ws)}


def api_seed_regions(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"regions": list_regions(str(payload.get("target") or ""),
                                    str(payload.get("path") or ""))}


def api_seed_inspect(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    spec = payload.get("seed") or payload
    if not isinstance(spec, dict):
        raise WorkspaceError("E_ARGS", "seed 必须是对象")
    return inspect_seed(ws, spec)


def api_dataset(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    selection = payload.get("samples") or {}
    return inspect_dataset(ws, selection, target=str(payload.get("target") or ""),
                           algorithm=str(payload.get("algorithm") or ""))


def api_datasets(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return inspect_datasets(ws, str(payload.get("algorithm") or ""))


def api_dataset_preview(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return preview_dataset(ws, _required(payload, "source"))


def api_dataset_file(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return read_dataset_file(ws, _required(payload, "source"),
                             _required(payload, "path"))


def api_dataflow(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return algorithm_data_flow(ws, _required(payload, "algorithm"))


def api_pipeline(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return inspect_pipeline(ws, str(payload.get("algorithm") or ""))


def api_experiments_changes(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    experiment_id = str(payload.get("experiment") or "")
    view = build_view(ws, experiment_id)
    if experiment_id:
        try:
            view["experiment"] = compare_mod.experiment_detail(ws, experiment_id)["experiment"]
            view["recordPath"] = str(ws.store().path)
        except Exception:
            view["experiment"] = None
    return view


def api_changes_detail(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return node_detail(ws, _required(payload, "node"),
                       str(payload.get("experiment") or ""))


def api_changes_diff(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    against = str(payload.get("against") or "parent")
    mode = str(payload.get("mode") or "unified")
    return diff_view(ws, _required(payload, "node"), against=against, mode=mode,
                     experiment_id=str(payload.get("experiment") or ""))


def api_changes_delivery(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    node = _required(payload, "node")
    value = delivery_for(ws, node)
    snapshot = value.get("snapshot")
    if snapshot:
        from .delivery import consistency
        detail = node_detail(ws, node, str(payload.get("experiment") or ""))
        value["consistency"] = consistency(detail["node"], snapshot,
                                          value.get("link") or {})
    return value


def api_delivery_link(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    number = payload.get("number")
    if isinstance(number, str) and number.isdigit():
        number = int(number)
    return link_delivery(ws, _required(payload, "node"),
                         _required(payload, "repo"), number,
                         experiment_id=str(payload.get("experiment") or ""),
                         url=str(payload.get("url") or ""))


def api_delivery_refresh(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return refresh_delivery(ws, _required(payload, "node"),
                            fetch_contents=payload.get("fetchContents") is not False)


def api_packages(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.scan_packages(ws)


def api_package_detail(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.package_detail(ws, _required(payload, "package"))


def api_package_restore(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.restore_draft(ws, _required(payload, "package"))


def api_package_rerun(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.rerun_plan(ws, _required(payload, "package"))


def api_package_derive(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    changes = payload.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise WorkspaceError("E_ARGS", "派生需要 changes 对象")
    return lifecycle.build_derived(ws, _required(payload, "package"), changes)


def api_package_export(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.export_package(ws, _required(payload, "package"),
                                    _required(payload, "path"))


def api_package_import_directory(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.import_directory(ws, _required(payload, "path"))


def api_package_import(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return lifecycle.import_package(ws, _required(payload, "path"),
                                    root=payload.get("root"), base=payload.get("base"))


def api_package_migrate(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return migration.migrate(ws, _required(payload, "package"),
                             apply=bool(payload.get("apply")))


def api_protocol(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    algorithm = _required(payload, "algorithm")
    effective = config_mod.effective_config(
        ws, algorithm, override=payload.get("override") or {},
        recipe=str(payload.get("recipe") or ""),
        target=str(payload.get("target") or ""),
        component=str(payload.get("component") or ""))
    return build_protocol(ws, algorithm, str(payload.get("target") or ""),
                          str(payload.get("component") or ""), effective,
                          {**(payload.get("override") or {}),
                           "goal": payload.get("goal") or "",
                           "samples": payload.get("samples") or {}})


def api_package(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    draft = payload.get("draft")
    if not isinstance(draft, dict):
        raise WorkspaceError("E_ARGS", "draft 必须是对象")
    return build_package(ws, draft)


def api_experiments(ws: Workspace, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = payload or {}
    if payload.get("id"):
        return compare_mod.experiment_detail(ws, str(payload["id"]))
    return compare_mod.list_experiments(ws)


def api_compare(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    ids = payload.get("ids")
    if not isinstance(ids, list):
        raise WorkspaceError("E_ARGS", "ids 必须是列表")
    return compare_mod.compare(ws, ids, goal_variable=str(payload.get("goalVariable") or ""))


def api_draft(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    return compare_mod.draft_from_experiment(ws, _required(payload, "id"))


def api_drafts(ws: Workspace, payload: Dict[str, Any]) -> Dict[str, Any]:
    action = str(payload.get("action") or "list")
    if action == "list":
        return {"drafts": ws.load_drafts()}
    if action == "get":
        draft = ws.load_draft(_required(payload, "id"))
        if draft is None:
            raise WorkspaceError("E_NOT_FOUND", "没有这个草稿")
        return {"draft": draft}
    if action == "save":
        draft = payload.get("draft")
        if not isinstance(draft, dict):
            raise WorkspaceError("E_ARGS", "draft 必须是对象")
        return {"draft": ws.save_draft(draft)}
    if action == "delete":
        path = ws.runtime_path("drafts", _required(payload, "id") + ".json")
        path.unlink(missing_ok=True)
        return {"deleted": True}
    raise WorkspaceError("E_ARGS", "action 必须是 list/get/save/delete")


def api_compile(ws, payload):
    from .package import compile_design
    import copy
    draft = payload.get("draft")
    if not isinstance(draft, dict):
        raise WorkspaceError("E_ARGS", "draft 必须是对象")
    return compile_design(ws, copy.deepcopy(draft))
