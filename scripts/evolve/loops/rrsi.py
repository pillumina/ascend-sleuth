# -*- coding: utf-8 -*-
"""RRSI 搜索循环：退火编辑预算、证据化信用分配、泄漏筛查与带噪声带的选择。

# 接入验收见 loops/registry.py 的「接入验收」注释。

一轮 = 提议 → 筛查 → 逐样本评估 → 判定。循环只产出动作，模型调用在驱动侧。
与论文（算法 1、2 与附录 D）的差异见 docs/guide/algorithm-recipes.md 第 7 节：
现任分数复用上一轮测量；泄漏筛查问的是 judge；编辑组件由提案声明并校验在词表内；
δ 由重复评 seed 估计，单次评估时退回 ``noise_band``。
"""

from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Optional, Tuple

from .budget import Budget
from .contract import LoopError, Snapshot
from .decisions import DecisionLog

RRSI_STATE_SCHEMA = "rrsi-harness-v1"

# 可编辑组件词表与结构性子集；默认值与参考实现 rrsi/components.py 一致。
DEFAULT_COMPONENTS = ("prompt", "control_flow", "config", "output_plumbing",
                      "context_mgmt", "client_tool", "skill", "memory", "subagent")
DEFAULT_STRUCTURAL = ("client_tool", "skill", "memory", "subagent")


def edit_budget(t: int, rounds: int, b_min: int, b_max: int) -> int:
    """第 t 轮（0 起）一个候选最多含多少个可独立归因的编辑。"""
    if rounds <= 0:
        return int(b_max)
    t = max(0, min(int(t), int(rounds)))
    value = b_min + (b_max - b_min) * 0.5 * (1.0 + math.cos(math.pi * t / rounds))
    return int(math.ceil(round(value, 9)))


def _mean(values: Any) -> Optional[float]:
    items = list(values)
    if not items:
        return None
    return round(sum(items) / len(items), 9)


class RrsiLoop:
    id = "rrsi"
    version = "v1"

    def __init__(self, seed_skill: str, samples: List[str], *,
                 rounds: int = 6, candidates: int = 2,
                 b_min: int = 1, b_max: int = 3,
                 stall_window: int = 3, prune_window: int = 4,
                 exploration_slots: int = 1,
                 noise_band: float = 0.0, noise_trials: int = 1,
                 noise_z: float = 2.0,
                 beta0: float = 0.10, beta1: float = 40.0,
                 w_s: float = 100.0, w_c: float = 15.0, w_n: float = 0.5,
                 components: Any = DEFAULT_COMPONENTS,
                 structural_components: Any = DEFAULT_STRUCTURAL,
                 seed: int = 0, target: str = "", component: str = "",
                 budget: Optional[Budget] = None,
                 decision_log: Optional[DecisionLog] = None,
                 run_id: str = ""):
        if not isinstance(seed_skill, str) or not seed_skill.strip():
            raise LoopError("seed_skill is required")
        if not samples or not all(isinstance(item, str) and item.strip() for item in samples):
            raise LoopError("samples must be non-empty strings")
        if len(set(samples)) != len(samples):
            raise LoopError("samples must not contain duplicates")
        for name, value, minimum in (
            ("rounds", rounds, 1), ("candidates", candidates, 1),
            ("b_min", b_min, 1), ("b_max", b_max, 1),
            ("stall_window", stall_window, 1), ("prune_window", prune_window, 1),
            ("exploration_slots", exploration_slots, 0), ("noise_trials", noise_trials, 1),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                raise LoopError(f"{name} must be an integer >= {minimum}")
        if b_min > b_max:
            raise LoopError("b_min must not exceed b_max")
        if exploration_slots > candidates:
            raise LoopError("exploration_slots must not exceed candidates")
        for name, value in (("noise_band", noise_band), ("noise_z", noise_z),
                            ("beta0", beta0), ("beta1", beta1),
                            ("w_s", w_s), ("w_c", w_c), ("w_n", w_n)):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise LoopError(f"{name} must be a non-negative number")
        names = list(components)
        if not names or not all(isinstance(item, str) and item.strip() for item in names):
            raise LoopError("components must be non-empty strings")
        if len(set(names)) != len(names):
            raise LoopError("components must not contain duplicates")
        structural = list(structural_components)
        if not set(structural).issubset(set(names)):
            raise LoopError("structural_components must be a subset of components")
        self.seed_skill = seed_skill
        self.samples = list(samples)
        self.rounds = rounds
        self.candidates = candidates
        self.b_min = b_min
        self.b_max = b_max
        self.stall_window = stall_window
        self.prune_window = prune_window
        self.exploration_slots = exploration_slots
        self.noise_band = float(noise_band)
        self.noise_trials = noise_trials
        self.noise_z = float(noise_z)
        self.beta0 = float(beta0)
        self.beta1 = float(beta1)
        self.w_s = float(w_s)
        self.w_c = float(w_c)
        self.w_n = float(w_n)
        self.components = names
        self.structural_components = structural
        self.seed = seed
        self.target = str(target or "")
        self.component = str(component or "")
        self.budget = budget or Budget()
        self.decision_log = decision_log
        self.run_id = str(run_id or "")
        self.incumbent = Snapshot.from_text(
            "seed", seed_skill, target=self.target, component=self.component,
        )
        self.costs: Dict[str, Dict[str, float]] = {}
        self.seed_scores: List[Dict[str, float]] = [{} for _ in range(noise_trials)]
        self.seed_tokens: List[Dict[str, int]] = [{} for _ in range(noise_trials)]
        self.delta = float(noise_band)
        self.best_score: Optional[float] = None
        self.phase = "seed"
        self.round = 0
        self.round_candidates: List[Dict[str, Any]] = []
        self.round_stalled = False
        self.round_unexplored: List[str] = []
        self.prune_targets: List[str] = []
        self.next_slot = 0
        self.edit_history: List[Dict[str, Any]] = []
        self.candidate_records: List[Dict[str, Any]] = []
        self.incumbent_history: List[float] = []
        self.accepted_counts: Dict[str, int] = {}
        self.winners = 0
        self.screened_out = 0
        self.evaluated = 0
        self.stop_reason: Optional[str] = None
        self.step = 0

    # -- actions ---------------------------------------------------------
    def next_action(self) -> Dict[str, Any]:
        if self.stop_reason is not None:
            return {"kind": "stop", "reason": self.stop_reason}
        while True:
            if self.budget.tokens is not None and not self.budget.can_spend("tokens"):
                self.stop_reason = "tokens_budget"
                return {"kind": "stop", "reason": self.stop_reason}
            if self.phase == "seed":
                pending = self._pending_seed()
                if pending:
                    if not self.budget.can_spend("target_runs", len(pending)):
                        self.stop_reason = "target_runs_budget"
                        return {"kind": "stop", "reason": self.stop_reason}
                    trial, sample_id = pending[0]
                    return {"kind": "evaluate", "phase": "seed", "candidate_id": "seed",
                            "sample_id": sample_id, "trial": trial,
                            "skill": self.incumbent.text}
                self._finish_seed()
                if not self._start_round():
                    return {"kind": "stop", "reason": self.stop_reason}
                continue
            if self.phase == "propose":
                if self.next_slot < self.candidates:
                    if not self.budget.can_spend("worker_calls"):
                        self.stop_reason = "worker_calls_budget"
                        return {"kind": "stop", "reason": self.stop_reason}
                    return self._propose_action()
                self.phase = "screen"
                continue
            if self.phase == "screen":
                waiting = next((item for item in self.round_candidates
                                if item["screen"] is None), None)
                if waiting is not None:
                    if not self.budget.can_spend("worker_calls"):
                        self.stop_reason = "worker_calls_budget"
                        return {"kind": "stop", "reason": self.stop_reason}
                    return self._screen_action(waiting)
                self.phase = "evaluate"
                continue
            if self.phase == "evaluate":
                for item in self.round_candidates:
                    if item["screen"] is None or item["screen"].get("ok") is not True:
                        continue
                    missing = [sid for sid in self.samples if sid not in item["scores"]]
                    if not missing:
                        continue
                    if not self.budget.can_spend("target_runs"):
                        self.stop_reason = "target_runs_budget"
                        return {"kind": "stop", "reason": self.stop_reason}
                    return self._evaluate_action(item, missing[0])
                self.phase = "decide"
                continue
            if self.phase == "decide":
                self._decide()
                if self.round >= self.rounds:
                    self.phase = "done"
                    continue
                if not self._start_round():
                    return {"kind": "stop", "reason": self.stop_reason}
                continue
            if self.phase == "done":
                self.stop_reason = "complete"
                return {"kind": "stop", "reason": self.stop_reason}
            raise LoopError(f"unknown phase {self.phase!r}")

    def apply(self, action: Dict[str, Any], result: Dict[str, Any]) -> None:
        if not isinstance(action, dict) or not isinstance(result, dict):
            raise LoopError("action and result must be objects")
        kind = action.get("kind")
        if kind == "evaluate":
            self._apply_evaluate(action, result)
        elif kind == "propose":
            self._apply_propose(action, result)
        elif kind == "screen":
            self._apply_screen(action, result)
        elif kind == "stop":
            return
        else:
            raise LoopError(f"unsupported action kind {kind!r}")

    # -- seed ------------------------------------------------------------
    def _pending_seed(self) -> List[Tuple[int, str]]:
        pending: List[Tuple[int, str]] = []
        for trial in range(self.noise_trials):
            for sample_id in self.samples:
                if sample_id not in self.seed_scores[trial]:
                    pending.append((trial, sample_id))
        return pending

    def _finish_seed(self) -> None:
        scores: Dict[str, float] = {}
        tokens: Dict[str, float] = {}
        for sample_id in self.samples:
            values = [trial[sample_id] for trial in self.seed_scores if sample_id in trial]
            mean = _mean(values)
            if mean is None:
                raise LoopError(f"seed sample {sample_id!r} was not evaluated")
            scores[sample_id] = mean
            reported = [trial[sample_id] for trial in self.seed_tokens if sample_id in trial]
            if len(reported) == len(values):
                tokens[sample_id] = float(_mean(reported) or 0)
        self.incumbent.scores = scores
        self.costs[self.incumbent.id] = tokens
        self.best_score = _mean(scores.values())
        if self.noise_trials >= 2:
            per_trial = [_mean(trial.values()) for trial in self.seed_scores]
            values = [value for value in per_trial if value is not None]
            if len(values) == self.noise_trials:
                spread = statistics.stdev(values) if len(values) > 1 else 0.0
                self.delta = round(self.noise_z * spread * math.sqrt(2), 9)
        self.incumbent_history = [self.best_score]

    # -- round scheduling ------------------------------------------------
    def _start_round(self) -> bool:
        needed_runs = len(self.samples) * self.candidates
        needed_workers = self.candidates * 2
        if not self.budget.can_spend("target_runs", needed_runs):
            self.stop_reason = "target_runs_budget"
            return False
        if not self.budget.can_spend("worker_calls", needed_workers):
            self.stop_reason = "worker_calls_budget"
            return False
        exercised = {record["component"] for record in self.edit_history}
        self.round_candidates = []
        self.next_slot = 0
        self.round_stalled = self._stalled()
        self.round_unexplored = [name for name in self.components if name not in exercised]
        self.prune_targets = self._prune_targets()
        self.phase = "propose"
        return True

    def _stalled(self) -> bool:
        if self.round < self.stall_window:
            return False
        if len(self.incumbent_history) <= self.round:
            return False
        change = self.incumbent_history[self.round] - self.incumbent_history[
            self.round - self.stall_window]
        return change <= self.delta

    def _prune_targets(self) -> List[str]:
        targets: List[str] = []
        exercised = sorted({record["component"] for record in self.edit_history})
        for name in exercised:
            gains = [record["delta_s"] for record in self.edit_history
                     if record["component"] == name
                     and self.round - record["round"] <= self.prune_window]
            best = max(gains) if gains else -math.inf
            if best <= 0:
                targets.append(name)
        return targets

    def _propose_action(self) -> Dict[str, Any]:
        slot = self.next_slot
        explore = bool(self.round_stalled and slot < self.exploration_slots)
        return {
            "kind": "propose", "candidate_id": f"t{self.round}c{slot}",
            "round": self.round, "slot": slot,
            "max_edits": edit_budget(self.round, self.rounds, self.b_min, self.b_max),
            "explore": explore, "stalled": bool(self.round_stalled),
            "unexplored": list(self.round_unexplored),
            "prune_targets": list(self.prune_targets),
            "components": list(self.components),
            "skill": self.incumbent.text,
            "target": self.target, "component": self.component,
            "delta": self.delta, "history": self._history_digest(),
        }

    def _screen_action(self, item: Dict[str, Any]) -> Dict[str, Any]:
        return {"kind": "screen", "candidate_id": item["id"], "skill": item["text"],
                "edits": [dict(edit) for edit in item["edits"]],
                "components": [edit["component"] for edit in item["edits"]],
                "samples": list(self.samples), "round": self.round}

    def _evaluate_action(self, item: Dict[str, Any], sample_id: str) -> Dict[str, Any]:
        return {"kind": "evaluate", "candidate_id": item["id"],
                "sample_id": sample_id, "phase": "round", "round": self.round,
                "skill": item["text"]}

    def _history_digest(self) -> List[Dict[str, Any]]:
        keys = ("round", "candidate", "components", "delta_s", "delta_c",
                "accepted", "reason")
        return [{key: record.get(key) for key in keys}
                for record in self.candidate_records[-8:]]

    # -- apply -----------------------------------------------------------
    def _apply_evaluate(self, action: Dict[str, Any], result: Dict[str, Any]) -> None:
        if "score" not in result:
            raise LoopError("evaluate result requires score")
        score = result["score"]
        if not isinstance(score, (int, float)) or isinstance(score, bool):
            raise LoopError("score must be a number")
        if not 0 <= float(score) <= 1:
            raise LoopError("score must be between 0 and 1")
        tokens = result.get("tokens")
        if tokens is not None and (not isinstance(tokens, int) or isinstance(tokens, bool)
                                   or tokens < 0):
            raise LoopError("tokens must be a non-negative integer")
        if not self.budget.can_spend("target_runs"):
            raise LoopError("target_runs budget exhausted")
        sample_id = str(action.get("sample_id") or "")
        if sample_id not in self.samples:
            raise LoopError(f"unknown sample {sample_id!r}")
        phase = action.get("phase")
        if phase == "seed":
            trial = action.get("trial")
            if not isinstance(trial, int) or isinstance(trial, bool) \
                    or not 0 <= trial < self.noise_trials:
                raise LoopError("seed evaluate requires a valid trial index")
            if sample_id in self.seed_scores[trial]:
                raise LoopError(f"sample {sample_id!r} already evaluated in trial {trial}")
            self.seed_scores[trial][sample_id] = float(score)
            if tokens is not None:
                self.seed_tokens[trial][sample_id] = int(tokens)
        elif phase == "round":
            item = self._candidate(str(action.get("candidate_id") or ""))
            if item["screen"] is None or item["screen"].get("ok") is not True:
                raise LoopError("candidate must pass the screen before evaluation")
            if sample_id in item["scores"]:
                raise LoopError(
                    f"sample {sample_id!r} already evaluated for {item['id']!r}")
            item["scores"][sample_id] = float(score)
            if tokens is not None:
                item["tokens"][sample_id] = int(tokens)
            self.evaluated += 1
        else:
            raise LoopError(f"unknown evaluate phase {phase!r}")
        self.budget.spend("target_runs")
        if tokens is not None:
            self.budget.used["tokens"] = self.budget.spent("tokens") + tokens
        self.step += 1

    def _apply_propose(self, action: Dict[str, Any], result: Dict[str, Any]) -> None:
        if self.phase != "propose":
            raise LoopError("no propose action pending")
        slot = action.get("slot")
        if slot != self.next_slot:
            raise LoopError(f"propose slot {slot!r} is not the pending slot {self.next_slot}")
        if int(action.get("round", -1)) != self.round:
            raise LoopError(
                f"propose round {action.get('round')!r} is not the current round {self.round}")
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise LoopError("propose result requires candidate text")
        if text.strip() == self.incumbent.text.strip():
            raise LoopError("propose result is identical to the incumbent")
        raw_edits = result.get("edits")
        if not isinstance(raw_edits, list) or not raw_edits:
            raise LoopError("propose result requires a non-empty edits list")
        limit = edit_budget(self.round, self.rounds, self.b_min, self.b_max)
        if len(raw_edits) > limit:
            raise LoopError(
                f"propose returned {len(raw_edits)} edits; round budget is {limit}")
        edits: List[Dict[str, str]] = []
        for item in raw_edits:
            if not isinstance(item, dict):
                raise LoopError("each edit must be an object")
            name = item.get("component")
            if name not in self.components:
                raise LoopError(
                    f"edit component must be one of {sorted(self.components)}, got {name!r}")
            edits.append({"component": str(name),
                          "hypothesis": str(item.get("hypothesis") or ""),
                          "diff": str(item.get("diff") or "")})
        candidate = {
            "id": f"t{self.round}c{slot}", "text": text, "edits": edits,
            "slot": slot, "explore": bool(action.get("explore")),
            "explore_ok": any(edit["component"] in self.round_unexplored
                              for edit in edits),
            "screen": None, "scores": {}, "tokens": {},
        }
        self.round_candidates.append(candidate)
        self.next_slot = slot + 1
        self.budget.spend("worker_calls")

    def _apply_screen(self, action: Dict[str, Any], result: Dict[str, Any]) -> None:
        item = self._candidate(str(action.get("candidate_id") or ""))
        if item["screen"] is not None:
            raise LoopError(f"candidate {item['id']!r} already screened")
        ok = result.get("ok")
        if not isinstance(ok, bool):
            raise LoopError("screen result requires boolean ok")
        reason = str(result.get("reason") or "")
        item["screen"] = {"ok": ok, "reason": reason}
        self.budget.spend("worker_calls")
        if not ok:
            self.screened_out += 1
            detail = f"critic_reject: {reason}" if reason else "critic_reject"
            self.candidate_records.append({
                "round": self.round, "candidate": item["id"],
                "components": [edit["component"] for edit in item["edits"]],
                "delta_s": None, "delta_c": None, "accepted": False,
                "reason": detail,
            })
            self._record_decision(item, accepted=False, reason=detail, score=None)

    # -- selection -------------------------------------------------------
    def _decide(self) -> None:
        incumbent_score = _mean(self.incumbent.scores.values())
        incumbent_cost = self._mean_cost(self.incumbent.id)
        decisions: List[Dict[str, Any]] = []
        for item in self.round_candidates:
            if item["screen"] is None or item["screen"].get("ok") is not True:
                continue
            if len(item["scores"]) != len(self.samples):
                raise LoopError(f"candidate {item['id']!r} is not fully evaluated")
            score = _mean(item["scores"].values())
            cost = self._mean_cost_of(item["tokens"])
            delta_s = score - incumbent_score
            delta_c = 0.0
            if incumbent_cost and cost is not None:
                delta_c = (cost - incumbent_cost) / incumbent_cost
            novelty = self._novelty(item)
            if score < self.best_score - self.delta:
                admissible = False
                reason = (f"below noise-adjusted floor: S' {score:.4f} < "
                          f"S* {self.best_score:.4f} - delta {self.delta:.4f}")
            elif delta_s > self.delta:
                allowance = self.beta0 + self.beta1 * delta_s
                admissible = delta_c <= allowance
                reason = (f"gain {delta_s:+.4f} > delta {self.delta:.4f}; cost change "
                          f"{delta_c:+.3f} {'<=' if admissible else '>'} allowance "
                          f"{allowance:.3f}")
            else:
                shaped = self.w_s * delta_s - self.w_c * delta_c + self.w_n * novelty
                admissible = shaped > 0
                reason = (f"gain {delta_s:+.4f} within delta {self.delta:.4f}; shaped "
                          f"{shaped:+.4f} {'>' if admissible else '<='} 0 "
                          f"(novelty {novelty})")
            decisions.append({"cand": item, "admissible": admissible, "reason": reason,
                              "score": score, "delta_s": delta_s, "delta_c": delta_c})
        winner = None
        for item in decisions:
            if item["admissible"] and (winner is None or item["score"] > winner["score"]):
                winner = item
        winner_id: Optional[str] = None
        for item in decisions:
            candidate = item["cand"]
            accepted = winner is not None and candidate["id"] == winner["cand"]["id"]
            if accepted:
                winner_id = candidate["id"]
                for edit in candidate["edits"]:
                    name = edit["component"]
                    self.accepted_counts[name] = self.accepted_counts.get(name, 0) + 1
            for edit in candidate["edits"]:
                self.edit_history.append({
                    "round": self.round, "candidate": candidate["id"],
                    "component": edit["component"], "hypothesis": edit["hypothesis"],
                    "delta_s": item["delta_s"], "delta_c": item["delta_c"],
                    "accepted": accepted,
                })
            self.candidate_records.append({
                "round": self.round, "candidate": candidate["id"],
                "components": [edit["component"] for edit in candidate["edits"]],
                "delta_s": item["delta_s"], "delta_c": item["delta_c"],
                "accepted": accepted, "reason": item["reason"],
            })
            self._record_decision(candidate, accepted=accepted,
                                  reason=item["reason"], score=item["score"])
        if winner is not None:
            candidate = winner["cand"]
            snapshot = Snapshot.from_text(
                candidate["id"], candidate["text"], target=self.target,
                component=self.component, parent=self.incumbent.id,
            )
            snapshot.scores = dict(candidate["scores"])
            snapshot.status = "winner"
            self.incumbent = snapshot
            self.costs[candidate["id"]] = dict(candidate["tokens"])
            self.best_score = max(self.best_score, winner["score"])
            self.winners += 1
        if self.decision_log is not None:
            self.decision_log.record(
                self.id, "round", run=self.run_id, step=self.step,
                candidate=winner_id or self.incumbent.id,
                parent=self.incumbent.parent or "",
                score=_mean(self.incumbent.scores.values()),
                baseline=incumbent_score, accepted=winner is not None,
                reason=f"round {self.round} selected {winner_id or 'incumbent'}",
            )
        self.incumbent_history.append(_mean(self.incumbent.scores.values()))
        self.round += 1
        self.round_candidates = []
        self.next_slot = 0
        self.phase = "round"

    def _novelty(self, item: Dict[str, Any]) -> int:
        names = {edit["component"] for edit in item["edits"]
                 if edit["component"] in self.structural_components}
        return sum(1 for name in names if self.accepted_counts.get(name, 0) == 0)

    def _mean_cost(self, candidate_id: str) -> Optional[float]:
        return self._mean_cost_of(self.costs.get(candidate_id) or {})

    def _mean_cost_of(self, tokens: Dict[str, Any]) -> Optional[float]:
        values = [float(tokens[sid]) for sid in self.samples if sid in tokens]
        if len(values) != len(self.samples):
            return None
        return _mean(values)

    def _candidate(self, candidate_id: str) -> Dict[str, Any]:
        for item in self.round_candidates:
            if item["id"] == candidate_id:
                return item
        raise LoopError(f"unknown round candidate {candidate_id!r}")

    def _record_decision(self, item: Dict[str, Any], *, accepted: bool,
                         reason: str, score: Optional[float]) -> None:
        if self.decision_log is None:
            return
        self.decision_log.record(
            self.id, "select", run=self.run_id, step=self.step,
            candidate=item["id"], parent=self.incumbent.id,
            score=score, baseline=_mean(self.incumbent.scores.values()),
            accepted=accepted, reason=reason,
        )

    # -- result ----------------------------------------------------------
    def best_snapshot(self) -> Snapshot:
        return self.incumbent

    def result(self) -> Dict[str, Any]:
        return {
            "loop": self.id,
            "best_id": self.incumbent.id,
            "best_skill": self.incumbent.text,
            "best_score": _mean(self.incumbent.scores.values()),
            "seed_score": self.incumbent_history[0] if self.incumbent_history else None,
            "delta": self.delta,
            "noise_band": self.noise_band,
            "noise_trials": self.noise_trials,
            "rounds": self.rounds,
            "round": self.round,
            "accepted_rounds": self.winners,
            "candidates_evaluated": self.evaluated,
            "screened_out": self.screened_out,
            "phase": self.phase,
            "calls": self.budget.spent("target_runs"),
            "worker_calls": self.budget.spent("worker_calls"),
            "tokens": self.budget.spent("tokens"),
            "budget": self.budget.to_dict(),
            "stop_reason": self.stop_reason,
            "samples": list(self.samples),
            "target": self.target,
            "component": self.component,
            "components": list(self.components),
            "structural_components": list(self.structural_components),
            "prune_targets": list(self.prune_targets),
            "incumbent_history": list(self.incumbent_history),
            "history": self._history_digest(),
        }

    # -- persistence -----------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "state_schema": RRSI_STATE_SCHEMA,
            "loop": self.id,
            "seed_skill": self.seed_skill,
            "samples": list(self.samples),
            "rounds": self.rounds,
            "candidates": self.candidates,
            "b_min": self.b_min,
            "b_max": self.b_max,
            "stall_window": self.stall_window,
            "prune_window": self.prune_window,
            "exploration_slots": self.exploration_slots,
            "noise_band": self.noise_band,
            "noise_trials": self.noise_trials,
            "noise_z": self.noise_z,
            "beta0": self.beta0,
            "beta1": self.beta1,
            "w_s": self.w_s,
            "w_c": self.w_c,
            "w_n": self.w_n,
            "components": list(self.components),
            "structural_components": list(self.structural_components),
            "seed": self.seed,
            "target": self.target,
            "component": self.component,
            "incumbent": self.incumbent.to_dict(),
            "costs": {key: dict(value) for key, value in self.costs.items()},
            "seed_scores": [dict(trial) for trial in self.seed_scores],
            "seed_tokens": [dict(trial) for trial in self.seed_tokens],
            "delta": self.delta,
            "best_score": self.best_score,
            "phase": self.phase,
            "round": self.round,
            "round_candidates": [self._candidate_to_dict(item)
                                 for item in self.round_candidates],
            "round_stalled": self.round_stalled,
            "round_unexplored": list(self.round_unexplored),
            "prune_targets": list(self.prune_targets),
            "next_slot": self.next_slot,
            "edit_history": [dict(record) for record in self.edit_history],
            "candidate_records": [dict(record) for record in self.candidate_records],
            "incumbent_history": list(self.incumbent_history),
            "accepted_counts": dict(self.accepted_counts),
            "winners": self.winners,
            "screened_out": self.screened_out,
            "evaluated": self.evaluated,
            "stop_reason": self.stop_reason,
            "step": self.step,
            "budget": self.budget.to_dict(),
            "decision_log": str(self.decision_log.path) if self.decision_log else None,
            "run_id": self.run_id,
        }

    @staticmethod
    def _candidate_to_dict(item: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": item["id"], "text": item["text"],
                "edits": [dict(edit) for edit in item["edits"]],
                "slot": item["slot"], "explore": item["explore"],
                "explore_ok": item["explore_ok"],
                "screen": dict(item["screen"]) if item["screen"] else None,
                "scores": dict(item["scores"]), "tokens": dict(item["tokens"])}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RrsiLoop":
        if data.get("state_schema") not in (None, RRSI_STATE_SCHEMA):
            raise LoopError("rrsi state schema mismatch")
        loop = cls(
            seed_skill=str(data.get("seed_skill") or ""),
            samples=list(data.get("samples") or []),
            rounds=int(data.get("rounds") or 6),
            candidates=int(data.get("candidates") or 2),
            b_min=int(data.get("b_min") or 1),
            b_max=int(data.get("b_max") or 3),
            stall_window=int(data.get("stall_window") or 3),
            prune_window=int(data.get("prune_window") or 4),
            exploration_slots=int(data.get("exploration_slots") or 0),
            noise_band=float(data.get("noise_band") or 0.0),
            noise_trials=int(data.get("noise_trials") or 1),
            noise_z=float(data.get("noise_z") or 2.0),
            beta0=float(data.get("beta0") or 0.0),
            beta1=float(data.get("beta1") or 0.0),
            w_s=float(data.get("w_s") or 0.0),
            w_c=float(data.get("w_c") or 0.0),
            w_n=float(data.get("w_n") or 0.0),
            components=list(data.get("components") or DEFAULT_COMPONENTS),
            structural_components=list(data.get("structural_components") or DEFAULT_STRUCTURAL),
            seed=int(data.get("seed") or 0),
            target=str(data.get("target") or ""),
            component=str(data.get("component") or ""),
            budget=Budget.from_dict(data.get("budget")),
        )
        loop.incumbent = Snapshot.from_dict(data.get("incumbent") or {})
        loop.costs = {
            str(key): {str(sid): float(value) for sid, value in (row or {}).items()}
            for key, row in (data.get("costs") or {}).items()
        }
        loop.seed_scores = [
            {str(sid): float(value) for sid, value in (trial or {}).items()}
            for trial in (data.get("seed_scores") or [])
        ]
        loop.seed_tokens = [
            {str(sid): int(value) for sid, value in (trial or {}).items()}
            for trial in (data.get("seed_tokens") or [])
        ]
        while len(loop.seed_scores) < loop.noise_trials:
            loop.seed_scores.append({})
        while len(loop.seed_tokens) < loop.noise_trials:
            loop.seed_tokens.append({})
        loop.delta = float(data.get("delta") or 0.0)
        raw_best = data.get("best_score")
        loop.best_score = None if raw_best is None else float(raw_best)
        loop.phase = str(data.get("phase") or "seed")
        loop.round = int(data.get("round") or 0)
        loop.round_candidates = [
            {"id": str(item["id"]), "text": str(item.get("text") or ""),
             "edits": [dict(edit) for edit in item.get("edits") or []],
             "slot": int(item.get("slot") or 0),
             "explore": bool(item.get("explore")),
             "explore_ok": bool(item.get("explore_ok")),
             "screen": dict(item["screen"]) if item.get("screen") else None,
             "scores": {str(sid): float(value)
                        for sid, value in (item.get("scores") or {}).items()},
             "tokens": {str(sid): int(value)
                        for sid, value in (item.get("tokens") or {}).items()}}
            for item in data.get("round_candidates") or []
        ]
        loop.round_stalled = bool(data.get("round_stalled"))
        loop.round_unexplored = list(data.get("round_unexplored") or [])
        loop.prune_targets = list(data.get("prune_targets") or [])
        loop.next_slot = int(data.get("next_slot") or 0)
        loop.edit_history = [dict(record) for record in data.get("edit_history") or []]
        loop.candidate_records = [dict(record)
                                  for record in data.get("candidate_records") or []]
        loop.incumbent_history = [float(value)
                                  for value in data.get("incumbent_history") or []]
        loop.accepted_counts = {str(key): int(value)
                                for key, value in (data.get("accepted_counts") or {}).items()}
        loop.winners = int(data.get("winners") or 0)
        loop.screened_out = int(data.get("screened_out") or 0)
        loop.evaluated = int(data.get("evaluated") or 0)
        loop.stop_reason = data.get("stop_reason")
        loop.step = int(data.get("step") or 0)
        if data.get("decision_log"):
            loop.decision_log = DecisionLog(str(data["decision_log"]))
        loop.run_id = str(data.get("run_id") or "")
        return loop
