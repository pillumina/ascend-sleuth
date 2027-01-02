"""trace_event.py：诊断进行中的事件追加与运行期顶层字段写入。

护三件事，都是「写错当时不报错、事后才发现」的那一类：
1. 枚举与必填当场校验：非法 action / purpose / outcome / capability、缺必填字段 → 非零退出、stderr 给合法取值、不写盘；
2. 轴隔离：trace_transition.py 独占的状态 / 回报 / 复核 / 修订轴与 content 内容字段，这里给了就拒并指路；
3. 联动：report 同步顶层 report_file，hit 把 case 并进 cases_used 并写 active_case；写完的单能过 verify_trace_status。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import trace_begin  # noqa: E402
import trace_event as te  # noqa: E402
import trace_transition as tt  # noqa: E402  （收尾走它的 CLI 入口）
import verify_trace_status as vt  # noqa: E402

SID = "2026-12-30-te-demo"
AT = "2026-12-30T10:00:00+08:00"

# 每个动作一条最小合法输入。
MINIMAL = {
    "triage": ("--fields-json", '{"routed":["inference/vllm-ascend/","common/"],"workload_type":"inference",'
                                '"workload_type_source":"evidence","category":"interrupt","branch":"interrupt"}'),
    "triage_semantic": ("--fields-json", '{"namespace":"inference/vllm-ascend/","category":"interrupt"}'),
    "load_index": ("--fields-json", '{"namespaces":["inference/vllm-ascend/"],"n_cases":3}'),
    "quickly_check": ("--fields-json", '{"case":"VLLM-ASC-1","primary":"pass"}'),
    "load_full": ("--fields-json", '{"candidates":["VLLM-ASC-1"],"considered_candidates":["VLLM-ASC-1","VLLM-ASC-2"]}'),
    "run_check": ("--fields-json", '{"check":"prior_constraint","verdict":"consistent"}'),
    "hit": ("--fields-json", '{"case":"VLLM-ASC-1"}'),
    "miss": ("--reason", "排除了 HCCL 与显存两条线"),
    "tier3": ("--fields-json", '{"keyword":"HCCL timeout","files_read":["postmortems/a.md"]}'),
    "reference_lookup": ("--fields-json", '{"purpose":"signature","outcome":"hit","ref_id":"cann-runtime-errors"}'),
    "source_analysis": ("--fields-json", '{"tool_calls":["src_fetch.py: 取回 v0.18.0"],"repo":"vllm-project/vllm-ascend",'
                                         '"ref":"v0.18.0","fetch_exit":0,"verify":"hit"}'),
    "attribution": ("--fields-json", '{"verdict":"case_error","component":"reference:msprof-flow","attribution_scope":"procedure"}'),
    "resume": ("--fields-json", '{"harness_session":"session-abc","resume_from":"2026-12-29-te-old"}'),
    "procedure_follow": ("--fields-json", '{"ref_id":"msprof-flow","steps_executed":[1,3],"branch_taken":"慢卡","gap":null}'),
    "report": ("--fields-json", '{"report_file":"2026-12-30-te-demo.report.md","sediment_candidates":1}'),
    "external_lookup": ("--fields-json", '{"capability":"upstream-fix","outcome":"hit"}'),
}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.traces = Path(tmp.name) / "traces"
        self.traces.mkdir()
        self.path = self.traces / (SID + ".yaml")
        header = trace_begin.build_header(slug=SID, harness_session="session-abc", created_at=AT, kb_rev="deadbee")
        self.path.write_text(header, encoding="utf-8")

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = te.main([*args, "--traces", str(self.traces)])
        return code, out.getvalue(), err.getvalue()

    def doc(self):
        return yaml.safe_load(self.path.read_text(encoding="utf-8"))

    def events(self):
        return self.doc()["trace"]

    def append(self, action, *extra, step=3):
        return self.cli("append", SID, "--action", action, "--step", str(step),
                        "--output", "给用户看的结论", *extra)


class AppendTest(Base):
    def test_every_action_appends_with_ts_and_updated_at(self):
        self.assertEqual(set(MINIMAL), set(te.MANAGED_ACTIONS))
        self.assertEqual(te.MANAGED_ACTIONS, tuple(a for a in sorted(te.KNOWN_ACTIONS) if a != "feedback"))
        before = self.doc()["updated_at"]
        for action, extra in MINIMAL.items():
            code, out, err = self.append(action, *extra)
            self.assertEqual(code, 0, f"{action}: {err}")
            self.assertIn("已追加", out)
            last = self.events()[-1]
            self.assertEqual((last["action"], last["role"], last["step"]), (action, "agent", 3), action)
            self.assertIsInstance(last["ts"], int)
            self.assertGreater(last["ts"], 1_600_000_000_000)
            self.assertEqual(last["output"], "给用户看的结论")
        self.assertEqual(len(self.events()), len(MINIMAL))
        self.assertNotEqual(self.doc()["updated_at"], before)

    def test_report_event_syncs_top_level_report_file(self):
        code, out, _ = self.append("report", *MINIMAL["report"], step=6)
        self.assertEqual(code, 0)
        self.assertEqual(self.doc()["report_file"], "2026-12-30-te-demo.report.md")
        self.assertIn("联动：report_file", out)

    def test_hit_event_merges_case_into_cases_used_and_active_case(self):
        code, _, err = self.append("hit", *MINIMAL["hit"])
        self.assertEqual(code, 0, err)
        doc = self.doc()
        self.assertEqual(doc["active_case"], "VLLM-ASC-1")
        self.assertEqual(doc["cases_used"], [{"id": "VLLM-ASC-1", "compat_state": "match",
                                              "used_fields": ["root_cause", "fix"]}])
        code, _, err = self.append("hit", "--fields-json", '{"case":"VLLM-ASC-1","used_fields":["diagnosis","fix"]}')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.doc()["cases_used"], [{"id": "VLLM-ASC-1", "compat_state": "match",
                                                     "used_fields": ["diagnosis", "fix"]}])

    def test_hit_rejects_placeholder_and_prose_in_case(self):
        code, _, err = self.append("hit", "--fields-json", '{"case":"pending-investigation"}')
        self.assertEqual(code, 2)
        self.assertIn("真实 case id", err)
        self.assertIn("pending-investigation", err)
        code, _, err = self.append("hit", "--fields-json", '{"case":"上游案在 #19191"}')
        self.assertEqual(code, 2)
        self.assertIn("真实 case id", err)

    def test_step_is_required_when_current_step_is_unusable(self):
        code, _, err = self.cli("append", SID, "--action", "miss", "--reason", "x", "--output", "y")
        self.assertEqual(code, 2)
        self.assertIn("current_step", err)
        self.assertIn("--step", err)
        self.assertEqual(self.events(), [])
        code, _, _ = self.cli("set", SID, "--set-json", '{"current_step":2}')
        self.assertEqual(code, 0)
        code, _, err = self.cli("append", SID, "--action", "miss", "--reason", "x", "--output", "y")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["step"], 2)

    def test_output_is_mandatory(self):
        code, _, err = self.cli("append", SID, "--step", "2", "--action", "miss", "--reason", "x")
        self.assertEqual(code, 2)
        self.assertIn("--output", err)

    def test_fields_file_and_json_are_equivalent(self):
        f = self.traces / "fields.json"
        f.write_text(json.dumps({"namespace": "inference/vllm-ascend/", "category": "interrupt"}),
                     encoding="utf-8")
        code, _, err = self.cli("append", SID, "--step", "2", "--action", "triage_semantic",
                                "--output", "x", "--fields-file", str(f))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["namespace"], "inference/vllm-ascend/")

    def test_existing_events_and_block_scalars_survive(self):
        self.path.write_text(self.path.read_text(encoding="utf-8").replace(
            "trace: []", 'trace:\n  - {role: user, step: 1, content: "贴了栈"}\nnote_block: |\n  status: resolved\n'),
            encoding="utf-8")
        code, _, err = self.cli("append", SID, "--step", "5", "--action", "miss", "--reason", "x", "--output", "y")
        self.assertEqual(code, 0, err)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('  - {role: user, step: 1, content: "贴了栈"}', text)
        self.assertIn("note_block: |\n  status: resolved", text)
        self.assertEqual(self.events()[0]["role"], "user")


class RejectionTest(Base):
    """枚举、必填与轴字段：非零退出、stderr 给合法取值、文件字节不变。"""

    def setUp(self):
        super().setUp()
        self.before = self.path.read_bytes()

    def unchanged(self, code, err, *needles):
        self.assertEqual(code, 2, err)
        for needle in needles:
            self.assertIn(needle, err)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_unknown_action_lists_legal_values(self):
        code, _, err = self.cli("append", SID, "--step", "1", "--action", "guess", "--output", "x")
        self.unchanged(code, err, "action 不合法", "'guess'", "triage", "external_lookup")

    def test_feedback_action_points_to_transition_entry(self):
        code, _, err = self.cli("append", SID, "--step", "6", "--action", "feedback", "--output", "x",
                                "--fields-json", '{"outcome":"resolved"}')
        self.unchanged(code, err, "trace_transition.py", "--field report")

    def test_invalid_purpose_outcome_and_capability(self):
        base = ("--step", "2", "--output", "x")
        code, _, err = self.cli("append", SID, "--action", "reference_lookup", *base,
                                "--fields-json", '{"purpose":"lookup","outcome":"hit"}')
        self.unchanged(code, err, "purpose='lookup'", "collect", "cross_domain")
        code, _, err = self.cli("append", SID, "--action", "reference_lookup", *base,
                                "--fields-json", '{"purpose":"fix","outcome":"ok"}')
        self.unchanged(code, err, "outcome='ok'", "hit | miss | skipped")
        code, _, err = self.cli("append", SID, "--action", "external_lookup", *base,
                                "--fields-json", '{"capability":"vllm_code","outcome":"hit"}')
        self.unchanged(code, err, "capability='vllm_code'", "upstream-fix", "versioned-code")

    def test_capability_vocabulary_comes_from_types_yaml(self):
        types = yaml.safe_load((ROOT / "references" / "_types.yaml").read_text(encoding="utf-8"))
        self.assertEqual(set(te.KNOWN_CAPABILITIES), set(types["external_capabilities"]))
        code, _, err = self.cli("append", SID, "--action", "external_lookup", "--step", "5", "--output", "x",
                                "--fields-json", json.dumps({"capability": sorted(types["external_capabilities"])[0],
                                                             "outcome": "miss", "reason": "查了没有"}))
        self.assertEqual(code, 0, err)

    def test_missing_required_fields(self):
        code, _, err = self.cli("append", SID, "--step", "2", "--action", "triage", "--output", "x",
                                "--fields-json", '{"routed":["a/"]}')
        self.unchanged(code, err, "缺必填字段", "workload_type", "workload_type_source")
        code, _, err = self.cli("append", SID, "--step", "2", "--action", "reference_lookup", "--output", "x",
                                "--fields-json", '{"purpose":"fix"}')
        self.unchanged(code, err, "缺必填字段", "outcome")

    def test_conditional_rules(self):
        base = ("--step", "5", "--output", "x")
        code, _, err = self.cli("append", SID, "--action", "reference_lookup", *base,
                                "--fields-json", '{"purpose":"signature","outcome":"skipped"}')
        self.unchanged(code, err, "outcome=skipped", "reason")
        code, _, err = self.cli("append", SID, "--action", "external_lookup", *base,
                                "--fields-json", '{"capability":"upstream-fix","outcome":"skipped","reason":"offline"}')
        self.unchanged(code, err, "reason 取", "probe-failed", "not-configured")
        code, _, err = self.cli("append", SID, "--action", "source_analysis", *base,
                                "--fields-json", '{"tool_calls":["x: y"],"verify":"miss","repo":"a/b"}')
        self.unchanged(code, err, "verify=miss", "ref", "fetch_exit")
        code, _, err = self.cli("append", SID, "--action", "load_full", *base,
                                "--fields-json", '{"candidates":["A-1","B-2"],"considered_candidates":["A-1"]}')
        self.unchanged(code, err, "considered_candidates", "B-2")
        code, _, err = self.cli("append", SID, "--action", "triage", *base,
                                "--fields-json", '{"routed":[],"workload_type":"training",'
                                                 '"workload_type_source":"user","domain":"hardware"}')
        self.unchanged(code, err, "domain=hardware", "layer")

    def test_unknown_event_field_is_rejected_with_allowed_list(self):
        code, _, err = self.cli("append", SID, "--step", "3", "--action", "quickly_check", "--output", "x",
                                "--fields-json", '{"case":"VLLM-ASC-1","score":0.9}')
        self.unchanged(code, err, "不认识字段 'score'", "schema quickly_check")

    def test_auto_fields_in_fields_json_are_rejected(self):
        code, _, err = self.cli("append", SID, "--step", "3", "--action", "quickly_check", "--output", "x",
                                "--fields-json", '{"case":"VLLM-ASC-1","ts":1,"step":5}')
        self.unchanged(code, err, "ts", "自动填")

    def test_axis_and_content_fields_do_not_go_into_events(self):
        base = ("--step", "6", "--output", "x", "--action", "miss", "--reason", "r")
        for key in ("status", "summary", "incident_env", "upstream_timeline", "feedback"):
            code, _, err = self.cli("append", SID, *base, "--fields-json", json.dumps({key: "v"}))
            self.assertEqual(code, 2, (key, err))
            self.assertIn(f"{key} 是 trace_transition.py 管的顶层字段", err)
            self.assertIn("python3 scripts/trace_transition.py", err)

    def test_report_file_with_prefix_is_rejected(self):
        code, _, err = self.cli("append", SID, "--step", "6", "--action", "report", "--output", "x",
                                "--fields-json", '{"report_file":"traces/x.report.md"}')
        self.unchanged(code, err, "只写文件名", "traces/ 前缀")

    def test_json_error_payload_is_structured(self):
        code, out, err = self.cli("append", SID, "--step", "1", "--action", "guess", "--output", "x", "--json")
        self.assertEqual(code, 2)
        self.assertEqual(err, "")
        payload = json.loads(out)
        self.assertEqual(payload["code"], "E_SCHEMA")
        self.assertIn("action 不合法", payload["message"])
        self.assertIn("triage", payload["requirements"])

    def test_missing_trace_is_not_found(self):
        code, _, err = self.cli("append", "other-sid", "--step", "1", "--action", "miss", "--reason", "x",
                                "--output", "y")
        self.assertEqual(code, 6)
        self.assertIn("不在这台机器上", err)


class SetTest(Base):
    def test_named_flags_write_each_field(self):
        code, out, err = self.cli(
            "set", SID,
            "--cases-used", "VLLM-ASC-2:mismatch:symptoms+quickly_check,VLLM-ASC-1:match:diagnosis+root_cause+fix",
            "--active-case", "VLLM-ASC-1",
            "--exclude-case", "VLLM-ASC-3:diagnosis 检查项 mismatch 且无 fix_on_mismatch",
            "--workload-type", "inference", "--workload-type-source", "evidence",
            "--external-evidence", "on", "--report-file", "x.report.md",
            "--last-action", "等 npu-smi 输出",
            "--add-candidate-json", '{"kind":"reference","summary":"可复用事实","evidence":"事件 3",'
                                    '"suggested_skill":"to-reference","status":"proposed"}')
        self.assertEqual(code, 0, err)
        self.assertIn("已更新：", out)
        self.assertIn("理由没有落盘", err)   # exclude-case 的理由只提示，不静默丢
        doc = self.doc()
        self.assertEqual(doc["cases_used"], [
            {"id": "VLLM-ASC-2", "compat_state": "mismatch", "used_fields": ["symptoms", "quickly_check"]},
            {"id": "VLLM-ASC-1", "compat_state": "match", "used_fields": ["diagnosis", "root_cause", "fix"]}])
        self.assertEqual(doc["active_case"], "VLLM-ASC-1")
        self.assertEqual(doc["excluded_cases"], ["VLLM-ASC-3"])
        self.assertEqual(doc["workload_type"], "inference")
        self.assertEqual(doc["workload_type_source"], "evidence")
        self.assertEqual(doc["external_evidence"], "on")
        self.assertEqual(doc["report_file"], "x.report.md")
        self.assertEqual(doc["last_action"], "等 npu-smi 输出")
        self.assertEqual(doc["sediment_candidates"], [{"kind": "reference", "summary": "可复用事实", "evidence": "事件 3",
                                                       "suggested_skill": "to-reference", "status": "proposed"}])

    def test_list_fields_merge_with_existing_values(self):
        self.cli("set", SID, "--exclude-case", "VLLM-ASC-3", "--add-candidate-json", '{"kind":"case","summary":"第一条"}')
        code, _, err = self.cli("set", SID, "--exclude-case", "VLLM-ASC-4", "--exclude-case", "VLLM-ASC-3",
                                "--add-candidate-json", '{"kind":"case","summary":"第一条"}',
                                "--add-candidate-json", '{"kind":"triage","summary":"第二条","status":"drafted"}',
                                "--cases-used", "VLLM-ASC-1:match:fix")
        self.assertEqual(code, 0, err)
        doc = self.doc()
        self.assertEqual(doc["excluded_cases"], ["VLLM-ASC-3", "VLLM-ASC-4"])
        self.assertEqual([c["summary"] for c in doc["sediment_candidates"]], ["第一条", "第二条"])
        code, _, err = self.cli("set", SID, "--cases-used", "VLLM-ASC-1:mismatch:quickly_check", "--set-json",
                                '{"cases_used":[{"id":"VLLM-ASC-2","compat_state":"unknown","used_fields":["symptoms"]}]}')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.doc()["cases_used"], [
            {"id": "VLLM-ASC-1", "compat_state": "mismatch", "used_fields": ["quickly_check"]},
            {"id": "VLLM-ASC-2", "compat_state": "unknown", "used_fields": ["symptoms"]}])

    def test_set_json_covers_other_runtime_fields(self):
        code, _, err = self.cli("set", SID, "--set-json",
                                '{"domain":"hardware","layer":"board","nodes":8,"current_step":4,'
                                '"ended_at":"2026-12-30T11:00:00+08:00","topology":"roce"}')
        self.assertEqual(code, 0, err)
        doc = self.doc()
        self.assertEqual((doc["domain"], doc["layer"], doc["nodes"], doc["current_step"]),
                         ("hardware", "board", 8, 4))
        self.assertEqual(doc["ended_at"], "2026-12-30T11:00:00+08:00")
        self.assertIn("nodes: 8\n", self.path.read_text(encoding="utf-8"))
        payload = json.loads(self.cli("set", SID, "--last-action", "等 npu-smi 输出", "--json")[1])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["changed"], ["last_action", "updated_at"])
        self.assertEqual(self.doc()["last_action"], "等 npu-smi 输出")

    def test_axis_and_content_fields_are_rejected_with_pointer(self):
        before = self.path.read_bytes()
        for key in ("status", "ending", "transitions", "reports", "reviews", "revisions", "sedimented",
                    "feedback", "summary", "severity", "fix_emitted", "stop_reason",
                    "incident_env", "incident_timeline", "failure_process", "upstream_timeline"):
            code, _, err = self.cli("set", SID, "--set-json", json.dumps({key: "v"}))
            self.assertEqual(code, 2, (key, err))
            self.assertIn(f"{key} 归 trace_transition.py 管", err, key)
            self.assertIn("python3 scripts/trace_transition.py", err, key)
        self.assertEqual(self.path.read_bytes(), before)

    def test_begin_only_and_unknown_fields_are_rejected(self):
        for key in ("session_id", "origin", "harness_session", "kb_rev", "tokens"):
            code, _, err = self.cli("set", SID, "--set-json", json.dumps({key: "v"}))
            self.assertEqual(code, 2, (key, err))
            self.assertIn(f"{key} 不在这里写", err)
        code, _, err = self.cli("set", SID, "--set-json", '{"root_cause_status":"x"}')
        self.assertEqual(code, 2)
        self.assertIn("不在运行期白名单里", err)
        self.assertIn("root_cause_domain", err)

    def test_produced_candidate_belongs_to_transition_entry(self):
        code, _, err = self.cli("set", SID, "--add-candidate-json",
                                '{"kind":"reference","summary":"s","status":"produced","ref_id":"x"}')
        self.assertEqual(code, 2)
        self.assertIn("produced", err)
        self.assertIn("--field candidate", err)

    def test_invalid_values_are_rejected_and_nothing_written(self):
        before = self.path.read_bytes()
        cases = [
            (["--active-case", "pending-investigation"], "真实 case id"),
            (["--workload-type", "both"], "training | inference | unknown"),
            (["--workload-type-source", "guess"], "evidence | user | framework | unknown"),
            (["--external-evidence", "maybe"], "external_evidence='maybe'"),
            (["--report-file", "traces/x.md"], "只写文件名"),
            (["--cases-used", "VLLM-ASC-1:match"], "<id>:<compat_state>:<字段+字段>"),
            (["--cases-used", "VLLM-ASC-1:fine:fix"], "match | mismatch | unknown"),
            (["--cases-used", "VLLM-ASC-1:match:"], "used_fields"),
            (["--add-candidate-json", '{"kind":"essay","summary":"s"}'], "case | reference | triage"),
            (["--add-candidate-json", '{"kind":"case","evidence":"e"}'], "summary 必填"),
            (["--set-json", '{"current_step":9}'], "0–6"),
            (["--set-json", '{"ended_at":"yesterday"}'], "ISO 8601"),
            (["--set-json", '{"nodes":"8"}'], "整数或 null"),
        ]
        for args, needle in cases:
            code, _, err = self.cli("set", SID, *args)
            self.assertEqual(code, 2, (args, err))
            self.assertIn(needle, err, args)
        self.assertEqual(self.path.read_bytes(), before)

    def test_set_without_fields_is_usage_error(self):
        code, _, err = self.cli("set", SID)
        self.assertEqual(code, 2)
        self.assertIn("至少给一个", err)

    def test_hit_then_set_cases_used_keeps_hit_entry(self):
        self.append("hit", "--fields-json", '{"case":"VLLM-ASC-1"}')
        code, _, err = self.cli("set", SID, "--cases-used", "VLLM-ASC-2:unknown:quickly_check")
        self.assertEqual(code, 0, err)
        self.assertEqual([c["id"] for c in self.doc()["cases_used"]], ["VLLM-ASC-1", "VLLM-ASC-2"])


class SchemaTest(unittest.TestCase):
    def run_schema(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = te.main(["schema", *args])
        return code, out.getvalue()

    def test_text_lists_every_action_with_required_and_optional(self):
        code, text = self.run_schema()
        self.assertEqual(code, 0)
        self.assertIn(str(len(te.ACTIONS)), text)
        for action in te.ACTIONS:
            self.assertIn(f"{action} ——", text)
        self.assertIn("必填：output、routed、workload_type、workload_type_source", text)
        self.assertIn("枚举：purpose=", text)
        self.assertIn("set 可写的运行期顶层字段", text)
        self.assertIn("给了就拒的顶层字段", text)

    def test_single_action_text_and_json(self):
        code, text = self.run_schema("external_lookup")
        self.assertEqual(code, 0)
        self.assertIn("capability=", text)
        self.assertIn("upstream-fix", text)
        code, out = self.run_schema("hit", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["required"], ["output", "case"])
        self.assertIn("used_fields", payload["optional"])

    def test_all_json_is_structured(self):
        _code, out = self.run_schema("--json")
        payload = json.loads(out)
        self.assertEqual(set(payload["actions"]), set(te.ACTIONS))
        self.assertEqual(payload["actions"]["triage"]["enums"]["workload_type"], ["training", "inference", "unknown"])
        self.assertEqual(payload["actions"]["reference_lookup"]["enums"]["purpose"], sorted(te.KNOWN_PURPOSES))
        self.assertIn("cases_used", payload["top_level"])
        self.assertIn("summary", payload["rejected"])

    def test_unknown_action_is_usage_error(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = te.main(["schema", "guess"])
        self.assertEqual(code, 2)
        self.assertIn("action 不合法", err.getvalue())
        self.assertIn("triage", err.getvalue())


class EndToEndTest(Base):
    """写完的单能过收尾门禁与字段校验：事件 output 齐、顶层无未登记字段。"""

    def test_verify_trace_status_passes_after_event_cli_writes(self):
        self.cli("set", SID, "--external-evidence", "on", "--set-json", '{"current_step":2}')
        self.append("triage", *MINIMAL["triage"])
        self.append("reference_lookup", "--fields-json",
                    '{"purpose":"signature","outcome":"skipped","ref_id":null,'
                    '"reason":"报错是框架自定义断言文本，无检索键"}')
        self.cli("set", SID, "--set-json", '{"current_step":3}')
        self.append("load_index", *MINIMAL["load_index"])
        self.append("quickly_check", *MINIMAL["quickly_check"])
        self.append("load_full", *MINIMAL["load_full"])
        self.cli("set", SID, "--cases-used", "VLLM-ASC-2:mismatch:quickly_check")
        self.cli("set", SID, "--set-json", '{"current_step":5}')
        self.append("external_lookup", "--fields-json", '{"capability":"upstream-fix","outcome":"miss",'
                                                          '"reason":"按 PR 号查，无修复记录"}')
        self.append("source_analysis", *MINIMAL["source_analysis"])
        self.append("hit", *MINIMAL["hit"])
        self.cli("set", SID, "--set-json", '{"current_step":6}')
        self.append("report", *MINIMAL["report"])
        known = vt.known_top_level(ROOT)
        self.assertEqual(set(self.doc()) - known - vt.LEGACY_TOP_LEVEL, set(),
                         "trace_event 写出的顶层字段都要在 example 里登记")

        def close(*argv):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return tt.main([SID, *argv, "--by", "agent", "--traces", str(self.traces)])

        self.assertEqual(close("--field", "report", "--report-source", "field", "--report-result",
                               "from_report", "--report-note", "工程师按报告回滚后恢复"), 0)
        self.assertEqual(close("--to", "resolved", "--stop-reason", "resolved_confirmed",
                               "--severity", "benign", "--fix-emitted", "true",
                               "--summary", "推理侧 HCCL 超时，命中 VLLM-ASC-1"), 0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vt.main(["--root", str(ROOT), "--traces", str(self.traces), "--all"])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        self.assertIn("0 条违规", out.getvalue())
        self.assertEqual(self.doc()["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
