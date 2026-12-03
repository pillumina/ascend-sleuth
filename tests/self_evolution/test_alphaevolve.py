import json
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from evolve.alphaevolve import AlphaEvolvePolicy
from evolve.loops.proposal import ProposalLoop
from evolve.proposal_engine import ProposalArchive, ProposalEngine
from tests.self_evolution.test_cli import run_cli
from tests.self_evolution.test_proposal_engine import skill_draft


class QualityDiversityTest(unittest.TestCase):
    def test_replacement_constraints_and_sampling(self):
        policy = AlphaEvolvePolicy(dimensions={"length": [10]})
        def candidate(name, objective, length, correct=1):
            return SimpleNamespace(id=name, status="evaluated",
                                   scores=dict(objective=objective, length=length, correct=correct))
        a = candidate("a", 1, 4)
        b = candidate("b", 2, 5)
        c = candidate("c", 3, 10)
        invalid = candidate("invalid", 100, 11, 0)
        population = [a, b, c, invalid]
        self.assertEqual(policy.elites(population, []), [b, c])
        self.assertIs(policy.choose(population, []), c)
        first = policy.select_parents(population, [], ["b"])
        self.assertEqual(first, policy.select_parents(population, [], ["b"]))
        self.assertEqual({first[0].id, first[1][0].id}, {"b", "c"})

    def test_resume_pending_mutation_and_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = ProposalEngine(ProposalArchive(Path(directory) / "archive.jsonl"))
            policy = AlphaEvolvePolicy()
            loop = ProposalLoop(engine, ["objective"], policy=policy, max_evaluations=2)
            loop.apply(loop.next_action(), {"draft": skill_draft()})
            loop.apply(loop.next_action(), {"scores": {"correct": 1, "objective": 1}})
            action = loop.next_action()
            restored = ProposalLoop.from_dict(loop.to_dict(), policy=policy)
            self.assertEqual(restored.next_action(), action)
            restored.apply(action, {"draft": skill_draft(diff="+ changed")})
            self.assertEqual(restored.engine.proposals[1].parent, action["parent"])
            restored.apply(restored.next_action(), {"scores": {"correct": 0, "objective": 9}})
            self.assertEqual(restored.next_action()["reason"], "evaluation_budget")
            self.assertEqual(restored.result()["selected"]["id"], action["parent"])

    def test_restore_keeps_checkpoint_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = ProposalEngine(ProposalArchive(Path(directory) / "archive.jsonl"))
            policy = AlphaEvolvePolicy(dimensions={"size": (10, 20)})
            loop = ProposalLoop(engine, ["objective"], policy=policy)
            proposal = engine.add(skill_draft())
            loop.apply(loop.next_action(), {"scores": {"correct": 1, "objective": 1, "size": 5}})
            state = loop.to_dict()
            saved = json.loads(json.dumps(state))
            restored = ProposalLoop.from_dict(state, policy=policy)
            self.assertEqual(restored.next_action()["parent"], proposal.id)
            restored.proposal(proposal.id).artifact["files"].clear()
            self.assertEqual(state, saved)
            proposal.artifact["files"].clear()
            self.assertEqual(state, saved)
            self.assertEqual(ProposalLoop.from_dict(saved, policy=policy).next_action()["parent"],
                             proposal.id)

    def test_restores_policy_without_id(self):
        class ChooseOnly:
            def choose(self, candidates, samples, reflected):
                return None

        with tempfile.TemporaryDirectory() as directory:
            engine = ProposalEngine(ProposalArchive(Path(directory) / "archive.jsonl"))
            policy = ChooseOnly()
            loop = ProposalLoop(engine, ["objective"], policy=policy)
            action = loop.next_action()
            state = json.loads(json.dumps(loop.to_dict()))
            self.assertEqual(ProposalLoop.from_dict(state, policy=policy).next_action(), action)

    def test_offline_demo_records_results_for_observatory(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            demo = [sys.executable, "-X", "utf8", str(root / "experiments/alphaevolve_demo.py")]
            bridge = [sys.executable, "-X", "utf8", str(root / "scripts/rsi_observatory.py")]
            rows = subprocess.check_output(demo + ["--record", directory], encoding="utf-8").splitlines()
            recorded_ids = [row["experiment_id"] for row in map(json.loads, rows)
                            if "experiment_id" in row]
            listing = json.loads(subprocess.check_output(
                bridge + ["list", "--base", directory], encoding="utf-8"))
            self.assertEqual(len(recorded_ids), 3)
            self.assertEqual(set(recorded_ids), {row["experimentId"] for row in listing["experiments"]})
            detail = json.loads(subprocess.check_output(
                bridge + ["detail", "--base", directory, "--experiment", recorded_ids[0]], encoding="utf-8"))
            self.assertEqual(detail["conclusion"]["decision"], "insufficient")
            self.assertEqual(detail["record"]["baseline"]["per_sample"], {"n=0": 1, "n=1": 1, "n=57": 1})
            self.assertEqual(detail["record"]["candidate"]["per_sample"], detail["record"]["baseline"]["per_sample"])
            self.assertEqual(detail["conclusion"]["metrics"]["cost_dimensions"]["估算运算次数"],
                             {"baseline": 61, "candidate": 9})
            self.assertIn("--- a/scripts/sum_task.py", detail["proposal"]["artifact"]["diff"])

    def test_cli_uses_configured_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            scenario = Path(directory) / "scenario.json"
            scenario.write_text(json.dumps({
                "target_kind": "skill", "target_component": "diagnose.knowledge_usage",
                "samples": ["speed"], "alphaevolve": {"objective": "speed", "dimensions": {"size": [10]}},
                "candidates": [{"draft": skill_draft(), "scores": {"speed": speed, "size": 4, "correct": valid}}
                               for speed, valid in [(1, 1), (3, 0)]],
            }), encoding="utf8")
            result = run_cli("experiment", "search", "--root", directory, "--scenario", str(scenario),
                             "--policy", "alphaevolve")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["selected"]["scores"]["speed"], 1)
