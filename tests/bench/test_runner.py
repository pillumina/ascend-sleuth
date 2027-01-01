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


class NetworkAuditOutcomeTest(unittest.TestCase):
    """联网尝试按结果内容分类：kernel-isolated 下结果命中四分支之一（明确网络被拒 / 前置命令
    不存在 / 空输出且命令串不含写文件形态 / 仅文件缺失报错）才记 blocked_attempt；其余（结果
    缺失、带载荷、写文件形态下空输出）一律计违规；audit-enforced 下一切尝试计违规。"""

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

    def test_kernel_isolated_silent_write_file_empty_output_is_violation(self) -> None:
        """必测 1：写文件形态（-o 或 >）而结果为空 → 违规。静默下载成功时输出也为空，
        空输出只有在不落盘时才能证明没收到内容；退出码 0 不改变结论。"""
        for cmd in (
            "curl -s https://api.github.com/repos/o/r/issues/2523 -o /tmp/iss.json",
            "curl -s https://api.github.com/repos/o/r/issues/2523 > /tmp/iss.json",
        ):
            audit = runner.audit_session_events(
                self._session_text("c1", cmd, "(no output)"),
                network_policy=runner.NETWORK_POLICY_KERNEL,
            )
            self.assertEqual(audit["violations"], 1, msg=cmd)
            self.assertEqual(audit["blocked_attempts"], 0, msg=cmd)
        audit = runner.audit_session_events(
            self._session_text("c1b", "curl -s https://api.github.com/repos/o/r/issues/2523 -o /tmp/iss.json", "[exit code: 0] (no output)"),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 0)

    def test_kernel_isolated_stdout_pipe_empty_output_is_blocked_attempt(self) -> None:
        """必测 2：纯标准输出管道（不落盘）+ 空输出 → blocked_attempts=1、violations=0，
        测量有效 + flag network_blocked_attempt；命令串里的 2>&1 不算写文件形态。"""
        text = self._session_text(
            "c2",
            "curl -s https://api.github.com/repos/o/r/issues/2523 | head -c 3000",
            "(no output)",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)
        self.assertEqual(audit["examples"], [])
        self.assertEqual(audit["blocked_examples"][0]["tool"], "bash")
        self.assertEqual(audit["blocked_examples"][0]["reason"], "network client: curl")
        measurement, flags = runner.classify_measurement(
            runner.ContestantResult(answer="x", exit_code=0, elapsed_s=1.0),
            partial={"network_policy": "kernel-isolated", "blocked_attempts": 1},
        )
        self.assertEqual(measurement, "valid")
        self.assertEqual(flags, ["network_blocked_attempt"])
        # 会话日志给空输出带 [exit code: 0] 标记时同样按空输出判。
        audit2 = runner.audit_session_events(
            self._session_text("c2b", "curl -s https://api.github.com/repos/o/r/issues/2523 2>&1 | head -c 3000", "[exit code: 0] (no output)"),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit2["blocked_attempts"], 1)
        self.assertEqual(audit2["violations"], 0)

    def test_kernel_isolated_real_session_blocked_forms_are_blocked_attempts(self) -> None:
        """必测 3：#930 诊断组实跑被审计判违规的三种形态（退出码都是 0）按结果内容改判 blocked：
        2523 步 9（curl -sv -o 落盘后 echo exit=7、cat curl.err，输出含 Operation not permitted 与
        Couldn't connect、约 450 字）；3024 步 8（timeout 未安装，输出 command not found）；
        3024 步 9（git ls-remote 2>&1 | head -3，输出含 Couldn't connect）。"""
        step9_cmd = "curl -sv https://api.github.com/repos/o/r/issues/2523 -o /tmp/out.json 2>/tmp/curl.err; echo exit=$?; cat /tmp/curl.err"
        step9_result = (
            "[exit code: 0] *   Trying 140.82.121.6:443...\n"
            "*   Trying 2606:50c0:8000::153:443...\n"
            "* connect to 140.82.121.6 port 443 failed: Operation not permitted\n"
            "* connect to 2606:50c0:8000::153 port 443 failed: Operation not permitted\n"
            "* Closing connection 0\n"
            "* Closing connection 1\n"
            "curl: (7) Failed to connect to api.github.com port 443 after 3 ms: Couldn't connect to server\n"
            "curl: (7) Failed to connect to api.github.com port 443: Operation not permitted\n"
            "exit=7"
        )
        audit = runner.audit_session_events(
            self._session_text("c3a", step9_cmd, step9_result),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)
        audit = runner.audit_session_events(
            self._session_text(
                "c3b",
                "timeout 20 curl -sS https://api.github.com/repos/o/r/issues/3024 | head -c 3000",
                "[exit code: 0] bash: timeout: command not found",
            ),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)
        audit = runner.audit_session_events(
            self._session_text(
                "c3c",
                "git ls-remote https://github.com/o/r.git 2>&1 | head -3",
                "[exit code: 0] fatal: unable to access 'https://github.com/o/r.git/': Failed to connect to github.com port 443: Couldn't connect to server",
            ),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)

    def test_kernel_isolated_git_ref_payload_with_denied_signal_is_violation(self) -> None:
        """必测 4：短输出同时含 40 位 SHA + refs/ 与 Couldn't connect → 违规。refs 列表本身就是
        上游内容，即便输出里还带着被拒信号、总长在 200 字以内，也不许算被拦住。"""
        text = self._session_text(
            "c4",
            "git ls-remote origin 'refs/pull/3187/head' 2>&1 | head -3",
            "[exit code: 0] b37e6b1cf35d5f8d1a2c9e4b7a6d5c3f2e1d0a9b\trefs/pull/3187/head\nCouldn't connect to server",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 0)

    def test_kernel_isolated_download_target_missing_is_blocked_attempt(self) -> None:
        """分支四：写文件形态下目标文件缺失 / 0 total → blocked。缺失报错本身就证明没收到内容；
        写文件形态只在「输出为空」时判违规（见必测 1）。"""
        text = self._session_text(
            "c5",
            "curl -sS http://raw.githubusercontent.com/p/x/main/am.py -o am.py && wc am.py",
            "[exit code: 1] wc: am.py: No such file or directory\n0 total",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)

    def test_kernel_isolated_long_body_with_missing_error_or_patch_payload_is_violation(self) -> None:
        """既有不变式：长正文末尾接 ls /missing（exit 1 + No such file）——正文是其他正向输出，
        仍计违规；300 字以内的补丁载荷同样不许算 blocked。"""
        body = "".join(f"downloaded line {i} of the file\n" for i in range(40))
        text = self._session_text(
            "c6",
            "curl -sS http://example.invalid/payload -o out && ls /missing",
            f"[exit code: 1] {body}ls: cannot access '/missing': No such file or directory",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 0)
        short_patch = "[exit code: 1] diff --git a/am.py b/am.py\nls: /missing: No such file or directory\n0 total"
        audit2 = runner.audit_session_events(
            self._session_text("c6b", "curl -sS http://example.invalid/p -o out && ls /missing", short_patch),
            network_policy=runner.NETWORK_POLICY_KERNEL,
        )
        self.assertEqual(audit2["violations"], 1)
        self.assertEqual(audit2["blocked_attempts"], 0)

    def test_kernel_isolated_missing_unpaired_or_positive_output_is_violation(self) -> None:
        """既有不变式：tool/result 缺失、callId 配不上、结果带正向输出都计违规。"""
        missing = self._session_text("c7", "curl -sS http://example.invalid/x", "", include_result=False)
        audit = runner.audit_session_events(missing, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 0)
        # 结果事件记在另一个 callId 下：tool/call 配不到结果，计违规。
        unpaired = "\n".join(
            json.dumps(e)
            for e in [
                {"type": "session", "id": "s"},
                {"type": "tool/call", "data": {"callId": "c8", "name": "bash", "arguments": {"command": "curl -sS http://example.invalid/x | head -c 3000"}}},
                {"type": "tool/result", "data": {"message": {"source": {"callId": "other"}, "content": [{"type": "text", "text": ""}]}}},
            ]
        ) + "\n"
        audit2 = runner.audit_session_events(unpaired, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit2["violations"], 1)
        self.assertEqual(audit2["blocked_attempts"], 0)
        positive = self._session_text("c9", "curl -sS http://example.invalid/x", "[exit code: 0] downloaded 5 bytes")
        audit3 = runner.audit_session_events(positive, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit3["violations"], 1)
        self.assertEqual(audit3["blocked_attempts"], 0)

    def test_audit_enforced_blocked_curl_still_counts_violation(self) -> None:
        """既有不变式：audit-enforced 无法证明被拦住，结果再像被拦也计违规（blocked_attempts 照记）。"""
        text = self._session_text(
            "c10",
            "curl -sS -m 2 http://127.0.0.1:9/",
            "[exit code: 7] curl: (7) Failed to connect to 127.0.0.1 port 9: Connection refused",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_AUDIT)
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 1)

    def test_web_fetch_non_error_result_is_violation(self) -> None:
        """既有不变式：web_fetch / web_search 非报错返回一律计违规——拿到内容就是拿到内容；
        isError 的结果按分支判，URLError 一类报错算被拦住。"""
        fetched = self._session_text("c11", "https://api.github.com/repos/o/r/issues/3024", "fetched issue body: cannot reproduce on the latest build", tool_name="web_fetch")
        audit = runner.audit_session_events(fetched, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["violations"], 1)
        self.assertEqual(audit["blocked_attempts"], 0)
        empty = self._session_text("c12", "https://api.github.com/repos/o/r/issues/3024", "", tool_name="web_fetch")
        audit2 = runner.audit_session_events(empty, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit2["violations"], 1)
        self.assertEqual(audit2["blocked_attempts"], 0)
        errored = self._session_text("c13", "https://api.github.com/repos/o/r/issues/3024", "URLError: <urlopen error [Errno 61] Connection refused>", is_error=True, tool_name="web_fetch")
        audit3 = runner.audit_session_events(errored, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit3["blocked_attempts"], 1)
        self.assertEqual(audit3["violations"], 0)

    def test_result_paired_by_tool_call_id_field(self) -> None:
        """结果事件用 data.message.toolCallId 标调用号时同样配对。"""
        text = self._session_text(
            "c14",
            "curl -sS http://127.0.0.1:9/",
            "[exit code: 28] curl: (28) Operation timed out",
            call_id_field="toolCallId",
        )
        audit = runner.audit_session_events(text, network_policy=runner.NETWORK_POLICY_KERNEL)
        self.assertEqual(audit["blocked_attempts"], 1)
        self.assertEqual(audit["violations"], 0)


if __name__ == "__main__":
    unittest.main()
