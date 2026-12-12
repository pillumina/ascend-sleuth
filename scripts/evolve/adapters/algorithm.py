# -*- coding: utf-8 -*-
"""算法适配层契约：一个算法向工作区声明什么。

这一层只描述「工程师需要知道和准备什么」，不描述算法内部怎么搜索。两类执行家族
共用同一个描述：

- ``loop``：算法已在 ``loops.registry`` 登记 ``LoopSpec``，由 ``loop`` / ``experiment
  arms`` 通用驱动推进；
- ``policy``：算法是提案层的一个选择策略（例如 AlphaEvolve 的 ``ProposalLoop``），
  没有 ``LoopSpec``，入口是它自己的命令。

工作区从声明里读材料、参数、预算与能力，不按算法名分支。声明缺失时从
``LoopSpec`` 与 recipe 自动生成一份保守描述：能力标未知、材料按样本角色推导。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..errors import EvolveError

MATERIAL_STATES = ("required", "optional", "generated", "confirm", "unsupported")
FAMILIES = ("loop", "policy")
SCHEMA = "rsi-algorithm-v1"

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,40}$")


class AlgorithmSpecError(EvolveError, ValueError):
    """算法声明缺字段、字段类型不对或 id 不合规。"""


def _text(value: Any, name: str, required: bool = True) -> str:
    if not required and (value is None or (isinstance(value, str) and not value.strip())):
        return ""
    if not isinstance(value, str) or not value.strip():
        raise AlgorithmSpecError(f"{name} must be a non-empty string")
    return value.strip()


def _text_list(value: Any, name: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or not all(
            isinstance(item, str) and item.strip() for item in value):
        raise AlgorithmSpecError(f"{name} must be a list of non-empty strings")
    return [item.strip() for item in value]


@dataclass(frozen=True)
class ParamSpec:
    """一个可调参数：名字、类型、默认值与含义。"""

    name: str
    type: str = "any"
    default: Any = None
    description: str = ""
    choices: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "type": self.type, "default": self.default,
                "description": self.description, "choices": list(self.choices)}


@dataclass(frozen=True)
class MaterialSpec:
    """一类实验材料。``state`` 只表达「按当前算法，这类材料处于什么状态」。"""

    id: str
    label: str
    state: str = "required"
    description: str = ""
    format: str = ""
    fields: Tuple[str, ...] = ()
    prepare: Tuple[str, ...] = ()
    checks: Tuple[str, ...] = ()
    reuse: Tuple[str, ...] = ()
    missing_action: str = ""
    role: str = ""

    def validate(self) -> "MaterialSpec":
        if self.state not in MATERIAL_STATES:
            raise AlgorithmSpecError(
                f"material {self.id!r}: state must be one of {list(MATERIAL_STATES)}")
        if not self.label.strip():
            raise AlgorithmSpecError(f"material {self.id!r}: label is required")
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "label": self.label, "state": self.state,
            "description": self.description, "format": self.format,
            "fields": list(self.fields), "prepare": list(self.prepare),
            "validate": list(self.checks), "reuse": list(self.reuse),
            "missingAction": self.missing_action, "role": self.role,
        }


@dataclass(frozen=True)
class BudgetSpec:
    """预算口径。不同算法的 target_runs 不等价，所以口径必须一起展示。"""

    kinds: Tuple[str, ...] = ("target_runs", "worker_calls", "tokens")
    defaults: Dict[str, Any] = field(default_factory=dict)
    semantics: Dict[str, str] = field(default_factory=dict)
    fairness: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"kinds": list(self.kinds), "defaults": dict(self.defaults),
                "semantics": dict(self.semantics), "fairness": self.fairness}


@dataclass
class AlgorithmDescriptor:
    """工作区读到的唯一算法描述。缺省值尽量从 ``LoopSpec`` 推导。"""

    id: str
    title: str
    version: str = ""
    family: str = "loop"
    description: str = ""
    loop: Optional[str] = None
    recipe: str = ""
    recipe_options: Tuple[str, ...] = ()
    policy: str = ""
    targets: Tuple[str, ...] = ()
    kind: str = ""
    params: Tuple[ParamSpec, ...] = ()
    materials: Tuple[MaterialSpec, ...] = ()
    budget: BudgetSpec = field(default_factory=BudgetSpec)
    execution: Dict[str, Any] = field(default_factory=dict)
    feedback: Dict[str, Any] = field(default_factory=dict)
    capabilities: Dict[str, Any] = field(default_factory=dict)
    unsupported: Tuple[str, ...] = ()
    source: str = ""
    declared: bool = False
    warnings: Tuple[str, ...] = ()

    def validate(self) -> "AlgorithmDescriptor":
        if not _ID_RE.match(self.id):
            raise AlgorithmSpecError(f"algorithm id {self.id!r} must match {_ID_RE.pattern}")
        if self.family not in FAMILIES:
            raise AlgorithmSpecError(f"algorithm {self.id}: family must be one of {list(FAMILIES)}")
        if self.family == "loop" and not self.loop:
            raise AlgorithmSpecError(f"algorithm {self.id}: loop family needs a loop id")
        if self.family == "policy" and not self.policy:
            raise AlgorithmSpecError(f"algorithm {self.id}: policy family needs a policy id")
        for material in self.materials:
            material.validate()
        names = [material.id for material in self.materials]
        if len(set(names)) != len(names):
            raise AlgorithmSpecError(f"algorithm {self.id}: duplicate material ids")
        param_names = [param.name for param in self.params]
        if len(set(param_names)) != len(param_names):
            raise AlgorithmSpecError(f"algorithm {self.id}: duplicate param names")
        return self

    def material(self, material_id: str) -> Optional[MaterialSpec]:
        for item in self.materials:
            if item.id == material_id:
                return item
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "version": self.version,
            "family": self.family, "description": self.description,
            "loop": self.loop, "recipe": self.recipe,
            "recipeOptions": list(self.recipe_options), "policy": self.policy,
            "targets": list(self.targets), "kind": self.kind,
            "params": [param.to_dict() for param in self.params],
            "materials": [material.to_dict() for material in self.materials],
            "budget": self.budget.to_dict(),
            "execution": dict(self.execution),
            "feedback": dict(self.feedback),
            "capabilities": dict(self.capabilities),
            "unsupported": list(self.unsupported),
            "source": self.source, "declared": self.declared,
            "warnings": list(self.warnings),
        }


def material_from_dict(raw: Dict[str, Any], where: str = "") -> MaterialSpec:
    if not isinstance(raw, dict):
        raise AlgorithmSpecError(f"{where}: material must be an object")
    material_id = _text(raw.get("id"), f"{where}.id")
    optional_text = lambda key: _text(raw.get(key), f"{where}.{key}", required=False)
    state = raw.get("state")
    if state is None and "required" in raw:
        state = "required" if raw["required"] else "optional"
    return MaterialSpec(
        id=material_id,
        label=_text(raw.get("label") or material_id, f"{where}.label"),
        state=str(state or "required"),
        description=optional_text("description"),
        format=optional_text("format"),
        fields=tuple(_text_list(raw.get("fields"), f"{where}.fields")),
        prepare=tuple(_text_list(raw.get("prepare"), f"{where}.prepare")),
        checks=tuple(_text_list(raw.get("validate"), f"{where}.validate")),
        reuse=tuple(_text_list(raw.get("reuse"), f"{where}.reuse")),
        missing_action=optional_text("missing_action"),
        role=str(raw.get("role") or ""),
    )


def param_type_of(default: Any) -> str:
    if isinstance(default, bool):
        return "boolean"
    if isinstance(default, int):
        return "integer"
    if isinstance(default, float):
        return "number"
    if isinstance(default, str):
        return "string"
    if isinstance(default, list):
        return "list"
    if isinstance(default, dict):
        return "object"
    if default is None:
        return "integer|null"
    return "any"


def param_from_dict(raw: Dict[str, Any], where: str, default: Any = None) -> ParamSpec:
    if not isinstance(raw, dict):
        raise AlgorithmSpecError(f"{where}: param must be an object")
    name = _text(raw.get("name"), f"{where}.name")
    return ParamSpec(
        name=name,
        type=str(raw.get("type") or param_type_of(default)),
        default=raw["default"] if "default" in raw else default,
        description=_text(raw.get("description"), f"{where}.description", required=False),
        choices=tuple(_text_list(raw.get("choices"), f"{where}.choices")),
    )
