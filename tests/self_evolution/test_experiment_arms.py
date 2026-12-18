# -*- coding: utf-8 -*-
"""组合实验：spec 校验、多组对照、顺序链交接与断点续跑。"""

import json
import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.experiment_session import ExperimentError, ExperimentSession  # noqa: E402
from evolve.cli.arms import cmd_arms_drive  # noqa: E402
from evolve.experiment_spec import (ArmSpec, ExperimentSpec,  # noqa: E402
                                    ExperimentSpecError)
from evolve.flow import run_proposal  # noqa: E402
from evolve.proposal_engine import ProposalArchive, ProposalEngine  # noqa: E402
from evolve.store import open_store, sha256_text  # noqa: E402
from tests.self_evolution.test_cli import run_cli  # noqa: E402
from tests.self_evolution.test_flow import _draft, _policy, _repo  # noqa: E402

SCRIPT = ROOT / "scripts" / "evolve.py"
SOURCE_RUN = "EX-SRC/gepa"


def arm(name, loop, **kwargs):
    return ArmSpec(name=name, loop=loop, **kwargs)


def spec(**overrides):
    data = dict(
        id="x1", target="skill", component="diagnose.routing_hints",
        arms=[arm("control", "baseline", budget={"target_runs": 4}),
              arm("gepa", "gepa", params={"population": 2},
                  budget={"target_runs": 6})],
        samples={"eval": ["s1", "s2"], "dev": ["d1"]},
        composition="parallel", primary_arm="gepa", eval_role="dev",
        seed_text="seed text",
    )
    data.update(overrides)
    return ExperimentSpec(**data)


def scorer(action):
    if action["kind"] == "evaluate":
        if action["sample_id"].startswith("s"):
            return {"score": 0.2, "feedback": ""}
        return {"score": 0.6, "feedback": ""}
    if action["kind"] == "reflect":
        return {"text": "better text"}
    if action["kind"] == "merge":
        return {"text": action["proposals"][0]}
    raise AssertionError(action["kind"])


def drive(session, limit=300):
    for _ in range(limit):
        pending = session.next_action()
        if pending.get("kind") == "stop":
            return pending
        session.apply(pending, scorer(pending["action"]))
    raise AssertionError("experiment did not stop")


class ExperimentSpecTest(unittest.TestCase):
    def test_elapsed_limit_stops_pending_action_and_preserves_partial_result(self):
        session = ExperimentSession(spec())
        session.next_action()
        session.automation = {"limits": {"max_seconds": 1}, "started_epoch": 1}
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.next_action()["reason"], "time_limit")
        self.assertTrue(restored.result()["done"])
        self.assertEqual(len(restored.result()["arms"]), 1)
        self.assertIsNone(restored.pending)

    def test_user_stop_preserves_candidates_and_rejects_late_results(self):
        session = ExperimentSession(spec())
        pending = session.next_action()
        session.stop()
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.next_action(), {"kind": "stop", "reason": "user_stop"})
        self.assertIsNotNone(restored.loop)
        with self.assertRaises(ExperimentError):
            restored.apply(pending, scorer(pending["action"]))

    def test_drive_runs_real_executor_and_respects_approval(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state.json"
            session = ExperimentSession(spec(
                arms=[arm("control", "baseline", budget={"target_runs": 2})],
                samples={"eval": ["s1"]}, primary_arm="control", eval_role="eval"))
            session.automation = {"mode": "assisted", "approvals": ["evaluate"]}
            state.write_text(json.dumps(session.to_dict()), encoding="utf-8")
            command = json.dumps([sys.executable, "-c",
                "import json,sys; json.load(sys.stdin); print(json.dumps({'score': 0.7}))"])
            args = argparse.Namespace(state=str(state), target_command=command,
                worker_command="", judge_command="", cwd=td, timeout=10, max_actions=1)
            self.assertEqual(cmd_arms_drive(args), 0)
            waiting = ExperimentSession.from_dict(json.loads(state.read_text(encoding="utf-8")))
            self.assertTrue(waiting.awaiting_approval())
            waiting.approve(waiting.action_key())
            state.write_text(json.dumps(waiting.to_dict()), encoding="utf-8")
            self.assertEqual(cmd_arms_drive(args), 0)
            advanced = ExperimentSession.from_dict(json.loads(state.read_text(encoding="utf-8")))
            self.assertEqual(advanced.loop.budget.spent("target_runs"), 1)
            self.assertIsNone(advanced.pending)

    def test_drive_reuses_completed_action_receipt_after_restart(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state.json"
            session = ExperimentSession(spec(
                arms=[arm("control", "baseline", budget={"target_runs": 2})],
                samples={"eval": ["s1"]}, primary_arm="control", eval_role="eval"))
            session.next_action()
            state.write_text(json.dumps(session.to_dict()), encoding="utf-8")
            receipt = Path(str(state) + ".action-result.json")
            receipt.write_text(json.dumps({"action_key": session.action_key(),
                "result": {"score": 0.8}}), encoding="utf-8")
            args = argparse.Namespace(state=str(state),
                target_command=json.dumps([sys.executable, "-c", "raise SystemExit(9)"]),
                worker_command="", judge_command="", cwd=td, timeout=10, max_actions=1)
            self.assertEqual(cmd_arms_drive(args), 0)
            restored = ExperimentSession.from_dict(json.loads(state.read_text(encoding="utf-8")))
            self.assertEqual(restored.loop.budget.spent("target_runs"), 1)
            self.assertFalse(receipt.exists())

    def test_drive_dispatches_search_target_and_worker_until_stop(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state.json"
            session = ExperimentSession(spec(
                arms=[arm("gepa", "gepa", params={"population": 2},
                          budget={"target_runs": 3, "worker_calls": 2})],
                samples={"eval": ["s1"]}, primary_arm="gepa", eval_role="eval"))
            state.write_text(json.dumps(session.to_dict()), encoding="utf-8")
            command = json.dumps([sys.executable, "-c",
                "import json,sys; a=json.load(sys.stdin)['action']; "
                "print(json.dumps({'score': 0.5} if a['kind']=='evaluate' "
                "else {'text': a['skill']+' improved'}))"])
            args = argparse.Namespace(state=str(state), target_command=command,
                worker_command=command, judge_command="", cwd=td, timeout=10, max_actions=20)
            self.assertEqual(cmd_arms_drive(args), 0)
            finished = ExperimentSession.from_dict(json.loads(state.read_text(encoding="utf-8")))
            self.assertEqual(finished.phase, "done")
            self.assertEqual(finished.arm_results[0]["loop"], "gepa")
            self.assertEqual(finished.arm_results[0]["budget"]["used"]["worker_calls"], 1)

    def test_approval_and_pause_survive_restore(self):
        session = ExperimentSession(spec())
        session.automation = {"mode": "assisted", "approvals": ["evaluate"]}
        pending = session.next_action()
        key = session.action_key()
        self.assertTrue(session.awaiting_approval())
        with self.assertRaises(ExperimentError):
            session.apply(pending, scorer(pending["action"]))
        session.paused = True
        restored = ExperimentSession.from_dict(session.to_dict())
        with self.assertRaises(ExperimentError):
            restored.approve(key)
        restored.paused = False
        with self.assertRaises(ExperimentError):
            restored.approve("stale-key")
        restored.approve(key)
        self.assertFalse(restored.awaiting_approval())
        self.assertEqual(restored.approvals[0]["action_key"], key)
        restored.apply(pending, scorer(pending["action"]))
        self.assertIsNone(restored.approved_action)
        self.assertEqual(len(ExperimentSession.from_dict(restored.to_dict()).approvals), 1)

    def test_valid_spec_defaults_primary_when_missing(self):
        data = spec(primary_arm="")
        validated = data.validate()
        self.assertEqual(validated.primary_arm, "gepa")

    def test_duplicate_sample_across_roles_rejected(self):
        data = spec(samples={"eval": ["s1", "s2"], "dev": ["s1"]})
        with self.assertRaises(ExperimentSpecError):
            data.validate()

    def test_unknown_sample_role_rejected(self):
        data = spec(samples={"eval": ["s1"], "test": ["s2"]})
        with self.assertRaises(ExperimentSpecError):
            data.validate()

    def test_unknown_loop_rejected(self):
        data = spec(arms=[arm("x", "nope")])
        with self.assertRaises(ExperimentSpecError):
            data.validate()

    def test_reapo_control_arm_does_not_borrow_fixed_role_check(self):
        spec = ExperimentSpec(
            id="reapo-control", target="skill", component="diagnose.routing_hints",
            arms=[arm("control", "baseline", budget={"target_runs": 2}),
                  arm("reapo", "reapo", budget={"target_runs": 2})],
            samples={"train": ["t1"], "eval": ["e1"]},
            composition="parallel", primary_arm="reapo", eval_role="eval",
            seed_text="seed",
        )
        spec.validate()

    def test_parallel_audit_mix_rejected(self):
        data = spec(arms=[
            arm("gepa", "gepa"),
            arm("audit", "loo", budget={"target_runs": 4}),
        ])
        with self.assertRaises(ExperimentSpecError):
            data.validate()

    def test_sequential_rejects_audit_and_primary(self):
        data = spec(composition="sequential", primary_arm="",
                    arms=[arm("gepa", "gepa"), arm("audit", "loo")])
        with self.assertRaises(ExperimentSpecError):
            data.validate()
        data = spec(composition="sequential", primary_arm="gepa",
                    arms=[arm("gepa", "gepa")])
        with self.assertRaises(ExperimentSpecError):
            data.validate()

    def test_role_mapping_is_resolved(self):
        data = spec(
            samples={"train": ["t1", "t2"], "dev": ["d1"]},
            arms=[arm("skillopt", "skillopt",
                      roles={"train": "train", "dev": "dev"})],
            primary_arm="",
        )
        validated = data.validate()
        self.assertEqual(validated.data_for(validated.arms[0]),
                         {"train": ["t1", "t2"], "dev": ["d1"]})

    def test_missing_mapped_role_rejected(self):
        data = spec(
            samples={"eval": ["s1"], "dev": ["d1"]},
            arms=[arm("skillopt", "skillopt")],
        )
        with self.assertRaises(ExperimentSpecError):
            data.validate()


class ExperimentSessionTest(unittest.TestCase):
    def test_decisions_are_written_for_arms(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "decisions.jsonl"
            session = ExperimentSession(spec(), decisions_path=str(path))
            drive(session)
            self.assertTrue(path.exists())
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(rows)
            self.assertTrue(all("loop" in row for row in rows))
            restored = ExperimentSession.from_dict(session.to_dict())
            self.assertEqual(restored.decisions_path, str(path))

    def test_three_arms_including_skillopt(self):
        data = spec(
            samples={"train": ["t1", "t2"], "dev": ["d1"]},
            primary_arm="skillopt",
            arms=[
                arm("control", "baseline", roles={"eval": "dev"},
                    budget={"target_runs": 4}),
                arm("gepa", "gepa", roles={"eval": "dev"},
                    params={"population": 2}, budget={"target_runs": 6}),
                arm("skillopt", "skillopt",
                    params={"epochs": 1, "batch_size": 2,
                            "reflection_minibatch": 1},
                    budget={"target_runs": 12, "worker_calls": 6}),
            ],
        )

        def scorer(action):
            if action["kind"] == "evaluate":
                edited = "edit" in action.get("skill", "")
                if action.get("phase") == "dev" or action["sample_id"].startswith("d"):
                    return {"score": 0.7 if edited else 0.4}
                return {"score": 0.8 if edited else 0.3}
            if action["kind"] == "reflect":
                return {"text": action["skill"] + "\n# edit"}
            if action["kind"] == "merge":
                return {"text": action["proposals"][0]}
            raise AssertionError(action["kind"])

        session = ExperimentSession(data)
        for _ in range(200):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            session.apply(pending, scorer(pending["action"]))
        result = session.result()
        self.assertEqual([item["arm"] for item in result["arms"]],
                         ["control", "gepa", "skillopt"])
        self.assertEqual(result["primary_eval_score"], 0.7)
        self.assertEqual(result["arms"][2]["accepted"], 1)

    def test_multi_arm_produces_comparable_eval(self):
        session = ExperimentSession(spec())
        pending = drive(session)
        self.assertEqual(pending["reason"], "complete")
        result = session.result()
        self.assertEqual([item["arm"] for item in result["arms"]],
                         ["control", "gepa"])
        self.assertTrue(all("eval_score" in item for item in result["arms"]))
        self.assertEqual(result["primary_arm"], "gepa")
        self.assertEqual(result["primary_eval_score"], 0.6)

    def test_multifile_candidate_survives_reflection_and_eval(self):
        session = ExperimentSession(spec(seed_text="", seed_files={
            "skills/diagnose/SKILL.md": "seed text",
            "scripts/src_fetch.py": "timeout = 30",
        }))
        for _ in range(300):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            if action["kind"] == "evaluate":
                session.apply(pending, {
                    "score": 0.2 if action["sample_id"].startswith("s") else 0.6,
                })
            elif action["kind"] == "reflect":
                files = dict(action["files"])
                files["skills/diagnose/SKILL.md"] += " improved"
                session.apply(pending, {"files": files})
            else:
                raise AssertionError(action["kind"])
        result = session.result()
        gepa = next(item for item in result["arms"] if item["arm"] == "gepa")
        self.assertIn("improved", gepa["best_files"]["skills/diagnose/SKILL.md"])
        self.assertEqual(gepa["best_files"]["scripts/src_fetch.py"], "timeout = 30")
        self.assertTrue(gepa["best_files"])
        self.assertIn("eval_score", gepa)
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.to_dict()["spec"]["seed_files"],
                         session.spec.seed_files)

    def test_sequential_hands_off_best_snapshot(self):
        session = ExperimentSession(spec(
            composition="sequential", primary_arm="",
            arms=[arm("first", "gepa", budget={"target_runs": 4}),
                  arm("second", "gepa", budget={"target_runs": 4})],
        ))
        def candidate_scorer(action):
            if action["kind"] == "evaluate":
                return {"score": 0.9 if action["candidate_id"] != "seed" else 0.2}
            if action["kind"] == "reflect":
                return {"text": "better text"}
            raise AssertionError(action["kind"])

        for _ in range(100):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            session.apply(pending, candidate_scorer(pending["action"]))
        first, second = session.result()["arms"]
        self.assertEqual(first["best_skill"], "better text")
        self.assertEqual(second["candidates"][0]["text"], "better text")
        source = session.arm_seed_sources["second"]
        self.assertEqual(source["sourceArm"], "first")
        self.assertEqual(source["sourceCandidateId"], first["best_id"])
        self.assertEqual(source["sourceRunId"], first["run_id"])
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.arm_seed_sources, session.arm_seed_sources)

    def test_single_search_arm_becomes_primary(self):
        data = spec(
            arms=[arm("only", "gepa", roles={"eval": "dev"},
                      budget={"target_runs": 4})],
            primary_arm="",
        )
        self.assertEqual(data.validate().primary_arm, "only")

    def test_arm_stop_reason_is_preserved(self):
        data = spec(
            samples={"audit": ["a1", "a2"]},
            arms=[arm("audit", "loo",
                      params={"units": [{"id": "u1"}, {"id": "u2"}]},
                      budget={"target_runs": 4})],
            primary_arm="", eval_role="dev",
        )
        session = ExperimentSession(data)
        for _ in range(20):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            self.assertEqual(action["kind"], "evaluate")
            session.apply(pending, {
                "score": 0.8 if action["variant"] == "full" else 0.81,
            })
        result = session.result()
        self.assertEqual(result["arms"][0]["stop_reason"], "budget")
        self.assertEqual(result["arms"][0]["calls"], 4)

    def test_restore_old_state_counts_prior_actions_and_marks_missing_history(self):
        session = ExperimentSession(spec(arms=[arm("control", "baseline")], primary_arm="control"))
        first = session.next_action()
        session.apply(first, {"score": 0.25})
        state = session.to_dict()
        state.pop("measurements")
        resumed = ExperimentSession.from_dict(state)
        drive(resumed)
        result = resumed.result()["arms"][0]
        self.assertEqual(result["measurements"]["evaluation_rollouts"], result["calls"])
        self.assertTrue(result["measurements"]["partial_history"])
        self.assertIsNone(result["measurements"]["tokens"])

    def test_roundtrip_keeps_pending_action(self):
        session = ExperimentSession(spec())
        pending = session.next_action()
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.next_action(), pending)
        restored.apply(pending, {"score": 0.2, "feedback": ""})
        follow = restored.next_action()
        self.assertNotEqual(follow, pending)

    def test_single_audit_arm_runs_without_eval(self):
        data = spec(
            samples={"audit": ["a1"]},
            arms=[arm("audit", "loo", params={"units": [{"id": "u1"}]},
                      budget={"target_runs": 4})],
            primary_arm="", composition="parallel", eval_role="dev",
        )
        session = ExperimentSession(data)
        result = drive(session)
        self.assertEqual(result["reason"], "complete")
        arm_result = session.result()["arms"][0]
        self.assertNotIn("eval_score", arm_result)

    def test_record_metadata_roundtrip(self):
        session = ExperimentSession(spec())
        session.dataset = {"roles": {"eval": ["s1"]}, "sample_digests": {"s1": "abc"},
                           "missing": []}
        session.config_snapshot = {"policy_hash": "h", "policy": {"decision": {}}}
        session.record_source = {"actor": "alice", "purpose": "compare"}
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.dataset, session.dataset)
        self.assertEqual(restored.config_snapshot, session.config_snapshot)
        self.assertEqual(restored.record_source, session.record_source)
        self.assertEqual(restored.result()["record_source"], {"actor": "alice",
                                                              "purpose": "compare"})

    def test_arm_result_carries_run_id_and_seed_digest(self):
        session = ExperimentSession(spec())
        drive(session)
        result = session.result()
        self.assertEqual(result["run_id"], "x1/search")
        self.assertEqual(result["arms"][0]["run_id"], "x1/control")
        self.assertEqual(result["arms"][0]["seed_digest"], sha256_text("seed text"))

    def test_seed_digest_survives_state_roundtrip(self):
        session = ExperimentSession(spec())
        for _ in range(3):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            session.apply(pending, scorer(pending["action"]))
        restored = ExperimentSession.from_dict(session.to_dict())
        drive(restored)
        first, second = restored.result()["arms"]
        # 并行组合：两臂都从 spec 的 seed_text 起跑。
        self.assertEqual(first["seed_digest"], sha256_text("seed text"))
        self.assertEqual(second["seed_digest"], sha256_text("seed text"))

    def test_history_candidates_use_best_skill_digest(self):
        from evolve.cli.arms import _arm_candidates  # noqa: E402
        arm = {
            "arm": "skillopt", "run_id": "x1/skillopt", "best_id": "c1",
            "best_skill": "better text",
            "history": [{"id": "seed", "parent": None, "score": 0.2},
                        {"id": "c1", "parent": "seed", "score": 0.9}],
        }
        rows = {row["candidate_id"]: row for row in _arm_candidates(arm)}
        self.assertEqual(rows["c1"]["text_digest"], sha256_text("better text"))
        self.assertIsNone(rows["seed"]["text_digest"])

    def test_sequential_arm_seed_digest_follows_previous_best(self):
        session = ExperimentSession(spec(
            composition="sequential", primary_arm="",
            arms=[arm("first", "gepa", budget={"target_runs": 4}),
                  arm("second", "gepa", budget={"target_runs": 4})],
        ))

        def scorer_for_sequential(action):
            if action["kind"] == "evaluate":
                return {"score": 0.9 if action["candidate_id"] != "seed" else 0.2}
            if action["kind"] == "reflect":
                return {"text": "better text"}
            raise AssertionError(action["kind"])

        for _ in range(100):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            session.apply(pending, scorer_for_sequential(pending["action"]))
        first, second = session.result()["arms"]
        self.assertEqual(first["seed_digest"], sha256_text("seed text"))
        self.assertEqual(second["seed_digest"], sha256_text("better text"))


def _write_sample(root, sample_id):
    path = root / ".s2-replay" / "evolve" / "samples" / f"{sample_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "id: {}\nstatus: active\nobject_type: diagnosis\norigin: core\n"
        "purpose: regression\nsource: github/example/repo#1\n"
        "input:\n  title: sample {}\nexpected:\n  resolution: fix it\n".format(sample_id, sample_id),
        encoding="utf-8",
    )


def _spec_text(experiment_id="cli1"):
    return (
        f"id: {experiment_id}\ntarget: skill\ncomponent: diagnose.routing_hints\n"
        "composition: parallel\nprimary_arm: gepa\neval_role: dev\n"
        "seed_text: seed text\nsamples:\n  eval: [s1, s2]\n  dev: [d1]\n"
        "arms:\n"
        "  - name: gepa\n    loop: gepa\n    params: {population: 2}\n"
        "    budget: {target_runs: 6}\n"
        "  - name: control\n    loop: baseline\n    budget: {target_runs: 4}\n"
    )


class ArmsRecordCliTest(unittest.TestCase):
    """``arms result`` 写搜索记录：只写一次，重复查询不追加。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _write_sample(self.root, "s1")

    def _spec(self):
        path = self.root / "spec.yaml"
        path.write_text(_spec_text(), encoding="utf-8")
        return path

    def _run(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, encoding="utf-8",
                              cwd=str(ROOT))

    def _drive_state(self, state):
        data = json.loads(state.read_text(encoding="utf-8"))
        session = ExperimentSession.from_dict(data)
        drive(session)
        state.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
                         encoding="utf-8")

    def test_cli_pauses_and_approves_exact_pending_action(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root),
                         "--automation-mode", "assisted", "--approve-kind", "evaluate")
        self.assertEqual(init.returncode, 0, init.stderr)
        nxt = self._run("experiment", "arms", "next", "--state", str(state))
        self.assertEqual(nxt.returncode, 0, nxt.stderr)
        waiting = json.loads(nxt.stdout)
        self.assertEqual(waiting["kind"], "waiting_approval")
        key = waiting["action_key"]
        paused = self._run("experiment", "arms", "pause", "--state", str(state))
        self.assertEqual(paused.returncode, 0, paused.stderr)
        self.assertEqual(json.loads(self._run("experiment", "arms", "next",
            "--state", str(state)).stdout)["kind"], "paused")
        rejected = self._run("experiment", "arms", "approve", "--state", str(state),
                             "--action-key", key)
        self.assertNotEqual(rejected.returncode, 0)
        resumed = self._run("experiment", "arms", "resume", "--state", str(state))
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        approved = self._run("experiment", "arms", "approve", "--state", str(state),
                             "--action-key", key)
        self.assertEqual(approved.returncode, 0, approved.stderr)
        status = json.loads(self._run("experiment", "arms", "status",
            "--state", str(state)).stdout)
        self.assertFalse(status["waiting_approval"])
        self.assertEqual(status["action_key"], key)

    def test_result_writes_search_record_once(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root),
                         "--actor", "alice", "--purpose", "compare arms",
                         "--source-revision", "abc1234")
        self.assertEqual(init.returncode, 0, init.stderr)
        loaded = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(loaded["dataset"]["roles"]["eval"], ["s1", "s2"])
        self.assertIsNotNone(loaded["dataset"]["sample_digests"]["s1"])
        self.assertEqual(loaded["dataset"]["missing"], ["d1", "s2"])
        self.assertIn("policy_hash", loaded["config_snapshot"])
        self._drive_state(state)

        first = self._run("experiment", "arms", "result", "--state", str(state),
                          "--root", str(self.root))
        self.assertEqual(first.returncode, 0, first.stderr)
        result = json.loads(first.stdout)
        self.assertTrue(result["done"])
        self.assertEqual(result["run_id"], "cli1/search")

        events = [json.loads(line) for line in
                  (self.root / ".s2-replay" / "evolve" / "rsi-events.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(events), 1)
        data = events[0]["data"]
        self.assertEqual(data["phase"], "search")
        self.assertEqual(data["run_id"], "cli1/search")
        self.assertEqual(events[0]["experiment_id"], "cli1")
        self.assertEqual(data["actor"], "alice")
        self.assertEqual(data["purpose"], "compare arms")
        self.assertEqual(data["source_revision"], "abc1234")
        self.assertEqual(data["missing"], ["model", "tokens"])
        self.assertEqual(data["usage"]["missing"], ["tokens"])
        # 6 次循环内评估 + 两个臂各 1 次 dev 补评。
        self.assertEqual(data["usage"]["values"]["target_runs"], 8)
        self.assertEqual(data["initial_candidate_digest"], sha256_text("seed text"))
        self.assertEqual(data["dataset"]["missing"], ["d1", "s2"])
        self.assertEqual(data["algorithm"], {"id": "gepa", "version": "v2"})
        seed = [item for item in data["candidates"]
                if item["candidate_id"] == "seed" and item["arm"] == "gepa"][0]
        self.assertEqual(seed["text_digest"], sha256_text("seed text"))
        self.assertTrue(all("stop_reason" in item for item in data["rounds"]))

        second = self._run("experiment", "arms", "result", "--state", str(state),
                           "--root", str(self.root))
        self.assertEqual(second.returncode, 0, second.stderr)
        events = [json.loads(line) for line in
                  (self.root / ".s2-replay" / "evolve" / "rsi-events.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(events), 1)

    def test_missing_source_fields_are_marked_not_invented(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root))
        self.assertEqual(init.returncode, 0, init.stderr)
        self._drive_state(state)
        read = self._run("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root))
        self.assertEqual(read.returncode, 0, read.stderr)
        events = [json.loads(line) for line in
                  (self.root / ".s2-replay" / "evolve" / "rsi-events.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        data = events[0]["data"]
        for key in ("actor", "purpose", "source_revision"):
            self.assertIn(key, data["missing"])
            self.assertNotIn(key, data)
        self.assertEqual(data["model"], {"id": "", "revision": ""})
        self.assertIn("model", data["missing"])

    def test_result_no_record_skips_store(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root))
        self.assertEqual(init.returncode, 0, init.stderr)
        self._drive_state(state)
        read = self._run("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root), "--no-record")
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertFalse((self.root / ".s2-replay" / "evolve"
                          / "rsi-events.jsonl").exists())

    def test_policy_file_is_recorded_with_policy_snapshot(self):
        policy = self.root / "policy.yaml"
        policy.write_text("samples:\n  field_eval: 4\n", encoding="utf-8")
        state = self.root / "policy-state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root),
                         "--policy", str(policy))
        self.assertEqual(init.returncode, 0, init.stderr)
        snapshot = json.loads(state.read_text(encoding="utf-8"))["config_snapshot"]
        self.assertIsInstance(snapshot["policy"], dict)
        self.assertEqual(snapshot["policy_file"], str(policy))

    def test_corrupt_store_reports_error_without_traceback(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root))
        self.assertEqual(init.returncode, 0, init.stderr)
        self._drive_state(state)
        base = self.root / ".s2-replay" / "evolve"
        base.mkdir(parents=True, exist_ok=True)
        (base / "rsi-events.jsonl").write_text("{not json\n", encoding="utf-8")
        read = self._run("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root))
        self.assertEqual(read.returncode, 1, read.stderr)
        self.assertIn("invalid JSON", read.stderr)
        self.assertNotIn("Traceback", read.stderr)

    def test_unfinished_experiment_is_not_recorded(self):
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(self._spec()),
                         "--state", str(state), "--root", str(self.root))
        self.assertEqual(init.returncode, 0, init.stderr)
        read = self._run("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root))
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertFalse(json.loads(read.stdout)["done"])
        self.assertFalse((self.root / ".s2-replay" / "evolve"
                          / "rsi-events.jsonl").exists())


class PreparedRunRegistrationTest(unittest.TestCase):
    """实验配置包起跑的运行：run.json 与 state.prep 互相指认，搜索记录带 prep。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _write_sample(self.root, "s1")
        self.base = self.root / ".s2-replay" / "evolve"
        self.bundle = self.base / "workspace" / "prep" / "prep-run-1"
        self.bundle.mkdir(parents=True)
        (self.bundle / "experiment.yaml").write_text(
            _spec_text("prep-run-1"), encoding="utf-8")
        (self.bundle / "manifest.json").write_text(
            json.dumps({"schema": "rsi-prep-v1", "id": "prep-run-1"}),
            encoding="utf-8")
        self.state = self.bundle / "state.json"

    def _run(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, encoding="utf-8",
                              cwd=str(ROOT))

    def _init(self, *extra):
        result = self._run("experiment", "arms", "init",
                           "--spec", str(self.bundle / "experiment.yaml"),
                           "--state", str(self.state), "--root", str(self.root),
                           *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def _drive_state(self, state):
        data = json.loads(state.read_text(encoding="utf-8"))
        session = ExperimentSession.from_dict(data)
        drive(session)
        state.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
                         encoding="utf-8")

    def _run_events(self):
        path = self.base / "rsi-events.jsonl"
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()]

    def test_init_writes_run_json_and_state_prep(self):
        self._init("--actor", "alice", "--purpose", "跑一轮 gepa")
        run = json.loads((self.bundle / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["schema"], "rsi-run-registration-v1")
        self.assertEqual(run["prep_id"], "prep-run-1")
        self.assertEqual(run["experiment_id"], "prep-run-1")
        self.assertEqual(Path(run["spec"]), (self.bundle / "experiment.yaml").resolve())
        self.assertEqual(Path(run["state"]), self.state.resolve())
        self.assertEqual(Path(run["decisions"]),
                         Path(str(self.state.resolve()) + ".decisions.jsonl"))
        self.assertEqual(Path(run["root"]), self.root.resolve())
        self.assertTrue(run["started_at"].endswith("+00:00"))
        self.assertEqual(run["actor"], "alice")
        self.assertEqual(run["purpose"], "跑一轮 gepa")
        for key in ("finished_at", "event_id", "stop_reason"):
            self.assertIsNone(run[key])
        self.assertTrue(run["updated_at"].endswith("+00:00"))
        self.assertEqual(run["last_heartbeat_at"], run["updated_at"])

        loaded = json.loads(self.state.read_text(encoding="utf-8"))
        prep = loaded["prep"]
        self.assertEqual(prep["id"], "prep-run-1")
        self.assertEqual(Path(prep["bundle"]), self.bundle.resolve())
        self.assertEqual(Path(prep["manifest"]), (self.bundle / "manifest.json").resolve())
        self.assertEqual(Path(prep["spec"]), (self.bundle / "experiment.yaml").resolve())
        self.assertEqual(prep["started_at"], run["started_at"])

    def test_cli_observations_include_lifecycle_events_and_heartbeat(self):
        self._init("--actor", "alice", "--purpose", "跑一轮 gepa")
        decisions = Path(str(self.state.resolve()) + ".decisions.jsonl")
        self._run("experiment", "arms", "next", "--state", str(self.state))
        self._run("experiment", "arms", "apply", "--state", str(self.state),
                  "--kind", "evaluate", "--score", "0.25", "--tokens", "30")
        rows = [json.loads(line) for line in
                decisions.read_text(encoding="utf-8").splitlines()]
        kinds = [row["kind"] for row in rows]
        self.assertIn("run_started", kinds)
        self.assertIn("action_issued", kinds)
        self.assertIn("evaluate", kinds)
        evaluate = next(row for row in rows if row["kind"] == "evaluate")
        self.assertEqual(evaluate["candidate"], "seed")
        self.assertEqual(evaluate["sample_id"], "s1")
        self.assertEqual(evaluate["score"], 0.25)
        self.assertEqual(evaluate["tokens"], 30)
        self.assertEqual(evaluate["arm"], "gepa")
        run = json.loads((self.bundle / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(run["updated_at"].endswith("+00:00"))
        self.assertEqual(run["last_heartbeat_at"], run["updated_at"])
        self._run("experiment", "arms", "pause", "--state", str(self.state))
        self._run("experiment", "arms", "stop", "--state", str(self.state))
        rows = [json.loads(line) for line in
                decisions.read_text(encoding="utf-8").splitlines()]
        controls = [row for row in rows if row["kind"] == "control"]
        self.assertEqual([row["control"] for row in controls], ["pause", "stop"])
        run = json.loads((self.bundle / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["stop_reason"], "user_stop")

    def test_heartbeat_refreshes_run_without_changing_state(self):
        self._init()
        self._run("experiment", "arms", "next", "--state", str(self.state))
        run_path = self.bundle / "run.json"
        run = json.loads(run_path.read_text(encoding="utf-8"))
        run["updated_at"] = "2020-01-01T00:00:00+00:00"
        run["last_heartbeat_at"] = "2020-01-01T00:00:00+00:00"
        run_path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        before = self.state.read_text(encoding="utf-8")
        heartbeat = self._run("experiment", "arms", "heartbeat", "--state", str(self.state))
        self.assertEqual(heartbeat.returncode, 0, heartbeat.stderr)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)
        refreshed = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertNotEqual(refreshed["last_heartbeat_at"], "2020-01-01T00:00:00+00:00")
        self.assertTrue(refreshed["last_heartbeat_at"].endswith("+00:00"))

    def test_workbench_can_pause_resume_and_approve_registered_run(self):
        import rsi_prep

        self._init("--automation-mode", "assisted", "--approve-kind", "evaluate")
        waiting = json.loads(self._run("experiment", "arms", "next",
                                  "--state", str(self.state)).stdout)
        row = rsi_prep.action_runs(self.root, self.base)["runs"][0]
        self.assertTrue(row["waitingApproval"])
        self.assertEqual(row["actionKey"], waiting["action_key"])
        paused = rsi_prep.action_run_control(self.root, self.base,
            {"prepId": "prep-run-1", "command": "pause"})
        self.assertTrue(paused["ok"], paused)
        self.assertTrue(paused["run"]["paused"])
        self.assertFalse(rsi_prep.action_run_control(self.root, self.base,
            {"prepId": "prep-run-1", "command": "approve",
             "actionKey": waiting["action_key"]})["ok"])
        self.assertTrue(rsi_prep.action_run_control(self.root, self.base,
            {"prepId": "prep-run-1", "command": "resume"})["ok"])
        approved = rsi_prep.action_run_control(self.root, self.base,
            {"prepId": "prep-run-1", "command": "approve",
             "actionKey": waiting["action_key"]})
        self.assertTrue(approved["ok"], approved)
        self.assertFalse(approved["run"]["waitingApproval"])

    def test_workbench_starts_session_once_with_approval_policy(self):
        import rsi_prep

        (self.bundle / "policy.yaml").write_text("{}\n", encoding="utf-8")
        started = rsi_prep.action_run_start(self.root, self.base, {
            "prepId": "prep-run-1", "mode": "assisted",
            "approvals": ["reflect", "merge"]})
        self.assertTrue(started["ok"], started)
        self.assertEqual(started["run"]["automationMode"], "assisted")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["automation"]["approvals"], ["reflect", "merge"])
        self.assertFalse(rsi_prep.action_run_start(self.root, self.base, {
            "prepId": "prep-run-1", "mode": "manual"})["ok"])
        self.assertFalse(rsi_prep.action_run_start(self.root, self.base, {
            "prepId": "prep-run-1", "mode": "automatic"})["ok"])

    def test_result_records_prep_and_finishes_run_json(self):
        self._init("--actor", "alice", "--purpose", "跑一轮 gepa")
        self._drive_state(self.state)
        read = self._run("experiment", "arms", "result", "--state", str(self.state),
                         "--root", str(self.root))
        self.assertEqual(read.returncode, 0, read.stderr)
        events = self._run_events()
        self.assertEqual(len(events), 1)
        recorded = events[0]["data"]["prep"]
        run = json.loads((self.bundle / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(recorded["id"], "prep-run-1")
        self.assertEqual(Path(recorded["bundle"]), self.bundle.resolve())
        self.assertEqual(Path(recorded["manifest"]), (self.bundle / "manifest.json").resolve())
        self.assertEqual(Path(recorded["spec"]), (self.bundle / "experiment.yaml").resolve())
        self.assertEqual(recorded["started_at"], run["started_at"])
        self.assertEqual(run["event_id"], events[0]["event_id"])
        self.assertEqual(run["stop_reason"], "complete")
        self.assertTrue(run["finished_at"].endswith("+00:00"))
        # 回填只盖三项，其余字段保留。
        self.assertEqual(run["prep_id"], "prep-run-1")
        self.assertEqual(run["actor"], "alice")

        again = self._run("experiment", "arms", "result", "--state", str(self.state),
                          "--root", str(self.root))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(self._run_events()), 1)

    def test_handwritten_spec_writes_neither_run_file_nor_prep(self):
        spec = self.root / "spec.yaml"
        spec.write_text(_spec_text("plain-1"), encoding="utf-8")
        state = self.root / "state.json"
        init = self._run("experiment", "arms", "init", "--spec", str(spec),
                         "--state", str(state), "--root", str(self.root))
        self.assertEqual(init.returncode, 0, init.stderr)
        self.assertFalse((self.root / "run.json").exists())
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["prep"], {})
        self._drive_state(state)
        read = self._run("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root))
        self.assertEqual(read.returncode, 0, read.stderr)
        events = self._run_events()
        self.assertEqual(len(events), 1)
        self.assertNotIn("prep", events[0]["data"])


def _write_search_candidate(base, new_text, candidate_id="C-SRC-1", run_id=SOURCE_RUN):
    store = open_store(base)
    store.record_search({
        "target": "skill",
        "component": "diagnose.verification_checklist",
        "candidates": [{
            "arm": "gepa", "run_id": run_id, "candidate_id": candidate_id,
            "parent": "seed", "scores": {"S-1000": 1.0}, "mean_score": 1.0,
            "text_digest": sha256_text(new_text),
        }],
    }, experiment_id="EX-SRC", run_id="EX-SRC/search")
    return store


def _judge(path, count=4):
    path.write_text(json.dumps({
        "baseline": {str(1000 + i): 0 for i in range(count)},
        "candidate": {str(1000 + i): 1 for i in range(count)},
        "meta": {"agent": "test", "calibration": {"passed": True}},
    }), encoding="utf-8")


def _runner(tasks):
    for arm in ("baseline", "candidate"):
        for sample in tasks["samples"]:
            sid = sample["short_id"]
            (Path(tasks["arms"][arm]["trace_dir"]) / f"{sid}.yaml").write_text(
                "session_id: {}\ntrace: []\n".format(sid), encoding="utf-8")
            (Path(tasks["arms"][arm]["out_dir"]) / f"{sid}.out.md").write_text(
                "ok", encoding="utf-8")


def _samples(root, count=4):
    paths = []
    for i in range(count):
        path = root / f"S-{1000 + i}.yaml"
        path.write_text(
            "id: S-{}\nsource: github/x/{}\ninput:\n  title: S-{}\n"
            "expected:\n  resolution: ok\n".format(1000 + i, i, i), encoding="utf-8")
        paths.append(str(path))
    return paths


class HandoffProvenanceTest(unittest.TestCase):
    """搜索候选 → 验证实验：来源三元组、候选摘要一致性与记录字段。"""

    def test_validation_record_carries_source_and_scoring(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            _repo(root)
            archive = ProposalArchive(Path(td) / "proposals.jsonl")
            proposal = ProposalEngine(archive).add(_draft())
            _write_search_candidate(Path(td), proposal.candidate["new_text"])
            samples = _samples(Path(td))
            judge = Path(td) / "judge.json"
            _judge(judge)
            result = run_proposal(
                root, proposal, samples, Path(td) / "pilot", _policy(), judge, archive,
                runner=_runner,
                provenance={
                    "source_experiment_id": "EX-SRC",
                    "source_run_id": SOURCE_RUN,
                    "source_candidate_id": "C-SRC-1",
                    "source_revision": "abc1234",
                    "actor": "alice",
                    "purpose": "validate candidate",
                },
            )
            experiment = result["experiment"]
            event = result["event"]
            self.assertEqual(event["data"]["phase"], "validation")
            self.assertTrue(event["data"]["run_id"].startswith("EX-P-"))
            self.assertEqual(experiment["source_experiment_id"], "EX-SRC")
            self.assertEqual(experiment["source_run_id"], SOURCE_RUN)
            self.assertEqual(experiment["source_candidate_id"], "C-SRC-1")
            self.assertEqual(experiment["source_revision"], "abc1234")
            self.assertEqual(experiment["actor"], "alice")
            self.assertEqual(experiment["purpose"], "validate candidate")
            self.assertEqual(experiment["scoring"]["direction"], "higher_is_better")
            self.assertFalse(experiment["diff_public"])
            self.assertEqual(experiment["diff_sha256"],
                             event["data"]["proposal_ref"]["patch_sha256"])
            self.assertEqual(experiment["missing"], ["model"])

    def test_flow_rejects_source_candidate_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            _repo(root)
            draft = _draft()
            draft_path = Path(td) / "draft.json"
            draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            _write_search_candidate(root / ".s2-replay" / "evolve",
                                    "a different candidate text\n")
            sample = _samples(Path(td), 1)[0]
            result = run_cli(
                "experiment", "flow", "--root", str(root),
                "--proposal", str(draft_path), "--samples", sample,
                "--output", str(Path(td) / "pilot"), "--dry-run",
                "--source-experiment-id", "EX-SRC", "--source-run-id", SOURCE_RUN,
                "--source-candidate-id", "C-SRC-1",
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("does not match", result.stderr)

    def test_flow_accepts_matching_source_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            _repo(root)
            draft = _draft()
            draft_path = Path(td) / "draft.json"
            draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            _write_search_candidate(root / ".s2-replay" / "evolve",
                                    draft["candidate"]["new_text"])
            sample = _samples(Path(td), 1)[0]
            result = run_cli(
                "experiment", "flow", "--root", str(root),
                "--proposal", str(draft_path), "--samples", sample,
                "--output", str(Path(td) / "pilot"), "--dry-run",
                "--source-experiment-id", "EX-SRC", "--source-run-id", SOURCE_RUN,
                "--source-candidate-id", "C-SRC-1",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["dry_run"])

    def test_flow_finds_candidate_across_multiple_search_records(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            _repo(root)
            draft = _draft()
            draft_path = Path(td) / "draft.json"
            draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            base = root / ".s2-replay" / "evolve"
            # 匹配的候选写在第一条，干扰记录写在最后：只取最后一条的实现会找不到。
            _write_search_candidate(base, draft["candidate"]["new_text"])
            open_store(base).record_search({
                "candidates": [{"arm": "gepa", "run_id": "EX-SRC/old",
                                "candidate_id": "c1",
                                "text_digest": sha256_text("old text")}],
            }, experiment_id="EX-SRC", run_id="EX-SRC/search-old")
            sample = _samples(Path(td), 1)[0]
            result = run_cli(
                "experiment", "flow", "--root", str(root),
                "--proposal", str(draft_path), "--samples", sample,
                "--output", str(Path(td) / "pilot"), "--dry-run",
                "--source-experiment-id", "EX-SRC", "--source-run-id", SOURCE_RUN,
                "--source-candidate-id", "C-SRC-1",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["dry_run"])

    def test_flow_requires_complete_source_triple(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            _repo(root)
            draft_path = Path(td) / "draft.json"
            draft_path.write_text(json.dumps(_draft(), ensure_ascii=False), encoding="utf-8")
            sample = _samples(Path(td), 1)[0]
            result = run_cli(
                "experiment", "flow", "--root", str(root),
                "--proposal", str(draft_path), "--samples", sample,
                "--output", str(Path(td) / "pilot"), "--dry-run",
                "--source-experiment-id", "EX-SRC",
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("must be given together", result.stderr)


if __name__ == "__main__":
    unittest.main()
