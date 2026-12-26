"""trace 事件字段与顶层字段封闭的回归。

护两件事：
1. `external_lookup` 的 `output` / `reason` 按三态判，别让一次检索在回放里消失；
2. 顶层字段按 `diagnosis_state.yaml.example` 判未登记，临时字段不能混过收尾。
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_trace_status as vt  # noqa: E402
from _trace_state import load_vocab  # noqa: E402

AT = "2026-11-27T10:00:00+08:00"


def make_doc(**kw):
    base = {
        "status": "resolved",
        "resolved_at": AT,
        "ending": {"kind": "root_cause"},
        "transitions": [{"from": "in_progress", "to": "resolved", "at": AT,
                         "action": "close-resolved"}],
        "trace": [],
    }
    base.update(kw)
    return base


def make_event(**kw):
    base = {"role": "agent", "step": 5, "action": "external_lookup",
            "capability": "vllm_code", "outcome": "hit"}
    base.update(kw)
    return base


class EventFieldTest(unittest.TestCase):
    def check(self, *events, strict=False, known=None):
        entry = {"sessionId": "s1", "doc": make_doc(trace=list(events)), "error": None}
        return vt.check_trace(entry, load_vocab(ROOT), strict, False, known)

    def test_external_lookup_hit_requires_output(self):
        errs = self.check(make_event(outcome="hit"))
        self.assertTrue(any("output 为空" in e for e in errs), errs)

    def test_external_lookup_hit_with_output_passes(self):
        errs = self.check(make_event(outcome="hit", output="用了工具词条里的版本事实"))
        self.assertFalse(any("external_lookup" in e for e in errs), errs)

    def test_external_lookup_skipped_requires_reason(self):
        errs = self.check(make_event(outcome="skipped"))
        self.assertTrue(any("reason 为空" in e for e in errs), errs)

    def test_external_lookup_skipped_with_reason_passes(self):
        errs = self.check(make_event(outcome="skipped", reason="not-configured"))
        self.assertFalse(any("external_lookup" in e for e in errs), errs)

    def test_external_lookup_outcome_must_be_known(self):
        errs = self.check(make_event(outcome="ok", output="x"))
        self.assertTrue(any("不在三态词表" in e for e in errs), errs)

    def test_agent_output_is_checked_for_managed_trace(self):
        event = {"role": "agent", "step": 2, "action": "triage", "output": ""}
        self.assertTrue(any("没有 output" in e for e in self.check(event)))

    def test_legacy_trace_missing_output_is_only_strict(self):
        event = {"role": "agent", "step": 2, "action": "triage", "output": ""}
        entry = {"sessionId": "s1", "doc": make_doc(trace=[event]), "error": None}
        entry["doc"].pop("transitions")
        vocab = load_vocab(ROOT)
        self.assertFalse(any("没有 output" in e
                             for e in vt.check_trace(entry, vocab, False, False)))
        self.assertTrue(any("没有 output" in e
                            for e in vt.check_trace(entry, vocab, True, False)))


class SourceAnalysisFieldTest(unittest.TestCase):
    """source_analysis 的取码字段：verify 恒必填，跳过要写理由，取过码要留证。"""

    def check(self, *events, strict=False):
        entry = {"sessionId": "s1", "doc": make_doc(trace=list(events)), "error": None}
        return vt.check_trace(entry, load_vocab(ROOT), strict, False)

    def event(self, **kw):
        base = {"role": "agent", "step": 5, "action": "source_analysis",
                "output": "源码分析：本机无缓存，先取回再核签名"}
        base.update(kw)
        return base

    def test_missing_verify_is_reported(self):
        errs = self.check(self.event(tool_calls=["log-stack"]))
        self.assertTrue(any("缺 verify" in e for e in errs), errs)

    def test_skipped_requires_reason(self):
        errs = self.check(self.event(verify="skipped"))
        self.assertTrue(any("verify=skipped 但 reason 为空" in e for e in errs), errs)

    def test_skipped_with_reason_passes(self):
        errs = self.check(self.event(verify="skipped",
                                     reason="签名只命中公共前缀，没定到仓"))
        self.assertFalse(any("source_analysis" in e for e in errs), errs)

    def test_invalid_verify_is_reported(self):
        errs = self.check(self.event(verify="hitt", repo="r/x", ref="main", fetch_exit=0))
        self.assertTrue(any("不在 hit / miss / skipped 词表" in e for e in errs), errs)

    def test_fetch_requires_repo_ref_and_exit(self):
        errs = self.check(self.event(verify="miss"))
        self.assertTrue(any("缺 repo、ref、fetch_exit" in e for e in errs), errs)

    def test_fetch_with_fields_passes(self):
        errs = self.check(self.event(verify="hit", repo="Ascend/MindSpeed-MM",
                                     ref="master", fetch_exit=0))
        self.assertFalse(any("source_analysis" in e for e in errs), errs)

    def test_legacy_trace_is_only_strict(self):
        entry_doc = make_doc(trace=[self.event(tool_calls=["log-stack"])])
        entry_doc.pop("transitions")
        entry = {"sessionId": "s1", "doc": entry_doc, "error": None}
        vocab = load_vocab(ROOT)
        self.assertFalse(any("缺 verify" in e
                             for e in vt.check_trace(entry, vocab, False, False)))
        self.assertTrue(any("缺 verify" in e
                            for e in vt.check_trace(entry, vocab, True, False)))


class TopLevelFieldTest(unittest.TestCase):
    def check(self, doc, known=None):
        entry = {"sessionId": "s1", "doc": doc, "error": None}
        return vt.check_trace(entry, load_vocab(ROOT), False, False, known)

    def test_example_is_the_schema_source(self):
        known = vt.known_top_level(ROOT)
        self.assertIn("summary", known)
        self.assertNotIn("root_cause_status", known)

    def test_example_covers_write_entry_fields(self):
        """写入口会写的顶层字段必须都在 example 里，否则正常收尾的单会被判未登记。"""
        import trace_transition as tt
        import trace_usage as tu
        known = vt.known_top_level(ROOT)
        self.assertEqual(tt.TOUCHED - known, set())
        self.assertEqual(set(tu.KEYS) - known, set())

    def test_example_covers_new_trace_header(self):
        """建单脚本写的 header 字段同样要在清单里。"""
        import yaml
        import trace_begin
        text = trace_begin.build_header(
            slug="2026-11-27-x", harness_session="session-abc",
            created_at="2026-11-27T10:00:00+08:00", kb_rev="deadbee")
        keys = set(yaml.safe_load(text))
        self.assertEqual(keys - vt.known_top_level(ROOT) - vt.LEGACY_TOP_LEVEL, set())

    def test_unknown_top_level_field_is_reported(self):
        known = vt.known_top_level(ROOT)
        errs = self.check(make_doc(root_cause_status="机制已确认、根因未确认"), known)
        self.assertTrue(any("未登记" in e and "root_cause_status" in e for e in errs), errs)

    def test_legacy_workload_type_names_are_allowed(self):
        known = vt.known_top_level(ROOT)
        errs = self.check(make_doc(side="training", side_source="evidence"), known)
        self.assertFalse(any("未登记" in e for e in errs), errs)

    def test_invalid_origin_value_is_reported(self):
        errs = vt.origin_warnings({"origin": "retro"}, "s1")
        self.assertTrue(any("origin" in e and "不在词表" in e for e in errs), errs)
        self.assertTrue(vt.origin_warnings({"origin": ""}, "s1"))
        self.assertEqual(vt.origin_warnings({"origin": "retrospective"}, "s1"), [])
        self.assertEqual(vt.origin_warnings({"origin": "diagnose"}, "s1"), [])
        self.assertEqual(vt.origin_warnings({}, "s1"), [])

    def test_trace_without_transitions_is_grandfathered(self):
        known = vt.known_top_level(ROOT)
        doc = make_doc(root_cause_status="x")
        doc.pop("transitions")
        self.assertFalse(any("未登记" in e for e in self.check(doc, known)))


class DomainEntryIdsTest(unittest.TestCase):
    """`domain_entry_ids()` 的分母：只收非默认域，`verified: false` 也算存在。"""

    def root(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "knowledge" / "hardware" / "board").mkdir(parents=True)
        (root / "knowledge" / "training" / "x").mkdir(parents=True)
        (root / "domains.yaml").write_text(
            "domains:\n"
            "  - {name: software, default: true, knowledge_roots: [knowledge/training/]}\n"
            "  - {name: hardware, knowledge_roots: [knowledge/hardware/]}\n",
            encoding="utf-8")
        (root / "knowledge" / "hardware" / "board" / "hw-x.yaml").write_text(
            "cases:\n  - id: hw-x\n    verified: false\n", encoding="utf-8")
        (root / "knowledge" / "training" / "x" / "c.yaml").write_text(
            "cases:\n  - id: SW-1\n", encoding="utf-8")
        return root

    def test_non_default_ids_only(self):
        ids = vt.domain_entry_ids(self.root())
        self.assertIn("hw-x", ids)        # verified:false 也算存在（ADR 只要求 id 存在）
        self.assertNotIn("SW-1", ids)     # 默认域条目不做校验分母

    def test_non_mapping_entry_file_is_skipped(self):
        root = self.root()
        (root / "knowledge" / "hardware" / "board" / "bad.yaml").write_text(
            "- id: hw-bad\n", encoding="utf-8")
        self.assertIn("hw-x", vt.domain_entry_ids(root))

    def test_registry_missing_returns_empty(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual(vt.domain_entry_ids(Path(tmp.name)), set())


class FeedbackEntriesTest(unittest.TestCase):
    """`feedback.entries` 的形状、outcome 词表与 id 存在性（ADR 0015 决定九）。"""

    def errs(self, doc, hw_ids=None):
        entry = {"sessionId": "s1", "doc": doc}
        return vt.check_trace(entry, load_vocab(ROOT), False, False, None, hw_ids)

    def test_valid_entries_pass(self):
        doc = make_doc(feedback={"case": "C1", "outcome": "resolved",
                                 "entries": [{"id": "hw-x", "outcome": "not_applied"}]})
        self.assertEqual(self.errs(doc, {"hw-x"}), [])

    def test_unknown_entry_id_is_flagged(self):
        doc = make_doc(feedback={"entries": [{"id": "hw-nope", "outcome": "resolved"}]})
        errs = self.errs(doc, {"hw-x"})
        self.assertTrue(any("不在非默认域的条目里" in e for e in errs))

    def test_bad_shape_and_outcome_are_flagged(self):
        doc = make_doc(feedback={"entries": [{"outcome": "resolved"},
                                             {"id": "hw-x", "outcome": "done"}]})
        errs = self.errs(doc, {"hw-x"})
        self.assertTrue(any("缺 id" in e for e in errs))
        self.assertTrue(any("条目 outcome 词表" in e for e in errs))

    def test_pending_is_not_a_valid_entry_outcome(self):
        doc = make_doc(feedback={"entries": [{"id": "hw-x", "outcome": "pending"}]})
        errs = self.errs(doc, {"hw-x"})
        self.assertTrue(any("条目 outcome 词表" in e for e in errs))

    def test_feedback_event_entries_are_checked(self):
        doc = make_doc(trace=[{"role": "agent", "step": 6, "action": "feedback",
                               "output": "回报", "case": "C1", "outcome": "resolved",
                               "entries": [{"id": "hw-nope", "outcome": "resolved"}]}])
        errs = self.errs(doc, {"hw-x"})
        self.assertTrue(any("trace[0].entries" in e for e in errs))

if __name__ == "__main__":
    unittest.main()
