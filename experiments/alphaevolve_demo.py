"""Offline script-search fixture. Run with python experiments/alphaevolve_demo.py.

``--scenario`` 读一份 YAML/JSON 场景（表达式、训练/复评输入、分箱与预算），不传时用
本文件内置的求和场景。场景只决定输入与成本口径，不改变 AlphaEvolve 的选择架构。
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from time import perf_counter

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evolve.alphaevolve import AlphaEvolvePolicy
from evolve.proposal_engine import ProposalArchive, ProposalEngine, GepaPolicy
from evolve.loops.proposal import ProposalLoop
from recording import add_record_option, experiment_store, record_comparison

# Execute only these immutable fixture expressions. Cost counts arithmetic operations.
FORMS = {
    "sum(range(n))": lambda n: n,
    "sum(range(n + 1))": lambda n: n + 1,
    "n * (n + 1) // 2": lambda n: 3,
}
TRAIN = (3, 8, 15)
HOLDOUT = (0, 1, 57)
DIMENSIONS = {"size": [17]}
BUDGET = 3
ARMS = ("repair", "alphaevolve", "repair-alphaevolve", "repair-gepa")


def _ops(expression):
    return lambda n: int(eval(expression, {"__builtins__": {}}, {"n": n}))


def load_scenario(path):
    """读取场景；只接受本文件能安全求值的表达式与整数输入。"""
    raw_text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() == ".json":
        raw = json.loads(raw_text)
    else:
        raw = yaml.safe_load(raw_text)
    if not isinstance(raw, dict):
        raise ValueError("scenario must be an object")
    expressions = raw.get("expressions")
    if not isinstance(expressions, list) or len(expressions) < 2:
        raise ValueError("scenario.expressions must list at least two expressions")
    forms = {}
    for item in expressions:
        if not isinstance(item, dict):
            raise ValueError("scenario.expressions items must be objects")
        source, ops = item.get("source"), item.get("ops")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("scenario.expressions.source is required")
        if not isinstance(ops, str) or not ops.strip():
            raise ValueError("scenario.expressions.ops is required")
        if source in forms:
            raise ValueError(f"duplicate expression: {source}")
        forms[source] = _ops(ops)
    train = tuple(int(value) for value in raw.get("train") or ())
    holdout = tuple(int(value) for value in raw.get("holdout") or ())
    if not train or not holdout:
        raise ValueError("scenario.train and scenario.holdout are required")
    dimensions = raw.get("dimensions") or {"size": [17]}
    if not isinstance(dimensions, dict):
        raise ValueError("scenario.dimensions must be an object")
    for name, edges in dimensions.items():
        if not isinstance(edges, list) or not all(
                isinstance(value, (int, float)) for value in edges):
            raise ValueError(f"scenario.dimensions.{name} must be a number list")
    budget = raw.get("budget", 3)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 1:
        raise ValueError("scenario.budget must be a positive integer")
    arm = raw.get("arm", "alphaevolve")
    if arm not in ARMS:
        raise ValueError(f"scenario.arm must be one of {list(ARMS)}")
    return {"forms": forms, "train": train, "holdout": holdout,
            "dimensions": dimensions, "budget": budget, "arm": arm,
            "arms": raw.get("arms") or [arm]}



def evaluate_input(source, n):
    if source not in FORMS:
        raise ValueError("unexpected expression")
    return int(eval(source, {"__builtins__": {}, "sum": sum, "range": range}, {"n": n})
               == sum(range(1, n + 1)))


def evaluate(source, inputs):
    cost = FORMS[source]
    correct = all(evaluate_input(source, n) for n in inputs)
    return {"correct": int(correct), "objective": 1 / sum(cost(n) for n in inputs),
            "size": len(source)}


def run(directory, arm, seed=None, budget=3, dimensions=None):
    start = perf_counter()
    engine = ProposalEngine(ProposalArchive(directory / (arm + ".jsonl")))
    policy = GepaPolicy() if arm.endswith("gepa") else AlphaEvolvePolicy(
        dimensions=dimensions or {"size": [17]})
    loop = ProposalLoop(engine, ["correct", "objective"], max_evaluations=budget, policy=policy)
    if seed is not None:
        imported = engine.add(seed["draft"])
        if imported.status != "candidate":
            raise ValueError(imported.errors)
    sources = list(FORMS)
    original = sources[0]
    calls = 0
    first_optimum = None
    while True:
        action = loop.next_action()
        if action["kind"] == "stop":
            break
        if action["kind"] == "reflect":
            parent = loop.parent_proposal()
            base = parent.artifact["diff"] if parent else original
            source = sources[1] if arm == "repair" else sources[-1]
            if base not in FORMS:
                raise ValueError("unexpected parent expression")
            calls += 1
            loop.apply(action, {"draft": {"target_kind": "tooling", "target_component": "tooling",
                        "summary": "sum integers", "change": {"files": ["scripts/sum_task.py"], "diff": source},
                        "expected": "triangular sum", "risk": "fixture", "rollback": "restore expression"}})
        else:
            proposal = loop.proposal(action["proposal_id"])
            scores = evaluate(proposal.artifact["diff"], TRAIN)
            if first_optimum is None and proposal.artifact["diff"] == sources[-1]:
                first_optimum = loop.evaluations + 1
            if isinstance(policy, GepaPolicy):
                scores.pop("size")
            loop.apply(action, {"scores": scores})
            if arm == "repair":
                break
    chosen = loop.result()["selected"]
    if chosen is None:
        raise ValueError([p.errors for p in engine.proposals])
    source = chosen["artifact"]["diff"]
    variants = sorted({p.artifact["diff"] for p in engine.proposals})
    return {
        "selected": chosen,
        "draft": loop.proposal(chosen["id"]).draft,
        "arm": arm, "script": source, "variants": variants, "diversity": len(variants),
        "evaluations": loop.evaluations, "first_optimum": first_optimum,
        "mock_calls": calls, "tokens": 0, "seconds": perf_counter() - start,
    }


def main():
    global FORMS, TRAIN, HOLDOUT, DIMENSIONS, BUDGET
    parser = argparse.ArgumentParser(description=__doc__)
    add_record_option(parser)
    parser.add_argument("--scenario", default=None,
                        help="YAML/JSON 场景：表达式、训练/复评输入、分箱与预算")
    parser.add_argument("--arm", action="append", choices=list(ARMS),
                        help="只跑指定臂，可重复；默认跑对照与三个优化臂")
    parser.add_argument("--label", default="",
                        help="写进实验标题的前缀，用于区分本次执行与历史导入")
    parser.add_argument("--origin", default="probe",
                        choices=["execution", "manual", "import", "probe"],
                        help="记录来源；通过执行包运行时用 execution")
    parser.add_argument("--package-id", default="",
                        help="执行包 id；origin=execution 时用于绑定")
    args = parser.parse_args()

    arms = list(ARMS)
    if args.scenario:
        scenario = load_scenario(args.scenario)
        FORMS = scenario["forms"]
        TRAIN = scenario["train"]
        HOLDOUT = scenario["holdout"]
        DIMENSIONS = scenario["dimensions"]
        BUDGET = scenario["budget"]
        arms = list(scenario["arms"])
    if args.arm:
        arms = args.arm
    if args.label:
        label = args.label
    else:
        label = ""
    package_digest = ""
    package_snapshot = {}
    if args.origin == "execution":
        if not args.package_id:
            parser.error("--origin execution requires --package-id")
        from evolve.workspace import Workspace
        from evolve.workspace.package import verify_package
        verified = verify_package(Workspace(str(ROOT)), args.package_id)
        package_digest = verified["digest"]
        package_snapshot = verified["manifest"].get("snapshot") or {}

    store = experiment_store(args.record, ROOT)
    baseline = None
    with tempfile.TemporaryDirectory() as temp:
        if store is not None and "repair" not in arms:
            # 只跑一个优化臂时，仍要有一份对照读数；它不写记录。
            base_dir = Path(temp) / "baseline"
            base_dir.mkdir()
            baseline = run(base_dir, "repair", budget=1, dimensions=DIMENSIONS)
            baseline.pop("selected")
            baseline.pop("draft")
            baseline.pop("variants")
        for arm in arms:
            root = Path(temp) / arm
            root.mkdir()
            if arm.startswith("repair-"):
                repair = run(root, "repair", budget=1, dimensions=DIMENSIONS)
                result = run(root, arm, seed=repair, budget=2, dimensions=DIMENSIONS)
                if result["first_optimum"] is not None:
                    result["first_optimum"] += repair["evaluations"]
                for key in ("evaluations", "mock_calls", "seconds"):
                    result[key] += repair[key]
                result["diversity"] = len(set(repair["variants"] + result["variants"]))
            else:
                result = run(root, arm, budget=BUDGET, dimensions=DIMENSIONS)
            result["heldout"] = evaluate(result["script"], HOLDOUT)
            selected = result.pop("selected")
            del result["draft"], result["variants"]
            if arm == "repair":
                baseline = result
            elif store is not None:
                original, optimized = baseline["script"], result["script"]
                title = (label + " · " if label else "") + f"离线求和对照（{arm}）"
                result["experiment_id"] = record_comparison(
                    store, selected, title=title,
                    algorithm="gepa" if arm.endswith("gepa") else "alphaevolve",
                    version="offline-sum-v1", before=original, after=optimized,
                    scores_before={f"n={n}": evaluate_input(original, n) for n in HOLDOUT},
                    scores_after={f"n={n}": evaluate_input(optimized, n) for n in HOLDOUT},
                    reason=("提案脚本预先指定表达式。该试跑用于验证候选交接和预算计数。"
                            + (f" 本次执行标签：{label}。" if label else "")),
                    origin=args.origin, package_id=args.package_id,
                    package_digest=package_digest,
                    inputs={"draft": package_snapshot.get("draft") or {},
                            "scenario": args.scenario or "builtin",
                            "train": list(TRAIN), "holdout": list(HOLDOUT),
                            "expressions": list(FORMS), "label": label},
                    costs={
                        "估算运算次数": (sum(FORMS[original](n) for n in HOLDOUT),
                                         sum(FORMS[optimized](n) for n in HOLDOUT)),
                        "候选评估次数": (baseline["evaluations"], result["evaluations"]),
                        "模拟提案次数": (baseline["mock_calls"], result["mock_calls"]),
                    },
                )
            print(json.dumps(result))


if __name__ == "__main__":
    main()
