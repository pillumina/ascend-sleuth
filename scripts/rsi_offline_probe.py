#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线探针：GEPA 与对照在同一确定性求和场景上的小规模端到端实验。

这不是知识库改进实验：目标函数是固定的三个输入上的整数求和，候选是三个预设
表达式。它的用途是把「GEPA + control 的真实执行、逐样本读数、结果写回」跑通，
给工作区与 Observatory 提供同一组样本上的可比较记录。

对照与 GEPA 都评同一组样本（0、1、57）；分数只取 0/1。场景与
``experiments/alphaevolve_demo.py`` 的离线求和一致，便于跨算法比较。

用法：
  python3 scripts/rsi_offline_probe.py --json
  python3 scripts/rsi_offline_probe.py --record
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from exec_log_path import resolve_checkout_dir  # noqa: E402
from evolve.contracts import now_iso  # noqa: E402
from evolve.experiments import validate_experiment  # noqa: E402
from evolve.proposal_engine import GepaPolicy, ProposalArchive, ProposalEngine  # noqa: E402
from evolve.store import open_store  # noqa: E402

SEED = "sum(range(n))"
FORMS = {
    SEED: lambda n: n,
    "sum(range(n + 1))": lambda n: n + 1,
    "n * (n + 1) // 2": lambda n: 3,
}
TRAIN = (3, 8, 15)
HOLDOUT = (0, 1, 57)
SAMPLE_IDS = [f"n={n}" for n in HOLDOUT]


def evaluate_input(source: str, n: int) -> int:
    if source not in FORMS:
        raise ValueError(f"unexpected expression: {source!r}")
    value = int(eval(source, {"__builtins__": {}, "sum": sum, "range": range}, {"n": n}))
    return int(value == sum(range(1, n + 1)))


def evaluate(source: str, inputs) -> dict:
    cost = FORMS[source]
    correct = all(evaluate_input(source, n) for n in inputs)
    return {"correct": int(correct), "objective": 1 / sum(cost(n) for n in inputs)}


def _draft(source: str, index: int) -> dict:
    return {
        "target_kind": "tooling",
        "target_component": "tooling",
        "summary": f"离线求和表达式 {index}",
        "change": {"files": ["scripts/sum_task.py"], "diff": source},
        "expected": "triangular sum",
        "risk": "fixture",
        "rollback": "restore expression",
    }


def run_gepa(workdir: Path) -> dict:
    engine = ProposalEngine(ProposalArchive(workdir / "proposals.jsonl"))
    order = ["sum(range(n + 1))", "n * (n + 1) // 2"]
    state = {"index": 0, "calls": 0}

    def proposer(parent, failures, round_number):
        source = order[min(state["index"], len(order) - 1)]
        state["index"] += 1
        state["calls"] += 1
        return [_draft(source, state["index"])]

    def evaluator(proposal, samples):
        scores = evaluate(proposal.artifact["diff"], TRAIN)
        return scores, {sample: "fixture" for sample in samples}

    result = engine.run(
        proposer, evaluator, ["correct", "objective"],
        max_rounds=3, population=2, max_evaluations=3, policy=GepaPolicy(),
    )
    selected = result.get("selected")
    source = selected["artifact"]["diff"] if selected else SEED
    return {
        "source": source,
        "selected": selected.get("id") if selected else "",
        "evaluations": engine.evaluations,
        "worker_calls": state["calls"],
        "variants": sorted({proposal.artifact.get("diff") for proposal in engine.proposals}),
    }


def _experiment_row(algorithm: str, version: str, before: dict, after: dict,
                    reason: str, budget: dict, seed: int) -> dict:
    b = sum(1 for sid, value in before.items() if value == 0 and after[sid] == 1)
    c = sum(1 for sid, value in before.items() if value == 1 and after[sid] == 0)
    record = {
        "target_kind": "tooling",
        "target_component": "tooling",
        "algorithm": algorithm,
        "algorithm_version": version,
        "execution": "manual",
        "eval_ready": True,
        "exploratory": True,
        "decision": "insufficient",
        "summary": f"离线探针 · 求和场景 · {algorithm}",
        "samples": SAMPLE_IDS,
        "baseline": {"score": sum(before.values()) / len(before), "samples": SAMPLE_IDS,
                     "per_sample": before},
        "candidate": {"score": sum(after.values()) / len(after), "samples": SAMPLE_IDS,
                      "per_sample": after},
        "budget": budget,
        "seed": seed,
    }
    return validate_experiment(record)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="写回 RSIStore")
    parser.add_argument("--root", default=".", help="检出根")
    parser.add_argument("--base", default=None, help="RSIStore 目录（默认锚主检出）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    base = Path(args.base).resolve() if args.base else None
    before = {f"n={n}": evaluate_input(SEED, n) for n in HOLDOUT}

    with tempfile.TemporaryDirectory(prefix="rsi-offline-") as temp:
        gepa = run_gepa(Path(temp))
    after = {f"n={n}": evaluate_input(gepa["source"], n) for n in HOLDOUT}

    payload = {
        "seedExpression": SEED,
        "selectedExpression": gepa["source"],
        "train": list(TRAIN),
        "holdout": list(HOLDOUT),
        "perSample": {"baseline": before, "candidate": after},
        "evaluations": gepa["evaluations"],
        "workerCalls": gepa["worker_calls"],
        "variants": gepa["variants"],
        "recorded": [],
    }

    if args.record:
        if base is None:
            path, _where, _rel = resolve_checkout_dir("evolve", root)
            base = path or root / ".s2-replay" / "evolve"
        store = open_store(base)
        control_experiment = _experiment_row(
            "baseline", "control", before, dict(before),
            "对照臂：只评种子表达式，不提案。离线确定性场景，用于验证读数契约。",
            {"target_runs": len(HOLDOUT)}, 0)
        control_experiment["at"] = now_iso()
        control_proposal = {
            "id": "P-OFFLINE-CONTROL", "target": "tooling", "component": "tooling",
            "summary": "离线探针 · 求和场景 · 对照", "artifact_kind": "code",
            "artifact": {"files": ["scripts/sum_task.py"], "diff": SEED},
            "expected": "保持不变", "risk": "fixture", "rollback": "none",
            "status": "evaluated",
        }
        control_event = store.record_experiment(
            control_proposal, control_experiment,
            {"decision": "insufficient", "reason": control_experiment["summary"],
             "b": 0, "c": 0, "n": len(SAMPLE_IDS)},
            {"samples": [{"id": sid} for sid in SAMPLE_IDS]},
            {"arms": {"baseline": SAMPLE_IDS, "candidate": SAMPLE_IDS}},
            "insufficient", experiment_id="EX-OFFLINE-CONTROL-SUM")

        gepa_experiment = _experiment_row(
            "gepa", "proposal-loop-v1", before, after,
            "GEPA 在三个训练输入上评估预设候选并按 Pareto 选择；最终表达式在独立输入上复评。"
            "离线确定性场景，用于验证执行与读数，不代表知识库改进。",
            {"target_runs": gepa["evaluations"] + len(HOLDOUT), "worker_calls": gepa["worker_calls"]}, 0)
        gepa_experiment["at"] = now_iso()
        gepa_proposal = {
            "id": "P-OFFLINE-GEPA", "target": "tooling", "component": "tooling",
            "summary": "离线探针 · 求和场景 · GEPA", "artifact_kind": "code",
            "artifact": {"files": ["scripts/sum_task.py"], "diff": gepa["source"]},
            "expected": "triangular sum", "risk": "fixture", "rollback": "restore expression",
            "status": "evaluated",
        }
        gepa_event = store.record_experiment(
            gepa_proposal, gepa_experiment,
            {"decision": "insufficient", "reason": gepa_experiment["summary"],
             "b": sum(1 for sid in SAMPLE_IDS if before[sid] == 0 and after[sid] == 1),
             "c": sum(1 for sid in SAMPLE_IDS if before[sid] == 1 and after[sid] == 0),
             "n": len(SAMPLE_IDS)},
            {"samples": [{"id": sid} for sid in SAMPLE_IDS]},
            {"arms": {"baseline": SAMPLE_IDS, "candidate": SAMPLE_IDS}},
            "insufficient", experiment_id="EX-OFFLINE-GEPA-SUM")
        payload["recorded"] = [
            {"experimentId": control_event.get("experiment_id"),
             "eventId": control_event.get("event_id")},
            {"experimentId": gepa_event.get("experiment_id"),
             "eventId": gepa_event.get("event_id")},
        ]
        payload["store"] = str(store.path)

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"seed: {SEED}")
        print(f"selected: {gepa['source']}")
        print(f"baseline: {before}")
        print(f"candidate: {after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
