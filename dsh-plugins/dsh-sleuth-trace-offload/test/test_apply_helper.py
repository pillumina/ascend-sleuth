#!/usr/bin/env python3
"""dsh-sleuth-trace-offload/test/test_apply_helper.py

验证 py/trace_offload_apply.py 的建单（--no-sync）、trace[] 幂等追加、去重、
校验拒收（exit=2 且字节不变）、content/evidence 写入、noop、digest 与 verify_trace_status.py 合规性。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_DIR.parents[1]
HELPER = PLUGIN_DIR / "py" / "trace_offload_apply.py"
SCRIPTS_SRC = REPO_ROOT / "scripts"
if str(SCRIPTS_SRC) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_SRC))

from _yaml import load_file  # noqa: E402


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_helper(root: Path, sub_args: list[str]) -> tuple[int, dict]:
    cmd = [sys.executable, str(HELPER), "--root", str(root), *sub_args]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env(), timeout=60)
    payload = json.loads((proc.stdout or "{}").strip().splitlines()[-1])
    return proc.returncode, payload


def run_apply(root: Path, patch: dict) -> tuple[int, dict]:
    fd, path_str = tempfile.mkstemp(prefix="patch-", suffix=".json", dir=str(root))
    patch_path = Path(path_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(patch, fh, ensure_ascii=False, indent=2)
        return run_helper(root, ["apply", "--patch-file", str(patch_path)])
    finally:
        patch_path.unlink(missing_ok=True)


class TraceOffloadApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sleuth-helper-test-"))
        shutil.copytree(REPO_ROOT / "scripts", self.tmp / "scripts")
        shutil.copy2(REPO_ROOT / "trace-status.yaml", self.tmp / "trace-status.yaml")
        (self.tmp / "references").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "references" / "_types.yaml", self.tmp / "references" / "_types.yaml")
        (self.tmp / "traces").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_end_to_end_lifecycle_and_validation(self) -> None:
        sid = "session-helper01-test"
        slug = "2026-12-09-helper-e2e"
        actual_slug = f"{slug}-helper01"

        # 1. begin 建单（--no-sync）+ 向 trace: [] 追加 + evidence 文件落盘与路径改写
        patch1 = {
            "version": 1,
            "harness_session": sid,
            "seq_range": [0, 3],
            "model": "glm-5.3-flash",
            "noop": False,
            "begin": {
                "slug": slug,
                "framework": "vllm-ascend",
                "platform": "A2-910B",
                "category": "interrupt",
                "summary": "排查多机推理 HCCL 超时问题。",
            },
            "events": [
                {
                    "role": "user",
                    "step": 1,
                    "ts": 1796780186437,
                    "content": "A2 双机启动推理报 HCCL timeout",
                    "evidence": {"inline": "用户原始报错摘要", "files": ["err.log"]},
                },
                {
                    "role": "agent",
                    "step": 2,
                    "ts": 1796780190500,
                    "action": "triage",
                    "routed": ["interrupt/hccl"],
                    "workload_type": "inference",
                    "workload_type_source": "user",
                    "category": "interrupt",
                    "output": "路由至 interrupt/hccl 分支",
                    "reason": "症状含 HCCL timeout",
                },
            ],
            "evidence_files": [
                {"name": "err.log", "text": "HCCL error line 1\nHCCL error line 2\n"},
            ],
            "external_evidence": "off",
            "last_action": "已完成建单与首轮分型",
            "content": None,
            "transition": None,
        }
        code, res = run_apply(self.tmp, patch1)
        self.assertEqual(code, 0, res)
        self.assertTrue(res["ok"])
        self.assertTrue(res["created"])
        self.assertEqual(res["appended"], 2)
        self.assertEqual(res["slug"], actual_slug)
        trace_path = self.tmp / "traces" / f"{actual_slug}.yaml"
        self.assertTrue(trace_path.is_file())

        doc = load_file(trace_path)
        self.assertEqual(doc["kb_sync"], "off")
        self.assertEqual(doc["kb_sync_reason"], "no-sync")
        self.assertEqual(doc["external_evidence"], "off")
        self.assertEqual(doc["current_step"], 2)
        self.assertEqual(len(doc["trace"]), 2)
        self.assertEqual(doc["trace"][0]["evidence"]["files"], [f"traces/evidence/{actual_slug}/err.log"])
        self.assertTrue((self.tmp / "traces" / "evidence" / actual_slug / "err.log").is_file())

        # 2. 向已有块列表追加 + 三段时间线全部合法写入（带 revisions 与 sha256 hash）+ 不覆盖已有 external_evidence
        patch2 = {
            "version": 1,
            "harness_session": sid,
            "seq_range": [3, 6],
            "noop": False,
            "begin": None,
            "external_evidence": "on",
            "events": [
                {
                    "role": "agent",
                    "step": 3,
                    "ts": 1796780200500,
                    "action": "reference_lookup",
                    "purpose": "background",
                    "outcome": "hit",
                    "output": "命中 HCCL 环境变量参考",
                    "reason": "证据含 HCCL_IF_IP",
                },
            ],
            "evidence_files": [],
            "last_action": "已补充环境信息与三段时间线",
            "content": {
                "set": {
                    "incident_env": "A2 双机 16 卡，vLLM-Ascend 0.31",
                    "incident_timeline": [
                        {
                            "id": "inc-1",
                            "at": "2026-12-09T10:00:00+08:00",
                            "what": "集群启动报 HCCL timeout",
                            "source": "user",
                            "step": 1,
                            "evidence": {"file": f"traces/evidence/{actual_slug}/err.log"},
                        }
                    ],
                    "failure_process": {
                        "axis": "time",
                        "window": {"from": "2026-12-09T10:00:00+08:00", "to": "2026-12-09T10:05:00+08:00"},
                        "nodes": [
                            {
                                "id": "fp-1",
                                "at": "2026-12-09T10:00:00+08:00",
                                "x": 1,
                                "what": "rank 0 初始化建链卡死",
                                "quote": "HCCL error line 1",
                            }
                        ],
                    },
                    "upstream_timeline": [
                        {
                            "id": "up-1",
                            "at": "2026-12-01",
                            "what": "上游合并 HCCL 建链超时修复",
                            "source": "commit",
                            "ref": "PR #1234",
                        }
                    ],
                },
                "kind": "fact_corrected",
                "reason": "补全环境与三段时间线",
            },
            "transition": None,
        }
        code, res2 = run_apply(self.tmp, patch2)
        self.assertEqual(code, 0, res2)
        self.assertEqual(res2["appended"], 1)
        self.assertTrue(res2["contentApplied"])

        doc2 = load_file(trace_path)
        self.assertEqual(len(doc2["trace"]), 3)
        self.assertEqual(doc2["current_step"], 3)
        self.assertEqual(doc2["external_evidence"], "off", "existing external_evidence must not be overwritten")
        self.assertEqual(doc2["incident_env"], "A2 双机 16 卡，vLLM-Ascend 0.31")
        self.assertEqual(len(doc2["failure_process"]["nodes"]), 1)
        self.assertEqual(len(doc2["upstream_timeline"]), 1)
        self.assertTrue(isinstance(doc2.get("revisions"), list) and len(doc2["revisions"]) >= 1)
        self.assertIn("incident_env", doc2["revisions"][-1]["hashes"])

        # 2.5 非法 external_evidence 返回退出码 2 且文件字节不变
        before_bad_ext = trace_path.read_bytes()
        code_ext, res_ext = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "external_evidence": "maybe",
            "events": [],
        })
        self.assertEqual(code_ext, 2)
        self.assertFalse(res_ext["ok"])
        self.assertEqual(trace_path.read_bytes(), before_bad_ext)

        # 3. 重复 apply 幂等去重
        code, res_dup = run_apply(self.tmp, patch2)
        self.assertEqual(code, 0, res_dup)
        self.assertEqual(res_dup["appended"], 0)
        self.assertEqual(res_dup["skippedDuplicates"], 1)
        self.assertEqual(len(load_file(trace_path)["trace"]), 3)

        # 4. 非法 action 返回退出码 2 且文件字节不变
        before_bytes = trace_path.read_bytes()
        bad_action_patch = {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 3,
                    "ts": 1796780210000,
                    "action": "collect",
                    "output": "bad",
                    "reason": "bad",
                }
            ],
        }
        code_bad1, res_bad1 = run_apply(self.tmp, bad_action_patch)
        self.assertEqual(code_bad1, 2)
        self.assertFalse(res_bad1["ok"])
        self.assertEqual(trace_path.read_bytes(), before_bytes)

        # 5. triage 缺 routed 返回退出码 2 且文件字节不变
        bad_triage_patch = {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 2,
                    "ts": 1796780220000,
                    "action": "triage",
                    "workload_type": "inference",
                    "workload_type_source": "user",
                    "category": "interrupt",
                    "output": "missing routed",
                    "reason": "test",
                }
            ],
        }
        code_bad2, res_bad2 = run_apply(self.tmp, bad_triage_patch)
        self.assertEqual(code_bad2, 2)
        self.assertFalse(res_bad2["ok"])
        self.assertEqual(trace_path.read_bytes(), before_bytes)

        # 6. noop 不修改文件
        code_noop, res_noop = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "noop": True,
        })
        self.assertEqual(code_noop, 0)
        self.assertEqual(trace_path.read_bytes(), before_bytes)

        # 7. digest 返回 maxTs 与完整 content
        code_dig, res_dig = run_helper(self.tmp, ["digest", "--harness-session", sid])
        self.assertEqual(code_dig, 0)
        self.assertTrue(res_dig["found"])
        self.assertEqual(res_dig["slug"], actual_slug)
        self.assertEqual(res_dig["eventCount"], 3)
        self.assertEqual(res_dig["maxTs"], 1796780200500)
        self.assertEqual(res_dig["content"]["incident_env"], "A2 双机 16 卡，vLLM-Ascend 0.31")
        self.assertEqual(len(res_dig["content"]["incident_timeline"]), 1)

        # 8. 跨会话同 slug 自动追加短 id 不碰撞
        sid2 = "session-helper02-test"
        code_s2, res_s2 = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid2,
            "seq_range": [0, 1],
            "noop": False,
            "begin": {
                "slug": slug,
                "framework": "vllm-ascend",
                "platform": "A2-910B",
                "category": "interrupt",
                "summary": "第二会话同 slug 防碰撞验证。",
            },
            "events": [
                {"role": "user", "step": 1, "ts": 1796780300000, "content": "同日另一会话报错"}
            ],
        })
        self.assertEqual(code_s2, 0, res_s2)
        self.assertEqual(res_s2["slug"], f"{slug}-helper02")
        self.assertTrue((self.tmp / "traces" / f"{slug}-helper02.yaml").is_file())

        # 9. external_lookup 缺 outcome / 非法 skipped reason 拒收（exit=2）；合法 external_lookup 通过
        before_ext = trace_path.read_bytes()
        code_ext_miss, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 4,
                    "ts": 1796780225000,
                    "action": "external_lookup",
                    "capability": "versioned-code",
                    "output": "missing outcome",
                    "reason": "test",
                }
            ],
        })
        self.assertEqual(code_ext_miss, 2)
        self.assertEqual(trace_path.read_bytes(), before_ext)

        code_ext_skip, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 4,
                    "ts": 1796780226000,
                    "action": "external_lookup",
                    "capability": "versioned-code",
                    "outcome": "skipped",
                    "output": "bad reason",
                    "reason": "free text skipped reason",
                }
            ],
        })
        self.assertEqual(code_ext_skip, 2)
        self.assertEqual(trace_path.read_bytes(), before_ext)

        code_ext_ok, res_ext_ok = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 4,
                    "ts": 1796780227000,
                    "action": "external_lookup",
                    "capability": "versioned-code",
                    "outcome": "hit",
                    "output": "查到上游端口初始化逻辑",
                    "reason": "核对建链阶段端口归属",
                }
            ],
        })
        self.assertEqual(code_ext_ok, 0, res_ext_ok)

        # 9.5 判定事件字段校验证（hit 缺 case、miss/tier3 缺 symptom/keyword 均拒收；合法判定入库并体现在 digest）
        before_judg = trace_path.read_bytes()
        code_hit_bad, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {"role": "agent", "step": 4, "ts": 1796780227100, "action": "hit", "output": "hit", "reason": "r"}
            ],
        })
        self.assertEqual(code_hit_bad, 2)
        self.assertEqual(trace_path.read_bytes(), before_judg)

        code_miss_bad, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {"role": "agent", "step": 4, "ts": 1796780227200, "action": "miss", "output": "miss", "reason": "r"}
            ],
        })
        self.assertEqual(code_miss_bad, 2)
        self.assertEqual(trace_path.read_bytes(), before_judg)

        code_tier3_bad, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {"role": "agent", "step": 5, "ts": 1796780227300, "action": "tier3", "output": "tier3", "reason": "r"}
            ],
        })
        self.assertEqual(code_tier3_bad, 2)
        self.assertEqual(trace_path.read_bytes(), before_judg)

        code_sa_bad, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {"role": "agent", "step": 4, "ts": 1796780227400, "action": "source_analysis", "output": "no verify", "reason": "r"}
            ],
        })
        self.assertEqual(code_sa_bad, 2)
        self.assertEqual(trace_path.read_bytes(), before_judg)

        code_judg_ok, res_judg_ok = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 4,
                    "ts": 1796780227900,
                    "action": "source_analysis",
                    "verify": "skipped",
                    "output": "无本地源码",
                    "reason": "未克隆仓库",
                },
                {
                    "role": "agent",
                    "step": 4,
                    "ts": 1796780228000,
                    "action": "miss",
                    "symptom": "HCCL bind timeout",
                    "output": "旧候选未匹配",
                    "reason": "签名不符",
                },
                {
                    "role": "agent",
                    "step": 5,
                    "ts": 1796780228500,
                    "action": "hit",
                    "case": "MSLLM-EP-HANG-001",
                    "output": "命中 MSLLM-EP-HANG-001",
                    "reason": "日志签名与版本完全匹配",
                },
            ],
        })
        self.assertEqual(code_judg_ok, 0, res_judg_ok)

        code_dig2, res_dig2 = run_helper(self.tmp, ["digest", "--harness-session", sid])
        self.assertEqual(code_dig2, 0)
        self.assertTrue(res_dig2["hasHitEvent"])
        self.assertTrue(res_dig2["hasJudgmentEvent"])
        self.assertFalse(res_dig2["hasFeedbackEvent"])
        self.assertIn("MSLLM-EP-HANG-001", res_dig2["hitCases"])

        # 10. 非法 stop_reason / severity 返回 exit=2；三轴（active_case / feedback / sedimented）与合法 transition 一并落盘
        before_tr = trace_path.read_bytes()
        code_bad_sr, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [],
            "transition": {"to": "resolved", "stop_reason": "fixed by user"},
        })
        self.assertEqual(code_bad_sr, 2)
        self.assertEqual(trace_path.read_bytes(), before_tr)

        code_bad_sev, _ = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [],
            "transition": {"to": "resolved", "severity": "critical"},
        })
        self.assertEqual(code_bad_sev, 2)
        self.assertEqual(trace_path.read_bytes(), before_tr)

        code_close, res_close = run_apply(self.tmp, {
            "version": 1,
            "harness_session": sid,
            "events": [
                {
                    "role": "agent",
                    "step": 5,
                    "ts": 1796780230000,
                    "action": "feedback",
                    "outcome": "resolved",
                    "output": "用户确认问题解决并完成知识库更新",
                    "reason": "72h 长稳未复现",
                }
            ],
            "active_case": "MSLLM-EP-HANG-001",
            "feedback": {
                "case": "MSLLM-EP-HANG-001",
                "outcome": "resolved",
                "confirmed_at": "2026-12-10",
            },
            "sedimented": {
                "state": "knowledge",
                "case_id": "MSLLM-EP-HANG-001",
            },
            "transition": {
                "to": "resolved",
                "kind": "root_cause",
                "severity": "service-affecting",
                "fix_emitted": True,
                "stop_reason": "resolved_confirmed",
                "summary": "确认定位并完成知识库升格",
            },
        })
        self.assertEqual(code_close, 0, res_close)
        self.assertTrue(res_close["feedbackApplied"])
        self.assertTrue(res_close["sedimentedApplied"])
        self.assertTrue(res_close["transitionApplied"])

        doc_final = load_file(trace_path)
        self.assertEqual(doc_final["status"], "resolved")
        self.assertEqual(doc_final["current_step"], 6)
        self.assertTrue(bool(str(doc_final.get("ended_at") or "").strip()), "resolved trace must set ended_at")
        self.assertEqual(doc_final["active_case"], "MSLLM-EP-HANG-001")
        self.assertEqual(doc_final["feedback"]["outcome"], "resolved")
        self.assertEqual(doc_final["feedback"]["case"], "MSLLM-EP-HANG-001")
        self.assertEqual(doc_final["sedimented"]["state"], "knowledge")
        self.assertEqual(doc_final["sedimented"]["case_id"], "MSLLM-EP-HANG-001")
        self.assertEqual(doc_final["stop_reason"], "resolved_confirmed")
        self.assertEqual(doc_final["severity"], "service-affecting")
        self.assertIs(doc_final["fix_emitted"], True)

        # 11. 产出经仓库 verify_trace_status.py --all 检验，必须 0 违规
        verify_cmd = [
            sys.executable,
            str(self.tmp / "scripts" / "verify_trace_status.py"),
            "--root", str(self.tmp),
            "--all",
        ]
        vproc = subprocess.run(verify_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env(), timeout=30)
        self.assertEqual(vproc.returncode, 0, f"verify_trace_status failed: {vproc.stdout}\n{vproc.stderr}")


if __name__ == "__main__":
    unittest.main()
