# -*- coding: utf-8 -*-
"""Deterministic Workspace V2 acceptance run.

This is a functional harness, not a model-driven research experiment. It uses the
real GEPA state machine and real audited sample IDs, with a deterministic
proposer/evaluator so the full tree and record path can be exercised offline.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.loops.registry import get_loop  # noqa: E402
from evolve.store import open_store  # noqa: E402
from evolve.workspace import Workspace  # noqa: E402
from evolve.workspace.package import record_result  # noqa: E402

BASE = ROOT / ".s2-replay" / "evolve-v2-acceptance"
EXPERIMENT = "EX-ACCEPTANCE-GEPA"
SEED = ROOT / "skills/diagnose/SKILL.md"


def selected_seed() -> str:
    return "".join(SEED.read_text(encoding="utf-8").splitlines(keepends=True)[:20])


def run_arm(name: str, population: int, seed: int = 7):
    samples = ["13934", "16446"]
    loop = get_loop("gepa").factory({
        "seed_text": selected_seed(), "data": {"eval": samples}, "target": "skill",
        "component": "skills/diagnose/SKILL.md", "seed": seed,
        "target_runs": 12, "worker_calls": 4, "population": population,
        "min_score": 0.0,
    })
    counter = 0
    while True:
        action = loop.next_action()
        if action["kind"] == "stop":
            break
        if action["kind"] == "evaluate":
            text = action["skill"]
            # Functional contract: later deterministic variants score higher.
            score = 0.25
            if "ACCEPTANCE-2" in text:
                score = 1.0
            elif "ACCEPTANCE-1" in text:
                score = 0.75
            loop.apply(action, {"score": score,
                                "feedback": "deterministic acceptance " + str(score)})
            continue
        counter += 1
        parent = action["skill"]
        marker = f"\n<!-- ACCEPTANCE-{min(counter, 2)} -->\n"
        loop.apply(action, {"text": parent + marker})
    return loop


def main() -> int:
    BASE.mkdir(parents=True, exist_ok=True)
    os.environ["SLEUTH_RSI_STORE_PATH"] = str(BASE / "rsi-events.jsonl")
    ws = Workspace(ROOT, BASE)
    loops = {"A": run_arm("A", 2), "B": run_arm("B", 4)}
    for arm, loop in loops.items():
        run_dir = BASE / f"acceptance-{arm.lower()}"
        run_dir.mkdir(exist_ok=True)
        (run_dir / "state.json").write_text(
            json.dumps(loop.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    best = loops["B"].best()
    proposal = {
        "id": "P-ACCEPTANCE-GEPA",
        "target": "skill", "component": "skills/diagnose/SKILL.md",
        "summary": "Deterministic functional acceptance candidate",
        "artifact": {"files": ["skills/diagnose/SKILL.md"],
                     "diff": best.skill, "captured": False},
        "scores": dict(best.scores),
        "status": "evaluated", "decision": "insufficient",
    }
    experiment = {
        "target_kind": "skill", "target_component": "skills/diagnose/SKILL.md",
        "algorithm": "gepa", "algorithm_version": "functional-acceptance",
        "execution": "manual", "eval_profile_id": "arena", "eval_ready": True,
        "decision": "insufficient", "summary": "Workspace V2 deterministic acceptance",
        "samples": ["13934", "16446"],
        "baseline": {"score": 0.25, "samples": ["13934", "16446"],
                     "per_sample": {"13934": 1, "16446": 0}},
        "candidate": {"score": sum(best.scores.values()) / len(best.scores),
                      "samples": ["13934", "16446"],
                      "per_sample": {k: int(v) for k, v in best.scores.items()}},
    }
    payload = {
        "runId": "RUN-ACCEPTANCE-GEPA",
        "proposal": proposal,
        "experiment": experiment,
        "conclusion": {"decision": "insufficient",
                       "reason": "Deterministic functional acceptance only; not a performance experiment."},
        "tasks": {"samples": [{"id": "13934"}, {"id": "16446"}]},
        "collected": {"arms": {"baseline": ["13934", "16446"],
                               "candidate": ["13934", "16446"]}},
        "decision": "insufficient",
    }
    recorded = record_result(ws, payload, origin="manual", evidence="deterministic acceptance")
    experiment_id = recorded.get("experimentId") or EXPERIMENT
    for arm in ("a", "b"):
        (BASE / f"acceptance-{arm}" / "recorded.json").write_text(
            json.dumps({"experiment_id": experiment_id}), encoding="utf-8")
    print(json.dumps({"base": str(BASE), "experiment": EXPERIMENT,
                      "recorded": recorded, "arms": {
                          arm: {"population": loop.population,
                                "candidates": len(loop.candidates),
                                "state": str(BASE / f"acceptance-{arm.lower()}" / "state.json")}
                          for arm, loop in loops.items()}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
