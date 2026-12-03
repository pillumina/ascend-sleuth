# -*- coding: utf-8 -*-
"""算法适配层：发现当前检出里能跑的算法，并生成工作区需要的声明。

发现顺序：

1. ``evolve.loops.registry`` 的 ``LoopSpec`` 与 ``config/rsi/recipes/`` 的 recipe：
   这是权威的能力来源；没有声明文件时也按它生成一份保守描述。
2. ``config/rsi/algorithms/*.yaml`` 的声明文件：补参数含义、材料要求、预算口径与
   不支持的能力。同名条目按字段覆盖自动描述，不改注册表本身。

新增算法时，声明文件是算法侧唯一要加的东西；通用代码里没有按算法名的分支。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from .algorithm import (SCHEMA, AlgorithmSpecError, AlgorithmDescriptor, BudgetSpec,
                       MaterialSpec, ParamSpec, material_from_dict,
                       param_from_dict, param_type_of)

ROLE_MATERIALS: Dict[str, Dict[str, Any]] = {
    "train": {
        "label": "训练样本",
        "description": "驱动反思或改写的样本；不用于最终判定。",
        "format": "样本库里的 active 样本，或实验 spec 里列出的样本 id。",
        "prepare": ["从样本库选已有样本", "用 evolve.py sample new 新建候选并复核"],
        "validate": ["角色不能为空", "同一样本不能跨角色复用"],
        "reuse": ["eval/core/samples/", ".s2-replay/evolve/samples/"],
    },
    "dev": {
        "label": "开发样本",
        "description": "每批改动后全量复评的开发集；用来决定批次是否采纳。",
        "format": "与评估样本相同；与训练样本必须分开。",
        "prepare": ["从样本库选已有样本", "按来源或哈希切分训练/开发"],
        "validate": ["与训练样本无重叠", "数量满足 policy.samples 的最小样本数"],
        "reuse": ["eval/core/samples/"],
    },
    "eval": {
        "label": "评估样本",
        "description": "每个候选都要在同一组样本上评分；分数是选择与判定的读数来源。",
        "format": "样本库里的 active 样本，或实验 spec 的 samples.eval 列表。",
        "prepare": ["从样本库选已有样本", "确认 ground truth 来源与置信度"],
        "validate": ["样本 id 不重复", "每个样本有 expected.resolution"],
        "reuse": ["eval/core/samples/", ".s2-replay/evolve/samples/"],
    },
    "audit": {
        "label": "审计样本",
        "description": "留一效用审计使用的样本；不产出新候选。",
        "format": "样本库里的 active 样本，或实验 spec 的 samples.audit 列表。",
        "prepare": ["从样本库选已有样本"],
        "validate": ["每个审计单元至少覆盖一条样本"],
        "reuse": ["eval/core/samples/"],
    },
    "feedback": {
        "label": "反馈材料",
        "description": "运行期间产生的逐样本反馈与失败原因；不需要提前准备成数据集。",
        "format": "由评测动作回写的 score 与 feedback 文本。",
        "prepare": ["运行中产生"],
        "validate": ["每条反馈能定位到样本与候选"],
        "reuse": [],
    },
}

ROLE_ORDER = ("train", "dev", "eval", "audit", "feedback")

SEED_MATERIAL = {
    "label": "种子候选",
    "description": "定义起点候选；所有后续版本的父版本。与随机种子是两个不同的东西。",
    "format": "仓库文件、指定 git commit 的文件内容、已有候选（P-…/selected.py），或内联文本。",
    "prepare": ["选择当前目标文件", "选择历史 candidate 或 commit", "粘贴或上传文本"],
    "validate": ["内容非空", "能解析出稳定的内容摘要", "多文件种子要列出全部路径"],
    "reuse": ["skills/<name>/SKILL.md", ".s2-replay/evolve/*/selected.py",
              ".s2-replay/evolve/*/result.json"],
}

EVALUATOR_MATERIAL = {
    "label": "评测器",
    "description": "把候选在样本上转成可比较的分数；工作区只展示声明的评测面，不复刻评分逻辑。",
    "format": "由目标（TargetSpec.eval_profile）决定：arena / rubric / replay_trace / end_to_end。",
    "prepare": ["确认目标已登记评测面", "准备评测所需的样本角色"],
    "validate": ["评测面已实现（eval_ready=true）", "同一实验内所有臂用同一个评测面"],
    "reuse": ["scripts/evolve/evaluations/", "eval/"],
}

OPTIMIZER_MATERIAL = {
    "label": "优化模型与 worker 指令",
    "description": "驱动会话里的 worker 子代理执行反思、改写或合并；算法自己不调用模型。",
    "format": "worker 动作的参数由算法登记；模型由宿主会话或参数 optimizer_model 指定。",
    "prepare": ["确认宿主会话能起 worker 子代理", "需要固定模型时在算法参数里指定"],
    "validate": ["动作的 required 字段齐全", "每次 worker 调用计入 worker_calls 预算"],
    "reuse": [],
}

MATERIAL_ORDER = ("seed", "train", "dev", "eval", "audit", "evaluator",
                  "optimizer", "feedback")


def default_algorithms_dir(root: Any) -> Path:
    return Path(root) / "config" / "rsi" / "algorithms"


def _loop_materials(spec: Any) -> List[MaterialSpec]:
    materials: List[MaterialSpec] = []
    seed_state = "optional" if spec.kind == "audit" else "required"
    materials.append(MaterialSpec(
        id="seed", role="seed", state=seed_state,
        label=SEED_MATERIAL["label"], description=SEED_MATERIAL["description"],
        format=SEED_MATERIAL["format"], prepare=tuple(SEED_MATERIAL["prepare"]),
        checks=tuple(SEED_MATERIAL["validate"]), reuse=tuple(SEED_MATERIAL["reuse"]),
        missing_action="先选一个种子候选，否则没有可比较的起点。",
    ))
    for role in spec.required_roles:
        info = ROLE_MATERIALS.get(role)
        if info is None:
            continue
        materials.append(MaterialSpec(
            id=role, role=role, state="required",
            label=info["label"], description=info["description"],
            format=info["format"], prepare=tuple(info["prepare"]),
            checks=tuple(info["validate"]), reuse=tuple(info["reuse"]),
            missing_action="先用样本库或实验 spec 指定这一角色。",
        ))
    materials.append(MaterialSpec(
        id="evaluator", role="evaluator", state="required",
        label=EVALUATOR_MATERIAL["label"], description=EVALUATOR_MATERIAL["description"],
        format=EVALUATOR_MATERIAL["format"], prepare=tuple(EVALUATOR_MATERIAL["prepare"]),
        checks=tuple(EVALUATOR_MATERIAL["validate"]),
        reuse=tuple(EVALUATOR_MATERIAL["reuse"]),
        missing_action="评测面未实现时只能记录 exploratory 结论。",
    ))
    worker_actions = [action for action in spec.actions if action.actor == "worker"]
    if worker_actions:
        materials.append(MaterialSpec(
            id="optimizer", role="optimizer", state="required",
            label=OPTIMIZER_MATERIAL["label"],
            description=OPTIMIZER_MATERIAL["description"],
            format=OPTIMIZER_MATERIAL["format"],
            prepare=tuple(OPTIMIZER_MATERIAL["prepare"]),
            checks=tuple(OPTIMIZER_MATERIAL["validate"]),
            reuse=tuple(OPTIMIZER_MATERIAL["reuse"]),
            missing_action="没有 worker 时循环只能停在 evaluate 动作。",
        ))
    if "feedback" in spec.required_roles:
        info = ROLE_MATERIALS["feedback"]
        materials.append(MaterialSpec(
            id="feedback", role="feedback", state="generated",
            label=info["label"], description=info["description"],
            format=info["format"], prepare=tuple(info["prepare"]),
            checks=tuple(info["validate"]), reuse=tuple(info["reuse"]),
            missing_action="",
        ))
    order = {name: index for index, name in enumerate(MATERIAL_ORDER)}
    materials.sort(key=lambda item: order.get(item.id, 99))
    return materials


def _loop_params(spec: Any) -> List[ParamSpec]:
    return [ParamSpec(name=name, type=param_type_of(value), default=value,
                      description="由搜索循环登记；未写说明时按登记类型校验。")
            for name, value in spec.params.items()]


def _loop_budget(spec: Any) -> BudgetSpec:
    return BudgetSpec(
        defaults={},
        semantics={
            "target_runs": "目标执行次数：每个候选在一条样本上评一次算一次。不同算法的这个数不等价。",
            "worker_calls": "worker 调用次数：反思、改写或合并动作。",
            "tokens": "模型 token 消耗；由宿主会话回写，缺失时记未知。",
        },
        fairness="只比较相同算法、相同样本集与相同 target_runs 口径下的预算；不同算法按轮数比较没有意义。",
    )


def _loop_execution(spec: Any, recipe: str) -> Dict[str, Any]:
    entry = "python3 scripts/evolve.py loop init"
    if recipe:
        entry += " --recipe " + recipe
    else:
        entry += " --loop " + spec.id
    return {
        "family": "loop",
        "loop": spec.id,
        "recipe": recipe,
        "init": entry + " --state <state.json> --config <config.yaml>",
        "next": "python3 scripts/evolve.py loop next --state <state.json>",
        "apply": "python3 scripts/evolve.py loop apply --state <state.json> --score <0|1>",
        "result": "python3 scripts/evolve.py loop result --state <state.json>",
        "multiArm": ("python3 scripts/evolve.py experiment arms init --spec <spec.yaml> "
                     "--state <state.json>"),
        "actions": [action.to_dict() for action in spec.actions],
        "resume": spec.restore is not None,
        "stateSchema": spec.state_schema,
    }


def _loop_capabilities(spec: Any) -> Dict[str, Any]:
    return {
        "resume": spec.restore is not None,
        "stateSchema": spec.state_schema,
        "kind": spec.kind,
        "multiArm": spec.kind in ("search", "control"),
        "sequential": spec.kind != "audit",
        "perSampleScores": "binary",
        "runsWithoutModel": False,
        "budgetKinds": ["target_runs", "worker_calls", "tokens"],
    }


def _loop_unsupported(spec: Any) -> List[str]:
    items = ["协议不规定算法内部如何搜索；工作区只统一材料声明、参数与结果契约。"]
    if spec.kind == "audit":
        items.append("审计循环不产出新候选，不能作为对照臂的搜索臂。")
    if spec.restore is None:
        items.append("该循环没有登记状态恢复，中断后只能重新开始。")
    return items


def _param_overrides(raw_params: Any, where: str,
                     base: Sequence[ParamSpec]) -> Tuple[List[ParamSpec], List[str]]:
    """声明文件里的 param_docs 按名字覆盖；允许补算法新增参数。"""
    if raw_params is None:
        return list(base), []
    if not isinstance(raw_params, dict):
        raise AlgorithmSpecError(f"{where}: param_docs must be an object")
    by_name = {param.name: param for param in base}
    warnings: List[str] = []
    for name, raw in raw_params.items():
        if not isinstance(raw, dict):
            raise AlgorithmSpecError(f"{where}: param_docs.{name} must be an object")
        default = raw.get("default", by_name[name].default if name in by_name else None)
        spec = param_from_dict({**raw, "name": name}, f"{where}.param_docs.{name}",
                               default=default)
        by_name[name] = spec
        if name not in {param.name for param in base}:
            warnings.append(f"参数 {name} 不在搜索循环登记里，声明文件把它补成可调项。")
    return [by_name[name] for name in by_name], warnings


def _material_overrides(raw: Any, where: str,
                        base: Sequence[MaterialSpec]) -> Tuple[List[MaterialSpec], List[str]]:
    if raw is None:
        return list(base), []
    if not isinstance(raw, dict):
        raise AlgorithmSpecError(f"{where}: material_docs must be an object")
    by_id = {item.id: item for item in base}
    warnings: List[str] = []
    for material_id, patch in raw.items():
        if not isinstance(patch, dict):
            raise AlgorithmSpecError(f"{where}: material_docs.{material_id} must be an object")
        current = by_id.get(material_id)
        if current is None:
            fallback = (patch.get("label")
                        or ROLE_MATERIALS.get(material_id, {}).get("label")
                        or {"evaluator": EVALUATOR_MATERIAL["label"],
                            "optimizer": OPTIMIZER_MATERIAL["label"],
                            "seed": SEED_MATERIAL["label"]}.get(material_id))
            if not fallback:
                raise AlgorithmSpecError(
                    f"{where}: material_docs.{material_id} adds a material; label is required")
            current = MaterialSpec(id=material_id, label=str(fallback))
        merged = {
            "id": material_id, "label": patch.get("label", current.label),
            "state": patch.get("state", current.state),
            "description": patch.get("description", current.description),
            "format": patch.get("format", current.format),
            "fields": patch.get("fields", list(current.fields)),
            "prepare": patch.get("prepare", list(current.prepare)),
            "validate": patch.get("validate", list(current.checks)),
            "reuse": patch.get("reuse", list(current.reuse)),
            "missing_action": patch.get("missing_action", current.missing_action),
            "role": patch.get("role", current.role),
        }
        if "state" not in patch and "required" in patch:
            merged["state"] = "required" if patch["required"] else "optional"
        by_id[material_id] = material_from_dict(merged, f"{where}.material_docs.{material_id}")
        pass
    order = {name: index for index, name in enumerate(MATERIAL_ORDER)}
    return sorted(by_id.values(), key=lambda item: order.get(item.id, 99)), warnings


def _budget_from_dict(raw: Any, base: BudgetSpec, where: str) -> BudgetSpec:
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise AlgorithmSpecError(f"{where}: budget must be an object")
    defaults = dict(base.defaults)
    for key, value in (raw.get("defaults") or {}).items():
        defaults[str(key)] = value
    semantics = dict(base.semantics)
    for key, value in (raw.get("semantics") or {}).items():
        semantics[str(key)] = str(value)
    return BudgetSpec(kinds=base.kinds, defaults=defaults, semantics=semantics,
                      fairness=str(raw.get("fairness") or base.fairness))


def _descriptor_from_loop(spec: Any, recipe: str, path: str) -> AlgorithmDescriptor:
    return AlgorithmDescriptor(
        id=spec.id, title=spec.id,
        version=spec.version, family="loop", description=spec.description,
        loop=spec.id, recipe=recipe, targets=tuple(sorted(spec.targets)),
        kind=spec.kind, params=tuple(_loop_params(spec)),
        materials=tuple(_loop_materials(spec)), budget=_loop_budget(spec),
        execution=_loop_execution(spec, recipe),
        feedback={"produces": ["score", "feedback"] if spec.actions else [],
                  "consumes": ["sample_result"]},
        capabilities=_loop_capabilities(spec), unsupported=tuple(_loop_unsupported(spec)),
        source=path, declared=False,
    )


def _policy_materials(raw: Any) -> List[MaterialSpec]:
    if not isinstance(raw, list) or not raw:
        raise AlgorithmSpecError("policy family needs a non-empty materials list")
    materials = [material_from_dict(item, f"materials[{index}]")
                 for index, item in enumerate(raw)]
    order = {name: index for index, name in enumerate(MATERIAL_ORDER)}
    materials.sort(key=lambda item: order.get(item.id, 99))
    return materials


def discover_algorithms(root: Any) -> Tuple[List[AlgorithmDescriptor], List[str]]:
    """返回当前检出的算法声明与发现过程中的告警。单个坏文件不拖垮整张表。"""
    from ..loops.registry import LOOPS
    from ..recipes import RecipeError, load_recipes

    warnings: List[str] = []
    try:
        recipes = load_recipes(root)
    except RecipeError as exc:
        recipes = {}
        warnings.append(f"recipe 目录读不出：{exc}")

    by_loop: Dict[str, List[Any]] = {}
    for recipe in recipes.values():
        by_loop.setdefault(recipe.loop, []).append(recipe)

    descriptors: Dict[str, AlgorithmDescriptor] = {}
    for loop_id, spec in sorted(LOOPS.items()):
        loop_recipes = sorted(by_loop.get(loop_id, []), key=lambda item: item.id)
        recipe = loop_recipes[0].id if loop_recipes else ""
        descriptor = _descriptor_from_loop(
            spec, recipe, f"scripts/evolve/loops/registry.py:{loop_id}")
        descriptor.recipe_options = tuple(item.id for item in loop_recipes)
        descriptors[loop_id] = descriptor

    directory = default_algorithms_dir(root)
    if directory.is_dir():
        for path in sorted(directory.glob("*.yaml")):
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8"))
                descriptor = _descriptor_from_file(raw, path, descriptors, recipes)
            except (AlgorithmSpecError, yaml.YAMLError, OSError) as exc:
                warnings.append(f"{path.name}: {exc}")
                continue
            descriptors[descriptor.id] = descriptor
            for warning in descriptor.warnings:
                warnings.append(f"{path.name}: {warning}")

    result = []
    for descriptor in descriptors.values():
        try:
            descriptor.validate()
        except AlgorithmSpecError as exc:
            warnings.append(f"算法 {descriptor.id}: {exc}")
            continue
        result.append(descriptor)
    result.sort(key=lambda item: (item.family != "loop", item.id))
    return result, warnings


def _descriptor_from_file(raw: Any, path: Path,
                          known: Dict[str, AlgorithmDescriptor],
                          recipes: Dict[str, Any]) -> AlgorithmDescriptor:
    if not isinstance(raw, dict):
        raise AlgorithmSpecError("algorithm declaration must be an object")
    schema = raw.get("schema")
    if schema not in (None, SCHEMA):
        raise AlgorithmSpecError(f"schema must be {SCHEMA!r} or omitted")
    algorithm_id = str(raw.get("id") or path.stem)
    family = str(raw.get("family") or "loop")
    base = known.get(algorithm_id)
    warnings: List[str] = []

    if family == "loop":
        loop_id = str(raw.get("loop") or algorithm_id)
        from ..loops.registry import LOOPS
        spec = LOOPS.get(loop_id)
        if spec is None:
            raise AlgorithmSpecError(f"loop {loop_id!r} is not registered in this checkout")
        recipe = str(raw.get("recipe") or (base.recipe if base else ""))
        if recipe and recipe not in recipes:
            warnings.append(f"recipe {recipe!r} 不在 config/rsi/recipes/；请先选一个已有 recipe。")
            recipe = ""
        descriptor = _descriptor_from_loop(spec, recipe, str(path))
        descriptor.recipe_options = tuple(
            sorted(item.id for item in recipes.values() if item.loop == loop_id))
        descriptor.title = str(raw.get("title") or descriptor.title)
        descriptor.description = str(raw.get("description") or descriptor.description)
        params, param_warnings = _param_overrides(
            raw.get("param_docs"), str(path), descriptor.params)
        materials, material_warnings = _material_overrides(
            raw.get("material_docs"), str(path), descriptor.materials)
        warnings.extend(param_warnings + material_warnings)
        descriptor.params = tuple(params)
        descriptor.materials = tuple(materials)
        descriptor.budget = _budget_from_dict(raw.get("budget"), descriptor.budget, str(path))
        if raw.get("targets"):
            descriptor.targets = tuple(str(item) for item in raw["targets"])
        extra = raw.get("execution") or {}
        if not isinstance(extra, dict):
            raise AlgorithmSpecError("execution must be an object")
        descriptor.execution = {**descriptor.execution, **extra}
        if raw.get("feedback"):
            if not isinstance(raw["feedback"], dict):
                raise AlgorithmSpecError("feedback must be an object")
            descriptor.feedback = {**descriptor.feedback, **raw["feedback"]}
        if raw.get("capabilities"):
            if not isinstance(raw["capabilities"], dict):
                raise AlgorithmSpecError("capabilities must be an object")
            descriptor.capabilities = {**descriptor.capabilities, **raw["capabilities"]}
        if raw.get("unsupported"):
            if not isinstance(raw["unsupported"], list):
                raise AlgorithmSpecError("unsupported must be a list")
            descriptor.unsupported = tuple(
                dict.fromkeys(list(descriptor.unsupported)
                              + [str(item) for item in raw["unsupported"]]))
        descriptor.declared = True
        descriptor.source = str(path)
        descriptor.warnings = tuple(warnings)
        return descriptor

    if family != "policy":
        raise AlgorithmSpecError(f"family must be one of ['loop', 'policy'], got {family!r}")
    params = []
    for name, value in (raw.get("params") or {}).items():
        params.append(param_from_dict({**value, "name": name},
                                      f"{path}.params.{name}", value.get("default")))
    budget_raw = raw.get("budget") or {}
    budget = BudgetSpec(
        kinds=tuple(budget_raw.get("kinds") or ("target_runs", "worker_calls", "tokens")),
        defaults=dict(budget_raw.get("defaults") or {}),
        semantics=dict(budget_raw.get("semantics") or {}),
        fairness=str(budget_raw.get("fairness") or ""),
    )
    descriptor = AlgorithmDescriptor(
        id=algorithm_id,
        title=str(raw.get("title") or algorithm_id),
        version=str(raw.get("version") or ""),
        family="policy",
        description=str(raw.get("description") or ""),
        policy=str(raw.get("policy") or ""),
        targets=tuple(str(item) for item in (raw.get("targets") or [])),
        kind=str(raw.get("kind") or "search"),
        params=tuple(params),
        materials=tuple(_policy_materials(raw.get("materials"))),
        budget=budget,
        execution=dict(raw.get("execution") or {}),
        feedback=dict(raw.get("feedback") or {}),
        capabilities=dict(raw.get("capabilities") or {}),
        unsupported=tuple(str(item) for item in (raw.get("unsupported") or [])),
        source=str(path), declared=True, warnings=tuple(warnings),
    )
    return descriptor


def get_algorithm(algorithm_id: str, root: Any) -> AlgorithmDescriptor:
    algorithms, _warnings = discover_algorithms(root)
    for descriptor in algorithms:
        if descriptor.id == algorithm_id:
            return descriptor
    raise AlgorithmSpecError(
        f"unknown algorithm {algorithm_id!r}; discovered: "
        f"{sorted(item.id for item in algorithms)}")


def algorithm_ids(root: Any) -> List[str]:
    algorithms, _warnings = discover_algorithms(root)
    return [item.id for item in algorithms]
