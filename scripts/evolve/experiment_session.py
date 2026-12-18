# -*- coding: utf-8 -*-
"""组合实验状态机：按 spec 跑多组对照或顺序链，产出每组结果与主组读数。

它不调用模型：与搜索循环一样产出动作，驱动按 ``action.actor`` 分派。多组按顺序
执行（v1 不做交错），每组有独立目标执行预算；每组跑完后在共同的 dev/eval
样本上再评一遍，得到可横向比较的读数。最终合入仍由配对门判定，本模块不把
组间均分差当成统计结论。
"""

from __future__ import annotations

from pathlib import Path
import hashlib
import json
import time

import yaml
from typing import Any, Dict, List, Optional

from .experiment_spec import ExperimentSpec
from .contracts import now_iso
from .errors import EvolveError
from .loops import Budget, LoopError, content_digest, get_loop, restore_loop
from .loops.baseline import BaselineLoop
from .loops.measurements import Measurements, read_usage
from .recipes import RecipeError, get_recipe
from .store import sha256_text

EXPERIMENT_STATE_SCHEMA = "rsi-experiment-v1"


class ExperimentError(LoopError, EvolveError):
    """实验状态或动作不合法。"""


class ExperimentSession:
    def __init__(self, spec: ExperimentSpec, decisions_path: Optional[str] = None):
        self.spec = spec.validate()
        self.decisions_path = decisions_path
        self.arm_index = 0
        self.phase = "arm"  # arm | eval | done
        self.loop: Any = None
        self.eval_loop: Any = None
        self.eval_arm: str = ""
        self.arm_results: List[Dict[str, Any]] = []
        self.pending: Optional[Dict[str, Any]] = None
        self.stop_reason: Optional[str] = None
        # 记录来源：搜索实验写进 Store 时用得到；旧状态文件没有这三项。
        self.dataset: Dict[str, Any] = {}
        self.config_snapshot: Dict[str, Any] = {}
        self.record_source: Dict[str, Any] = {}
        # 本次运行对应的实验配置包；手写 spec 没有实验配置包，保持为空。
        self.prep: Dict[str, Any] = {}
        self._arm_seed_text = ""
        self._arm_seed_files: Dict[str, str] = {}
        self.measurements = Measurements()
        self.automation: Dict[str, Any] = {}
        self.paused = False
        self.approved_action: Optional[str] = None
        self.approvals: List[Dict[str, str]] = []
        # 顺序链的初始版本来源：记录上一臂的最优候选，供监控展示继承关系。
        self.arm_seed_sources: Dict[str, Dict[str, Any]] = {}

    # -- 状态推进 -------------------------------------------------------
    def next_action(self) -> Dict[str, Any]:
        if self.phase == "done" or self.stop_reason in ("user_stop", "time_limit", "target_score"):
            return {"kind": "stop", "reason": self.stop_reason or "complete"}
        limits = self.automation.get("limits") or {}
        seconds = limits.get("max_seconds")
        if seconds and time.time() - self.automation.get("started_epoch", self.measurements.started) >= seconds:
            self.stop("time_limit")
        score = limits.get("target_score")
        if (score is not None and self.loop is not None
                and (not self.spec.primary_arm or self.spec.arms[self.arm_index].name == self.spec.primary_arm)):
            # The algorithm decides which fully evaluated snapshot is best.
            best = self.loop.result().get("best_score")
            if best is not None and best >= score:
                self.stop("target_score")
        if self.stop_reason in ("user_stop", "time_limit", "target_score"):
            return {"kind": "stop", "reason": self.stop_reason}
        if self.pending is not None:
            return self.pending
        if self.phase == "done":
            return {"kind": "stop", "reason": self.stop_reason or "complete"}
        if self.phase == "arm" and self.loop is None:
            self._start_arm()
        if self.phase == "arm":
            action = self.loop.next_action()
            if action.get("kind") == "stop":
                self._finish_loop(str(action.get("reason") or "complete"))
            else:
                self.pending = {
                    "arm": self.spec.arms[self.arm_index].name,
                    "loop": self.spec.arms[self.arm_index].loop,
                    "action": action,
                }
                return self.pending
        if self.phase == "eval":
            action = self.eval_loop.next_action()
            if action.get("kind") == "stop":
                self._finish_eval()
            else:
                self.pending = {
                    "arm": self.eval_arm, "loop": "baseline", "eval": True,
                    "action": action,
                }
                return self.pending
        return self.next_action()

    def apply(self, pending: Dict[str, Any], result: Dict[str, Any]) -> None:
        if self.stop_reason in ("user_stop", "time_limit", "target_score"):
            raise ExperimentError("experiment was stopped by user")
        if self.paused:
            raise ExperimentError("experiment is paused")
        if self.awaiting_approval():
            raise ExperimentError("pending action requires approval")
        if self.pending is None:
            raise ExperimentError("no pending action")
        if pending != self.pending:
            raise ExperimentError("pending action mismatch; call next first")
        if not isinstance(result, dict):
            raise ExperimentError("result must be an object")
        action = pending["action"]
        usage = read_usage(result)
        if pending.get("eval"):
            self.eval_loop.apply(action, result)
        else:
            self.loop.apply(action, result)
        self.measurements.record(action, usage)
        self.pending = None
        self.approved_action = None

    def stop(self, reason="user_stop") -> None:
        """Keep partial loop and candidates for inspection; disallow late results."""
        self.stop_reason = reason
        self.pending = None
        self.approved_action = None
        self.paused = False
        self.measurements.finish()

    def action_key(self) -> Optional[str]:
        if self.pending is None:
            return None
        content = json.dumps(self.pending, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def awaiting_approval(self) -> bool:
        if self.pending is None or not self.automation:
            return False
        kind = str(self.pending.get("action", {}).get("kind") or "")
        return (kind in self.automation.get("approvals", [])
                and self.approved_action != self.action_key())

    def approve(self, action_key: str) -> None:
        if self.paused:
            raise ExperimentError("experiment is paused")
        if not self.awaiting_approval() or action_key != self.action_key():
            raise ExperimentError("approval does not match pending action")
        self.approved_action = action_key
        self.approvals.append({"action_key": action_key,
                               "kind": str(self.pending["action"].get("kind") or ""),
                               "approved_at": now_iso()})

    # -- 组的起止 -------------------------------------------------------
    def _start_arm(self) -> None:
        arm = self.spec.arms[self.arm_index]
        seed_text = self.spec.seed_text
        seed_files = dict(self.spec.seed_files)
        if self.spec.composition == "sequential" and self.arm_index > 0:
            previous = self.arm_results[-1]
            seed_text = str(previous.get("best_skill") or "")
            previous_files = previous.get("best_files")
            seed_files = dict(previous_files) if isinstance(previous_files, dict) else {}
            if not seed_text and not seed_files:
                raise ExperimentError(
                    f"sequential arm {arm.name!r} has no previous snapshot to seed"
                )
            self.arm_seed_sources[arm.name] = {
                "sourceArm": str(previous.get("arm") or ""),
                "sourceCandidateId": str(previous.get("best_id") or ""),
                "sourceRunId": str(previous.get("run_id") or ""),
                "textDigest": content_digest(seed_files, seed_text),
            }
        spec = get_loop(arm.loop)
        cfg: Dict[str, Any] = dict(arm.params)
        cfg.update({
            "seed_text": seed_text,
            "seed_files": seed_files or None,
            "data": self.spec.data_for(arm),
            "target": self.spec.target,
            "component": self.spec.component,
            "seed": self.spec.seed,
            "run_id": f"{self.spec.id}/{arm.name}",
        })
        if self.decisions_path:
            cfg["decision_log"] = self.decisions_path
        cfg["target_runs"] = int(arm.budget.get("target_runs") or 12)
        cfg["worker_calls"] = arm.budget.get("worker_calls")
        cfg["tokens"] = arm.budget.get("tokens")
        self._arm_seed_text = seed_text
        self._arm_seed_files = seed_files
        self.loop = spec.factory(cfg)
        self.measurements = Measurements()
        self.phase = "arm"

    def _finish_loop(self, stop_reason: str = "") -> None:
        self.measurements.finish()
        result = self.loop.result()
        result.setdefault("measurements", self.measurements.result())
        result["arm"] = self.spec.arms[self.arm_index].name
        result["loop"] = self.spec.arms[self.arm_index].loop
        result["run_id"] = f"{self.spec.id}/{self.spec.arms[self.arm_index].name}"
        if self._arm_seed_text:
            # 旧状态文件没有保存本臂的起始文本；拿不到就不写摘要，不拿空串冒充。
            result["seed_digest"] = sha256_text(self._arm_seed_text)
        elif self._arm_seed_files:
            result["seed_files_digest"] = content_digest(self._arm_seed_files)
        result["stop_reason"] = stop_reason or str(result.get("stop_reason") or "")
        self.arm_results.append(result)
        if self._wants_eval(result):
            self._start_eval(result)
        else:
            self._advance_arm()

    def _wants_eval(self, result: Dict[str, Any]) -> bool:
        if self.spec.eval_role not in self.spec.samples:
            return False
        return bool(result.get("best_skill") or result.get("best_files")) \
            and bool(self.spec.samples[self.spec.eval_role])

    def _start_eval(self, result: Dict[str, Any]) -> None:
        self.eval_arm = result["arm"]
        samples = list(self.spec.samples[self.spec.eval_role])
        self.eval_loop = BaselineLoop(
            seed_skill=str(result.get("best_skill") or ""), samples=samples,
            seed_files=dict(result["best_files"]) if isinstance(result.get("best_files"), dict) else None,
            target=self.spec.target, component=self.spec.component,
            budget=Budget(target_runs=len(samples)),
        )
        self.phase = "eval"
        self.measurements = Measurements()

    def _finish_eval(self) -> None:
        evaluated = self.eval_loop.result()
        scores = dict(evaluated.get("scores") or {})
        mean = (round(sum(scores.values()) / len(scores), 9) if scores else None)
        if self.arm_results:
            self.arm_results[-1]["eval_role"] = self.spec.eval_role
            self.arm_results[-1]["eval_scores"] = scores
            self.arm_results[-1]["eval_score"] = mean
            self.arm_results[-1]["eval_calls"] = evaluated.get("calls")
            self.measurements.finish()
            self.arm_results[-1]["eval_measurements"] = self.measurements.result()
        self.eval_loop = None
        self.eval_arm = ""
        self._advance_arm()

    def _advance_arm(self) -> None:
        self.loop = None
        self.arm_index += 1
        if self.arm_index >= len(self.spec.arms):
            self.phase = "done"
            self.stop_reason = "complete"
        else:
            self.phase = "arm"

    # -- 结果 -----------------------------------------------------------
    def result(self) -> Dict[str, Any]:
        stopped = self.stop_reason in ("user_stop", "time_limit", "target_score")
        arms = list(self.arm_results)
        if stopped and self.loop is not None:
            arm = self.spec.arms[self.arm_index]
            arms.append(dict(self.loop.result(), arm=arm.name, loop=arm.loop,
                             run_id=f"{self.spec.id}/{arm.name}", stop_reason=self.stop_reason))
        primary = self.spec.primary_arm or None
        primary_result = None
        if primary:
            for item in self.arm_results:
                if item.get("arm") == primary:
                    primary_result = item
                    break
        return {
            "experiment": self.spec.id,
            "run_id": f"{self.spec.id}/search",
            "target": self.spec.target,
            "component": self.spec.component,
            "composition": self.spec.composition,
            "eval_role": self.spec.eval_role,
            "primary_arm": primary,
            "primary_eval_score": (primary_result or {}).get("eval_score"),
            "arms": arms,
            "done": self.phase == "done" or stopped,
            "stop_reason": self.stop_reason,
            "remaining": [arm.name for arm in self.spec.arms[self.arm_index:]],
            "dataset": dict(self.dataset),
            "record_source": dict(self.record_source),
        }

    # -- 持久化 ---------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "state_schema": EXPERIMENT_STATE_SCHEMA,
            "spec": self.spec.to_dict(),
            "arm_index": self.arm_index,
            "phase": self.phase,
            "loop": ({"id": self.spec.arms[self.arm_index].loop,
                      "state": self.loop.to_dict()}
                     if self.loop is not None and self.arm_index < len(self.spec.arms)
                     else None),
            "eval_loop": (self.eval_loop.to_dict() if self.eval_loop is not None else None),
            "eval_arm": self.eval_arm,
            "arm_results": list(self.arm_results),
            "pending": self.pending,
            "stop_reason": self.stop_reason,
            "measurements": self.measurements.to_dict(),
            "decisions_path": self.decisions_path,
            "dataset": dict(self.dataset),
            "config_snapshot": dict(self.config_snapshot),
            "record_source": dict(self.record_source),
            "prep": dict(self.prep),
            "arm_seed_text": self._arm_seed_text,
            "arm_seed_files": dict(self._arm_seed_files),
            "automation": dict(self.automation),
            "paused": self.paused,
            "approved_action": self.approved_action,
            "approvals": list(self.approvals),
            "arm_seed_sources": {key: dict(value)
                                 for key, value in self.arm_seed_sources.items()},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExperimentSession":
        if data.get("state_schema") not in (None, EXPERIMENT_STATE_SCHEMA):
            raise ExperimentError("experiment state schema mismatch")
        if not isinstance(data.get("spec"), dict):
            raise ExperimentError("experiment state requires spec")
        session = cls(ExperimentSpec.from_dict(data["spec"]).validate(),
                      decisions_path=data.get("decisions_path"))
        session.arm_index = int(data.get("arm_index") or 0)
        session.phase = str(data.get("phase") or "arm")
        if session.phase not in ("arm", "eval", "done"):
            raise ExperimentError(f"unknown experiment phase {session.phase!r}")
        if not 0 <= session.arm_index <= len(session.spec.arms):
            raise ExperimentError("experiment arm_index is out of range")
        raw_loop = data.get("loop")
        if raw_loop:
            if not isinstance(raw_loop, dict) or not raw_loop.get("state"):
                raise ExperimentError("experiment loop state must be an object")
            session.loop = restore_loop(str(raw_loop.get("id") or ""), raw_loop["state"])
        raw_eval = data.get("eval_loop")
        session.eval_loop = BaselineLoop.from_dict(raw_eval) if raw_eval else None
        session.eval_arm = str(data.get("eval_arm") or "")
        session.arm_results = list(data.get("arm_results") or [])
        session.pending = data.get("pending")
        session.stop_reason = data.get("stop_reason")
        automation = data.get("automation") or {}
        if not isinstance(automation, dict):
            raise ExperimentError("experiment automation must be an object")
        session.automation = dict(automation)
        session.paused = data.get("paused", False)
        if not isinstance(session.paused, bool):
            raise ExperimentError("experiment paused must be a boolean")
        session.approved_action = data.get("approved_action")
        approvals = data.get("approvals") or []
        if not isinstance(approvals, list) or any(not isinstance(row, dict) for row in approvals):
            raise ExperimentError("experiment approvals must be a list of objects")
        session.approvals = list(approvals)
        sources = data.get("arm_seed_sources") or {}
        if not isinstance(sources, dict) or any(
                not isinstance(value, dict) for value in sources.values()):
            raise ExperimentError("experiment arm_seed_sources must be an object of objects")
        session.arm_seed_sources = {str(key): dict(value)
                                    for key, value in sources.items()}
        for name in ("dataset", "config_snapshot", "record_source", "prep"):
            value = data.get(name)
            if value is not None and not isinstance(value, dict):
                raise ExperimentError(f"experiment state {name} must be an object")
            setattr(session, name, dict(value or {}))
        session._arm_seed_text = str(data.get("arm_seed_text") or "")
        seed_files = data.get("arm_seed_files") or {}
        if not isinstance(seed_files, dict) or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in seed_files.items()):
            raise ExperimentError("experiment arm_seed_files must be a path->text object")
        session._arm_seed_files = {str(key): str(value) for key, value in seed_files.items()}
        if data.get("measurements"):
            session.measurements = Measurements.from_dict(data["measurements"])
        elif session.phase in ("arm", "eval"):
            active = session.eval_loop if session.phase == "eval" else session.loop
            if active is not None:
                session.measurements = Measurements(
                    evaluation_rollouts=active.budget.spent("target_runs"),
                    optimizer_calls=active.budget.spent("worker_calls"),
                    partial_history=True,
                )
        return session


def init_session(spec_path: str, seed_file: Optional[str] = None,
                 decisions_path: Optional[str] = None,
                 policy: Optional[Dict[str, Any]] = None,
                 root: Optional[str] = None) -> ExperimentSession:
    try:
        raw = yaml.safe_load(Path(spec_path).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ExperimentError(f"spec YAML is invalid: {exc}") from exc
    if not isinstance(raw, dict):
        raise ExperimentError("experiment spec must be an object")
    spec = ExperimentSpec.from_dict(raw)
    if policy is not None:
        experiment = policy.get("experiment") or {}
        default_recipe = str(experiment.get("recipe") or "")
        default_loop = str(experiment.get("loop") or "")
        configured = experiment.get("loops") or {}
        for arm in spec.arms:
            recipe_name = arm.recipe or ("" if arm.loop else default_recipe)
            if recipe_name:
                recipe = get_recipe(recipe_name, root=root)
                if arm.loop and arm.loop != recipe.loop:
                    raise ExperimentError(
                        f"arm {arm.name!r}: recipe {recipe_name!r} uses loop "
                        f"{recipe.loop!r}, not {arm.loop!r}"
                    )
                arm.loop = recipe.loop
                roles = dict(recipe.roles)
                roles.update(arm.roles)
                arm.roles = roles
                params = dict(recipe.params)
                params.update(arm.params)
                arm.params = params
                budget = dict(recipe.budget)
                budget.update(arm.budget)
                arm.budget = budget
                continue
            if not arm.loop:
                arm.loop = default_loop
            defaults = configured.get(arm.loop) or {}
            params = dict(defaults.get("params") or {})
            params.update(arm.params)
            arm.params = params
            budget = dict(defaults.get("budget") or {})
            budget.update(arm.budget)
            arm.budget = budget
    seed_path = seed_file or raw.get("seed_file")
    if seed_path:
        spec.seed_text = Path(str(seed_path)).read_text(encoding="utf-8")
    return ExperimentSession(spec.validate(), decisions_path=decisions_path)
