"""Groom 合入前复核：stale assessment、并发 PR、marker 校验、post-merge。"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    commit_all, git, init_repo, make_index, run_py, write_case, write_draft,
)
from groom_recheck import check, check_local, review_diff  # noqa: E402
from groom_common import assessment_path, canonical_content_sha, case_fingerprint  # noqa: E402


def case_sha(repo, commit, path):
    out = git(repo, "show", f"{commit}:{path}").stdout
    case = yaml.safe_load(out)["cases"][0]
    return canonical_content_sha(case)


def marker(assessed, content_sha, submitted_case_id="CASE-B", category="interrupt",
           novelty="new_pattern", candidate="", human="new_pattern", assessment_id="a" * 64):
    human_ids = (
        f"human_decision_assessment_id: {assessment_id if human != 'pending' else ''}\n"
        f"human_decision_content_sha256: {content_sha if human != 'pending' else ''}\n"
    )
    return (
        "<!-- groom-assessment\n"
        "schema: groom-pr/v2\n"
        "draft: draft-b\n"
        "case_id: DRAFT-B\n"
        f"submitted_case_id: {submitted_case_id}\n"
        f"category: {category}\n"
        f"assessed_commit: {assessed}\n"
        f"assessment_id: {assessment_id}\n"
        f"assessed_content_sha256: {content_sha}\n"
        f"proposed_novelty: {novelty}\n"
        f"candidate_case: {candidate}\n"
        f"human_decision: {human}\n"
        + human_ids +
        "review_required: false\n"
        "-->\n"
    )


class RecheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-rcheck-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = init_repo(self.base / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml",
                   cid="CASE-A", title="HCCL timeout", symptoms=("HCCL timeout", "collective timeout"),
                   root_cause="link failure", fix="restore link", tags=("hccl",), sig="collective timeout")
        make_index(self.repo)
        self.m0 = git(self.repo, "rev-parse", "HEAD").stdout.strip()

        # PR-B 分支：基于 M0 加一条 case
        git(self.repo, "checkout", "-q", "-b", "pr-b", self.m0)
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml",
                   cid="CASE-B", title="collective timeout after link flap",
                   symptoms=("HCCL collective timeout",), root_cause="interconnect interruption",
                   fix="restore link", tags=("hccl",), sig="collective timeout")
        self.head_b = commit_all(self.repo, "PR B")
        self.b_sha = case_sha(self.repo, self.head_b,
                              "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml")

        # main 前进：基于 M0 新增一条相似 case（模拟 PR-A 已合入）
        git(self.repo, "checkout", "-q", "main")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-C.yaml",
                   cid="CASE-C", title="HCCL collective timeout after network interruption",
                   symptoms=("collective timeout",), root_cause="network link failure",
                   fix="restore link", tags=("hccl",), sig="collective timeout")
        self.m1 = commit_all(self.repo, "PR A merged")
        make_index(self.repo)
        self.m1 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.a_sha = case_sha(self.repo, self.m0,
                              "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml")
        self.c_sha = case_sha(self.repo, self.m1,
                              "knowledge/inference/vllm-ascend/interrupt/CASE-C.yaml")

    def test_fresh_assessment_passes(self):
        findings, _ = check(marker(self.m0, self.b_sha), self.repo, self.m0, self.head_b, enforce_marker=True)
        self.assertEqual(findings, [])

    def test_legacy_recheck_rejects_blank_lines_before_merge(self):
        pm = self.repo / "postmortems/legacy/draft-b.md"
        pm.parent.mkdir(parents=True)
        pm.write_bytes(b"existing investigation\n")
        base = commit_all(self.repo, "legacy investigation")
        pm.write_bytes(pm.read_bytes() + b"\n")
        head = commit_all(self.repo, "blank line")
        body = marker(base, self.a_sha, novelty="covered", candidate="CASE-A", human="covered")
        findings, _ = check(body, self.repo, base, head, enforce_marker=True)
        self.assertIn("no-increment", [f["code"] for f in findings])

    def test_optional_target_ref_in_marker_is_accepted(self):
        # groom_record --pr-marker 现在会带 target_ref；它是可选的，不能变成必填字段。
        body = marker(self.m0, self.b_sha).replace(
            "assessed_commit:", "target_ref: refs/remotes/mirror/main\nassessed_commit:")
        findings, _ = check(body, self.repo, self.m0, self.head_b, enforce_marker=True)
        self.assertEqual(findings, [])

    def test_assessment_against_old_main_is_stale(self):
        findings, ctx = check(marker(self.m0, self.b_sha), self.repo, self.m1, self.head_b, enforce_marker=True)
        codes = [f["code"] for f in findings]
        self.assertIn("assessment-stale", codes)
        self.assertTrue(any(f["severity"] == "error" for f in findings if f["code"] == "assessment-stale"))

    def test_concurrent_prs_flag_possible_duplicate(self):
        findings, _ = check(marker(self.m0, self.b_sha), self.repo, self.m1, self.head_b, enforce_marker=True)
        dup = [f for f in findings if f["code"] == "possible-duplicate-after-merge"]
        self.assertTrue(dup, findings)
        self.assertEqual(dup[0]["detail"]["pr_case"], "CASE-B")
        self.assertEqual(dup[0]["detail"]["main_case"], "CASE-C")
        # 合入后这条没有可执行动作，降为提示，不能拦住 cleanup。
        post, _ = check(marker(self.m0, self.b_sha), self.repo, self.m1, self.head_b,
                        enforce_marker=True, post_merge=True)
        post_dup = [f for f in post if f["code"] == "possible-duplicate-after-merge"]
        self.assertTrue(post_dup)
        self.assertEqual(post_dup[0]["severity"], "warning")

    def test_missing_marker_is_advisory_by_default_and_fatal_on_enforce(self):
        findings, _ = check("no marker here", self.repo, self.m0, self.head_b, enforce_marker=False)
        self.assertEqual(findings[0]["code"], "missing-marker")
        self.assertEqual(findings[0]["severity"], "warning")
        findings2, _ = check("no marker here", self.repo, self.m0, self.head_b, enforce_marker=True)
        self.assertEqual(findings2[0]["severity"], "error")

    def test_assessed_commit_ahead_of_base_is_rejected(self):
        findings, _ = check(marker(self.head_b, self.b_sha), self.repo, self.m0, self.head_b, enforce_marker=True)
        codes = [f["code"] for f in findings]
        self.assertIn("assessment-not-ancestor", codes)

    def test_candidate_missing_in_base_is_rejected(self):
        # 在 main 上删除 CASE-A 并重建索引
        git(self.repo, "rm", "-q", "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml")
        commit_all(self.repo, "remove A")
        make_index(self.repo)
        m2 = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        findings, _ = check(marker(self.m0, self.b_sha, candidate="CASE-A"), self.repo, m2, self.head_b,
                            enforce_marker=True)
        self.assertIn("candidate-missing", [f["code"] for f in findings])

    def test_merge_class_without_human_decision_is_blocked_on_enforce(self):
        body = marker(self.m0, self.b_sha, novelty="covered", candidate="CASE-A", human="pending")
        findings, _ = check(body, self.repo, self.m0, self.head_b, enforce_marker=True)
        self.assertIn("decision-does-not-authorize",
                      [f["code"] for f in findings if f["severity"] == "error"])

    def test_post_merge_index_check(self):
        findings, _ = check(marker(self.m1, self.a_sha, submitted_case_id="CASE-A", novelty="covered", candidate="CASE-A", human="covered"), self.repo, self.m1, self.m1, enforce_marker=True,
                            post_merge=True)
        self.assertNotIn("post-merge-index-stale", [f["code"] for f in findings])

    def test_post_merge_skips_stale_assessment(self):
        body = marker(self.m0, self.b_sha)
        before, _ = check(body, self.repo, self.m1, self.head_b, enforce_marker=True)
        self.assertIn("assessment-stale", [f["code"] for f in before])
        after, _ = check(body, self.repo, self.m1, self.head_b, enforce_marker=True,
                         post_merge=True)
        self.assertNotIn("assessment-stale", [f["code"] for f in after])

    def test_revalidation_after_regroom_passes(self):
        # 场景：B 对 M0 的评估过期 → 对 M1 重跑 groom（新 marker）→ 复核通过
        stale, _ = check(marker(self.m0, self.b_sha), self.repo, self.m1, self.head_b, enforce_marker=True)
        self.assertIn("assessment-stale", [f["code"] for f in stale])
        fresh, _ = check(marker(self.m1, self.b_sha), self.repo, self.m1, self.head_b, enforce_marker=True)
        self.assertEqual([f for f in fresh if f["severity"] == "error"], [])

    def test_cli_advisory_does_not_block(self):
        body = self.base / "pr.md"
        body.write_text(marker(self.m0, self.b_sha), encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_recheck.py", "--pr-body-file", str(body),
                   "--base", self.m1, "--head", self.head_b, "--advisory")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("assessment-stale", p.stdout)

    def test_cli_blocks_without_advisory(self):
        body = self.base / "pr.md"
        body.write_text(marker(self.m0, self.b_sha), encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_recheck.py", "--pr-body-file", str(body),
                   "--base", self.m1, "--head", self.head_b)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_default_base_uses_settings_target(self):
        # ⑧ 未传 --base：用 settings 的提 PR 目标 origin/integration，而不是 origin/main。
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.m1)
        git(self.repo, "update-ref", "refs/remotes/origin/integration", self.m0)
        settings = self.repo / ".local" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({
            "schema": "ascend-sleuth-settings/1",
            "target": {"remote": "origin", "base": "integration", "platform": "",
                       "source": "user", "chosen_at": "2026-11-05T10:00:00+08:00"},
        }, ensure_ascii=False), encoding="utf-8")
        body = self.base / "pr.md"
        body.write_text(marker(self.m0, self.b_sha), encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_recheck.py", "--repo", str(self.repo),
                   "--pr-body-file", str(body), "--head", self.head_b, "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["base"], self.m0)
        # 对照：显式用兜底的 origin/main（m1）会判 stale，证明默认值真的换了基准。
        p2 = run_py(self.repo, "scripts/groom_recheck.py", "--repo", str(self.repo),
                    "--pr-body-file", str(body), "--base", "origin/main",
                    "--head", self.head_b, "--json")
        self.assertEqual(p2.returncode, 2, p2.stdout + p2.stderr)
        self.assertIn("assessment-stale", [f["code"] for f in json.loads(p2.stdout)["findings"]])

    def test_default_base_uses_identity_default_branch(self):
        # 没有 target 时基准按归属仓默认分支，而不是写死 origin/main。
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.m1)
        git(self.repo, "remote", "add", "team", "https://example.com/team/r.git")
        git(self.repo, "update-ref", "refs/remotes/team/develop", self.m0)
        git(self.repo, "symbolic-ref", "refs/remotes/team/HEAD", "refs/remotes/team/develop")
        settings = self.repo / ".local" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({
            "schema": "ascend-sleuth-settings/1",
            "identity": {"remote": "team"},
        }), encoding="utf-8")
        body = self.base / "pr.md"
        body.write_text(marker(self.m0, self.b_sha), encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_recheck.py", "--repo", str(self.repo),
                   "--pr-body-file", str(body), "--head", self.head_b, "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["base"], self.m0)

    def test_cli_json_success_exposes_parsed_marker(self):
        body = self.base / "pr.md"
        body.write_text(marker(self.m1, self.b_sha), encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_recheck.py", "--pr-body-file", str(body),
                   "--base", self.m1, "--head", self.head_b, "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["markers"]), 1)
        self.assertEqual(out["marker"]["schema"], "groom-pr/v2")


class LocalSubmissionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-local-recheck-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = init_repo(Path(self.tmp.name) / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml",
                   cid="CASE-A", title="已有案例")
        make_index(self.repo)
        self.base = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        kwargs = dict(cid="CASE-B", title="本地提交绑定", symptoms=("本地症状",),
                      root_cause="本地根因", fix="本地修复", tags=("test",), sig="CASE-B")
        write_draft(self.repo, "draft-b", **kwargs)
        draft = yaml.safe_load((self.repo / "postmortems/inbox/draft-b.case.yaml").read_text(
            encoding="utf-8"))["cases"][0]
        self.content_sha = canonical_content_sha(draft)
        doc = {
            "schema": "groom-assessment/v1", "draft": "draft-b",
            "draft_case_id": "CASE-B", "draft_category": "interrupt",
            "draft_sha256": case_fingerprint(draft),
            "assessment_id": "b" * 64,
            "content_binding": {"sha256": self.content_sha},
            "assessment": {"proposed_novelty": "new_pattern", "confidence": "high",
                           "review_required": False, "candidate_case": None},
            "promotion_gate": {"allowed": True, "blocked_reason": None},
            "provenance": {"compared_against_commit": self.base,
                           "snapshot_authoritative": True, "binding_ok": True},
        }
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        git(self.repo, "checkout", "-q", "-b", "pr-local")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml", **kwargs)
        self.head = commit_all(self.repo, "local submission")

    def test_local_recheck_does_not_need_pr_body(self):
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertEqual([f for f in findings if f["severity"] == "error"], [])
        self.assertEqual(len(ctx["submissions"]), 1)
        submission = ctx["submissions"][0]
        self.assertEqual(submission["head_commit"], self.head)
        proc = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                      "--base", self.base, "--head", self.head, "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        item, = json.loads(proc.stdout)["pr_preview"]
        self.assertEqual((item["action"], item["case_id"], item["title"]),
                         ("new_pattern", "CASE-B", "本地提交绑定"))
        self.assertNotIn("submission", yaml.safe_load(assessment_path(
            self.repo / "postmortems/inbox", "draft-b").read_text(encoding="utf-8")))
        self.assertEqual(submission["submitted_content_sha256"], self.content_sha)
        self.assertEqual(len(submission["submission_id"]), 64)

    def test_record_write_failure_is_reported(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        import groom_recheck

        argv = ["groom_recheck.py", "--repo", str(self.repo), "--draft-key", "draft-b",
                "--base", self.base, "--head", self.head, "--record-submission", "--json"]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(output), patch.object(
                groom_recheck, "update_assessment", side_effect=OSError("write failed")):
            self.assertEqual(groom_recheck.main(), 2)
        result = json.loads(output.getvalue())
        self.assertFalse(result["ok"])
        self.assertEqual(result["recorded"], [])
        self.assertIn("submission-write-failed", [f["code"] for f in result["findings"]])

    def test_record_submission_is_versioned_and_idempotent(self):
        cmd = ["scripts/groom_recheck.py", "--draft-key", "draft-b", "--base", self.base,
               "--head", self.head, "--record-submission", "--json"]
        first = run_py(self.repo, *cmd)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        second = run_py(self.repo, *cmd)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["submission"]["head_commit"], self.head)
        self.assertEqual(doc["submission"]["submitted_content_sha256"], self.content_sha)
        self.assertEqual(doc.get("submission_history") or [], [])
        self.assertEqual(json.loads(second.stdout)["recorded"], ["draft-b"])

    def test_mixed_batch_keeps_valid_item_result_and_failure_reason(self):
        findings, ctx = check_local(["draft-b", "draft-missing"], self.repo, self.base, self.head)
        self.assertIn("missing-assessment", [f["code"] for f in findings])
        self.assertEqual(ctx["pr_preview"], [])
        states = {row["draft"]: row["status"] for row in ctx["draft_results"]}
        self.assertEqual(states["draft-b"], "ready")
        self.assertEqual(states["draft-missing"], "needs-rework")
        self.assertEqual(len(ctx["submissions"]), 1)
        proc = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                      "--draft-key", "draft-missing", "--base", self.base, "--head", self.head,
                      "--record-submission", "--json")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["recorded"], ["draft-b"])
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        self.assertIn("submission", yaml.safe_load(path.read_text(encoding="utf-8")))

    def test_changed_content_is_not_recorded(self):
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml",
                   cid="CASE-B", title="本地提交绑定", symptoms=("本地症状",),
                   root_cause="本地根因", fix="评审改过的修复", tags=("test",), sig="CASE-B")
        self.head = commit_all(self.repo, "review edit")
        proc = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                      "--base", self.base, "--head", self.head,
                      "--record-submission", "--json")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("content-mismatch", proc.stdout)
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        self.assertNotIn("submission", yaml.safe_load(path.read_text(encoding="utf-8")))

    def test_blank_postmortem_cannot_be_recorded_or_reused_for_pr(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        rel = "postmortems/2026-Q4/draft-b.md"
        pm = self.repo / rel
        pm.parent.mkdir(parents=True)
        body = "# 连接超时\n\n切换网卡后仍然超时。\n"
        pm.write_bytes(body.encode())
        base = commit_all(self.repo, "existing investigation")
        inbox = self.repo / "postmortems/inbox"
        path = assessment_path(inbox, "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["assessment"].update(proposed_novelty="postmortem_only", rationale="根因仍未确认",
                                 basis={"increment": "降低并发后连接恢复"})
        doc["provenance"]["compared_against_commit"] = base
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        for target in (pm, inbox / pm.name):
            target.write_bytes((body + "\n").encode())
        head = commit_all(self.repo, "one extra blank line")
        result = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                        "--base", base, "--head", head, "--record-submission", "--json")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["draft_results"][0]["code"], "no-increment")
        self.assertNotIn("submission", yaml.safe_load(path.read_text(encoding="utf-8")))

        doc["submission"] = {"draft": "draft-b", "action": "postmortem_only",
                             "base_commit": base, "head_commit": head, "target_path": rel,
                             "submission_id": "c" * 64}
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        git(self.repo, "update-ref", "refs/remotes/origin/main", base)
        cmd = ["scripts/groom_pr_body.py", "--draft-key", "draft-b", "--target-ref", "origin/main"]
        result = run_py(self.repo, *cmd)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["batches"], [])
        self.assertIn("没有新增正文", result.stdout)

        pm.write_bytes((body + "降低并发后连接恢复。\n").encode())
        fixed = commit_all(self.repo, "add a verified observation")
        findings, _ = check_local(["draft-b"], self.repo, base, fixed)
        self.assertIn("content-mismatch", [f["code"] for f in findings])
        (inbox / pm.name).write_bytes(pm.read_bytes())
        findings, ctx = check_local(["draft-b"], self.repo, base, fixed)
        self.assertIn("local-only", [f["code"] for f in findings])
        self.assertEqual(ctx["pr_preview"], [])
        self.assertEqual(ctx["submissions"], [])
        doc["submission"]["head_commit"] = fixed
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        result = run_py(self.repo, *cmd)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["batches"], [])
        self.assertIn("本地复盘", result.stdout)

        # 旧绑定里有增量，但目标已收录新证据，当前 PR 只多一个空行。
        pm.write_bytes(pm.read_bytes() + b"\n")
        doc["submission"]["head_commit"] = commit_all(self.repo, "trailing blank")
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        git(self.repo, "update-ref", "refs/remotes/origin/main", fixed)
        result = run_py(self.repo, *cmd)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["batches"], [])
        self.assertIn("当前目标重新复核", result.stdout)

    def test_batch_detects_formatting_copies_and_empty_postmortems(self):
        quarter = self.repo / "postmortems/2026-Q3"
        quarter.mkdir(parents=True)
        body = "# 超时\n\n复测仍然失败。\n"
        (quarter / "original.md").write_bytes(body.encode())
        experiments = quarter / "two-experiments.md"
        experiments.write_bytes(b"## serial\nretry failed\n## parallel\n")
        legacy = quarter.with_name("legacy") / "draft-b.md"
        legacy.parent.mkdir()
        legacy.write_bytes(b"source_session: probe\ncached evidence\n")
        base = commit_all(self.repo, "published")
        experiments.write_bytes(experiments.read_bytes() + b"retry failed\n")
        legacy.write_bytes(b"source_session: other\ncached evidence\n\n")
        next_quarter = quarter.with_name("2026-Q4")
        next_quarter.mkdir()
        (quarter / "original.md").write_bytes("\ufeff# 超时  \r\n复测仍然失败。".encode())
        (next_quarter / "副本.md").write_bytes(("<!-- 来源 -->\n" + body).encode())
        (next_quarter / "empty.md").write_bytes(b"  \n<!-- metadata -->\n")
        for name in ("first.md", "second.md"):
            (next_quarter / name).write_bytes((body + "更换链路后恢复。\n").encode())
        head = commit_all(self.repo, "mixed batch")
        _, _, issues = review_diff(self.repo, base, head)
        self.assertEqual({Path(path).name for path in issues},
                         {"original.md", "副本.md", "empty.md", "second.md", "draft-b.md"})
        findings, ctx = check_local(["draft-b"], self.repo, self.base, head)
        self.assertEqual(ctx["draft_results"][0]["status"], "ready")
        self.assertIn("no-increment", [f["code"] for f in findings])

    def test_variant_rejects_yaml_formatting_without_field_changes(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        target = self.repo / "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml"
        write_draft(self.repo, "draft-b", cid="CASE-A", title="已有案例")
        case = yaml.safe_load(target.read_text(encoding="utf-8"))["cases"][0]
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc.update(draft_sha256=case_fingerprint(case))
        doc["content_binding"]["sha256"] = canonical_content_sha(case)
        doc["assessment"].update(proposed_novelty="variant", candidate_case="CASE-A")
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        target.write_text("# 仅更新注释\n" + yaml.safe_dump({"cases": [case]}), encoding="utf-8")
        head = commit_all(self.repo, "reformat existing case")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, head)
        self.assertIn("no-increment", [f["code"] for f in findings])
        self.assertFalse(ctx["submissions"])

    def test_legacy_covered_cannot_start_a_new_postmortem_pr(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["assessment"].update(proposed_novelty="covered", candidate_case="CASE-A")
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        postmortem = self.repo / "postmortems/2026-Q4/draft-b.md"
        postmortem.parent.mkdir(parents=True, exist_ok=True)
        postmortem.write_text("# 覆盖复盘\n\n保留现场证据。\n", encoding="utf-8")
        self.head = commit_all(self.repo, "covered postmortem")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertIn("local-only", [f["code"] for f in findings])
        self.assertEqual(ctx["submissions"], [])
        self.assertEqual(ctx["pr_preview"], [])

    def test_only_case_in_mixed_batch_is_bound_and_an_unlisted_postmortem_blocks_push(self):
        inbox = self.repo / "postmortems/inbox"
        draft = write_draft(self.repo, "local", cid="TEMP", title="保留观察")
        case = yaml.safe_load(draft.read_text(encoding="utf-8"))["cases"][0]
        path = assessment_path(inbox, "local")
        doc = yaml.safe_load(assessment_path(inbox, "draft-b").read_text(encoding="utf-8"))
        doc.update(draft="local", draft_sha256=case_fingerprint(case))
        doc["content_binding"]["sha256"] = canonical_content_sha(case)
        doc["assessment"].update(proposed_novelty="postmortem_only", disposition="local_only")
        doc["promotion_gate"] = {"allowed": False, "blocked_reason": "local-only"}
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        findings, ctx = check_local(["local", "draft-b"], self.repo, self.base, self.head)
        self.assertFalse(findings)
        self.assertEqual([row["draft"] for row in ctx["pr_preview"]], ["draft-b"])
        result = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "local",
                        "--draft-key", "draft-b", "--base", self.base, "--head", self.head,
                        "--record-submission", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["recorded"], ["draft-b"])
        self.assertNotIn("submission", yaml.safe_load(path.read_text(encoding="utf-8")))
        plan = run_py(self.repo, "scripts/groom_pr_body.py", "--draft-key", "local",
                      "--draft-key", "draft-b", "--target-ref", self.base, "--json")
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        batch, = json.loads(plan.stdout)["batches"]
        self.assertEqual(batch["drafts"], ["draft-b"])
        pm = self.repo / "postmortems/2026-Q4/local.md"
        pm.parent.mkdir()
        pm.write_bytes(b"# New observations\nprivate data\n")
        head = commit_all(self.repo, "unlisted postmortem")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, head)
        self.assertIn("local-only", [f["code"] for f in findings])
        self.assertEqual(ctx["submissions"], [])
        self.assertEqual(ctx["pr_preview"], [])

    def test_forced_inbox_addition_blocks_case_submission(self):
        git(self.repo, "add", "-f", "postmortems/inbox/draft-b.case.yaml")
        head = commit_all(self.repo, "accidental inbox addition")
        result = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                        "--base", self.base, "--head", head, "--record-submission", "--json")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("本地 inbox", result.stdout)
        self.assertEqual(json.loads(result.stdout)["recorded"], [])

    def test_variant_must_modify_the_selected_existing_case(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        kwargs = dict(cid="CASE-A", title="已有案例变体", symptoms=("变体症状",),
                      root_cause="同一根因", fix="补充修复", tags=("test",), sig="CASE-A")
        write_draft(self.repo, "draft-b", **kwargs)
        draft = yaml.safe_load((self.repo / "postmortems/inbox/draft-b.case.yaml").read_text(
            encoding="utf-8"))["cases"][0]
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc.update(draft_sha256=case_fingerprint(draft))
        doc["content_binding"]["sha256"] = canonical_content_sha(draft)
        doc["assessment"].update(proposed_novelty="variant", candidate_case="CASE-A")
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml", **kwargs)
        self.head = commit_all(self.repo, "variant case")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertEqual([f for f in findings if f["severity"] == "error"], [])
        self.assertEqual(ctx["submissions"][0]["action"], "variant")
        item, = ctx["pr_preview"]
        self.assertEqual((item["action"], item["case_id"], item["title"]),
                         ("variant", "CASE-A", "已有案例变体"))
        self.assertEqual(ctx["submissions"][0]["case_id"], "CASE-A")

    def test_draft_edit_after_assessment_requires_single_item_reevaluation(self):
        write_draft(self.repo, "draft-b", cid="CASE-B", title="草稿已变",
                    symptoms=("新症状",), root_cause="新根因", fix="新修复")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertIn("draft-changed", [f["code"] for f in findings])
        self.assertEqual(ctx["submissions"], [])

    def test_multi_case_target_is_rejected_instead_of_using_first_case(self):
        path = self.repo / "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["cases"].append(dict(data["cases"][0], id="CASE-C"))
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        self.head = commit_all(self.repo, "ambiguous multi-case target")
        proc = run_py(self.repo, "scripts/groom_recheck.py", "--draft-key", "draft-b",
                      "--base", self.base, "--head", self.head, "--json")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("必须恰好包含一条 Case", proc.stdout)

    def test_common_case_is_marked_for_high_risk_review(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        kwargs = dict(cid="CASE-B", title="本地提交绑定", symptoms=("本地症状",),
                      root_cause="本地根因", fix="本地修复", tags=("test",), sig="CASE-B")
        write_draft(self.repo, "draft-b", **kwargs)
        write_case(self.repo, "knowledge/common/interrupt/CASE-B.yaml", **kwargs)
        self.head = commit_all(self.repo, "common case")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertEqual([f for f in findings if f["severity"] == "error"], [])
        self.assertIn("common-authority", ctx["submissions"][0]["risk_flags"])

    def test_variant_expected_change_is_marked_for_double_sign(self):
        git(self.repo, "reset", "--hard", "-q", self.base)
        kwargs = dict(cid="CASE-A", title="已有案例变体", symptoms=("变体症状",),
                      root_cause="同一根因", fix="补充修复", tags=("test",), sig="NEW-SIG")
        write_draft(self.repo, "draft-b", **kwargs)
        draft = yaml.safe_load((self.repo / "postmortems/inbox/draft-b.case.yaml").read_text(
            encoding="utf-8"))["cases"][0]
        path = assessment_path(self.repo / "postmortems/inbox", "draft-b")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc.update(draft_sha256=case_fingerprint(draft))
        doc["content_binding"]["sha256"] = canonical_content_sha(draft)
        doc["assessment"].update(proposed_novelty="variant", candidate_case="CASE-A")
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml", **kwargs)
        self.head = commit_all(self.repo, "variant expected change")
        findings, ctx = check_local(["draft-b"], self.repo, self.base, self.head)
        self.assertEqual([f for f in findings if f["severity"] == "error"], [])
        self.assertIn("expected", ctx["submissions"][0]["risk_flags"])


class TwoInboxTest(unittest.TestCase):
    def test_two_clones_have_independent_inboxes(self):
        with tempfile.TemporaryDirectory(prefix="groom-inbox-") as tmp:
            base = Path(tmp)
            origin = base / "origin.git"
            git(base, "init", "--bare", "-q", str(origin))
            seed = init_repo(base / "seed")
            git(seed, "remote", "add", "origin", str(origin))
            git(seed, "push", "-q", "-u", "origin", "main")

            a = base / "clone-a"
            b = base / "clone-b"
            for clone in (a, b):
                git(base, "clone", "-q", "-b", "main", str(origin), str(clone))
                git(clone, "config", "user.email", "x@example.com")
                git(clone, "config", "user.name", "x")
            write_draft(a, key="draft-a", cid="A-1", title="A 的草稿")
            write_draft(b, key="draft-b", cid="B-1", title="B 的草稿")

            from groom_common import find_drafts, shared_inbox
            keys_a = {d.key for d in find_drafts(shared_inbox(a))}
            keys_b = {d.key for d in find_drafts(shared_inbox(b))}
            self.assertEqual(keys_a, {"draft-a"})
            self.assertEqual(keys_b, {"draft-b"})


if __name__ == "__main__":
    unittest.main()
