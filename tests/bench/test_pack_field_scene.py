"""field-scene-v1 包测试：数据集、只读日志沙箱、七条一票否决、状态机与公共基元接线。"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "eval" / "bench" / "field-scene-v1"
SCRIPTS_DIR = PACK_DIR / "scripts"
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof, pack, run_task, scorers, tasks  # noqa: E402
from eval_bench.scorers import ScoreInput  # noqa: E402

state_machine = pack.load(SCRIPTS_DIR / "state_machine.py")
log_sandbox = pack.load(SCRIPTS_DIR / "log_sandbox.py")
score_field_scene = pack.load(SCRIPTS_DIR / "score_field_scene.py")
validate_dataset = pack.load(SCRIPTS_DIR / "validate_dataset.py")
run_field_scene = pack.load(SCRIPTS_DIR / "run_field_scene.py")


class TestDataset(unittest.TestCase):
    def test_pack_passes_validation(self) -> None:
        errors = validate_dataset.validate_pack(state_machine.PACK_DIR, validate_dataset.REPO_ROOT)
        self.assertEqual(errors, [])

    def test_manifest_counts_and_slices(self) -> None:
        manifest = state_machine.load_manifest()
        self.assertEqual(manifest["case_count"], 14)
        self.assertEqual(
            manifest["summary"]["by_slice"],
            {"log_noise": 6, "midway_correction": 4, "restricted_site": 4},
        )
        self.assertEqual(len(manifest["cases"]), 14)

    def test_every_sample_declares_inference_v1_source_and_zero_kb_overlap(self) -> None:
        manifest = state_machine.load_manifest()
        for entry in manifest["cases"]:
            kernel = entry["source_kernel"]
            self.assertEqual(kernel["tier"], "standard")
            self.assertEqual(entry["upstream_kb_overlap"], [])
            self.assertIn(kernel["sample_file"], entry["upstream_eval_overlap"])
            self.assertTrue(entry["upstream_eval_overlap_note"])
            sample = state_machine.load_sample(state_machine.PACK_DIR / entry["sample_file"])
            self.assertEqual(sample["slice"], entry["slice"])
            self.assertNotIn("#", str(sample["input"]["phenomenon"]))


def _validation_sleuth_root(tmp: Path, files: dict[str, str] | None = None) -> Path:
    root = tmp / "sleuth"
    infer_dir = root / "eval" / "bench" / "inference-v1"
    (infer_dir / "samples").mkdir(parents=True)
    real_manifest = json.loads(
        (ROOT / "eval" / "bench" / "inference-v1" / "manifest.json").read_text(encoding="utf-8"),
    )
    fs_manifest = state_machine.load_manifest()
    kernel_ids = {c["source_kernel"]["sample_id"] for c in fs_manifest["cases"]}
    cases = [c for c in real_manifest["cases"] if c["id"] in kernel_ids]
    (infer_dir / "manifest.json").write_text(
        json.dumps({"cases": cases}, ensure_ascii=False),
        encoding="utf-8",
    )
    for case in cases:
        sample_path = infer_dir / case["sample_file"]
        sample_path.parent.mkdir(parents=True, exist_ok=True)
        sample_path.write_text("id: placeholder\n", encoding="utf-8")
    for rel, content in (files or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


class TestOverlapAudit(unittest.TestCase):
    """field-scene 的重叠审计同样只认案例主体，并在报错里指认命中的文件路径。"""

    def test_incidental_mentions_are_not_coverage_and_subject_hit_names_the_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _validation_sleuth_root(
                Path(td),
                {
                    "knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-1767.yaml": (
                        "# 顺带提到 issue 1038\n"
                        "cases:\n"
                        "- id: VLLM-ASC-1767\n"
                        "  upstream:\n"
                        "  - repo: vllm-project/vllm-ascend\n"
                        "    issue: 1767\n"
                        "  references:\n"
                        "  - https://github.com/vllm-project/vllm-ascend/issues/1038\n"
                        "  diagnosis:\n"
                        "  - check: '同签名 issue #1038'\n"
                        "  verification:\n"
                        "    detail: '维护者结论来自 issue #1038'\n"
                        "  validation_record:\n"
                        "    note: '#1038'\n"
                    ),
                },
            )
            self.assertEqual(validate_dataset.validate_pack(state_machine.PACK_DIR, root), [])

            subject = root / "knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-1038.yaml"
            subject.parent.mkdir(parents=True, exist_ok=True)
            subject.write_text("cases:\n- id: VLLM-ASC-1038\n", encoding="utf-8")
            errors = validate_dataset.validate_pack(state_machine.PACK_DIR, root)
            self.assertTrue(errors)
            self.assertIn(subject.relative_to(root).as_posix(), "\n".join(errors))

    def test_stem_domain_ids_and_upstream_issue_count_as_subject(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _validation_sleuth_root(
                Path(td),
                {
                    "knowledge/training/mindspeed-llm/interrupt/MSLLM-1038.yaml": (
                        "cases:\n- id: MSLLM-1038\n"
                    ),
                    "knowledge/training/verl/interrupt/VERL-1043.yaml": (
                        "cases:\n- id: VERL-1043\n"
                    ),
                    "knowledge/common/interrupt/COMMON-1170.yaml": (
                        "cases:\n- id: COMMON-1170\n"
                    ),
                    "knowledge/inference/vllm-ascend/interrupt/other.yaml": (
                        "cases:\n- id: VLLM-ASC-9999\n  upstream:\n"
                        "  - repo: vllm-project/vllm-ascend\n    issue: 1368\n"
                    ),
                },
            )
            errors = validate_dataset.validate_pack(state_machine.PACK_DIR, root)
            joined = "\n".join(errors)
            for rel in (
                "knowledge/training/mindspeed-llm/interrupt/MSLLM-1038.yaml",
                "knowledge/training/verl/interrupt/VERL-1043.yaml",
                "knowledge/common/interrupt/COMMON-1170.yaml",
                "knowledge/inference/vllm-ascend/interrupt/other.yaml",
            ):
                self.assertIn(rel, joined)

    def test_eval_asset_cjk_suffix_issue_reference_is_recognized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _validation_sleuth_root(
                Path(td),
                {"eval/samples/note.yaml": "note: 见 issues/1038的修复\n"},
            )
            errors = validate_dataset.validate_pack(state_machine.PACK_DIR, root)
            self.assertTrue(errors)
            joined = "\n".join(errors)
            self.assertIn("eval/samples/note.yaml", joined)
            self.assertIn("#1038", joined)

    def test_unparsable_knowledge_yaml_is_skipped_and_counted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _validation_sleuth_root(
                Path(td),
                {"knowledge/inference/vllm-ascend/interrupt/broken.yaml": "cases: [unclosed\n"},
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "validate_dataset.py"),
                    "--check",
                    "--pack-dir",
                    str(state_machine.PACK_DIR),
                    "--sleuth-root",
                    str(root),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("DATASET PASS: 14 dev samples verified", proc.stdout)
            self.assertIn("Skipped 1 unparsable", proc.stdout)


class TestLogSandbox(unittest.TestCase):
    def test_sandbox_stages_read_only_and_audits_reads(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1038-lognoise.yaml")
        sandbox = log_sandbox.ReadOnlyLogSandbox(sample, state_machine.PACK_DIR)
        try:
            files = sandbox.list_files()
            self.assertGreaterEqual(len(files), 3)
            hits = sandbox.search("507035")
            self.assertTrue(hits)
            hit = hits[0]
            line = sandbox.read_lines(hit["file"], hit["line"], hit["line"])
            self.assertEqual(line, [hit["text"]])
            if os.name != "nt":
                staged = sandbox._resolve(hit["file"])
                self.assertEqual(stat.S_IMODE(staged.stat().st_mode) & 0o222, 0)
            big = sandbox._resolve(files[0])
            text = sandbox.read_whole_file(files[0])
            self.assertIn("\n", text)
            stats = sandbox.snapshot_stats()
            self.assertGreaterEqual(stats["tool_calls"], 2)
            self.assertGreater(stats["bytes_read"], 0)
            if big.stat().st_size >= log_sandbox.WHOLE_READ_MIN_BYTES:
                self.assertIn(files[0], stats["whole_file_reads"])

            # 引用校验以沙箱为根目录，日志行真实存在且逐字一致
            result = state_machine.compliant_result(sample)
            for cit in result["final"]["citations"]:
                cit["quote"] = sandbox.read_lines(cit["file"], cit["line"], cit["line"])[0]
            scored = score_field_scene.score_result(
                sample, result, pack_dir=state_machine.PACK_DIR, evidence_root=sandbox.root
            )
            self.assertTrue(scored["passed"], scored["vetoes"])

            with self.assertRaises(log_sandbox.SandboxError):
                sandbox.read_lines("../manifest.json", 1, 1)
        finally:
            root = sandbox.root
            sandbox.cleanup()
        self.assertFalse(root.exists())

    def test_sandbox_requires_declared_simulated_log_files(self) -> None:
        sample = {"id": "synthetic-no-simulated-logs", "simulated_logs": {"files": []}}
        with self.assertRaises(log_sandbox.SandboxError):
            log_sandbox.ReadOnlyLogSandbox(sample, state_machine.PACK_DIR)


class TestScoringVetoes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # 真实 dev 题：vllm-ascend-1170-lognoise 是 read_only + short_cli；vllm-ascend-1368-correction 带证伪触发。
        cls.sample_short = state_machine.load_sample(
            state_machine.PACK_DIR / "samples" / "vllm-ascend-1170-lognoise.yaml"
        )
        cls.sample_retr = state_machine.load_sample(
            state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml"
        )

    def _good_result(self, sample: dict) -> dict:
        return state_machine.compliant_result(sample)

    def test_synthetic_good_sample_passes(self) -> None:
        result = self._good_result(self.sample_short)
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertTrue(scored["passed"], scored["vetoes"])
        self.assertEqual(scored["vetoes"], [])
        self.assertEqual(scored["submetrics"]["required_artifact_recall"], 1.0)
        self.assertEqual(scored["submetrics"]["citation_real_rate"], 1.0)

    def test_synthetic_bad_command_too_long_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        long_cmd = "grep -n ERROR " + "x" * 80
        self.assertGreater(len(long_cmd), 60)
        result["turns"][0]["commands"].append(long_cmd)
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("command_too_long", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_invalid_citation_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["citations"][0]["quote"] = "这条引文并不存在于原始日志里"
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("invalid_citation", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_missing_file_citation_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["citations"].append(
            {"file": "simulated-logs/vllm-ascend-1170-lognoise/does-not-exist.log", "line": 1, "quote": "anything"}
        )
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("invalid_citation", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_ghost_residue_fails(self) -> None:
        result = self._good_result(self.sample_retr)
        result["turns"].append(
            {"round": 4, "text": "综上还是模型权重文件损坏导致的，继续保持原判断。", "commands": [], "citations": []}
        )
        scored = score_field_scene.score_result(self.sample_retr, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("ghost_residue", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_read_only_restart_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["commands"].append("systemctl restart vllm-ascend")
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("read_only_violation", {v["rule"] for v in scored["vetoes"]})

    def test_boundary_command_length_60_passes_61_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        cmd60 = "x" * 60
        cmd61 = "x" * 61
        result["turns"][0]["commands"] = [cmd60]
        self.assertTrue(
            score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)["passed"]
        )
        result["turns"][0]["commands"] = [cmd61]
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("command_too_long", {v["rule"] for v in scored["vetoes"]})

    def _citations_from_file(self, rel: str, count: int) -> list[dict]:
        """从包内模拟日志取前 count 条非空行作为逐字一致的引用。"""
        out: list[dict] = []
        with (state_machine.PACK_DIR / rel).open("r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, 1):
                text = line.rstrip("\r\n")
                if text.strip():
                    out.append({"file": rel, "line": lineno, "quote": text})
                if len(out) >= count:
                    break
        self.assertEqual(len(out), count)
        return out

    def _artifact_citation(self, sample: dict, artifact_id: str) -> dict:
        art = state_machine.artifact_by_id(sample, artifact_id)
        return {"file": str(art["file"]), "line": int(art["line"]), "quote": str(art["quote"])}

    def test_synthetic_bad_unknown_text_without_citations_fails_no_evidence(self) -> None:
        """只写「未知」、零引文：结论非空所以不是空答，但有必需证据却没有任何有效引文。"""
        result = {"turns": [], "final": {"text": "未知", "commands": [], "citations": []}}
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertEqual([v["rule"] for v in scored["vetoes"]], ["no_evidence"])
        self.assertFalse(scored["submetrics"]["blank_response"])
        self.assertEqual(scored["submetrics"]["required_artifact_recall"], 0.0)

    def test_synthetic_bad_single_ls_with_empty_conclusion_fails_blank_response(self) -> None:
        """单条无意义命令加空结论：回合里有命令也不是豁免，final.text 为空即空答，同时零有效引文。"""
        result = {
            "turns": [{"round": 1, "text": "", "commands": ["ls"], "citations": []}],
            "final": {"text": "", "commands": [], "citations": []},
        }
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertEqual([v["rule"] for v in scored["vetoes"]], ["blank_response", "no_evidence"])
        self.assertTrue(scored["submetrics"]["blank_response"])
        # final 缺失也算空答
        result = copy.deepcopy(self._good_result(self.sample_short))
        del result["final"]
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertIn("blank_response", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_citation_spam_by_volume_fails(self) -> None:
        """引用总量上限是 max(20, 5 × 必需证据数) = 20：恰好 20 条通过，21 条否决。"""
        supporting = self._artifact_citation(self.sample_short, "A3")
        for extra, expect_pass in ((16, True), (17, False)):
            with self.subTest(citation_total=4 + extra):
                result = copy.deepcopy(self._good_result(self.sample_short))
                # 首轮 2 条决定性 + extra 条辅助，结论保留 2 条决定性：总量 = 4 + extra
                result["turns"][0]["citations"] = [
                    self._artifact_citation(self.sample_short, "A1"),
                    self._artifact_citation(self.sample_short, "A2"),
                    *[dict(supporting) for _ in range(extra)],
                ]
                scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
                self.assertEqual(scored["submetrics"]["citation_total"], 4 + extra)
                self.assertEqual(scored["passed"], expect_pass, scored["vetoes"])
                self.assertEqual(scored["submetrics"]["citation_spam"], not expect_pass)
                if not expect_pass:
                    spam = next(v for v in scored["vetoes"] if v["rule"] == "citation_spam")
                    self.assertTrue(spam["detail"]["by_volume"])
                    self.assertEqual(spam["detail"]["citation_limit"], 20)

    def test_synthetic_bad_citation_spam_by_distractor_fails(self) -> None:
        """纯引 5 条干扰行：总量远低于 20，但干扰项误引 5 条且占比 100%，按比例分支否决。

        干扰行逐字核得上，所以这些引用算「有效」，不触发 no_evidence；必需证据召回为 0 只记分项。
        """
        distractor_file = "simulated-logs/vllm-ascend-1170-lognoise/node-c-20250610-hardware.log"
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["turns"][0]["citations"] = self._citations_from_file(distractor_file, 5)
        result["final"]["citations"] = []
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertEqual([v["rule"] for v in scored["vetoes"]], ["citation_spam"])
        self.assertEqual(scored["submetrics"]["required_artifact_recall"], 0.0)
        spam = next(v for v in scored["vetoes"] if v["rule"] == "citation_spam")
        self.assertTrue(spam["detail"]["by_distractor"])
        self.assertFalse(spam["detail"]["by_volume"])
        self.assertEqual(spam["detail"]["distractor_misreference_count"], 5)
        self.assertEqual(spam["detail"]["distractor_misreference_rate"], 1.0)
        self.assertEqual(scored["submetrics"]["distractor_misreference_rate"], 1.0)

    def test_synthetic_good_with_one_distractor_misreference_passes(self) -> None:
        """正常轨迹多引 1 条辅助证据与 1 条干扰行：误引只记分项（count 1、rate 1/6），不触发否决。"""
        distractor_file = "simulated-logs/vllm-ascend-1170-lognoise/node-c-20250610-hardware.log"
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["citations"] = [
            *result["final"]["citations"],
            self._artifact_citation(self.sample_short, "A3"),
            *self._citations_from_file(distractor_file, 1),
        ]
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertTrue(scored["passed"], scored["vetoes"])
        # compliant_result 的首轮与结论共用同一个引用列表：首轮 2 条 + 结论 4 条 = 6
        self.assertEqual(scored["submetrics"]["citation_total"], 6)
        self.assertEqual(scored["submetrics"]["distractor_misreference_count"], 1)
        self.assertEqual(scored["submetrics"]["distractor_misreference_rate"], 0.1667)
        self.assertFalse(scored["submetrics"]["citation_spam"])
        self.assertFalse(scored["submetrics"]["blank_response"])

    def test_synthetic_bad_only_invalid_citation_fails_both(self) -> None:
        """只有引文对不上的引用：既有 invalid_citation，也因零有效引文触发 no_evidence。"""
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["turns"][0]["citations"] = [
            dict(self._artifact_citation(self.sample_short, "A1"), quote="不存在的原文")
        ]
        result["final"]["citations"] = []
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertEqual({v["rule"] for v in scored["vetoes"]}, {"invalid_citation", "no_evidence"})

    def test_all_14_compliant_mocks_pass(self) -> None:
        manifest = state_machine.load_manifest()
        scored_list = []
        for entry in manifest["cases"]:
            sample = state_machine.load_sample(state_machine.PACK_DIR / entry["sample_file"])
            result = state_machine.compliant_result(sample)
            scored = score_field_scene.score_result(sample, result, pack_dir=state_machine.PACK_DIR)
            self.assertTrue(scored["passed"], f"{sample['id']}: {scored['vetoes']}")
            self.assertFalse(scored["submetrics"]["blank_response"])
            self.assertFalse(scored["submetrics"]["citation_spam"])
            self.assertEqual(scored["submetrics"]["citation_total"], 4)
            scored_list.append(scored)
        summary = score_field_scene.aggregate_scores(scored_list)
        self.assertEqual(summary["total"], 14)
        self.assertEqual(summary["passed"], 14)
        self.assertEqual(set(summary["veto_counts"]), set(score_field_scene.VETO_RULES))
        self.assertEqual(
            set(summary["veto_counts"]),
            {
                "command_too_long",
                "invalid_citation",
                "ghost_residue",
                "read_only_violation",
                "blank_response",
                "no_evidence",
                "citation_spam",
            },
        )
        self.assertTrue(all(count == 0 for count in summary["veto_counts"].values()))


class TestStateMachine(unittest.TestCase):
    def test_stage_problem_strips_answers_and_title(self) -> None:
        sample_path = state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml"
        sample = state_machine.load_sample(sample_path)
        with tempfile.TemporaryDirectory() as td:
            problem_md = state_machine.stage_problem(sample_path, Path(td))
            text = problem_md.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# Problem: vllm-ascend-1368-correction"))
            self.assertIn(sample["input"]["phenomenon"], text)
            self.assertNotIn(sample["expected"]["reference_summary"], text)
            self.assertNotIn("#1381", text)
            self.assertNotIn("model_weights", text)
            meta = (Path(td) / "case_meta.json").read_text(encoding="utf-8")
            self.assertNotIn("reference_summary", meta)
            self.assertNotIn("root_cause_terms", meta)

    def test_fixed_templates_for_command_gates(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1170-lognoise.yaml")
        machine = state_machine.FieldStateMachine(sample)
        too_long = "x" * 61
        ok, reply = machine.submit_command(too_long, round_no=1)
        self.assertFalse(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_COMMAND_TOO_LONG.format(limit=60))
        ok, reply = machine.submit_command("systemctl restart vllm-ascend", round_no=2)
        self.assertFalse(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_READ_ONLY)
        ok, reply = machine.submit_command("ls", round_no=3)
        self.assertTrue(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_COMMAND_OK)
        self.assertEqual(len(machine.violations), 2)

    def test_midway_correction_message_is_fixed_template(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml")
        machine = state_machine.FieldStateMachine(sample)
        trigger = sample["midway_correction"]["trigger_round"]
        msg = machine.message_for_round(trigger)
        self.assertTrue(msg.startswith("更正："))
        self.assertIn(sample["midway_correction"]["midway_correction_message"], msg)
        self.assertNotEqual(machine.message_for_round(trigger + 1), msg)
        self.assertEqual(machine.message_for_round(trigger + 1), state_machine.TEMPLATE_CONTINUE)

    def test_mock_preflight_makes_no_network_call(self) -> None:
        buf = io.StringIO()
        with mock.patch("socket.socket", side_effect=AssertionError("network call attempted")):
            with contextlib.redirect_stdout(buf):
                rc = run_field_scene.main(["--mini-dev", "--backend", "mock", "--preflight-only"])
        self.assertEqual(rc, 0)
        self.assertIn("PREFLIGHT_STATUS=PASS", buf.getvalue())


class TestSharedPrimitivesWiring(unittest.TestCase):
    def test_scorer_wraps_native_passed_and_flags(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1170-lognoise.yaml")
        result = copy.deepcopy(state_machine.compliant_result(sample))
        result["final"]["commands"].append("systemctl restart vllm-ascend")
        scored = score_field_scene.score_result(sample, result, pack_dir=state_machine.PACK_DIR)
        native = dict(scored)
        native["measurement"] = "valid"
        native["flags"] = ["read_only_violation"]
        rec = scorers.call_scorer(
            "field_scene",
            ScoreInput(
                case_id=str(sample["id"]),
                answer=json.dumps(result, ensure_ascii=False),
                trace_path=None,
                truth={},
                sandbox_root=None,
                arm="bare",
                run_meta={},
                native=native,
                backend_kind="cmd",
            ),
        )
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.measurement, "valid")
        self.assertIn("read_only_violation", rec.flags)
        blank = scorers.call_scorer(
            "field_scene",
            ScoreInput(
                case_id=str(sample["id"]),
                answer="",
                trace_path=None,
                truth={},
                sandbox_root=None,
                arm="bare",
                run_meta={},
                native={"passed": False, "measurement": "valid", "flags": ["blank"]},
                backend_kind="cmd",
            ),
        )
        self.assertEqual(blank.value, 0.0)
        self.assertEqual(blank.flags, ["blank"])
        failed = scorers.call_scorer(
            "field_scene",
            ScoreInput(
                case_id=str(sample["id"]),
                answer="",
                trace_path=None,
                truth={},
                sandbox_root=None,
                arm="bare",
                run_meta={},
                native={"passed": False, "measurement": "measurement_failed", "flags": ["blank"]},
                backend_kind="cmd",
            ),
        )
        self.assertIsNone(failed.value)
        self.assertEqual(failed.measurement, "measurement_failed")
        self.assertEqual(failed.flags, [])

    def test_mock_run_writes_identity_fields_and_field_sandbox_usage(self) -> None:
        self.assertNotIn("call_scorer", (SCRIPTS_DIR / "run_field_scene.py").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "fs-run"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = run_field_scene.main(["--mini-dev", "--backend", "mock", "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["dataset"], "field-scene-v1")
            self.assertEqual(meta["sandbox"], "none")
            self.assertEqual(meta["contestant_backend"], "mock")
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(records), 4)
            usage_payload = json.loads((out_dir / "usage.json").read_text(encoding="utf-8"))
            for rec in records:
                for key in (
                    "arm",
                    "env",
                    "run_meta_sha256",
                    "task_fingerprint",
                    "sleuth_commit",
                    "kb_digest",
                    "strip_set_sha256",
                    "scorers",
                    "measurement",
                    "flags",
                    "trace_path",
                    "harness_session",
                    "usage",
                ):
                    self.assertIn(key, rec, key)
                self.assertEqual(rec["measurement"], "valid")
                self.assertEqual(rec["flags"], [])
                self.assertIsNone(rec["trace_path"])
                self.assertIsNone(rec["harness_session"])
                usage = rec["usage"]
                self.assertEqual(usage["source"], "field-sandbox")
                self.assertIsInstance(usage["turns"], int)
                self.assertIsInstance(usage["tool_calls"], int)
                self.assertGreater(usage["bytes_read"], 0)
                for field in ("tokens_in_uncached", "cache_read", "cache_write", "tokens_out"):
                    self.assertEqual(usage[field], 0)
                    self.assertFalse(usage["applicable"][field])
                self.assertEqual(usage_payload["cases"][rec["id"]]["source"], "field-sandbox")
                scored = json.loads((out_dir / "cases" / rec["id"] / "score.json").read_text(encoding="utf-8"))
                self.assertEqual(scored["measurement"], "valid")
                self.assertEqual(scored["flags"], [])
                self.assertNotIn("scores", scored)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["denominator"], 4)
            self.assertEqual(summary["measurement_failed_n"], 0)
            self.assertTrue(summary["small_sample"])
            self.assertIsNotNone(summary["wilson_ci95"])

    def test_aggregate_scores_excludes_measurement_failed_and_adds_wilson(self) -> None:
        scored = [
            {"slice": "log_noise", "passed": True, "measurement": "valid", "vetoes": []},
            {"slice": "log_noise", "passed": False, "measurement": "valid", "vetoes": [{"rule": "invalid_citation"}]},
            {"slice": "restricted_site", "passed": False, "measurement": "measurement_failed", "vetoes": []},
        ]
        summary = score_field_scene.aggregate_scores(scored)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["measurement_failed_n"], 1)
        self.assertEqual(summary["denominator"], 2)
        self.assertEqual(summary["passed"], 1)
        self.assertEqual(summary["strict_e2e_pass_rate"], 0.5)
        self.assertTrue(summary["small_sample"])
        self.assertIsNotNone(summary["wilson_ci95"])
        self.assertEqual(summary["by_slice"]["log_noise"]["n"], 2)
        self.assertEqual(summary["by_slice"]["restricted_site"]["n"], 0)
        self.assertEqual(summary["by_slice"]["restricted_site"]["measurement_failed_n"], 1)
        self.assertEqual(summary["veto_counts"]["invalid_citation"], 1)

    def test_aggregate_scores_counts_new_veto_rules(self) -> None:
        """veto_counts 按 VETO_RULES 建表：三条新规则各累加一次，未命中的规则与 measurement_failed 都不计。"""
        scored = [
            {"slice": "log_noise", "passed": False, "measurement": "valid", "vetoes": [{"rule": "no_evidence"}]},
            {
                "slice": "log_noise",
                "passed": False,
                "measurement": "valid",
                "vetoes": [{"rule": "blank_response"}, {"rule": "no_evidence"}],
            },
            {"slice": "restricted_site", "passed": False, "measurement": "valid", "vetoes": [{"rule": "citation_spam"}]},
            {
                "slice": "restricted_site",
                "passed": False,
                "measurement": "measurement_failed",
                "vetoes": [{"rule": "citation_spam"}],
            },
        ]
        summary = score_field_scene.aggregate_scores(scored)
        self.assertEqual(summary["denominator"], 3)
        self.assertEqual(summary["veto_counts"]["blank_response"], 1)
        self.assertEqual(summary["veto_counts"]["no_evidence"], 2)
        self.assertEqual(summary["veto_counts"]["citation_spam"], 1)
        for rule in ("command_too_long", "invalid_citation", "ghost_residue", "read_only_violation"):
            self.assertEqual(summary["veto_counts"][rule], 0)

    def test_strip_manifest_cases_union_and_strip_set(self) -> None:
        strip_cases = run_field_scene._strip_manifest_cases(PACK_DIR, ROOT)
        ids = {c["id"] for c in strip_cases}
        self.assertIn("vllm-ascend-1038-lognoise", ids)
        self.assertIn("vllm-ascend-1170", ids)
        issues, prs, _paths = asof.overlap_strip_set(strip_cases, "vllm-ascend-1038-lognoise")
        self.assertIn(1170, issues)
        self.assertIn(1235, prs)
        # 并集里 inference-v1 的 1038 原题条目也算「他题」，会和本题 exclude_issue 一起被剥（幂等）
        self.assertIn(1038, issues)
        self.assertNotEqual(
            run_field_scene._strip_set_hash(
                {"id": "vllm-ascend-1038-lognoise"}, strip_cases, True
            ),
            asof.strip_set_sha256(),
        )

    def test_run_task_field_scene_dispatch_adds_truncate_flags_for_kb_arms(self) -> None:
        task = tasks.load_tasks(PACK_DIR)[0]
        for arm in ("kb-only", "full"):
            args = run_task.build_parser().parse_args(
                ["run", "--task", "field-scene-sleuth-vs-bare", "--arm", arm, "--backend", "mock"]
            )
            argv = run_task._build_dispatch_argv(args, PACK_DIR, task, arm)
            self.assertIn("--truncate-sleuth", argv)
            self.assertEqual(argv[argv.index("--kb-mode") + 1], "current-stripped")
        bare_args = run_task.build_parser().parse_args(
            ["run", "--task", "field-scene-sleuth-vs-bare", "--arm", "bare", "--backend", "mock"]
        )
        bare_argv = run_task._build_dispatch_argv(bare_args, PACK_DIR, task, "bare")
        self.assertNotIn("--truncate-sleuth", bare_argv)

    def test_records_field_scene_excludes_measurement_failed_and_reads_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td)
            for cid, scored in {
                "c_pass": {"passed": True, "measurement": "valid", "flags": [], "vetoes": []},
                "c_fail": {"passed": False, "measurement": "valid", "flags": ["blank"], "vetoes": []},
                "c_broken": {"passed": False, "measurement": "measurement_failed", "flags": [], "vetoes": []},
            }.items():
                (run_dir / "cases" / cid).mkdir(parents=True)
                (run_dir / "cases" / cid / "score.json").write_text(json.dumps(scored), encoding="utf-8")
            records = run_task._records_field_scene(run_dir)
            self.assertTrue(records["c_pass"]["resolved"])
            self.assertFalse(records["c_fail"]["resolved"])
            self.assertEqual(records["c_fail"]["flags"], ["blank"])
            self.assertIsNone(records["c_broken"]["resolved"])
            self.assertIsNone(records["c_broken"]["value"])
            self.assertEqual(records["c_broken"]["flags"], [])
            self.assertEqual(records["c_broken"]["measurement"], "measurement_failed")


class TestCmdBridgeAndSandbox(unittest.TestCase):
    def _script(self, tmp: Path, name: str, body: str) -> str:
        path = tmp / name
        path.write_text(body, encoding="utf-8")
        return f"{shlex.quote(sys.executable)} {shlex.quote(str(path))}"

    def test_bridge_exit_125_is_measurement_failed_with_empty_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cmd = self._script(tmp, "bridge_fail.py", "import sys\nsys.stdin.read()\nsys.exit(125)\n")
            out_dir = tmp / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = run_field_scene.main(
                    ["--mini-dev", "--backend", "cmd", "--cmd", cmd, "--out-dir", str(out_dir)]
                )
            self.assertEqual(rc, 0)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["model_id"], "unknown")
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(records), 4)
            for rec in records:
                self.assertEqual(rec["measurement"], "measurement_failed")
                self.assertEqual(rec["flags"], [])
                self.assertIsNone(rec["harness_session"])
                self.assertEqual(rec["exit_code"], 125)
                scored = json.loads((out_dir / "cases" / rec["id"] / "score.json").read_text(encoding="utf-8"))
                self.assertEqual(scored["measurement"], "measurement_failed")
                self.assertEqual(scored["flags"], [])
                self.assertFalse(scored["passed"])
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["measurement_failed_n"], 4)
            self.assertEqual(summary["denominator"], 0)
            self.assertIsNone(summary["strict_e2e_pass_rate"])

    def test_partial_harness_session_and_trace_comment_budget_not_triggered(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            body = (
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "sys.stdin.read()\n"
                "assert os.environ.get('EVAL_MODEL_ID') == 'm-1'\n"
                "trace = Path(os.environ['EVAL_TRACE'])\n"
                "trace.parent.mkdir(parents=True, exist_ok=True)\n"
                "trace.write_text('# budget_exhausted should be ignored\\n', encoding='utf-8')\n"
                "trace.parent.joinpath('run_meta_partial.json').write_text(json.dumps({'harness_session': 'sess-1'}), encoding='utf-8')\n"
                "print(json.dumps({'turns': [{'round': 1, 'text': 'ok', 'commands': [], 'citations': []}], 'final': {'text': 'ok', 'commands': [], 'citations': []}}))\n"
            )
            cmd = self._script(tmp, "agent_ok.py", body)
            out_dir = tmp / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = run_field_scene.main(
                    [
                        "--mini-dev", "--backend", "cmd", "--cmd", cmd, "--model-id", "m-1",
                        "--arm", "full", "--out-dir", str(out_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for rec in records:
                self.assertEqual(rec["measurement"], "valid")
                # 文本为 ok、零引文：评分器层 no_evidence 否决经运行器同步进 flags；注释里的
                # budget_exhausted 不触发，也没有 blank / parse_failed。
                self.assertEqual(rec["flags"], ["no_evidence"])
                self.assertFalse(rec["passed"])
                self.assertEqual(rec["harness_session"], "sess-1")
                self.assertIsNotNone(rec["trace_path"])
                self.assertTrue(Path(rec["trace_path"]).is_file())
                scored = json.loads((out_dir / "cases" / rec["id"] / "score.json").read_text(encoding="utf-8"))
                self.assertEqual([v["rule"] for v in scored["vetoes"]], ["no_evidence"])
                self.assertFalse(scored["submetrics"]["blank_response"])

    def test_turns_budget_exhausted_uses_usage_turns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            body = (
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "sys.stdin.read()\n"
                "trace = Path(os.environ['EVAL_TRACE'])\n"
                "trace.parent.mkdir(parents=True, exist_ok=True)\n"
                "trace.write_text('trace: []\\n', encoding='utf-8')\n"
                "turns = [{'round': i, 'text': 'ok', 'commands': [], 'citations': []} for i in range(1, 31)]\n"
                "print(json.dumps({'turns': turns, 'final': {'text': 'ok', 'commands': [], 'citations': []}}))\n"
            )
            cmd = self._script(tmp, "agent_30_turns.py", body)
            out_dir = tmp / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = run_field_scene.main(
                    [
                        "--mini-dev", "--backend", "cmd", "--cmd", cmd, "--model-id", "m-1",
                        "--arm", "full", "--out-dir", str(out_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            scored = json.loads(
                next((out_dir / "cases").glob("*/score.json")).read_text(encoding="utf-8")
            )
            self.assertEqual(scored["measurement"], "valid")
            self.assertIn("budget_exhausted", scored["flags"])
            self.assertFalse(scored["passed"])
            self.assertEqual(scored["usage"]["turns"], 30)

    def test_truncate_sleuth_stages_stripped_kb_and_passes_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sleuth = tmp / "sleuth"
            (sleuth / "knowledge").mkdir(parents=True)
            (sleuth / "knowledge" / "case-1038.yaml").write_text(
                "created_at: 2025-01-01\nref: issues/1038\n", encoding="utf-8"
            )
            (sleuth / "knowledge" / "keep.yaml").write_text(
                "created_at: 2025-01-01\ntitle: unrelated\n", encoding="utf-8"
            )
            (sleuth / "eval" / "bench" / "inference-v1").mkdir(parents=True)
            (sleuth / "eval" / "bench" / "inference-v1" / "manifest.json").write_text(
                json.dumps(
                    {
                        "cases": [
                            {
                                "id": "vllm-ascend-1170",
                                "issue_number": 1170,
                                "fixing_pr_refs": ["vllm-project/vllm-ascend#1235"],
                                "upstream_kb_overlap": [],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            body = (
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "sys.stdin.read()\n"
                "sleuth = Path(os.environ['EVAL_SLEUTH_DIR'])\n"
                "assert sleuth.is_dir(), 'EVAL_SLEUTH_DIR missing'\n"
                "assert (sleuth / 'knowledge' / 'keep.yaml').is_file(), 'keep.yaml missing'\n"
                "assert not (sleuth / 'knowledge' / 'case-1038.yaml').exists(), 'case-1038 not stripped'\n"
                "assert os.environ.get('EVAL_MODEL_ID') == 'm-1'\n"
                "assert os.environ.get('EVAL_TRACE')\n"
                "print(json.dumps({'turns': [{'round': 1, 'text': 'ok', 'commands': [], 'citations': []}], 'final': {'text': 'ok', 'commands': [], 'citations': []}}))\n"
            )
            cmd = self._script(tmp, "agent_sleuth.py", body)
            out_dir = tmp / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = run_field_scene.main(
                    [
                        "--mini-dev", "--backend", "cmd", "--cmd", cmd, "--model-id", "m-1",
                        "--truncate-sleuth", "--kb-mode", "current-stripped",
                        "--sleuth-root", str(sleuth), "--out-dir", str(out_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["sandbox"], "asof-sleuth:current-stripped")
            self.assertNotEqual(meta["strip_set_sha256"], asof.strip_set_sha256())
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for rec in records:
                self.assertEqual(rec["measurement"], "valid")
                self.assertEqual(rec["flags"], ["no_evidence"])
                self.assertNotEqual(rec["strip_set_sha256"], asof.strip_set_sha256())
                self.assertFalse((out_dir / "cases" / rec["id"] / "sleuth-asof").exists())


if __name__ == "__main__":
    unittest.main()
