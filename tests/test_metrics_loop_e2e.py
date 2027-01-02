"""metrics 反馈回路端到端：面板回报 → 事件 → 结算 → 条目计数 → 现场报告 → 中心聚合。

一次合成诊断：面板回报 resolved → 收尾 → 结算与生成条目记录 → 现场报告看到命中与反馈；
再把回报改判为 not_resolved：条目计数冲销并改记误诊，现场报告的分母与分子同步变化。
"""
from __future__ import annotations

import hashlib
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
updated_at: "2026-12-18T09:00:00+08:00"
trace:
  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/], category: interrupt}
  - {role: agent, step: 4, action: quickly_check, case: CASE-E2E}
  - {role: agent, step: 4, action: hit, case: CASE-E2E}
"""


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

    def run_py(self, script, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *args],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", env=self.env,
        )

    def tt(self, *args):
        return self.run_py("trace_transition.py", "s1", "--root", str(ROOT),
                           "--traces", str(self.root / "traces"), *args)

    def trace(self):
        return yaml.safe_load((self.root / "traces" / "s1.yaml").read_text(encoding="utf-8"))

    def source_rows(self):
        rows = []
        d = self.root / "metrics" / "entry-activity.d"
        if d.is_dir():
            for f in sorted(d.glob("*.yaml")):
                for line in f.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("- "):
                        rows.append(yaml.safe_load(line[2:]))
        return rows

    def generated_case(self):
        doc = yaml.safe_load((self.root / "metrics" / "entry-activity" / "test-e2e.yaml")
                             .read_text(encoding="utf-8"))
        return doc["cases"]["CASE-E2E"]["totals"]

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

    def test_report_flip_and_rollup(self):
        r = self.tt("--field", "report", "--report-source", "field",
                    "--report-result", "from_report", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        doc = self.trace()
        feedback_events = [e for e in doc["trace"] if e.get("action") == "feedback"]
        self.assertEqual(len(feedback_events), 1)
        self.assertEqual(feedback_events[0]["outcome"], "resolved")
        self.assertEqual(doc["feedback"]["outcome"], "resolved")

        r = self.tt("--to", "resolved", "--stop-reason", "resolved_confirmed", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.trace()["status"], "resolved")

        settle_args = ["--root", str(self.root), "--traces-dir", str(self.root / "traces"),
                       "--state", str(self.root / ".settle-state.json"), "--apply"]
        r = self.run_py("settle_trace_feedback.py", *settle_args, "--run", "2026-12-18-1000")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.generated_case()["resolved"], 1)
        self.assertEqual(self.generated_case()["misdiagnosed"], 0)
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
        r = self.tt("--field", "report", "--report-source", "field",
                    "--report-result", "none", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        evs = [e for e in self.trace()["trace"] if e.get("action") == "feedback"]
        self.assertEqual([e["outcome"] for e in evs], ["resolved", "not_resolved"])

        r = self.run_py("settle_trace_feedback.py", *settle_args, "--run", "2026-12-18-1005")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual(self.generated_case()["resolved"], 0)
        self.assertEqual(self.generated_case()["misdiagnosed"], 1)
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
        r = self.tt("--field", "report", "--report-source", "field",
                    "--report-result", "from_report", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.tt("--to", "resolved", "--stop-reason", "resolved_confirmed", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.tt("--field", "review", "--verdict", "case_error",
                    "--review-note", "判别力不足", "--by", "user", "--source", "panel", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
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

        settle_args = ["--root", str(self.root), "--traces-dir", str(self.root / "traces"),
                       "--state", str(self.root / ".settle-state.json"), "--apply",
                       "--run", "2026-12-18-1000"]
        r = self.run_py("settle_trace_feedback.py", *settle_args)
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        r = self.run_py("build_entry_activity.py", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))
        self.assertEqual((self.generated_case()["resolved"], self.generated_case()["misdiagnosed"]),
                         (0, 0))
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
