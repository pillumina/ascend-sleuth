#!/usr/bin/env python3
# groom_recheck.py —— 提交前复核：评估是否适用于当前目标分支
#
# 一条本地 groom 不可能看见所有并发草稿。本脚本不假装能看见；它保证的确定性事实：
#   1. 本地评估高置信、验证通过、快照可信，草稿自评估后未变；
#   2. assessed_commit 存在且是 base 祖先；从它到 base 的相关知识变化 → 仅该项过期；
#   3. 每个新增/修改的 Case 都唯一对应本地评估，提交内容哈希等于评估内容哈希；
#   4. --record-submission 把 base/head/内容绑定写入 ready 项，失败项不影响其他项记录；
#   5. PR 新增 case 与 base 前进期间新增 case 有显著词法重叠 → 报可能重复，要求人复核。
#
# 首次提 PR 和修改后重新提交时复核。已开放的 PR 不因主干变化自动重评。
#
# 旧在途 PR 的 provenance marker 仍由 check() 兼容读取；新流程走 check_local()：
#   <!-- groom-assessment
#   schema: groom-pr/v2
#   draft: <key>
#   case_id: <draft suggested id>
#   submitted_case_id: <final id>
#   category: interrupt
#   assessed_commit: <sha>
#   target_ref: refs/remotes/<remote>/<branch>
#   assessment_id: <sha>
#   assessed_content_sha256: <sha>
#   proposed_novelty: covered
#   candidate_case: CASE-001
#   human_decision: covered
#   human_decision_assessment_id: <sha>
#   human_decision_content_sha256: <sha>
#   review_required: true
#   approval_stale: false
#   -->
#
# 新流程：
#   python3 scripts/groom_recheck.py --draft-key <key> --base origin/main --head HEAD
#   python3 scripts/groom_recheck.py --draft-key <key> --record-submission  # 推送成功后写绑定
#
# 旧流程兼容：
#   python3 scripts/groom_recheck.py --pr-body-file /tmp/pr.md --base origin/main --head HEAD
#   python3 scripts/groom_recheck.py --pr-body-file /tmp/pr.md            # --base 省略：用配置目标
#   python3 scripts/groom_recheck.py --pr-body-file /tmp/pr.md --enforce   # 缺 marker 也算失败
#   python3 scripts/groom_recheck.py --pr-body-file /tmp/pr.md --advisory  # 只报不拦（CI 过渡）
#   python3 scripts/groom_recheck.py --post-merge --pr-body-file /tmp/pr.md
#
# 退出码：0 = 无需动作；2 = 过期/未决/可能撞车；3 = 参数或 git 不可用。

import argparse
import io
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from _lexical import tokens_of
from groom_common import (
    LOCAL_POSTMORTEMS, legacy_decision_matches, source_changed, postmortem_matches,
    assessment_action, canonical_content_sha, compute_submission_id, dump_json,
    case_fingerprint, draft_cases, find_drafts, is_ancestor, load_assessment, normalize_commit,
    now_iso, repo_root, rotate_submission, run_git, shared_inbox,
    quarterly_postmortem, update_assessment, SET_LIKE_FIELDS, canonical_case_content,
)
from _cli import main_entry

MARKER_RE = re.compile(r"<!--\s*groom-assessment\s*(.*?)-->", re.S)
CATEGORIES = {"interrupt", "precision", "performance"}


class GitReadError(RuntimeError):
    """无法读取待审核对象时中止检查，不得视为无改动。"""


CLASSIFICATIONS = {"duplicate", "covered", "variant", "new_pattern", "ambiguous"}
HUMAN_DECISIONS = {"new_pattern", "variant", "covered", "defer", "reject", "pending"}
MERGE = {"duplicate", "covered", "variant"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REQUIRED_MARKER_FIELDS = (
    "schema", "draft", "case_id", "submitted_case_id", "category", "assessed_commit",
    "assessment_id", "assessed_content_sha256", "proposed_novelty", "candidate_case",
    "human_decision", "human_decision_assessment_id", "human_decision_content_sha256",
    "review_required",
)


def parse_markers(body: str):
    """解析所有 marker；重复字段视为该 marker 无效，而不是后者覆盖前者。"""
    out = []
    for m in MARKER_RE.finditer(body or ""):
        data, error = {}, None
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            key, value = key.strip(), value.strip()
            if key in data:
                error = f"重复字段 `{key}`"
            data[key] = value
        if error:
            data["_error"] = error
        out.append(data)
    return out


def parse_marker(body: str):
    markers = parse_markers(body)
    return markers[0] if markers else None


def validate_marker(marker):
    errors = []
    if marker.get("_error"):
        errors.append(marker["_error"])
    for field in REQUIRED_MARKER_FIELDS:
        if field not in marker:
            errors.append(f"缺字段 `{field}`")
    if marker.get("schema") != "groom-pr/v2":
        errors.append(f"schema 必须是 groom-pr/v2（实际 `{marker.get('schema')}`）")
    if marker.get("category") not in CATEGORIES:
        errors.append(f"category 非法：`{marker.get('category')}`")
    novelty = marker.get("proposed_novelty") or ""
    if novelty not in CLASSIFICATIONS:
        errors.append(f"proposed_novelty 非法：`{novelty}`")
    human = marker.get("human_decision") or ""
    if human not in HUMAN_DECISIONS:
        errors.append(f"human_decision 非法：`{human}`")
    review = marker.get("review_required")
    if review not in ("true", "false"):
        errors.append(f"review_required 必须是 true/false（实际 `{review}`）")
    for field in ("assessment_id", "assessed_content_sha256"):
        if marker.get(field) and not HEX64.match(marker[field]):
            errors.append(f"{field} 必须是 64 位小写十六进制")
    if human != "pending":
        for field in ("human_decision_assessment_id", "human_decision_content_sha256"):
            if not HEX64.match(marker.get(field) or ""):
                errors.append(f"{field} 缺失或不是 64 位十六进制")
        if marker.get("human_decision_assessment_id") != marker.get("assessment_id"):
            errors.append("human_decision_assessment_id 与 assessment_id 不一致（批准不是针对这次评估）")
        if marker.get("human_decision_content_sha256") != marker.get("assessed_content_sha256"):
            errors.append("human_decision_content_sha256 与 assessed_content_sha256 不一致"
                          "（批准不是针对这份内容）")
    if human in ("duplicate", "covered", "variant") and not marker.get("candidate_case"):
        errors.append(f"human_decision={human} 时 candidate_case 不能为空")
    if not marker.get("assessed_commit"):
        errors.append("assessed_commit 为空")
    return errors


def _show(repo: Path, commit: str, rel: str, required: bool = False):
    proc = run_git(["show", f"{commit}:{rel}"], cwd=repo, check=False)
    if proc.returncode != 0:
        if required:
            raise GitReadError(f"读取已改动文件 {commit}:{rel} 失败：{proc.stderr.strip()}")
        return None
    try:
        import yaml
        return yaml.safe_load(io.StringIO(proc.stdout))
    except Exception as exc:
        if required:
            raise GitReadError(f"解析已改动文件 {commit}:{rel} 失败：{exc}") from exc
        return None


def _case_of(data):
    if isinstance(data, dict) and isinstance(data.get("cases"), list) and data["cases"]:
        c = data["cases"][0]
        return c if isinstance(c, dict) else None
    return None


def _case_text(case):
    if not case:
        return ""
    parts = [str(case.get("title") or ""), str(case.get("root_cause") or ""),
             str(case.get("fix") or "")]
    for s in (case.get("symptoms") or []):
        parts.append(str(s))
    for step in (case.get("diagnosis") or [])[:4]:
        if isinstance(step, dict):
            parts += [str(step.get("command_template") or ""), str(step.get("expected") or "")]
    return "\n".join(parts)


def _diff_cases(repo: Path, older: str, newer: str, diff_filter=None):
    args = ["diff", "--name-status"]
    if diff_filter and diff_filter != "A":
        args.append(f"--diff-filter={diff_filter}")
    args += [f"{older}..{newer}", "--", "knowledge"]
    proc = run_git(args, cwd=repo, check=False)
    out = []
    if proc.returncode != 0:
        raise GitReadError(f"git diff {older}..{newer} 失败：{proc.stderr.strip()}")
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0], parts[-1]
        if not path.endswith(".yaml") or "_index" in path:
            continue
        if diff_filter == "A" and not (status.startswith("A") or status.startswith("R")):
            # git 可能把"删一条 + 加一条内容相近的 case"识别成 rename（R060）。
            # 对"新增"的判定来说，rename 的目标路径同样是新增，不能漏。
            continue
        out.append((status, path))
    return out


def find_case_file(repo: Path, commit: str, case_id: str):
    """在 commit 的 knowledge/ 里按 id 找文件（bounded：只扫索引总表，不读全库正文）。"""
    data = _show(repo, commit, "knowledge/_index.yaml")
    if isinstance(data, dict):
        for ns, cells in (data.get("namespaces") or {}).items():
            for cat, entries in (cells or {}).items():
                for e in entries or []:
                    if str(e.get("id")) == case_id:
                        return str(e.get("file") or "")
    return None


def compare_new_cases(repo: Path, assessed: str, base: str, head: str):
    """PR 新增 case vs base 前进期间新增 case 的词法重叠（只报候选，不判重）。"""
    added_main = [(st, p) for st, p in _diff_cases(repo, assessed, base, "A")]
    added_pr = [(st, p) for st, p in _diff_cases(repo, base, head, "A")]
    if not added_main or not added_pr:
        return []
    main_cases = []
    for _st, path in added_main:
        case = _case_of(_show(repo, base, path, required=True))
        if case and case.get("id"):
            main_cases.append((case.get("id"), path, _case_text(case)))
    out = []
    for _st, path in added_pr:
        case = _case_of(_show(repo, head, path, required=True))
        if not case or not case.get("id"):
            continue
        pr_tokens = tokens_of(_case_text(case))
        for cid, cpath, ctext in main_cases:
            main_tokens = tokens_of(ctext)
            overlap = pr_tokens & main_tokens
            if len(overlap) >= 1 or _same_sig(case, ctext):
                out.append({
                    "pr_case": str(case.get("id")),
                    "main_case": str(cid),
                    "main_file": cpath,
                    "token_overlap": sorted(overlap)[:8],
                    "note": "base 前进期间新增的 case 与 PR 新增 case 有共同字面量——人复核是否同一问题",
                })
    return out


def _same_sig(case, other_text):
    qc = case.get("quickly_check") or {}
    for branch in qc.values():
        exp = str((branch or {}).get("expected") or "")
        if exp.startswith("regex:"):
            for alt in exp[len("regex:"):].split("|"):
                alt = alt.strip()
                if len(alt) >= 6 and alt.lower() in (other_text or "").lower():
                    return True
    return False


def _path_in_commit(repo: Path, commit: str, rel: str) -> bool:
    return run_git(["cat-file", "-e", f"{commit}:{rel}"], cwd=repo, check=False).returncode == 0


def _changed_cases(repo: Path, base: str, head: str):
    """PR 新增/修改的 Case（只认 A/M/R；删除不在本流程授权范围内）。"""
    out = []
    for status, path in _diff_cases(repo, base, head):
        if status[0] not in ("A", "M", "R"):
            continue
        data = _show(repo, head, path, required=True)
        cases = data.get("cases") if isinstance(data, dict) else None
        if not isinstance(cases, list) or len(cases) != 1:
            raise GitReadError(f"已改动文件 {head}:{path} 必须恰好包含一条 Case；多条请先拆分")
        case = _case_of(data)
        if not case or not case.get("id"):
            raise GitReadError(f"已改动文件 {head}:{path} 缺少可读取的 Case 或 id")
        if case and case.get("id"):
            out.append({"status": status[0], "path": path, "case": case,
                        "id": str(case.get("id")),
                        "is_new": status[0] == "A" or (status[0] == "R"
                                                        and not _path_in_commit(repo, base, path)),
                        "content_sha256": canonical_content_sha(case)})
    return out


def _marker_matches_case(marker, case):
    declared = marker.get("submitted_case_id") or marker.get("case_id") or ""
    return declared == case["id"]


def _authorization_errors(marker, case):
    human = marker.get("human_decision")
    if human in ("reject", "defer"):
        return [f"人的决定是 {human}，不授权任何内容提交"]
    if human == "pending":
        return ["人的决定仍是 pending，PR 没有可执行的授权"]
    if human == "covered":
        return ["人的决定是 covered，不授权新增/修改 Case"]
    if human == "variant":
        if case["is_new"]:
            return ["variant 应并入已有 Case，不能以新增文件形式提交"]
        cand = marker.get("candidate_case") or ""
        if cand and cand != case["id"]:
            return [f"variant 的候选是 {cand}，但提交的是 {case['id']}"]
        return []
    if human == "new_pattern":
        if not case["is_new"]:
            return ["new_pattern 授权的是新增 Case，但 PR 修改了已有 Case"]
        return []
    return [f"未知授权动作 `{human}`"]


def _postmortem_changes(repo: Path, base: str, head: str):
    # 按路径读新增和修改。改名后的文件同样要与原来各季度的正文比对。
    proc = run_git(["diff", "--no-renames", "--name-only", "--diff-filter=AM", "-z",
                    f"{base}..{head}", "--", "postmortems"], cwd=repo, check=False)
    if proc.returncode != 0:
        raise GitReadError(f"git diff {base}..{head} 的 postmortems 读取失败：{proc.stderr.strip()}")
    paths = proc.stdout.split("\0")
    for path in paths:
        if path.startswith("postmortems/inbox/") and path != "postmortems/inbox/README.md":
            raise GitReadError(f"{path} 属于本地 inbox，请从待推送提交中移除")
    return {path: _text_at(repo, head, path) for path in paths
            if path.endswith(".md") and "/inbox/" not in path and "/.done/" not in path}


def _text_at(repo: Path, commit: str, path: str):
    proc = run_git(["show", f"{commit}:{path}"], cwd=repo, check=False)
    if proc.returncode != 0:
        raise GitReadError(f"读取 {commit}:{path} 失败：{proc.stderr.strip()}")
    return proc.stdout


def _evidence_lines(text: str) -> tuple[str, ...]:
    """仅用于排除空改动，不能替代草稿全文校验和提交指纹。"""
    text = re.sub(r"<!--.*?-->", "", text.lstrip("\ufeff"), flags=re.S)
    return tuple(line.strip() for line in text.splitlines()
                 if line.strip() and not re.match(r"^\s*source_session\s*[:=]", line))


def _published_postmortems(repo: Path, base: str, changed):
    """一次读取目标提交的季度复盘和本批涉及的历史路径，避开工作区改动。"""
    tree = run_git(["ls-tree", "-r", "-z", base, "--", "postmortems"], cwd=repo, check=False)
    if tree.returncode:
        raise GitReadError(f"读取 {base} 的复盘目录失败：{tree.stderr.strip()}")
    paths = []
    blobs = []
    for entry in tree.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        if quarterly_postmortem(path) or path in changed:
            paths.append(path)
            blobs.append(meta.split()[-1])
    if not paths:
        return {}
    proc = subprocess.run(["git", "cat-file", "--batch"], cwd=repo, capture_output=True,
                          input=("\n".join(blobs) + "\n").encode("ascii"), timeout=120)
    stream = io.BytesIO(proc.stdout)
    published = {}
    for path in paths:
        header = stream.readline().split()
        if proc.returncode or len(header) != 3 or header[1] != b"blob":
            raise GitReadError(f"读取 {base}:{path} 失败")
        body = stream.read(int(header[2]))
        if stream.read(1) != b"\n":
            raise GitReadError(f"读取 {base}:{path} 不完整")
        published[path] = _evidence_lines(body.decode("utf-8", errors="replace"))
    return published


def _case_values(case: dict) -> dict:
    """保留所有字段，只忽略 YAML 排版、注释和无序列表的排列。"""
    canonical = canonical_case_content(case)
    return {key: canonical[key] if key in SET_LIKE_FIELDS else value
            for key, value in case.items()}


def review_diff(repo: Path, base: str, head: str, *, target=None):
    """检查整个提交范围内的案例和复盘是否有实际增量。"""
    cases = _changed_cases(repo, base, head)
    postmortems = _postmortem_changes(repo, base, head)
    # 目标分支前进时，只检查本批改动的路径。
    if target and target != base and (cases or postmortems):
        paths = [c["path"] for c in cases] + list(postmortems)
        diff = run_git(["--literal-pathspecs", "diff", "--quiet", base, target, "--", *paths],
                       cwd=repo, check=False)
        if diff.returncode == 1:
            raise GitReadError("目标分支上的待提交文件已变化，请对当前目标重新复核")
        if diff.returncode:
            raise GitReadError(f"检查目标分支变化失败：{diff.stderr.strip()}")
    issues = {}
    for case in cases:
        if not case["is_new"]:
            path = case["path"]
            original = _case_of(_show(repo, base, path, required=True))
            if original and _case_values(original) == _case_values(case["case"]):
                issues[path] = "案例字段没有变化"
    if postmortems:
        published = _published_postmortems(repo, target or base, postmortems)
        seen = {lines: path for path, lines in published.items()}
        for path, text in postmortems.items():
            lines = _evidence_lines(text)
            # 不同实验可以得到同一句结果，保留每行的出现次数。
            if not (Counter(lines) - Counter(published.get(path, ()))):
                issues[path] = "复盘没有新增正文"
            elif lines in seen:
                issues[path] = f"复盘正文与 {seen[lines]} 重复"
            else:
                seen[lines] = path
    return cases, postmortems, issues


def _local_stale(repo: Path, doc: dict, base: str, post_merge: bool = False):
    """返回一份评估的过期原因；每项独立计算，不污染同批其他草稿。"""
    errors = []
    prov = doc.get("provenance") or {}
    assessed = str(prov.get("compared_against_commit") or "")
    resolved = normalize_commit(repo, assessed)
    if not resolved:
        return assessed, ["评估 commit 在本仓库不存在或被改写"]
    if not is_ancestor(repo, resolved, base):
        return resolved, [f"评估 commit {resolved[:12]} 不是当前 base {base[:12]} 的祖先"]
    if post_merge:
        return resolved, []
    assessment = doc.get("assessment") or {}
    category = str(doc.get("draft_category") or "")
    candidate = str(assessment.get("candidate_case") or "")
    diff = run_git(["diff", "--name-only", f"{resolved}..{base}", "--", "knowledge"],
                   cwd=repo, check=False)
    if diff.returncode != 0:
        raise GitReadError(f"读取评估后的知识变更失败：{diff.stderr.strip()}")
    changed = [p for p in diff.stdout.splitlines()
               if p.strip() and "knowledge/_index" not in p.replace("\\", "/")]
    relevant = changed
    if category:
        relevant = [p for p in changed if f"/{category}/" in p or p.startswith("knowledge/common/")]
    if candidate:
        cand_file = find_case_file(repo, base, candidate)
        if not cand_file:
            errors.append(f"候选 {candidate} 在当前 base 的索引里找不到")
        elif cand_file in changed:
            relevant = sorted(set(relevant) | {cand_file})
    if relevant:
        errors.append(f"评估后相关知识变了 {len(relevant)} 个文件：" + "、".join(relevant[:8]))
    return resolved, errors


def _local_record(doc: dict, key: str, case=None, target_path="", content_sha="",
                  base="", head="", validation=None):
    assessment = doc.get("assessment") or {}
    binding = doc.get("content_binding") or {}
    action = assessment_action(doc)
    case_id = ""
    if action == "covered":
        case_id = str(assessment.get("candidate_case") or "")
    elif case is not None:
        case_id = str(case.get("id") or "")
    record = {
        "schema": "groom-submission/v1",
        "draft": key,
        "action": action,
        "decision": action,
        "case_id": case_id,
        "submitted_case_id": case_id,
        "category": str(doc.get("draft_category") or (case or {}).get("category") or ""),
        "candidate_case": str(assessment.get("candidate_case") or ""),
        "assessment_id": str(doc.get("assessment_id") or ""),
        "assessed_commit": str((doc.get("provenance") or {}).get("compared_against_commit") or ""),
        "assessed_content_sha256": str(binding.get("sha256") or ""),
        "submitted_content_sha256": content_sha,
        "target_path": target_path,
        "base_commit": base,
        "head_commit": head,
        "head": head,
        "review_required": False,
    }
    if validation:
        record["validation"] = validation
    record["submission_id"] = compute_submission_id(record)
    return record


def _validate_submission_case(repo: Path, case: dict, path: str, ref_index=None):
    """复用草稿结构检查和升格闸门，给提交绑定留下可复核结果。"""
    from verify_case_draft import check_case, gate_case, load_reference_index

    errors, warnings = [], []
    refs = load_reference_index(repo) if ref_index is None else ref_index
    target = Path(path)
    check_case(case, target, refs, errors.append, warnings.append, repo)
    gate = gate_case(case, target, repo, errors.append, warnings.append)
    return {
        "content_sha256": canonical_content_sha(case),
        "checks": {"structure": "pass" if not errors else "block", "gate": gate},
        "gate": gate,
        "cosign": gate == "cosign",
        "errors": errors,
        "warnings": warnings,
    }, refs


def _field_values(value, name):
    if isinstance(value, dict):
        out = []
        for key, item in value.items():
            if key == name:
                out.append(item)
            out.extend(_field_values(item, name))
        return out
    if isinstance(value, list):
        return [item for entry in value for item in _field_values(entry, name)]
    return []


def _submission_risks(repo: Path, base: str, case_info: dict, action: str):
    """把既有高风险条款落到本次实际 diff，供 PR 摘要和双签复核使用。"""
    risks = []
    path = case_info["path"]
    parts = Path(path).parts
    if "common" in parts:
        risks.append("common-authority")
    if action == "new_pattern" and len(parts) >= 4:
        framework_dir = Path(path).parent.parent.as_posix()
        if run_git(["cat-file", "-e", f"{base}:{framework_dir}"], cwd=repo,
                   check=False).returncode != 0:
            risks.append("new-namespace")
    if action == "variant":
        old_path = find_case_file(repo, base, case_info["id"]) or path
        old_case = _case_of(_show(repo, base, old_path))
        if old_case:
            for field in ("expected", "fix_on_mismatch", "compat", "score_override"):
                if (_field_values(old_case, field)
                        != _field_values(case_info["case"], field)):
                    risks.append(field)
    return risks


def check_local(keys, repo: Path, base_ref: str, head_ref: str,
                case_id_overrides=None, postmortem_overrides=None):
    """直接按本地评估与实际待提交差异复核，不读取 PR body。"""
    findings, draft_results, submissions, preview = [], [], [], []
    case_id_overrides = case_id_overrides or {}
    postmortem_overrides = postmortem_overrides or {}

    def add(severity, code, message, draft=None, **extra):
        item = {"severity": severity, "code": code, "message": message, **extra}
        if draft:
            item["draft"] = draft
        findings.append(item)
        if draft and severity == "error":
            draft_results.append({"draft": draft, "status": "needs-rework",
                                  "reason": message, "code": code})

    def ready(record, title, assessment):
        submissions.append(record)
        draft_results.append({"draft": record["draft"], "status": "ready",
                              "submission_id": record["submission_id"], "target_path": record["target_path"]})
        # 仅供推送前在对话里展示，标题取自实际提交，不把清单写入提交绑定或 PR 正文。
        basis = assessment.get("basis")
        if not isinstance(basis, dict):
            basis = {}
        preview.append({"draft": record["draft"], "action": record["action"],
                        "case_id": record["case_id"], "title": title or record["draft"],
                        "target_path": record["target_path"],
                        "summary": basis.get("increment") or basis.get("independent_cause") or "",
                        "reason": assessment.get("rationale") or basis.get("same_cause") or ""})

    base = normalize_commit(repo, base_ref)
    head = normalize_commit(repo, head_ref)
    if not base or not head:
        add("error", "git-ref-unavailable",
            f"取不到 base={base_ref!r} / head={head_ref!r} 的 commit；先 fetch 或修正引用。")
        return findings, {"base": base, "head": head, "draft_results": draft_results,
                          "submissions": []}
    fork = run_git(["merge-base", base, head], cwd=repo, check=False)
    if fork.returncode:
        raise GitReadError("找不到目标分支与待提交版本的共同祖先，请先同步目标分支")
    changed_cases, changed_postmortems, issues = review_diff(repo, fork.stdout.strip(), head, target=base)
    new_count = sum(c["is_new"] for c in changed_cases)
    if new_count > 15 or 0 < new_count < len(changed_cases):
        add("error", "split-required", "请拆分提交，新增每批最多 15 份，更新单独成批")
        return findings, {"base": base, "head": head, "draft_results": [], "submissions": []}

    def no_increment(path, key=None):
        if path not in issues:
            return False
        add("error", "no-increment", f"{path} {issues.pop(path)}。移除空改动后复核，"
            "确认草稿也无增量时改判 skip。", key, path=path)
        return True

    claimed = set()
    inbox = shared_inbox(repo)
    drafts = {d.key: d for d in find_drafts(inbox)}
    compared_commits = set()
    validation_refs = None
    for key in dict.fromkeys(keys):
        try:
            doc = load_assessment(inbox, key)
        except Exception as exc:
            add("error", "assessment-unreadable", f"评估记录读不出：{exc}", key)
            continue
        if not doc:
            add("error", "missing-assessment", "没有本地评估记录；先完成语义比对", key)
            continue
        draft = drafts.get(key)
        if draft is None:
            add("error", "missing-draft", "草稿不在 inbox；不能为缺失草稿补写提交绑定", key)
            continue
        try:
            cases = draft_cases(draft)
            current_draft = cases[0] if cases else {}
            if (len(cases) != 1 or not current_draft or source_changed(draft, doc)
                    or case_fingerprint(current_draft) != doc.get("draft_sha256")
                    or canonical_content_sha(current_draft)
                    != (doc.get("content_binding") or {}).get("sha256")):
                add("error", "draft-changed", "草稿在评估后发生变化；只重评这一项", key)
                continue
        except Exception as exc:
            add("error", "draft-unreadable", f"草稿读不出：{exc}", key)
            continue
        action = assessment_action(doc)
        assessment = doc.get("assessment") or {}
        binding = doc.get("content_binding") or {}
        prov = doc.get("provenance") or {}
        if not legacy_decision_matches(doc):
            add("error", "legacy-decision-conflict", "旧决定与当前评估或目标不一致，请按用户更正重新评估", key)
            continue
        confirmed = "disposition" not in assessment and bool(doc.get("human_decision"))
        needs_review = assessment.get("review_required") and not confirmed
        if (assessment.get("proposed_novelty") in LOCAL_POSTMORTEMS
                and not needs_review
                and assessment.get("disposition") not in ("question", "deferred")):
            # 旧版 ready 复盘也只留本地。若提交已夹带复盘，指出具体文件。
            override = postmortem_overrides.get(key, "").replace("\\", "/")
            matches = [p for p in changed_postmortems
                       if (p == override if override else Path(p).name == f"{key}.md")]
            if not matches:
                draft_results.append({"draft": key, "status": "local_only",
                                      "reason": "复盘保留在本地 inbox，不提 PR"})
            for path in matches:
                claimed.add(path)
                if no_increment(path, key):
                    continue
                if (assessment["proposed_novelty"] == "postmortem_only"
                        and not postmortem_matches(draft, changed_postmortems[path])):
                    add("error", "content-mismatch", "复盘正文为空或与评估内容不一致，请移除本地复盘", key)
                    continue
                add("error", "local-only", f"{path} 是本地复盘，请从待推送提交中移除", key, path=path)
            continue
        if not action:
            add("error", "assessment-not-actionable", "当前评估没有可提交的动作", key)
            continue
        if assessment.get("confidence") != "high" or needs_review:
            add("error", "assessment-needs-review", "评估不是高置信可执行项；先补充证据或处理歧义", key)
            continue
        if not str(doc.get("assessment_id") or "") or not str(binding.get("sha256") or ""):
            add("error", "assessment-binding-missing", "评估缺 assessment_id 或规范化内容指纹", key)
            continue
        if prov.get("snapshot_authoritative") is False or prov.get("binding_ok") is False:
            add("error", "assessment-not-authoritative", "快照或证据绑定不可用", key)
            continue
        gate = doc.get("promotion_gate") or {}
        if gate.get("blocked_reason"):
            add("error", "assessment-gate-blocked",
                f"评估闸门仍阻塞：{gate['blocked_reason']}", key)
            continue
        assessed, stale_errors = _local_stale(repo, doc, base)
        # 过期项也要提示并发新增的潜在重复，但不可将缺失的提交交给 git diff。
        if not stale_errors or (normalize_commit(repo, assessed) and is_ancestor(repo, assessed, base)):
            compared_commits.add(assessed)
        if stale_errors:
            add("error", "assessment-stale", "；".join(stale_errors), key)
            continue

        override = case_id_overrides.get(key, "")
        expected = override or str((doc.get("submission") or {}).get("submitted_case_id") or "")
        if not expected:
            expected = (str(assessment.get("candidate_case") or "") if action == "variant"
                        else str(doc.get("draft_case_id") or ""))
        if action == "variant" and expected != assessment.get("candidate_case"):
            add("error", "case-target-mismatch", "更新目标与评估所选的案例不一致", key)
            continue
        if not expected:
            add("error", "case-id-missing",
                "缺少最终 Case ID；用 --case-id <draft>=<case-id> 明确指定", key)
            continue
        matches = [c for c in changed_cases if not expected or c["id"] == expected]
        if len(matches) != 1:
            add("error", "case-match-failed",
                f"需要唯一匹配 {action} 的 Case（预期 {expected or '未指定'}），实际 {len(matches)} 个",
                key)
            continue
        case = matches[0]
        identity = (case["path"], case["id"])
        if identity in claimed:
            add("error", "case-claimed-by-multiple-drafts",
                f"{case['id']} 同时匹配多份草稿，无法唯一归属", key)
            continue
        claimed.add(identity)
        if no_increment(case["path"], key):
            continue
        if case["content_sha256"] != binding.get("sha256"):
            add("error", "content-mismatch",
                f"{case['id']} 的提交内容与评估指纹不一致", key, path=case["path"])
            continue
        if action == "new_pattern" and not case["is_new"]:
            add("error", "action-mismatch", "new_pattern 只能新增 Case", key)
            continue
        if action == "variant" and case["is_new"]:
            add("error", "action-mismatch", "variant 只能修改已有 Case", key)
            continue
        if str(doc.get("draft_category") or "") != str(case["case"].get("category") or ""):
            add("error", "category-mismatch", "评估分类与提交 Case 不一致", key)
            continue
        validation, validation_refs = _validate_submission_case(
            repo, case["case"], case["path"], validation_refs)
        if validation["errors"] or validation["gate"] == "block":
            add("error", "validation-failed",
                "；".join(validation["errors"][:5]) or "结构校验未通过", key)
            continue
        if validation["cosign"]:
            add("warning", "validation-cosign", "该草稿需要既有高风险双签", key)
        risks = _submission_risks(repo, base, case, action)
        if validation["cosign"]:
            risks.append("trace-cosign")
        validation["risk_flags"] = sorted(set(risks))
        record = _local_record(doc, key, case=case["case"], target_path=case["path"],
                               content_sha=case["content_sha256"], base=base, head=head,
                               validation=validation)
        if risks:
            record["risk_flags"] = sorted(set(risks))
        ready(record, case["case"].get("title"), assessment)

    for case in changed_cases:
        if (case["path"], case["id"]) not in claimed:
            add("error", "case-without-assessment",
                f"PR 新增或修改了 {case['id']}，但没有唯一匹配的本地评估",
                case=case["id"], path=case["path"])
    # 未列入本次草稿的空改动也会随整个提交推送。
    for path in list(issues):
        no_increment(path)
    # 只传案例键也不能把同一提交里夹带的复盘推到远端。
    for path in changed_postmortems:
        if path not in claimed:
            add("error", "local-only", f"{path} 是本地复盘，请从待推送提交中移除", path=path)
    if changed_postmortems:
        submissions.clear()
    seen_duplicates = set()
    for assessed in sorted(compared_commits):
        possible = compare_new_cases(repo, assessed, base, head)
        for item in possible:
            identity = (item["pr_case"], item["main_case"])
            if identity in seen_duplicates:
                continue
            seen_duplicates.add(identity)
            add("error", "possible-duplicate-after-merge",
                f"PR 新增 {item['pr_case']} 与 base 前进期间新增的 {item['main_case']} "
                f"有共同字面量 {item['token_overlap']}，需要复核", detail=item)
    return findings, {"base": base, "head": head, "submissions": submissions,
                      "draft_results": draft_results,
                      "pr_preview": [] if any(f["severity"] == "error" for f in findings) else preview,
                      "changed_cases": [c["id"] for c in changed_cases]}


def _key_values(items, value_name):
    out = {}
    for raw in items or []:
        key, sep, value = str(raw).partition("=")
        if not sep or not key.strip() or not value.strip():
            raise ValueError(f"{value_name} 需要 <draft>=<值> 形式：{raw}")
        if key in out and out[key] != value:
            raise ValueError(f"{value_name} 对同一草稿给了两个值：{key}")
        out[key] = value
    return out


def _check(body, repo: Path, base_ref: str, head_ref: str, enforce_marker: bool,
          post_merge: bool = False):
    findings = []

    def add(severity, code, message, **extra):
        findings.append({"severity": severity, "code": code, "message": message, **extra})

    base_resolved = normalize_commit(repo, base_ref)
    head_resolved = normalize_commit(repo, head_ref)
    base, head = base_resolved, head_resolved
    if not base or not head:
        add("error", "git-ref-unavailable",
            f"取不到 base={base_ref!r} / head={head_ref!r} 的 commit；先 fetch 或修正引用。")
        return findings, {"base": base, "head": head}

    if post_merge:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run([sys.executable, "scripts/build_index.py", "--check"], cwd=str(repo),
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env)
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["索引检查失败"]
            add("error", "post-merge-index-stale", f"合入后索引与内容不一致：{tail[0]}")
        else:
            add("info", "post-merge-index-ok", "合入后索引覆盖检查通过。")

    markers = parse_markers(body)
    if not markers:
        add("warning" if not enforce_marker else "error", "missing-marker",
            "PR 正文没有 groom-assessment provenance。本地 groom 的结论没有随 PR 走到 CI。"
            + ("" if not enforce_marker else "（--enforce：缺 marker 即失败）"))
        return findings, {"base": base, "head": head, "marker": None}

    valid_markers = []
    for marker in markers:
        errors = validate_marker(marker)
        if errors:
            add("error", "marker-invalid",
                "provenance marker 不完整或字段非法：" + "；".join(errors[:6]),
                marker={k: v for k, v in marker.items() if k != "_error"})
            continue
        assessed = marker["assessed_commit"]
        assessed_resolved = normalize_commit(repo, assessed)
        if not assessed_resolved:
            add("error", "assessment-commit-missing",
                f"marker 记录的 assessed_commit {assessed[:12]} 在本仓库不存在"
                f"（force-push / 浅克隆？）")
            continue
        if not is_ancestor(repo, assessed_resolved, base):
            add("error", "assessment-not-ancestor",
                f"评估 commit {assessed_resolved[:12]} 不是 base {base[:12]} 的祖先——"
                f"PR 分支或 base 被改写过，必须对当前 base 重跑 groom。")
            continue
        marker["_assessed_resolved"] = assessed_resolved
        valid_markers.append(marker)

    if post_merge:
        changed_cases = _changed_cases(repo, base, head)
    else:
        changed_cases, _, issues = review_diff(repo, base, head)
        for path, reason in issues.items():
            add("error", "no-increment", f"{path} {reason}", path=path)
    covered_ids = set()
    for case in changed_cases:
        matching = [m for m in valid_markers if _marker_matches_case(m, case)]
        if not matching:
            add("error", "case-without-provenance",
                f"PR 提交/修改了 {case['id']}，但找不到覆盖它的 groom provenance marker。",
                case=case["id"], path=case["path"])
            continue
        if len(matching) > 1:
            add("error", "duplicate-provenance",
                f"{case['id']} 有多份 provenance marker（{len(matching)} 份）——先删掉旧的，不要叠放。",
                case=case["id"])
        marker = matching[0]
        if marker["category"] != case["case"].get("category"):
            add("error", "category-mismatch",
                f"{case['id']} 的 marker 分类与提交内容不一致，不能据此缩小复核范围。",
                case=case["id"])
        covered_ids.add(id(marker))
        if marker.get("assessed_content_sha256") != case["content_sha256"]:
            add("error", "content-mismatch",
                f"{case['id']} 的提交内容与评估时绑定的内容不一致（assessed "
                f"{str(marker.get('assessed_content_sha256'))[:12]} ≠ 实际 "
                f"{case['content_sha256'][:12]}）——评估没有授权这份内容。",
                case=case["id"], path=case["path"])
        for issue in _authorization_errors(marker, case):
            add("error", "decision-does-not-authorize", f"{case['id']}：{issue}",
                case=case["id"])

    # 没有对应内容的新增/合并授权：说明 marker 声称的动作没有发生，不能当作已授权
    for marker in valid_markers:
        if id(marker) in covered_ids:
            continue
        human = marker.get("human_decision")
        if human in ("new_pattern", "variant"):
            add("error", "authorization-without-content",
                f"marker 授权 {human}，但 PR 没有对应的新增/修改 Case。")
        elif human in ("reject", "defer"):
            add("error", "decision-does-not-authorize",
                f"人的决定是 {human}，不授权任何内容提交。")

    # stale：对每个有效 marker 检查 relevant knowledge 是否在评估后变化。
    # 合入后这一步没有可执行的动作：PR 已经进 main，本 PR 的改动本身就会落在 assessed..base 里。
    # 保留 marker、内容绑定、授权与索引检查；只跳过过期判定。
    for marker in ([] if post_merge else valid_markers):
        assessed_resolved = marker["_assessed_resolved"]
        category = marker.get("category") or ""
        candidate = marker.get("candidate_case") or ""
        diff = run_git(["diff", "--name-only", f"{assessed_resolved}..{base}", "--", "knowledge"],
                       cwd=repo, check=False)
        if diff.returncode != 0:
            raise GitReadError(f"读取评估后的知识变更失败：{diff.stderr.strip()}")
        changed = [p for p in diff.stdout.splitlines()
                   if p.strip() and "knowledge/_index" not in p.replace("\\", "/")]
        relevant = changed
        if category:
            relevant = [p for p in changed
                        if f"/{category}/" in p or p.startswith("knowledge/common/")]
        if candidate:
            cand_file = find_case_file(repo, base, candidate)
            if not cand_file:
                add("error", "candidate-missing",
                    f"marker 指向的候选 {candidate} 在当前 base 的索引里找不到——"
                    f"候选被改名/删除/归档，评估已过期。")
            elif cand_file in changed:
                relevant = sorted(set(relevant) | {cand_file})
        if relevant:
            add("error", "assessment-stale",
                f"从评估 commit {assessed_resolved[:12]} 到 base {base[:12]}，相关 knowledge 变了 "
                f"{len(relevant)} 个文件——对旧 main 的结论不能直接合入，必须重跑 groom。",
                files=relevant[:20])
        elif changed:
            add("info", "knowledge-changed-elsewhere",
                f"评估后知识库有 {len(changed)} 个文件变化，但不在本评估的分类/候选范围内"
                f"（按 category / common / 候选自身过滤）。")

    possible = compare_new_cases(
        repo, valid_markers[0]["_assessed_resolved"] if valid_markers else base, base, head)
    for item in possible:
        # 合入后这条已经没有可执行的动作：它拦的是合入前复核，不是清理。
        add("warning" if post_merge else "error", "possible-duplicate-after-merge",
            f"PR 新增 {item['pr_case']} 与 base 期间新增 {item['main_case']} 有共同字面量 "
            f"{item['token_overlap']}——人复核是否同一问题（本检查不判重）。",
            detail=item)

    return findings, {"base": base, "head": head,
                      "markers": [{k: v for k, v in m.items() if not k.startswith("_")}
                                  for m in valid_markers],
                      "changed_cases": [c["id"] for c in changed_cases]}


def check(body, repo: Path, base_ref: str, head_ref: str, enforce_marker: bool,
          post_merge: bool = False):
    try:
        return _check(body, repo, base_ref, head_ref, enforce_marker, post_merge)
    except GitReadError as exc:
        return [{"severity": "error", "code": "git-read-failed", "message": str(exc)}], {
            "base": base_ref, "head": head_ref}


def default_base(root: Path) -> str:
    """未传 --base 时的比较基准：`pr_status.effective_base` 的三段顺序。

    lazy import pr_status：正常带 --base 的调用不加载平台适配器。读不出配置时按未配置处理，
    退回 origin/main，不因配置文件损坏让复核不可用。
    """
    try:
        from pr_status import effective_base
        return effective_base(root)
    except Exception:
        return "origin/main"


def main():
    ap = argparse.ArgumentParser(description="Groom 提交前复核（stale assessment / 并发 PR）")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--pr-body-file", default=None)
    ap.add_argument("--pr-body", default=None)
    ap.add_argument("--draft-key", action="append", default=None,
                    help="按本地评估复核这些草稿（可重复）；新流程不需要 PR body")
    ap.add_argument("--case-id", action="append", default=None,
                    help="最终 Case ID 与草稿建议不同时，给 <draft>=<case-id>")
    ap.add_argument("--postmortem", action="append", default=None,
                    help="检查旧提交里夹带的复盘，用 <draft>=<path> 指明路径")
    ap.add_argument("--record-submission", action="store_true",
                    help="整批通过后，把 base/head/内容指纹写回各草稿的 submission")
    ap.add_argument("--base", default=None,
                    help="比较基准 ref（默认读 settings 的 target，未配置按归属仓默认分支，"
                         "解析不到用 origin/main）")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--enforce", action="store_true", help="缺 marker / 未决也失败")
    ap.add_argument("--advisory", action="store_true", help="只报告，不改变退出码（CI 过渡用）")
    ap.add_argument("--post-merge", action="store_true",
                    help="合入后模式：跳过过期判定，另跑索引覆盖检查")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = repo_root(Path(args.repo).resolve() if args.repo else Path.cwd())
    base = args.base or default_base(root)
    if args.base is None:
        print(f"未传 --base，使用配置目标 {base}", file=sys.stderr)
    local_mode = bool(args.draft_key or args.record_submission)
    if local_mode and (args.pr_body_file or args.pr_body is not None):
        ap.error("--draft-key 的本地复核不与 --pr-body-file / --pr-body 混用")
    if args.record_submission and not args.draft_key:
        ap.error("--record-submission 需要至少一个 --draft-key")
    if local_mode and args.post_merge:
        ap.error("本地提交复核不使用 --post-merge；合入后收尾走 groom_close_after_merge.py")

    recorded = []
    if local_mode:
        try:
            case_ids = _key_values(args.case_id, "--case-id")
            postmortems = _key_values(args.postmortem, "--postmortem")
            findings, ctx = check_local(args.draft_key, root, base, args.head,
                                        case_id_overrides=case_ids,
                                        postmortem_overrides=postmortems)
        except (GitReadError, ValueError) as exc:
            findings = [{"severity": "error", "code": "git-read-failed", "message": str(exc)}]
            ctx = {"base": base, "head": args.head, "submissions": [], "draft_results": []}
        blocking = [f for f in findings if f["severity"] == "error"]
        if args.record_submission:
            inbox = shared_inbox(root)
            by_key = {r["draft"]: r for r in ctx.get("submissions") or []}
            local = {r["draft"] for r in ctx.get("draft_results", []) if r["status"] == "local_only"}
            for key in dict.fromkeys(args.draft_key):
                if key in local:
                    continue
                record = by_key.get(key)
                if not record:
                    if not any(f.get("draft") == key for f in blocking):
                        findings.append({"severity": "error", "code": "submission-missing",
                                         "message": f"{key} 没有可写入的提交绑定", "draft": key})
                    continue
                try:
                    def _write_submission(doc):
                        if doc.get("assessment_id") != record["assessment_id"]:
                            raise RuntimeError("评估已在复核后变化，不能把旧提交绑到新评估")
                        binding = doc.get("content_binding") or {}
                        if binding.get("sha256") != record["assessed_content_sha256"]:
                            raise RuntimeError("评估内容已在复核后变化，提交绑定已停用")
                        current = doc.get("submission") or {}
                        unchanged = current.get("submission_id") == record["submission_id"]
                        if not unchanged:
                            rotate_submission(doc)
                        record["submitted_at"] = (current.get("submitted_at")
                                                  if unchanged else record.get("submitted_at"))
                        record["submitted_at"] = record.get("submitted_at") or now_iso()
                        doc["submission"] = record
                        history = list(doc.get("history") or [])
                        if not history or history[-1].get("submission_id") != record["submission_id"]:
                            history.append({"at": record["submitted_at"], "event": "submitted",
                                            "submission_id": record["submission_id"],
                                            "head_commit": record["head_commit"]})
                        doc["history"] = history[-50:]
                        return None if unchanged and len(history) <= 50 else doc

                    update_assessment(inbox, key, _write_submission)
                    recorded.append(key)
                except Exception as exc:
                    findings.append({"severity": "error", "code": "submission-write-failed",
                                     "message": f"{key} 的提交绑定写入失败：{exc}", "draft": key})
    else:
        if args.pr_body_file:
            body = Path(args.pr_body_file).read_text(encoding="utf-8")
        elif args.pr_body is not None:
            body = args.pr_body
        else:
            body = sys.stdin.read()
        findings, ctx = check(body, root, base, args.head, args.enforce, args.post_merge)
    blocking = [f for f in findings if f["severity"] == "error"]
    markers = ctx.get("markers") or []
    result = {
        "schema": "groom-recheck/v2" if local_mode else "groom-recheck/v1",
        "checked_at": now_iso(),
        "repo": str(root),
        "base": ctx.get("base"),
        "base_ref": base,
        "base_defaulted": args.base is None,
        "head": ctx.get("head"),
        "markers": markers,
        "marker": markers[0] if len(markers) == 1 else None,
        "submissions": ctx.get("submissions") or [],
        "draft_results": ctx.get("draft_results") or [],
        "recorded": recorded,
        "findings": findings,
        "ok": not blocking,
        "advisory": args.advisory,
    }
    if local_mode and not args.record_submission:
        result["pr_preview"] = ctx.get("pr_preview") or []
    if args.json:
        print(dump_json(result))
    else:
        print(f"Groom 提交前复核：base {str(ctx.get('base'))[:12]} · head {str(ctx.get('head'))[:12]}")
        if not findings:
            print("  通过：没有过期评估或潜在并发撞车。")
        for row in result["draft_results"]:
            if row["status"] == "local_only":
                print(f"  {row['draft']} {row['reason']}")
        for f in findings:
            label = {"error": "✗", "warning": "⚠", "info": "·"}.get(f["severity"], "·")
            prefix = f"{f['draft']}: " if f.get("draft") else ""
            print(f"  {label} [{f['code']}] {prefix}{f['message']}")
            for path in f.get("files") or []:
                print(f"      - {path}")
        if recorded:
            print("  已写提交绑定：" + "、".join(recorded))
    if args.advisory:
        return 3 if any(f["code"].startswith("git-") for f in findings) else 0
    return 0 if not blocking else 2


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
