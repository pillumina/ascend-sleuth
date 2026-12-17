# -*- coding: utf-8 -*-
"""RSI 实验台只读桥：list / detail / compare / 错误码 / history 与缺口。"""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.store import RSIStore  # noqa: E402
import rsi_observatory as observatory  # noqa: E402
from tests.self_evolution.test_cli import run_cli  # noqa: E402

SCRIPT = ROOT / "scripts" / "rsi_observatory.py"

SCORING = {"id": "subagent_judge", "version": "v1", "scale": "binary_0_1",
           "direction": "higher_is_better"}


def _proposal(proposal_id="P-1", diff="+x"):
    return {
        "id": proposal_id,
        "target": "skill",
        "component": "diagnose.knowledge_usage",
        "summary": "阶段二只载筛出的候选全文",
        "artifact_kind": "code",
        "artifact": {"files": ["skills/diagnose/SKILL.md"], "diff": diff},
        "expected": "知识读取量下降",
        "risk": "低",
        "rollback": "恢复原说明",
        "status": "reject",
        "decision": "insufficient",
        "rolled_back": True,
        "workspace": "/tmp/ws",
        "at": "2026-11-20T15:28:00+00:00",
    }


def _conclusion():
    return {
        "decision": "insufficient",
        "reason": "9 条有效样本中只有 1 条支持候选。",
        "metrics": {"constraints": {"knowledge": {"decision": "accept", "paired": 9}}},
        "cost": {"tokens": {"baseline": 100, "candidate": 90}, "paired": 9, "missing": 0},
        "alpha_eff": 0.1,
        "b": 1,
        "c": 0,
        "n": 9,
        "p_value": 0.5,
        "proposal": "P-1",
        "at": "2026-11-20T15:41:02+00:00",
    }


def _experiment():
    return {
        "target_kind": "skill",
        "target_component": "diagnose.knowledge_usage",
        "algorithm": "agent_draft",
        "execution": "subagent",
        "decision": "insufficient",
        "samples": ["S-1", "S-2"],
        "baseline": {"score": 0.5, "samples": ["S-1"]},
        "candidate": {"score": 0.5, "samples": ["S-1"]},
        "paired": {"b": 1, "c": 0, "n": 2},
        "summary": "阶段二只载筛出的候选全文",
    }


def _tasks():
    return {
        "samples": [{"short_id": "S-1"}, {"short_id": "S-2"}],
        "arms": {"baseline": {"trace_dir": "/tmp/a"}, "candidate": {"trace_dir": "/tmp/b"}},
        "workspace": "/tmp/ws",
    }


def _collected():
    return {"arms": {"baseline": [{}, {}], "candidate": [{}, {}]}}


def _record(base, experiment_id=None):
    store = RSIStore(base)
    store.record_experiment(_proposal(), _experiment(), _conclusion(), _tasks(), _collected(),
                            "insufficient", experiment_id=experiment_id)
    return store


def _record_scored(base, experiment_id, *, baseline, candidate, scoring=None,
                   per_sample=None, summary=None, model=None, judge=None):
    """直接写一条带逐样本分数的验证记录（不经过 pilot，测试只关心读侧）。"""
    proposal = _proposal()
    if summary is not None:
        proposal["summary"] = summary
    experiment = _experiment()
    experiment["baseline"] = {
        "score": baseline, "samples": ["S-1", "S-2"],
        "per_sample": (per_sample or {}).get("baseline", {"S-1": baseline, "S-2": baseline}),
    }
    experiment["candidate"] = {
        "score": candidate, "samples": ["S-1", "S-2"],
        "per_sample": (per_sample or {}).get("candidate",
                                             {"S-1": candidate, "S-2": candidate}),
    }
    if scoring is not None:
        experiment["scoring"] = scoring
    if model is not None:
        experiment["model"] = model
    if judge is not None:
        experiment["judge_sha256"] = judge
    store = RSIStore(base)
    store.record_experiment(proposal, experiment, _conclusion(), _tasks(), _collected(),
                            "insufficient", experiment_id=experiment_id)
    return store


def _record_pareto(base, experiment_id, *, score, tokens, model="model-a",
                   scoring=None, judge="j" * 64, base_rev="base-1",
                   policy_hash="policy-1", digests=None, exploratory=False,
                   constraints=None, **overrides):
    """写一条带完整准入字段的合成验证记录；tokens=None 表示诊断成本缺失。"""
    proposal = _proposal()
    proposal["artifact"]["base_rev"] = base_rev
    experiment = _experiment()
    experiment.update({
        "eval_profile_id": "subagent_judge",
        "scoring": scoring or SCORING,
        "judge_sha256": judge,
        "model": model,
        "exploratory": exploratory,
        "validation": {
            "input": {"policy_sha256": policy_hash,
                      "metrics": ["per_sample_success", "paired_b_c_n"],
                      "sample_purposes": {"S-1": "evaluation", "S-2": "evaluation"}},
            "sample_digests": (dict(digests) if digests is not None
                               else {"S-1": "d1", "S-2": "d2"}),
        },
        "proposal_ref": {"id": "P-1", "base_rev": base_rev,
                         "patch_sha256": "p" * 64},
    })
    experiment["candidate"] = {
        "score": score, "samples": ["S-1", "S-2"],
        "per_sample": {"S-1": score, "S-2": score},
    }
    experiment.update(overrides)
    conclusion = _conclusion()
    if constraints is not None:
        conclusion["metrics"]["constraints"] = constraints
    if tokens is None:
        conclusion.pop("cost", None)
    else:
        conclusion["cost"] = {"tokens": {"baseline": 0, "candidate": tokens},
                              "paired": 2, "missing": 0}
    store = RSIStore(base)
    store.record_experiment(proposal, experiment, conclusion, _tasks(), _collected(),
                            "insufficient", experiment_id=experiment_id)
    return store


def _run(base, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--json", "--base", str(base)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
    )


class RsiObservatoryBridgeTest(unittest.TestCase):
    def test_empty_store_lists_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            proc = _run(base, "list")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["schema"], "rsi-observatory-v1")
            self.assertEqual(payload["counts"],
                             {"events": 0, "experiments": 0, "proposals": 0,
                              "searches": 0})
            self.assertEqual(payload["experiments"], [])
            self.assertEqual(payload["source"]["backend"], "local")

    def test_list_and_detail_read_through_store(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = _record(base)
            rows = store.read()
            self.assertEqual(len(rows), 4)
            self.assertEqual({row["kind"] for row in rows},
                             {"proposal", "decision", "rollout", "experiment"})

            listed = _run(base, "list")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            payload = json.loads(listed.stdout)
            self.assertEqual(payload["counts"]["experiments"], 1)
            row = payload["experiments"][0]
            self.assertEqual(row["proposalId"], "P-1")
            self.assertEqual(row["decision"], "insufficient")
            self.assertTrue(row["rolledBack"])
            self.assertIn("rolled_back", row["gaps"])
            self.assertIsInstance(row["eventId"], str)

            detailed = _run(base, "detail", "--experiment", row["eventId"])
            self.assertEqual(detailed.returncode, 0, detailed.stderr)
            detail = json.loads(detailed.stdout)
            self.assertEqual(detail["experiment"]["eventId"], row["eventId"])
            self.assertEqual(detail["proposal"]["id"], "P-1")
            self.assertEqual(detail["rollout"]["arms"], {"baseline": 2, "candidate": 2})
            self.assertEqual([item["kind"] for item in detail["history"]],
                             ["proposal", "decision", "rollout", "experiment"])
            self.assertEqual(detail["history"][1]["summary"], "判定 insufficient")
            self.assertEqual(detail["history"][2]["summary"], "执行记录 insufficient")
            stages = {item["id"]: item for item in detail["stages"]}
            self.assertEqual(stages["propose"]["state"], "evidence")
            self.assertEqual(stages["gate"]["state"], "evidence")
            self.assertEqual(stages["attribute"]["state"], "evidence")
            self.assertIn("rolled_back", detail["gaps"])

    def test_unknown_experiment_exits_4(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record(base)
            proc = _run(base, "detail", "--experiment", "EX-nope")
            self.assertEqual(proc.returncode, 4)
            self.assertIn("EX-nope", proc.stderr)

    def test_corrupt_store_exits_3(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            base.mkdir(parents=True)
            (base / "rsi-events.jsonl").write_text("{not json\n", encoding="utf-8")
            proc = _run(base, "list")
            self.assertEqual(proc.returncode, 3)
            self.assertIn("invalid JSON", proc.stderr)

    def test_proposals_lists_recorded_versions_without_invented_parents(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_experiment(_proposal(diff="+a"), _experiment(), _conclusion(),
                                    _tasks(), _collected(), "insufficient",
                                    experiment_id="EX-1")
            second = _proposal()
            second["artifact"]["diff"] = "+a\n+b"
            second["summary"] = "阶段二只载筛出的候选全文（第二版）"
            store.record_experiment(second, _experiment(), _conclusion(), _tasks(),
                                    _collected(), "insufficient", experiment_id="EX-2")
            payload = json.loads(_run(base, "proposals").stdout)
            self.assertEqual(payload["counts"]["proposals"], 1)
            item = payload["proposals"][0]
            self.assertEqual(item["proposalId"], "P-1")
            self.assertEqual(item["versionCount"], 2)
            self.assertEqual([row["experimentId"] for row in item["versions"]],
                             ["EX-1", "EX-2"])
            self.assertEqual(item["versions"][0]["eventId"], item["baselineEventId"])
            for version in item["versions"]:
                self.assertIsNone(version["parent"])
                self.assertTrue(version["hasDiff"])
            detail = json.loads(_run(base, "proposal", "--proposal", "P-1").stdout)
            self.assertEqual(detail["proposalId"], "P-1")
            self.assertEqual(len(detail["versions"]), 2)
            self.assertIn("+b", detail["versions"][1]["diff"])
            self.assertEqual(len(detail["records"]), 2)
            self.assertEqual(detail["bridgeSource"]["backend"], "local")

    def test_full_text_artifact_is_shown_as_computed_diff(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            proposal = _proposal(diff="skill: new\n")
            proposal["candidate"] = {
                "candidate_id": "c1", "target_kind": "skill",
                "target_component": "diagnose.knowledge_usage",
                "region": "diagnose.knowledge_usage", "skill": "diagnose",
                "file": "skills/diagnose/SKILL.md", "action": "modify",
                "old_text": "skill: old\n", "new_text": "skill: new\n",
                "base_rev": "HEAD",
            }
            store = RSIStore(base)
            store.record_experiment(proposal, _experiment(), _conclusion(), _tasks(),
                                    _collected(), "insufficient", experiment_id="EX-diag")
            item = json.loads(_run(base, "proposals").stdout)["proposals"][0]
            self.assertIn("新增", item["headline"])
            detail = json.loads(_run(base, "proposal", "--proposal", "P-1").stdout)
            self.assertEqual(detail["versions"][0]["change"]["basis"], "candidate-text")

    def test_proposal_event_without_experiment_is_listed(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.append("proposal", {"proposal": _proposal("P-9")}, proposal_id="P-9")
            payload = json.loads(_run(base, "proposals").stdout)
            self.assertEqual(payload["counts"]["proposals"], 1)
            item = payload["proposals"][0]
            self.assertEqual(item["proposalId"], "P-9")
            self.assertEqual(item["versionCount"], 1)
            self.assertEqual(item["experimentIds"], [])
            self.assertEqual(item["versions"][0]["kind"], "proposal")

    def test_search_row_carries_readable_trace_name(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({
                "trace_name": "路由提示 · GEPA",
                "purpose": "验证路由提示改动",
                "component": "diagnose.routing_hints",
            }, experiment_id="x1", run_id="x1/search")
            row = json.loads(_run(base, "list").stdout)["searches"][0]
            self.assertEqual(row["traceName"], "路由提示 · GEPA")
            self.assertIn("GEPA", row["title"])

    def test_unknown_proposal_exits_4(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record(base)
            proc = _run(base, "proposal", "--proposal", "P-nope")
            self.assertEqual(proc.returncode, 4)
            self.assertIn("P-nope", proc.stderr)

    def test_long_diff_is_clipped(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            proposal = _proposal(diff="x" * 9000)
            store.record_experiment(proposal, _experiment(), _conclusion(), _tasks(),
                                    _collected(), "insufficient")
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            detail = json.loads(_run(base, "detail", "--experiment", row["eventId"]).stdout)
            diff = detail["proposal"]["artifact"]["diff"]
            self.assertLessEqual(len(diff), 4100)
            self.assertTrue(diff.endswith("已截断）"))
            self.assertTrue(detail["truncated"])

    def test_validation_detail_shows_provenance_and_scoring(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            experiment = dict(_experiment(), **{
                "source_experiment_id": "EX-SRC",
                "source_run_id": "EX-SRC/gepa",
                "source_candidate_id": "c1",
                "source_revision": "abc1234",
                "actor": "alice",
                "purpose": "validate",
                "scoring": {"id": "subagent_judge", "version": "v1",
                            "scale": "binary_0_1", "direction": "higher_is_better"},
                "diff_sha256": "d" * 64,
                "diff_public": False,
                "missing": ["model"],
            })
            store = RSIStore(base)
            store.record_experiment(_proposal(), experiment, _conclusion(), _tasks(),
                                    _collected(), "insufficient")
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            self.assertEqual(row["phase"], "validation")
            self.assertTrue(row["runId"].startswith("EX-P-1/run-"))
            self.assertEqual(row["source"]["source_candidate_id"], "c1")
            self.assertEqual(row["scoring"]["direction"], "higher_is_better")
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertEqual(detail["experiment"]["phase"], "validation")
            self.assertEqual(detail["sourceRefs"]["source_experiment_id"], "EX-SRC")
            self.assertIn("model", detail["missing"])
            self.assertEqual(detail["scoring"]["direction"], "higher_is_better")
            # 旧缺口词表不变，面板不用认识新代码。
            self.assertNotIn("missing_model", detail["gaps"])
            self.assertNotIn("no_scoring", detail["gaps"])

    def test_validation_detail_maps_sample_digests_and_judge_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-J", score=0.5, tokens=100,
                           judge_meta={"agent": "judge-x",
                                       "calibration": {"passed": True}})
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertEqual(detail["sampleDigests"], {"S-1": "d1", "S-2": "d2"})
            self.assertEqual(detail["judge"]["agent"], "judge-x")
            self.assertEqual(detail["judge"]["calibration"], {"passed": True})
            self.assertEqual(detail["judge"]["sha256"], "j" * 64)
            samples = next(item for item in detail["trust"]["items"]
                           if item["key"] == "samples")
            self.assertEqual(samples["state"], "recorded")

    def test_validation_list_exposes_exploratory_flag(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-EXP", score=0.5, tokens=10, exploratory=True)
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            self.assertTrue(row["exploratory"])

    def test_validation_detail_resolves_recorded_proposal_by_reference(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            proposal = _proposal()
            proposal["artifact"].update({"sha256": "a" * 64, "base_rev": "base-x"})
            reference = {"id": "P-1", "base_rev": "base-x",
                         "patch_sha256": "a" * 64}
            store = RSIStore(base)
            store.append("proposal", {"proposal": proposal}, proposal_id="P-1")
            experiment = _experiment()
            experiment["proposal_ref"] = reference
            store.append("experiment", {
                "phase": "validation", "run_id": "EX-R/run",
                "proposal_ref": reference, "experiment": experiment,
                "conclusion": _conclusion(), "rollout": {},
            }, experiment_id="EX-R", proposal_id="P-1")
            detail = json.loads(_run(base, "detail", "--experiment", "EX-R").stdout)
            self.assertEqual(detail["proposal"]["expected"], "知识读取量下降")
            self.assertEqual(detail["experiment"]["proposalId"], "P-1")
            change = next(item for item in detail["trust"]["items"]
                          if item["key"] == "change")
            self.assertEqual(change["state"], "recorded")

    def test_validation_detail_does_not_guess_proposal_without_patch_identity(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            proposal = _proposal()
            proposal["artifact"].update({"sha256": "a" * 64, "base_rev": "base-x"})
            store = RSIStore(base)
            store.append("proposal", {"proposal": proposal}, proposal_id="P-1")
            experiment = _experiment()
            experiment["proposal_ref"] = {"id": "P-1"}
            store.append("experiment", {
                "phase": "validation", "run_id": "EX-Q/run",
                "proposal_ref": {"id": "P-1"}, "experiment": experiment,
                "conclusion": _conclusion(), "rollout": {},
            }, experiment_id="EX-Q", proposal_id="P-1")
            rows = store.read()
            for row in rows:
                if row.get("kind") == "experiment":
                    row["data"].pop("proposal", None)
            detail = observatory.build_detail(
                rows, store, "EX-Q", observatory.build_source(store))
            self.assertEqual(detail["proposal"], {})
            self.assertEqual(detail["experiment"]["proposalId"], "P-1")

    def test_search_record_lists_and_renders_search_stages(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({
                "target": "skill", "component": "diagnose.routing_hints",
                "primary_arm": "gepa", "stop_reason": "population",
                "dataset": {"roles": {"eval": ["s1"]},
                            "sample_digests": {"s1": "abc"}, "missing": []},
                "usage": {"values": {"target_runs": 6}, "missing": ["tokens"]},
                "budget": {"gepa": {"target_runs": 6}},
                "rounds": [{"arm": "gepa", "stop_reason": "population",
                            "eval_score": 0.6, "best_score": 0.6}],
                "candidates": [{"arm": "gepa", "run_id": "x1/gepa",
                                "candidate_id": "seed", "mean_score": 0.6,
                                "text_digest": "seed-digest"}],
                "missing": ["model", "tokens", "actor"],
            }, experiment_id="x1", run_id="x1/search")
            payload = json.loads(_run(base, "list").stdout)
            self.assertEqual(payload["experiments"], [])
            self.assertEqual(payload["counts"]["searches"], 1)
            row = payload["searches"][0]
            self.assertEqual(row["stopReason"], "population")
            self.assertEqual(row["primaryScore"], 0.6)
            self.assertNotIn("no_conclusion", row["gaps"])
            self.assertIn("missing_actor", row["gaps"])
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertEqual([item["id"] for item in detail["stages"]],
                             ["dataset", "budget", "candidates", "stop"])
            self.assertEqual(detail["search"]["stop_reason"], "population")
            self.assertIn("missing_tokens", detail["gaps"])
            self.assertNotIn("candidate_without_digest", detail["gaps"])
            self.assertEqual(len(detail["history"]), 1)

    def test_long_search_field_is_truncated(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({"purpose": "x" * 9000, "component": "c"},
                                experiment_id="x3", run_id="x3/search")
            row = json.loads(_run(base, "list").stdout)["searches"][0]
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertTrue(detail["truncated"])
            self.assertTrue(detail["search"]["purpose"].endswith("已截断）"))

    def test_search_candidate_without_digest_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({
                "candidates": [{"arm": "skillopt", "run_id": "x2/skillopt",
                                "candidate_id": "c1", "text_digest": None}],
                "dataset": {"roles": {"train": ["s1"]}},
            }, experiment_id="x2", run_id="x2/search")
            row = json.loads(_run(base, "list").stdout)["searches"][0]
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertIn("candidate_without_digest", detail["gaps"])

    def test_reused_experiment_id_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            for _ in range(2):
                store.record_experiment(_proposal(), _experiment(), _conclusion(), _tasks(),
                                        _collected(), "insufficient", experiment_id="EX-shared")
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            detail = json.loads(_run(base, "detail", "--experiment", row["eventId"]).stdout)
            self.assertEqual(len([item for item in detail["history"]
                                  if item["kind"] == "experiment"]), 2)
            self.assertIn("id_collision", detail["gaps"])


class RsiObservatoryCompareTest(unittest.TestCase):
    def _compare(self, base, *keys):
        args = ["compare"]
        for key in keys:
            args.extend(["--experiment", key])
        proc = _run(base, *args)
        return proc, (json.loads(proc.stdout) if proc.returncode == 0 else None)

    def test_same_scoring_compares_with_delta(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.7, scoring=SCORING,
                           per_sample={"baseline": {"S-1": 0, "S-2": 1},
                                       "candidate": {"S-1": 1, "S-2": 1}})
            _record_scored(base, "EX-B", baseline=0.6, candidate=0.6, scoring=SCORING,
                           per_sample={"baseline": {"S-1": 1, "S-2": 0},
                                       "candidate": {"S-1": 1, "S-2": 0}})
            proc, payload = self._compare(base, "EX-A", "EX-B")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(payload["comparability"]["verdict"], "有条件可比")
            scores = {row["experimentId"]: row for row in payload["scores"]}
            self.assertAlmostEqual(scores["EX-A"]["delta"], 0.2)
            self.assertFalse(payload["selection"]["ranking"])
            self.assertEqual(payload["selection"]["mode"], "side-by-side")
            self.assertTrue(any("帕累托" in item for item in payload["notes"]))
            self.assertAlmostEqual(scores["EX-B"]["delta"], 0.0)
            self.assertTrue(payload["perSample"]["available"])
            self.assertEqual([row["sample"] for row in payload["perSample"]["rows"]],
                             ["S-1", "S-2"])

    def test_different_scoring_has_no_delta(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.7, scoring=SCORING)
            _record_scored(base, "EX-B", baseline=0.5, candidate=0.7,
                           scoring=dict(SCORING, version="v2"))
            proc, payload = self._compare(base, "EX-A", "EX-B")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(payload["comparability"]["verdict"], "不可直接比较")
            self.assertTrue(all(row["delta"] is None for row in payload["scores"]))
            self.assertIn("评分定义", payload["perSample"]["reason"])
            self.assertTrue(all(cell["delta"] is None
                                for row in payload["perSample"]["rows"]
                                for cell in row["cells"]))

    def test_missing_scoring_has_no_delta(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.0, candidate=1.0,
                           per_sample={"baseline": {"S-1": 0},
                                       "candidate": {"S-1": 1}})
            _record_scored(base, "EX-B", baseline=0.0, candidate=1.0,
                           per_sample={"baseline": {"S-1": 0},
                                       "candidate": {"S-1": 1}})
            proc, payload = self._compare(base, "EX-A", "EX-B")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(payload["perSample"]["available"])
            self.assertTrue(all(cell["delta"] is None
                                for row in payload["perSample"]["rows"]
                                for cell in row["cells"]))
            self.assertTrue(all(row["delta"] is None for row in payload["scores"]))
            self.assertIn("评分定义", payload["perSample"]["reason"])

    def test_different_models_are_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.7, scoring=SCORING,
                           model="model-a")
            _record_scored(base, "EX-B", baseline=0.5, candidate=0.7, scoring=SCORING,
                           model="model-b")
            proc, payload = self._compare(base, "EX-A", "EX-B")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            levels = {check["id"]: check["level"]
                      for check in payload["comparability"]["checks"]}
            self.assertEqual(levels.get("model"), "warn")
            self.assertEqual(payload["comparability"]["verdict"], "有条件可比")

    def test_different_judge_files_have_no_delta(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.0, candidate=1.0, scoring=SCORING,
                           judge="a" * 64)
            _record_scored(base, "EX-B", baseline=0.0, candidate=1.0, scoring=SCORING,
                           judge="b" * 64)
            proc, payload = self._compare(base, "EX-A", "EX-B")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            levels = {check["id"]: check["level"]
                      for check in payload["comparability"]["checks"]}
            self.assertEqual(levels.get("judge"), "error")
            self.assertTrue(all(row["delta"] is None for row in payload["scores"]))
            self.assertTrue(all(cell["delta"] is None
                                for row in payload["perSample"]["rows"]
                                for cell in row["cells"]))

    def test_search_and_validation_cannot_be_mixed(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.7, scoring=SCORING)
            store = RSIStore(base)
            store.record_search({"stop_reason": "population"},
                                experiment_id="x1", run_id="x1/search")
            proc, payload = self._compare(base, "EX-A", "x1")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(payload["comparability"]["verdict"], "不可直接比较")
            ids = {check["id"] for check in payload["comparability"]["checks"]
                   if check["level"] == "error"}
            self.assertIn("phase", ids)

    def test_compare_needs_two_experiments(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.7, scoring=SCORING)
            proc = _run(base, "compare", "--experiment", "EX-A")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("两个", proc.stderr)


class RsiObservatoryParetoTest(unittest.TestCase):
    def _pareto(self, base, keys, metrics=("score", "cost.tokens")):
        args = ["compare", "--mode", "pareto"]
        for key in keys:
            args.extend(["--experiment", key])
        for metric in metrics:
            args.extend(["--metric", metric])
        proc = _run(base, *args)
        return proc, (json.loads(proc.stdout) if proc.returncode == 0 else None)

    def _frontier(self, payload):
        return {item["experimentId"] for item in payload["points"] if item["frontier"]}

    def test_frontier_and_domination_use_direction_and_keep_equal_points(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            _record_pareto(base, "EX-C", score=0.6, tokens=120)
            proc, payload = self._pareto(base, ["EX-A", "EX-B", "EX-C"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(payload["schema"], "rsi-observatory-pareto-v1")
            directions = {item["id"]: item["direction"] for item in payload["metrics"]}
            self.assertEqual(directions, {"score": "high", "cost.tokens": "low"})
            self.assertEqual(self._frontier(payload), {"EX-A", "EX-B"})
            points = {item["experimentId"]: item for item in payload["points"]}
            by_event = {item["eventId"]: item["experimentId"] for item in payload["points"]}
            self.assertEqual({by_event[item] for item in points["EX-C"]["dominatedBy"]},
                             {"EX-A", "EX-B"})
            self.assertFalse(points["EX-C"]["frontier"])
            self.assertFalse(payload["selection"]["ranking"])
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.5, tokens=10)
            _record_pareto(base, "EX-B", score=0.5, tokens=10)
            proc, payload = self._pareto(base, ["EX-A", "EX-B"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self._frontier(payload), {"EX-A", "EX-B"})
            self.assertTrue(all(not item["dominatedBy"] for item in payload["points"]))

    def test_non_validation_exploratory_and_missing_metrics_are_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            _record_pareto(base, "EX-EXP", score=0.9, tokens=10, exploratory=True)
            _record_pareto(base, "EX-MISSING", score=0.9, tokens=None)
            RSIStore(base).record_search({"stop_reason": "population"},
                                         experiment_id="EX-SEARCH", run_id="search")
            proc, payload = self._pareto(
                base, ["EX-A", "EX-B", "EX-EXP", "EX-MISSING", "EX-SEARCH"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self._frontier(payload), {"EX-A", "EX-B"})
            reasons = {item["experimentId"]: "；".join(item["reasons"])
                       for item in payload["excluded"]}
            self.assertIn("探索性验证", reasons["EX-EXP"])
            self.assertIn("指标未记录：cost.tokens", reasons["EX-MISSING"])
            self.assertIn("搜索记录", reasons["EX-SEARCH"])

    def test_condition_mismatch_excludes_only_the_differing_record(self):
        cases = [
            ("scoring", {"scoring": dict(SCORING, version="v2")}, "评分定义"),
            ("scoring-direction", {"scoring": dict(SCORING, direction="lower_is_better")},
             "评分定义"),
            ("protocol", {"eval_profile_id": "rubric"}, "评测协议"),
            ("judge", {"judge": "k" * 64}, "判定文件摘要"),
            ("model", {"model": "model-b"}, "模型"),
            ("sample-set", {"samples": ["S-1"]}, "样本集合"),
            ("sample-purpose", {"sample_purposes": {
                "S-1": "test", "S-2": "evaluation"}}, "样本用途"),
            ("constraints", {"policy_hash": "policy-2"}, "约束快照"),
            ("baseline", {"base_rev": "base-2"}, "固定基线"),
            ("digests", {"digests": {"S-1": "changed", "S-2": "d2"}}, "样本内容摘要"),
        ]
        for name, kwargs, label in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                base = Path(td) / "evolve"
                _record_pareto(base, "EX-A", score=0.8, tokens=100)
                _record_pareto(base, "EX-B", score=0.7, tokens=50)
                _record_pareto(base, "EX-DIFF", score=0.95, tokens=20, **kwargs)
                proc, payload = self._pareto(base, ["EX-A", "EX-B", "EX-DIFF"])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(self._frontier(payload), {"EX-A", "EX-B"})
                excluded = {item["experimentId"]: "；".join(item["reasons"])
                            for item in payload["excluded"]}
                self.assertIn(label, excluded["EX-DIFF"])

    def test_missing_sample_digest_and_bool_metric_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            _record_pareto(base, "EX-NO-DIGEST", score=0.9, tokens=10,
                           digests={"S-1": "d1"})
            _record_pareto(base, "EX-BOOL", score=0.9, tokens=10,
                           metrics={"case_hit": True})
            proc, payload = self._pareto(
                base, ["EX-A", "EX-B", "EX-NO-DIGEST"], ("score", "cost.tokens"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            excluded = {item["experimentId"]: "；".join(item["reasons"])
                        for item in payload["excluded"]}
            self.assertIn("样本内容摘要缺失：S-2", excluded["EX-NO-DIGEST"])
            proc, payload = self._pareto(
                base, ["EX-A", "EX-B", "EX-BOOL"], ("case_hit", "cost.tokens"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            excluded = {item["experimentId"]: "；".join(item["reasons"])
                        for item in payload["excluded"]}
            self.assertIn("指标不是有效数值：case_hit", excluded["EX-BOOL"])

    def test_hard_constraint_failure_stays_in_evidence_without_entering_frontier(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            _record_pareto(base, "EX-HARD", score=0.99, tokens=1,
                           constraints={"knowledge": {"decision": "reject"}})
            proc, payload = self._pareto(base, ["EX-A", "EX-B", "EX-HARD"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self._frontier(payload), {"EX-A", "EX-B"})
            excluded = {item["experimentId"]: "；".join(item["reasons"])
                        for item in payload["excluded"]}
            self.assertIn("硬约束未通过", excluded["EX-HARD"])
            status = {item["experimentId"]: item["status"] for item in payload["records"]}
            self.assertEqual(status["EX-HARD"], "excluded")

    def test_lower_is_better_scoring_flips_dominance_direction(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            scoring = dict(SCORING, direction="lower_is_better")
            _record_pareto(base, "EX-A", score=0.8, tokens=100, scoring=scoring)
            _record_pareto(base, "EX-B", score=0.7, tokens=50, scoring=scoring)
            proc, payload = self._pareto(base, ["EX-A", "EX-B"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            directions = {item["id"]: item["direction"] for item in payload["metrics"]}
            self.assertEqual(directions["score"], "low")
            self.assertEqual(self._frontier(payload), {"EX-B"})
            points = {item["experimentId"]: item for item in payload["points"]}
            self.assertTrue(points["EX-A"]["dominatedBy"])

    def test_nan_and_more_than_twenty_records_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            rows = store.read()
            for row in rows:
                if row.get("kind") == "experiment" and row.get("experiment_id") == "EX-A":
                    row["data"]["experiment"]["candidate"]["score"] = float("nan")
            payload = observatory.build_pareto(
                rows, ["EX-A", "EX-B"], ["score", "cost.tokens"], {}, base)
            excluded = {item["experimentId"]: "；".join(item["reasons"])
                        for item in payload["excluded"]}
            self.assertIn("非有限数值", excluded["EX-A"])
        with self.assertRaises(observatory.ObservatoryArgs):
            observatory.build_pareto(
                [], ["E-" + str(index) for index in range(21)], None, {}, Path("."))

    def test_missing_sample_purpose_is_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            rows = store.read()
            for row in rows:
                if row.get("kind") == "experiment" and row.get("experiment_id") == "EX-A":
                    row["data"]["experiment"]["validation"]["input"].pop(
                        "sample_purposes", None)
            payload = observatory.build_pareto(
                rows, ["EX-A", "EX-B"], ["score", "cost.tokens"], {}, base)
            excluded = {item["experimentId"]: "；".join(item["reasons"])
                        for item in payload["excluded"]}
            self.assertIn("样本用途未记录", excluded["EX-A"])

    def test_efficiency_reject_is_not_a_hard_constraint_failure(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            _record_pareto(base, "EX-EFF", score=0.95, tokens=20,
                           constraints={"knowledge": {
                               "decision": "reject",
                               "reasons": ["efficiency_regressed"],
                           }})
            proc, payload = self._pareto(base, ["EX-A", "EX-B", "EX-EFF"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("EX-EFF", self._frontier(payload))

    def test_pareto_rejects_bad_requests_and_preserves_legacy_compare(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_pareto(base, "EX-A", score=0.8, tokens=100)
            _record_pareto(base, "EX-B", score=0.7, tokens=50)
            proc, _ = self._pareto(base, ["EX-A", "EX-A"])
            self.assertEqual(proc.returncode, 2)
            proc, _ = self._pareto(base, ["EX-A", "EX-B"], ("score", "usage.tokens"))
            self.assertEqual(proc.returncode, 2)
            proc, payload = self._pareto(base, ["EX-A", "EX-B"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            legacy = _run(base, "compare", "--experiment", "EX-A", "--experiment", "EX-B")
            self.assertEqual(legacy.returncode, 0, legacy.stderr)
            self.assertEqual(json.loads(legacy.stdout)["schema"],
                             "rsi-observatory-compare-v1")


POLICY = {
    "experiment": {
        "stages": {"attribute": "attribute.trace_rule", "judge": "judge.subagent"},
    },
    "objective": {"primary": "case_hit", "hard_constraints": ["safety", "fix"]},
    "decision": {"method": "paired_binary", "alpha": 0.1},
    "cost": {"primary_dimension": "tokens", "B": 0.1, "epsilon": 0.1, "delta": 0,
             "runs": {"max_pairs": 9, "early_stop": True, "baseline_reuse": True}},
    "samples": {"core_regression": 30, "field_eval": 9, "test": 4},
    "rubrics": {"threshold": 0.7, "double_label": 10},
    "autonomy": {"default": "A2"},
}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _prep_spec(prep_id, population, budget, seed, samples):
    return {
        "id": prep_id,
        "target": "skill",
        "component": "diagnose.routing_hints",
        "composition": "parallel",
        "primary_arm": "gepa",
        "eval_role": "eval",
        "seed_text": "seed text for " + prep_id,
        "seed": seed,
        "samples": samples,
        "arms": [{
            "name": "gepa",
            "loop": "gepa",
            "recipe": "gepa-default",
            "params": {"population": population, "seed": seed},
            "budget": {"target_runs": budget},
        }],
    }


def _write_prep(base, prep_id, spec, *, seed_text=None, include_policy=True,
                tamper=False):
    bundle = Path(base) / "workspace" / "prep" / prep_id
    bundle.mkdir(parents=True, exist_ok=True)
    seed_text = seed_text if seed_text is not None else spec.get("seed_text", "")
    spec_text = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False)
    (bundle / "experiment.yaml").write_text(spec_text, encoding="utf-8")
    (bundle / "seed.txt").write_text(seed_text, encoding="utf-8")
    policy_text = ""
    if include_policy:
        policy_text = yaml.safe_dump(POLICY, allow_unicode=True, sort_keys=False)
        (bundle / "policy.yaml").write_text(policy_text, encoding="utf-8")
    effective = {
        "ok": True, "errors": [], "loop": "gepa", "target": "skill",
        "component": "diagnose.routing_hints", "recipe": "gepa-default",
        "params": dict(spec["arms"][0]["params"]),
        "budget": dict(spec["arms"][0]["budget"]),
        "paramDetail": [], "budgetDetail": [], "policy": POLICY,
    }
    (bundle / "effective-config.json").write_text(
        json.dumps(effective, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema": "rsi-prep-v1",
        "id": prep_id,
        "kind": "experiment",
        "createdAt": "2026-12-08T00:00:00+00:00",
        "head": "abc123",
        "specSha256": _sha(spec_text),
        "seedSha256": _sha(seed_text),
        "policySha256": _sha(policy_text) if policy_text else "",
        "samples": {sample: _sha(sample)
                    for ids in spec.get("samples", {}).values() for sample in ids},
        "files": {
            "experiment": str(bundle / "experiment.yaml"),
            "seed": str(bundle / "seed.txt"),
            "manifest": str(bundle / "manifest.json"),
        },
    }
    (bundle / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if tamper:
        (bundle / "experiment.yaml").write_text(spec_text + "\n# tampered\n", encoding="utf-8")
    return spec


def _search_payload(spec, *, tokens, usage_values=None):
    return {
        "algorithm": {"id": "gepa", "version": "v1"},
        "target": spec["target"],
        "component": spec["component"],
        "composition": spec["composition"],
        "primary_arm": spec["primary_arm"],
        "spec_snapshot": spec,
        "config_snapshot": {
            "policy": POLICY,
            "policy_hash": _sha(json.dumps(POLICY, ensure_ascii=False, sort_keys=True)),
        },
        "dataset": {
            "roles": dict(spec["samples"]),
            "sample_digests": {sample: _sha(sample)
                               for ids in spec["samples"].values() for sample in ids},
            "missing": [],
        },
        "usage": {
            "values": usage_values or {"target_runs": 3, "worker_calls": 1,
                                       "tokens": tokens},
            "missing": [],
        },
        "rounds": [{
            "arm": "gepa", "run_id": spec["id"] + "/gepa",
            "eval_score": 0.2, "best_score": 0.5, "best_id": "c1",
            "budget": {"target_runs": spec["arms"][0]["budget"]["target_runs"],
                       "used": {"target_runs": 3, "tokens": tokens, "worker_calls": 1}},
            "worker_calls": 1, "calls": 2,
            "metrics": {"root_cause": 0.6},
        }],
        "candidates": [
            {"arm": "gepa", "candidate_id": "seed", "mean_score": 0.2,
             "scores": {"S-1": 0.0, "S-2": 0.0}},
            {"arm": "gepa", "candidate_id": "c1", "mean_score": 0.5,
             "scores": {"S-1": 1.0, "S-2": 0.0}},
        ],
        "random_seed": spec["seed"],
        "stop_reason": "complete",
    }


class ResultCostSemanticsTest(unittest.TestCase):
    def test_empty_sample_digests_do_not_claim_same_recorded_version(self):
        snapshots = [{"dataset": {"samples": ["S-1"], "digests": {}}, "source": "event"}] * 2
        rows = {row["key"]: row for row in observatory._build_conditions(snapshots)}
        self.assertEqual(rows["dataset.digests"]["present"], [False, False])
        self.assertEqual(rows["dataset.digests"]["values"], [None, None])

    def test_steps_metric_is_optional_and_read_only(self):
        with_steps = [{"metrics": {"steps": 3}}, {"metrics": {"steps": 4}}]
        rows = {row["id"]: row for row in observatory._build_result_metrics(
            [{"phase": "validation"}] * 2, with_steps, True)}
        self.assertEqual(rows["steps"]["values"], [3, 4])
        self.assertTrue(rows["steps"]["comparable"])
        without_steps = [{}, {"usage": {"values": {"worker_calls": 9}}}]
        rows = {row["id"]: row for row in observatory._build_result_metrics(
            [{"phase": "validation"}] * 2, without_steps, True)}
        self.assertNotIn("steps", rows)
        self.assertNotIn("step_count", rows)

    def test_search_counters_do_not_supply_diagnosis_costs(self):
        records = [
            {"usage": {"values": {"tokens": 10, "worker_calls": 5}}},
            {"primary_arm": "gepa", "budget": {"gepa": {
                "used": {"tokens": 20, "worker_calls": 6}}}},
            {"primary_arm": "gepa", "rounds": [{"arm": "gepa", "worker_calls": 7,
                "calls": 21, "budget": {"used": {"tokens": 30, "worker_calls": 7}}}]},
        ]
        for record, tokens in zip(records, (10, 20, 30)):
            with self.subTest(record=record):
                rows = {row["id"]: row for row in observatory._build_result_metrics(
                    [{"phase": "search"}] * 2, [record, record], True)}
                self.assertEqual(rows["cost.tokens"]["present"], [False, False])
                self.assertEqual(rows["cost.calls"]["present"], [False, False])
                self.assertEqual(rows["usage.tokens"]["values"], [tokens, tokens])

    def test_canonical_diagnosis_costs_include_zero_and_do_not_use_search_values(self):
        a = {"conclusion": {"metrics": {"cost_dimensions": {
            "tokens": {"candidate": 0}, "tool_calls": {"candidate": 0}}}}}
        b = {"conclusion": {"cost": {"tokens": {"candidate": 100}},
             "metrics": {"cost_dimensions": {"tool_calls": {"candidate": 2}}}},
             "usage": {"values": {"tokens": 900, "worker_calls": 99}}}
        rows = {row["id"]: row for row in observatory._build_result_metrics(
            [{"phase": "validation"}] * 2, [a, b], True)}
        self.assertEqual(rows["cost.tokens"]["values"], [0, 100])
        self.assertEqual(rows["cost.calls"]["values"], [0, 2])
        self.assertEqual(rows["cost.calls"]["present"], [True, True])
        self.assertEqual(rows["usage.tokens"]["present"], [False, False])
        self.assertEqual(rows["cost.calls"]["sources"],
                         ["conclusion.metrics.cost_dimensions.tool_calls.candidate"] * 2)

    def test_score_direction_follows_recorded_scoring_definition(self):
        scoring = dict(SCORING, direction="lower_is_better")
        selected = [{"phase": "validation", "scoring": scoring}] * 2
        raws = [{"experiment": {"candidate": {"score": 0.5}}}] * 2
        rows = {row["id"]: row for row in observatory._build_result_metrics(
            selected, raws, True)}
        self.assertEqual(rows["score"]["direction"], "low")


class RsiObservatoryCompareSnapshotTest(unittest.TestCase):
    def _compare(self, base, *keys):
        args = ["compare"]
        for key in keys:
            args.extend(["--experiment", key])
        proc = _run(base, *args)
        return proc, (json.loads(proc.stdout) if proc.returncode == 0 else None)

    def _prepare(self, base, prep_id, *, population=2, budget=4, seed=0,
                 samples=None, include_policy=True, tamper=False):
        spec = _prep_spec(prep_id, population, budget, seed,
                          samples or {"eval": ["S-1", "S-2"]})
        _write_prep(base, prep_id, spec, include_policy=include_policy, tamper=tamper)
        return spec

    def _record(self, base, prep_id, spec, *, tokens=10, usage_values=None):
        store = RSIStore(base)
        store.record_search(_search_payload(spec, tokens=tokens,
                                            usage_values=usage_values),
                            experiment_id=prep_id, run_id=prep_id + "/search")
        return store

    def test_conditions_come_from_each_prep_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec_a = self._prepare(base, "prep-a", population=2, budget=4, seed=0,
                                   samples={"eval": ["S-1", "S-2"]})
            spec_b = self._prepare(base, "prep-b", population=4, budget=8, seed=1,
                                   samples={"eval": ["S-1", "S-3"]})
            self._record(base, "prep-a", spec_a, tokens=10)
            self._record(base, "prep-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "prep-a", "prep-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            snapshots = {item["experimentId"]: item for item in payload["snapshots"]}
            for prep_id in ("prep-a", "prep-b"):
                self.assertEqual(snapshots[prep_id]["source"], "prep")
                self.assertTrue(snapshots[prep_id]["prep"]["found"])
                self.assertTrue(all(item["status"] == "ok"
                                    for item in snapshots[prep_id]["prep"]["integrity"]))
            conditions = {row["key"]: row for row in payload["conditions"]}
            self.assertEqual(conditions["algorithm.primary"]["values"], ["gepa", "gepa"])
            self.assertEqual(conditions["config.param.population"]["values"], [2, 4])
            self.assertTrue(conditions["config.param.population"]["differs"])
            self.assertEqual(conditions["config.budget.gepa.target_runs"]["values"], [4, 8])
            self.assertEqual(conditions["seed.spec"]["values"], [0, 1])
            self.assertEqual(conditions["dataset.role.eval"]["values"],
                             [["S-1", "S-2"], ["S-1", "S-3"]])
            self.assertEqual(conditions["materials.seed_digest"]["present"], [True, True])
            self.assertEqual(conditions["constraints.objective.primary"]["values"],
                             ["case_hit", "case_hit"])
            self.assertEqual(conditions["constraints.objective.hard_constraints"]["values"],
                             [["safety", "fix"], ["safety", "fix"]])

    def test_result_metrics_show_values_delta_and_rate(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec_a = self._prepare(base, "prep-a", population=2, budget=4, seed=0)
            spec_b = self._prepare(base, "prep-b", population=4, budget=8, seed=1)
            self._record(base, "prep-a", spec_a, tokens=10)
            self._record(base, "prep-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "prep-a", "prep-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            metrics = {row["id"]: row for row in payload["resultMetrics"]}
            self.assertEqual(metrics["score"]["values"], [0.2, 0.2])
            self.assertEqual(metrics["score"]["delta"], 0.0)
            # 搜索记录的 token 走 usage.tokens；cost.tokens 是一次诊断的口径，
            # 搜索记录没写就是缺失，不回退到搜索主臂的预算消耗。
            self.assertEqual(metrics["usage.tokens"]["values"], [10.0, 20.0])
            self.assertEqual(metrics["usage.tokens"]["delta"], 10.0)
            self.assertEqual(metrics["usage.tokens"]["rate"], 1.0)
            self.assertEqual(metrics["usage.tokens"]["sources"],
                             ["usage.values.tokens", "usage.values.tokens"])
            self.assertEqual(metrics["cost.tokens"]["present"], [False, False])
            self.assertEqual(metrics["cost.tokens"]["values"], [None, None])
            # worker_calls 不得冒充诊断工具调用。
            self.assertEqual(metrics["cost.calls"]["present"], [False, False])
            self.assertEqual(metrics["usage.worker_calls"]["values"], [1.0, 1.0])
            self.assertEqual(metrics["root_cause"]["values"], [0.6, 0.6])
            self.assertFalse(metrics["case_hit"]["present"][0])
            self.assertTrue(payload["charts"]["bars"])
            self.assertTrue(payload["charts"]["candidateLines"]["available"])
            self.assertTrue(payload["charts"]["sampleLines"]["available"])

    def test_missing_prep_falls_back_to_event_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec = _prep_spec("event-only", 2, 4, 0, {"eval": ["S-1"]})
            self._record(base, "event-only", spec, tokens=10)
            spec_b = _prep_spec("event-only-b", 4, 8, 1, {"eval": ["S-1"]})
            self._record(base, "event-only-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "event-only", "event-only-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual([item["source"] for item in payload["snapshots"]],
                             ["event", "event"])
            self.assertFalse(payload["snapshots"][0]["prep"]["found"])
            self.assertIn("prep", payload["snapshots"][0]["missing"])
            conditions = {row["key"]: row for row in payload["conditions"]}
            self.assertEqual(conditions["config.param.population"]["values"], [2, 4])

    def test_event_snapshot_without_policy_does_not_break_compare(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            for name in ("event-a", "event-b"):
                payload = _search_payload(
                    _prep_spec(name, 2, 4, 0, {"eval": ["S-1"]}), tokens=10)
                payload["config_snapshot"] = {}
                store.record_search(payload, experiment_id=name, run_id=name + "/search")
            proc, payload = self._compare(base, "event-a", "event-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual([item["source"] for item in payload["snapshots"]],
                             ["event", "event"])
            self.assertIn("policy", payload["snapshots"][0]["missing"])

    def test_no_snapshot_marks_conditions_missing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({"stop_reason": "population"},
                                experiment_id="bare-a", run_id="bare-a/search")
            store.record_search({"stop_reason": "complete"},
                                experiment_id="bare-b", run_id="bare-b/search")
            proc, payload = self._compare(base, "bare-a", "bare-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual([item["source"] for item in payload["snapshots"]],
                             ["event", "event"])
            self.assertTrue(all(not row["present"][0] and not row["present"][1]
                                for row in payload["resultMetrics"]))
            self.assertEqual(payload["charts"]["bars"], [])
            self.assertIn("spec", payload["snapshots"][0]["missing"])

    def test_prep_hash_mismatch_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec = self._prepare(base, "prep-a", tamper=True)
            self._record(base, "prep-a", spec, tokens=10)
            spec_b = self._prepare(base, "prep-b")
            self._record(base, "prep-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "prep-a", "prep-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            integrity = payload["snapshots"][0]["prep"]["integrity"]
            self.assertTrue(any(item["status"] == "mismatch" for item in integrity))
            self.assertIn("prep_integrity", payload["snapshots"][0]["missing"])
            self.assertIn("prep_integrity",
                          {check["id"] for check in payload["comparability"]["checks"]})

    def test_prep_spec_and_event_spec_mismatch_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec = self._prepare(base, "prep-a", population=2)
            event_spec = _prep_spec("prep-a", 3, 4, 0, {"eval": ["S-1", "S-2"]})
            self._record(base, "prep-a", event_spec, tokens=10)
            spec_b = self._prepare(base, "prep-b", population=4)
            self._record(base, "prep-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "prep-a", "prep-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(payload["snapshots"][0]["specMatch"])
            self.assertIn("spec_snapshot",
                          {check["id"] for check in payload["comparability"]["checks"]})

    def test_old_prep_without_policy_uses_event_policy_and_labels_source(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            spec = self._prepare(base, "prep-a", include_policy=False)
            spec_b = self._prepare(base, "prep-b")
            self._record(base, "prep-a", spec, tokens=10)
            self._record(base, "prep-b", spec_b, tokens=20)
            proc, payload = self._compare(base, "prep-a", "prep-b")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(payload["snapshots"][0]["sourceByGroup"]["constraints"], "event")
            row = next(item for item in payload["conditions"]
                       if item["key"] == "constraints.objective.primary")
            self.assertEqual(row["values"], ["case_hit", "case_hit"])
            self.assertEqual(row["sources"][0], "event")


class RsiObservatoryExportTest(unittest.TestCase):
    def _export(self, base, out, *extra):
        return _run(base, "export", "--out", str(out), "--actor", "alice", *extra)

    def test_export_omits_diff_and_local_paths_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record(base)
            out = Path(td) / "publish"
            proc = self._export(base, out)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], "rsi-observatory-manifest-v1")
            self.assertEqual(len(manifest["records"]), 1)
            entry = manifest["records"][0]
            self.assertEqual(entry["namespace"], "alice")
            self.assertTrue(entry["at"])
            record = json.loads((out / entry["path"]).read_text(encoding="utf-8"))
            self.assertEqual(record["schema"], "rsi-observatory-export-v1")
            self.assertIsNone(record["diff"]["text"])
            self.assertFalse(record["diff"]["included"])
            text = json.dumps(record, ensure_ascii=False)
            self.assertNotIn("/tmp/ws", text)
            self.assertNotIn("workspace", text)
            self.assertEqual(record["scores"]["candidate"], 0.5)

    def test_export_include_diff_changes_content_and_conflicts(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record(base)
            out = Path(td) / "publish"
            first = self._export(base, out)
            self.assertEqual(first.returncode, 0, first.stderr)
            again = self._export(base, out)
            self.assertEqual(again.returncode, 0, again.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["records"]), 1)
            with_diff = self._export(base, out, "--include-diff")
            self.assertEqual(with_diff.returncode, 5, with_diff.stderr)
            self.assertIn("不覆盖", with_diff.stderr)

    def test_export_rejects_local_path_in_text(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record_scored(base, "EX-A", baseline=0.5, candidate=0.5, scoring=SCORING,
                           summary="/home/customer/secret case")
            out = Path(td) / "publish"
            proc = self._export(base, out)
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertIn("本机路径", proc.stderr)

    def test_export_rejects_embedded_paths_and_file_urls(self):
        cases = [
            "see D:\\working\\ascend-sleuth\\traces\\a.yaml",
            "日志在D:\\working\\ascend-sleuth\\traces\\a.yaml",
            "路径是“D:\\ws\\a”",
            "日志在/home/customer/x",
            "日志在/var/log/npu/slog/debug 里",
            "see /usr/local/Ascend/log",
            "see /srv/customer/secret.log",
            "//server/share/x",
            "file:///D:/working/ws/secret.md",
            ".s2-replay/evolve/rsi-events.jsonl",
        ]
        for summary in cases:
            with self.subTest(summary=summary):
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td) / "evolve"
                    _record_scored(base, "EX-A", baseline=0.5, candidate=0.5,
                                   scoring=SCORING, summary=summary)
                    out = Path(td) / "publish"
                    proc = self._export(base, out)
                    self.assertEqual(proc.returncode, 5, proc.stderr)
                    self.assertIn("本机路径", proc.stderr)

    def test_export_rejects_path_in_sample_digest_key(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_search({
                "dataset": {"roles": {"eval": ["S-1"]},
                            "sample_digests": {"日志在/home/customer/S-1.yaml": "abc"},
                            "missing": []},
            }, experiment_id="x1", run_id="x1/search")
            out = Path(td) / "publish"
            proc = self._export(base, out)
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertIn("字段名", proc.stderr)

    def test_export_rejects_path_inside_included_diff(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_experiment(
                _proposal(diff="+ path = /home/customer/secret\n"),
                _experiment(), _conclusion(), _tasks(), _collected(), "insufficient")
            out = Path(td) / "publish"
            proc = self._export(base, out, "--include-diff")
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertIn("本机路径", proc.stderr)

    def test_export_rejects_path_at_diff_line_start(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            store.record_experiment(
                _proposal(diff="+/home/customer/x\n-D:\\ws\\a\n"),
                _experiment(), _conclusion(), _tasks(), _collected(), "insufficient")
            out = Path(td) / "publish"
            proc = self._export(base, out, "--include-diff")
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertIn("本机路径", proc.stderr)

    def test_pr_refresh_can_be_republished(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            _record(base)
            out = Path(td) / "publish"
            self.assertEqual(self._export(base, out).returncode, 0)
            store.append("archive", {"delivery": {
                "proposal_id": "P-1", "repo": "pillumina/ascend-sleuth",
                "number": 720, "head_sha": "abc1234",
                "fetched_at": "2026-12-07T10:00:00+00:00",
                "url": "https://github.com/pillumina/ascend-sleuth/pull/720",
            }}, proposal_id="P-1")
            refreshed = self._export(base, out)
            self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["records"]), 1)
            record = json.loads((out / manifest["records"][0]["path"])
                                .read_text(encoding="utf-8"))
            self.assertEqual(record["delivery"]["head_sha"], "abc1234")

    def test_export_keeps_duplicate_old_experiment_ids_apart(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            store = RSIStore(base)
            for index in range(2):
                store.append("experiment", {
                    "proposal": {"id": "P-OLD"}, "conclusion": {},
                    "experiment": {"summary": "old {}".format(index)},
                    "rollout": {},
                }, experiment_id="EX-OLD")
            out = Path(td) / "publish"
            proc = self._export(base, out)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["records"]), 2)
            self.assertEqual(len({item["path"] for item in manifest["records"]}), 2)

    def test_export_keeps_other_namespaces(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "evolve"
            _record(base)
            out = Path(td) / "publish"
            self.assertEqual(self._export(base, out).returncode, 0)
            second = _run(base, "export", "--out", str(out), "--actor", "bob")
            self.assertEqual(second.returncode, 0, second.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(item["namespace"] for item in manifest["records"]),
                             ["alice", "bob"])
            self.assertTrue((out / "alice").is_dir())
            self.assertTrue((out / "bob").is_dir())


class RsiObservatoryDeliveryTest(unittest.TestCase):
    def test_delivery_with_source_experiment_is_shown_on_validation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = root / ".s2-replay" / "evolve"
            _record(base)
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            created = run_cli(
                "experiment", "delivery", "--root", str(root),
                "--proposal", "P-1", "--repo", "pillumina/ascend-sleuth",
                "--number", "720", "--head-sha", "abc1234",
                "--source-experiment-id", "x1")
            self.assertEqual(created.returncode, 0, created.stderr)
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertEqual(detail["delivery"]["number"], 720)
            self.assertEqual(detail["delivery"]["source_experiment_id"], "x1")

    def test_delivery_snapshot_is_append_only_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = root / ".s2-replay" / "evolve"
            _record(base)
            row = json.loads(_run(base, "list").stdout)["experiments"][0]
            args = ["experiment", "delivery", "--root", str(root),
                    "--proposal", "P-1", "--repo", "pillumina/ascend-sleuth",
                    "--number", "720", "--head-sha", "abc1234"]
            first = run_cli(*args)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertTrue(json.loads(first.stdout)["created"])
            second = run_cli(*args)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertFalse(json.loads(second.stdout)["created"])
            third = run_cli(*args[:-1], "def5678")
            self.assertEqual(third.returncode, 0, third.stderr)
            self.assertTrue(json.loads(third.stdout)["created"])
            detail = json.loads(_run(base, "detail",
                                     "--experiment", row["eventId"]).stdout)
            self.assertEqual(detail["delivery"]["head_sha"], "def5678")
            self.assertEqual(detail["delivery"]["number"], 720)
            self.assertEqual(detail["delivery"]["repo"], "pillumina/ascend-sleuth")
            listed = json.loads(_run(base, "list").stdout)["experiments"][0]
            self.assertEqual(listed["delivery"]["repo"], "pillumina/ascend-sleuth")


if __name__ == "__main__":
    unittest.main()
