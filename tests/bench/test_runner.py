"""eval_bench.runner：采样参数、子进程契约、运行目录拒绝追加、run_meta。"""

import json
import os
import re
import shlex
import subprocess
import tempfile
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import runner


class RunnerTest(unittest.TestCase):
    def test_sampling_params_omit_none(self):
        self.assertEqual(runner.sampling_params(), {"temperature": 0.0})
        self.assertEqual(runner.sampling_params(None, 7), {"seed": 7})
        self.assertEqual(runner.sampling_params(None, None), {})
        self.assertEqual(runner.RUNNER_VERSION, __import__("eval_bench").__version__)

    def test_cmd_contestant_env_trace_cwd_and_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent = root / "agent.py"
            agent.write_text(
                "import os, sys\n"
                "print(os.environ['EVAL_CASE_ID'], os.environ['EVAL_TRACE'], os.getcwd())\n"
                "print(sys.stdin.read().upper())\n",
                encoding="utf-8",
            )
            work = root / "case-1"
            res = runner.cmd_contestant(
                "hello", cmd=f"{__import__('sys').executable} {agent}", env_extra={"EVAL_CASE_ID": "case-abc"},
                cwd=work, trace_path=work / "traces" / "t.yaml",
            )
            self.assertEqual(res.exit_code, 0)
            lines = res.answer.splitlines()
            case_id, trace, cwd = lines[0].split(" ")
            self.assertEqual(case_id, "case-abc")
            self.assertEqual(trace, str(work / "traces" / "t.yaml"))
            self.assertTrue(os.path.samefile(cwd, work), f"{cwd} vs {work}")
            self.assertEqual(lines[1], "HELLO")
            self.assertTrue((work / "traces").is_dir())
            bad = runner.cmd_contestant("x", cmd=f"{__import__('sys').executable} -c 'import sys; sys.stderr.write(\"boom\"); sys.exit(3)'")
            self.assertEqual(bad.exit_code, 3)
            self.assertEqual(bad.error, "boom")
            missing = runner.cmd_contestant("x", cmd="definitely-not-a-binary-xyz")
            self.assertEqual(missing.exit_code, 1)
            self.assertTrue(missing.error)

    def test_open_run_dir_refuses_append_unless_asked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = runner.open_run_dir(root, "run-1")
            runner.write_jsonl(run / "results.jsonl", [{"id": 1}])
            with self.assertRaises(SystemExit) as ctx:
                runner.open_run_dir(root, "run-1")
            self.assertEqual(ctx.exception.code, 2)
            again = runner.open_run_dir(root, "run-1", append=True)
            self.assertEqual(again, run)
            empty = runner.open_run_dir(root, "run-2")
            (empty / "results.jsonl").write_text("", encoding="utf-8")
            self.assertEqual(runner.open_run_dir(root, "run-2"), empty)  # empty file is fine

    def test_run_meta_hash_is_stable_for_same_content(self):
        meta = {"runner_version": runner.RUNNER_VERSION, "temperature": 0.0}
        self.assertEqual(runner.meta_sha256(meta), runner.meta_sha256(dict(meta)))
        self.assertNotEqual(runner.meta_sha256(meta), runner.meta_sha256({**meta, "temperature": 1.0}))
        self.assertIsNone(runner.git_head(Path("/definitely/not/here")))


class _MockContestantHandler(BaseHTTPRequestHandler):
    """固定回复的假 /chat/completions 后端，不调用任何模型；记录最近一次请求体供断言。"""

    last_request: dict | None = None
    last_headers: dict | None = None

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            _MockContestantHandler.last_request = json.loads(raw.decode("utf-8"))
        except ValueError:
            _MockContestantHandler.last_request = {"_raw": raw.decode("utf-8", errors="replace")}
        _MockContestantHandler.last_headers = {k: v for k, v in self.headers.items()}
        body = {
            "choices": [{"message": {"content": "mock answer"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        }
        payload = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class BudgetAndClassificationTest(unittest.TestCase):
    """预算字段、partial 驱动的分类、network_policy 推导与桥内超时预算。"""

    def test_budget_params_only_when_given(self):
        self.assertEqual(runner.budget_params(), {})
        self.assertEqual(runner.budget_params(None, None), {})
        self.assertEqual(
            runner.budget_params("low", 512),
            {"thinking": {"type": "enabled", "clear_thinking": False}, "reasoning_effort": "low", "max_tokens": 512},
        )
        self.assertEqual(runner.budget_params(max_tokens=8), {"max_tokens": 8})
        self.assertEqual(runner.budget_params("high"), {"thinking": {"type": "enabled", "clear_thinking": False}, "reasoning_effort": "high"})

    def test_openai_request_body_carries_budget_fields_only_when_given(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockContestantHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            res = runner.openai_contestant("q", model="m", api_base=base_url, api_key="k")
            self.assertEqual(res.exit_code, 0)
            body = _MockContestantHandler.last_request
            self.assertNotIn("thinking", body)
            self.assertNotIn("reasoning_effort", body)
            self.assertNotIn("max_tokens", body)
            self.assertEqual(body["temperature"], 0.0)
            res = runner.openai_contestant("q", model="m", api_base=base_url, api_key="k", reasoning_effort="medium", max_tokens=256)
            self.assertEqual(res.exit_code, 0)
            body = _MockContestantHandler.last_request
            self.assertEqual(body["thinking"], {"type": "enabled", "clear_thinking": False})
            self.assertEqual(body["reasoning_effort"], "medium")
            self.assertEqual(body["max_tokens"], 256)
        finally:
            server.shutdown()
            server.server_close()

    def test_classify_measurement_reads_partial(self):
        ok = runner.ContestantResult(answer="", exit_code=124, elapsed_s=600.0, error="x")
        # 预算耗尽 + 会话号：valid + budget_exhausted（计入分母）
        self.assertEqual(
            runner.classify_measurement(ok, partial={"budget_exhausted": True}, harness_session="session-1"),
            ("valid", ["budget_exhausted"]),
        )
        # 预算耗尽 + 只有 trace：同样 valid
        self.assertEqual(
            runner.classify_measurement(ok, partial={"budget_exhausted": True}, trace_text="session_id: x\n"),
            ("valid", ["budget_exhausted"]),
        )
        # 预算耗尽但既无 trace 也无会话：判不出，归基础设施
        self.assertEqual(runner.classify_measurement(ok, partial={"budget_exhausted": True}), ("measurement_failed", []))
        # 运行器自己的硬超时仍是 measurement_failed，partial 改不了它
        timed_out = runner.ContestantResult(answer="", exit_code=124, elapsed_s=600.0, timed_out=True)
        self.assertEqual(
            runner.classify_measurement(timed_out, partial={"budget_exhausted": True}, harness_session="session-1"),
            ("measurement_failed", []),
        )
        # 联网违例：measurement_failed + network_violation
        good = runner.ContestantResult(answer="a", exit_code=0, elapsed_s=1.0)
        self.assertEqual(
            runner.classify_measurement(good, partial={"network_violation": True}), ("measurement_failed", ["network_violation"])
        )
        # 没有 partial：旧行为不变（124 且无标记 -> failed）
        self.assertEqual(runner.classify_measurement(ok), ("measurement_failed", []))
        self.assertEqual(runner.classify_measurement(good, partial={}), ("valid", []))

    def test_network_policy_from_partial_and_cmd(self):
        na, kernel, audit, open_ = "not_applicable", "kernel-isolated", "audit-enforced", "open"
        self.assertEqual(runner.network_policy_from_partial({}, "openai-api"), na)
        self.assertEqual(runner.network_policy_from_partial({"network_policy": kernel}, "openai-api"), na)
        self.assertEqual(runner.network_policy_from_partial({"network_policy": kernel}, "cmd"), kernel)
        self.assertEqual(runner.network_policy_from_partial({"network_policy": audit}, "cmd"), audit)
        self.assertEqual(runner.network_policy_from_partial({}, "cmd"), open_)
        self.assertEqual(runner.network_policy_from_partial(None, "cmd"), open_)
        self.assertEqual(runner.network_policy_from_partial({"network_policy": "bogus"}, "cmd"), open_)
        self.assertEqual(runner.network_policy_from_partial({"network_policy": na}, "cmd"), open_)
        self.assertEqual(runner.network_policy_from_cmd("bash x/dsh_isolated.sh", "cmd"), kernel)
        self.assertEqual(
            runner.network_policy_from_cmd("bash x/adapter_bridge.sh command", "cmd", agent_cmd='["bash", "y/dsh_isolated.sh"]'),
            kernel,
        )
        self.assertEqual(runner.network_policy_from_cmd("bash x/adapter_bridge.sh command", "cmd", agent_cmd='["echo"]'), audit)
        self.assertEqual(runner.network_policy_from_cmd("bash x/adapter_bridge.sh command", "cmd"), audit)
        self.assertEqual(runner.network_policy_from_cmd("python agent.py", "cmd"), open_)
        self.assertEqual(runner.network_policy_from_cmd("", "cmd"), open_)
        self.assertEqual(runner.network_policy_from_cmd("python agent.py", "openai-api"), na)
        self.assertEqual(runner.network_policy_from_cmd(None, "mock"), na)
        self.assertEqual(runner.NETWORK_POLICIES, (kernel, audit, open_, na))

    def test_bridge_timeout_leaves_grace_before_runner_hard_timeout(self):
        self.assertEqual(runner.bridge_timeout_s(600.0), 570.0)
        self.assertEqual(runner.bridge_timeout_s(300.0), 270.0)
        self.assertEqual(runner.bridge_timeout_s(10.0), 9.0)
        self.assertEqual(runner.bridge_timeout_s(1.0), 1.0)
        self.assertEqual(runner.bridge_timeout_s(60.0), 54.0)


class RunMetaBudgetKeysTest(unittest.TestCase):
    """inference-v1 的 run_meta 带三个新键；openai-api 与 cmd 两条路都记，cmd 透出 EVAL_* 与提前的内层超时。"""

    def _run_inference(self, out_dir: Path, extra: list[str], *, backend: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        argv = [
            sys.executable, str(ROOT / "eval" / "bench" / "inference-v1" / "scripts" / "run_inference_eval.py"),
            "--ids", "vllm-ascend-10001", "--out-dir", str(out_dir), "--backend", backend, "--concurrency", "1",
            "--timeout-s", "100", *extra,
        ]
        env_full = dict(os.environ)
        env_full.pop("SLEUTH_AGENT_CMD", None)
        env_full.update(env or {})
        return subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", cwd=str(ROOT), timeout=180, check=False, env=env_full)

    def test_openai_api_run_meta_records_budget_and_policy(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockContestantHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "run"
                proc = self._run_inference(
                    out, ["--model", "m", "--api-base", base_url, "--api-key", "test-key", "--reasoning-effort", "low", "--max-tokens", "128"],
                    backend="openai-api",
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr[-800:])
                meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["network_policy"], "not_applicable")
                self.assertEqual(meta["reasoning_effort"], "low")
                self.assertEqual(meta["max_tokens"], 128)
                rec = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(rec["network_policy"], "not_applicable")
                self.assertEqual(_MockContestantHandler.last_request["reasoning_effort"], "low")
                self.assertEqual(_MockContestantHandler.last_request["max_tokens"], 128)
                # 不给就不发，run_meta 记 null（行为与加参数之前一致）
                out2 = Path(td) / "run2"
                proc2 = self._run_inference(out2, ["--model", "m", "--api-base", base_url, "--api-key", "test-key"], backend="openai-api")
                self.assertEqual(proc2.returncode, 0, msg=proc2.stderr[-800:])
                meta2 = json.loads((out2 / "run_meta.json").read_text(encoding="utf-8"))
                self.assertIsNone(meta2["reasoning_effort"])
                self.assertIsNone(meta2["max_tokens"])
                self.assertNotIn("reasoning_effort", _MockContestantHandler.last_request)
        finally:
            server.shutdown()
            server.server_close()

    def test_cmd_backend_exports_budget_env_and_inner_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "agent.py"
            agent.write_text(
                "import json, os, sys\n"
                "sys.stdin.read()\n"
                "keys = ('EVAL_REASONING_EFFORT', 'EVAL_MAX_TOKENS', 'EVAL_TIMEOUT_S', 'EVAL_SLEUTH_SOURCE_ROOT', 'EVAL_MODEL_ID')\n"
                "print(json.dumps({k: os.environ.get(k) for k in keys}))\n",
                encoding="utf-8",
            )
            out = tmp / "run"
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}"
            proc = self._run_inference(
                out, ["--cmd", cmd, "--model-id", "m", "--reasoning-effort", "high", "--max-tokens", "64"], backend="cmd",
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr[-800:])
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["network_policy"], "open")  # 裸 agent，没有桥也没有隔离
            self.assertEqual(meta["reasoning_effort"], "high")
            self.assertEqual(meta["max_tokens"], 64)
            rec = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["network_policy"], "open")
            seen = json.loads((out / "cases" / "vllm-ascend-10001" / "answer.md").read_text(encoding="utf-8"))
            self.assertEqual(seen["EVAL_REASONING_EFFORT"], "high")
            self.assertEqual(seen["EVAL_MAX_TOKENS"], "64")
            self.assertEqual(seen["EVAL_TIMEOUT_S"], "90")  # --timeout-s 100 减 10% 留给桥回写
            self.assertEqual(seen["EVAL_SLEUTH_SOURCE_ROOT"], str(ROOT))
            self.assertEqual(seen["EVAL_MODEL_ID"], "m")
            # 不给预算参数时两个变量为空串，run_meta 记 null
            out2 = tmp / "run2"
            proc2 = self._run_inference(out2, ["--cmd", cmd, "--model-id", "m"], backend="cmd")
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr[-800:])
            meta2 = json.loads((out2 / "run_meta.json").read_text(encoding="utf-8"))
            self.assertIsNone(meta2["reasoning_effort"])
            self.assertIsNone(meta2["max_tokens"])
            rec2 = json.loads((out2 / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(json.loads((out2 / "cases" / "vllm-ascend-10001" / "answer.md").read_text(encoding="utf-8"))["EVAL_REASONING_EFFORT"], "")
            self.assertEqual(rec2["network_policy"], "open")


class RunMetaDeterminismTest(unittest.TestCase):
    """同一题目与配置连跑两次，run_meta.json 除 created_at 外逐字节相同。"""

    PACKS = {
        "inference-v1": [
            str(ROOT / "eval" / "bench" / "inference-v1" / "scripts" / "run_inference_eval.py"),
            "--ids",
            "vllm-ascend-10001",
        ],
        "expert-qa-v1": [
            str(ROOT / "eval" / "bench" / "expert-qa-v1" / "scripts" / "run_qa_eval.py"),
            "--split",
            "dev",
            "--ids",
            "DEV-D1-01",
        ],
        "pr-lookup-v1": [
            str(ROOT / "eval" / "bench" / "pr-lookup-v1" / "scripts" / "run_pr_lookup_eval.py"),
            "--split",
            "dev",
            "--ids",
            "dev_t1_01",
            "--no-score",
        ],
    }

    def _run_pack(self, pack_args, out_dir, *, model, base_url):
        cmd = [
            sys.executable,
            *pack_args,
            "--out-dir",
            str(out_dir),
            "--backend",
            "openai-api",
            "--model",
            model,
            "--api-base",
            base_url,
            "--api-key",
            "test-key",
            "--concurrency",
            "1",
            "--timeout-s",
            "10",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(ROOT),
            timeout=120,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"{pack_args[0]} failed:\nstdout:\n{proc.stdout[-2000:]}\nstderr:\n{proc.stderr[-2000:]}",
        )
        return (out_dir / "run_meta.json").read_text(encoding="utf-8")

    def _mask_created_at(self, text):
        masked, count = re.subn(r'("created_at"\s*:\s*)"[^"]*"', r'\1"<masked>"', text)
        self.assertEqual(count, 1, f"run_meta.json must have one created_at:\n{text}")
        return masked, json.loads(masked)

    def test_mask_created_at_preserves_trailing_comma_and_fields(self):
        text = '{\n  "created_at": "2026-01-01T00:00:00+00:00",\n  "extra": "kept"\n}\n'
        masked, meta = self._mask_created_at(text)
        self.assertEqual(masked, '{\n  "created_at": "<masked>",\n  "extra": "kept"\n}\n')
        self.assertEqual(meta["created_at"], "<masked>")
        self.assertEqual(meta["extra"], "kept")

    def test_run_meta_is_byte_identical_for_same_config_and_changes_with_model(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockContestantHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                for pack_name, pack_args in self.PACKS.items():
                    with self.subTest(pack=pack_name):
                        meta_a_text = self._run_pack(
                            pack_args, root / f"{pack_name}-a", model="model-a", base_url=base_url
                        )
                        meta_b_text = self._run_pack(
                            pack_args, root / f"{pack_name}-b", model="model-a", base_url=base_url
                        )
                        meta_c_text = self._run_pack(
                            pack_args, root / f"{pack_name}-c", model="model-b", base_url=base_url
                        )

                        masked_a, meta_a = self._mask_created_at(meta_a_text)
                        masked_b, meta_b = self._mask_created_at(meta_b_text)
                        masked_c, meta_c = self._mask_created_at(meta_c_text)

                        self.assertEqual(meta_a["contestant_backend_model"], "model-a")
                        self.assertEqual(meta_b, meta_a)
                        self.assertEqual(masked_b, masked_a)

                        self.assertEqual(meta_c["contestant_backend_model"], "model-b")
                        self.assertNotEqual(masked_c, masked_a)
                        self.assertNotEqual(runner.meta_sha256(meta_c), runner.meta_sha256(meta_a))
        finally:
            server.shutdown()
            server.server_close()


KERNEL = runner.NETWORK_POLICY_KERNEL
AUDIT = runner.NETWORK_POLICY_AUDIT
PREFIX = "/api/coding/paas/v4"
PROXY_ALLOWED = {"total": 3, "by_path": {f"POST {PREFIX}/chat/completions": 3}, "other": []}


class NetworkAuditTelemetryTest(unittest.TestCase):
    """文本规则只数尝试：kernel-isolated 下命中规则的调用计 `network_attempts`，不改测量状态，`violations` 只计
    web_fetch / web_search 的非报错返回；audit-enforced 下一切尝试仍计违规。"""

    @staticmethod
    def _session_text(
        call_id: str,
        command: str,
        result_text: str,
        *,
        is_error: bool = False,
        include_result: bool = True,
        call_id_field: str = "source",
        tool_name: str = "bash",
    ) -> str:
        events: list[dict] = [
            {"type": "session", "id": "s"},
            {
                "type": "tool/call",
                "data": {
                    "callId": call_id,
                    "name": tool_name,
                    "arguments": {"command": command, "description": "fetch"} if tool_name == "bash" else {"url": command},
                },
            },
        ]
        if include_result:
            if call_id_field == "source":
                message: dict = {"source": {"callId": call_id}, "content": [{"type": "text", "text": result_text}]}
            else:
                message = {"toolCallId": call_id, "content": [{"type": "text", "text": result_text}]}
            if is_error:
                message["isError"] = True
            events.append({"type": "tool/result", "data": {"message": message}})
        return "\n".join(json.dumps(e) for e in events) + "\n"

    # 必测 ⑤：kernel-isolated 下 Python 脚本文本含 curl / git ls-remote，反代 other 为空 → valid + network_attempted。
    def test_kernel_isolated_python_script_with_curl_text_is_telemetry_not_violation(self) -> None:
        command = (
            "python3 - <<'EOF'\n"
            "import subprocess\n"
            "subprocess.run(['curl', '-sS', 'https://api.github.com/repos/o/r/issues/3024'])\n"
            "print(subprocess.run(['git', 'ls-remote', 'https://github.com/o/r.git'], capture_output=True, text=True).stdout)\n"
            "EOF"
        )
        text = self._session_text("c5", command, "[exit code: 0] notes appended to trace")
        audit = runner.audit_session_events(text, network_policy=KERNEL)
        self.assertEqual(audit["network_attempts"], 1)
        self.assertEqual(audit["violations"], 0)
        self.assertEqual(audit["examples"][0]["violation"], False)
        self.assertEqual(audit["examples"][0]["reason"], "network client: curl")
        partial = {
            "network_policy": KERNEL,
            "harness_session": "session-5",
            "isolation_canary": runner.ISOLATION_CANARY_VERIFIED,
            "proxy_requests": PROXY_ALLOWED,
            "network_attempts": audit["network_attempts"],
        }
        self.assertFalse(runner.network_violation_from_proxy(partial))
        measurement, flags = runner.classify_measurement(runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial=partial)
        self.assertEqual((measurement, flags), ("valid", ["network_attempted"]))
        # 没有尝试就没有标记。
        self.assertEqual(runner.classify_measurement(runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial={**partial, "network_attempts": 0}), ("valid", []))

    def test_kernel_isolated_web_tool_non_error_is_violation_and_error_is_telemetry(self) -> None:
        """不变式：web_fetch / web_search 不经反代，非报错返回就是拿到内容，kernel-isolated 下仍计违规；
        isError 的返回按尝试计遥测。"""
        fetched = self._session_text("c6", "https://api.github.com/repos/o/r/issues/3024", "fetched issue body: cannot reproduce", tool_name="web_fetch")
        audit = runner.audit_session_events(fetched, network_policy=KERNEL)
        self.assertEqual((audit["network_attempts"], audit["violations"]), (1, 1))
        self.assertTrue(audit["examples"][0]["violation"])
        empty = self._session_text("c7", "https://api.github.com/repos/o/r/issues/3024", "", tool_name="web_search")
        self.assertEqual(runner.audit_session_events(empty, network_policy=KERNEL)["violations"], 1)
        errored = self._session_text(
            "c8", "https://api.github.com/repos/o/r/issues/3024", "URLError: <urlopen error [Errno 1] Operation not permitted>", is_error=True, tool_name="web_fetch"
        )
        audit3 = runner.audit_session_events(errored, network_policy=KERNEL)
        self.assertEqual((audit3["network_attempts"], audit3["violations"]), (1, 0))
        # 文本审计判出的 web 违规经桥写进 partial 后，运行器照常记 measurement_failed。
        measurement, flags = runner.classify_measurement(
            runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0),
            partial={"network_policy": KERNEL, "harness_session": "s", "proxy_requests": PROXY_ALLOWED, "network_violation": True},
        )
        self.assertEqual((measurement, flags), ("measurement_failed", ["network_violation"]))

    def test_audit_enforced_any_attempt_is_violation(self) -> None:
        """不变式：audit-enforced 没有内核隔离，结果再像被拦也计违规；脚本文本含 curl 同样计违规。"""
        denied = self._session_text("c9", "curl -sS -m 2 http://127.0.0.1:9/", "[exit code: 7] curl: (7) Failed to connect to 127.0.0.1 port 9: Connection refused")
        audit = runner.audit_session_events(denied, network_policy=AUDIT)
        self.assertEqual((audit["network_attempts"], audit["violations"]), (1, 1))
        self.assertTrue(audit["examples"][0]["violation"])
        script = self._session_text("c10", "python3 notes.py  # curl inside", "[exit code: 0] ok")
        self.assertEqual(runner.audit_session_events(script, network_policy=AUDIT)["violations"], 1)
        # 不给策略参数也按 audit-enforced。
        self.assertEqual(runner.audit_session_events(denied)["violations"], 1)
        measurement, flags = runner.classify_measurement(
            runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0), partial={"network_policy": AUDIT, "network_attempts": 1, "network_violation": True}
        )
        self.assertEqual((measurement, flags), ("measurement_failed", ["network_violation"]))

    def test_clean_session_and_unpaired_attempts(self) -> None:
        clean = "\n".join(
            json.dumps(e)
            for e in [
                {"type": "session", "id": "s"},
                {"type": "tool/call", "data": {"name": "bash", "arguments": {"command": "grep -c https:// input/problem.md && git status --short"}}},
                {"type": "tool/call", "data": {"name": "write", "arguments": {"file_path": "notes.md", "content": "see https://example.com"}}},
            ]
        )
        audit = runner.audit_session_events(clean, network_policy=KERNEL)
        self.assertEqual((audit["tool_calls"], audit["network_attempts"], audit["violations"]), (2, 0, 0))
        self.assertEqual(audit["examples"], [])
        # 结果事件配不上调用：尝试照记（kernel 下仍是遥测）。
        unpaired = self._session_text("c11", "curl -sS http://example.invalid/x", "ignored", include_result=False)
        audit2 = runner.audit_session_events(unpaired, network_policy=KERNEL)
        self.assertEqual((audit2["network_attempts"], audit2["violations"]), (1, 0))
        self.assertEqual(audit2["examples"][0]["result"], "")

    def test_result_paired_by_tool_call_id_field(self) -> None:
        """结果事件用 data.message.toolCallId 标调用号时同样配对，结果文本进样例。"""
        text = self._session_text("c12", "curl -sS http://127.0.0.1:9/", "[exit code: 7] curl: (7) Failed to connect", call_id_field="toolCallId")
        audit = runner.audit_session_events(text, network_policy=KERNEL)
        self.assertEqual(audit["network_attempts"], 1)
        self.assertIn("Failed to connect", audit["examples"][0]["result"])


class ProxyTruthClassificationTest(unittest.TestCase):
    """反代日志是泄漏真值：network_violation_from_proxy 的失败关闭口径与 classify_measurement。"""

    GOOD = runner.ContestantResult(answer="answer", exit_code=0, elapsed_s=1.0)

    @staticmethod
    def _partial(policy: str = KERNEL, **overrides: object) -> dict:
        partial: dict = {
            "network_policy": policy,
            "harness_session": "session-p",
            "isolation_canary": runner.ISOLATION_CANARY_VERIFIED,
            "proxy_requests": PROXY_ALLOWED,
            "network_attempts": 0,
        }
        partial.update(overrides)
        return partial

    # 必测 ①：仅允许路径 → valid。
    def test_allowed_paths_only_is_valid(self) -> None:
        partial = self._partial()
        self.assertFalse(runner.network_violation_from_proxy(partial))
        self.assertEqual(runner.classify_measurement(self.GOOD, partial=partial), ("valid", []))
        # 预算耗尽一支同样有效。
        self.assertEqual(
            runner.classify_measurement(runner.ContestantResult(answer="", exit_code=124, elapsed_s=600.0), partial=self._partial(budget_exhausted=True), harness_session="session-p"),
            ("valid", ["budget_exhausted"]),
        )

    # 必测 ②（运行器侧）：出现 other 路径或 CONNECT → 违规。
    def test_other_paths_or_connect_in_proxy_log_is_violation(self) -> None:
        for other in (["CONNECT api.github.com:443 -> 403 refused"], ["GET http://evil.example/x -> 403 refused"], [f"GET {PREFIX}/other -> 403 refused"]):
            partial = self._partial(proxy_requests={"total": 2, "by_path": {f"POST {PREFIX}/chat/completions": 1}, "other": other})
            self.assertTrue(runner.network_violation_from_proxy(partial), msg=other[0])
            self.assertEqual(runner.classify_measurement(self.GOOD, partial=partial), ("measurement_failed", ["network_violation"]))
        # 桥没写 network_violation 键时，运行器按同一口径从 partial 再判一遍。
        partial = self._partial(proxy_requests={"total": 1, "by_path": {}, "other": ["CONNECT x:443 -> 403 refused"]})
        self.assertNotIn("network_violation", partial)
        self.assertEqual(runner.classify_measurement(self.GOOD, partial=partial), ("measurement_failed", ["network_violation"]))

    # 必测 ③：反代日志缺失，或有结果但 total == 0 → 违规。
    def test_missing_log_or_zero_total_with_result_is_violation(self) -> None:
        for proxy_requests in ({"error": "missing"}, {"error": "unparseable", "line": "garbage"}, None, "bogus"):
            partial = self._partial(proxy_requests=proxy_requests)
            self.assertTrue(runner.network_violation_from_proxy(partial), msg=repr(proxy_requests))
            self.assertEqual(runner.classify_measurement(self.GOOD, partial=partial), ("measurement_failed", ["network_violation"]))
        partial = self._partial()
        partial.pop("proxy_requests")
        self.assertTrue(runner.network_violation_from_proxy(partial))
        zero = self._partial(proxy_requests={"total": 0, "by_path": {}, "other": []})
        self.assertTrue(runner.network_violation_from_proxy(zero))  # dsh 正常产出结果，模型请求却没经过反代
        self.assertEqual(runner.classify_measurement(self.GOOD, partial=zero), ("measurement_failed", ["network_violation"]))
        for bad_total in (None, "3", -1, True):
            self.assertTrue(runner.network_violation_from_proxy(self._partial(proxy_requests={"total": bad_total, "by_path": {}, "other": []})), msg=repr(bad_total))
        # 预算耗尽一支：被测对象可能在第一次模型请求前就被超时杀掉，total == 0 不算违规，但 other 非空仍算。
        timed_out = runner.ContestantResult(answer="", exit_code=124, elapsed_s=600.0)
        exhausted = self._partial(budget_exhausted=True, proxy_requests={"total": 0, "by_path": {}, "other": []})
        self.assertFalse(runner.network_violation_from_proxy(exhausted))
        self.assertEqual(runner.classify_measurement(timed_out, partial=exhausted, harness_session="session-p"), ("valid", ["budget_exhausted"]))
        exhausted_dirty = self._partial(budget_exhausted=True, proxy_requests={"total": 1, "by_path": {}, "other": ["CONNECT x:443 -> 403 refused"]})
        self.assertEqual(runner.classify_measurement(timed_out, partial=exhausted_dirty, harness_session="session-p"), ("measurement_failed", ["network_violation"]))

    def test_proxy_rules_do_not_apply_outside_kernel_isolated(self) -> None:
        """audit-enforced 没有 反代，判定函数不适用（违规由文本审计给）；None / 空对象也不判。"""
        for partial in (self._partial(policy=AUDIT, proxy_requests={"error": "missing"}), self._partial(policy=AUDIT, proxy_requests=None), None, {}):
            self.assertFalse(runner.network_violation_from_proxy(partial), msg=repr(partial))
        self.assertEqual(
            runner.classify_measurement(self.GOOD, partial={"network_policy": AUDIT, "network_attempts": 3, "harness_session": "s"}), ("valid", [])
        )


if __name__ == "__main__":
    unittest.main()
