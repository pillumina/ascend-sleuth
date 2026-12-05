# -*- coding: utf-8 -*-
"""组合实验的描述：声明跑哪些搜索循环、用哪些样本角色、怎么组合。

实验层不碰模型与文件：它只把「多臂比较 / 顺序链」写成可校验的 spec，由
``experiment_session`` 驱动。预设只描述节点，搜索循环由 ``loops.registry`` 登记；
spec 里的 ``arms[].loop`` 指向那张表。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

import yaml

from .errors import EvolveError
from .loops import LoopError, get_loop, param_errors
from .loops.contract import SAMPLE_ROLES
from .targets.registry import TARGETS

COMPOSITIONS = ("parallel", "sequential")
BUDGET_KEYS = ("target_runs", "worker_calls", "tokens")


class ExperimentSpecError(LoopError, EvolveError):
    """实验描述不合法。"""


@dataclass
class ArmSpec:
    name: str
    loop: str
    recipe: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    budget: Dict[str, int] = field(default_factory=dict)
    roles: Dict[str, str] = field(default_factory=dict)

    def resolved_roles(self, required: List[str]) -> Dict[str, str]:
        resolved = {}
        for role in required:
            mapped = self.roles.get(role, role)
            resolved[role] = mapped
        return resolved

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "loop": self.loop, "recipe": self.recipe,
                "params": dict(self.params), "budget": dict(self.budget),
                "roles": dict(self.roles)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ArmSpec":
        if not isinstance(data, dict):
            raise ExperimentSpecError("arm must be an object")
        return cls(
            name=str(data.get("name") or ""),
            loop=str(data.get("loop") or ""),
            recipe=str(data.get("recipe") or ""),
            params=dict(data.get("params") or {}),
            budget=dict(data.get("budget") or {}),
            roles=dict(data.get("roles") or {}),
        )


@dataclass
class ExperimentSpec:
    id: str
    target: str
    component: str
    arms: List[ArmSpec]
    samples: Dict[str, List[str]]
    composition: str = "parallel"
    primary_arm: str = ""
    eval_role: str = "dev"
    seed_text: str = ""
    seed: int = 0
    mutation_scope: Optional[Dict[str, Any]] = None
    frozen: bool = False

    def validate(self) -> "ExperimentSpec":
        if type(self.seed) is not int:
            raise ExperimentSpecError("seed must be an integer")
        self._validate_scope()
        if not self.id.strip():
            raise ExperimentSpecError("experiment id is required")
        if self.target not in TARGETS:
            raise ExperimentSpecError(
                f"unknown target {self.target!r}; expected one of {sorted(TARGETS)}"
            )
        if not self.component.strip():
            raise ExperimentSpecError("component is required")
        if self.composition not in COMPOSITIONS:
            raise ExperimentSpecError(
                f"composition must be one of {list(COMPOSITIONS)}"
            )
        if not self.arms:
            raise ExperimentSpecError("at least one arm is required")
        names = [arm.name for arm in self.arms]
        if any(not name.strip() for name in names):
            raise ExperimentSpecError("arm names are required")
        if len(set(names)) != len(names):
            raise ExperimentSpecError("arm names must be unique")

        allowed_roles = set(SAMPLE_ROLES) - {"test"}
        if not self.samples:
            raise ExperimentSpecError("samples are required")
        seen: Dict[str, str] = {}
        for role, values in self.samples.items():
            if role not in allowed_roles:
                raise ExperimentSpecError(
                    f"unknown sample role {role!r}; expected one of {sorted(allowed_roles)}"
                )
            if not isinstance(values, list) or not all(
                isinstance(item, str) and item.strip() for item in values
            ):
                raise ExperimentSpecError(f"samples.{role} must be non-empty strings")
            if len(set(values)) != len(values):
                raise ExperimentSpecError(f"samples.{role} must not contain duplicates")
            for sample_id in values:
                if sample_id in seen:
                    raise ExperimentSpecError(
                        f"sample {sample_id!r} appears in both "
                        f"{seen[sample_id]!r} and {role!r}"
                    )
                seen[sample_id] = role

        for arm in self.arms:
            self._validate_arm(arm)

        kinds = [get_loop(arm.loop).kind for arm in self.arms]
        audit_only = all(kind == "audit" for kind in kinds)

        if self.composition == "sequential":
            if len(self.arms) == 1:
                pass
            kinds = [get_loop(arm.loop).kind for arm in self.arms]
            if any(kind == "audit" for kind in kinds):
                raise ExperimentSpecError(
                    "sequential composition only accepts search/control loops; "
                    "audit loops run as a single arm"
                )
            if self.primary_arm:
                raise ExperimentSpecError(
                    "sequential composition has one output; primary_arm is not used"
                )
        else:
            if len(self.arms) > 1 and any(kind == "audit" for kind in kinds):
                raise ExperimentSpecError(
                    "parallel composition cannot mix audit loops with search arms; "
                    "run the audit as a single arm"
                )
            if not self.primary_arm and not all(kind == "audit" for kind in kinds):
                search = [arm.name for arm in self.arms
                          if get_loop(arm.loop).kind == "search"]
                if not search:
                    search = [arm.name for arm in self.arms
                              if get_loop(arm.loop).kind == "control"]
                if not search:
                    raise ExperimentSpecError("parallel composition needs a search arm")
                self.primary_arm = search[0]
            if self.primary_arm and self.primary_arm not in names:
                raise ExperimentSpecError(
                    f"primary_arm {self.primary_arm!r} is not an arm"
                )
            if len(self.arms) == 1 and get_loop(self.arms[0].loop).kind == "audit":
                if self.primary_arm:
                    raise ExperimentSpecError("audit arm cannot be primary")

        if any(get_loop(arm.loop).fixed_roles for arm in self.arms):
            for arm in self.arms:
                arm_spec = get_loop(arm.loop)
                if arm_spec.kind == "control":
                    # 对照臂只用 eval 读同一组样本；它不搜索，不构成泄漏。
                    continue
                roles = arm.resolved_roles(list(arm_spec.required_roles))
                if self.eval_role in roles.values():
                    raise ExperimentSpecError(
                        f"arm {arm.name!r}: shared eval_role cannot be search input"
                    )

        if audit_only:
            return self
        if self.eval_role not in ("dev", "eval"):
            raise ExperimentSpecError("eval_role must be dev or eval")
        if self.eval_role not in self.samples:
            raise ExperimentSpecError(
                f"eval_role {self.eval_role!r} is not in samples"
            )
        if not self.samples[self.eval_role]:
            raise ExperimentSpecError("eval_role samples must be non-empty")
        return self

    def _validate_arm(self, arm: ArmSpec) -> None:
        try:
            spec = get_loop(arm.loop)
        except LoopError as exc:
            raise ExperimentSpecError(str(exc)) from exc
        if self.target not in spec.targets:
            raise ExperimentSpecError(
                f"loop {arm.loop!r} does not support target {self.target!r}"
            )
        resolved = arm.resolved_roles(list(spec.required_roles))
        for role, mapped in resolved.items():
            if role in spec.fixed_roles and mapped != role:
                raise ExperimentSpecError(f"arm {arm.name!r}: {role} cannot map to {mapped!r}")
            if mapped not in self.samples:
                raise ExperimentSpecError(
                    f"arm {arm.name!r}: role {role!r} maps to missing sample role "
                    f"{mapped!r}"
                )
            if not self.samples[mapped]:
                raise ExperimentSpecError(
                    f"arm {arm.name!r}: sample role {mapped!r} is empty"
                )
        if "seed" in arm.params and (type(arm.params["seed"]) is not int or arm.params["seed"] != self.seed):
            raise ExperimentSpecError(f"arm {arm.name!r}: seed conflicts with experiment seed")
        errors = param_errors(spec, arm.params)
        if errors:
            raise ExperimentSpecError(
                f"arm {arm.name!r}: {'; '.join(errors)}"
            )
        unknown = set(arm.roles) - set(spec.required_roles)
        if unknown:
            raise ExperimentSpecError(
                f"arm {arm.name!r}: unknown roles {sorted(unknown)}; "
                f"expected {list(spec.required_roles)}"
            )
        for key, value in arm.budget.items():
            if key not in BUDGET_KEYS:
                raise ExperimentSpecError(
                    f"arm {arm.name!r}: unknown budget key {key!r}"
                )
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value < 1
            ):
                raise ExperimentSpecError(
                    f"arm {arm.name!r}: budget {key} must be a positive integer"
                )
        if arm.budget.get("target_runs") is None:
            arm.budget["target_runs"] = 12

    def _validate_scope(self) -> None:
        if self.mutation_scope is None:
            return  # Legacy experiments did not bind an artifact path.
        from .regions import REGIONS
        scope = self.mutation_scope
        if not isinstance(scope, dict):
            raise ExperimentSpecError("mutation_scope must be an object")
        if scope.get("target") != self.target or scope.get("component") != self.component:
            raise ExperimentSpecError("mutation_scope target/component mismatch")
        path = self.component
        if ("\\" in path or ":" in path or PurePosixPath(path).is_absolute()
                or any(part in ("", ".", "..") for part in path.split("/"))):
            raise ExperimentSpecError("mutation_scope component must be a relative artifact path")
        region_id = scope.get("region")
        region = REGIONS.get(region_id) if isinstance(region_id, str) else None
        if region is None or region.target_kind != self.target:
            raise ExperimentSpecError("mutation_scope requires a registered region for target")
        if not TARGETS[self.target].artifact.allowed(path, region):
            raise ExperimentSpecError("mutation_scope artifact path is forbidden")
        selection = scope.get("selection")
        if selection is not None:
            if not isinstance(selection, dict):
                raise ExperimentSpecError("mutation_scope selection must be an object")
            start, end = selection.get("startLine"), selection.get("endLine")
            context = scope.get("context_text")
            if type(start) is not int or type(end) is not int or start < 1 or end < start:
                raise ExperimentSpecError("mutation_scope selection range is invalid")
            if not isinstance(context, str) or end > len(context.splitlines(keepends=True)):
                raise ExperimentSpecError("mutation_scope selection requires frozen context_text within range")
            if "".join(context.splitlines(keepends=True)[start - 1:end]) != self.seed_text:
                raise ExperimentSpecError("mutation_scope selection does not match seed_text")
        self.validate_candidate(self.seed_text)

    def validate_candidate(self, text: str) -> str:
        """Check path, size and structure; Region meaning remains an agent instruction.

        Candidates remain selected text. Reconstruct with frozen surrounding text;
        no candidate can supply replacement content outside that selection.
        """
        scope = self.mutation_scope
        if scope is None:
            return text
        rule = TARGETS[self.target].artifact
        if not isinstance(text, str) or not text.strip() or len(text) > rule.max_text:
            raise ExperimentSpecError("candidate text is empty or exceeds ArtifactRule.max_text")
        full = text
        selection = scope.get("selection")
        if selection is not None:
            lines = scope["context_text"].splitlines(keepends=True)
            full = "".join(lines[:selection["startLine"] - 1]) + text + "".join(lines[selection["endLine"]:])
        try:
            rule.check(self.component, full)
        except ValueError as exc:
            raise ExperimentSpecError(f"candidate fails ArtifactRule: {exc}") from exc
        return full

    def arm(self, name: str) -> ArmSpec:
        for arm in self.arms:
            if arm.name == name:
                return arm
        raise ExperimentSpecError(f"unknown arm {name!r}")

    def data_for(self, arm: ArmSpec) -> Dict[str, List[str]]:
        spec = get_loop(arm.loop)
        return {
            role: list(self.samples[mapped])
            for role, mapped in arm.resolved_roles(list(spec.required_roles)).items()
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "target": self.target, "component": self.component,
            "composition": self.composition, "primary_arm": self.primary_arm,
            "eval_role": self.eval_role, "seed_text": self.seed_text,
            "seed": self.seed, "frozen": self.frozen,
            **({"mutation_scope": deepcopy(self.mutation_scope)} if self.mutation_scope is not None else {}),
            "samples": {key: list(value) for key, value in self.samples.items()},
            "arms": [arm.to_dict() for arm in self.arms],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExperimentSpec":
        if not isinstance(data, dict):
            raise ExperimentSpecError("experiment spec must be an object")
        raw_arms = data.get("arms")
        if not isinstance(raw_arms, list):
            raise ExperimentSpecError("arms must be a list")
        raw_samples = data.get("samples")
        if not isinstance(raw_samples, dict):
            raise ExperimentSpecError("samples must be an object")
        samples = {}
        for key, value in raw_samples.items():
            if not isinstance(value, (list, tuple)):
                raise ExperimentSpecError(f"samples.{key} must be a list")
            samples[str(key)] = [str(item) for item in value]
        return cls(
            id=str(data.get("id") or ""),
            target=str(data.get("target") or ""),
            component=str(data.get("component") or ""),
            arms=[ArmSpec.from_dict(item) for item in raw_arms],
            samples=samples,
            composition=str(data.get("composition") or "parallel"),
            primary_arm=str(data.get("primary_arm") or ""),
            eval_role=str(data.get("eval_role") or "dev"),
            seed_text=str(data.get("seed_text") or ""),
            seed=data.get("seed", 0),
            mutation_scope=deepcopy(data.get("mutation_scope")),
            frozen=data.get("frozen") is True,
        )


def load_spec(path: str) -> ExperimentSpec:
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ExperimentSpecError(f"spec YAML is invalid: {exc}") from exc
    return ExperimentSpec.from_dict(data).validate()
