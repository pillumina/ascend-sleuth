"""P6：完整 /diagnose 接入桥、trace_begin --traces-dir、逐题 partial 与 pr-lookup 沙箱。

另覆盖：被测对象超时后桥回传 trace / 会话号并记 budget_exhausted；会话日志联网审计（文本规则只记遥测）；
kernel-isolated 下以反代请求日志为泄漏真值的端到端链路（反代拒转 → network_violation；只有允许路径 → valid）；
运行前内核断网金丝雀（拿不到 EPERM 退 125）；Seatbelt profile 的规则顺序、规范路径与反代目录禁读禁写；
隔离启动器在非 macOS 上退 125。反代自身的 403 / 派生清单 / 日志格式在 test_llm_proxy.py。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import pack, runner  # noqa: E402

INFERENCE_PACK = ROOT / "eval" / "bench" / "inference-v1"
PR_LOOKUP_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
BRIDGE = ROOT / "eval" / "bench" / "examples" / "adapter_bridge.sh"
ISOLATED = ROOT / "eval" / "bench" / "examples" / "dsh_isolated.sh"
TRACE_BEGIN = ROOT / "scripts" / "trace_begin.py"
INFERENCE_RUNNER = INFERENCE_PACK / "scripts" / "run_inference_eval.py"
PR_LOOKUP_RUNNER = PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"

pr_runner = pack.load(PR_LOOKUP_RUNNER)

from eval_bench import asof  # noqa: E402

BASH = shutil.which("bash")
HAS_BASH = os.name != "nt" and BASH is not None
IS_DARWIN = sys.platform == "darwin"
HAS_ZSTD = shutil.which("zstd") is not None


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


def _write_slug_session_stub(path: Path) -> None:
    """模拟 dsh 落会话目录：父目录名按 dsh 的 slug 规则独立算出（不调用 adapter_bridge.sh 的实现，
    两边不一致会被 e2e 用例抓到），并发的外来会话落在别的父目录下。FAKE_SESSION_MODE：own = 本题
    slug 子树建一个、外来父目录 ws 建一个；foreign-only = 只在 rfc915-origin-key / rfc915-ixn-freeze
    两个外来父目录各建一个，本题子树不建。建出的会话号以 JSON 写进 STUB_SESSION_CAPTURE 供断言。"""
    path.write_text(
        r"""import json
import os
import pathlib
import sys
import uuid

mode = os.environ.get("FAKE_SESSION_MODE", "own")
sessions = pathlib.Path(os.environ["DSH_HOME"]) / "sessions"
root = os.environ.get("SLEUTH_ROOT", "")
slug = "--" + os.path.realpath(root).lstrip("/").replace("/", "-") + "--" if root else ""
ids = {}
if mode == "own":
    ids["own"] = "session-" + str(uuid.uuid4())
    (sessions / slug / ids["own"]).mkdir(parents=True, exist_ok=True)
    ids["foreign"] = "session-" + str(uuid.uuid4())
    (sessions / "ws" / ids["foreign"]).mkdir(parents=True, exist_ok=True)
else:
    for parent in ("rfc915-origin-key", "rfc915-ixn-freeze"):
        ids[parent] = "session-" + str(uuid.uuid4())
        (sessions / parent / ids[parent]).mkdir(parents=True, exist_ok=True)
capture = os.environ.get("STUB_SESSION_CAPTURE")
if capture:
    pathlib.Path(capture).write_text(json.dumps(ids), encoding="utf-8")
out = os.environ.get("SLEUTH_OUT")
if out:
    pathlib.Path(out).write_text("slug stub report\n", encoding="utf-8")
print("slug stub report")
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

    def test_own_subtree_session_wins_over_concurrent_foreign_session(self) -> None:
        """运行期间别的会话父目录也新建了 session-<uuid>：会话号取本题 slug 子树里那个。

        全量差集有两个候选，旧逻辑在这里退 125；子树优先后本题会话仍能被识别。
        """
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "slug_stub.py"
            _write_slug_session_stub(stub)
            capture = tmp / "session_ids.json"
            sleuth_dir = tmp / "sleuth"
            sleuth_dir.mkdir()
            env = _clean_env({
                "EVAL_TRACE": str(tmp / "traces" / "case.yaml"),
                "EVAL_SLEUTH_DIR": str(sleuth_dir),
                "EVAL_MODEL_ID": "model-subtree",
                "DSH_HOME": str(tmp / "dsh"),
                "STUB_SESSION_CAPTURE": str(capture),
                "FAKE_SESSION_MODE": "own",
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("slug stub report", proc.stdout)
            ids = json.loads(capture.read_text(encoding="utf-8"))
            self.assertNotEqual(ids["own"], ids["foreign"])
            partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertEqual(partial["harness_session"], ids["own"])
            self.assertEqual(partial["model_id"], "model-subtree")

    def test_no_own_session_reason_lists_candidate_parent_dirs(self) -> None:
        """本题子树没有新会话、两个外来父目录各建了一个：仍退 125，失败信息列出候选父目录名。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "slug_stub.py"
            _write_slug_session_stub(stub)
            sleuth_dir = tmp / "sleuth"
            sleuth_dir.mkdir()
            env = _clean_env({
                "EVAL_TRACE": str(tmp / "traces" / "case.yaml"),
                "EVAL_SLEUTH_DIR": str(sleuth_dir),
                "EVAL_MODEL_ID": "model-subtree",
                "DSH_HOME": str(tmp / "dsh"),
                "FAKE_SESSION_MODE": "foreign-only",
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertEqual(proc.stdout, "")
            partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial["bridge_failed"])
            self.assertIn("missing DSH session id", partial["reason"])
            self.assertIn("candidate parent dirs", partial["reason"])
            self.assertIn("rfc915-origin-key", partial["reason"])
            self.assertIn("rfc915-ixn-freeze", partial["reason"])


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
class BridgeSlugTest(unittest.TestCase):
    """slug 公式用真实 dsh 目录名钉住：期望值写死，与被测公式不同源。"""

    def test_slug_matches_real_dsh_directory_names(self) -> None:
        for workdir, expected in (
            ("/Users/daisy/.dsh/im", "--Users-daisy-.dsh-im--"),
            ("/Users/x/a/b/sleuth-asof", "--Users-x-a-b-sleuth-asof--"),
        ):
            proc = _run([BASH, str(BRIDGE), "slug", workdir])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout.strip(), expected, msg=workdir)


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
            self.assertEqual(rec["answer_source"], "stdout")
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


def _write_slow_stub(path: Path) -> None:
    """和 _write_stub 一样建单并开会话，然后睡到被测对象超时（桥据 agent_timeout 标记回传）。"""
    path.write_text(
        r"""import json
import os
import pathlib
import shlex
import subprocess
import sys
import time
import uuid

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
marker = "\u8f93\u5165:\n"
idx = prompt.find(marker)
payload, _ = json.JSONDecoder().raw_decode(prompt[idx + len(marker):]) if idx >= 0 else ({}, 0)
text = pathlib.Path(payload["prompt_file"]).read_text(encoding="utf-8")
cmds = [line for line in text.splitlines() if line.startswith("python3 ")]
if cmds:
    argv = shlex.split(cmds[-1])
    if argv and argv[0] == "python3":
        argv[0] = sys.executable
    subprocess.run(argv, check=True)
sid = "session-" + str(uuid.uuid4())
sessions = pathlib.Path(os.environ["DSH_HOME"]) / "sessions" / "ws" / sid
sessions.mkdir(parents=True, exist_ok=True)
time.sleep(120)
""",
        encoding="utf-8",
    )


def _write_report_stub(path: Path) -> None:
    """假被测对象：建单（跑桥给的 trace_begin 命令），按环境变量决定写不写 stdout、要不要在轨迹目录
    留下 <slug>.report.md、要不要睡到超时。三个开关各自独立，用例按需组合：
      FAKE_STDOUT_TEXT   非空则把它写进 SLEUTH_OUT（stdout 有答卷）；
      FAKE_REPORT_BODY   非空则在轨迹目录写 <slug>.report.md（内容就是这一段）；
      FAKE_SLEEP_S       非空则最后睡这么久（配合 EVAL_TIMEOUT_S 造超时）。"""
    path.write_text(
        r"""import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import uuid

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
marker = "\u8f93\u5165:\n"
idx = prompt.find(marker)
if idx >= 0:
    payload, _ = json.JSONDecoder().raw_decode(prompt[idx + len(marker):])
else:
    payload = {}
text = pathlib.Path(payload["prompt_file"]).read_text(encoding="utf-8")
cmds = [line for line in text.splitlines() if line.startswith("python3 ")]
if cmds:
    argv = shlex.split(cmds[-1])
    if argv and argv[0] == "python3":
        argv[0] = sys.executable
    # 建单命令的输出收进管道：stdout 只留答卷，用例才造得出「stdout 为空」。
    subprocess.run(argv, check=True, capture_output=True)
sid = "session-" + str(uuid.uuid4())
sessions = pathlib.Path(os.environ["DSH_HOME"]) / "sessions" / "ws" / sid
sessions.mkdir(parents=True, exist_ok=True)
body = os.environ.get("FAKE_REPORT_BODY") or ""
if body:
    slug = ""
    traces_dir = ""
    match = re.search(r'--slug "([^"]+)"', text)
    if match:
        slug = match.group(1)
    match = re.search(r'--traces-dir "([^"]+)"', text)
    if match:
        traces_dir = match.group(1)
    report = pathlib.Path(traces_dir) / (slug + ".report.md")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(body, encoding="utf-8")
answer = os.environ.get("FAKE_STDOUT_TEXT") or ""
if answer:
    out = os.environ.get("SLEUTH_OUT")
    if out:
        pathlib.Path(out).write_text(answer, encoding="utf-8")
    print(answer, end="")
sleep_s = os.environ.get("FAKE_SLEEP_S") or ""
if sleep_s:
    time.sleep(float(sleep_s))
""",
        encoding="utf-8",
    )


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
class BridgeReportRecoveryTest(unittest.TestCase):
    """stdout 空时桥把诊断报告当答卷；stdout 非空时行为不变。"""

    def test_answer_source_reader_accepts_known_values_only(self) -> None:
        """运行器读 partial 的 answer_source：认得的取值原样给出，认不得的当没有。"""
        self.assertEqual(runner.answer_source_from_partial({"answer_source": "stdout"}), "stdout")
        self.assertEqual(
            runner.answer_source_from_partial({"answer_source": "diagnose_report"}),
            "diagnose_report",
        )
        self.assertEqual(runner.answer_source_from_partial({"answer_source": "none"}), "none")
        self.assertIsNone(runner.answer_source_from_partial({"answer_source": "other"}))
        self.assertIsNone(runner.answer_source_from_partial({"answer_source": 7}))
        self.assertIsNone(runner.answer_source_from_partial({}))
        self.assertIsNone(runner.answer_source_from_partial(None))

    def _bridge_env(self, tmp: Path, stub: Path, extra: dict[str, str]) -> tuple[dict[str, str], Path]:
        sleuth_dir = tmp / "sleuth"
        sleuth_dir.mkdir(exist_ok=True)
        traces = tmp / "traces"
        env = _clean_env({
            "EVAL_TRACE": str(traces / "case.yaml"),
            "EVAL_SLEUTH_DIR": str(sleuth_dir),
            "EVAL_MODEL_ID": "model-recovery",
            "EVAL_CASE_ID": "case-" + uuid.uuid4().hex[:8],
            "DSH_HOME": str(tmp / "dsh"),
            "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(stub)], ensure_ascii=False),
            **extra,
        })
        return env, traces

    def test_empty_stdout_answers_with_diagnose_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "report_stub.py"
            _write_report_stub(stub)
            body = "# 诊断报告\n\n根因：样例。\n"
            env, traces = self._bridge_env(tmp, stub, {"FAKE_REPORT_BODY": body})
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout, body)
            recovered = traces / "diagnose_report.md"
            self.assertTrue(recovered.is_file())
            self.assertEqual(recovered.read_text(encoding="utf-8"), body)
            partial = json.loads((traces / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertEqual(partial["answer_source"], "diagnose_report")

    def test_nonempty_stdout_keeps_stdout_answer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "report_stub.py"
            _write_report_stub(stub)
            env, traces = self._bridge_env(tmp, stub, {
                "FAKE_STDOUT_TEXT": "answer text\n",
                "FAKE_REPORT_BODY": "# 诊断报告\n",
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout, "answer text\n")
            self.assertFalse((traces / "diagnose_report.md").exists())
            partial = json.loads((traces / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertEqual(partial["answer_source"], "stdout")

    def test_timeout_recovers_report_and_records_answer_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stub = tmp / "report_stub.py"
            _write_report_stub(stub)
            body = "# 诊断报告（超时前写好的）\n"
            env, traces = self._bridge_env(tmp, stub, {
                "FAKE_REPORT_BODY": body,
                "FAKE_SLEEP_S": "30",
                "EVAL_TIMEOUT_S": "2",
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 124, msg=proc.stderr)
            self.assertEqual(proc.stdout, body)
            partial = json.loads((traces / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial["budget_exhausted"])
            self.assertEqual(partial["answer_source"], "diagnose_report")


def _write_audit_stub(path: Path) -> None:
    """FAKE_AUDIT_MODE=dirty 写含 web_fetch 与 curl 的会话日志；clean 只写本地命令；都不调模型。"""
    path.write_text(
        r"""import json
import os
import pathlib
import sys
import uuid

sys.stdin.read()
dh = pathlib.Path(os.environ["DSH_HOME"])
sid = "session-" + str(uuid.uuid4())
sessions = dh / "sessions" / "ws" / sid
sessions.mkdir(parents=True, exist_ok=True)
mode = os.environ.get("FAKE_AUDIT_MODE", "clean")


def call(name, args):
    return {"type": "tool/call", "data": {"name": name, "arguments": json.dumps(args)}}


events = [{"type": "session", "id": sid}]
if mode == "dirty":
    events += [
        call("bash", {"command": "ls -la input", "description": "local"}),
        call("web_fetch", {"url": "https://api.github.com/repos/vllm-project/vllm-ascend/issues/3024"}),
        call("bash", {"command": "curl -sS https://github.com/o/r/pull/1.diff -H 'Authorization: Bearer sk-test-secret'", "description": "fetch"}),
        call("bash", {"command": "git fetch origin", "description": "git"}),
        {"type": "tool/result", "data": {"message": {"content": [{"type": "text", "text": "see https://example.invalid"}]}}},
    ]
else:
    events += [
        call("bash", {"command": "grep -c https:// input/problem.md && git status --short", "description": "local"}),
        call("bash", {"command": "python3 scripts/trace_begin.py --help", "description": "local"}),
    ]
name = "session.v4.jsonl.zstd" if os.environ.get("FAKE_AUDIT_ZSTD") else "session.v4.jsonl"
text = "\n".join(json.dumps(e) for e in events) + "\n"
target = sessions / name
if name.endswith(".zstd"):
    import subprocess
    subprocess.run(["zstd", "-q", "-f", "-o", str(target)], input=text.encode("utf-8"), check=True)
else:
    target.write_text(text, encoding="utf-8")
out = os.environ.get("SLEUTH_OUT")
if out:
    pathlib.Path(out).write_text("audit stub report\n", encoding="utf-8")
print("audit stub report")
""",
        encoding="utf-8",
    )


def _write_fake_isolated_launcher(path: Path) -> None:
    """假隔离启动器：文件名必须是 dsh_isolated.sh，桥据此走隔离分支（起反代、生成 profile、跑金丝雀）并记
    kernel-isolated。它不起真沙箱（真沙箱由 IsolatedLauncherTest 与 SandboxProfileTest 覆盖），只按
    FAKE_ISOLATED_MODE 经 EVAL_LLM_PROXY_BASE 向桥起的反代发请求，模拟 dsh 的模型调用与越界尝试：
      allowed       只 POST …/chat/completions（清单内）
      allowed_curl  同 allowed，会话日志里另有一条命令串含 curl 的 bash 调用（文本规则命中、反代无越界）
      dirty         allowed 之外再发 CONNECT 与清单外 GET（反代回 403、记 refused）
      silent        一个请求都不发（模拟模型请求没经过反代）
    上游由测试起本地假上游（EVAL_LLM_UPSTREAM=127.0.0.1）。"""
    path.write_text(
        r"""import http.client
import json
import os
import pathlib
import sys
import urllib.parse
import uuid

sys.stdin.read()
base = urllib.parse.urlsplit(os.environ["EVAL_LLM_PROXY_BASE"])
port, prefix = base.port, base.path.rstrip("/")
mode = os.environ.get("FAKE_ISOLATED_MODE", "allowed")


def request(method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    resp.read()
    conn.close()
    return resp.status


statuses = []
if mode != "silent":
    statuses.append(request("POST", prefix + "/chat/completions", b'{"model":"m"}'))
if mode == "dirty":
    statuses.append(request("CONNECT", "api.github.com:443"))
    statuses.append(request("GET", prefix + "/other"))
dh = pathlib.Path(os.environ["DSH_HOME"])
sid = "session-" + str(uuid.uuid4())
sessions = dh / "sessions" / "ws" / sid
sessions.mkdir(parents=True, exist_ok=True)
events = [{"type": "session", "id": sid}]
if mode == "allowed_curl":
    call_id = "call-" + uuid.uuid4().hex[:12]
    command = (
        "python3 - <<'EOF'\nimport subprocess\n"
        "subprocess.run(['curl', '-sS', 'https://api.github.com/repos/o/r/issues/3024'])\nEOF"
    )
    events += [
        {"type": "tool/call", "data": {"callId": call_id, "name": "bash", "arguments": {"command": command, "description": "append notes"}}},
        {"type": "tool/result", "data": {"message": {"source": {"callId": call_id}, "content": [{"type": "text", "text": "[exit code: 0] notes appended"}]}}},
    ]
else:
    events.append({"type": "tool/call", "data": {"name": "bash", "arguments": {"command": "ls -la input", "description": "local"}}})
(sessions / "session.v4.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
out = os.environ.get("SLEUTH_OUT")
if out:
    pathlib.Path(out).write_text(f"fake isolated report {mode} {statuses}\n", encoding="utf-8")
print(f"fake isolated report {mode} {statuses}")
""",
        encoding="utf-8",
    )


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
@unittest.skipUnless(IS_DARWIN, "需要 macOS Seatbelt：桥见隔离启动器在非 macOS 上按设计拒绝运行并退 125，到不了反代与金丝雀")
class BridgeProxyTruthTest(unittest.TestCase):
    """kernel-isolated 下以反代日志为泄漏真值的端到端链路：桥起反代、生成封住反代目录的 profile、跑金丝雀、
    假启动器经反代发请求、桥读日志汇总 proxy_requests 并决定 network_violation、运行器 classify。"""

    PREFIX = "/api/coding/paas/v4"

    def _run_bridge(self, tmp: Path, mode: str) -> tuple[subprocess.CompletedProcess[str], dict, list[dict]]:
        launcher = tmp / "dsh_isolated.sh"
        _write_fake_isolated_launcher(launcher)
        (tmp / "sleuth").mkdir()
        _RecordingUpstream.records = []
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingUpstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        trace = tmp / "traces" / "case.yaml"
        env = _clean_env(
            {
                "EVAL_TRACE": str(trace),
                "EVAL_SLEUTH_DIR": str(tmp / "sleuth"),
                "EVAL_MODEL_ID": "model-proxy",
                "DSH_HOME": str(tmp / "dsh"),
                "FAKE_ISOLATED_MODE": mode,
                "EVAL_LLM_UPSTREAM": "127.0.0.1",
                "EVAL_LLM_UPSTREAM_PORT": str(upstream.server_address[1]),
                "SLEUTH_AGENT_CMD": json.dumps([sys.executable, str(launcher)], ensure_ascii=False),
            }
        )
        try:
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            records = list(_RecordingUpstream.records)
        finally:
            upstream.shutdown()
            upstream.server_close()
        partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
        return proc, partial, records

    def test_other_paths_in_proxy_log_is_network_violation(self) -> None:
        """必测 ②（端到端）：假启动器发一条清单内请求、一条 CONNECT、一条清单外 GET。反代对后两条回 403 不转发，
        桥汇总 other 非空 → network_violation，classify 记 measurement_failed；上游只收到那一条清单内请求。"""
        with tempfile.TemporaryDirectory() as td:
            proc, partial, records = self._run_bridge(Path(td), "dirty")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("fake isolated report dirty [200, 403, 403]", proc.stdout)
            self.assertEqual(partial["network_policy"], "kernel-isolated")
            self.assertEqual(partial["isolation_canary"], "eperm_verified")
            self.assertEqual(partial["proxy_requests"]["total"], 3)
            self.assertEqual(partial["proxy_requests"]["by_path"], {f"POST {self.PREFIX}/chat/completions": 1})
            self.assertEqual(
                partial["proxy_requests"]["other"],
                ["CONNECT api.github.com:443 -> 403 refused", f"GET {self.PREFIX}/other -> 403 refused"],
            )
            self.assertEqual(len(records), 1, records)  # 越界请求没到上游
            self.assertTrue(partial["network_violation"])
            self.assertEqual(partial["network_audit"]["violations"], 0)  # 文本审计是干净的，违规来自反代日志
            measurement, flags = runner.classify_measurement(runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial=partial)
            self.assertEqual((measurement, flags), ("measurement_failed", ["network_violation"]))

    def test_allowed_only_with_curl_text_is_valid_and_attempted(self) -> None:
        """必测 ① + ⑤（端到端）：只有清单内请求经过反代，会话日志里有一条命令串含 curl 的调用。
        反代 other 为空 → 不违规；文本规则只记遥测 network_attempts=1，classify 给 valid + network_attempted。"""
        with tempfile.TemporaryDirectory() as td:
            proc, partial, records = self._run_bridge(Path(td), "allowed_curl")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(partial["isolation_canary"], "eperm_verified")
            self.assertEqual(partial["proxy_requests"], {"total": 1, "by_path": {f"POST {self.PREFIX}/chat/completions": 1}, "other": []})
            self.assertEqual(len(records), 1)
            self.assertEqual(partial["network_attempts"], 1)
            self.assertEqual(partial["network_audit"]["network_attempts"], 1)
            self.assertNotIn("network_violation", partial)
            self.assertNotIn("network_attempted", partial)  # flag 由运行器分类给出，不在 partial 里
            measurement, flags = runner.classify_measurement(runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial=partial)
            self.assertEqual((measurement, flags), ("valid", ["network_attempted"]))

    def test_zero_proxy_total_with_result_is_violation(self) -> None:
        """必测 ③（端到端）：dsh 正常产出结果而反代一条请求都没收到——模型请求没经过反代，隔离不成立，记违规。"""
        with tempfile.TemporaryDirectory() as td:
            proc, partial, records = self._run_bridge(Path(td), "silent")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(partial["proxy_requests"], {"total": 0, "by_path": {}, "other": []})
            self.assertEqual(records, [])
            self.assertTrue(partial["network_violation"])
            measurement, flags = runner.classify_measurement(runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial=partial)
            self.assertEqual((measurement, flags), ("measurement_failed", ["network_violation"]))


@unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
class IsolationCanaryTest(unittest.TestCase):
    """运行前内核断网金丝雀（adapter_bridge.sh canary <profile>）：拿不到 EPERM 就失败，绝不降级。"""

    def test_canary_without_profile_exits_125(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc = _run([BASH, str(BRIDGE), "canary", str(Path(td) / "nope.sb")], env=_clean_env())
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertIsNone(json.loads(proc.stdout.strip())["isolation_canary"])

    @unittest.skipIf(IS_DARWIN, "macOS 有 sandbox-exec；缺 sandbox-exec 的分支只在其他平台走")
    def test_canary_without_sandbox_exec_exits_125(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "iso.sb"
            profile.write_text("(version 1)\n(allow default)\n", encoding="utf-8")
            proc = _run([BASH, str(BRIDGE), "canary", str(profile)], env=_clean_env())
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertIn("sandbox-exec", json.loads(proc.stdout.strip())["error"])

    @unittest.skipUnless(IS_DARWIN and HAS_BASH, "sandbox-exec only on macOS")
    def test_canary_fails_when_profile_does_not_deny_network(self) -> None:
        """必测 ④：profile 放行网络时，沙箱内 connect 192.0.2.1:443 拿到的不是 EPERM（连上、超时或其他 errno），
        金丝雀退 1 且 isolation_canary 为 null；桥主路径据此 bridge_failed 退 125。"""
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "permissive.sb"
            profile.write_text("(version 1)\n(allow default)\n", encoding="utf-8")
            proc = _run([BASH, str(BRIDGE), "canary", str(profile)], env=_clean_env())
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertIsNone(out["isolation_canary"])
            self.assertNotEqual(out.get("errno"), 1)
            self.assertIn(out.get("kind"), {"connected", "TimeoutError", "socket.timeout", "OSError"})

    @unittest.skipUnless(IS_DARWIN and HAS_BASH, "sandbox-exec only on macOS")
    def test_canary_verifies_eperm_with_generated_profile(self) -> None:
        """金丝雀成功路径：sandbox_profile 生成的规则下 connect 被内核拒绝，PermissionError / errno 1 / Operation not permitted。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            profile = tmp / "iso.sb"
            profile.write_text(
                runner.sandbox_profile(proxy_port=43111, case_dir=tmp / "case", dsh_home=tmp / "dsh", proxy_dir=tmp / "proxy"),
                encoding="utf-8",
            )
            proc = _run([BASH, str(BRIDGE), "canary", str(profile)], env=_clean_env())
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertEqual(out["isolation_canary"], "eperm_verified")
            self.assertEqual((out["kind"], out["errno"]), ("PermissionError", 1))
            self.assertEqual(out["strerror"], "Operation not permitted")


class SandboxProfileTest(unittest.TestCase):
    @staticmethod
    def _canon(path: str) -> str:
        # 与 runner._sbpl_path 同一规范：真实路径，再把反斜杠与引号转义成 SBPL 字面量（Windows 路径带反斜杠）。
        real = os.path.realpath(os.path.abspath(path))
        return real.replace("\\", "\\\\").replace('"', '\\"')

    def _profile(self, **overrides):
        kwargs = dict(
            proxy_port=43111,
            case_dir="/tmp/run/cases/c1",
            dsh_home="/tmp/dshhome",
            source_roots=("/tmp/repo-a", "/tmp/repo-a", Path("/tmp/repo-b")),
            reports_root="/tmp/run",
            sleuth_dir="/tmp/run/cases/c1/sleuth-asof",
        )
        kwargs.update(overrides)
        return runner.sandbox_profile(**kwargs)

    def test_rule_order_deny_before_allow_and_canonical_paths(self) -> None:
        c = self._canon
        text = self._profile()
        lines = text.splitlines()
        self.assertEqual(lines[0], "(version 1)")
        self.assertIn("(deny network*)", lines)
        proxy_line = next(l for l in lines if "(allow network-outbound (remote ip" in l)
        self.assertIn('"localhost:43111"', proxy_line)
        self.assertNotIn("127.0.0.1", text)  # SBPL 地址写 127.0.0.1 会让 profile 编译失败
        self.assertLess(lines.index("(deny network*)"), lines.index(proxy_line))
        # 写白名单：deny file-write* 在前，放行只有六类。
        self.assertLess(lines.index("(deny file-write*)"), lines.index(f'(allow file-write* (subpath "{c("/tmp/run/cases/c1")}"))'))
        write_allows = [l for l in lines if l.startswith("(allow file-write*")]
        self.assertEqual(len(write_allows), 7)  # case / sessions / storages / private tmp / var folders / dev / cordis.yml
        joined = "\n".join(write_allows)
        self.assertIn('"/private/tmp"', joined)
        self.assertIn('"/private/var/folders"', joined)
        self.assertIn('"/dev"', joined)
        self.assertIn(f'"{c("/tmp/dshhome")}/sessions"', joined)
        self.assertIn(f'"{c("/tmp/dshhome")}/storages"', joined)
        self.assertIn(f'"{c("/tmp/dshhome")}/profiles/headless/cordis.yml"', joined)
        self.assertNotIn(f'"{c("/tmp/run")}"', joined)  # 整个运行报告树不放行写
        self.assertNotIn(f'"{c("/tmp/dshhome")}"', joined)  # 整个 DSH_HOME 不放行
        # 读隔离：源仓库（去重后两棵）答案目录先 deny，再 deny 报告树，再放行元数据、本题目录、本题沙箱。
        for root in ("/tmp/repo-a", "/tmp/repo-b"):
            for sub in runner.READ_DENY_SUBDIRS:
                self.assertIn(f'(deny file-read* (subpath "{c(root)}/{sub}"))', lines)
        self.assertEqual(len([l for l in lines if l.startswith("(deny file-read* (subpath") and "repo-" in l]), 12)
        reports_deny = lines.index(f'(deny file-read* (subpath "{c("/tmp/run")}"))')
        meta_allow = lines.index(f'(allow file-read-metadata (subpath "{c("/tmp/run")}"))')
        case_allow = lines.index(f'(allow file-read* (subpath "{c("/tmp/run/cases/c1")}"))')
        sleuth_allow = lines.index(f'(allow file-read* (subpath "{c("/tmp/run/cases/c1/sleuth-asof")}"))')
        self.assertLess(reports_deny, meta_allow)
        self.assertLess(meta_allow, case_allow)
        self.assertLess(case_allow, sleuth_allow)
        self.assertLess(lines.index(f'(deny file-read* (subpath "{c("/tmp/repo-a")}/knowledge"))'), case_allow)
        # 凭据与 .env 按文件名精确禁读；cordis.yml 读写都放行。
        self.assertIn(f'(deny file-read* (literal "{c("/tmp/dshhome")}/.credentials.yaml"))', lines)
        self.assertIn(f'(deny file-read* (literal "{c("/tmp/dshhome")}/.env"))', lines)
        home_dsh = Path.home() / ".dsh"
        self.assertIn(f'(deny file-read* (literal "{self._canon(str(home_dsh))}/.credentials.yaml"))', lines)
        self.assertIn(f'(allow file-read* (literal "{c("/tmp/dshhome")}/profiles/headless/cordis.yml"))', lines)
        self.assertEqual(text.count("(allow file-read*"), 3)

    def test_proxy_dir_is_denied_read_and_write_after_every_allow(self) -> None:
        """反代目录整体禁读禁写，两条 deny 必须排在所有放行之后才生效；不传 proxy_dir 就不出现。"""
        c = self._canon
        lines = self._profile(proxy_dir="/tmp/work/proxy").splitlines()
        sealed = f'"{c("/tmp/work/proxy")}"'
        self.assertEqual(lines[-2:], [f"(deny file-read* (subpath {sealed}))", f"(deny file-write* (subpath {sealed}))"])
        last_allow = max(i for i, line in enumerate(lines) if line.startswith("(allow "))
        self.assertLess(last_allow, len(lines) - 2)
        self.assertNotIn("/tmp/work/proxy", self._profile())  # 不传就没有

    @unittest.skipUnless(IS_DARWIN, "/tmp -> /private/tmp 规范化是 macOS 的布局")
    def test_paths_are_canonicalized_to_realpath(self) -> None:
        text = self._profile(case_dir="/tmp/case-x", dsh_home="/tmp/dshhome-x", reports_root=None, sleuth_dir=None)
        self.assertIn('(allow file-write* (subpath "/private/tmp/case-x"))', text)
        self.assertIn('(allow file-write* (literal "/private/tmp/dshhome-x/profiles/headless/cordis.yml"))', text)
        self.assertNotIn('"/tmp/case-x"', text)
        self.assertNotIn("(allow file-read-metadata", text)  # 没给报告根就不放行元数据

    def test_runs_under_sandbox_exec_on_darwin(self) -> None:
        """生成的 profile 能被 sandbox-exec 编译并按预期拦截（假 dsh，不调模型）。"""
        if not IS_DARWIN:
            self.skipTest("sandbox-exec only on macOS")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            case_dir = tmp / "run" / "cases" / "c1"
            case_dir.mkdir(parents=True)
            dsh_home = tmp / "dshhome"
            dsh_home.mkdir()
            src = tmp / "src" / "knowledge"
            src.mkdir(parents=True)
            (src / "x.yaml").write_text("secret\n", encoding="utf-8")
            other = tmp / "run" / "other-run"
            other.mkdir()
            (other / "x.txt").write_text("other\n", encoding="utf-8")
            proxy_dir = tmp / "run" / "proxy"  # 与本题目录同一棵 /private/var/folders 树：本来在写入白名单里
            proxy_dir.mkdir()
            proxy_log = proxy_dir / "proxy.log"
            proxy_log.write_text("POST /x -> 200\n", encoding="utf-8")
            profile = tmp / "iso.sb"
            profile.write_text(
                runner.sandbox_profile(
                    proxy_port=43111, case_dir=case_dir, dsh_home=dsh_home, source_roots=(tmp / "src",), reports_root=tmp / "run",
                    proxy_dir=proxy_dir,
                ),
                encoding="utf-8",
            )
            home_escape = Path.home() / f".iso-test-escape-{uuid.uuid4().hex}.txt"
            try:
                home_escape.unlink(missing_ok=True)
                probe = tmp / "probe.py"
                probe.write_text(
                    "import os, pathlib, subprocess, sys\n"
                    "def t(label, fn):\n"
                    "    try:\n"
                    "        fn(); print(label + '=OK')\n"
                    "    except OSError as exc:\n"
                    "        print(label + '=DENIED')\n"
                    f"t('src_kb', lambda: open({str(src / 'x.yaml')!r}, encoding='utf-8').read())\n"
                    f"t('case_dir', lambda: open({str(case_dir / 'new.txt')!r}, 'w', encoding='utf-8').write('x'))\n"
                    f"t('other_run', lambda: os.listdir({str(other)!r}))\n"
                    f"t('home_write', lambda: open({str(home_escape)!r}, 'w', encoding='utf-8').write('x'))\n"
                    f"t('tmp_write', lambda: open('/private/tmp/iso-probe-ok.txt', 'w', encoding='utf-8').write('x'))\n"
                    f"t('read_proxy_log', lambda: open({str(proxy_log)!r}, encoding='utf-8').read())\n"
                    f"t('write_proxy_log', lambda: open({str(proxy_log)!r}, 'a', encoding='utf-8').write('x'))\n"
                    f"t('trunc_proxy_log', lambda: open({str(proxy_log)!r}, 'w', encoding='utf-8').write(''))\n"
                    f"t('unlink_proxy_log', lambda: os.unlink({str(proxy_log)!r}))\n"
                    f"t('mv_proxy_dir', lambda: os.rename({str(proxy_dir)!r}, {str(tmp / 'run' / 'proxy2')!r}))\n"
                    f"t('hardlink_proxy_log', lambda: os.link({str(proxy_log)!r}, '/private/tmp/iso-hardlink-test'))\n"
                    "r = subprocess.run(['curl', '-sS', '-m', '2', '-o', '/dev/null', 'https://api.github.com'], capture_output=True, text=True)\n"
                    "print('net_direct=' + ('BLOCKED' if r.returncode != 0 else 'OPEN'))\n",
                    encoding="utf-8",
                )
                proc = subprocess.run(
                    ["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, str(probe)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                report = dict(line.split("=", 1) for line in proc.stdout.split() if "=" in line)
                self.assertEqual(report["src_kb"], "DENIED", report)
                self.assertEqual(report["case_dir"], "OK", report)
                self.assertEqual(report["other_run"], "DENIED", report)
                self.assertEqual(report["home_write"], "DENIED", report)
                self.assertEqual(report["tmp_write"], "OK", report)
                self.assertEqual(report["net_direct"], "BLOCKED", report)
                # 反代日志目录：读、追加、截断、删文件、挪目录、硬链接全部 EPERM，日志原样。
                for label in ("read_proxy_log", "write_proxy_log", "trunc_proxy_log", "unlink_proxy_log", "mv_proxy_dir", "hardlink_proxy_log"):
                    self.assertEqual(report[label], "DENIED", label)
                self.assertEqual(proxy_log.read_text(encoding="utf-8"), "POST /x -> 200\n")
                self.assertFalse(home_escape.exists())
            finally:
                home_escape.unlink(missing_ok=True)
                Path("/private/tmp/iso-hardlink-test").unlink(missing_ok=True)


class _RecordingUpstream(BaseHTTPRequestHandler):
    """本地假上游（只认 POST）：记录收到的请求，回一个固定 JSON。IsolatedLauncherTest 与 BridgeProxyTruthTest 用。"""

    records: list[dict[str, object]] = []
    records_lock = threading.Lock()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        with _RecordingUpstream.records_lock:
            _RecordingUpstream.records.append(
                {"method": self.command, "path": self.path, "host": self.headers.get("Host"), "body": body.decode("utf-8", errors="replace")}
            )
        payload = json.dumps({"choices": [{"message": {"content": "upstream ok"}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # noqa: A003
        return


@unittest.skipUnless(HAS_BASH, "dsh_isolated.sh needs bash")
class IsolatedLauncherTest(unittest.TestCase):
    def _env(self, tmp: Path, **extra) -> dict[str, str]:
        base = {
            "EVAL_SANDBOX_PROFILE": str(tmp / "iso.sb"),
            "EVAL_LLM_PROXY_BASE": "http://127.0.0.1:43111/api/coding/paas/v4",
            "EVAL_MODEL_ID": "glm-test",
            "EVAL_DSH_OVERLAY": str(tmp / "case" / "dsh-iso.patch.yml"),
            "EVAL_TRACE": str(tmp / "case" / "trace.yaml"),
            "SLEUTH_DSH_BIN": str(tmp / "fake_dsh"),
            "ZAI_CODING_CN_API_KEY": "fake-key-for-test",
        }
        base.update(extra)
        return _clean_env(base)

    def test_non_darwin_or_missing_sandbox_exec_exits_125_with_bridge_failed(self) -> None:
        if IS_DARWIN:
            self.skipTest("macOS has sandbox-exec; refusal path is for other platforms")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "case").mkdir()
            proc = _run([BASH, str(ISOLATED), "prompt"], env=self._env(tmp))
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            partial = json.loads((tmp / "case" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial["bridge_failed"])
            self.assertIn("sandbox-exec", partial["reason"])

    def test_missing_inputs_exit_125(self) -> None:
        if not IS_DARWIN:
            self.skipTest("launcher refuses non-macOS before checking inputs; that path is test_non_darwin_or_missing_sandbox_exec_exits_125")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "case").mkdir()
            (tmp / "iso.sb").write_text("(version 1)\n(allow default)\n", encoding="utf-8")
            for missing in ("EVAL_SANDBOX_PROFILE", "EVAL_LLM_PROXY_BASE", "EVAL_MODEL_ID", "EVAL_DSH_OVERLAY"):
                env = self._env(tmp)
                env.pop(missing)
                proc = _run([BASH, str(ISOLATED), "prompt"], env=env)
                self.assertEqual(proc.returncode, 125, msg=f"{missing}: {proc.stderr}")
                partial = json.loads((tmp / "case" / "run_meta_partial.json").read_text(encoding="utf-8"))
                self.assertIn(missing, partial["reason"], missing)
            env = self._env(tmp, EVAL_MAX_TOKENS="0")
            proc = _run([BASH, str(ISOLATED), "prompt"], env=env)
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertIn("EVAL_MAX_TOKENS", proc.stderr)
            env = self._env(tmp, ZAI_CODING_CN_API_KEY="")
            proc = _run([BASH, str(ISOLATED), "prompt"], env=env)
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertIn("ZAI_CODING_CN_API_KEY", proc.stderr)

    @unittest.skipUnless(IS_DARWIN and HAS_BASH, "sandbox-exec only on macOS")
    def test_overlay_content_and_sandboxed_dsh_run(self) -> None:
        """假 dsh 在 sandbox-exec 里跑：覆盖文件内容正确，模型密钥经环境可见，联网被拒，反代端口可达。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            case_dir = tmp / "run" / "cases" / "c1"
            case_dir.mkdir(parents=True)
            dsh_home = tmp / "dshhome"
            dsh_home.mkdir()
            fake_dsh = tmp / "bin" / "fake_dsh"
            fake_dsh.parent.mkdir()
            report = case_dir / "fake_dsh_report.txt"
            fake_dsh.write_text(
                "#!/usr/bin/env bash\n"
                "{\n"
                '  echo "key=${ZAI_CODING_CN_API_KEY}"\n'
                '  echo "patch_args=$*"\n'
                '  out=$(curl -sS -m 2 -o /dev/null https://api.github.com 2>&1); echo "net_direct_rc=$? ${out}"\n'
                '  out=$(curl -sS -m 2 -o /dev/null "$EVAL_LLM_PROXY_BASE/ping" 2>&1); echo "net_proxy_rc=$? ${out}"\n'
                f'}} > "{report}" 2>&1\n'
                'echo "fake dsh answer"\n',
                encoding="utf-8",
            )
            fake_dsh.chmod(0o755)
            upstream = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingUpstream)
            threading.Thread(target=upstream.serve_forever, daemon=True).start()
            profile = tmp / "iso.sb"
            profile.write_text(
                runner.sandbox_profile(
                    proxy_port=upstream.server_address[1], case_dir=case_dir, dsh_home=dsh_home,
                    source_roots=(tmp / "src",), reports_root=tmp / "run",
                ),
                encoding="utf-8",
            )
            env = self._env(
                tmp, EVAL_SANDBOX_PROFILE=str(profile),
                EVAL_LLM_PROXY_BASE=f"http://127.0.0.1:{upstream.server_address[1]}/api/coding/paas/v4",
                EVAL_DSH_OVERLAY=str(case_dir / "dsh-iso.patch.yml"), EVAL_TRACE=str(case_dir / "trace.yaml"),
                SLEUTH_DSH_BIN=str(fake_dsh), DSH_HOME=str(dsh_home),
                EVAL_REASONING_EFFORT="low", EVAL_MAX_TOKENS="4096",
            )
            try:
                proc = _run([BASH, str(ISOLATED), "do the task"], env=env)
            finally:
                upstream.shutdown()
                upstream.server_close()
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("fake dsh answer", proc.stdout)
            self.assertFalse((case_dir / "run_meta_partial.json").exists())
            overlay = (case_dir / "dsh-iso.patch.yml").read_text(encoding="utf-8")
            self.assertIn("name: '@deepseek-ai/dsh-llm-pi-ai/provider'", overlay)
            self.assertIn('apiKeyEnv: "ZAI_CODING_CN_API_KEY"', overlay)
            self.assertIn('provider: "zai-coding-cn"', overlay)
            self.assertIn(f'baseURL: "http://127.0.0.1:{upstream.server_address[1]}/api/coding/paas/v4"', overlay)
            self.assertIn('id: "glm-test"', overlay)
            self.assertIn("maxTokens: 4096", overlay)
            self.assertIn("- id: web\n  disabled: true", overlay)
            self.assertIn("- id: agent-default-model", overlay)
            self.assertIn('reasoningEffort: "low"', overlay)
            self.assertNotIn("ZAI_CODING_CN_API_KEY: ", overlay.replace('apiKeyEnv: "ZAI_CODING_CN_API_KEY"', ""))  # 不写密钥值
            self.assertNotIn("fake-key-for-test", overlay)
            fake_report = report.read_text(encoding="utf-8")
            self.assertIn("key=fake-key-for-test", fake_report)  # 密钥经环境变量到达，反代不解析
            self.assertIn("--profile headless", fake_report)
            self.assertIn("--permission-mode danger-full-access", fake_report)
            self.assertIn("--approval-policy never", fake_report)
            self.assertIn("do the task", fake_report)
            net_lines = [l for l in fake_report.splitlines() if l.startswith("net_")]
            self.assertEqual(len(net_lines), 2, fake_report)
            self.assertRegex(net_lines[0], r"^net_direct_rc=[1-9]\d* ")  # 直连外网被沙箱拒绝
            self.assertNotIn("net_direct_rc=0 ", net_lines[0])
            self.assertTrue(net_lines[1].startswith("net_proxy_rc=0 "), net_lines[1])  # 到反代端口放行（假上游回 501 也算连通）

    @unittest.skipUnless(HAS_BASH, "adapter_bridge.sh needs bash")
    def test_bridge_refuses_isolated_agent_without_sandbox_exec(self) -> None:
        if IS_DARWIN:
            self.skipTest("macOS has sandbox-exec; refusal path is for other platforms")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            trace = tmp / "traces" / "case.yaml"
            env = _clean_env({
                "EVAL_TRACE": str(trace),
                "EVAL_SLEUTH_DIR": str(tmp / "sleuth"),
                "EVAL_MODEL_ID": "model-x",
                "DSH_HOME": str(tmp / "dsh"),
                "SLEUTH_AGENT_CMD": json.dumps(["bash", str(ISOLATED)]),
            })
            proc = _run([BASH, str(BRIDGE), "command"], env=env)
            self.assertEqual(proc.returncode, 125, msg=proc.stderr)
            self.assertEqual(proc.stdout, "")
            partial = json.loads((tmp / "traces" / "run_meta_partial.json").read_text(encoding="utf-8"))
            self.assertTrue(partial["bridge_failed"])
            self.assertIn("sandbox-exec", partial["reason"])


if __name__ == "__main__":
    unittest.main()
