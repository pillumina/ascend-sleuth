# -*- coding: utf-8 -*-
"""配置页的读、校验、保存与生效值合并。

合并规则不在这里发明：参数默认值取 ``LoopSpec.params``，recipe 取
``evolve.recipes``，全局配置走 ``sleuth_config`` + ``load_config_policy``，覆盖值
按 ``loop init`` 的同一顺序落在最上层。本模块只把每一层的来源记下来给界面显示。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .context import Workspace, WorkspaceError, dump_yaml, read_text, sha256_text, write_text_atomic


def _error_payload(exc: Exception) -> Dict[str, Any]:
    return {"ok": False, "errors": [str(exc)], "warnings": []}


def global_config(ws: Workspace) -> Dict[str, Any]:
    path = ws.global_config_path
    exists = path.is_file()
    text = read_text(path) if exists else ""
    return {
        "path": ws.rel(path),
        "absolute": str(path),
        "exists": exists,
        "sha256": sha256_text(text),
        "text": text,
    }


def validate_global_text(ws: Workspace, text: str) -> Dict[str, Any]:
    import sleuth_config as SC
    from ..policy import PolicyError, load_config_policy

    errors: List[str] = []
    warnings: List[str] = []
    summary: Dict[str, Any] = {}
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [f"YAML 语法错误：{exc}"], "warnings": []}
    if not isinstance(raw, dict):
        return {"ok": False, "errors": ["配置根节点必须是映射"], "warnings": []}
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".yaml", prefix="sleuth-config-", delete=False, encoding="utf-8")
    try:
        handle.write(text)
        handle.close()
        try:
            config = SC.load_config(ws.root, Path(handle.name))
            policy = load_config_policy(config)
        except (SC.ConfigError, PolicyError) as exc:
            errors.append(str(exc))
            return {"ok": False, "errors": errors, "warnings": warnings}
        summary = {
            "role": config.get("evolution", {}).get("role"),
            "store": config.get("evolution", {}).get("store"),
            "recipe": (policy.get("experiment") or {}).get("recipe", ""),
            "loop": (policy.get("experiment") or {}).get("loop", ""),
            "pipeline": config.get("evolution", {}).get("pipeline", ""),
            "autonomy": (policy.get("autonomy") or {}).get("default"),
            "primaryMetric": (policy.get("objective") or {}).get("primary"),
            "primaryCost": (policy.get("cost") or {}).get("primary_dimension"),
            "decisionAlpha": (policy.get("decision") or {}).get("alpha"),
            "samples": policy.get("samples") or {},
        }
        if not config.get("deployment", {}).get("name"):
            warnings.append("deployment.name 为空；记录来源会用检出目录名。")
    finally:
        try:
            Path(handle.name).unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": not errors, "errors": errors, "warnings": warnings, "summary": summary}


def save_global_text(ws: Workspace, text: str, expected_sha: str = "") -> Dict[str, Any]:
    current = global_config(ws)
    if expected_sha and current["sha256"] != expected_sha:
        raise WorkspaceError(
            "E_CONFLICT",
            "配置在打开后被其他进程改过；先刷新再保存，避免覆盖别人的修改。",
            {"currentSha": current["sha256"], "expectedSha": expected_sha},
        )
    result = validate_global_text(ws, text)
    if not result["ok"]:
        return result
    if current["exists"]:
        backup = ws.backup(ws.global_config_path, current["text"], "sleuth.config.yaml")
        result["backup"] = ws.rel(backup)
    write_text_atomic(ws.global_config_path, text)
    result["saved"] = ws.rel(ws.global_config_path)
    result["sha256"] = sha256_text(text)
    return result


def _declared_config_files(descriptor) -> List[Dict[str, str]]:
    raw = descriptor.execution.get("configFiles") if isinstance(
        descriptor.execution, dict) else None
    if not isinstance(raw, list):
        return []
    files = []
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            files.append({"path": item["path"],
                          "label": str(item.get("label") or item["path"])})
    return files


def _declared_config_path(ws: Workspace, descriptor, wanted: str = "") -> Tuple[Dict[str, str], Path]:
    files = _declared_config_files(descriptor)
    if not files:
        raise WorkspaceError("E_NO_CONFIG",
                             f"算法 {descriptor.id} 没有声明可编辑的配置文件")
    chosen = files[0]
    if wanted:
        chosen = next((item for item in files if item["path"] == wanted), None)
        if chosen is None:
            raise WorkspaceError("E_NO_CONFIG", f"{wanted!r} 不在该算法声明的配置文件里")
    return chosen, ws.inside_root(chosen["path"])


def algorithm_config(ws: Workspace, algorithm_id: str, recipe: str = "",
                     config_file: str = "") -> Dict[str, Any]:
    descriptor = ws.algorithm(algorithm_id)
    recipes = ws.recipes()
    recipe_id = recipe or descriptor.recipe
    recipe_obj = recipes.get(recipe_id)
    if recipe_obj is None:
        files = _declared_config_files(descriptor)
        if files:
            chosen, path = _declared_config_path(ws, descriptor, config_file)
            text = read_text(path)
            return {
                "algorithm": descriptor.id,
                "path": ws.rel(path), "absolute": str(path), "exists": True,
                "sha256": sha256_text(text), "text": text,
                "configFile": True, "file": chosen["path"],
                "files": files, "options": [item["path"] for item in files],
                "recipe": "",
            }
        return {
            "algorithm": descriptor.id,
            "path": "", "text": "", "exists": False, "sha256": "",
            "recipe": recipe_id, "options": list(descriptor.recipe_options),
            "configFile": False,
            "error": (f"算法 {descriptor.id} 没有默认 recipe，也没有声明配置文件；"
                      f"当前声明可选 {list(descriptor.recipe_options)}"),
        }
    path = Path(recipe_obj.path)
    text = read_text(path)
    return {
        "algorithm": descriptor.id,
        "path": ws.rel(path),
        "absolute": str(path),
        "exists": True,
        "sha256": sha256_text(text),
        "text": text,
        "configFile": False,
        "recipe": recipe_obj.id,
        "loop": recipe_obj.loop,
        "options": list(descriptor.recipe_options),
    }


def validate_recipe_text(ws: Workspace, algorithm_id: str, text: str,
                         recipe_id: str = "") -> Dict[str, Any]:
    from ..recipes import RecipeError, load_recipes

    descriptor = ws.algorithm(algorithm_id)
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [f"YAML 语法错误：{exc}"], "warnings": []}
    if not isinstance(raw, dict):
        return {"ok": False, "errors": ["recipe 根节点必须是映射"], "warnings": []}
    name = str(raw.get("id") or recipe_id or descriptor.recipe or "draft")
    loop = raw.get("loop")
    errors: List[str] = []
    warnings: List[str] = []
    if descriptor.loop and loop and loop != descriptor.loop:
        errors.append(
            f"这个文件声明的 loop 是 {loop!r}，与当前算法 {descriptor.id!r} 的 "
            f"{descriptor.loop!r} 不一致；改算法或改 loop。")
    with tempfile.TemporaryDirectory(prefix="rsi-recipe-") as temp:
        # 用公开的加载器在临时根里校验，避免跨模块调用私有 helper。
        root = Path(temp)
        directory = root / "config" / "rsi" / "recipes"
        directory.mkdir(parents=True)
        (directory / (name + ".yaml")).write_text(text, encoding="utf-8")
        try:
            recipe = load_recipes(root)[name]
        except (RecipeError, KeyError, ValueError) as exc:
            return {"ok": False, "errors": [str(exc)], "warnings": warnings}
    budget = dict(recipe.budget)
    loop_params = {}
    if recipe.loop:
        from ..loops import get_loop
        loop_params = dict(get_loop(recipe.loop).params)
        missing = [key for key in loop_params if key not in recipe.params]
        if missing:
            warnings.append(
                f"recipe 没有写 {missing}；生效值会回落到搜索循环默认值。")
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "recipe": recipe.to_dict(), "loopParams": loop_params, "budget": budget}


def save_recipe_text(ws: Workspace, algorithm_id: str, text: str,
                     expected_sha: str = "") -> Dict[str, Any]:
    descriptor = ws.algorithm(algorithm_id)
    current = algorithm_config(ws, algorithm_id)
    if not current["exists"]:
        raise WorkspaceError("E_NO_RECIPE", current.get("error") or "没有可编辑的 recipe")
    if expected_sha and current["sha256"] != expected_sha:
        raise WorkspaceError(
            "E_CONFLICT",
            "recipe 在打开后被其他进程改过；先刷新再保存。",
            {"currentSha": current["sha256"], "expectedSha": expected_sha},
        )
    result = validate_recipe_text(ws, algorithm_id, text, current["recipe"])
    if not result["ok"]:
        return result
    parsed = result.get("recipe") or {}
    if parsed.get("loop") and descriptor.loop and parsed["loop"] != descriptor.loop:
        return {"ok": False, "errors": ["recipe 的 loop 与算法不一致"], "warnings": []}
    path = Path(current["absolute"])
    backup = ws.backup(path, current["text"], Path(current["path"]).name)
    write_text_atomic(path, text)
    result.update({"saved": current["path"], "backup": ws.rel(backup),
                   "sha256": sha256_text(text)})
    return result


def validate_config_file(ws: Workspace, algorithm_id: str, text: str,
                         config_file: str = "") -> Dict[str, Any]:
    """声明式配置文件的校验：YAML/JSON 语法与根节点；语义由算法入口再校验。"""
    descriptor = ws.algorithm(algorithm_id)
    chosen, _path = _declared_config_path(ws, descriptor, config_file)
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [f"YAML/JSON 语法错误：{exc}"],
                "warnings": [], "file": chosen["path"]}
    if not isinstance(raw, dict):
        return {"ok": False, "errors": ["配置文件根节点必须是映射"],
                "warnings": [], "file": chosen["path"]}
    warnings = []
    if chosen["path"].endswith(".json"):
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return {"ok": False, "errors": [f"JSON 语法错误：{exc}"],
                    "warnings": [], "file": chosen["path"]}
    return {"ok": True, "errors": [], "warnings": warnings,
            "file": chosen["path"], "keys": sorted(raw),
            "summary": {key: raw[key] for key in sorted(raw)[:12]}}


def save_config_file(ws: Workspace, algorithm_id: str, text: str,
                     config_file: str = "", expected_sha: str = "") -> Dict[str, Any]:
    descriptor = ws.algorithm(algorithm_id)
    chosen, path = _declared_config_path(ws, descriptor, config_file)
    current = read_text(path)
    current_sha = sha256_text(current)
    if expected_sha and current_sha != expected_sha:
        raise WorkspaceError(
            "E_CONFLICT",
            "配置文件在打开后被其他进程改过；先刷新再保存。",
            {"currentSha": current_sha, "expectedSha": expected_sha},
        )
    result = validate_config_file(ws, algorithm_id, text, config_file)
    if not result["ok"]:
        return result
    backup = ws.backup(path, current, Path(chosen["path"]).name)
    write_text_atomic(path, text)
    result.update({"saved": ws.rel(path), "backup": ws.rel(backup),
                   "sha256": sha256_text(text)})
    return result


def _merge_layer(values: Dict[str, Dict[str, Any]], sources: Dict[str, str],
                 layer: Dict[str, Any], source: str) -> None:
    for key, value in (layer or {}).items():
        if value is None:
            continue
        values.setdefault(key, {})[source] = value
        sources[key] = source


def effective_config(ws: Workspace, algorithm_id: str, override: Optional[Dict[str, Any]] = None,
                     recipe: str = "", target: str = "", component: str = "") -> Dict[str, Any]:
    from ..loops import get_loop, param_errors

    descriptor = ws.algorithm(algorithm_id)
    override = override or {}
    if not isinstance(override, dict):
        raise WorkspaceError("E_ARGS", "override 必须是对象")
    errors: List[str] = []
    warnings: List[str] = []
    layers: Dict[str, Dict[str, Any]] = {}
    sources: Dict[str, str] = {}
    detail: List[Dict[str, Any]] = []

    recipe_obj = None
    if descriptor.family == "loop":
        spec = get_loop(descriptor.loop or "")
        _merge_layer(layers, sources, dict(spec.params),
                     f"搜索循环默认值 · {descriptor.loop}")
        chosen_recipe = recipe or descriptor.recipe
        recipes = ws.recipes()
        if chosen_recipe:
            recipe_obj = recipes.get(chosen_recipe)
            if recipe_obj is None:
                errors.append(f"recipe {chosen_recipe!r} 不在 config/rsi/recipes/")
            else:
                _merge_layer(layers, sources, dict(recipe_obj.params),
                             f"recipe · {chosen_recipe}")
        try:
            policy = ws.policy()
        except Exception as exc:  # 配置坏时仍要能看到覆盖值与错误
            policy = {}
            errors.append(f"全局策略读不出：{exc}")
        experiment = (policy.get("experiment") or {}) if policy else {}
        if not chosen_recipe:
            loop_defaults = (experiment.get("loops") or {}).get(descriptor.loop) or {}
            _merge_layer(layers, sources, dict(loop_defaults.get("params") or {}),
                         "sleuth.config.yaml · experiment.loops")
    else:
        declared = {param.name: param.default for param in descriptor.params
                    if param.default is not None}
        _merge_layer(layers, sources, declared, f"算法声明 · {descriptor.id}")
    _merge_layer(layers, sources, dict(override.get("params") or {}), "本次实验覆盖")

    params: Dict[str, Any] = {}
    for key, per_layer in layers.items():
        for source, value in per_layer.items():
            params[key] = value
            sources[key] = source
        detail.append({
            "key": key,
            "layers": [{"source": source, "value": value}
                       for source, value in per_layer.items()],
            "effective": per_layer[sources[key]],
            "source": sources[key],
        })

    if descriptor.family == "loop":
        spec = get_loop(descriptor.loop or "")
        problems = param_errors(spec, params)
        errors.extend(problems)
        unknown = set(params) - set(spec.params)
        if unknown:
            warnings.append(
                f"覆盖里有搜索循环未登记的参数：{sorted(unknown)}；运行入口会拒绝。")
        allowed = set(descriptor.targets) or set(spec.targets)
        if target and target not in allowed:
            errors.append(
                f"算法 {descriptor.id} 不支持 target {target!r}；可用：{sorted(allowed)}")

    budget: Dict[str, Any] = {}
    budget_sources: Dict[str, str] = {}
    budget_detail: List[Dict[str, Any]] = []
    budget_layers: Dict[str, Dict[str, Any]] = {}
    if recipe_obj is not None:
        _merge_layer(budget_layers, budget_sources, dict(recipe_obj.budget),
                     f"recipe · {recipe_obj.id}")
    elif descriptor.family == "loop":
        try:
            loop_defaults = ((ws.policy().get("experiment") or {}).get("loops") or {}).get(
                descriptor.loop) or {}
            _merge_layer(budget_layers, budget_sources,
                         dict(loop_defaults.get("budget") or {}),
                         "sleuth.config.yaml · experiment.loops")
        except Exception:
            pass
    elif descriptor.family == "policy":
        _merge_layer(budget_layers, budget_sources,
                     dict(descriptor.budget.defaults or {}),
                     f"算法声明 · {descriptor.id}")
    _merge_layer(budget_layers, budget_sources, dict(override.get("budget") or {}),
                 "本次实验覆盖")
    for key, per_layer in budget_layers.items():
        for source, value in per_layer.items():
            budget[key] = value
            budget_sources[key] = source
        budget_detail.append({
            "key": key,
            "layers": [{"source": source, "value": value}
                       for source, value in per_layer.items()],
            "effective": per_layer[budget_sources[key]],
            "source": budget_sources[key],
        })
    for key, value in budget.items():
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            errors.append(f"预算 {key} 必须是正整数或 null")

    target_info: Dict[str, Any] = {}
    if target:
        from ..evaluations.registry import get_eval_profile
        from ..targets.registry import TARGETS
        spec = TARGETS.get(target)
        if spec is None:
            errors.append(f"未知 target {target!r}")
        else:
            profile = get_eval_profile(spec.eval_profile_id)
            target_info = {
                "id": spec.id,
                "changeSurface": spec.change_surface,
                "evalProfile": profile.id,
                "evalReady": bool(profile.implemented),
                "authority": spec.authority,
                "allowedPaths": list(spec.allowed_paths),
                "forbiddenPaths": list(spec.forbidden_paths),
                "requiredChecks": list(spec.required_checks),
            }
            if target not in descriptor.targets:
                errors.append(f"算法 {descriptor.id} 的 targets 里没有 {target!r}")

    policy_summary: Dict[str, Any] = {}
    try:
        policy = ws.policy()
        policy_summary = {
            "primaryMetric": (policy.get("objective") or {}).get("primary"),
            "primaryCost": (policy.get("cost") or {}).get("primary_dimension"),
            "alpha": (policy.get("decision") or {}).get("alpha"),
            "fieldSamples": (policy.get("samples") or {}).get("field_eval"),
            "coreRegression": (policy.get("samples") or {}).get("core_regression"),
            "autonomy": (policy.get("autonomy") or {}).get("default"),
            "hardConstraints": (policy.get("objective") or {}).get("hard_constraints"),
        }
    except Exception as exc:
        errors.append(f"全局策略校验失败：{exc}")

    return {
        "schema": "rsi-effective-config-v1",
        "algorithm": descriptor.to_dict(),
        "recipe": recipe_obj.to_dict() if recipe_obj is not None else None,
        "params": params,
        "paramDetail": detail,
        "budget": budget,
        "budgetDetail": budget_detail,
        "target": target_info,
        "component": component,
        "policy": policy_summary,
        "validation": {"ok": not errors, "errors": errors, "warnings": warnings},
        "diff": _diff_rows(detail, budget_detail),
    }


def _diff_rows(param_detail: List[Dict[str, Any]],
               budget_detail: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for item in param_detail + budget_detail:
        layers = item["layers"]
        changed = len({yaml_key(value) for _source, value in
                       ((layer["source"], layer["value"]) for layer in layers)}) > 1
        rows.append({
            "key": item["key"],
            "levels": layers,
            "effective": item["effective"],
            "source": item["source"],
            "changed": changed,
        })
    return rows


def yaml_key(value: Any) -> str:
    return dump_yaml(value).strip()
