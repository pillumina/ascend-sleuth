"""P6：完整 /diagnose 接入桥、trace_begin --traces-dir、逐题 partial 与 pr-lookup 沙箱。"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import pack, runner  # noqa: E402

INFERENCE_PACK = ROOT / "eval" / "bench" / "inference-v1"
PR_LOOKUP_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
BRIDGE = ROOT / "eval" / "bench" / "examples" / "adapter_bridge.sh"
TRACE_BEGIN = ROOT / "scripts" / "trace_begin.py"
INFERENCE_RUNNER = INFERENCE_PACK / "scripts" / "run_inference_eval.py"
PR_LOOKUP_RUNNER = PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"

pr_runner = pack.load(PR_LOOKUP_RUNNER)

from eval_bench import asof  # noqa: E402

BASH = shutil.which("bash")
HAS_BASH = os.name != "nt" and BASH is not None


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        if key.startswith(("EVAL_", "SLEUTH_", "DSH_")):
            env.pop(key, None)
    env.update(extra or {})
    return env


def _run(argv: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env if env is not None else _clean_env(),
        check=False,
    )


def _write_stub(path: Path) -> None:
    path.write_text(
        r"""import json
import os
import pathlib
import shlex
import subprocess
import sys
import uuid

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
marker = "\u8f93\u5165:\n"
idx = prompt.find(marker)
if idx >= 0:
    payload, _ = json.JSONDecoder().raw_decode(prompt[idx + len(marker):])
else:
    payload = {}
prompt_path = pathlib.Path(payload["prompt_file"])
text = prompt_path.read_text(encoding="utf-8")
capture = os.environ.get("STUB_CAPTURE") or ""
if capture:
    pathlib.Path(capture).write_text(text, encoding="utf-8")
cmds = [line for line in text.splitlines() if line.startswith("python3 ")]
if cmds:
    argv = shlex.split(cmds[-1])
    if argv and argv[0] == "python3":
        argv[0] = sys.executable
    subprocess.run(argv, check=True)
sid = "session-" + str(uuid.uuid4())
sessions = pathlib.Path(os.environ["DSH_HOME"]) / "sessions" / "ws" / sid
sessions.mkdir(parents=True, exist_ok=True)
out = os.environ.get("SLEUTH_OUT")
if out:
    pathlib.Path(out).write_text("stub report\n", encoding="utf-8")
print("stub report")
""",
        encoding="utf-8",
    )


def _write_partial_agent(path: Path) -> None:
    path.write_text(
        r"""import json
import os
import pathlib
import sys

sys.stdin.read()
mode = os.environ.get("FAKE_PARTIAL_MODE", "normal")
trace = pathlib.Path(os.environ["EVAL_TRACE"])
trace.parent.mkdir(parents=True, exist_ok=True)
capture = os.environ.get("FAKE_CAPTURE_DIR") or ""
if capture:
    envs = {
        "EVAL_SLEUTH_DIR": os.environ.get("EVAL_SLEUTH_DIR", ""),
        "EVAL_MODEL_ID": os.environ.get("EVAL_MODEL_ID", ""),
    }
    pathlib.Path(capture, "env.json").write_text(json.dumps(envs), encoding="utf-8")
if mode == "normal":
    partial = {
        "harness_session": "session-11111111-1111-1111-1111-111111111111",
        "model_id": os.environ.get("EVAL_MODEL_ID", ""),
    }
    (trace.parent / "run_meta_partial.json").write_text(json.dumps(partial), encoding="utf-8")
elif mode == "bridge_failed_partial":
    (trace.parent / "run_meta_partial.json").write_text(
        json.dumps({"bridge_failed": True, "reason": "missing EVAL_MODEL_ID"}), encoding="utf-8"
    )
    raise SystemExit(0)
elif mode == "exit125":
    raise SystemExit(125)
if os.environ.get("FAKE_BACKEND") == "pr-lookup":
    cid = os.environ.get("EVAL_CASE_ID", "dev_t4_01")
    print(json.dumps({
        "case_id": cid,
        "predicted_status": "CLEAN_SAFE",
        "predicted_fixes": [],
        "predicted_tag_verdicts": {},
        "predicted_arm_verdicts": {},
    }))
else:
    print("answer text from fake agent")
""",
        encoding="utf-8",
    )


class TraceBeginTracesDirTest(unittest.TestCase):
    def test_traces_dir_override_and_default_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            custom = tmp / "custom-traces"
            proc = _run([
                sys.executable, str(TRACE_BEGIN), "--slug", "2026-12-31-custom",
                "--repo", str(repo), "--no-sync", "--traces-dir", str(custom),
            ])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue((custom / "2026-12-31-custom.yaml").is_file())
            self.assertFalse((repo / "traces" / "2026-12-31-custom.yaml").exists())
            self.assertTrue((custom / "evidence" / "2026-12-31-custom").is_dir())

            proc2 = _run([
                sys.executable, str(TRACE_BEGIN), "--slug", "2026-12-31-default",
                "--repo", str(repo), "--no-sync",
            ])
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            self.assertTrue((repo / "traces" / "2026-12-31-default.yaml").is_file())
            help_proc = _run([sys.executable, str(TRACE_BEGIN), "--help"])
            self.assertIn("--traces-dir", help_proc.stdout)
            self.assertIn("--harness-session", help_proc.stdout)


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
class AdapterBridgeTest(unittest.TestCase):
    def test_missing_env_exits_125_with_bridge_failed_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            trace = tmp / "traces" / "case.yaml"
            env = _clean_env({"EVAL_TRACE": str(trace)})
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertEqual(proc.stdout, "")
            partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial["bridge_failed"])
            self.assertIn("EVAL_SLEUTH_DIR", partial["reason"])

            sleuth_dir = tmp / "sleuth"
            sleuth_dir.mkdir()
            env2 = _clean_env({"EVAL_TRACE": str(trace), "EVAL_SLEUTH_DIR": str(sleuth_dir)})
            proc2 = _run([BASH, str(BRIDGE), "command"], env=env2)
            self.assertEqual(proc2.returncode, 125, msg=proc2.stderr)
            self.assertEqual(proc2.stdout, "")
            partial2 = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial2["bridge_failed"])
            self.assertIn("EVAL_MODEL_ID", partial2["reason"])

    def test_prompt_command_and_partial_success(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "stub.py"
            _write_stub(stub)
            capture = tmp / "prompt_capture.md"
            sleuth_dir = tmp / "sleuth"
            sleuth_dir.mkdir()
            dsh_home = tmp / "dsh"
            trace = tmp / "traces" / "dev_t1_01.yaml"
            case_id = "case-" + uuid.uuid4().hex[:8]
            env = _clean_env({
                "EVAL_TRACE": str(trace),
                "EVAL_SLEUTH_DIR": str(sleuth_dir),
                "EVAL_MODEL_ID": "model-bridge",
                "EVAL_CASE_ID": case_id,
                "DSH_HOME": str(dsh_home),
                "STUB_CAPTURE": str(capture),
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("stub report", proc.stdout)
            text = capture.read_text(encoding="utf-8")
            self.assertIn("本环境没有 scripts/，只用下面这一条命令建单，不要手写 trace header", text)
            self.assertIn(str(Path(BRIDGE).resolve().parent.parent.parent.parent), text)
            self.assertIn("--no-sync", text)
            self.assertIn(f'--traces-dir "{os.path.abspath(tmp / "traces")}"', text)
            self.assertIn('--model "model-bridge"', text)
            self.assertIn(f'--repo "{os.path.abspath(sleuth_dir)}"', text)
            self.assertNotIn("--harness-session", text)
            self.assertTrue(trace.is_file())
            partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertEqual(partial["model_id"], "model-bridge")
            self.assertTrue(partial["harness_session"].startswith("session-"))
            slug_lines = [line for line in text.splitlines() if "--slug " in line]
            slug = slug_lines[-1].split('--slug "', 1)[1].split('"', 1)[0]
            slug_path = tmp / "traces" / f"{slug}.yaml"
            self.assertTrue(slug_path.is_file())
            self.assertFalse((ROOT / "traces" / f"{slug}.yaml").exists())


class PrLookupAdapterTest(unittest.TestCase):
    def test_adapt_manifest_cases_shape_and_strip_set(self) -> None:
        manifest = json.loads((PR_LOOKUP_PACK / "manifest.json").read_text(encoding="utf-8"))
        adapted = pr_runner.adapt_manifest_cases(list(manifest["cases"]))
        by_id = {entry["id"]: entry for entry in adapted}
        first = by_id["dev_t1_01"]
        self.assertEqual(first["issue_number"], 18509)
        self.assertEqual(first["fixing_pr_refs"], ["vllm-project/vllm-ascend#15591"])
        self.assertEqual(first["upstream_kb_overlap"], [])
        self.assertEqual(by_id["dev_t2_01"]["fixing_pr_refs"], ["vllm-project/vllm-ascend#24239"])
        self.assertEqual(by_id["dev_t2_01"]["upstream_kb_overlap"], [])
        issues, prs, paths = asof.overlap_strip_set(adapted, "dev_t1_01")
        self.assertIn(15238, issues)
        self.assertIn(15591, prs)
        self.assertIn(12097, prs)
        self.assertEqual(paths, ())


class PartialReadbackTest(unittest.TestCase):
    def _run_inference(self, tmp: Path, mode: str, agent_cmd: str, out_name: str) -> Path:
        out_dir = tmp / out_name
        env = _clean_env({
            "FAKE_PARTIAL_MODE": mode,
            "FAKE_CAPTURE_DIR": str(tmp),
        })
        proc = _run([
            sys.executable, str(INFERENCE_RUNNER), "--ids", "vllm-ascend-8427",
            "--backend", "cmd", "--cmd", agent_cmd, "--model-id", "model-infer",
            "--concurrency", "1", "--out-dir", str(out_dir),
        ], env=env)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        return out_dir

    def _run_pr(self, tmp: Path, mode: str, agent_cmd: str, out_name: str) -> Path:
        out_dir = tmp / out_name
        env = _clean_env({
            "FAKE_PARTIAL_MODE": mode,
            "FAKE_BACKEND": "pr-lookup",
            "FAKE_CAPTURE_DIR": str(tmp),
        })
        proc = _run([
            sys.executable, str(PR_LOOKUP_RUNNER), "--ids", "dev_t4_01",
            "--backend", "cmd", "--cmd", agent_cmd, "--model-id", "model-pr",
            "--no-score", "--concurrency", "1", "--out-dir", str(out_dir),
        ], env=env)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        return out_dir

    def test_inference_and_pr_lookup_three_partial_cases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "agent.py"
            _write_partial_agent(agent)
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}"
            session_id = "session-11111111-1111-1111-1111-111111111111"
            for runner_label, runner_fn, model_name in (
                ("inference", self._run_inference, "model-infer"),
                ("pr-lookup", self._run_pr, "model-pr"),
            ):
                out = runner_fn(tmp, "normal", cmd, f"{runner_label}-normal")
                rec_name = "results.jsonl" if runner_label == "inference" else "raw_runs.jsonl"
                rec = json.loads((out / rec_name).read_text(encoding="utf-8").splitlines()[0])
                meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
                self.assertEqual(rec["harness_session"], session_id)
                self.assertEqual(rec["model_id"], model_name)
                self.assertEqual(rec["measurement"], "valid")
                self.assertEqual(rec["flags"], [])
                self.assertNotIn("harness_session", meta)
                self.assertEqual(meta["model_id"], model_name)
                self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))
                envs = json.loads((tmp / "env.json").read_text(encoding="utf-8"))
                self.assertEqual(envs["EVAL_MODEL_ID"], model_name)
                self.assertEqual(envs["EVAL_SLEUTH_DIR"], "")

                out_missing = runner_fn(tmp, "missing", cmd, f"{runner_label}-missing")
                rec_missing = json.loads((out_missing / rec_name).read_text(encoding="utf-8").splitlines()[0])
                self.assertIsNone(rec_missing["harness_session"])
                self.assertIsNone(rec_missing["model_id"])
                self.assertEqual(rec_missing["measurement"], "valid")
                self.assertEqual(rec_missing["flags"], [])

                for fail_mode in ("bridge_failed_partial", "exit125"):
                    out_failed = runner_fn(tmp, fail_mode, cmd, f"{runner_label}-{fail_mode}")
                    rec_failed = json.loads((out_failed / rec_name).read_text(encoding="utf-8").splitlines()[0])
                    self.assertEqual(rec_failed["measurement"], "measurement_failed")
                    self.assertEqual(rec_failed["flags"], [])
                    self.assertIsNone(rec_failed["harness_session"])
                    self.assertIsNone(rec_failed["model_id"])


class PrLookupSleuthSandboxTest(unittest.TestCase):
    def test_truncate_sleuth_stages_strips_and_exposes_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "sleuth-src"
            (src / "knowledge").mkdir(parents=True)
            (src / "skills" / "diagnose").mkdir(parents=True)
            (src / "skills" / "diagnose" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
            (src / "knowledge" / "current.yaml").write_text(
                "title: cites vllm-project/vllm-ascend#18509\n", encoding="utf-8"
            )
            (src / "knowledge" / "other.yaml").write_text(
                "title: cites vllm-project/vllm-ascend#15238\n", encoding="utf-8"
            )
            (src / "knowledge" / "pr.yaml").write_text("title: cites PR #15591\n", encoding="utf-8")
            (src / "knowledge" / "keep.yaml").write_text("title: unrelated\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(src), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(src), "add", "."], check=True)
            git_env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.com",
            }
            subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "init"], env=git_env, check=True)
            agent = tmp / "sandbox_agent.py"
            agent.write_text(
                r"""import json
import os
import pathlib
import sys

sys.stdin.read()
sleuth = pathlib.Path(os.environ["EVAL_SLEUTH_DIR"])
capture = os.environ["SANDBOX_CAPTURE"]
files = sorted(p.relative_to(sleuth).as_posix() for p in sleuth.rglob("*.yaml")) if sleuth.is_dir() else []
pathlib.Path(capture).write_text(
    json.dumps({"sleuth_dir": str(sleuth), "exists": sleuth.is_dir(), "files": files}), encoding="utf-8"
)
cid = os.environ.get("EVAL_CASE_ID", "dev_t4_01")
print(json.dumps({
    "case_id": cid,
    "predicted_status": "CLEAN_SAFE",
    "predicted_fixes": [],
    "predicted_tag_verdicts": {},
    "predicted_arm_verdicts": {},
}))
""",
                encoding="utf-8",
            )
            out = tmp / "out"
            capture = tmp / "capture.json"
            env = _clean_env({"SANDBOX_CAPTURE": str(capture)})
            proc = _run([
                sys.executable, str(PR_LOOKUP_RUNNER), "--ids", "dev_t1_01",
                "--backend", "cmd", "--cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}",
                "--model-id", "model-sb", "--no-score", "--truncate-sleuth",
                "--kb-mode", "current-stripped", "--sleuth-root", str(src),
                "--out-dir", str(out), "--concurrency", "1",
            ], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            captured = json.loads(capture.read_text(encoding="utf-8"))
            self.assertTrue(captured["exists"])
            self.assertEqual(captured["files"], ["knowledge/keep.yaml"])
            expected_sandbox = out / "sleuth" / "dev_t1_01"
            self.assertEqual(Path(captured["sleuth_dir"]), expected_sandbox)
            self.assertFalse(expected_sandbox.exists())
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            rec = json.loads((out / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(meta["sandbox"], "asof-sleuth:current-stripped")
            self.assertEqual(meta["arm"], "kb-only")
            self.assertNotEqual(meta["strip_set_sha256"], asof.strip_set_sha256())
            self.assertEqual(rec["measurement"], "valid")
            self.assertEqual(rec["flags"], [])
            self.assertIsNone(rec["harness_session"])


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
class EndToEndBridgeTest(unittest.TestCase):
    def test_inference_one_case_via_bridge_stub_and_bridge_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "stub.py"
            _write_stub(stub)
            capture = tmp / "prompt.md"
            env = _clean_env({
                "DSH_HOME": str(tmp / "dsh"),
                "STUB_CAPTURE": str(capture),
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            })
            cmd = f"{shlex.quote(BASH)} {shlex.quote(str(BRIDGE))} command"
            out = tmp / "out-success"
            proc = _run([
                sys.executable, str(INFERENCE_RUNNER), "--ids", "vllm-ascend-8427",
                "--backend", "cmd", "--cmd", cmd, "--model-id", "model-e2e",
                "--truncate-sleuth", "--kb-mode", "current-stripped",
                "--out-dir", str(out), "--concurrency", "1",
            ], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertTrue(rec["harness_session"])
            self.assertTrue(rec["harness_session"].startswith("session-"))
            self.assertEqual(rec["model_id"], "model-e2e")
            self.assertEqual(rec["measurement"], "valid")
            self.assertEqual(rec["flags"], [])
            self.assertNotIn("harness_session", meta)
            self.assertEqual(meta["model_id"], "model-e2e")
            self.assertEqual(meta["contestant_backend_model"], "model-e2e")
            self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))
            self.assertEqual(meta["sandbox"], "asof-sleuth:current-stripped")

            trace_path = Path(rec["trace_path"])
            work_dir = out / "cases" / "vllm-ascend-8427"
            self.assertEqual(trace_path.parent, work_dir)
            self.assertTrue(trace_path.is_file())
            trace_text = trace_path.read_text(encoding="utf-8")
            self.assertIn('kb_sync: "off"', trace_text)
            prompt_text = capture.read_text(encoding="utf-8")
            self.assertIn("本环境没有 scripts/，只用下面这一条命令建单，不要手写 trace header", prompt_text)
            self.assertIn("--no-sync", prompt_text)
            slug_lines = [line for line in prompt_text.splitlines() if "--slug " in line]
            slug = slug_lines[-1].split('--slug "', 1)[1].split('"', 1)[0]
            self.assertTrue((work_dir / f"{slug}.yaml").is_file())
            self.assertFalse((ROOT / "traces" / f"{slug}.yaml").exists())

            out_fail = tmp / "out-fail"
            env_fail = _clean_env({
                "DSH_HOME": str(tmp / "dsh2"),
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            })
            proc2 = _run([
                sys.executable, str(INFERENCE_RUNNER), "--ids", "vllm-ascend-8427",
                "--backend", "cmd", "--cmd", cmd, "--model-id", "model-e2e",
                "--out-dir", str(out_fail), "--concurrency", "1",
            ], env=env_fail)
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            rec_fail = json.loads((out_fail / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec_fail["measurement"], "measurement_failed")
            self.assertEqual(rec_fail["flags"], [])
            self.assertEqual(rec_fail["exit_code"], 125)
            self.assertIsNone(rec_fail["harness_session"])
            self.assertIsNone(rec_fail["model_id"])
            partial = json.loads(
                (out_fail / "cases" / "vllm-ascend-8427" / "run_meta_partial.json").read_text(encoding="utf-8")
            )
            self.assertTrue(partial["bridge_failed"])
            self.assertIn("EVAL_SLEUTH_DIR", partial["reason"])


if __name__ == "__main__":
    unittest.main()
