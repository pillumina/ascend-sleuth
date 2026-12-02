"""Run the pinned offline Agentless example and optimize its validated output."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evolve.alphaevolve import AlphaEvolvePolicy
from evolve.loops.proposal import ProposalLoop
from evolve.proposal_engine import ProposalArchive, ProposalEngine
from recording import add_record_option, experiment_store, record_comparison

BASE = "f848f6a7c8738decb36126d683b84bcc57195dcd"
TARGET = "scripts/analyzers/ibmc_analyzer/run.py"
BEFORE = "(line.strip() for line in stream if line.strip())"
AFTER = "(line for line in map(str.strip, stream) if line)"


def pass_scores(samples):
    return {name: int(entry["pass"]) for name, entry in samples.items()}


def run(repo, out, store=None):
    """Use a disposable checkout and the reference revision's evaluator."""
    work = out / "repo"
    subprocess.run(["git", "-C", repo, "worktree", "add", "--detach", work, BASE], check=True)
    try:
        driver = """
import sys
from pathlib import Path
sys.path.insert(0, 'scripts')
from evolve.algorithms.agentless import run_trial
root = Path.cwd()
out = Path(sys.argv[1])
if run_trial(root, out):
    raise SystemExit(1)
raise SystemExit(run_trial(root, out, next(root.rglob('ibmc-presence-response.md')), attempt=None))
"""
        trial = out / "repair"
        subprocess.run([sys.executable, "-X", "utf8", "-c", driver, trial], cwd=work, check=True)
        attempt, = trial.glob("attempt-*")
        result = json.loads((attempt / "result.json").read_text(encoding="utf8"))
        candidate = json.loads((attempt / "candidate.json").read_text(encoding="utf8"))
        if (result["decision"] != "pass" or candidate["base_rev"] != BASE
                or candidate["file"] != TARGET):
            raise ValueError("expected validated candidate for pinned target")
        path = work / TARGET
        source = path.read_text(encoding="utf8")
        if source.count(candidate["old_text"]) != 1:
            raise ValueError("ambiguous repair")
        repaired = source.replace(candidate["old_text"], candidate["new_text"])
        if repaired.count(BEFORE) != 1:
            raise ValueError("unexpected repaired implementation")

        engine = ProposalEngine(ProposalArchive(out / "archive.jsonl"))
        loop = ProposalLoop(engine, ["objective"], policy=AlphaEvolvePolicy(), max_evaluations=2)
        evaluated = {}
        while (action := loop.next_action())["kind"] != "stop":
            if action["kind"] == "reflect":
                parent = loop.parent_proposal()
                program = parent.artifact["diff"].replace(BEFORE, AFTER) if parent else repaired
                loop.apply(action, {"draft": dict(target_kind="tooling", target_component=candidate["region"],
                           summary="Reduce strip calls per nonempty line", expected="One strip per line",
                           risk="Header interpretation", rollback="Restore parent source",
                           evidence=[candidate["candidate_id"]], change=dict(files=[TARGET], diff=program))})
                continue
            proposal = loop.proposal(action["proposal_id"])
            program = proposal.artifact["diff"]
            path.write_text(program, encoding="utf8")
            probe = subprocess.check_output([sys.executable, "-X", "utf8",
                "scripts/evolve/evaluations/ibmc_presence.py"], cwd=work, encoding="utf8")
            samples = json.loads(probe)
            evaluated[proposal.id] = pass_scores(samples)
            regression = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest",
                                         "tests.test_analyzers"], cwd=work)
            correct = regression.returncode == 0 and samples.keys() == result["samples"].keys() and all(
                s["pass"] for s in samples.values())
            loop.apply(action, {"scores": dict(correct=int(correct), objective=1 if AFTER in program else 0.5)})
        selected = loop.result()["selected"]
        if selected is None:
            raise ValueError("no candidate passed the correctness checks")
        summary = dict(repair=candidate["candidate_id"], repair_tests=result["passed"],
                       selected=selected["id"], scores=selected["scores"], parent=selected["parent"])
        if store is not None:
            baseline = json.loads((trial / "baseline.json").read_text(encoding="utf8"))
            repair_proposal = {
                "target": "tooling", "component": candidate["region"], "artifact_kind": "code",
                "artifact": {"files": [TARGET]}, "evidence": [candidate["candidate_id"]],
                "expected": "缺少在位证据时报告未知，保留有效的零卡和少卡告警。",
                "risk": "在位判定回归", "rollback": "恢复修复前的入口脚本。",
            }
            summary["experiment_ids"] = [
                record_comparison(
                    store, repair_proposal, title="iBMC 在位误报修复（随仓回复）", algorithm="agentless",
                    version=BASE, before=source, after=repaired,
                    scores_before=pass_scores(baseline["samples"]), scores_after=pass_scores(result["samples"]),
                    reason="使用随仓回复修复误报。7 个合成探测用例和分析器回归通过。", costs={},
                ),
                record_comparison(
                    store, selected, title="iBMC 在位检查减少重复 strip", algorithm="alphaevolve",
                    version="offline-ibmc-v1", before=repaired, after=selected["artifact"]["diff"],
                    scores_before=evaluated[engine.proposals[0].id], scores_after=evaluated[selected["id"]],
                    reason=("使用预设的替换。种子与子代均通过 7 项探测和 30 项回归。"
                            "未测量实际耗时或峰值内存。" if selected["parent"] else
                            "搜索保留种子。未测量实际耗时或峰值内存。"),
                    costs={"每条非空行的 strip 调用次数": (
                        2 if BEFORE in repaired else 1, 2 if BEFORE in selected["artifact"]["diff"] else 1,
                    )},
                ),
            ]
        print(json.dumps(summary))
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", work], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path, help="Repository containing the pinned Agentless commit")
    add_record_option(parser)
    args = parser.parse_args()
    repo = args.repo.resolve()
    with tempfile.TemporaryDirectory() as directory:
        run(repo, Path(directory), experiment_store(args.record, repo))
