"""Groom 候选检索：只在快照内查、候选有界、弱证据不排除、无候选不编造。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    git, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-cand-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = init_repo(base / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-LINK.yaml",
                   cid="CASE-LINK", title="HCCL collective timeout caused by network link down",
                   symptoms=("HCCL timeout during allreduce", "network link down on NPU"),
                   root_cause="network link failure causes HCCL collective timeout",
                   fix="check switch port and link", tags=("hccl", "network", "timeout"))
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-OOM.yaml",
                   cid="CASE-OOM", title="KV cache OOM at startup",
                   symptoms=("NPU out of memory",), root_cause="KV cache too large",
                   fix="reduce max model len", tags=("oom", "kv-cache"))
        write_case(self.repo, "knowledge/common/interrupt/CASE-PORT.yaml",
                   cid="CASE-PORT", title="HCCL communication timeout due to port conflict",
                   symptoms=("HCCL init timeout", "port already in use"),
                   root_cause="HCCL port conflict", fix="change port range",
                   tags=("hccl", "port"))
        write_case(self.repo, "knowledge/training/verl/interrupt/CASE-VERL.yaml",
                   cid="CASE-VERL", title="GRPO HCCL timeout after link flap",
                   symptoms=("collective timeout", "link flap"),
                   root_cause="interconnect interruption blocks collective communication",
                   fix="restore interconnect", tags=("hccl", "collective", "link"))
        make_index(self.repo)
        self.meta = write_json(base / "meta.json", snapshot_meta(self.repo))
        self.draft = write_draft(
            self.repo, key="draft-link",
            cid="DRAFT-LINK",
            title="网络链路中断导致集合通信卡住",
            symptoms=("HCCL timeout during allreduce", "interconnect interruption blocked collective communication"),
            root_cause="网络链路故障导致 HCCL 超时",
            fix="恢复链路后重启", tags=("hccl", "network", "link"),
        )
        self.out = base / "work.json"

    def _run(self, *extra):
        return run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                      "--draft", str(self.draft), "--out", str(self.out), *extra)

    def test_finds_paraphrase_and_excludes_unrelated(self):
        p = self._run("--top", "3")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(self.out.read_text(encoding="utf-8"))
        order = doc["orders"][0]
        ids = [c["id"] for c in order["candidates"]]
        self.assertLessEqual(len(ids), 3)
        self.assertIn("CASE-LINK", ids)
        self.assertNotIn("CASE-OOM", ids)
        self.assertGreater(order["omitted_candidates"], 0)
        self.assertTrue(all(c.get("root_cause") for c in order["candidates"]))

    def test_complete_candidates_keep_tail_evidence_and_late_conditions(self):
        import yaml
        path = self.repo / "knowledge/inference/vllm-ascend/interrupt/CASE-LINK.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        case = data["cases"][0]
        case["root_cause"] = "根因" * 300 + "仅双机复现"
        case["fix"] = "修复" * 300 + "需要重启"
        case["symptoms"] += ["长日志" * 100 + "末尾报错"] * 5
        case["diagnosis"] *= 3
        case["diagnosis"].append({"check": "观测" * 200 + "第 4 步才看到链路断开", "rollback": "恢复配置"})
        case["quickly_check"]["fallback"] = {"expected": "regex:link down"}
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        p = self._run()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        order = json.loads(self.out.read_text(encoding="utf-8"))["orders"][0]
        candidate = next(c for c in order["candidates"] if c["id"] == "CASE-LINK")
        for field, value in case.items():
            self.assertEqual(candidate[field], value, field)
        p = run_py(self.repo, "scripts/groom_candidates.py", "--view", str(self.out))
        self.assertEqual(p.returncode, 0, p.stderr)
        view = json.loads(p.stdout)
        first = next(c for c in view["candidates"] if c["id"] == "CASE-LINK")
        self.assertEqual(first["root_cause"], case["root_cause"])
        self.assertEqual(first["fix"], case["fix"])
        self.assertEqual(first["symptoms"], case["symptoms"])
        self.assertNotIn("diagnosis", first)
        self.assertIn("diagnosis", view["detail_fields"]["CASE-LINK"])
        p = run_py(self.repo, "scripts/groom_candidates.py", "--view", str(self.out),
                   "--details", "CASE-LINK")
        self.assertEqual(p.returncode, 0, p.stderr)
        details = json.loads(p.stdout)["details"]
        self.assertEqual(len(details), 1)
        self.assertEqual({**first, **details[0]}, candidate)

    def test_agent_view_preserves_binding_and_rejects_mixed_inputs(self):
        self.assertEqual(self._run().returncode, 0)
        order = json.loads(self.out.read_text(encoding="utf-8"))["orders"][0]
        ids = [c["id"] for c in order["candidates"]]
        self.assertGreater(len(ids), 1)
        write_json(self.out, order)
        original = self.out.read_bytes()
        cmd = ("scripts/groom_candidates.py", "--view", str(self.out))
        p = run_py(self.repo, *cmd)
        self.assertEqual(p.returncode, 0, p.stderr)
        view = json.loads(p.stdout)
        self.assertEqual(view["work_order_id"], order["work_order_id"])
        self.assertEqual(view["draft"], order["draft"])
        self.assertEqual(view["snapshot"]["commit"], order["snapshot"]["commit"])
        self.assertEqual([c["id"] for c in view["candidates"]], ids)
        self.assertLess(len(p.stdout), len(json.dumps(order, ensure_ascii=False, separators=(",", ":"))))
        p = run_py(self.repo, *cmd, "--details", *ids)
        self.assertEqual(p.returncode, 0, p.stderr)
        details = json.loads(p.stdout)
        self.assertEqual(details["work_order_id"], view["work_order_id"])
        joined = [{**c, **d} for c, d in zip(view["candidates"], details["details"])]
        self.assertEqual(joined, order["candidates"])
        self.assertEqual(run_py(self.repo, *cmd, "--details", "NOT-IN-ORDER").returncode, 2)
        for option in ("--top", "--min-candidates"):
            self.assertEqual(run_py(self.repo, *cmd, option, "1").returncode, 2)
        self.assertEqual(self.out.read_bytes(), original)
        write_json(self.out, {"orders": [order, order]})
        self.assertEqual(run_py(self.repo, *cmd).returncode, 2)
        order["candidates"][0]["diagnosis"] = []
        write_json(self.out, order)
        self.assertEqual(run_py(self.repo, *cmd).returncode, 2)

    def test_brief_view_keeps_all_ids_and_can_recover_every_field_once(self):
        self.assertEqual(self._run().returncode, 0)
        order = json.loads(self.out.read_text(encoding="utf-8"))["orders"][0]
        ids = [c["id"] for c in order["candidates"]]
        cmd = ("scripts/groom_candidates.py", "--view", str(self.out))
        base = run_py(self.repo, *cmd)
        first = run_py(self.repo, *cmd, "--brief")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertLess(len(first.stdout), len(base.stdout))
        view = json.loads(first.stdout)
        self.assertEqual(view["draft"], order["draft"])
        self.assertEqual([c["id"] for c in view["candidates"]], ids)
        for c, original in zip(view["candidates"], order["candidates"]):
            self.assertNotIn("diagnosis", c)
            self.assertNotIn("symptoms", c)
            for field in ("root_cause", "fix", "namespace", "title"):
                self.assertEqual(c[field], original[field])
        p = run_py(self.repo, *cmd, "--brief", "--details", *reversed(ids))
        self.assertEqual(p.returncode, 0, p.stderr)
        details = json.loads(p.stdout)
        self.assertEqual(view["mode"], details["mode"])
        self.assertEqual(view["work_order_id"], details["work_order_id"])
        self.assertEqual(details["work_order_id"], order["work_order_id"])
        for first, extra, full in zip(view["candidates"], details["details"], order["candidates"]):
            self.assertEqual(first.keys() & extra.keys(), {"id"})
            self.assertEqual({**first, **extra}, full)
        self.assertEqual(run_py(self.repo, *cmd, "--brief", "--details", "INVALID").returncode, 2)
        self.assertEqual(self._run("--brief").returncode, 2)

    def test_agent_inputs_isolate_drafts_and_reconstruct_candidates(self):
        other = write_draft(self.repo, key="other", cid="DRAFT-OTHER", title="other HCCL timeout")
        other.with_name("other.md").write_text("other case only", encoding="utf-8")
        self.draft.with_name("draft-link.md").write_text("故障原因及反例", encoding="utf-8")
        p = self._run("--agent-inputs", "--draft", str(other))
        self.assertEqual(p.returncode, 0, p.stderr)
        orders = json.loads(self.out.read_text(encoding="utf-8"))["orders"]
        self.assertEqual(len(orders), 2)
        for order in orders:
            key = order["draft"]["draft_key"]
            folder = self.out.parent / "agents" / order["work_order_id"]
            packet = json.loads((folder / "input.json").read_text(encoding="utf-8"))
            self.assertIn(order["work_order_id"], p.stdout)
            self.assertEqual(packet["header"]["draft_key"], key)
            self.assertNotIn("case_file", packet["draft"])
            self.assertEqual(packet["draft"]["diagnosis"], order["draft"]["diagnosis"])
            text = "故障原因及反例" if key == "draft-link" else "other case only"
            self.assertEqual(packet["sources"], {f"{key}.md": [text]})
            self.assertNotIn(text, p.stdout)
            ids = [c["id"] for c in order["candidates"]]
            self.assertEqual(packet["header"]["candidate_ids"], ids)
            self.assertEqual(len(packet["candidates"]), len(ids))
            for i, candidate in enumerate(packet["candidates"], 1):
                self.assertNotIn("diagnosis", candidate)
                more = json.loads((folder / f"{i}.json").read_text(encoding="utf-8"))
                self.assertEqual(packet["detail_chars"][i-1],
                                 len((folder / f"{i}.json").read_text(encoding="utf-8")))
                self.assertEqual(more["work_order_id"], order["work_order_id"])
                self.assertEqual(candidate["id"], more["candidate"]["id"])
                self.assertEqual({**candidate, **more["candidate"]}, order["candidates"][i-1])
        self.assertEqual(run_py(self.repo, "scripts/groom_candidates.py", "--view", str(self.out),
                                "--agent-inputs").returncode, 2)

    def test_large_source_keeps_complete_material_for_manual_review(self):
        path = self.draft.with_name("draft-link.md")
        path.write_text("材料" * 25000 + "结尾反证", encoding="utf-8")
        p = self._run("--agent-inputs")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("材料过长", p.stdout)
        order = json.loads(self.out.read_text(encoding="utf-8"))["orders"][0]
        self.assertIn(path.name, order["draft"]["source_hashes"])
        self.assertIn("勿自动派发", p.stdout)
        folder = self.out.parent / "agents" / order["work_order_id"]
        packet = json.loads((folder / "input.json").read_text(encoding="utf-8"))
        self.assertEqual(packet["sources"][path.name], [path.read_text(encoding="utf-8")])
        self.assertEqual(packet["header"]["work_order_id"], order["work_order_id"])
        self.assertTrue((folder / "1.json").is_file())

    def test_malformed_source_blocks_only_its_own_input(self):
        other = write_draft(self.repo, key="other", cid="DRAFT-OTHER", title="other HCCL timeout")
        self.draft.with_name("draft-link.sources.yaml").write_text("evidence_map: [", encoding="utf-8")
        p = self._run("--agent-inputs", "--draft", str(other))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("draft-link: 未派发", p.stdout)
        orders = json.loads(self.out.read_text(encoding="utf-8"))["orders"]
        self.assertEqual(len(orders), 2)
        for order in orders:
            folder = self.out.parent / "agents" / order["work_order_id"]
            self.assertEqual((folder / "input.json").exists(), order["draft"]["draft_key"] == "other")

    def test_unreadable_sources_skip_only_affected_drafts(self):
        import yaml
        bad = write_draft(self.repo, key="broken", cid="DRAFT-BAD", title="broken trace")
        data = yaml.safe_load(bad.read_text(encoding="utf-8"))
        data["cases"][0]["source_session"] = "broken"
        bad.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        (self.repo / "traces").mkdir(exist_ok=True)
        (self.repo / "traces/broken.yaml").write_text("trace: [", encoding="utf-8")
        other = write_draft(self.repo, key="encoding", cid="DRAFT-ENC", title="broken encoding")
        other.with_name("encoding.md").write_bytes(b"\xff")
        p = self._run("--agent-inputs", "--draft", str(bad), "--draft", str(other))
        self.assertEqual(p.returncode, 0, p.stderr)
        doc = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual([d["draft"]["draft_key"] for d in doc["orders"]], ["draft-link"])
        self.assertEqual({d["draft"] for d in doc["skipped"]}, {"broken", "encoding"})
        self.assertEqual(p.stdout.count("来源无法读取"), 2)
        self.assertEqual(self._run("--draft", str(bad)).returncode, 2)

    def test_agent_sources_match_quote_validator_and_do_not_include_trace_metadata(self):
        import yaml
        data = yaml.safe_load(self.draft.read_text(encoding="utf-8"))
        data["cases"][0]["source_session"] = "demo"
        self.draft.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        (self.repo / "traces").mkdir(exist_ok=True)
        (self.repo / "traces/demo.yaml").write_text(
            "trace:\n- role: agent\n  reason: agent-only\n- role: user\n"
            "  evidence:\n    inline: ['issue #42', 'user-observation']\n"
            "    quotes: [{file: private-path, line: 23, quote: first}, {quote: second}]\n", encoding="utf-8")
        self.draft.with_name("draft-link.sources.yaml").write_text(
            "evidence_map:\n  a: {origin: private-id, claim: paraphrase, quote: observed}\n"
            "  b: {origin: private-log, claim: guess, quote: [link_stat, 单 lane, 分侧检查]}\n",
            encoding="utf-8")
        p = self._run("--agent-inputs")
        self.assertEqual(p.returncode, 0, p.stderr)
        order = json.loads(self.out.read_text(encoding="utf-8"))["orders"][0]
        folder = self.out.parent / "agents" / order["work_order_id"]
        packet = json.loads((folder / "input.json").read_text(encoding="utf-8"))
        self.assertEqual(packet["sources"], {"trace:2": ["user-observation", "first", "second"],
                                              "map:a": ["observed"], "map:b": ["link_stat", "单 lane", "分侧检查"]})

    def test_cross_namespace_common_is_available(self):
        p = self._run("--top", "4")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(self.out.read_text(encoding="utf-8"))
        ids = [c["id"] for c in doc["orders"][0]["candidates"]]
        # common/ 的 HCCL 端口冲突是跨框架权威记录，应在有界候选里被看到
        self.assertIn("CASE-PORT", ids)

    def test_hard_cap_even_if_asked_for_more(self):
        p = self._run("--top", "99")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertLessEqual(len(doc["orders"][0]["candidates"]), 8)

    def test_no_drafts_is_not_an_error(self):
        empty = init_repo(Path(self.tmp.name) / "empty")
        meta = write_json(Path(self.tmp.name) / "empty-meta.json", snapshot_meta(empty))
        p = run_py(empty, "scripts/groom_candidates.py", "--snapshot", str(meta), "--all")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("没有草稿", p.stdout)

    def test_missing_index_fails_closed(self):
        bad = init_repo(Path(self.tmp.name) / "bad")
        write_draft(bad, key="bad-draft", cid="BAD-1", title="HCCL timeout")
        meta = write_json(Path(self.tmp.name) / "bad-meta.json", snapshot_meta(bad))
        p = run_py(bad, "scripts/groom_candidates.py", "--snapshot", str(meta), "--all")
        self.assertEqual(p.returncode, 2)

    def test_draft_not_in_inbox_still_works(self):
        outside = write_draft(Path(self.tmp.name) / "outside", key="outside",
                              cid="OUT-1", title="HCCL timeout link")
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(outside), "--out", str(self.out))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(self.out.exists())


if __name__ == "__main__":
    unittest.main()
