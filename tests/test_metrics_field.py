"""现场读数端到端：写入器、生成器与体检面。

护四件在 2026-12 定位里出现过的事：
  ① 报告是**全量累计**，晚到的现场回报改同一 session 的结论（增量口径会让误诊率恒为 0）；
  ② 本机状态按 session 保存，trace 被清理不丢历史；
  ③ 没有变化不重复写报告（省掉一堆只差时间戳的文件）；
  ④ 没登记的部署进不了生成物，体检能报「已登记但从没上报」。
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import entry_activity as ea  # noqa: E402
import trace_metrics as tm  # noqa: E402
import field_report as fr  # noqa: E402
import metrics_health as mh  # noqa: E402

INDEX = """namespaces:
  inference/vllm-ascend:
    interrupt:
      - id: CASE-1
        title: "测试 case"
        score: 0.6
"""

S1 = """session_id: s1
status: resolved
trace:
  - {role: agent, action: triage, category: interrupt, routed: [inference/vllm-ascend]}
  - {role: agent, action: quickly_check}
  - {role: agent, action: hit, case: CASE-1}
  - {role: user, action: feedback, outcome: resolved}
  - {role: user, content: "客户日志片段"}
"""

S1_LATE = S1.replace("outcome: resolved", "outcome: not_resolved")

S2 = """session_id: s2
status: escalated
trace:
  - {role: agent, action: triage, category: interrupt, routed: []}
  - {role: agent, action: quickly_check}
"""


class FieldTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="field-")
        self.root = Path(self.tmp.name)
        (self.root / "knowledge").mkdir()
        (self.root / "metrics").mkdir()
        (self.root / "traces").mkdir()
        (self.root / "knowledge" / "_index.yaml").write_text(INDEX, encoding="utf-8")
        (self.root / "metrics" / "deployments.yaml").write_text(
            "deployments:\n"
            "  - id: test-dep\n"
            "    owner: tester\n"
            "    cadence_days: 14\n"
            "    joined_at: 2026-11-01\n",
            encoding="utf-8")
        (self.root / "traces" / "s1.yaml").write_text(S1, encoding="utf-8")
        (self.root / "traces" / "s2.yaml").write_text(S2, encoding="utf-8")
        self.env = {**os.environ, "ASCEND_SLEUTH_DEPLOYMENT": "test-dep",
                    "PYTHONIOENCODING": "utf-8"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, name, *args, env=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / name), "--root", str(self.root), *args],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            env=env or self.env)

    def reports(self):
        d = self.root / "metrics" / "field.d"
        return sorted(d.glob("*.yaml")) if d.is_dir() else []

    def latest_report(self):
        return yaml.safe_load(self.reports()[-1].read_text(encoding="utf-8"))


class WriterTest(FieldTestBase):
    def test_apply_writes_cumulative_report_and_state(self):
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.reports()
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"^test-dep-20261201-1000\.yaml$")
        doc = self.latest_report()
        m = doc["metrics"]
        self.assertEqual(doc["deployment"], "test-dep")
        self.assertEqual(m["sessions_total"], 2)
        self.assertEqual(m["tier2_hit"], 1)
        self.assertEqual(m["routed_accuracy"], {"ok": 1, "total": 1})
        self.assertEqual(m["misdiagnosis_rate"], {"ok": 0, "total": 1})
        self.assertEqual(m["by_category_hit"]["interrupt"], {"hit": 1, "total": 2})
        self.assertEqual(m["feedback_capture"]["resolved"], 1)
        state = json.loads((self.root / ".local" / "field-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["deployment"], "test-dep")
        self.assertEqual(sorted(state["sessions"]), ["s1", "s2"])
        # 报告里不出现 session id（它只在本机状态里）
        self.assertNotIn("s1", self.reports()[0].read_text(encoding="utf-8"))

    def test_no_change_does_not_write_another_report(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        before = self.reports()[0].read_bytes()
        state_before = (self.root / ".local" / "field-state.json").read_bytes()
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:05:00+08:00")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(self.reports()), 1)
        self.assertEqual(state_before, (self.root / ".local" / "field-state.json").read_bytes())
        self.assertTrue(before)

    def test_late_feedback_updates_the_same_session(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        (self.root / "traces" / "s1.yaml").write_text(S1_LATE, encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-02T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self.latest_report()["metrics"]
        self.assertEqual(m["sessions_total"], 2)          # 不是三单：同一 session 被覆盖
        self.assertEqual(m["misdiagnosis_rate"], {"ok": 1, "total": 1})

    def test_deleted_trace_keeps_history(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        (self.root / "traces" / "s1.yaml").unlink()
        r = self.run_script("metrics_field.py", "--apply", "--force",
                            "--now", "2026-12-03T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self.latest_report()["metrics"]
        self.assertEqual(m["sessions_total"], 2)          # s1 的结论仍在状态里
        self.assertEqual(m["tier2_hit"], 1)

    def test_report_carries_only_bad_entries_from_rows(self):
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir()
        (d / "2026-W49.yaml").write_text("\n".join([
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, kind: case, id: CASE-1, selected: 2, loaded: 2, resolved: 1, misdiagnosed: 1, self_resolved: 0, excluded: 0, case_error: 1, execution_error: 0, unattributed: 0, attribution_conflict: 0}",
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, kind: ref, id: ref-one, lookups: 3, hit: 3, miss: 0, skipped: 0, fix_basis: 1}",
        ]) + "\n", encoding="utf-8")
        (self.root / "traces" / "s4.yaml").write_text(
            "session_id: s4\nstatus: escalated\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
            "  - {role: agent, action: hit, case: CASE-1, ref_ids: [ref-one]}\n"
            "  - {role: user, action: feedback, case: CASE-1, outcome: not_resolved}\n"
            "  - {role: agent, action: attribution, verdict: execution_error, "
            "attribution_scope: fix_basis, component: \"reference:ref-one\"}\n",
            encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = self.latest_report()
        self.assertEqual(doc["entries"]["CASE-1"]["unattributed"], 1)
        self.assertEqual(doc["entries"]["CASE-1"]["case_error"], 0)
        self.assertEqual(doc["entries"]["CASE-1"]["selected"], 2)
        self.assertEqual(doc["entries"]["CASE-1"]["last_bad_week"], "2026-W49")
        self.assertEqual(doc["references"]["ref-one"]["fix_basis"], 1)

    def test_entry_change_triggers_a_new_report_without_new_traces(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(len(self.reports()), 1)
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir()
        (d / "2026-W49.yaml").write_text(
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, "
            "kind: case, id: CASE-1, selected: 2, loaded: 2, resolved: 1, misdiagnosed: 1, "
            "self_resolved: 0, excluded: 0, case_error: 1, execution_error: 0, unattributed: 0, "
            "attribution_conflict: 0}\n", encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:05:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.reports()), 2)
        self.assertIn("CASE-1", self.latest_report().get("entries") or {})

    def test_bad_entry_row_is_counted_in_the_report(self):
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir()
        (d / "2026-W49.yaml").write_text("not-valid: [\n", encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.latest_report()["skipped_entry_rows"], 1)

    def test_attribution_exceeding_misdiagnosis_refuses_to_write(self):
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir()
        (d / "2026-W49.yaml").write_text(
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, "
            "kind: case, id: CASE-1, selected: 1, loaded: 1, resolved: 0, misdiagnosed: 1, "
            "self_resolved: 0, excluded: 0}\n", encoding="utf-8")
        # 两个 session 都归因到 CASE-1，但源行只有 1 次误诊 → 不一致，拒写
        for sid in ("s3", "s4"):
            (self.root / "traces" / f"{sid}.yaml").write_text(
                f"session_id: {sid}\nstatus: escalated\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
                "  - {role: user, action: feedback, case: CASE-1, outcome: not_resolved}\n"
                "  - {role: agent, action: attribution, verdict: case_error}\n",
                encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(r.returncode, 1)
        self.assertIn("归因数大于误诊数", r.stderr)
        self.assertEqual(self.reports(), [])

    def test_first_report_auto_registers_the_deployment(self):
        (self.root / "metrics" / "deployments.yaml").unlink()
        env = {**self.env, "ASCEND_SLEUTH_OWNER": "alice"}
        r = self.run_script("metrics_field.py", "--apply", "--json",
                            "--now", "2026-12-01T10:00:00+08:00", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["registered"])
        roster = yaml.safe_load((self.root / "metrics" / "deployments.yaml").read_text(encoding="utf-8"))
        self.assertEqual([d["id"] for d in roster["deployments"]], ["test-dep"])
        self.assertEqual(roster["deployments"][0]["owner"], "alice")
        r = self.run_script("build_field.py")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_deployment_mismatch_refuses_to_merge(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        env = {**self.env, "ASCEND_SLEUTH_DEPLOYMENT": "other-dep"}
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-02T10:00:00+08:00",
                            env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不能相加", r.stderr)

    def test_unparseable_trace_is_counted_in_the_report(self):
        (self.root / "traces" / "bad.yaml").write_text("a: [1, 2\n", encoding="utf-8")
        r = self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("跳过无法解析的 trace", r.stderr)
        doc = self.latest_report()
        self.assertEqual(doc["skipped_traces"], 1)
        self.assertEqual(doc["metrics"]["sessions_total"], 2)   # 坏掉的那条不进分母，但缺口有记录

    def test_concurrent_applies_do_not_lose_sessions(self):
        """两个 worktree 同时上报：状态是共享运行时件，读-改-写必须互斥。

        无锁时后写覆盖先写，两台机器各看的会话只剩一边（同类共享件实测 16 次并发只剩 3 条）。
        """
        left = self.root / "traces-a"
        right = self.root / "traces-b"
        left.mkdir()
        right.mkdir()
        for i in range(8):
            (left / f"sA{i}.yaml").write_text(S1.replace("session_id: s1", f"session_id: sA{i}"),
                                              encoding="utf-8")
            (right / f"sB{i}.yaml").write_text(S1.replace("session_id: s1", f"session_id: sB{i}"),
                                               encoding="utf-8")
        cmd = [sys.executable, str(ROOT / "scripts" / "metrics_field.py"), "--root", str(self.root),
               "--apply", "--now", "2026-12-01T10:00:00+08:00"]
        p1 = subprocess.Popen(cmd + ["--traces", str(left)], cwd=str(ROOT), env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        p2 = subprocess.Popen(cmd + ["--traces", str(right)], cwd=str(ROOT), env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        out1, err1 = p1.communicate()
        out2, err2 = p2.communicate()
        self.assertEqual((p1.returncode, p2.returncode), (0, 0), err1 + err2)
        state = json.loads((self.root / ".local" / "field-state.json").read_text(encoding="utf-8"))
        keys = set(state["sessions"])
        self.assertEqual(len(keys), 16, sorted(keys))
        self.assertTrue(all(f"sA{i}" in keys and f"sB{i}" in keys for i in range(8)))
        self.assertEqual(sum(1 for r in self.reports()), 2)   # 各写各的报告，文件名不同

    def test_dry_run_does_not_create_identity_or_files(self):
        env = {k: v for k, v in self.env.items() if k != "ASCEND_SLEUTH_DEPLOYMENT"}
        r = self.run_script("metrics_field.py", "--json", "--now", "2026-12-01T10:00:00+08:00",
                            env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / ".local" / "deployment-id").exists())
        self.assertEqual(self.reports(), [])


class AttributionMappingTest(unittest.TestCase):
    """归因要绑到实际误诊的 case（feedback 指向的那个），不是第一条 hit。"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "traces").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_multi_hit_uses_the_feedback_case(self):
        (self.root / "traces" / "s1.yaml").write_text(
            "session_id: s1\nstatus: escalated\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
            "  - {role: agent, action: hit, case: CASE-1}\n"
            "  - {role: agent, action: hit, case: CASE-2}\n"
            "  - {role: user, action: feedback, case: CASE-2, outcome: not_resolved}\n"
            "  - {role: agent, action: attribution, verdict: case_error}\n",
            encoding="utf-8")
        attr = tm.session_attribution(self.root)
        self.assertEqual(attr["s1"]["case"], "CASE-2")
        self.assertEqual(attr["s1"]["verdict"], "case_error")

    def test_resolved_session_does_not_produce_case_attribution(self):
        (self.root / "traces" / "s1.yaml").write_text(
            "session_id: s1\nstatus: resolved\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
            "  - {role: agent, action: hit, case: CASE-1}\n"
            "  - {role: user, action: feedback, case: CASE-1, outcome: resolved}\n"
            "  - {role: agent, action: attribution, verdict: case_error}\n",
            encoding="utf-8")
        self.assertEqual(tm.session_attribution(self.root), {})


class IdentityTest(unittest.TestCase):
    def test_generated_id_is_stable_and_valid(self):
        with tempfile.TemporaryDirectory(prefix="dep-id-") as tmp:
            root = Path(tmp)
            first = ea.ensure_deployment_id(root)
            second = ea.ensure_deployment_id(root)
            self.assertEqual(first, second)
            self.assertRegex(first, r"^[a-z0-9][a-z0-9._-]{0,63}$")
            self.assertEqual((root / ".local" / "deployment-id").read_text(
                encoding="utf-8").strip(), first)
            self.assertEqual(ea.read_deployment_id(root), first)

    def test_corrupt_id_file_is_replaced_once(self):
        """文件存在但为空/非法时不能返回"没落盘的随机 id"，否则每次运行都换部署标识。"""
        with tempfile.TemporaryDirectory(prefix="dep-id-") as tmp:
            root = Path(tmp)
            (root / ".local").mkdir()
            (root / ".local" / "deployment-id").write_text("", encoding="utf-8")
            first = ea.ensure_deployment_id(root)
            second = ea.ensure_deployment_id(root)
            self.assertEqual(first, second)
            self.assertEqual(ea.read_deployment_id(root), first)
            self.assertTrue((root / ".local" / "deployment-id").read_text(encoding="utf-8").strip())

    def test_env_beats_generated_id(self):
        with tempfile.TemporaryDirectory(prefix="dep-id-") as tmp:
            root = Path(tmp)
            os.environ["ASCEND_SLEUTH_DEPLOYMENT"] = "explicit-dep"
            try:
                self.assertEqual(ea.deployment(root), "explicit-dep")
            finally:
                os.environ.pop("ASCEND_SLEUTH_DEPLOYMENT", None)


class BuilderTest(FieldTestBase):
    def test_check_requires_rebuild_then_passes(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        r = self.run_script("build_field.py", "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("不存在", r.stderr)
        r = self.run_script("build_field.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_script("build_field.py", "--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        view = yaml.safe_load((self.root / "metrics" / "field.yaml").read_text(encoding="utf-8"))
        self.assertEqual([d["id"] for d in view["deployments"]], ["test-dep"])
        self.assertEqual(view["deployments"][0]["sessions_total"], 2)
        self.assertEqual(len(view["weeks"]), 1)
        self.assertEqual(view["weeks"][0]["week"], "2026-W49")
        self.assertEqual(view["weeks"][0]["sessions_total"], 2)

    def test_unregistered_deployment_blocks_the_build(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        (self.root / "metrics" / "deployments.yaml").write_text("deployments: []\n",
                                                                encoding="utf-8")
        r = self.run_script("build_field.py")
        self.assertEqual(r.returncode, 1)
        self.assertIn("没有在 metrics/deployments.yaml 登记", r.stderr)

    def test_empty_roster_and_no_sources_builds_empty_view(self):
        (self.root / "metrics" / "deployments.yaml").write_text("deployments: []\n",
                                                                encoding="utf-8")
        for f in (self.root / "traces").glob("*.yaml"):
            f.unlink()
        r = self.run_script("build_field.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        view = yaml.safe_load((self.root / "metrics" / "field.yaml").read_text(encoding="utf-8"))
        self.assertEqual((view["deployments"], view["weeks"]), ([], []))


class HealthFieldTest(FieldTestBase):
    def test_registered_but_never_reported_is_warned(self):
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertEqual(state["deployments"], 1)
        self.assertEqual(state["reports"], 0)
        self.assertTrue(any("从没上报" in text for _l, _f, text, _a, _p in findings))

    def test_report_makes_the_deployment_clean(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertEqual(state["reports"], 1)
        self.assertFalse(any("从没上报" in text for _l, _f, text, _a, _p in findings))
        self.assertTrue(any(d["id"] == "test-dep" and d["last_report"] for d in state["per_deployment"]))

    def test_skipped_trace_is_warned_and_carried_into_the_view(self):
        (self.root / "traces" / "bad.yaml").write_text("a: [1, 2\n", encoding="utf-8")
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        r = self.run_script("build_field.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        view = yaml.safe_load((self.root / "metrics" / "field.yaml").read_text(encoding="utf-8"))
        self.assertEqual(view["deployments"][0]["skipped_traces"], 1)
        self.assertEqual(view["weeks"][0]["skipped_traces"], 1)
        findings, _state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertTrue(any("解析失败" in text for _l, _f, text, _a, _p in findings))

    def test_left_deployment_is_not_asked_to_report_again(self):
        (self.root / "metrics" / "deployments.yaml").write_text(
            "deployments:\n"
            "  - id: test-dep\n    owner: tester\n    cadence_days: 14\n"
            "    joined_at: 2026-11-01\n    left_at: 2026-11-20\n",
            encoding="utf-8")
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertFalse(any("从没上报" in text for _l, _f, text, _a, _p in findings))
        self.assertEqual(state["deployments"], 1)

    def test_bad_joined_at_does_not_crash_health(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        (self.root / "metrics" / "deployments.yaml").write_text(
            "deployments:\n  - id: test-dep\n    owner: tester\n    joined_at: 2026/11/01\n",
            encoding="utf-8")
        findings, _state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertTrue(any("joined_at 不是 YYYY-MM-DD" in text
                            for _l, _f, text, _a, _p in findings))

    def test_unregistered_report_is_warned(self):
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        (self.root / "metrics" / "deployments.yaml").write_text("deployments: []\n",
                                                                encoding="utf-8")
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertTrue(any("没有在 metrics/deployments.yaml 登记" in text
                            for _l, _f, text, _a, _p in findings))

    def test_health_counts_recent_review_leads(self):
        d = self.root / "metrics" / "entry-activity.d"
        d.mkdir()
        (d / "2026-W49.yaml").write_text("\n".join([
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, kind: case, id: CASE-1, selected: 2, loaded: 2, resolved: 1, misdiagnosed: 1, self_resolved: 0, excluded: 0, case_error: 1, execution_error: 0, unattributed: 0, attribution_conflict: 0}",
            "- {run: 2026-12-01-1000, deployment: test-dep, checkout: a, kb_rev: a, sessions: 1, kind: ref, id: ref-one, lookups: 3, hit: 3, miss: 0, skipped: 0, fix_basis: 1}",
        ]) + "\n", encoding="utf-8")
        (self.root / "traces" / "s4.yaml").write_text(
            "session_id: s4\nstatus: escalated\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
            "  - {role: agent, action: hit, case: CASE-1, ref_ids: [ref-one]}\n"
            "  - {role: user, action: feedback, case: CASE-1, outcome: not_resolved}\n"
            "  - {role: agent, action: attribution, verdict: execution_error, "
            "attribution_scope: fix_basis, component: \"reference:ref-one\"}\n",
            encoding="utf-8")
        (self.root / "traces" / "s3.yaml").write_text(
            "session_id: s3\nstatus: escalated\nupdated_at: 2026-12-01T10:00:00\ntrace:\n"
            "  - {role: agent, action: hit, case: CASE-1}\n"
            "  - {role: user, action: feedback, case: CASE-1, outcome: not_resolved}\n"
            "  - {role: agent, action: attribution, verdict: case_error}\n",
            encoding="utf-8")
        self.run_script("metrics_field.py", "--apply", "--now", "2026-12-01T10:00:00+08:00")
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14,
                                                       "review_window_days": 90})
        self.assertEqual((state["case_review"], state["reference_leads"]), (1, 1))
        self.assertTrue(any("case_error" in text for _l, _f, text, _a, _p in findings))

    def test_empty_roster_reports_disabled_channel(self):
        (self.root / "metrics" / "deployments.yaml").write_text("deployments: []\n",
                                                                encoding="utf-8")
        findings, state = mh._compute_field(self.root, {"report_stale_days": 14})
        self.assertFalse(state["enabled"])
        self.assertTrue(any("通道未启用" in text for _l, _f, text, _a, _p in findings))


if __name__ == "__main__":
    unittest.main()
