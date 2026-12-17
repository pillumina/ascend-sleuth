import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from evolve.workbench_attribution import (analyze, binding, catalog, history,
                                           trace_material, trace_step)
from evolve.trace_source import LocalTraceSource


def _trace(tmp_path, name="two", body="trace:\n- {action: triage}\n"):
    traces = tmp_path / "traces"
    traces.mkdir(exist_ok=True)
    (traces / f"{name}.yaml").write_text(body, encoding="utf-8")
    return LocalTraceSource(tmp_path)


class WorkbenchAttributionTest(unittest.TestCase):
    def test_trace_step_reads_matching_history_and_adjacent_context(self):
        root = self.tmp_path()
        source = _trace(root, body="trace:\n- {output: before}\n- {output: quoted, reason: check}\n- {content: after}\n")
        ref = source.list_traces()[0]
        payload = {"traceId": ref.id, "sha256": ref.sha256, "step": 2}
        result = trace_step(root, payload, source)
        self.assertEqual([row["position"] for row in result["events"]], [1, 2, 3])
        self.assertEqual(result["events"][1]["event"]["reason"], "check")
        for bad in (0, 4, True, "2"):
            with self.subTest(step=bad), self.assertRaisesRegex(ValueError, "越界"):
                trace_step(root, dict(payload, step=bad), source)
        for bad in ("../two", "missing", ["two"]):
            with self.subTest(trace=bad), self.assertRaisesRegex(ValueError, "不存在"):
                trace_step(root, dict(payload, traceId=bad), source)
        ref.path.write_text("trace:\n- {output: changed}\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "变化"):
            trace_step(root, payload, source)

    def tmp_path(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def test_selection_history_and_experiment_binding(self):
        tmp_path = self.tmp_path()
        traces = tmp_path / "traces"
        traces.mkdir()
        trace = traces / "one.yaml"
        trace.write_text("trace:\n- {action: attribution, component: routing, attribution_kind: execution, evidence: missed}\n", encoding="utf-8")
        source = LocalTraceSource(tmp_path)
        selected = catalog(tmp_path, source)["traces"]
        base = tmp_path / "runtime"
        first = analyze(tmp_path, base, selected, source)["result"]
        draft = {"target": "skill", "component": "diagnose.routing_hints",
                 "attribution": {key: first[key] for key in ("id", "snapshotId", "sourceId")}}
        assert binding(base, draft) == first
        assert binding(base, {}) is None
        trace.write_text("trace: []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            analyze(tmp_path, base, selected, source)
        second = analyze(tmp_path, base, catalog(tmp_path, source)["traces"], source)["result"]
        assert second["regions"] == []
        assert len(history(base)["results"]) == 2
        assert binding(base, draft) == first
        draft["component"] = "diagnose.trace_evidence"
        with self.assertRaisesRegex(ValueError, "region"):
            binding(base, draft)

    def test_invalid_selection_writes_no_history(self):
        tmp_path = self.tmp_path()
        source = LocalTraceSource(tmp_path)
        for selected in ([], None, [{"id": "../missing", "sha256": "bad"}]):
            with self.assertRaises(ValueError):
                analyze(tmp_path, tmp_path, selected, source)
        assert history(tmp_path)["results"] == []

    def test_catalog_reports_recorded_provenance_without_inventing(self):
        tmp_path = self.tmp_path()
        source = _trace(tmp_path, body=(
            "summary: \"veomni 性能慢\\n第二行\"\nkb_rev: abc123\nkb_rev_dirty: true\nmodel: m1\n"
            "detected_platform: A5\nworkload_type: training\nworkload_type_source: evidence\n"
            "trace:\n- {action: triage}\n- {action: attribution, component: routing}\n"))
        item = catalog(tmp_path, source)["traces"][0]
        assert item["title"] == "veomni 性能慢"
        assert item["knowledgeBase"] == {"rev": "abc123", "dirty": True, "remoteRev": None}
        facts = {fact["field"]: fact for fact in item["facts"]}
        assert facts["workload_type"]["trust"] == "verified"
        assert facts["platform"]["trust"] == "inferred"
        assert facts["framework"] == {"field": "framework", "value": None,
                                      "source": "trace_begin 推断", "trust": "unknown"}
        assert item["recordedAttributions"] == 1

    def test_trace_material_reads_producer_report_sessions_and_facts_without_loading_paths(self):
        tmp_path = self.tmp_path()
        source = _trace(tmp_path, body=(
            "trace_producer: dsh-trace-offload\ntrace_schema: v2\n"
            "report_mode: off\nreport_status: stale\nreport_basis_seq: 3\n"
            "report_basis_version: v1\nfacts_file: traces/.offload/two.facts.jsonl\n"
            "facts_count: 2\nrevisions:\n- {at: 2026-12-17}\n"
            "session_id: top-session\nharness_session: top-session\n"
            "trace:\n- {action: triage, harness_session: session-1}\n"
            "- {action: note, harness_session: session-2}\n"))
        item = trace_material(source.fetch_trace(source.list_traces()[0]), source.source_id)
        assert item["traceProducer"] == "dsh-trace-offload"
        assert item["traceSchema"] == "v2"
        assert item["reportMode"] == "off"
        assert item["reportStatus"] == "stale"
        assert item["reportBasisSeq"] == 3
        assert item["reportBasisVersion"] == "v1"
        assert item["factsCount"] == 2
        assert item["factsFile"] == "traces/.offload/two.facts.jsonl"
        assert item["revisionCount"] == 1
        assert item["topSession"] == "top-session"
        assert item["sessions"] == ["session-1", "session-2"]

    def test_rule_attribution_without_events_points_to_agent(self):
        tmp_path = self.tmp_path()
        source = _trace(tmp_path)
        result = analyze(tmp_path, tmp_path / "rt", catalog(tmp_path, source)["traces"], source)["result"]
        assert result["status"] == "no_recorded_attribution"
        assert result["regions"] == [] and result["trust"] == "recorded-evidence"

    def test_rule_attribution_lists_region_files_and_evidence(self):
        tmp_path = self.tmp_path()
        source = _trace(tmp_path, body="trace:\n- {action: attribution, component: routing, "
                                       "attribution_kind: execution, evidence: missed triage}\n")
        result = analyze(tmp_path, tmp_path / "rt", catalog(tmp_path, source)["traces"], source)["result"]
        region = result["regions"][0]
        assert result["status"] == "actionable"
        assert region["files"] == ["skills/diagnose/SKILL.md"]
        assert region["evidence"] == [{"traceId": "two", "kind": "execution", "hard": True,
                                       "evidence": "missed triage"}]

    def test_agent_attribution_round_trip_and_validation(self):
        tmp_path = self.tmp_path()
        import json
        from evolve.workbench_attribution import agent_import, agent_task
        source = _trace(tmp_path)
        base = tmp_path / "rt"
        selected = catalog(tmp_path, source)["traces"]
        task = agent_task(tmp_path, base, selected, source)
        assert "diagnose.routing_hints" in task["instruction"]
        assert "不要估算 confidence" in task["instruction"]
        assert "匹配的去重引文数/全部去重引文数" in task["instruction"]
        task_id = task["task"]["id"]
        assert history(base)["pending"][0]["written"] is False
        with self.assertRaisesRegex(ValueError, "not written"):
            agent_import(tmp_path, base, task_id, source)
        output = Path(task["task"]["outputPath"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps({"regions": [{"region": "nope", "evidence": "x"}]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unknown region"):
            agent_import(tmp_path, base, task_id, source)
        output.write_text(json.dumps({"summary": "路由漏问", "regions": [
            {"region": "diagnose.routing_hints", "evidence": "step 1 未追问负载", "confidence": 0.7,
             "traces": ["two"], "change": "补追问顺序"}]}), encoding="utf-8")
        result = agent_import(tmp_path, base, task_id, source)["result"]
        assert result["engine"] == "agent" and result["trust"] == "agent-inferred"
        assert result["regions"][0]["change"] == "补追问顺序"
        assert result["regions"][0]["explanation"] == {}
        assert "confidence" not in result["regions"][0]
        assert result["regions"][0]["agentConfidence"] == 0.7
        assert result["regions"][0]["citationVerification"]["rate"] is None
        assert result["regions"][0]["evidence"][0]["traceId"] == "two"
        assert history(base)["pending"] == []
        with self.assertRaisesRegex(ValueError, "already imported"):
            agent_import(tmp_path, base, task_id, source)
        draft = {"target": "skill", "component": "diagnose.routing_hints",
                 "attribution": {key: result[key] for key in ("id", "snapshotId", "sourceId")}}
        assert binding(base, draft)["id"] == result["id"]

    def test_agent_plain_explanation_survives_import_and_history(self):
        import json
        from evolve.workbench_attribution import agent_import, agent_task
        tmp_path = self.tmp_path()
        source = _trace(tmp_path)
        base = tmp_path / "rt"
        task = agent_task(tmp_path, base, catalog(tmp_path, source)["traces"], source)
        assert '"explanation"' in task["instruction"]
        assert "日常中文" in task["instruction"]
        assert "不编造问题或收益" in task["instruction"]
        explanation = {"title": "先问清是在训练还是推理", "problem": "记录没有说明在跑什么任务。",
                       "suggestion": "先问任务类型，再选检查方向。", "expectedBenefit": "希望减少查错方向。",
                       "uncertainty": "是否能减少错误还需要实验。"}
        output = Path(task["task"]["outputPath"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps({"summary": "有一处值得尝试的改进。", "regions": [{
            "region": "diagnose.routing_hints", "evidence": "缺少任务类型",
            "change": "完整建议保留任务类型检查的边界", "traces": ["two"],
            "explanation": dict(explanation, confidence=1)}]}, ensure_ascii=False), encoding="utf-8")
        result = agent_import(tmp_path, base, task["task"]["id"], source)["result"]
        region = result["regions"][0]
        assert region["explanation"] == explanation
        assert region["change"] == "完整建议保留任务类型检查的边界"
        assert region["citationVerification"]["rate"] is None
        assert result["trust"] == "agent-inferred"
        assert history(base)["results"][0] == result

    def test_agent_import_rejects_trace_changed_after_task(self):
        tmp_path = self.tmp_path()
        from evolve.workbench_attribution import agent_import, agent_task
        source = _trace(tmp_path)
        base = tmp_path / "rt"
        task = agent_task(tmp_path, base, catalog(tmp_path, source)["traces"], source)["task"]
        (tmp_path / "traces" / "two.yaml").write_text("trace: []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            agent_import(tmp_path, base, task["id"], source)


if __name__ == "__main__":
    unittest.main()
