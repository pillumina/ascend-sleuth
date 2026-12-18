"""Formal proposals use real Git patches and the existing pilot runner."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from evolve.candidate import git, commit_rev, capture_git_patch, inspect_git_patch, create_workspace, rollback_workspace
from evolve.proposal_engine import (materialize_proposal, proposal_candidate, ProposalArchive,
                                    proposal_from_record, delivery_status)
from evolve.flow import run_proposal, FlowError
from evolve.policy import load_policy
from evolve.store import RSIStore
import rsi_prep as prep
import rsi_observatory as view
import yaml


class GitProposalTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="proposal-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        git(self.root, "config", "core.autocrlf", "false")
        self.write(self.root, ".gitignore", "__pycache__/\n.s2-replay/\ntraces/\n")
        self.write(self.root, "scripts/src_fetch.py", "# cache\ndef fetch():\n    return 1\n")
        self.write(self.root, "source-catalog.d/old.yaml", "id: old\n")
        self.write(self.root, "source-catalog.d/remove.yaml", "id: remove\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")
        self.base_rev = commit_rev(self.root, "HEAD")
        self.base = self.root / ".s2-replay/evolve"
        self.archive = ProposalArchive(self.base / "proposals.jsonl")

    def write(self, root, file, text):
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def task(self, parent=None):
        payload = {"name": "Cache result", "requirement": "Return 2 instead of 1",
                   "target": "tooling", "component": "tooling.source_fetch"}
        if parent:
            payload["proposalId"] = parent
        result = prep.action_proposal_task(self.root, self.base, payload)
        self.assertTrue(result["ok"], result)
        self.assertIn("隔离工作区", result["instruction"])
        return result

    def finish(self, task, multi=False, value=2):
        work = Path(task["task"]["workspace"])
        self.write(work, "scripts/src_fetch.py", f"# cache\ndef fetch():\n    return {value}\n")
        if multi:
            self.write(work, "tests/test_src_fetch.py",
                       "import unittest\nfrom scripts.src_fetch import fetch\nclass TestFetch(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(fetch(), 2)\n")
            (work / "source-catalog.d/old.yaml").rename(work / "source-catalog.d/renamed.yaml")
            (work / "source-catalog.d/remove.yaml").unlink()
        self.write(Path(task["outputPath"]).parent, "proposal.json", json.dumps({
            "summary": "Cache result returns the expected value", "expected": "result = 2",
            "risk": "Callers may depend on the old result", "rollback": "Restore base commit",
            "evidence": ["manual reproduction"]}))
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertTrue(imported["ok"], imported)
        return RSIStore(self.base).get_proposal(imported["proposalId"]), work

    def test_manual_task_multifile_roundtrip_export_and_restart(self):
        task = self.task()
        # A JSON response without an actual edit never registers.
        self.write(Path(task["outputPath"]).parent, "proposal.json", json.dumps({
            "summary": "description only", "expected": "faster", "risk": "low", "rollback": "restore"}))
        failed = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertFalse(failed["ok"])
        self.assertEqual(RSIStore(self.base).read(), [])
        record, work = self.finish(task, multi=True)
        proposal = proposal_from_record(record)
        candidate = proposal_candidate(proposal)
        info = inspect_git_patch(self.root, candidate)
        self.assertIn("tests/test_src_fetch.py", info["files"])
        self.assertIn("source-catalog.d/old.yaml", info["files"])
        self.assertIn("source-catalog.d/renamed.yaml", info["files"])
        replay = Path(self.temp.name) / "replay"
        create_workspace(self.root, candidate, replay)
        self.addCleanup(rollback_workspace, self.root, replay)
        self.assertEqual(git(replay, "write-tree").decode().strip(), info["tree"])
        for file in ("scripts/src_fetch.py", "tests/test_src_fetch.py", "source-catalog.d/renamed.yaml"):
            self.assertEqual((replay / file).read_bytes(), (work / file).read_bytes())
        proc = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                              cwd=replay, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = prep.action_proposal_export(self.root, self.base, {"proposalId": proposal.id})
        self.assertTrue(result["ok"], result)
        self.assertEqual(Path(result["patch"]).read_bytes(), candidate["git_patch"].encode())
        reopened = RSIStore(self.base)
        details = view.build_proposal_detail(reopened.read(), reopened, proposal.id, {})
        self.assertEqual(details["versions"][-1]["diff"], candidate["git_patch"])
        self.assertIn("tests/test_src_fetch.py", details["versions"][-1]["files"])
        self.assertIn("尚未实验验证", Path(result["body"]).read_text(encoding="utf-8"))

    def test_reject_invalid_patch_and_outside_paths(self):
        task = self.task()
        record, work = self.finish(task)
        candidate = proposal_candidate(proposal_from_record(record))
        broken = candidate["git_patch"].replace("return 1", "return 999")
        with self.assertRaises(ValueError):
            inspect_git_patch(self.root, dict(candidate, git_patch=broken,
                              patch_sha256=hashlib.sha256(broken.encode()).hexdigest()))
        self.write(work, "scripts/evolve/unsafe.py", "x = 1\n")
        patch = capture_git_patch(work, self.base_rev)
        with self.assertRaisesRegex(ValueError, "not allowed"):
            inspect_git_patch(self.root, dict(candidate, git_patch=patch,
                              patch_sha256=hashlib.sha256(patch.encode()).hexdigest()))
        with self.assertRaisesRegex(ValueError, "hash"):
            inspect_git_patch(self.root, dict(candidate, git_patch=broken))

    def test_cross_category_scope_preserves_joint_patch(self):
        self.write(self.root, "skills/diagnose/SKILL.md", "route hint\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "add skill")
        base_rev = commit_rev(self.root, "HEAD")
        task = prep.action_proposal_task(self.root, self.base, {
            "name": "Joint change", "requirement": "Change route and fetch together",
            "target": "skill", "component": "diagnose.routing_hints",
            "scopeRegions": ["diagnose.routing_hints", "tooling.source_fetch"],
        })
        self.assertTrue(task["ok"], task)
        self.assertEqual(
            task["task"]["scope_regions"],
            ["diagnose.routing_hints", "tooling.source_fetch"])
        work = Path(task["task"]["workspace"])
        self.write(work, "skills/diagnose/SKILL.md", "route hint v2\n")
        self.write(work, "scripts/src_fetch.py", "# cache\ndef fetch():\n    return 4\n")
        self.write(Path(task["outputPath"]).parent, "proposal.json", json.dumps({
            "summary": "Joint route and fetch change", "expected": "route and fetch updated",
            "risk": "Callers may observe the new value", "rollback": "Restore base commit",
            "evidence": ["joint candidate"],
        }))
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertTrue(imported["ok"], imported)
        record = RSIStore(self.base).get_proposal(imported["proposalId"])
        self.assertEqual(set(record["scope"]),
                         {"diagnose.routing_hints", "tooling.source_fetch"})
        proposal = proposal_from_record(record)
        candidate = proposal_candidate(proposal)
        self.assertEqual(set(candidate["scope"]),
                         {"diagnose.routing_hints", "tooling.source_fetch"})
        info = inspect_git_patch(self.root, candidate)
        self.assertEqual(set(info["files"]),
                         {"skills/diagnose/SKILL.md", "scripts/src_fetch.py"})
        self.assertIn("skills/diagnose/SKILL.md", info["diff"])
        self.assertIn("scripts/src_fetch.py", info["diff"])
        self.assertEqual(info["base_rev"], base_rev)
        sample = self.write(self.root, ".s2-replay/evolve/samples/S-2000.yaml", yaml.safe_dump({
            "id": "S-2000", "status": "active", "object_type": "diagnosis",
            "origin": "field", "purpose": "evaluation", "source": "local/test",
            "input": {"title": "joint validation"},
            "expected": {"resolution": "route and fetch updated"},
            "expected_kind": "resolution", "non_diagnostic": False,
        }, sort_keys=False))
        package = prep.action_validation_package(self.root, self.base, {
            "proposalId": imported["proposalId"], "samples": ["S-2000"],
        })
        self.assertTrue(package["ok"], package)
        validation_bundle = self.root / package["dir"]
        frozen = json.loads((validation_bundle / "proposal.json").read_text(encoding="utf-8"))
        self.assertEqual(frozen["artifact"]["sha256"], record["artifact"]["sha256"])
        self.assertEqual(set(frozen["scope"]),
                         {"diagnose.routing_hints", "tooling.source_fetch"})

    def test_two_real_executions_children_and_delivery_version(self):
        record, work = self.finish(self.task())
        proposal = proposal_from_record(record)
        sample = self.write(self.root, "sample.yaml", yaml.safe_dump({
            "id": "S-1000", "source": "manual", "input": {"title": "fetch result"},
            "expected": {"resolution": "2"}}))
        judge = self.root / "judge.json"
        judge.write_text(json.dumps({"baseline": {"1000": 0}, "candidate": {"1000": 1},
            "meta": {"agent": "actual-python-execution", "calibration": {"passed": True}}}), encoding="utf-8")
        roots = []
        def runner(tasks):
            for arm, config in tasks["arms"].items():
                arm_root = Path(config["root"])
                roots.append(arm_root)
                proc = subprocess.run([sys.executable, "-c", "from scripts.src_fetch import fetch; print(fetch())"],
                                      cwd=arm_root, capture_output=True, text=True, encoding="utf-8", check=True)
                actual = proc.stdout.strip()
                self.assertEqual(actual, "1" if arm == "baseline" else "2")
                self.write(Path(config["trace_dir"]), "1000.yaml", yaml.safe_dump({
                    "session_id": "1000", "model": "actual-python", "trace": [], "result": actual}))
                self.write(Path(config["out_dir"]), "1000.out.md", actual)
        policy = load_policy(None)
        for n in range(2):
            result = run_proposal(self.root, proposal, [str(sample)], Path(self.temp.name) / f"run{n}",
                                  policy, judge, self.archive, runner=runner, exploratory=True)
            self.assertEqual(result["experiment"]["proposal_ref"]["patch_sha256"], record["artifact"]["sha256"])
        for path in set(roots):
            self.addCleanup(rollback_workspace, self.root, path)
        store = RSIStore(self.base)
        self.assertEqual(len(store.read("experiment")), 2)
        self.assertEqual(len(store.read("proposal")), 1)
        self.assertEqual(store.get_proposal(proposal.id), record)
        detail = view.build_proposal_detail(store.read(), store, proposal.id, {})
        self.assertEqual(len(detail["records"]), 2)
        child, _ = self.finish(self.task(proposal.id), value=3)
        self.assertNotEqual(child["id"], proposal.id)
        self.assertEqual(child["parent"], proposal.id)
        self.assertEqual(view.build_proposal_detail(store.read(), store, child["id"], {})["records"], [])
        git(work, "add", ".")
        git(work, "commit", "-qm", "candidate")
        self.assertTrue(delivery_status(self.root, proposal, commit_rev(work, "HEAD"))["match"])
        self.write(work, "scripts/src_fetch.py", "# cache\ndef fetch():\n    return 7\n")
        git(work, "commit", "-am", "changed", "-q")
        self.assertFalse(delivery_status(self.root, proposal, commit_rev(work, "HEAD"))["match"])

    @unittest.skipUnless(sys.platform != "win32" or shutil.which("pwsh"),
                         "Windows 上需要 PowerShell 7（pwsh）；Windows PowerShell 5.1 的引号传参会拆碎 runner JSON")
    def test_generated_workbench_commands_execute_twice(self):
        output = Path(self.temp.name) / "cache-demo"
        proc = subprocess.run([sys.executable, str(ROOT / "examples/rsi-proposal-demo.py"),
                               "--output", str(output)], capture_output=True,
                              text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-4000:])
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["experiments"], 2)
        events = RSIStore(Path(result["base"])).read("experiment")
        self.assertNotEqual(events[0]["data"]["run_id"], events[1]["data"]["run_id"])
        for row in events:
            validation = row["data"]["experiment"]["validation"]
            self.assertEqual(validation["input"]["repetitions"], 2)
            self.assertTrue(validation["input"]["model"])
            self.assertEqual(len(validation["sample_digests"]), 4)
        self.assertEqual(Path(result["delivery"]["patch"]).read_bytes(),
            RSIStore(Path(result["base"])).get_proposal(result["proposalId"])["artifact"]["diff"].encode())
        package = Path(result["base"]) / "workspace/validation/cache-check"
        config_path = package / "validation.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        # Changing acceptance policy after task creation must fail before execution.
        (Path(result["repo"]) / "demo-policy.yaml").write_text("samples:\n  field_eval: 8\n", encoding="utf-8")
        rejected = subprocess.run([sys.executable, str(ROOT / "scripts/evolve.py"),
            "experiment", "flow", "--root", result["repo"], "--proposal", str(package / "proposal.json"),
            "--samples", *config["sample_sha256"], "--validation-config", str(config_path),
            "--policy", config["policy"], "--output", str(package / "changed-policy"), "--dry-run"],
            capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("policy changed", rejected.stderr)
        self.assertFalse((package / "changed-policy").exists())

    def test_registration_rejects_forged_or_symbolic_records_before_persisting(self):
        from evolve.proposal_engine import Proposal
        from evolve.candidate import CandidateError
        record, _ = self.finish(self.task())
        forged = json.loads(json.dumps(record))
        forged["artifact"]["base_rev"] = "HEAD"
        version = hashlib.sha256(("HEAD\0" + forged["artifact"]["sha256"]).encode()).hexdigest()[:12]
        forged["id"] = "P-symbolic-" + version
        with self.assertRaises(ValueError):
            self.archive.append(proposal_from_record(forged), root=self.root)
        self.assertEqual(len(RSIStore(self.base).read("proposal")), 1)

    def test_attribution_task_reads_bound_evidence(self):
        # Use the real attribution service result, not a mocked binding.
        trace_dir = self.root / "traces"
        trace_dir.mkdir()
        self.write(trace_dir, "sample.yaml", yaml.safe_dump({"session_id": "sample", "trace": [
            {"step": 1, "action": "attribution", "component": "source_fetch", "kind": "execution_error",
             "hard": True, "evidence": "cache must be used before fetching"}]}))
        from evolve import workbench_attribution as attribution
        from evolve.trace_source import LocalTraceSource
        source = LocalTraceSource(self.root, prefer_main=False)
        catalog = attribution.catalog(self.root, source)
        selected = [{"id": t["id"], "sha256": t["sha256"]} for t in catalog["traces"]]
        result = attribution.analyze(self.root, self.base, selected, source)["result"]
        task = prep.action_proposal_task(self.root, self.base, {
            "name": "Evidence based cache", "requirement": "Use cache", "target": "tooling",
            "component": "tooling.source_fetch", "attribution": {"id": result["id"], "snapshotId": result["snapshotId"], "sourceId": result["sourceId"]}})
        self.assertTrue(task["ok"], task)
        record, work = self.finish(task)
        self.assertEqual(record["source"]["kind"], "attribution")
        self.assertIn("sample", task["instruction"])


if __name__ == "__main__":
    unittest.main()
