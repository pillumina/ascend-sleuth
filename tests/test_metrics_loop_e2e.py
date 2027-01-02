"""metrics 反馈回路端到端：面板回报 → 事件 → 结算 → 条目快照 → 现场报告 → 中心聚合。

一次合成诊断：面板回报 resolved → 收尾 → 结算与生成条目快照 → 现场报告看到命中与反馈；
再把回报改判为 not_resolved：快照重算后旧结论归零、改记误诊，现场报告的分母与分子同步变化。

条目计数这一层自 2027-01 起是**无游标、按部署全量覆盖的快照**（`metrics/entry-activity.d/deploy-<部署>.yaml`），
所以这里多钉五类用例：两次运行逐字节一致；无游标重跑零翻倍；同周 / 跨周改判与撤销；历史 baseline
与新快照同时被正确读取；部署名非法或空快照的退化与报错。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from metrics import entries as ea  # noqa: E402
from metrics import health as mh  # noqa: E402

CASE_YAML = """cases:
  - id: CASE-E2E
    title: "端到端测试 case"
    category: interrupt
    investigation_quality: medium
    root_cause: x
    fix: y
"""

INDEX_YAML = """namespaces:
  inference/vllm-ascend:
    interrupt:
      - id: CASE-E2E
        title: "端到端测试 case"
        score: 0.6
"""

TRACE_YAML = """session_id: s1
status: in_progress
summary: "训练挂起"
severity: service-affecting
fix_emitted: true
active_case: CASE-E2E
created_at: "2026-12-18T09:00:00+08:00"
updated_at: "2026-12-18T09:00:00+08:00"
trace:
  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/], category: interrupt}
  - {role: agent, step: 4, action: quickly_check, case: CASE-E2E}
  - {role: agent, step: 4, action: hit, case: CASE-E2E}
"""


def feedback_event(outcome: str, at: str, extra: str = "") -> str:
    return (f"  - {{role: agent, action: feedback, case: CASE-E2E, outcome: {outcome}, "
            f"at: '{at}'{extra}}}\n")


class MetricsLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="metrics-loop-")
        self.root = Path(self.tmp.name)
        (self.root / "knowledge" / "cases").mkdir(parents=True)
        (self.root / "traces").mkdir()
        (self.root / "metrics").mkdir()
        (self.root / "knowledge" / "cases" / "case-e2e.yaml").write_text(CASE_YAML, encoding="utf-8")
        (self.root / "knowledge" / "_index.yaml").write_text(INDEX_YAML, encoding="utf-8")
        (self.root / "traces" / "s1.yaml").write_text(TRACE_YAML, encoding="utf-8")
        self.env = {
            **os.environ,
            "ASCEND_SLEUTH_DEPLOYMENT": "test-e2e",
            "ASCEND_SLEUTH_CONFIG_DIR": str(self.root / "user-config"),
            "PYTHONIOENCODING": "utf-8",
        }
        self.addCleanup(self.tmp.cleanup)

    def run_py(self, script, *args, env=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *args],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", env=env or self.env,
        )

    def tt(self, *args):
        return self.run_py("trace_transition.py", "s1", "--root", str(ROOT),
                           "--traces", str(self.root / "traces"), *args)

    def trace(self):
        return yaml.safe_load((self.root / "traces" / "s1.yaml").read_text(encoding="utf-8"))

    def snapshot_path(self) -> Path:
        return ea.snapshot_file(self.root, "test-e2e")

    def snapshot_rows(self):
        text = self.snapshot_path().read_text(encoding="utf-8")
        return [ea.parse_row(l) for l in text.splitlines() if l.startswith("- ")], text

    def case_rows(self):
        rows, _text = self.snapshot_rows()
        return [r for r in rows if r["kind"] == "case" and r["id"] == "CASE-E2E"]

    def settle(self, *extra):
        """兼容入口：与 trace_entry_activity --apply 写同一份快照。夹具没有会话日志，走离线模式。"""
        return self.run_py("settle_trace_feedback.py", "--root", str(self.root),
                           "--traces-dir", str(self.root / "traces"), "--no-session-log",
                           "--apply", *extra)

    def summarize(self, *extra, env=None):
        return self.run_py("trace_entry_activity.py", "--root", str(self.root),
                           "--traces-dir", str(self.root / "traces"), "--no-session-log",
                           "--apply", *extra, env=env)

    def rebuild(self):
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        return r

    def generated_case(self):
        doc = yaml.safe_load((self.root / "metrics" / "entry-activity" / "test-e2e.yaml")
                             .read_text(encoding="utf-8"))
        return doc["cases"]["CASE-E2E"]

    def latest_field_doc(self):
        d = self.root / "metrics" / "field.d"
        files = sorted(d.glob("test-e2e-*.yaml"))
        return yaml.safe_load(files[-1].read_text(encoding="utf-8"))

    def latest_field_metrics(self):
        return self.latest_field_doc()["metrics"]

    def score(self):
        r = self.run_py("score_entries.py", "--root", str(self.root), "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        return json.loads(r.stdout)["cases"]["CASE-E2E"]

    def report(self, result: str):
        r = self.tt("--field", "report", "--report-source", "field",
                    "--report-result", "from_report" if result == "resolved" else "none",
                    "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))

    # ---------------------------------------------------------------- 原有回路
    def test_report_flip_and_rollup(self):
        self.report("resolved")
        doc = self.trace()
        feedback_events = [e for e in doc["trace"] if e.get("action") == "feedback"]
        self.assertEqual(len(feedback_events), 1)
        self.assertEqual(feedback_events[0]["outcome"], "resolved")
        self.assertEqual(doc["feedback"]["outcome"], "resolved")

        r = self.tt("--to", "resolved", "--stop-reason", "resolved_confirmed", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.trace()["status"], "resolved")

        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        self.assertEqual(self.generated_case()["totals"]["resolved"], 1)
        self.assertEqual(self.generated_case()["totals"]["misdiagnosed"], 0)
        fb_rows = [r for r in self.case_rows() if r["resolved"] or r["misdiagnosed"]]
        self.assertEqual(len(fb_rows), 1, "同一周同一 case 只有一行；触达行与反馈行可以落在不同周")
        pos = self.score()
        # 小样本保护：1 条有效反馈不够门槛，排序分停在先验（0.3），后验分仍看得见。
        self.assertEqual(pos["feedback_count"], 1)
        self.assertFalse(pos["feedback_sufficient"])
        self.assertEqual(pos["source"], "prior")
        self.assertEqual(pos["score"], 0.3)
        self.assertGreater(pos["raw_posterior"], 0.4)

        r = self.run_py("metrics_field.py", "--root", str(self.root), "--apply",
                        "--now", "2026-12-18T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        m = self.latest_field_metrics()
        self.assertEqual(m["tier2_hit"], 1)
        self.assertEqual(m["misdiagnosis_rate"], {"ok": 0, "total": 1})
        self.assertEqual(m["hit_rate"], {"ok": 1, "total": 1})
        self.assertEqual(m["resolution_rate"], {"ok": 1, "total": 1})
        self.assertEqual(m["feedback_capture"]["resolved"], 1)

        # 回报改判：追加第二条 feedback 事件，最后结论为准
        self.report("not_resolved")
        evs = [e for e in self.trace()["trace"] if e.get("action") == "feedback"]
        self.assertEqual([e["outcome"] for e in evs], ["resolved", "not_resolved"])

        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        self.assertEqual(self.generated_case()["totals"]["resolved"], 0)
        self.assertEqual(self.generated_case()["totals"]["misdiagnosed"], 1)
        fb_rows = [r for r in self.case_rows() if r["resolved"] or r["misdiagnosed"]]
        self.assertEqual(len(fb_rows), 1, "改判是重算，不是追加一行冲销")
        _rows, text = self.snapshot_rows()
        self.assertNotIn(": -", text, "快照里不该出现 -1 冲销行")
        neg = self.score()
        # 改判后仍只有 1 条有效反馈：排序分同样停在先验，后验分低于先验。
        self.assertEqual(neg["feedback_count"], 1)
        self.assertFalse(neg["feedback_sufficient"])
        self.assertEqual(neg["source"], "prior")
        self.assertEqual(neg["score"], 0.3)
        self.assertLess(neg["raw_posterior"], 0.3)

        # 复核判为知识条目错：追加 attribution 事件，进入现场报告的坏结局条目
        r = self.tt("--field", "review", "--verdict", "case_error",
                    "--review-note", "知识条目判别力不足", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        attrs = [e for e in self.trace()["trace"] if e.get("action") == "attribution"]
        self.assertEqual(attrs[-1]["verdict"], "case_error")
        self.assertEqual(attrs[-1].get("case"), "CASE-E2E")

        r = self.run_py("metrics_field.py", "--root", str(self.root), "--apply",
                        "--now", "2026-12-18T10:10:00+08:00")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        doc = self.latest_field_doc()
        m = doc["metrics"]
        self.assertEqual(m["misdiagnosis_rate"], {"ok": 1, "total": 1})
        self.assertEqual(m["resolution_rate"], {"ok": 0, "total": 1})
        self.assertEqual(m["feedback_capture"]["not_resolved"], 1)
        self.assertEqual(doc["entries"]["CASE-E2E"]["case_error"], 1)

        r = self.run_py("build_field.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        view = yaml.safe_load((self.root / "metrics" / "field.yaml").read_text(encoding="utf-8"))
        self.assertIn("test-e2e", [d["id"] for d in view["deployments"]])
        self.assertEqual(view["weeks"][-1]["hit_rate"], {"ok": 1, "total": 1})
        gates_doc = yaml.safe_load((ROOT / "metrics" / "gates.yaml").read_text(encoding="utf-8"))
        gate_findings = mh._render_gate_findings(gates_doc["gates"], None, self.root, view)
        self.assertFalse([f for f in gate_findings if f[0] == "fail"], gate_findings)
        feedback = [f for f in gate_findings if f[1] == "反馈"]
        self.assertTrue(feedback and feedback[0][0] == "ok", gate_findings)

    def test_report_withdraw_returns_to_pending_and_prior_score(self):
        self.report("resolved")
        r = self.tt("--to", "resolved", "--stop-reason", "resolved_confirmed", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.tt("--field", "review", "--verdict", "case_error",
                    "--review-note", "判别力不足", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        import hashlib
        trace_path = self.root / "traces" / "s1.yaml"
        sha = hashlib.sha256(trace_path.read_bytes()).hexdigest()
        r = self.tt("--retract-report", "--expect-sha256", sha,
                    "--retract-source", "field", "--retract-result", "from_report",
                    "--undo-log", str(self.root / ".report-undo-log.jsonl"), "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        events = [e for e in self.trace()["trace"] if e.get("action") == "feedback"]
        self.assertEqual([e["outcome"] for e in events], ["resolved", "pending"])
        self.assertEqual(events[-1]["source"], "panel-retract")
        self.assertEqual(self.trace()["feedback"]["outcome"], "pending")

        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        self.assertEqual((self.generated_case()["totals"]["resolved"],
                          self.generated_case()["totals"]["misdiagnosed"]), (0, 0))
        self.assertEqual(self.score()["source"], "prior")

        r = self.run_py("metrics_field.py", "--root", str(self.root), "--apply",
                        "--now", "2026-12-18T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        m = self.latest_field_metrics()
        self.assertEqual(m["tier2_hit"], 1)
        self.assertEqual(m["unreported_hits"], 1)
        self.assertEqual(m["pending_hit_sessions"], 1)
        self.assertIsNone(m["misdiagnosis_rate"])
        self.assertIsNone(m["resolution_rate"])

        # 撤销后归因清空：session_attribution 不再把已翻回的误诊挂到条目上
        from metrics import compute as mc
        self.assertNotIn("s1", mc.session_attribution(self.root, self.root / "traces"))

    # ---------------------------------------------------------------- 必补 ① 两次运行逐字节一致
    def test_two_runs_are_byte_identical(self):
        self.report("resolved")
        r = self.summarize()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        first = self.snapshot_path().read_bytes()
        # 两个入口写的是同一份快照：换一个入口再跑，字节不变
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.snapshot_path().read_bytes(), first)
        r = self.summarize()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.snapshot_path().read_bytes(), first)
        self.rebuild()
        gen = (self.root / "metrics" / "entry-activity" / "test-e2e.yaml").read_bytes()
        self.rebuild()
        self.assertEqual((self.root / "metrics" / "entry-activity" / "test-e2e.yaml").read_bytes(), gen)
        self.assertIn(b"run: snapshot", first, "快照行里不记运行时间戳")
        self.assertNotIn(b"checkout:", first)

    # ---------------------------------------------------------------- 必补 ② 无游标重跑零翻倍
    def test_rerun_without_cursor_does_not_double(self):
        self.report("resolved")
        r = self.summarize()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        before = self.generated_case()["totals"]
        self.assertEqual(before["resolved"], 1)
        # 残留一份旧游标（内容随意）：只忽略、不删
        state = self.root / ".settle-state.json"
        state.write_text(json.dumps({"_trace_feedback": {"s1": {"schema": 3}},
                                     "_entry_activity": {"s1": {"cases": {}}}}), encoding="utf-8")
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertTrue(state.exists(), "不删用户本地文件")
        self.assertIn("不再读写", r.stdout)
        # 删掉它再跑
        state.unlink()
        r = self.summarize()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        after = self.generated_case()["totals"]
        self.assertEqual(after, before, "删掉任何本地状态再跑，计数不变")
        self.assertEqual(len([r for r in self.case_rows() if r["resolved"] or r["misdiagnosed"]]), 1)

    # ---------------------------------------------------------------- 必补 ③ 同周 / 跨周改判与撤销
    def test_same_week_reversal_and_withdraw(self):
        with (self.root / "traces" / "s1.yaml").open("a", encoding="utf-8") as fh:
            fh.write(feedback_event("resolved", "2026-12-18T10:00:00+08:00"))
            fh.write(feedback_event("not_resolved", "2026-12-19T10:00:00+08:00"))
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        e = self.generated_case()
        self.assertEqual((e["totals"]["resolved"], e["totals"]["misdiagnosed"]), (0, 1))
        self.assertEqual(e["by_week"]["2026-W51"], {"selected": 2, "loaded": 1, "resolved": 0,
                                                  "misdiagnosed": 1, "self_resolved": 0, "excluded": 0})
        self.assertEqual(len(self.case_rows()), 1)
        # 撤销：最后一条是 panel-retract 的 pending → 归零，但仍留着触达行
        with (self.root / "traces" / "s1.yaml").open("a", encoding="utf-8") as fh:
            fh.write(feedback_event("pending", "2026-12-19T11:00:00+08:00", ", source: panel-retract"))
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        e = self.generated_case()
        self.assertEqual((e["totals"]["resolved"], e["totals"]["misdiagnosed"]), (0, 0))
        self.assertEqual(e["by_week"]["2026-W51"]["misdiagnosed"], 0)

    def test_cross_week_reversal_zeroes_old_week_without_offset_rows(self):
        with (self.root / "traces" / "s1.yaml").open("a", encoding="utf-8") as fh:
            fh.write(feedback_event("resolved", "2026-11-02T10:00:00+08:00"))     # W45
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        self.assertEqual(self.generated_case()["by_week"]["2026-W45"]["resolved"], 1)
        with (self.root / "traces" / "s1.yaml").open("a", encoding="utf-8") as fh:
            fh.write(feedback_event("not_resolved", "2026-12-07T10:00:00+08:00"))  # W50
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.rebuild()
        e = self.generated_case()
        weeks = {w: (v["resolved"], v["misdiagnosed"]) for w, v in e["by_week"].items()}
        self.assertEqual(weeks["2026-W50"], (0, 1), "新周计 misdiagnosed")
        self.assertEqual(weeks.get("2026-W45", (0, 0)), (0, 0), "旧周归零")
        rows, text = self.snapshot_rows()
        self.assertNotIn(": -", text, "不写 -1 冲销行")
        self.assertFalse([r for r in rows if r["kind"] == "case" and r["week"] == "2026-W45"
                          and (r["resolved"] or r["misdiagnosed"])])

    # ---------------------------------------------------------------- 必补 ④ 历史 baseline 与新快照同时被读取
    def test_baseline_and_snapshot_are_both_read(self):
        """历史 2026-W42.yaml 的搬运行 + 新 deploy-*.yaml 快照：build 与 score_entries 都读到两份。"""
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir(parents=True, exist_ok=True)
        (d / "2026-W42.yaml").write_text(
            "# 历史周文件：只收搬运行\n"
            "- {run: baseline-2026-10-17, deployment: test-e2e, kind: baseline, id: CASE-E2E, "
            "resolved: 3, misdiagnosed: 1, self_resolved: 0, last_hit: 2026-W41, note: 搬自 confidence 块}\n",
            encoding="utf-8")
        self.report("resolved")
        r = self.settle()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        e = self.generated_case()
        self.assertEqual((e["totals"]["resolved"], e["totals"]["misdiagnosed"]), (4, 1),
                         "totals = 搬运行 + 快照")
        self.assertIs(e["totals"]["baseline"], True)
        self.assertEqual(list(e["by_week"]), ["2026-W51", "2026-W53"], "by_week 只来自快照（触达周 + 反馈周）")
        self.assertEqual(e["last_hit"], "2026-W53", "取更近的周，不取搬运行自带的 W41")
        r = self.run_py("verify_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertIn("1 个部署", r.stdout)
        s = self.score()
        self.assertEqual(s["source"], "records")
        # 历史周文件里的旧增量行不再读：与快照叠加会双计
        (d / "2026-W42.yaml").open("a", encoding="utf-8").write(
            "- {run: 2026-12-18-1000, deployment: test-e2e, kind: case, id: CASE-E2E, "
            "selected: 5, loaded: 5, resolved: 5, misdiagnosed: 0, self_resolved: 0, excluded: 0}\n")
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertIn("不再读取", r.stdout)
        self.assertEqual(self.generated_case()["totals"]["resolved"], 4, "旧增量行被跳过")

    # ---------------------------------------------------------------- 必补 ⑤ 部署名非法 / 空快照
    def test_invalid_deployment_name_is_refused(self):
        self.report("resolved")
        env = {**self.env, "ASCEND_SLEUTH_DEPLOYMENT": "bad/name with space"}
        r = self.summarize(env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("部署名非法", r.stdout + r.stderr)
        self.assertFalse((self.root / "metrics" / "entry-activity.d").exists(), "拒绝在落盘之前")

    def test_empty_snapshot_is_refused_and_existing_kept(self):
        self.report("resolved")
        r = self.summarize()
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        before = self.snapshot_path().read_bytes()
        # trace 全部清掉：快照会是空的——不写空快照、明确报错、已有快照保持原样
        for f in (self.root / "traces").glob("*.yaml"):
            f.unlink()
        r = self.summarize()
        self.assertEqual(r.returncode, 2)
        self.assertIn("不写空快照", r.stdout)
        self.assertEqual(self.snapshot_path().read_bytes(), before)
        # 没有任何 trace 的全新机器：同样明确报错、不落文件
        r = self.run_py("trace_entry_activity.py", "--root", str(self.root),
                        "--traces-dir", str(self.root / "no-such-dir"), "--no-session-log", "--apply",
                        env={**self.env, "ASCEND_SLEUTH_DEPLOYMENT": "fresh-dep"})
        self.assertEqual(r.returncode, 2)
        self.assertFalse(ea.snapshot_file(self.root, "fresh-dep").exists())

    def test_retrospective_sessions_are_counted_but_stay_out_of_denominators(self):
        """事后整理会话不进比率分母，但现场报告里显式计数。

        打上 `origin: retrospective` 就能退出诊断统计；不显式计数的话，报告里少了会话
        却看不出少了什么。
        """
        (self.root / "traces" / "s2-retro.yaml").write_text(
            TRACE_YAML.replace("session_id: s1", "session_id: s2-retro")
            + "origin: retrospective\n",
            encoding="utf-8")
        r = self.run_py("metrics_field.py", "--root", str(self.root), "--apply",
                        "--now", "2026-12-18T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        m = self.latest_field_metrics()
        self.assertEqual(m["retrospective_sessions"], 1)
        # 总数与分母只看诊断会话：s1 还在办，不进比率分母；事后整理会话两样都不进。
        self.assertEqual(m["sessions_total"], 1)
        self.assertEqual(m["tier2_hit"], 0)
        self.assertIsNone(m["hit_rate"])


if __name__ == "__main__":
    unittest.main()
